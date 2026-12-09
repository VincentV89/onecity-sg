"""Operator CLI: `python -m onecity_api.admin kill-switch on|off|status` (uses ONECITY_STORE/ONECITY_TABLE)."""

from __future__ import annotations

import sys

from onecity_core.settings import load_settings
from onecity_core.store import build_store


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2 or args[0] != "kill-switch" or args[1] not in {"on", "off", "status"}:
        print("usage: python -m onecity_api.admin kill-switch on|off|status")
        return 2
    store = build_store(load_settings())
    if args[1] != "status":
        store.set_flag("kill_switch", args[1] == "on")
    print(f"kill_switch={'on' if store.get_flag('kill_switch') else 'off'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
