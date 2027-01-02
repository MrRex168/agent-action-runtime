# Agent Action Runtime

[![Package version 1.0.0](https://img.shields.io/badge/package-1.0.0-blue)](https://github.com/MrRex168/agent-action-runtime/releases)
[![Python 3.10–3.12 tested](https://img.shields.io/badge/tested%20Python-3.10%20%E2%80%93%203.12-blue)](#compatibility)
[![MIT license](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Tests](https://github.com/MrRex168/agent-action-runtime/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/MrRex168/agent-action-runtime/actions/workflows/tests.yml)

**Agents decide. Action Runtime executes safely.**

**A successful tool call does not necessarily mean a successful action.**

Wrap existing Python functions that send messages, update records, or call APIs. Agent Action Runtime checks permissions, verifies the outcome, and returns a receipt that helps your application decide whether to continue or review. The core has no runtime dependencies and works with your existing agent framework.

```text
Agent or application
    └─ execute() → policy / approval → action → verify / recover → receipt
                                          └─ API or system of record
```

## Install

For a published release, download the wheel from [GitHub Releases](https://github.com/MrRex168/agent-action-runtime/releases) into an empty directory and install it in a virtual environment:

```bash
python -m pip install ./agent_action_runtime-*.whl
```

To evaluate v1.0.0 before its release assets are published, check out the candidate commit and run `python -m pip install .` from the checkout. Use a separate virtual environment for candidate verification.

## Quick start

Save as `quickstart.py` and run `python quickstart.py`. This example wraps an existing write and then checks the system of record.

```python
import asyncio

from action_runtime import action, execute

crm = {"1842": "new"}

def update_customer(customer_id: str, status: str) -> dict:
    crm[customer_id] = status
    return {"customer_id": customer_id, "requested_status": status}

def verify_status(result: dict) -> bool:
    return crm[result["customer_id"]] == result["requested_status"]

update = action(verify=verify_status)(update_customer)

receipt = asyncio.run(execute(update, "1842", "qualified"))
print(receipt.status.value, receipt.verified, receipt.attempts)
# success True 1
```

## Try two offline failure cases

Run these from the repository checkout with the package installed. Both use simulated services and require no credentials.

| Demo | Command | Expected outcome |
| --- | --- | --- |
| [API reports success without a state change](examples/crm_failure_demo.py) | `python examples/crm_failure_demo.py` | Verification fails and the receipt returns `needs_review`. |
| [Write commits but the response is lost](examples/lost_response_demo.py) | `python examples/lost_response_demo.py` | A read-only lookup by immutable operation ID confirms the write. The receipt records success, one attempt, and the original response failure in its history. |

## Read the receipt

| Status | What to do |
| --- | --- |
| `success` | Continue if the execution meets your requirements. `verified=True` means verification or reconciliation confirmed the outcome. `verified=None` means no check confirmed it. |
| `approval_required` | Request authorization for the exact action and arguments. No attempt was made. |
| `denied` | Stop. No attempt was made. |
| `failed` | Inspect the error and attempt history. A failure receipt does not establish that a remote write was absent. |
| `needs_review` | Check the authoritative system before another write. A timeout or lost response can follow a committed change. |

The trusted Python receipt includes the result, verification state, recovery decision, and attempt history. It may contain sensitive diagnostics. Keep it inside the application trust boundary.

### Correlate a saved receipt

Call `execute_with_operation_id(wrapped, correlation_id, *args, **kwargs)` to record your operation ID in the trusted receipt. The correlation ID is the second positional argument and must be a non-blank string. The runtime preserves it exactly. The callable still receives its own business arguments, including any keyword named `operation_id`. Supply both separately when the callable also uses that ID for an authoritative lookup.

The receipt keeps `operation_id` for every returned outcome, even when reconciliation succeeds with `result=None`. Ordinary `execute()` calls have `operation_id=None`. The OpenAI adapter's default output omits this field. The [lost-response demo](examples/lost_response_demo.py) saves a JSON receipt and recovers the ID from it without running the action again. Your application owns storage, lookup and recovery decisions.

## Permissions and approvals

- `allow` is the default. Use `execute()` to apply runtime verification and recovery.
- `deny` blocks execution. Direct calls to `deny` and `ask` actions raise `PermissionError`.
- `ask` requires an invocation-bound `Approval` and a configured `approval_validator`. The runtime checks the decision, expiry, action instance, and bound argument digest before consulting the validator.

For `ask`, call `wrapped.approval_request(*args, **kwargs)`, then show those exact inputs to an authenticated reviewer. When the reviewer authorizes the request, the trusted application issues an `Approval` with `ApprovalDecision.APPROVE`, the original request, and a finite `expires_at` in Unix seconds. Pass it to `execute(wrapped, *args, approval=issued, **kwargs)`.

The trusted validator checks the issued record and returns literal `True` only after authorization. It must atomically consume single-use approvals. The application controls reviewer authentication, storage, and replay protection. Keep raw callables and action registration inside that boundary. Approval-bound inputs must be plain JSON values, preserve dictionary order, and are restored from the approved snapshot. Approvals are scoped to that registered action instance, so restart or re-registration requires a new request.

## Verification, retry, and reconciliation

- **Verify the outcome.** A `verify(result)` callback can read the actual state after the action finishes. Untimed callables that return awaitables are awaited before verification.
- **Enable replay explicitly.** For automatic retries, set a positive `retries` budget, `retry_safe=True`, and `on_failure="retry"`. Do this only when replay is harmless or the downstream system enforces deduplication. For retry-safe actions, `fail` stops after one failure and `escalate` sends it to review. An unresolved failure without a retry-safety declaration returns `needs_review` after one attempt.
- **Reconcile uncertain writes.** A read-only `reconcile` callback receives the action arguments after invocation or verification fails. Use a separate immutable operation key against the system of record.
- **Account for mutable inputs.** Ordinary calls keep Python object references across attempts and reconciliation. Approval-bound calls reconstruct fresh inputs from the approved snapshot.
- **Bound I/O at the application.** A timeout applies to an individual async action attempt and can outlast the configured duration while cancellation completes. Sync actions with a timeout are rejected before invocation. Sync callbacks run inline. Configure I/O deadlines for verification, reconciliation, and approval validators. Caller cancellation propagates without a receipt or automatic replay and cannot roll back a remote write.

### Report reconciliation evidence

Return `ReconciliationResult(outcome, final=False, evidence_timestamp=None, provider_version=None, provider_position=None)` from a sync or async reconciler. Use a `ReconciliationOutcome` member:

| Outcome | Runtime interpretation |
| --- | --- |
| `FOUND` | The lookup confirmed the original operation. The receipt returns verified `success` with `result=None`. |
| `NOT_FOUND` with `final=False` | The operation might still commit or be absent from the current view. The receipt returns `needs_review` without replay. |
| `NOT_FOUND` with `final=True` | The application established that the original operation did not commit and cannot commit later. A terminal failure still returns `needs_review` when the action is not declared retry-safe. Automatic retries require `retry_safe=True`, `on_failure="retry"`, and a remaining retry budget. |
| `UNKNOWN` or lookup exception | The receipt returns `needs_review` without replay. |

Use `evidence_timestamp` for the time the source data represents, such as an ISO 8601 timestamp. The provider version and position can identify a source snapshot. These fields are informational. Even a lookup performed after a timeout can miss a later commit. Set `final=True` only when the provider gives you grounds to rule out both a prior and a later commit.

Trusted attempt history stores the structured result in `Attempt.reconciliation`. Legacy `True` still confirms success. Legacy `False` still permits retries that were already explicitly configured and safe, and an unresolved final lookup yields `needs_review`. The existing `reconciled` and `reconciliation_error` fields retain their meanings. The default OpenAI receipt omits the source evidence.

The application supplies operation keys and handles review. The runtime provides no durable execution, approval store, sandbox, or exactly-once guarantee. See [SECURITY.md](SECURITY.md) for the trust boundaries and private reporting instructions.

## Optional OpenAI Agents SDK integration

From a candidate checkout, install with `python -m pip install '.[openai]'`. From a downloaded release wheel, install the extra by appending `[openai]` to the wheel path and quoting the argument.

Using the wrapped `update` action from the quick start:

```python
from action_runtime.adapters.openai_agents import as_openai_tool

tool = as_openai_tool(update, description="Update a customer status.")
```

The adapter keeps supported parameters in the tool schema. If an existing callable takes an `action` or `approval` argument, expose it under a different name in a wrapper and forward it explicitly, such as `set_rule(action=rule_action)`. Handle `ask` actions through the Python approval flow.

The model receives bounded JSON metadata with `action`, `status`, `attempts`, `verified`, `recovery`, and `error_code`. Results and raw diagnostics stay private by default. An optional synchronous `result_projection` can expose selected JSON-compatible data on success if the receipt fits within 4 KiB. If the adapter returns a generic tool error, treat the outcome as unknown.

The [live SDK demo](examples/openai_agents_demo.py) requires `OPENAI_API_KEY`. CI exercises real SDK tool invocation offline on the declared minimum and a current resolved SDK version.

## Compatibility

Python 3.10–3.12 are tested. The stable API is the package-level `action`, `execute`, `execute_with_operation_id`, `Action`, `ActionConfig`, `Permission`, `Recovery`, `Approval`, `ApprovalDecision`, `ApprovalRequest`, `Attempt`, `ExecutionReceipt`, `ExecutionStatus`, `ReconciliationOutcome`, and `ReconciliationResult`, plus `as_openai_tool` from `action_runtime.adapters.openai_agents`. The documented receipt statuses and model-facing fields are part of the contract. Treat diagnostic messages as human-readable text and allow new optional fields. Breaking changes to the stable surface require a major release.

See the [changelog and migration guide](CHANGELOG.md#upgrading-from-v020). Use [CONTRIBUTING.md](CONTRIBUTING.md) for development and testing. After v1.0, maintenance prioritizes security fixes, confirmed defects, compatibility, and improvements supported by demonstrated user demand.

License available under [MIT](LICENSE).
