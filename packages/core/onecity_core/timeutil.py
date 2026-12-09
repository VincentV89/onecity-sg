"""UTC timestamps for records; monotonic clocks for durations (spec 03 persistence)."""

import time
from datetime import UTC, datetime


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def utc_today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def monotonic_ms() -> float:
    return time.monotonic() * 1000.0
