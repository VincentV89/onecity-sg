"""Cost guard (owner decision: USD 1000 ceiling, stop if projected cumulative spend exceeds USD 800).

Actual spend comes from Cost Explorer (ce:GetCostAndUsage, tag/service filtered) when the evaluator role allows it;
per-suite projections use measured usage from previous runs and the price table in eval/pricing.json. Prices that
are not verified are labelled so in costs.json; budgets are alerts, not caps.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from onecity_core.timeutil import utc_now_iso

PRICING = json.loads((Path(__file__).resolve().parents[1] / "pricing.json").read_text())
STOP_USD = 800.0


class CostLimitExceeded(RuntimeError):
    pass


class CostGuard:
    def __init__(self, ledger: Path, ce_client: Any = None, stop_usd: float = STOP_USD):
        self.ledger = ledger
        self.ce = ce_client
        self.stop_usd = stop_usd
        self.data = json.loads(ledger.read_text()) if ledger.is_file() else {"entries": [], "actual": None}

    def _save(self) -> None:
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text(json.dumps(self.data, indent=1, default=str))

    def actual_spend(self) -> float | None:
        if self.ce is None:
            return None
        end = datetime.now(UTC).date()
        start = end - timedelta(days=60)
        res = self.ce.get_cost_and_usage(
            TimePeriod={"Start": str(start), "End": str(end + timedelta(days=1))},
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
            Filter={"Tags": {"Key": "project", "Values": ["onecity-sg"]}},
        )
        total = sum(float(r["Total"]["UnblendedCost"]["Amount"]) for r in res["ResultsByTime"])
        self.data["actual"] = {
            "usd": round(total, 2),
            "as_of": utc_now_iso(),
            "source": "Cost Explorer (tag project=onecity-sg)",
        }
        self._save()
        return total

    def per_run_usd(self) -> float:
        p = PRICING["bedrock"]
        tokens_in = PRICING["assumptions"]["input_tokens_per_run"]
        tokens_out = PRICING["assumptions"]["output_tokens_per_run"]
        athena = (
            PRICING["athena_v3"]["usd_per_tb"]
            * PRICING["assumptions"]["bytes_scanned_per_query"]
            / 1e12
            * PRICING["assumptions"]["queries_per_run"]
        )
        return (
            tokens_in / 1e6 * p["input_usd_per_mtok"] + tokens_out / 1e6 * p["output_usd_per_mtok"] + athena
        )

    def check_projection(self, suite: str, runs: int = 0, queries: int = 0) -> float:
        projected = (
            runs * self.per_run_usd()
            + queries
            * PRICING["athena_v3"]["usd_per_tb"]
            * PRICING["assumptions"]["bytes_scanned_per_query"]
            / 1e12
        )
        spent = self.actual_spend()
        base = spent if spent is not None else sum(e.get("projected_usd", 0) for e in self.data["entries"])
        entry = {
            "suite": suite,
            "at": utc_now_iso(),
            "projected_usd": round(projected, 2),
            "cumulative_before_usd": round(base, 2),
            "basis": "Cost Explorer actual"
            if spent is not None
            else "sum of previous projections (Cost Explorer unavailable)",
            "pricing_verified": PRICING["verified"],
        }
        self.data["entries"].append(entry)
        self._save()
        if base + projected > self.stop_usd:
            raise CostLimitExceeded(
                f"{suite}: projected cumulative USD {base + projected:.2f} exceeds the USD "
                f"{self.stop_usd:.0f} stop line; halting (owner decision)"
            )
        return projected

    def record_run(self, run: dict[str, Any]) -> None:
        usage = (run.get("timeline") or {}).get("llm_usage") or {}
        self.data.setdefault("measured_usage", []).append(
            {
                "run_id": run.get("run_id"),
                "input_tokens": usage.get("inputTokens"),
                "output_tokens": usage.get("outputTokens"),
                "scanned_bytes": sum(q.get("scanned_bytes") or 0 for q in run.get("queries") or []),
            }
        )
        if len(self.data["measured_usage"]) % 20 == 0:
            self._save()
