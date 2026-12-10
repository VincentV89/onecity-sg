"""Source clients: LTA DataMall (AccountKey from SSM SecureString, never logged) and data.gov.sg poll-download.

Signed download links returned by either API are used immediately and never logged or persisted; only the
host + path (no query string) is recorded in the manifest.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from onecity_core.redaction import redact_text

log = logging.getLogger("onecity.ingest.sources")

LTA_BASE = "https://datamall2.mytransport.sg/ltaodataservice"
PV_FEEDS = {
    "lta_bus_od": "PV/ODBus",
    "lta_train_od": "PV/ODTrain",
    "lta_bus_node": "PV/Bus",
    "lta_train_node": "PV/Train",
}
DATAGOV_POLL = "https://api-open.data.gov.sg/v1/public/api/datasets/{dataset_id}/poll-download"
BUS_STOPS_PAGE = 500


class SourceError(RuntimeError):
    pass


def safe_url(url: str) -> str:
    """Strip the query string (signature) from a signed URL before it is recorded anywhere."""
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}{p.path}"


def read_lta_key(ssm: Any, parameter_name: str) -> str:
    res = ssm.get_parameter(Name=parameter_name, WithDecryption=True)
    value = res["Parameter"]["Value"]
    if not value:
        raise SourceError("LTA key parameter is empty")
    return value


@dataclass
class Download:
    source_id: str
    request: dict[str, str]
    path: Path | None
    sha256: str | None
    bytes: int
    status: str  # ok | empty | denied | error
    url_recorded: str | None = None
    detail: str | None = None
    retrieved_utc: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))


class LtaClient:
    def __init__(self, account_key: str, http: httpx.Client | None = None, retries: int = 3):
        self._key = account_key
        self._http = http or httpx.Client(timeout=120, follow_redirects=True)
        self._retries = retries

    def _get_json(self, path: str, params: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
        r = self._http.get(
            f"{LTA_BASE}/{path}",
            params=params,
            headers={"AccountKey": self._key, "accept": "application/json"},
        )
        if r.status_code != 200:
            return r.status_code, None
        try:
            return 200, r.json()
        except json.JSONDecodeError:
            return 200, None

    def pv_link(self, feed_path: str, yyyymm: str) -> tuple[str, str | None, str]:
        status, body = self._get_json(feed_path, {"Date": yyyymm})
        if status in (401, 403):
            return "denied", None, f"HTTP {status}"
        if status != 200 or body is None:
            return "error", None, f"HTTP {status}"
        values = body.get("value") or []
        link = values[0].get("Link") if values else None
        if not link:
            return "empty", None, "no Link in response"
        return "ok", link, "ok"

    def download_pv(self, source_id: str, yyyymm: str, dest: Path) -> Download:
        feed = PV_FEEDS[source_id]
        req = {"feed": feed, "Date": yyyymm}
        last = "not attempted"
        for attempt in range(self._retries):
            status, link, detail = self.pv_link(feed, yyyymm)
            if status != "ok":
                return Download(source_id, req, None, None, 0, status, detail=detail)
            try:
                path, digest, size = self._stream(link, dest / f"{source_id}_{yyyymm}.zip")
                return Download(source_id, req, path, digest, size, "ok", url_recorded=safe_url(link))
            except (httpx.HTTPError, SourceError) as e:
                # Signed links expire: refresh the link and retry. Never log the link itself.
                last = redact_text(type(e).__name__)
                time.sleep(2 * (attempt + 1))
        return Download(source_id, req, None, None, 0, "error", detail=f"download failed: {last}")

    def _stream(self, url: str, path: Path) -> tuple[Path, str, int]:
        h, size = hashlib.sha256(), 0
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._http.stream("GET", url) as r:
            if r.status_code != 200:
                raise SourceError(f"download HTTP {r.status_code}")
            with path.open("wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    h.update(chunk)
                    size += len(chunk)
                    f.write(chunk)
        if size == 0:
            raise SourceError("empty download")
        return path, h.hexdigest(), size

    def bus_stops(self, page_size: int = BUS_STOPS_PAGE, max_pages: int = 200) -> tuple[list[dict], dict]:
        rows: list[dict] = []
        seen_pages: set[str] = set()
        info = {"pages": 0, "duplicate_pages": 0, "page_size": page_size}
        for page in range(max_pages):
            status, body = self._get_json("BusStops", {"$skip": page * page_size})
            if status != 200 or body is None:
                raise SourceError(f"BusStops HTTP {status} at page {page}")
            values = body.get("value") or []
            if not values:
                break
            digest = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
            if digest in seen_pages:
                info["duplicate_pages"] += 1
                break
            seen_pages.add(digest)
            rows += values
            info["pages"] += 1
        else:
            raise SourceError("BusStops pagination did not terminate")
        return rows, info


def extract_single_csv(zip_path: Path) -> tuple[str, bytes]:
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise SourceError(f"expected one CSV in {zip_path.name}, found {names}")
        return names[0], z.read(names[0])


class DataGovClient:
    def __init__(self, http: httpx.Client | None = None, api_key: str | None = None):
        self._http = http or httpx.Client(timeout=120, follow_redirects=True)
        self._headers = {"x-api-key": api_key} if api_key else {}

    def download(
        self, source_id: str, dataset_id: str, dest: Path, suffix: str = ".geojson", polls: int = 10
    ) -> Download:
        req = {"dataset_id": dataset_id}
        for _ in range(polls):
            r = self._http.get(DATAGOV_POLL.format(dataset_id=dataset_id), headers=self._headers)
            if r.status_code not in (200, 201):
                return Download(source_id, req, None, None, 0, "error", detail=f"poll HTTP {r.status_code}")
            body = r.json()
            if body.get("code") != 0:
                return Download(
                    source_id, req, None, None, 0, "error", detail=f"poll code {body.get('code')}"
                )
            url = (body.get("data") or {}).get("url")
            if url:
                data = self._http.get(url)
                if data.status_code != 200 or not data.content:
                    return Download(
                        source_id, req, None, None, 0, "error", detail=f"file HTTP {data.status_code}"
                    )
                path = dest / f"{source_id}{suffix}"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data.content)
                return Download(
                    source_id,
                    req,
                    path,
                    hashlib.sha256(data.content).hexdigest(),
                    len(data.content),
                    "ok",
                    url_recorded=safe_url(url),
                )
            time.sleep(3)
        return Download(source_id, req, None, None, 0, "error", detail="poll-download never returned a URL")


def download_static(http: httpx.Client, source_id: str, url: str, dest: Path) -> Download:
    r = http.get(url)
    if r.status_code != 200 or not r.content:
        return Download(source_id, {"url": url}, None, None, 0, "error", detail=f"HTTP {r.status_code}")
    path = dest / f"{source_id}{Path(urlsplit(url).path).suffix or '.bin'}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(r.content)
    return Download(
        source_id,
        {"url": url},
        path,
        hashlib.sha256(r.content).hexdigest(),
        len(r.content),
        "ok",
        url_recorded=safe_url(url),
    )


def open_bytes(data: bytes) -> io.BytesIO:
    return io.BytesIO(data)
