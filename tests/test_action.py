import asyncio
import time
from typing import Awaitable

import pytest

from action_runtime import (
    Action,
    Approval,
    ApprovalDecision,
    Attempt,
    ExecutionStatus,
    Permission,
    action,
    execute,
)


def test_action_decorator_creates_action() -> None:
    @action()
    def greet(name: str) -> str:
        return f"Hello, {name}"

    assert isinstance(greet, Action)
    assert greet.name == "greet"
    assert greet.config.permission is Permission.ALLOW
    assert greet("Ada") == "Hello, Ada"


def test_action_rejects_invalid_configuration() -> None:
    with pytest.raises(ValueError, match="timeout"):
        @action(timeout=0)
        def invalid() -> None:
            pass

    with pytest.raises(ValueError, match="retries"):
        @action(retries=-1)
        def also_invalid() -> None:
            pass

    with pytest.raises(ValueError):
        @action(permission="unknown")
        def unknown_permission() -> None:
            pass


@pytest.mark.asyncio
async def test_execute_sync_action_returns_success_receipt() -> None:
    @action()
    def add(a: int, b: int) -> int:
        return a + b

    receipt = await execute(add, 2, 3)

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result == 5
    assert receipt.attempts == 1
    assert receipt.error is None
    assert receipt.verified is None
    assert receipt.recovery is None
    assert receipt.history == (Attempt(number=1, executed=True),)


@pytest.mark.asyncio
async def test_execute_async_action_returns_success_receipt() -> None:
    @action()
    async def greet(name: str) -> str:
        return f"Hello, {name}"

    receipt = await execute(greet, "Ada")

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result == "Hello, Ada"


@pytest.mark.asyncio
async def test_denied_action_never_executes() -> None:
    called = False

    @action(permission="deny")
    def dangerous() -> None:
        nonlocal called
        called = True

    receipt = await execute(dangerous)

    assert receipt.status is ExecutionStatus.DENIED
    assert receipt.attempts == 0
    assert called is False


@pytest.mark.asyncio
async def test_ask_action_stops_before_execution() -> None:
    called = False

    @action(permission="ask")
    def send_email() -> None:
        nonlocal called
        called = True

    receipt = await execute(send_email)

    assert receipt.status is ExecutionStatus.APPROVAL_REQUIRED
    assert receipt.attempts == 0
    assert called is False


@pytest.mark.asyncio
async def test_execute_retries_then_succeeds() -> None:
    calls = 0

    @action(retries=1, retry_safe=True, verify=lambda result: result == "ok")
    def flaky() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary")
        return "ok"

    receipt = await execute(flaky)

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result == "ok"
    assert receipt.attempts == calls == 2
    assert receipt.error is None
    assert receipt.verified is True
    assert receipt.recovery is None
    assert receipt.history == (
        Attempt(number=1, executed=True, error="RuntimeError: temporary"),
        Attempt(number=2, executed=True, verified=True),
    )


@pytest.mark.asyncio
async def test_execute_stops_after_retry_budget() -> None:
    calls = 0

    @action(retries=2, retry_safe=True)
    def always_fails() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError(f"boom {calls}")

    receipt = await execute(always_fails)

    assert receipt.status is ExecutionStatus.FAILED
    assert receipt.attempts == 3
    assert calls == 3
    assert receipt.error == "RuntimeError: boom 3"
    assert receipt.result is None
    assert receipt.verified is None
    assert receipt.recovery == "retry"
    assert receipt.history == (
        Attempt(number=1, executed=True, error="RuntimeError: boom 1"),
        Attempt(number=2, executed=True, error="RuntimeError: boom 2"),
        Attempt(number=3, executed=True, error="RuntimeError: boom 3"),
    )


@pytest.mark.asyncio
async def test_async_timeout_is_retried() -> None:
    calls = 0

    @action(timeout=0.01, retries=1, retry_safe=True)
    async def slow() -> None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)

    receipt = await execute(slow)

    assert receipt.status is ExecutionStatus.FAILED
    assert receipt.attempts == 2
    assert calls == 2
    assert receipt.error is not None
    assert receipt.error.startswith("TimeoutError:")


@pytest.mark.asyncio
async def test_sync_timeout_is_rejected_before_execution() -> None:
    called = False

    @action(timeout=0.01)
    def sync_action() -> None:
        nonlocal called
        called = True

    receipt = await execute(sync_action)

    assert receipt.status is ExecutionStatus.FAILED
    assert receipt.attempts == 0
    assert called is False
    assert receipt.error is not None
    assert "async action" in receipt.error


@pytest.mark.asyncio
async def test_verifier_marks_success_as_verified() -> None:
    @action(verify=lambda result: result["status"] == "qualified")
    def update_crm() -> dict:
        return {"status": "qualified"}

    receipt = await execute(update_crm)

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.verified is True
    assert receipt.history[0].verified is True


@pytest.mark.asyncio
async def test_failed_verification_retries_then_succeeds() -> None:
    calls = 0

    @action(retries=1, retry_safe=True, verify=lambda result: result["ok"])
    def flaky_result() -> dict:
        nonlocal calls
        calls += 1
        return {"ok": calls == 2}

    receipt = await execute(flaky_result)

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.attempts == 2
    assert receipt.verified is True
    assert receipt.history[0].verified is False
    assert receipt.history[1].verified is True


@pytest.mark.asyncio
async def test_invocation_failure_does_not_reuse_previous_verification_result() -> None:
    class VerificationError(Exception):
        pass

    calls = 0

    @action(retries=1, retry_safe=True, verify=lambda result: False)
    def tool() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            return "unverified response"
        raise VerificationError("raised by the action")

    receipt = await execute(tool)

    assert receipt.status is ExecutionStatus.FAILED
    assert receipt.attempts == calls == 2
    assert receipt.result is None
    assert receipt.verified is None
    assert receipt.error == "VerificationError: raised by the action"
    assert receipt.recovery == "retry"
    assert receipt.history == (
        Attempt(
            number=1,
            executed=True,
            verified=False,
            error="VerificationError: verifier returned false",
        ),
        Attempt(number=2, executed=True, error=receipt.error),
    )


@pytest.mark.asyncio
async def test_fail_recovery_does_not_retry() -> None:
    calls = 0

    @action(retries=5, retry_safe=True, on_failure="fail")
    def broken() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("permanent")

    receipt = await execute(broken)

    assert receipt.status is ExecutionStatus.FAILED
    assert receipt.attempts == 1
    assert receipt.recovery == "fail"
    assert calls == 1


@pytest.mark.asyncio
async def test_escalation_returns_needs_review() -> None:
    @action(
        retries=3,
        verify=lambda result: result["message_id"] is not None,
        on_failure="escalate",
    )
    def send_email() -> dict:
        return {"message_id": None}

    receipt = await execute(send_email)

    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.attempts == 1
    assert receipt.verified is False
    assert receipt.recovery == "escalate"
    assert receipt.result == {"message_id": None}


@pytest.mark.asyncio
async def test_async_verifier_is_supported() -> None:
    async def verify_result(result: dict) -> bool:
        await asyncio.sleep(0)
        return result["ok"]

    @action(verify=verify_result)
    async def remote_action() -> dict:
        return {"ok": True}

    receipt = await execute(remote_action)

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.verified is True


@pytest.mark.asyncio
async def test_verifier_exception_is_recorded() -> None:
    def broken_verifier(result: object) -> bool:
        raise ValueError("bad verifier")

    @action(verify=broken_verifier, retry_safe=True, on_failure="fail")
    def tool() -> str:
        return "response"

    receipt = await execute(tool)

    assert receipt.status is ExecutionStatus.FAILED
    assert receipt.verified is False
    assert receipt.error == "VerificationError: ValueError: bad verifier"
    assert receipt.result == "response"
    assert receipt.attempts == 1
    assert receipt.recovery == "fail"
    assert receipt.history == (
        Attempt(number=1, executed=True, verified=False, error=receipt.error),
    )


@pytest.mark.asyncio
async def test_ask_action_executes_after_explicit_approval() -> None:
    calls = 0

    def validate(candidate: Approval) -> bool:
        return candidate == issued

    @action(permission="ask", approval_validator=validate)
    def send_email() -> str:
        nonlocal calls
        calls += 1
        return "sent"

    issued = Approval(
        ApprovalDecision.APPROVE,
        by="reviewer@example.com",
        request=send_email.approval_request(),
        expires_at=time.time() + 60,
    )
    receipt = await execute(send_email, approval=issued)

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result == "sent"
    assert receipt.attempts == 1
    assert receipt.approval is not None
    assert receipt.approval.decision is ApprovalDecision.APPROVE
    assert receipt.approval.by == "reviewer@example.com"
    assert calls == 1


@pytest.mark.asyncio
async def test_ask_action_denial_is_terminal() -> None:
    called = False

    @action(permission="ask")
    def delete_record() -> None:
        nonlocal called
        called = True

    receipt = await execute(
        delete_record,
        approval=Approval(
            ApprovalDecision.DENY,
            by="operator",
            reason="Customer record is protected",
        ),
    )

    assert receipt.status is ExecutionStatus.DENIED
    assert receipt.attempts == 0
    assert receipt.approval is None
    assert called is False


@pytest.mark.asyncio
async def test_string_approval_shorthand_cannot_authorize_execution() -> None:
    @action(permission="ask")
    async def publish() -> str:
        return "published"

    receipt = await execute(publish, approval="approve")

    assert receipt.status is ExecutionStatus.DENIED
    assert receipt.attempts == 0
    assert receipt.approval is None


@pytest.mark.asyncio
async def test_approval_cannot_bypass_deny_policy() -> None:
    called = False

    @action(permission="deny")
    def dangerous() -> None:
        nonlocal called
        called = True

    receipt = await execute(dangerous, approval="approve")

    assert receipt.status is ExecutionStatus.DENIED
    assert called is False


@pytest.mark.asyncio
async def test_approval_is_rejected_for_allow_action() -> None:
    called = False

    @action(permission="allow")
    def normal() -> None:
        nonlocal called
        called = True

    receipt = await execute(normal, approval="approve")

    assert receipt.status is ExecutionStatus.FAILED
    assert receipt.attempts == 0
    assert "permission='ask'" in receipt.error
    assert called is False


@pytest.mark.asyncio
async def test_approval_is_preserved_through_verification_failure() -> None:
    def validate(candidate: Approval) -> bool:
        return candidate == issued

    @action(
        permission="ask", verify=lambda result: False, on_failure="escalate",
        approval_validator=validate,
    )
    def send_email() -> dict:
        return {"message_id": None}

    issued = Approval(
        ApprovalDecision.APPROVE, by="ops", request=send_email.approval_request(),
        expires_at=time.time() + 60,
    )
    receipt = await execute(send_email, approval=issued)

    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.approval is not None
    assert receipt.approval.by == "ops"
    assert receipt.verified is False


@pytest.mark.asyncio
@pytest.mark.parametrize("on_failure", ["retry", "fail", "escalate"])
async def test_uncertain_write_is_not_replayed_without_retry_safety(on_failure: str) -> None:
    remote_writes = []

    @action(retries=2, on_failure=on_failure)
    def write_record(record: str, *, idempotency_key: str) -> None:
        remote_writes.append((idempotency_key, record))
        raise ConnectionError("response lost after commit")

    receipt = await execute(write_record, "record", idempotency_key="operation-1")

    assert remote_writes == [("operation-1", "record")]
    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.attempts == 1
    assert receipt.recovery == "escalate"
    assert receipt.result is None
    assert receipt.verified is None
    assert receipt.error == "ConnectionError: response lost after commit"
    assert receipt.history == (Attempt(number=1, executed=True, error=receipt.error),)


@pytest.mark.asyncio
async def test_retry_reuses_application_idempotency_key() -> None:
    remote_records = {}
    request_keys = []
    lookup_keys = []

    def reconcile(record: str, *, idempotency_key: str) -> bool:
        lookup_keys.append(idempotency_key)
        return False  # The service cannot confirm success through this lookup.

    @action(retries=1, retry_safe=True, reconcile=reconcile)
    def write_record(record: str, *, idempotency_key: str) -> str:
        request_keys.append(idempotency_key)
        if idempotency_key not in remote_records:
            remote_records[idempotency_key] = record
            raise ConnectionError("response lost after commit")
        return remote_records[idempotency_key]

    receipt = await execute(write_record, "record", idempotency_key="operation-2")

    assert request_keys == ["operation-2", "operation-2"]
    assert lookup_keys == ["operation-2"]
    assert remote_records == {"operation-2": "record"}
    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result == "record"
    assert receipt.attempts == 2
    assert receipt.history == (
        Attempt(
            number=1, executed=True, error="ConnectionError: response lost after commit",
            reconciled=False,
        ),
        Attempt(number=2, executed=True),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_safe", [False, True])
async def test_reconciliation_confirms_committed_write_before_replay(retry_safe: bool) -> None:
    writes = []

    async def reconcile(record: str, *, idempotency_key: str) -> bool:
        await asyncio.sleep(0)
        return (idempotency_key, record) in writes

    @action(retries=2, retry_safe=retry_safe, reconcile=reconcile)
    async def write_record(record: str, *, idempotency_key: str) -> None:
        writes.append((idempotency_key, record))
        raise ConnectionError("response lost after commit")

    receipt = await execute(write_record, "record", idempotency_key="operation-3")

    assert writes == [("operation-3", "record")]
    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.verified is True
    assert receipt.result is None
    assert receipt.error is None
    assert receipt.attempts == 1
    assert receipt.history == (
        Attempt(
            number=1, executed=True, error="ConnectionError: response lost after commit",
            reconciled=True,
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("lookup_fails", [False, True])
async def test_unconfirmed_verification_failure_requires_review(lookup_fails: bool) -> None:
    writes = []

    def reconcile(record: str) -> bool:
        if lookup_fails:
            raise ConnectionError("lookup unavailable")
        return False

    @action(retries=2, verify=lambda result: False, reconcile=reconcile)
    def write_record(record: str) -> str:
        writes.append(record)
        return record

    receipt = await execute(write_record, "record")

    assert writes == ["record"]
    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.attempts == 1
    assert receipt.result == "record"
    assert receipt.verified is False
    assert receipt.error == "VerificationError: verifier returned false"
    assert receipt.history == (
        Attempt(
            number=1, executed=True, verified=False, error=receipt.error,
            reconciled=False,
            reconciliation_error="ConnectionError: lookup unavailable" if lookup_fails else None,
        ),
    )


@pytest.mark.asyncio
async def test_timeout_after_write_requires_review_without_replay() -> None:
    writes = []

    @action(timeout=0.01, retries=2)
    async def write_record(record: str) -> None:
        writes.append(record)
        await asyncio.Event().wait()

    receipt = await execute(write_record, "record")

    assert writes == ["record"]
    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.attempts == 1
    assert receipt.recovery == "escalate"
    assert receipt.error == "TimeoutError: action exceeded 0.01s timeout"
    assert receipt.history == (Attempt(number=1, executed=True, error=receipt.error),)


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout", [None, 1.0])
async def test_action_timeout_error_preserves_the_underlying_error(timeout) -> None:
    @action(timeout=timeout)
    async def write() -> None:
        raise asyncio.TimeoutError("downstream request timed out")

    receipt = await execute(write)

    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.error == "TimeoutError: downstream request timed out"
    assert receipt.attempts == 1


@pytest.mark.asyncio
async def test_caller_cancellation_propagates_when_timed_action_completes() -> None:
    @action(timeout=1.0, retries=1, retry_safe=True)
    async def write() -> str:
        invocation.cancel()
        return "completed as cancellation arrived"

    invocation = asyncio.create_task(execute(write))
    with pytest.raises(asyncio.CancelledError):
        await invocation


@pytest.mark.asyncio
async def test_runtime_deadline_remains_a_timeout_after_action_cleanup() -> None:
    cleaned_up = False

    @action(timeout=0.01, retries=1)
    async def write() -> str:
        nonlocal cleaned_up
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await asyncio.sleep(0)
            cleaned_up = True
        return "late result"

    receipt = await execute(write)

    assert cleaned_up
    assert receipt.status is ExecutionStatus.NEEDS_REVIEW
    assert receipt.attempts == 1
    assert receipt.result is None
    assert receipt.error == "TimeoutError: action exceeded 0.01s timeout"


@pytest.mark.parametrize("timeout", [float("inf"), float("nan")])
def test_action_rejects_nonfinite_timeout(timeout: float) -> None:
    with pytest.raises(ValueError, match="timeout"):
        @action(timeout=timeout)
        async def write() -> None:
            pass


@pytest.mark.asyncio
async def test_sync_wrapper_awaits_coroutine_before_verification() -> None:
    observed = []

    async def write() -> str:
        await asyncio.sleep(0)
        return "committed"

    def verify(result: str) -> bool:
        observed.append(result)
        return result == "committed"

    @action(verify=verify)
    def wrapper() -> Awaitable[str]:
        return write()

    receipt = await execute(wrapper)

    assert observed == ["committed"]
    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result == "committed"
    assert receipt.verified is True


@pytest.mark.asyncio
async def test_async_callable_object_returns_resolved_result() -> None:
    class Fetch:
        async def __call__(self, record_id: str) -> str:
            await asyncio.sleep(0)
            return record_id

    fetch = action(name="fetch")(Fetch())

    receipt = await execute(fetch, "record-1")

    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.result == "record-1"
    assert receipt.attempts == 1


@pytest.mark.asyncio
async def test_returned_awaitable_failure_uses_retry_and_recovery() -> None:
    calls = 0

    async def read() -> None:
        nonlocal calls
        calls += 1
        raise ConnectionError("service unavailable")

    @action(retries=1, retry_safe=True)
    def wrapper() -> Awaitable[None]:
        return read()

    receipt = await execute(wrapper)

    assert receipt.status is ExecutionStatus.FAILED
    assert receipt.recovery == "retry"
    assert receipt.attempts == calls == 2
    assert receipt.error == "ConnectionError: service unavailable"
    assert receipt.result is None
    assert [attempt.error for attempt in receipt.history] == [receipt.error] * 2


@pytest.mark.asyncio
async def test_cancellation_propagates_through_returned_awaitable() -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()
    calls = 0

    async def read() -> None:
        nonlocal calls
        calls += 1
        started.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    @action(retries=1, retry_safe=True)
    def wrapper() -> Awaitable[None]:
        return read()

    invocation = asyncio.create_task(execute(wrapper))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
    finally:
        invocation.cancel()

    with pytest.raises(asyncio.CancelledError):
        await invocation
    assert stopped.is_set()
    assert calls == 1


@pytest.mark.asyncio
async def test_reconciliation_uses_stable_key_after_payload_mutation() -> None:
    writes = []
    lookups = []
    payload = {"label": "original"}

    def reconcile(record: dict[str, str], *, operation_key: str) -> bool:
        assert record is payload
        assert record["label"] == "changed"
        lookups.append(operation_key)
        return (operation_key, "original") in writes

    @action(retries=1, retry_safe=True, reconcile=reconcile)
    def write(record: dict[str, str], *, operation_key: str) -> None:
        writes.append((operation_key, record["label"]))
        record["label"] = "changed"
        raise ConnectionError("response lost after commit")

    receipt = await execute(write, payload, operation_key="operation-1")

    assert writes == [("operation-1", "original")]
    assert lookups == ["operation-1"]
    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.attempts == 1
    assert receipt.verified is True
    assert receipt.history[0].reconciled is True
