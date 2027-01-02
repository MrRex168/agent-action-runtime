from importlib.metadata import version

import action_runtime


def test_public_api_exports_expected_symbols() -> None:
    expected = {
        "Action",
        "ActionConfig",
        "Approval",
        "ApprovalDecision",
        "ApprovalRequest",
        "Attempt",
        "ExecutionReceipt",
        "ExecutionStatus",
        "Permission",
        "Recovery",
        "ReconciliationOutcome",
        "ReconciliationResult",
        "action",
        "execute",
        "execute_with_operation_id",
    }

    assert set(action_runtime.__all__) == expected
    for name in expected:
        assert hasattr(action_runtime, name)


def test_package_version_matches_distribution_metadata() -> None:
    assert action_runtime.__version__ == version("agent-action-runtime")
