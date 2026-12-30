"""Tests for the per-role executor seam (executor.py): default-to-Claude
resolution, config validation and recon telemetry."""

import pytest

from orchestrator.discontinued import DiscontinuedProviderError
from orchestrator.executor import (
    CLAUDE_MODEL_ID,
    ReconFindings,
    load_executor_config,
    record_recon,
    resolve_executor,
)
from orchestrator.state import State


# --------------------------------------------------------------------------- #
# default-to-Claude resolution (config-free == single-model behavior)
# --------------------------------------------------------------------------- #


def test_resolve_executor_defaults_every_role_to_claude(tmp_path):
    """With no config file, every role resolves to Claude on subscription auth,
    with no cost ceiling -- byte-for-byte the current single-model behavior."""
    missing = tmp_path / "nope.toml"
    for role in ("worker", "recon", "planner", "anything-else"):
        prof = resolve_executor(role, config_path=missing)
        assert prof.model_id == CLAUDE_MODEL_ID
        assert prof.is_claude is True
        assert prof.auth_mode == "subscription"
        assert prof.role == role


def test_load_executor_config_missing_file_is_empty(tmp_path):
    assert load_executor_config(tmp_path / "nope.toml") == {}


def test_load_executor_config_section_absent_is_empty(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[marlin_proxy]\nmode = "off"\n')
    assert load_executor_config(p) == {}


def test_load_executor_config_rejects_bad_auth_mode(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[executors.recon]\nauth_mode = "turbo"\n')
    with pytest.raises(ValueError, match="auth_mode"):
        load_executor_config(p)


def test_load_executor_config_rejects_empty_model_id(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[executors.recon]\nmodel_id = ""\n')
    with pytest.raises(ValueError, match="model_id"):
        load_executor_config(p)


def test_load_executor_config_rejects_non_table_role(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[executors]\nrecon = "claude"\n')
    with pytest.raises(ValueError, match="must be a table"):
        load_executor_config(p)


def test_load_executor_config_malformed_toml_fails_loud(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[executors.recon\nmodel_id = ")
    with pytest.raises(ValueError, match="malformed"):
        load_executor_config(p)


def test_removed_cost_ceiling_is_rejected_loudly(tmp_path):
    """cost_ceiling_usd was parsed but never enforced; it is now refused at load
    so an operator never believes a per-role ceiling is protecting them."""
    p = tmp_path / "config.toml"
    p.write_text("[executors.recon]\ncost_ceiling_usd = 0.50\n")
    with pytest.raises(ValueError, match="--max-cost-usd"):
        load_executor_config(p)


# --------------------------------------------------------------------------- #
# the discontinued Mercury provider is refused, never silently replaced
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "table",
    [
        'model_id = "mercury-2"\nprovider = "inception"\n',
        'provider = "inception"\n',
        'model_id = "mercury-2.5"\n',
        'model_id = "Mercury-2"\nprovider = "anthropic"\n',
        'model = "mercury-coder"\n',
    ],
)
@pytest.mark.parametrize("role", ["recon", "worker"])
def test_config_naming_mercury_is_refused_with_a_clear_message(tmp_path, role, table):
    p = tmp_path / "config.toml"
    p.write_text(f"[executors.{role}]\n{table}")
    with pytest.raises(DiscontinuedProviderError, match="Mercury was discontinued") as info:
        load_executor_config(p)
    assert f"executors.{role}." in str(info.value) and str(p) in str(info.value)


def test_executors_file_naming_mercury_is_refused(tmp_path, monkeypatch):
    overlay = tmp_path / "run-executors.toml"
    overlay.write_text('[executors.worker]\nmodel_id = "mercury-2"\nprovider = "inception"\n')
    monkeypatch.setenv("ORCHESTRATOR_EXECUTORS_FILE", str(overlay))
    with pytest.raises(ValueError, match="Mercury was discontinued"):
        resolve_executor("worker")


def test_reasoning_effort_is_no_longer_supported(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[executors.worker]\nreasoning_effort = "low"\n')
    with pytest.raises(ValueError, match="reasoning_effort is not supported"):
        load_executor_config(p)


# --------------------------------------------------------------------------- #
# time_to_verified_result telemetry (logged, never gated)
# --------------------------------------------------------------------------- #


def test_record_recon_writes_logged_telemetry_to_state():
    state = State(task_id="t", goal="g")
    findings = ReconFindings(
        question="q",
        findings="f",
        executor="claude",
        model_id=CLAUDE_MODEL_ID,
        elapsed_ms=1234,
        ok=True,
    )
    record_recon(state, findings)
    assert state.last_recon is not None
    assert state.last_recon.executor == "claude"
    assert state.last_recon.model_id == CLAUDE_MODEL_ID
    assert state.last_recon.elapsed_ms == 1234
    assert state.last_recon.ok is True


def test_record_recon_survives_round_trip(tmp_path):
    from orchestrator.state import load_state, save_state

    state = State(task_id="t", goal="g")
    record_recon(
        state,
        ReconFindings(
            question="q",
            findings="f",
            executor="claude",
            model_id=CLAUDE_MODEL_ID,
            elapsed_ms=5,
            ok=True,
        ),
    )
    path = tmp_path / "state.json"
    save_state(path, state)
    reloaded = load_state(path)
    assert reloaded.last_recon is not None
    assert reloaded.last_recon.executor == "claude"
    assert reloaded.last_recon.elapsed_ms == 5



def test_executors_file_overlays_one_role_per_run(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text(
        '[executors.recon]\nmodel_id = "claude-haiku"\nprovider = "anthropic"\n'
    )
    overlay = tmp_path / "run-executors.toml"
    overlay.write_text('[executors.worker]\nmodel_id = "claude-sonnet"\nprovider = "anthropic"\n')
    monkeypatch.setenv("ORCHESTRATOR_CONFIG_HOME", str(home))
    monkeypatch.setenv("ORCHESTRATOR_EXECUTORS_FILE", str(overlay))
    assert resolve_executor("worker").model_id == "claude-sonnet"
    assert resolve_executor("recon").model_id == "claude-haiku"  # config.toml still applies
    assert resolve_executor("planner").is_claude


def test_missing_executors_file_fails_loud(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_EXECUTORS_FILE", str(tmp_path / "nope.toml"))
    with pytest.raises(ValueError, match="missing file"):
        resolve_executor("worker")
