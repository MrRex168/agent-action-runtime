import asyncio
import json
import time
from dataclasses import asdict

import pytest

from action_runtime import (
    Approval,
    ApprovalDecision,
    Attempt,
    ExecutionStatus,
    ReconciliationOutcome,
    ReconciliationResult,
    action,
    execute,
    execute_with_operation_id,
)


@pytest.mark.asyncio
async def test_delayed_commit_survives_client_timeout_without_replay(monkeypatch) -> None:
    loop = asyncio.get_running_loop()
    now = 0.0
    monkeypatch.setattr(loop, "time", lambda: now)
    requested = asyncio.Event()
    committed = asyncio.Event()
    records = []
    requests = []
    lookups = []

    def commit(operation_id: str) -> None:
        records.append(operation_id)
        committed.set()

    def reconcile(operation_id: str) -> ReconciliationResult:
        lookups.append(loop.time())
        outcome = (
            ReconciliationOutcome.FOUND if operation_id in records
            else ReconciliationOutcome.NOT_FOUND
        )
        return ReconciliationResult(
            outcome, evidence_timestamp="2026-01-01T00:00:00Z", provider_position=42,
        )

    @action(timeout=0.1, retry_safe=True, retries=1, reconcile=reconcile)
    async def write(operation_id: str) -> None:
        requests.append(operation_id)
        # The simulated provider owns this timer and receives no client cancellation.
        loop.call_later(1.0, commit, operation_id)
        requested.set()
        await committed.wait()

    invocation = asyncio.create_task(execute_with_operation_id(write, "op-1", "op-1"))
    try:
        await requested.wait()
        now = 0.1
        for _ in range(20):
            if invocation.done():
                break
            await asyncio.sleep(0)
        assert invocation.done(), "non-final evidence must not start a second timed attempt"
        receipt = invocation.result()

        assert lookups == [0.1]
        assert receipt.status is ExecutionStatus.NEEDS_REVIEW
        assert receipt.attempts == 1
        assert receipt.error == "TimeoutError: action exceeded 0.1s timeout"
        assert receipt.operation_id == "op-1"
        assert records == []
        assert receipt.history[0].reconciliation == ReconciliationResult(
            ReconciliationOutcome.NOT_FOUND,
            evidence_timestamp="2026-01-01T00:00:00Z",
            provider_position=42,
        )

        now = 1.0
        await committed.wait()
        assert requests == records == ["op-1"]
    finally:
        if not invocation.done():
            invocation.cancel()
            await asyncio.gather(invocation, return_exceptions=True)


@pytest.mark.asyncio
async def test_found_evidence_preserves_approval_and_correlation_in_saved_receipt() -> None:
    evidence = ReconciliationResult(
        ReconciliationOutcome.FOUND,
        evidence_timestamp="2026-01-01T00:00:00Z",
        provider_version="generation-3",
        provider_position=12,
    )
    writes = []

    async def reconcile(key: str) -> ReconciliationResult:
        assert writes == [key]
        return evidence

    @action(permission="ask", approval_validator=lambda supplied: supplied == approved,
            reconcile=reconcile)
    def write(key: str) -> None:
        writes.append(key)
        raise ConnectionError("response lost")

    approved = Approval(
        ApprovalDecision.APPROVE, request=write.approval_request("key"),
        expires_at=time.time() + 60,
    )
    receipt = await execute_with_operation_id(write, "operation-1", "key", approval=approved)

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result is None
    assert receipt.verified is True
    assert receipt.approval == approved
    assert receipt.history[0].reconciled is True
    assert receipt.history[0].reconciliation is evidence
    saved = json.loads(json.dumps(asdict(receipt)))
    assert saved["operation_id"] == "operation-1"
    assert saved["history"][0]["reconciliation"] == {
        "outcome": "found", "final": False, "evidence_timestamp": "2026-01-01T00:00:00Z",
        "provider_version": "generation-3", "provider_position": 12,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("policy", "retry_safe", "attempts", "status", "recovery"), [
    ("retry", True, 2, ExecutionStatus.FAILED, "retry"),
    ("retry", False, 1, ExecutionStatus.NEEDS_REVIEW, "escalate"),
    ("fail", False, 1, ExecutionStatus.NEEDS_REVIEW, "escalate"),
    ("fail", True, 1, ExecutionStatus.FAILED, "fail"),
    ("escalate", True, 1, ExecutionStatus.NEEDS_REVIEW, "escalate"),
])
async def test_final_negative_respects_configured_recovery(policy, retry_safe, attempts, status, recovery):
    evidence = ReconciliationResult(ReconciliationOutcome.NOT_FOUND, final=True)

    @action(on_failure=policy, retries=1, retry_safe=retry_safe, reconcile=lambda: evidence)
    def write() -> None:
        raise ConnectionError("not committed")

    receipt = await execute(write)
    assert receipt.status is status
    assert receipt.recovery == recovery
    assert receipt.attempts == attempts
    assert all(item.reconciliation == evidence and item.reconciled is False for item in receipt.history)


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence", [
    ReconciliationResult(ReconciliationOutcome.NOT_FOUND, evidence_timestamp="2099-01-01T00:00:00Z"),
    ReconciliationResult(ReconciliationOutcome.UNKNOWN, final=True),
])
async def test_uncertain_structured_evidence_stops_even_with_retry_budget(evidence) -> None:
    @action(retries=2, retry_safe=True, reconcile=lambda: evidence)
    def write() -> None:
        raise ConnectionError("response lost")

    receipt = await execute(write)
    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.attempts == 1
    assert receipt.recovery == "escalate"
    assert receipt.history[0].reconciled is False
    assert receipt.history[0].reconciliation is evidence


@pytest.mark.asyncio
async def test_failed_lookup_stops_even_with_retry_budget() -> None:
    def reconcile() -> bool:
        raise TimeoutError("lookup timed out")

    @action(retries=2, retry_safe=True, reconcile=reconcile)
    def write() -> None:
        raise ConnectionError("response lost")

    receipt = await execute(write)
    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.attempts == 1
    assert receipt.history == (
        Attempt(1, True, error="ConnectionError: response lost", reconciled=False,
                reconciliation_error="TimeoutError: lookup timed out"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("found", "status", "attempts"), [
    (True, ExecutionStatus.SUCCESS, 1),
    (False, ExecutionStatus.NEEDS_REVIEW, 2),
])
async def test_legacy_callbacks_keep_receipt_fields_and_retry_budget(found, status, attempts) -> None:
    @action(retries=1, retry_safe=True, reconcile=lambda: found)
    def write() -> None:
        raise ConnectionError("response lost")

    receipt = await execute(write)
    assert receipt.status is status
    assert receipt.attempts == attempts
    assert receipt.verified is (True if found else None)
    assert all(item.reconciled is found and item.reconciliation is None for item in receipt.history)
