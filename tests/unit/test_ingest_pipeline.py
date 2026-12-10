"""End-to-end ingest over a MOCK HTTP transport (no real LTA / data.gov.sg calls): month selection from actual
availability, signed-link hygiene, QA, geo coverage gate, Glue registration calls and the frozen manifest."""

import io
import json
import zipfile

import httpx
import pytest
from conftest import ROOT
from onecity_ingest import geo
from onecity_ingest.pipeline import candidate_months, run_ingest
from onecity_ingest.qa import QAError
from onecity_ingest.release import LocalWriter
from onecity_ingest.sources import DataGovClient, LtaClient

AREAS = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"PLN_AREA_N": "DOWNTOWN CORE", "PLN_AREA_C": "DT", "REGION_N": "CENTRAL"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[103.80, 1.28], [103.86, 1.28], [103.86, 1.32], [103.80, 1.32], [103.80, 1.28]]
                ],
            },
        },
        {
            "type": "Feature",
            "properties": {"PLN_AREA_N": "TAMPINES", "PLN_AREA_C": "TP", "REGION_N": "EAST"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[103.90, 1.33], [103.98, 1.33], [103.98, 1.38], [103.90, 1.38], [103.90, 1.33]]
                ],
            },
        },
    ],
}
EXITS = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"STATION_NA": "RAFFLES PLACE MRT STATION"},
            "geometry": {"type": "Point", "coordinates": [103.851, 1.284]},
        },
        {
            "type": "Feature",
            "properties": {"STATION_NA": "TAMPINES MRT STATION"},
            "geometry": {"type": "Point", "coordinates": [103.945, 1.354]},
        },
    ],
}
STATIONS = [
    {"stn_code": "EW14", "mrt_station_english": "Raffles Place", "mrt_station_chinese": "莱佛士坊"},
    {"stn_code": "NS26", "mrt_station_english": "Raffles Place", "mrt_station_chinese": "莱佛士坊"},
    {"stn_code": "EW2", "mrt_station_english": "Tampines", "mrt_station_chinese": "淡滨尼"},
]
STOPS = [
    {"BusStopCode": "01012", "Description": "Hotel Grand Pacific", "Latitude": 1.2966, "Longitude": 103.8525},
    {"BusStopCode": "75009", "Description": "Tampines Int", "Latitude": 1.3540, "Longitude": 103.9430},
]


def _zip(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    return buf.getvalue()


def _csv(kind: str, mode: str, ym: str) -> str:
    if kind == "od":
        a, b = ("01012", "75009") if mode == "BUS" else ("EW14/NS26", "EW2")
        return (
            "YEAR_MONTH,DAY_TYPE,TIME_PER_HOUR,PT_TYPE,ORIGIN_PT_CODE,DESTINATION_PT_CODE,TOTAL_TRIPS\n"
            f"{ym},WEEKDAY,8,{mode},{b},{a},120\n{ym},WEEKENDS/HOLIDAY,18,{mode},{a},{b},40\n"
        )
    code = "01012" if mode == "BUS" else "EW14/NS26"
    return (
        "YEAR_MONTH,DAY_TYPE,TIME_PER_HOUR,PT_TYPE,PT_CODE,TOTAL_TAP_IN_VOLUME,TOTAL_TAP_OUT_VOLUME\n"
        f"{ym},WEEKDAY,8,{mode},{code},10,30\n"
    )


FEEDS = {
    "PV/ODBus": ("od", "BUS"),
    "PV/ODTrain": ("od", "TRAIN"),
    "PV/Bus": ("node", "BUS"),
    "PV/Train": ("node", "TRAIN"),
}


def transport(available: set[str], seen_urls: list[str]):
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        seen_urls.append(url)
        path = req.url.path
        if req.url.host == "datamall2.mytransport.sg":
            assert req.headers["AccountKey"] == "test-key"
            feed = path.split("/ltaodataservice/")[1]
            if feed == "BusStops":
                skip = int(req.url.params["$skip"])
                return httpx.Response(200, json={"value": STOPS if skip == 0 else []})
            month = req.url.params["Date"]
            if month not in available:
                return httpx.Response(200, json={"value": []})
            return httpx.Response(
                200,
                json={
                    "value": [{"Link": f"https://signed.example/{feed}/{month}.zip?X-Amz-Signature=SECRET"}]
                },
            )
        if req.url.host == "signed.example":
            feed, month = path.strip("/").rsplit("/", 1)
            month = month.removesuffix(".zip")
            kind, mode = FEEDS[feed]
            ym = f"{month[:4]}-{month[4:]}"
            return httpx.Response(
                200, content=_zip(f"{feed.replace('/', '_')}_{month}.csv", _csv(kind, mode, ym))
            )
        if req.url.host == "api-open.data.gov.sg":
            ds = path.split("/datasets/")[1].split("/")[0]
            return httpx.Response(
                201,
                json={"code": 0, "data": {"url": f"https://blobs.example/{ds}.geojson?X-Amz-Signature=S"}},
            )
        if req.url.host == "blobs.example":
            ds = path.strip("/").removesuffix(".geojson")
            return httpx.Response(200, json=AREAS if ds.startswith("d_4765") else EXITS)
        if req.url.host == "datamall.lta.gov.sg":
            return httpx.Response(200, content=_zip("Train Station Codes and Chinese Names.xls", "xls-bytes"))
        return httpx.Response(404)

    return httpx.MockTransport(handler)


class FakeGlue:
    def __init__(self):
        self.calls = []

    def create_database(self, **kw):
        self.calls.append(("create_database", kw))

    def create_table(self, **kw):
        self.calls.append(("create_table", kw))

    def batch_create_partition(self, **kw):
        self.calls.append(("batch_create_partition", kw))
        return {"Errors": []}


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(geo, "load_station_codes_xls", lambda path: STATIONS)
    monkeypatch.setattr(geo, "load_reviews", lambda: {})
    cands = candidate_months(6)
    available = {cands[1], cands[2]}  # newest calendar month not yet published: never assumed complete
    seen: list[str] = []
    http = httpx.Client(transport=transport(available, seen))
    return tmp_path, http, available, seen


def test_ingest_end_to_end_freezes_checksummed_release(setup):
    tmp, http, available, seen = setup
    glue = FakeGlue()
    m = run_ingest(
        writer=LocalWriter(tmp),
        lta=LtaClient("test-key", http=http),
        datagov=DataGovClient(http=http),
        http=http,
        glue=glue,
        months_wanted=3,
        golden_path=ROOT / "eval" / "golden-questions.json",
    )
    assert sorted(m["months"]) == sorted(f"{x[:4]}-{x[4:]}" for x in available)
    assert m["frozen"] and not m["synthetic"] and m["glue_database"].startswith("onecity_sg_")
    assert all(s["status"] == "ok" for s in m["sources"] if s["id"].startswith("lta_") and "month" in s)
    assert all("?" not in (s.get("url") or "") for s in m["sources"]), (
        "signed query strings must never be recorded"
    )
    manifest_text = json.dumps(m)
    assert "X-Amz-Signature" not in manifest_text and "test-key" not in manifest_text
    assert all(q["reconciled"] for q in m["qa"])
    assert m["tables"]["fact_od"]["rows"] == 8 and m["tables"]["dim_node"]["rows"] == 4
    assert m["mapping_coverage"]["TRAIN"][m["months"][-1]]["both"] == 1.0
    assert m["disabled_cases"] == []
    assert any(c[0] == "batch_create_partition" for c in glue.calls) and glue.calls[0][0] == "create_database"
    tables = {c[1]["TableInput"]["Name"] for c in glue.calls if c[0] == "create_table"}
    assert tables == {"fact_od", "fact_node", "dim_node", "dim_area", "dim_calendar", "dim_station_alias"}
    assert (tmp / "releases" / m["release_id"] / "baseline_index.json").is_file()
    raw = list((tmp / "raw").rglob("*.zip"))
    assert len(raw) == 4 * len(available) + 1  # 4 feeds x months + station codes archive


def test_fewer_than_two_months_blocks_ingest(monkeypatch, tmp_path):
    monkeypatch.setattr(geo, "load_station_codes_xls", lambda path: STATIONS)
    seen: list[str] = []
    http = httpx.Client(transport=transport({candidate_months(6)[1]}, seen))
    with pytest.raises(QAError, match="fewer than 2"):
        run_ingest(
            writer=LocalWriter(tmp_path),
            lta=LtaClient("test-key", http=http),
            datagov=DataGovClient(http=http),
            http=http,
            glue=None,
        )


def test_denied_key_is_recorded_not_retried_forever():
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    d = LtaClient("bad", http=http).download_pv(
        "lta_bus_od", "202610", __import__("pathlib").Path("/nonexistent")
    )
    assert d.status == "denied" and d.path is None
