"""Mode truth table. config/modes.json is the single source of the flag -> adapter mapping."""

from __future__ import annotations

from dataclasses import dataclass

from onecity_core.settings import Settings, load_json_config

ENGINE_V3 = "Athena engine version 3"
ENGINE_DUCKDB = "DuckDB"


@dataclass(frozen=True)
class Mode:
    id: str
    context_enabled: bool
    duckdb_enabled: bool
    discovery: str
    engine: str
    workgroup_prefix: str

    def workgroup(self, settings: Settings) -> str:
        return settings.workgroup_duckdb if self.duckdb_enabled else settings.workgroup_v3


def all_modes() -> list[Mode]:
    return [Mode(**m) for m in load_json_config("modes.json")["modes"]]


def default_flags() -> tuple[bool, bool]:
    d = load_json_config("modes.json")["default"]
    return d["context_enabled"], d["duckdb_enabled"]


def mode_for(context_enabled: bool, duckdb_enabled: bool) -> Mode:
    # Exact-type check: the API already rejects non-bools, this guards internal callers too.
    if type(context_enabled) is not bool or type(duckdb_enabled) is not bool:
        raise TypeError("context_enabled and duckdb_enabled must be bool")
    for mode in all_modes():
        if mode.context_enabled is context_enabled and mode.duckdb_enabled is duckdb_enabled:
            return mode
    raise LookupError("modes.json does not define this flag combination")


def mode_by_id(mode_id: str) -> Mode:
    for mode in all_modes():
        if mode.id == mode_id:
            return mode
    raise LookupError(mode_id)
