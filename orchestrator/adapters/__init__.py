"""Executor adapters: concrete providers behind the ports in orchestrator/ports.py.

Selection is a small literal table keyed by provider, NOT a plugin registry (the
spec's named #1 scope-creep risk). An unknown provider fails loud at resolve
time (startup), never at turn time.
"""

from __future__ import annotations

from dataclasses import replace

from orchestrator.executor import CLAUDE_MODEL_ID, ExecutorProfile
from orchestrator.ports import WorkerAdapter


def resolve_worker_adapter(profile: ExecutorProfile, *, claude_options) -> WorkerAdapter:
    """Resolve the worker adapter for an executor profile, at startup.

    - ``anthropic``: the Claude Agent SDK adapter. ``claude_options`` is the
      ``ClaudeAgentOptions`` built by ``build_worker_options`` (typed loosely to
      keep this module SDK-import-free). A non-default Anthropic ``model_id`` is
      pinned onto the options; the default profile leaves them untouched
      (byte-for-byte pre-port).
    - anything else: refused.

    Every refusal is a ``ValueError`` here, before any Worker turn runs. A future
    non-Claude adapter must run only behind a held-out verifier (the E4 gate in
    docs/plans/2026-07-24-hexagonal-executor-ports.md).
    """
    if profile.provider == "anthropic":
        from orchestrator.adapters.claude_worker import ClaudeWorkerAdapter

        if profile.model_id != CLAUDE_MODEL_ID:
            claude_options = replace(claude_options, model=profile.model_id)
        return ClaudeWorkerAdapter(claude_options)
    raise ValueError(
        f"no worker adapter for provider {profile.provider!r} (model {profile.model_id!r})"
    )
