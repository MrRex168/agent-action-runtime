import json
import time
from dataclasses import asdict

import pytest

from action_runtime import (
    Approval,
    ApprovalDecision,
    ExecutionReceipt,
    ExecutionStatus,
    action,
    execute,
    execute_with_operation_id,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("committed", [True, False])
async def test_saved_receipt_retains_correlation_after_lost_response(committed: bool) -> None:
    posts = []
    records = {}
    lookups = []

    def reconcile(*, operation_id: str) -> bool:
        lookups.append(operation_id)
        return operation_id in records

    @action(retries=2, reconcile=reconcile)
    def write(*, operation_id: str) -> None:
        posts.append(operation_id)
        if committed:
            records[operation_id] = "written"
        raise ConnectionError("response lost")

    correlation_id = "  Run/Ω-001  "
    business_args = {"operation_id": "provider-write-1"}
    receipt = await execute_with_operation_id(write, correlation_id, **business_args)
    saved = json.dumps(asdict(receipt))
    del receipt, business_args, correlation_id
    restored = json.loads(saved)

    assert restored["status"] == ("success" if committed else "needs_review")
    assert restored["result"] is None
    assert restored["attempts"] == 1
    assert restored["history"][0]["reconciled"] is committed
    assert restored["operation_id"] == "  Run/Ω-001  "
    assert posts == ["provider-write-1"]
    assert lookups == ["provider-write-1"]
    assert len(records) == int(committed)


@pytest.mark.asyncio
async def test_approval_uses_business_arguments_independently_of_correlation() -> None:
    calls = []

    @action(permission="ask", approval_validator=lambda candidate: candidate == issued)
    def write(*, operation_id: str) -> None:
        calls.append(operation_id)

    issued = Approval(
        ApprovalDecision.APPROVE,
        request=write.approval_request(operation_id="provider-write-1"),
        expires_at=time.time() + 60,
    )
    pending = await execute_with_operation_id(write, "pending", operation_id="provider-write-1")
    denied = await execute_with_operation_id(
        write, "denied", operation_id="changed", approval=issued,
    )
    approved = await execute_with_operation_id(
        write, "accepted", operation_id="provider-write-1", approval=issued,
    )

    for receipt, status, expected_id in (
        (pending, ExecutionStatus.APPROVAL_REQUIRED, "pending"),
        (denied, ExecutionStatus.DENIED, "denied"),
        (approved, ExecutionStatus.SUCCESS, "accepted"),
    ):
        restored = json.loads(json.dumps(asdict(receipt)))
        assert restored["status"] == status.value
        assert restored["operation_id"] == expected_id
    assert approved.approval == issued
    assert calls == ["provider-write-1"]


@pytest.mark.asyncio
async def test_failed_receipt_retains_correlation() -> None:
    @action(on_failure="fail", retry_safe=True)
    def read() -> None:
        raise ConnectionError("unavailable")

    receipt = await execute_with_operation_id(read, "failed-read")
    restored = json.loads(json.dumps(asdict(receipt)))
    assert restored["status"] == "failed"
    assert restored["operation_id"] == "failed-read"


@pytest.mark.asyncio
async def test_ordinary_execute_still_forwards_operation_id() -> None:
    @action()
    def read(*, operation_id: str) -> str:
        return operation_id

    receipt = await execute(read, operation_id="business-id")
    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result == "business-id"
    assert receipt.operation_id is None
    assert ExecutionReceipt("read", ExecutionStatus.SUCCESS, 1, 0).operation_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("operation_id", "error"), [
    ("", ValueError), (" \t ", ValueError), (None, TypeError), (123, TypeError),
])
async def test_invalid_correlation_is_rejected_before_invocation(operation_id, error) -> None:
    @action()
    def write() -> None:
        pytest.fail("invalid correlation reached the action")

    with pytest.raises(error, match="operation_id"):
        await execute_with_operation_id(write, operation_id)
