"""Shared response schemas for the free-compat data path."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class CompatResult:
    """Internal result envelope used by free-compat adapters and clients."""

    data: Any
    provider_breakdown: dict[str, str]
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


def ensure_warnings(*warning_groups: list[str] | tuple[str, ...] | None) -> list[str]:
    """Return a stable de-duplicated warning list."""

    seen: set[str] = set()
    output: list[str] = []
    for group in warning_groups:
        if not group:
            continue
        for warning in group:
            if warning and warning not in seen:
                seen.add(warning)
                output.append(warning)
    return output
