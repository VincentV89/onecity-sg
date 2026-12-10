"""R01 truth table and immutable RunConfig (T02/T03 unit level)."""

import dataclasses

import pytest
from onecity_core.modes import all_modes, default_flags, mode_for
from onecity_core.releases import release_from_manifest
from onecity_core.runconfig import RunConfig, resolve_run_config


@pytest.mark.parametrize(
    "ctx,duck,mode,discovery,engine",
    [
        (False, False, "A", "glue_bm25", "Athena engine version 3"),
        (True, False, "B", "aws_context", "Athena engine version 3"),
        (False, True, "C", "glue_bm25", "DuckDB"),
        (True, True, "D", "aws_context", "DuckDB"),
    ],
)
def test_truth_table(ctx, duck, mode, discovery, engine, settings, fixture_manifest):
    m = mode_for(ctx, duck)
    assert (m.id, m.discovery, m.engine) == (mode, discovery, engine)
    cfg = resolve_run_config(
        context_enabled=ctx,
        duckdb_enabled=duck,
        release=release_from_manifest(fixture_manifest),
        settings=settings,
        execution_kind="interactive",
    )
    assert (cfg.context_enabled, cfg.duckdb_enabled, cfg.mode_id) == (ctx, duck, mode)
    assert cfg.workgroup == (settings.workgroup_duckdb if duck else settings.workgroup_v3)


def test_default_is_both_on():
    assert default_flags() == (True, True)
    assert len(all_modes()) == 4


def test_mode_for_rejects_truthy_non_bools():
    with pytest.raises(TypeError):
        mode_for(1, True)
    with pytest.raises(TypeError):
        mode_for("true", False)


def test_run_config_is_frozen_and_tamper_evident(settings, fixture_manifest):
    cfg = resolve_run_config(
        context_enabled=True,
        duckdb_enabled=False,
        release=release_from_manifest(fixture_manifest),
        settings=settings,
        execution_kind="interactive",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.duckdb_enabled = True  # type: ignore[misc]
    rec = cfg.to_record()
    assert RunConfig.from_record(rec) == cfg
    rec["duckdb_enabled"] = True
    with pytest.raises(ValueError):
        RunConfig.from_record(rec)


def test_common_settings_identical_across_modes(settings, fixture_manifest):
    rel = release_from_manifest(fixture_manifest)
    hashes = {
        resolve_run_config(
            context_enabled=c,
            duckdb_enabled=d,
            release=rel,
            settings=settings,
            execution_kind="compare_child",
            requested_at="t",
        ).to_record()["common_settings_hash"]
        for c in (False, True)
        for d in (False, True)
    }
    assert len(hashes) == 1
