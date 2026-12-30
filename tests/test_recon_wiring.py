"""Tests for the orchestrator-level recon call site (run_recon) and the
judge-path invariant: the Worker, Decision Proxy, and Marlin Proxy stay on
Claude regardless of any per-role executor config.
"""

import inspect

import pytest

from orchestrator import marlin_proxy, proxy, worker
from orchestrator.executor import CLAUDE_MODEL_ID
from orchestrator.orchestrator import run_recon
from orchestrator.state import State


async def test_run_recon_defaults_to_claude_and_records_telemetry(tmp_path, monkeypatch):
    """No config => run_recon uses the Claude path (stubbed, no SDK), and writes
    the time_to_verified_result telemetry onto state.last_recon."""
    p = tmp_path / "nope.toml"
    state = State(task_id="t", goal="g")

    async def fake_claude(question):
        return "claude recon: 4 hits"

    monkeypatch.setattr("orchestrator.orchestrator._claude_recon", fake_claude)

    findings = await run_recon("scan for foo", state=state, config_path=p)
    assert findings.executor == "claude"
    assert findings.model_id == CLAUDE_MODEL_ID
    assert findings.findings == "claude recon: 4 hits"
    assert state.last_recon is not None
    assert state.last_recon.executor == "claude"
    assert state.last_recon.ok is True


async def test_run_recon_refuses_a_mercury_config_instead_of_running_on_claude(tmp_path, monkeypatch):
    p = tmp_path / "config.toml"
    p.write_text('[executors.recon]\nmodel_id = "mercury-2"\nprovider = "inception"\n')

    async def fake_claude(question):
        raise AssertionError("must not run")

    monkeypatch.setattr("orchestrator.orchestrator._claude_recon", fake_claude)
    state = State(task_id="t", goal="g")
    with pytest.raises(ValueError, match="Mercury was discontinued"):
        await run_recon("scan", state=state, config_path=p)
    assert state.last_recon is None


def test_decision_proxy_hardcodes_claude_no_executor_lookup():
    """The Decision Proxy must never resolve a per-role executor: it always runs
    on Claude (the SDK default). Asserting the source does not reach into the
    executor seam keeps the judge path Claude-only."""
    src = inspect.getsource(proxy.run_proxy_decision)
    assert "resolve_executor" not in src


def test_marlin_proxy_hardcodes_claude_no_executor_lookup():
    src = inspect.getsource(marlin_proxy.run_marlin_decision)
    assert "resolve_executor" not in src


def test_worker_options_do_not_route_through_a_foreign_model():
    """build_worker_options never sets a non-Claude model: the Worker stays on
    the Claude SDK session. (The foreign-key denylist already scrubs provider
    keys; the executor seam must not reintroduce one on the Worker path.)"""
    src = inspect.getsource(worker.build_worker_options)
    assert "resolve_executor" not in src
