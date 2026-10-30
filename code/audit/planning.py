"""Deterministic planning constants and helpers."""

from typing import Any

from .engine import OPERATION_ORDER, PHASE_ORDER, Observation


def step(phase: str, item: Observation, operation: str, state: str, evidence_id: str) -> dict[str, Any]:
    return {
        "step_no": 0,
        "phase": phase,
        "system_id": item.system_id,
        "resource_id": item.resource_id,
        "operation": operation,
        "state": state,
        "evidence_id": evidence_id,
    }


__all__ = ["OPERATION_ORDER", "PHASE_ORDER", "step"]
