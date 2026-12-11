# Agent Action Runtime

> **Agents decide. Action Runtime executes safely.**

**Framework-neutral execution control for AI agent actions: permissions, approvals, retries, verification, recovery, and receipts.**

A tool returning `200 OK` does not mean the real-world action succeeded. Agent Action Runtime sits between an agent's decision and the side effect, then checks what actually happened.

```text
Agent / LLM
    |
    v
Action Runtime
    |
    +--> Policy --> Approval --> Execute --> Verify --> Recover --> Receipt
    |
    v
Tool / API / Environment
```

## The 30-second example

```python
import asyncio

from action_runtime import action, execute

crm = {"1842": {"status": "new"}}

def verify_status(result: dict) -> bool:
    return crm[result["customer_id"]]["status"] == result["requested_status"]

@action(
    permission="allow",
    verify=verify_status,
    on_failure="escalate",
)
async def update_crm(customer_id: str, status: str) -> dict:
    return {"customer_id": customer_id, "requested_status": status}

async def main() -> None:
    receipt = await execute(update_crm, "1842", "qualified")
    print(receipt.status.value)  # needs_review
    print(receipt.verified)  # False
    print(receipt.history)   # execution + verification record

asyncio.run(main())
```

The agent decides **what** to do. The runtime controls **how the action executes** and whether success is trustworthy.

## Why this exists

Production agents increasingly send email, update CRMs, modify files, call APIs, create tickets, run commands, and trigger workflows. The dangerous gap is after the model chooses a tool:

- Should this action be allowed?
- Does a human need to approve it?
- What happens on timeout or transient failure?
- Did the requested state actually change?
- Should failure retry, stop, or escalate?
- What record explains what happened?

Those concerns usually end up scattered across tool functions, callbacks, prompts, and framework-specific middleware. Agent Action Runtime gives them one portable action contract.

## What you get

| Capability | v0.2.0 behavior |
| --- | --- |
| Policy | `allow`, `deny`, `ask` |
| Human approval | Invocation-bound approval checked by a trusted application validator |
| Retries | Bounded retries for actions explicitly declared retry-safe |
| Timeouts | Per-attempt timeout for async action calls |
| Verification | Sync or async postcondition verifier |
| Recovery | `retry`, `fail`, `escalate` |
| Receipts | Result, status, attempts, verification, recovery, approval, history |
| Frameworks | Native Python + optional OpenAI Agents SDK adapter |
| Infrastructure | Local-first, stateless, no server/database required |

> **Timeout and cancellation:** A timeout applies to one async action attempt. The runtime requests cancellation and waits for cleanup, so elapsed time can exceed the timeout. Verification, reconciliation, and approval validation have their own application-managed I/O deadlines. Caller cancellation propagates without a receipt or automatic replay. A remote write may already have committed in either case. Sync callbacks run inline, and sync actions configured with a timeout are rejected before invocation.

## Install

Install the wheel from the [published v0.2.0 GitHub release](https://github.com/MrRex168/agent-action-runtime/releases/tag/v0.2.0):

```bash
python -m pip install "https://github.com/MrRex168/agent-action-runtime/releases/download/v0.2.0/agent_action_runtime-0.2.0-py3-none-any.whl"
```

You can also install from the GitHub tag:

```bash
python -m pip install "git+https://github.com/MrRex168/agent-action-runtime.git@v0.2.0"
```

For development:

```bash
git clone https://github.com/MrRex168/agent-action-runtime.git
cd agent-action-runtime
python -m pip install -e ".[dev]"
pytest
```

Requires Python 3.10 or newer. CI covers Python 3.10–3.12. See the [changelog and migration notes](CHANGELOG.md#upgrading-from-v010) when upgrading from v0.1.0.

## Killer demo: API success != action success

Run without an LLM or API key:

```bash
python examples/crm_failure_demo.py
```

The fake CRM reports API success but never changes the system of record. The runtime verifies the postcondition and escalates immediately because this action uses `on_failure="escalate"`:

```text
ACTION:        update_crm
ATTEMPTS:      1
VERIFIED:      False
RECOVERY:      escalate
FINAL STATUS:  needs_review
```

**A successful tool call is not necessarily a successful action.**

## Permissions and human approval

```python
from action_runtime import action, execute

@action(permission="ask", approval_validator=approval_store.validate_and_consume)
async def send_email(to: str, body: str) -> dict:
    ...

to, body = "customer@example.com", "Hello"
request = send_email.approval_request(to, body)

# Application code presents this exact request to an authenticated reviewer.
# An authorized approval is issued and recorded by the application.
approval = await approval_service.review_and_issue(request, to=to, body=body)

receipt = await execute(send_email, to, body, approval=approval)
```

`approval_store` and `approval_service` represent trusted application code. Issue an `Approval` with `ApprovalDecision.APPROVE`, the original `ApprovalRequest`, and a finite `expires_at` in Unix seconds. The request contains a unique invocation ID, an action-instance ID, and a digest of the bound arguments. Store an immutable record of the arguments shown to the reviewer along with the request, and preserve dictionary order when reconstructing those arguments.

The runtime checks the decision, expiry, action instance, and argument digest before calling the configured sync or async validator. The validator must authenticate the full record against a trusted issuance source, enforce the reviewer's authority and expiry, and return literal `True` only after authorization. For single-use approval, the store must check and consume the record in one atomic operation so concurrent requests cannot both pass. Treat approval records as sensitive and reissue a consumed approval only through a new review. An invocation ID or digest alone carries no authorization.

Approval-bound arguments accept plain JSON values with string dictionary keys and finite numbers. The runtime binds default values and equivalent positional and keyword arguments, preserves dictionary order, and supplies fresh snapshots to attempts and reconciliation. Approvals apply to the registered action instance that created the request. Recreating the action, including on process restart, requires a new request. A successful admission covers that execution and its configured safe retries.

Existing `ask` callers must migrate from bare approvals and string shorthand to bound records and a configured validator. Missing approval returns `approval_required`, invalid approval returns `denied`, and explicit denial remains terminal. Only a validated approval is attached to a receipt. Direct calls to `ask` and `deny` actions raise `PermissionError`. Keep the raw callable and action registration under trusted application control.

## Verification and recovery

For untimed actions, the runtime awaits a returned awaitable before giving its resolved result to the verifier. A verifier checks the postcondition after the action completes. An exception, timeout, or failed verification can leave a remote write's outcome uncertain.

**Retry default:** `retries=N` sets the retry budget. To authorize replay, also set `retry_safe=True` and use `on_failure="retry"`. Declare retry safety when repeating the action is harmless or the downstream service enforces deduplication for the same logical operation. An unresolved failure without that declaration returns `needs_review` after one attempt, including under `on_failure="fail"`. For retry-safe actions, `fail` stops after one attempt and `escalate` reports `needs_review`. Exhausting an authorized retry budget reports `failed`, which describes runtime execution and does not establish that a remote write was absent.

An application can pass its idempotency key as an ordinary action argument. Pass the key separately from mutable payloads so retries and reconciliation can use the same immutable identifier. Choose a unique key for each logical operation and reuse it for that operation while the downstream service's deduplication guarantee applies. For agent tools, use trusted application state to supply the key when replay safety depends on it. The runtime does not generate keys, enforce downstream deduplication, or guarantee exactly-once delivery.

```python
async def already_written(_record: dict, *, idempotency_key: str) -> bool:
    return await store.confirm_write(idempotency_key=idempotency_key)

@action(
    retries=2,
    retry_safe=True,  # store.write enforces deduplication by key
    verify=lambda result: result["persisted"] is True,
    reconcile=already_written,
)
async def write_record(record: dict, *, idempotency_key: str) -> dict:
    return await store.write(record, idempotency_key=idempotency_key)

receipt = await execute(write_record, record, idempotency_key=operation_id)
```

The optional `reconcile` callback receives the action arguments after a failed invocation or verification, before any replay. Ordinary calls retain Python object reference semantics. Mutations to an argument can be visible to reconciliation and subsequent attempts. Approval-bound calls reconstruct fresh inputs from the approved snapshot for each attempt and reconciliation. Use the separate immutable operation key to look up the intended operation in the system of record. It can be synchronous or asynchronous. Use a read-only check against an authoritative source and return `True` only when it confirms the intended operation succeeded. A false result or callback exception leaves success unconfirmed and does not authorize replay. A confirmed operation returns `success` with `verified=True` and no result payload. Attempt history retains the original error and records the reconciliation outcome and any callback error.

## OpenAI Agents SDK

The OpenAI integration is optional. Install the extra from the published wheel:

```bash
python -m pip install "agent-action-runtime[openai] @ https://github.com/MrRex168/agent-action-runtime/releases/download/v0.2.0/agent_action_runtime-0.2.0-py3-none-any.whl"
```

```python
from action_runtime import action
from action_runtime.adapters.openai_agents import as_openai_tool

@action(verify=lambda result: result["persisted"], on_failure="escalate")
def update_crm(customer_id: str, status: str) -> dict:
    # Stubbed response for illustration.
    return {"persisted": False}

tool = as_openai_tool(
    update_crm,
    description="Update a customer's CRM status.",
)
```

The adapter reserves the tool parameter names `action` and `approval` for runtime control. If your callable uses either name, give the wrapper different parameter names and forward the values explicitly:

```python
def set_rule(*, action: str, approval: str) -> dict:
    return {"configured": bool(action and approval)}

@action()
def set_rule_tool(rule_action: str, rule_approval_label: str) -> dict:
    return set_rule(action=rule_action, approval=rule_approval_label)

tool = as_openai_tool(set_rule_tool, description="Configure a rule.")
```

A tool argument such as `rule_approval_label` is ordinary application data. Human authorization uses the separate runtime approval flow.

**OpenAI Agents SDK decides which tool to call. Agent Action Runtime controls how the selected action executes and whether its outcome can be trusted.**

The adapter keeps those responsibilities separate:

```text
OpenAI Agents SDK -> agent selects action -> Agent Action Runtime
                                            |
                                            +-> Policy -> Execute -> Verify -> Recover -> Receipt
                                                                          |
                                                                          v
                                                                    actual state
```

The tool returns compact JSON with `action`, `status`, `attempts`, `verified`, `recovery`, and `error_code`. The error code is `null` on success, or one of `execution_failed`, `verification_failed`, `denied`, `approval_required`, or `outcome_uncertain`. Use `status` to decide how to proceed.

**Output compatibility:** Tool consumers should migrate from the raw `error` field to `error_code`. Duration, approval records, attempt history, and raw results are omitted by default. Trusted application code can still obtain the full receipt through `execute()`.

To expose selected data from a successful action, configure a trusted synchronous `result_projection` on `as_openai_tool()`, for example `result_projection=lambda result: {"count": result["count"]}`. The adapter includes its JSON-serializable output as `result` only if the full receipt fits within 4,096 UTF-8 bytes. Serialization uses ASCII escapes, and the displayed action name is limited to 128 characters. A projection that raises, produces invalid JSON data, or exceeds the size limit is omitted while the execution status is preserved. If the SDK cannot obtain a receipt, it returns a generic tool error. Treat that response as an unknown execution outcome.

See `examples/openai_agents_demo.py` for the CRM scenario where the API returns `200` but the requested state never changes.

## Execution receipt

```python
ExecutionReceipt(
    action="update_crm",
    status=ExecutionStatus.NEEDS_REVIEW,
    attempts=1,
    verified=False,
    recovery="escalate",
    error="VerificationError: verifier returned false",
    history=(...),
)
```

The full receipt is available to trusted application code for diagnostics and audit logging.

## What this is not

Agent Action Runtime is **not** an agent framework, LLM SDK, workflow engine, MCP gateway, observability platform, evaluation framework, memory system, credential vault, or sandbox.

It owns one boundary:

> **When an agent decides to act, how should that action execute safely and reliably?**

## v0.2.0 scope

```text
Action -> Policy -> Approval -> Execute -> Verify -> Recover -> Receipt
```

**Included now:** native Python actions, policy, approval, async timeouts, retries, verification, recovery, receipts, OpenAI Agents adapter.

**Not yet:** durable pending approvals, distributed execution, credential management, sandboxing, centralized policy service, dashboards, or additional framework adapters.

## Examples

- `examples/crm_failure_demo.py` — deterministic verification failure and escalation, no API key.
- Run `python examples/lost_response_demo.py` from the repository checkout after installing the package. This offline example commits one write, loses its response, and reconciles by an immutable operation ID. It prints the final receipt, including the original failure in attempt history.
- `examples/openai_agents_demo.py` — live OpenAI Agents SDK integration. Install the `openai` extra and set `OPENAI_API_KEY`.

## Development

```bash
python -m pip install -e ".[dev]"
pytest
python -m build
python -m twine check dist/*
```

CI tests Python 3.10, 3.11, and 3.12, validates distributions, and smoke-tests the built wheel.

See `CONTRIBUTING.md` for contribution guidance and `SECURITY.md` for vulnerability reporting.

## Roadmap

Near-term candidates

- More framework adapters
- Durable approval handoff
- Policy composition
- Idempotency primitives
- Structured receipt exporters
- Hosted policy/approval/audit control plane

The open-source runtime will remain focused on the execution boundary.

## License

MIT
