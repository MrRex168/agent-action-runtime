from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class ExecutionStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"
    DENIED = "denied"
    APPROVAL_REQUIRED = "approval_required"
    NEEDS_REVIEW = "needs_review"


class ApprovalDecision(str, Enum):
    APPROVE = "approve"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    invocation_id: str
    action_id: str
    arguments_digest: str


@dataclass(frozen=True, slots=True)
class Approval:
    decision: ApprovalDecision
    by: str | None = None
    reason: str | None = None
    request: ApprovalRequest | None = None
    expires_at: float | None = None


class ReconciliationOutcome(str, Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """Evidence for the original operation from an application-owned lookup."""

    outcome: ReconciliationOutcome
    final: bool = False
    evidence_timestamp: str | None = None
    provider_version: str | int | None = None
    provider_position: str | int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "outcome", ReconciliationOutcome(self.outcome))
        if type(self.final) is not bool:
            raise TypeError("reconciliation finality must be a boolean")


@dataclass(frozen=True, slots=True)
class Attempt:
    number: int
    executed: bool
    verified: bool | None = None
    error: str | None = None
    reconciled: bool | None = None
    reconciliation_error: str | None = None
    reconciliation: ReconciliationResult | None = None


@dataclass(frozen=True, slots=True)
class ExecutionReceipt:
    action: str
    status: ExecutionStatus
    attempts: int
    duration_ms: float
    result: Any = None
    verified: bool | None = None
    recovery: str | None = None
    approval: Approval | None = None
    error: str | None = None
    history: tuple[Attempt, ...] = ()
    operation_id: str | None = None
