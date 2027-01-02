# Security Policy

## Reporting a vulnerability

Please do not open a public issue for a security vulnerability.

Use GitHub's private vulnerability reporting for this repository when available. Include the affected version, reproduction steps, impact, and any suggested mitigation.

## Supported versions

Security fixes target the latest published release. Once v1.0.0 is published, upgrade to the latest v1.x release to receive fixes.

## Execution safety

Agent Action Runtime can sit in front of side-effecting tools. Treat action implementations, verifiers, approval identities, credentials, and tool arguments as security-sensitive application code. The runtime does not provide a sandbox or credential vault.

An exception, timeout, or failed verification can follow a committed side effect. Enable `retry_safe=True` only if repetition is harmless or the downstream system enforces deduplication for the same logical operation. Supply a separate immutable operation key from trusted application state and use it for read-only reconciliation against an authoritative source before confirming success. Ordinary calls share references to mutable arguments across attempts and reconciliation. Approval-bound calls use fresh inputs reconstructed from the approved snapshot. Treat `needs_review` as an uncertain outcome and check the system of record before issuing another write.

A negative reconciliation lookup can miss a pending write or read an older snapshot. Declare negative evidence final only when the source can rule out a prior or later commit of the original operation. Lookup time and evidence metadata do not establish finality. Keep source evidence within the trusted receipt boundary.

For approval-gated actions, the runtime checks the decision, expiration, action instance, and argument digest. The trusted application must authenticate reviewers, verify they can authorize the exact request, issue time-limited approval records, and configure a validator that checks authoritative records and atomically consumes single-use approvals. The digest and invocation ID are binding data. Authorization comes from the trusted validator. Keep action registration, raw callables, and approval records within the trusted application boundary. Approval checks govern admission to one execution, which may include retries explicitly declared safe.

OpenAI tool receipts expose bounded execution metadata by default. Treat any configured result projection as a release of application data to the model, and explicitly select fields suitable for that audience. Keep full receipts and their diagnostics within the trusted application boundary.

Caller cancellation and action deadlines cannot roll back remote writes. After cancellation, consult the system of record before issuing a replacement write. Keep verification, reconciliation, and approval-store calls bounded with application-managed I/O timeouts.
