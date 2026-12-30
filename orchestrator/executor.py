"""Per-role executor profiles.

This is the per-role model routing SEAM. It is NOT a model registry and NOT a
set of provider adapters (the roadmap's named #1 scope-creep risk).

``ExecutorProfile`` + ``resolve_executor(role)``: an operator-owned mapping from
a ROLE (``worker`` / ``recon`` / ``planner`` / ...) to a model + provider + auth
mode. Config lives in ``~/.config/orchestrator/config.toml`` under
``[executors.<role>]``, the same operator-owned, never-goal-authored trust
posture as the Marlin Proxy config. With NO config, every role resolves to
Claude (``CLAUDE_MODEL_ID`` + subscription auth). Call sites speak in ROLES;
model names never leak into them (the roadmap's "skills speak in roles" rule).

Anthropic is currently the only provider. A config naming the discontinued
Mercury provider is refused (see ``discontinued.py``).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, get_args

from orchestrator.discontinued import reject_discontinued
from orchestrator.worker import AuthMode


# The providers an executor profile may name. Explicit, validated at load:
# provider is NEVER inferred from model-id string patterns (an Anthropic
# id-shape change must not silently reroute a role).
Provider = Literal["anthropic"]


# The default Claude model id. Every role resolves to this when no executor is
# configured, so a config-free run is the current single-model behavior exactly.
# This is the ONE place the default model name lives; call sites speak in roles.
CLAUDE_MODEL_ID = "claude-opus-4-8"

# The canonical role names the orchestrator routes by. New roles can be added
# here as the plan grows; they all default to Claude until an operator config
# points one at another model.
KNOWN_ROLES: frozenset[str] = frozenset({"worker", "recon", "planner"})

# Context window per provider (tokens). The session-refresh ("token watcher")
# threshold is a fraction of it, see handover_threshold.
DEFAULT_CONTEXT_WINDOWS: dict[str, int] = {"anthropic": 200_000}
HANDOVER_WINDOW_FRACTION = 0.7


def handover_threshold(profile: "ExecutorProfile", configured: int) -> int:
    """The context size at which the Worker's session is handed over to a fresh
    one: the operator's ``context_handover_tokens`` capped at 70 percent of the
    Worker model's window (design section 6.3, the M9 token watcher). A
    non-positive configured value disables proactive handover (returns 0)."""
    if configured <= 0:
        return 0
    return min(configured, int(profile.context_window * HANDOVER_WINDOW_FRACTION))


# A per-run executor overlay, set by an OPERATOR process (the Agentic OS worker
# routes a tenant's `sprint` rule to the Worker model this way): its
# [executors.<role>] tables replace those of config.toml for the run, while
# config.toml's other sections and repos.toml (the held-out verifiers) stay in
# force. Environment, not goal frontmatter: a goal file can never set it.
EXECUTORS_FILE_ENV = "ORCHESTRATOR_EXECUTORS_FILE"


def _config_home() -> Path:
    override = os.environ.get("ORCHESTRATOR_CONFIG_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "orchestrator"


@dataclass(frozen=True)
class ExecutorProfile:
    """Which model, provider and auth a given ROLE runs on.

    ``role`` is the routing key (``worker`` / ``recon`` / ``planner`` / ...).
    ``model_id`` is the model string. ``auth_mode`` reuses the Worker's existing
    ``AuthMode`` (``subscription`` keeps Claude on the flat login; ``api_key``
    bills the metered API -- the same load-bearing billing switch). Dollar
    ceilings are run-level (``--max-cost-usd``), not per role.

    ``is_claude`` is the judge-path invariant: the Worker and both Proxies must
    keep running Claude (their integrity is the whole trust model), so callers
    assert ``resolve_executor(<judge role>).is_claude``.
    """

    role: str
    model_id: str
    auth_mode: AuthMode = "subscription"
    provider: Provider = "anthropic"
    # The model's context window in tokens; None means the provider default
    # (DEFAULT_CONTEXT_WINDOWS). Operator-overridable in [executors.<role>].
    context_window_tokens: int | None = None

    @property
    def context_window(self) -> int:
        return self.context_window_tokens or DEFAULT_CONTEXT_WINDOWS[self.provider]

    @property
    def is_claude(self) -> bool:
        return self.provider == "anthropic" and self.model_id == CLAUDE_MODEL_ID


def _claude_profile(role: str) -> ExecutorProfile:
    """The default profile for any role: Claude on subscription auth.
    A config-free run resolves every role to this, so behavior is unchanged."""
    return ExecutorProfile(role=role, model_id=CLAUDE_MODEL_ID, auth_mode="subscription")


def _coerce_profile(role: str, raw: dict) -> ExecutorProfile:
    """Build an ExecutorProfile from a ``[executors.<role>]`` table. A malformed
    value fails loud (ValueError) so a misconfigured executor never silently
    resolves to a surprise model."""
    model_id = raw.get("model_id", CLAUDE_MODEL_ID)
    if not isinstance(model_id, str) or not model_id.strip():
        raise ValueError(f"executor[{role}].model_id must be a non-empty string")

    auth_mode = raw.get("auth_mode", "subscription")
    if auth_mode not in get_args(AuthMode):
        raise ValueError(
            f"executor[{role}].auth_mode must be one of {get_args(AuthMode)}, got {auth_mode!r}"
        )

    if "cost_ceiling_usd" in raw:
        # Removed in E3: a per-role ceiling was parsed but never enforced, and
        # dead safety-looking config is worse than none. Rejected loudly so an
        # operator who set it does not believe a ceiling is protecting them.
        raise ValueError(
            f"executor[{role}].cost_ceiling_usd is no longer supported (it was never "
            "enforced); use the run-level `orchestrator start --max-cost-usd` cap"
        )

    model_id = model_id.strip()

    provider = raw.get("provider")
    if provider is None:
        # Explicit-provider rule: only the default Claude model may omit it.
        # Anything else must name its provider so routing is never inferred
        # from model-id string shapes.
        if model_id != CLAUDE_MODEL_ID:
            raise ValueError(
                f"executor[{role}].provider is required for non-default model "
                f"{model_id!r} (one of {get_args(Provider)}); provider is never "
                "inferred from the model id"
            )
        provider = "anthropic"
    if provider not in get_args(Provider):
        raise ValueError(
            f"executor[{role}].provider must be one of {get_args(Provider)}, got {provider!r}"
        )
    window = raw.get("context_window_tokens")
    if window is not None and (isinstance(window, bool) or not isinstance(window, int) or window < 1000):
        raise ValueError(
            f"executor[{role}].context_window_tokens must be an integer >= 1000, got {window!r}"
        )

    if "reasoning_effort" in raw:
        raise ValueError(f"executor[{role}].reasoning_effort is not supported; remove it")

    return ExecutorProfile(
        role=role,
        model_id=model_id,
        auth_mode=auth_mode,  # type: ignore[arg-type]
        provider=provider,  # type: ignore[arg-type]
        context_window_tokens=window,
    )


def load_executor_config(path: Path | None = None) -> dict[str, ExecutorProfile]:
    """Load the ``[executors]`` section from config.toml. Returns a (possibly
    empty) mapping of role -> ExecutorProfile for the roles the operator pinned.

    Absent file / section => empty mapping (every role then defaults to Claude).
    A malformed value raises ValueError so misconfiguration fails loud. This is
    operator-owned config, NOT goal frontmatter and NOT a per-repo registry
    field: a goal file can never point a role at a non-Claude model.
    """
    cfg_path = path if path is not None else _config_home() / "config.toml"
    profiles = _read_executors(cfg_path) if cfg_path.exists() else {}
    if path is None:
        overlay = os.environ.get(EXECUTORS_FILE_ENV)
        if overlay:
            overlay_path = Path(overlay).expanduser()
            if not overlay_path.exists():
                raise ValueError(f"{EXECUTORS_FILE_ENV} points at a missing file: {overlay_path}")
            profiles.update(_read_executors(overlay_path))
    return profiles


def _read_executors(cfg_path: Path) -> dict[str, ExecutorProfile]:
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"config file malformed: {cfg_path}: {e}") from e
    reject_discontinued(data, cfg_path)

    section = data.get("executors", {})
    if not isinstance(section, dict):
        raise ValueError(f"[executors] must be a table in {cfg_path}")

    profiles: dict[str, ExecutorProfile] = {}
    for role, raw in section.items():
        if not isinstance(raw, dict):
            raise ValueError(f"[executors.{role}] must be a table in {cfg_path}")
        profiles[role] = _coerce_profile(role, raw)
    return profiles


def resolve_executor(role: str, *, config_path: Path | None = None) -> ExecutorProfile:
    """Resolve the ExecutorProfile for ``role``.

    DEFAULTS every role to Claude (``CLAUDE_MODEL_ID`` + subscription auth) when
    nothing is configured, so a config-free run is the current single-model
    behavior exactly. An operator config under ``[executors.<role>]`` overrides
    the default for that role only. A malformed config fails loud.
    """
    profiles = load_executor_config(config_path)
    return profiles.get(role, _claude_profile(role))


# --------------------------------------------------------------------------- #
# read-only recon telemetry
# --------------------------------------------------------------------------- #


@dataclass
class ReconFindings:
    """Structured result of a reconnaissance question.

    ``executor`` records which executor actually served the role and
    ``elapsed_ms`` the wall-clock (the ``time_to_verified_result`` hook). These
    are LOGGED telemetry, never a gate input.
    """

    question: str
    findings: str
    executor: str
    model_id: str
    elapsed_ms: int
    ok: bool = True
    error: str | None = None


_EXECUTOR_PROVIDER = {"claude": "anthropic"}
_PROVIDER_EXECUTOR = {v: k for k, v in _EXECUTOR_PROVIDER.items()}


def executor_label(profile: ExecutorProfile) -> str:
    """The short executor name telemetry records (``claude``), derived from the
    profile's explicit provider, never from the model id."""
    return _PROVIDER_EXECUTOR[profile.provider]


def record_recon(state, findings: ReconFindings) -> None:
    """Write the recon telemetry onto ``state`` as an ``ExecutorRecord`` (the
    ``time_to_verified_result`` hook): appended to ``state.executor_records``
    and pointed at by ``state.last_recon``. Imported lazily to keep executor.py
    a leaf that ``state.py`` could import without a cycle. Logged only, never a
    gate input.

    A recon is an SDK query of unknown call count, so it carries no per-call
    rows rather than a fabricated one.
    """
    from orchestrator.state import ExecutorRecord

    record = ExecutorRecord.build(
        role="recon",
        executor=findings.executor,
        provider=_EXECUTOR_PROVIDER.get(findings.executor, "anthropic"),
        model_id=findings.model_id,
        elapsed_ms=findings.elapsed_ms,
        ok=findings.ok,
        findings=findings.findings,
        iteration=getattr(state, "iteration", None),
    )
    state.executor_records.append(record)
    state.last_recon = record
