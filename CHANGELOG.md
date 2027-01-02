# Changelog

## v1.1.0

### Highlights

- **Correlate saved receipts.** Use `execute_with_operation_id(action, operation_id, /, *args, approval=None, **kwargs)` to preserve an application-supplied ID in the trusted receipt. This includes reconciled writes with `result=None` and outcomes requiring review. [PR #19](https://github.com/MrRex168/agent-action-runtime/pull/19)
- **Describe reconciliation evidence.** A callback can return `ReconciliationResult` with a `ReconciliationOutcome`, explicit negative finality, and optional source timestamp, version, or position. Trusted attempt history retains the evidence. The OpenAI adapter keeps its existing model-facing fields. [PR #20](https://github.com/MrRex168/agent-action-runtime/pull/20)
- **Restore the operation ID from the receipt alone.** The offline lost-response demo shows a single write and recovers the ID after saving and restoring the receipt. [Lost-response demo](examples/lost_response_demo.py)

### Upgrading from v1.0.0

- Existing `execute()` calls keep their signatures and continue forwarding business arguments. Pass the correlation ID positionally to the opt-in entry point and supply any callable `operation_id` keyword separately. Ordinary receipts have `operation_id=None`.
- Legacy `True` still confirms success. Legacy `False` still permits explicitly configured safe retries. When its outcome remains unresolved at termination, expect `needs_review`. A reconciliation exception now stops without replay and returns `needs_review`, including when a retry budget remains.
- Structured `FOUND` confirms success. Non-final `NOT_FOUND` and `UNKNOWN` stop without replay. A final negative can follow the configured recovery policy for retry-safe actions. Terminal failures for actions without `retry_safe=True` still return `needs_review`. Automatic replay requires `retry_safe=True`, `on_failure="retry"`, and a remaining retry budget.
- Trusted receipt serializers that enforce exact field lists should allow the optional `ExecutionReceipt.operation_id` and `Attempt.reconciliation` fields. Application code owns storage, reconciliation, and the finality decision. Source metadata describes evidence and does not establish finality.

### Community thanks

Thanks to [@Exzentttt](https://github.com/Exzentttt) for the recovery and operation-correlation scenario, [@recued](https://github.com/recued) for the receipt-only restoration test, and [@salahmakboul](https://github.com/salahmakboul) for the stale-evidence analysis, explicit finality proposal, and delayed-commit regression scenario. [Discussion #18](https://github.com/MrRex168/agent-action-runtime/discussions/18)

## v1.0.0

### Highlights

- Stable Python execution API for permissions, invocation-bound approvals, postcondition verification, safe retries, reconciliation, and execution receipts.
- Untimed actions resolve returned awaitables before verification. Synchronous timeout rejection and caller cancellation retain their existing behavior. [PR #15](https://github.com/MrRex168/agent-action-runtime/pull/15)
- OpenAI tools reject reserved parameters at registration. Compatibility checks invoke tools without a model call on the minimum and current SDK versions. [PR #16](https://github.com/MrRex168/agent-action-runtime/pull/16)
- The offline lost-response demo shows how to confirm one committed write by immutable operation ID. Install and quick-start instructions cover both a local release candidate and published GitHub wheels.

### Upgrading from v0.2.0

- Keep existing public imports, signatures, and receipt status handling. A wrapper that returns an awaitable now completes that awaitable within `execute()`, and its verifier sees the resolved value.
- Rename OpenAI tool parameters named `action` or `approval` in a wrapper before registering the tool. Rename only the wrapper's inputs if your underlying API requires those names.
- For ordinary calls, keep reconciliation keys separate from mutable payloads. Application-owned approvals retain their snapshot, authentication, expiration, and single-use responsibilities.
- Treat timeout, cancellation, and a generic SDK tool error as potentially ambiguous outcomes. Check the system of record before issuing another write.

## v0.2.0

Suggested GitHub release title: **Agent Action Runtime v0.2.0 — Safer Retries, Approvals, and Tool Receipts**

- Execution receipts reflect the final attempt. Verification state is recorded explicitly, and successful attempts without a verifier use `verified=None` in history. [PR #10](https://github.com/MrRex168/agent-action-runtime/pull/10)
- Automatic retries require an explicit safety declaration. An optional read-only reconciliation callback can confirm uncertain outcomes before any replay. [PR #11](https://github.com/MrRex168/agent-action-runtime/pull/11)
- Human approvals bind to a specific invocation, registered action instance, and argument snapshot. A trusted application validator checks the issued record and can atomically consume it. [PR #12](https://github.com/MrRex168/agent-action-runtime/pull/12)
- OpenAI tool receipts expose bounded metadata and fixed error codes, with opt-in projection of selected successful results. Applications retain full receipts from `execute()`. [PR #13](https://github.com/MrRex168/agent-action-runtime/pull/13)
- Caller cancellation propagates during timed calls. Runtime deadlines are distinguished from downstream timeouts, and the SDK uses a generic response if receipt generation fails.

### Upgrading from v0.1.0

1. **Retries.** Audit every `retries=N` declaration. Add `retry_safe=True` only where replay is harmless or the downstream system enforces deduplication. Pass a stable application-generated operation key if the downstream guarantee depends on it. An unresolved outcome without an explicit safety declaration returns `needs_review` after one attempt, including under `on_failure="fail"`. Reconcile against an authoritative system before issuing another write. An action deadline or cancelled call may follow a remote commit.
2. **Approvals.** Replace bare approvals and string shorthand with `Action.approval_request()`, an issued `Approval` with a finite expiration, and a configured `approval_validator`. Pass plain JSON values and preserve dictionary order. Existing pending records must be reissued, including after action re-registration or restart. Use `execute()` for policy-gated actions. Direct calls to `ask` and `deny` actions raise `PermissionError`. The application authenticates reviewers, checks their authority, validates full issued records, and atomically consumes single-use approvals.
3. **OpenAI tool receipts.** Read `status` and `error_code` in place of parsing raw messages. Default tool output omits `error`, `history`, `approval`, `duration_ms`, and `result`. Configure `result_projection` only for selected fields suitable for the model. Invalid and oversized projections are omitted, and a generic SDK tool error means the execution outcome is unknown. Keep diagnostics inside the trusted application.
4. **Receipt interpretation.** A failed final invocation carries no result from an earlier attempt. Successful history entries without a verifier now use `verified=None`. An expired runtime deadline stays a timeout even when async cleanup returns a late value.
