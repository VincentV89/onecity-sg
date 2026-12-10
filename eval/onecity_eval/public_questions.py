"""Build the app-visible question list from eval/golden-questions.json.

Only ids, question templates, geo flag and a suggested flag leave the evaluator boundary. reference_sql,
required_assertions, required_tables and expected_status never reach the API image, the agent or the corpus.
Run: `python -m onecity_eval.public_questions` (CI checks the committed file is current).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "eval" / "golden-questions.json"
OUT = ROOT / "services" / "api" / "onecity_api" / "public_questions.json"
SUGGESTED = ("Q01", "Q02", "Q19", "Q31")
PUBLIC_FIELDS = ("id", "question", "requires_geo", "parameters")


def build() -> dict:
    cases = json.loads(GOLDEN.read_text())["cases"]
    return {
        "version": "1.0",
        "source": "eval/golden-questions.json (public fields only)",
        "questions": [{**{k: c[k] for k in PUBLIC_FIELDS}, "suggested": c["id"] in SUGGESTED} for c in cases],
    }


def main() -> int:
    content = json.dumps(build(), indent=1, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        current = OUT.read_text() if OUT.is_file() else ""
        if current != content:
            print("public_questions.json is stale; run python -m onecity_eval.public_questions")
            return 1
        return 0
    OUT.write_text(content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
