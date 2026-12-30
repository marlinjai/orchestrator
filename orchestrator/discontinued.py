"""Refuse operator config that still names a discontinued provider.

Mercury (Inception) was the only non-Anthropic executor. Inception shut the API
down on 2026-12-28 and the provider was removed. A config that still names it is
stopped with this message: it never silently runs on Claude instead, which would
credit a Claude result to a model the operator did not get.

Leaf module (stdlib only), so both the executor config and the repo registry can
use it without an import cycle.
"""

from __future__ import annotations

from pathlib import Path

_MODEL_KEYS = frozenset({"provider", "model", "model_id"})


class DiscontinuedProviderError(ValueError):
    """An operator config names a provider or model that no longer exists."""


def reject_discontinued(data: object, source: Path, where: str = "") -> None:
    """Raise DiscontinuedProviderError if any ``provider`` / ``model`` /
    ``model_id`` value in the parsed TOML ``data`` names Inception or a Mercury
    model. ``source`` and the key path go into the message."""
    if isinstance(data, list):
        for item in data:
            reject_discontinued(item, source, where)
        return
    if not isinstance(data, dict):
        return
    for key, value in data.items():
        path = f"{where}.{key}" if where else str(key)
        if key in _MODEL_KEYS and isinstance(value, str):
            name = value.strip().lower()
            if name == "inception" or "mercury" in name:
                raise DiscontinuedProviderError(
                    f"{path} = {value!r} in {source}: Mercury was discontinued (Inception shut "
                    "its API down on 2026-12-28). Remove this entry to run on Claude."
                )
        else:
            reject_discontinued(value, source, path)
