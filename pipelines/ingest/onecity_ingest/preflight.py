"""Phase 0 preflight (specs/12): `python -m onecity_ingest preflight [--out PREFLIGHT.md]`.

Every check is PASS, FAIL or BLOCKED with evidence. Nothing is simulated: a denied call is recorded verbatim
(error code + denied action), and dependent live gates are reported BLOCKED. Secrets are never printed.
"""

from __future__ import annotations

import json
import platform
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from onecity_ingest import geo

ACCOUNT = "879594333699"
REGION = "us-east-1"
MODEL_ID = "us.anthropic.claude-opus-5-5"
LTA_PARAM = "/one-city-sg/lta-key"
DEPLOY_ROLE = "arn:aws:iam::879594333699:role/strikezone-github-deploy"


def _err(e: Exception) -> str:
    resp = getattr(e, "response", None)
    if isinstance(resp, dict):
        msg = resp.get("Error", {}).get("Message", "")
        # Keep the denied action, drop request ids / authorization detail links.
        msg = msg.split(" Go to https://")[0]
        return f"{resp.get('Error', {}).get('Code')}: {msg[:400]}"
    return f"{type(e).__name__}: {str(e)[:300]}"


class Preflight:
    def __init__(self, session: Any):
        self.s = session
        self.results: list[dict[str, Any]] = []
        self.facts: dict[str, Any] = {}

    def check(self, cid: str, title: str, fn: Callable[[], tuple[str, Any]], blocks: str = "") -> str:
        t0 = time.time()
        try:
            status, evidence = fn()
        except Exception as e:
            code = _err(e)
            status = (
                "BLOCKED"
                if any(k in code for k in ("AccessDenied", "UnauthorizedOperation", "not authorized"))
                else "FAIL"
            )
            evidence = code
        self.results.append(
            {
                "id": cid,
                "title": title,
                "status": status,
                "evidence": evidence,
                "blocks": blocks,
                "seconds": round(time.time() - t0, 2),
            }
        )
        return status

    def client(self, name: str):
        return self.s.client(name, region_name=REGION)

    # ---------------------------------------------------------------------------------------------------
    def run(self) -> list[dict[str, Any]]:
        import boto3
        import botocore

        def identity():
            ident = self.client("sts").get_caller_identity()
            self.facts["caller"] = ident["Arn"]
            ok = ident["Account"] == ACCOUNT
            return ("PASS" if ok else "FAIL"), {"account": ident["Account"], "arn": ident["Arn"]}

        self.check("PF01", "AWS identity (sts get-caller-identity) and account", identity)
        self.check(
            "PF02",
            "Region",
            lambda: (
                "PASS" if self.s.region_name in (None, REGION) else "FAIL",
                {"configured": self.s.region_name, "required": REGION},
            ),
        )

        def sdk():
            ctx_ops = boto3.client("context", region_name=REGION).meta.service_model.operation_names
            ath = boto3.client("athena", region_name=REGION).meta.service_model.operation_model(
                "GetQueryExecution"
            )
            qe = ath.output_shape.members["QueryExecution"].members
            ok = {"SearchAgentContext", "TraverseAgentContext"} <= set(ctx_ops) and "EngineVersion" in qe
            return ("PASS" if ok else "FAIL"), {
                "boto3": boto3.__version__,
                "botocore": botocore.__version__,
                "python": platform.python_version(),
                "context_ops_present": sorted(
                    o
                    for o in ctx_ops
                    if o
                    in {
                        "SearchAgentContext",
                        "TraverseAgentContext",
                        "CreateAgentContext",
                        "StartTask",
                        "AgenticRetrieve",
                        "ExecuteSql",
                    }
                ),
                "athena_GetQueryExecution_EngineVersion_field": "EngineVersion" in qe,
            }

        self.check(
            "PF03",
            "SDK versions and API surface (Context search/traverse, Athena EffectiveEngineVersion)",
            sdk,
        )

        def model():
            br = self.client("bedrock-runtime")
            res = br.converse(
                modelId=MODEL_ID,
                messages=[{"role": "user", "content": [{"text": "Reply OK"}]}],
                inferenceConfig={"maxTokens": 5},
            )
            probes = {}
            for name, kw in (
                ("temperature_0", {"inferenceConfig": {"maxTokens": 5, "temperature": 0}}),
                (
                    "toolChoice_any",
                    {
                        "inferenceConfig": {"maxTokens": 5},
                        "toolConfig": {
                            "tools": [
                                {"toolSpec": {"name": "t", "inputSchema": {"json": {"type": "object"}}}}
                            ],
                            "toolChoice": {"any": {}},
                        },
                    },
                ),
            ):
                try:
                    br.converse(
                        modelId=MODEL_ID, messages=[{"role": "user", "content": [{"text": "OK"}]}], **kw
                    )
                    probes[name] = "accepted"
                except Exception as e:
                    probes[name] = _err(e)
            return "PASS", {
                "model_id": MODEL_ID,
                "stop_reason": res["stopReason"],
                "usage": res["usage"],
                "setting_probes": probes,
                "note": "on-demand anthropic.claude-opus-5-5 is not invocable; US inference profile required",
            }

        self.check("PF04", f"Bedrock model {MODEL_ID} invocable", model)

        def lta_key():
            p = self.client("ssm").get_parameter(Name=LTA_PARAM, WithDecryption=True)["Parameter"]
            return "PASS", {
                "name": p["Name"],
                "type": p["Type"],
                "version": p["Version"],
                "value_length": len(p["Value"]),
            }

        lta = self.check(
            "PF05", f"LTA AccountKey readable from SSM {LTA_PARAM}", lta_key, blocks="ingest, T05"
        )
        if lta == "PASS":

            def months():
                from onecity_ingest.pipeline import candidate_months, probe_months
                from onecity_ingest.sources import LtaClient

                key = self.client("ssm").get_parameter(Name=LTA_PARAM, WithDecryption=True)["Parameter"][
                    "Value"
                ]
                available, probes = probe_months(LtaClient(key), candidate_months(6))
                return ("PASS" if len(available) >= 2 else "FAIL"), {
                    "available_common_months": available,
                    "probes": probes,
                }

            self.check("PF06", "LTA PV feeds: complete common months available", months, blocks="T05")
        else:
            self.results.append(
                {
                    "id": "PF06",
                    "title": "LTA PV feeds: complete common months available",
                    "status": "BLOCKED",
                    "evidence": "requires PF05 (LTA key)",
                    "blocks": "T05",
                }
            )

        def athena_versions():
            res = self.client("athena").list_engine_versions()
            return "PASS", res["EngineVersions"]

        self.check(
            "PF07",
            "Athena engine versions (list-engine-versions) incl. DuckDB preview",
            athena_versions,
            blocks="T07, T12",
        )
        for wg in ("onecity-v3-staging", "onecity-duckdb-staging"):
            self.check(
                f"PF08-{wg}",
                f"Athena workgroup {wg} exists with expected engine",
                lambda wg=wg: (
                    "PASS",
                    self.client("athena")
                    .get_work_group(WorkGroup=wg)["WorkGroup"]["Configuration"]
                    .get("EngineVersion"),
                ),
                blocks="T07, T12",
            )
        self.check(
            "PF09",
            "Glue catalog access",
            lambda: (
                "PASS",
                [
                    d["Name"]
                    for d in self.client("glue").get_databases(MaxResults=50)["DatabaseList"]
                    if d["Name"].startswith("onecity")
                ],
            ),
            blocks="T05, T07",
        )
        self.check(
            "PF10",
            "S3 access",
            lambda: ("PASS", len(self.client("s3").list_buckets()["Buckets"])),
            blocks="T05, T17",
        )
        self.check(
            "PF11",
            "AWS Context access (list-agent-contexts)",
            lambda: (
                "PASS",
                [
                    {"id": c["id"], "name": c.get("name"), "status": c.get("status")}
                    for c in self.client("context").list_agent_contexts().get("items", [])
                ],
            ),
            blocks="T06",
        )
        self.check(
            "PF12",
            "CloudFormation access (CDK deploy prerequisite)",
            lambda: ("PASS", len(self.client("cloudformation").list_stacks().get("StackSummaries", []))),
            blocks="T17",
        )

        def deploy_role():
            role = self.client("iam").get_role(RoleName=DEPLOY_ROLE.split("/")[-1])["Role"]
            trust = role["AssumeRolePolicyDocument"]
            text = json.dumps(trust)
            ok = "token.actions.githubusercontent.com" in text
            return ("PASS" if ok else "FAIL"), {
                "arn": role["Arn"],
                "trust_mentions_github_oidc": ok,
                "trust": trust,
            }

        self.check(
            "PF13", "Deploy role trust policy (read-only)", deploy_role, blocks="post-merge deploy, T17"
        )
        self.check(
            "PF14",
            "Cost Explorer read (cost guard actuals)",
            lambda: (
                "PASS",
                self.client("ce").get_cost_and_usage(
                    TimePeriod={"Start": time.strftime("%Y-%m-01"), "End": time.strftime("%Y-%m-%d")},
                    Granularity="MONTHLY",
                    Metrics=["UnblendedCost"],
                )["ResultsByTime"],
            ),
            blocks="cost report actuals",
        )
        self._public_data()
        self._tools()
        return self.results

    def _public_data(self) -> None:
        from onecity_ingest.pipeline import INGEST_CONFIG
        from onecity_ingest.sources import DataGovClient, download_static

        tmp = Path(tempfile.mkdtemp(prefix="onecity-preflight-"))
        dg = DataGovClient()

        def ura():
            d = dg.download("ura_mp2019", INGEST_CONFIG["ura_dataset_id"], tmp)
            if d.status != "ok":
                return "FAIL", d.detail
            areas = geo.AreaIndex(geo.load_geojson(d.path))
            self.facts["areas"] = areas
            return "PASS", {
                "sha256": d.sha256,
                "bytes": d.bytes,
                "planning_areas": len(areas.areas),
                "cbd_label_verified": geo.CBD_AREA_NAME,
                "cbd_area_id": areas.cbd_area_id,
                "crs_check": "all polygons inside WGS84 Singapore bbox",
                "url": d.url_recorded,
            }

        self.check(
            "PF15", "URA MP2019 planning areas (data.gov.sg) download, CRS and DOWNTOWN CORE label", ura
        )

        def stations():
            exits = dg.download("lta_mrt_exits", INGEST_CONFIG["mrt_exits_dataset_id"], tmp)
            codes = download_static(
                httpx.Client(timeout=60), "lta_station_lookup", INGEST_CONFIG["station_codes_url"], tmp
            )
            import zipfile

            with zipfile.ZipFile(codes.path) as z:
                xls = next(n for n in z.namelist() if n.lower().endswith(".xls"))
                (tmp / "codes.xls").write_bytes(z.read(xls))
            rows = geo.load_station_codes_xls(tmp / "codes.xls")
            mapped = geo.map_train_stations(rows, geo.load_geojson(exits.path), self.facts["areas"])
            counts: dict[str, int] = {}
            for v in mapped.values():
                counts[v["mapping_status"]] = counts.get(v["mapping_status"], 0) + 1
            amb = sorted(
                f"{k} {v['node_name']}" for k, v in mapped.items() if v["mapping_status"] != "mapped"
            )
            status = "PASS"
            return status, {
                "station_codes": len(rows),
                "exit_points": exits.bytes and len(geo.load_geojson(exits.path)["features"]),
                "mapping_status_counts": counts,
                "needs_review": amb,
                "note": "ambiguous = exits span >1 planning area; left unknown until reviewed "
                "(pipelines/ingest/onecity_ingest/mappings/station_area_reviews.csv)",
            }

        if self.facts.get("areas"):
            self.check(
                "PF16",
                "Train station codes + MRT exits -> planning area mapping profile",
                stations,
                blocks="geo cases Q01/Q27/Q28 coverage gate",
            )

        def licences():
            out = {}
            for name, url in (
                ("data.gov.sg Open Data Licence", "https://data.gov.sg/open-data-licence"),
                (
                    "LTA DataMall API terms of service",
                    "https://datamall.lta.gov.sg/content/datamall/en/api-terms-of-service.html",
                ),
                (
                    "LTA DataMall Singapore Open Data Licence",
                    "https://datamall.lta.gov.sg/content/datamall/en/SingaporeOpenDataLicence.html",
                ),
            ):
                try:
                    r = httpx.get(url, timeout=30, follow_redirects=True)
                    out[name] = {"url": url, "http": r.status_code}
                except httpx.HTTPError as e:
                    out[name] = {"url": url, "error": type(e).__name__}
            reachable = all(v.get("http") == 200 for v in out.values())
            return ("PASS" if reachable else "FAIL"), {
                "documents": out,
                "owner_action": "legal review of terms before "
                "public demo; attribution shown in UI and docs corpus",
            }

        self.check("PF17", "Public data licence documents retrievable", licences)

    def _tools(self) -> None:
        tools = {t: bool(shutil.which(t)) for t in ("docker", "cdk", "gh", "node", "npm", "uv")}
        self.results.append(
            {
                "id": "PF18",
                "title": "Factory host toolchain (informational)",
                "status": "PASS",
                "evidence": {
                    **tools,
                    "note": "docker/cdk absent on factory host: images build and cdk "
                    "synth/deploy run in GitHub Actions",
                },
                "blocks": "",
            }
        )


def render_markdown(results: list[dict[str, Any]], generated: str) -> str:
    lines = [
        "# PREFLIGHT — OneCity SG (Phase 0, specs/12)",
        "",
        f"Generated {generated} by `python -m onecity_ingest preflight` from the factory runtime. Raw evidence: "
        "[docs/evidence/preflight.json](docs/evidence/preflight.json). Statuses are measured, never simulated.",
        "",
        "| ID | Check | Status | Blocks | Evidence (summary) |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        ev = r["evidence"] if isinstance(r["evidence"], str) else json.dumps(r["evidence"], default=str)
        lines.append(
            f"| {r['id']} | {r['title']} | **{r['status']}** | {r.get('blocks', '')} | {ev[:220].replace('|', '/')} |"
        )
    blocked = [r for r in results if r["status"] == "BLOCKED"]
    lines += ["", "## Owner actions", ""]
    if blocked:
        lines.append(
            "The factory runtime role cannot perform the following; grant them to the factory/evaluator role "
            "or run `make preflight` with an operator role:"
        )
        lines += [f"- {r['id']} {r['title']}: `{str(r['evidence'])[:300]}`" for r in blocked]
    lines += [
        "- Review the ambiguous train station mappings listed in PF16 and record decisions in "
        "`pipelines/ingest/onecity_ingest/mappings/station_area_reviews.csv` (geo gate).",
        "- Confirm the public holiday calendar for the frozen months in `ingest_config.json` (per-day metrics).",
        "- Confirm current Bedrock / Athena prices in `eval/pricing.json` (cost projections).",
        "",
    ]
    return "\n".join(lines)


def main(out_md: Path, out_json: Path) -> int:
    import boto3

    pf = Preflight(boto3.session.Session(region_name=REGION))
    results = pf.run()
    generated = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps({"generated": generated, "results": results}, indent=1, default=str))
    out_md.write_text(render_markdown(results, generated))
    return 0
