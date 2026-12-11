"""Simulate a lost write response without an API key or external service."""

import asyncio
from dataclasses import asdict
from pprint import pprint

from action_runtime import ExecutionStatus, action, execute


async def main() -> None:
    committed_operations: dict[str, str] = {}
    write_count = 0

    def confirm_write(status: str, *, operation_id: str) -> bool:
        return committed_operations.get(operation_id) == status

    @action(reconcile=confirm_write)
    def update_status(status: str, *, operation_id: str) -> None:
        nonlocal write_count
        write_count += 1
        committed_operations[operation_id] = status
        raise ConnectionError("response lost after commit")

    operation_id = "crm-update-1842"
    receipt = await execute(update_status, "qualified", operation_id=operation_id)

    assert write_count == receipt.attempts == 1
    assert receipt.status is ExecutionStatus.SUCCESS
    assert receipt.verified is True
    assert receipt.history[0].reconciled is True

    print(f"Operation ID: {operation_id}")
    print(f"Committed writes: {write_count}")
    print("Execution receipt")
    details = asdict(receipt)
    details["status"] = receipt.status.value
    details.pop("duration_ms")  # Keep demo output deterministic.
    pprint(details)


if __name__ == "__main__":
    asyncio.run(main())
