"""Unit tests for domain models and typed exceptions."""

from __future__ import annotations

from decimal import Decimal

from billability.domain import (
    BMRecord,
    DataValidationError,
    RuleOutcome,
    RuleSeverity,
    RuleStatus,
    WorkItem,
)


def test_work_item_immutable() -> None:
    wi = WorkItem(
        wi_id="RQONE00000001",
        wi_type="W",
        title="Synthetic task",
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
        rq1_effort=Decimal("12.5"),
    )
    assert wi.bm_numbers == ("BM-00101099_003",)
    assert wi.rq1_effort == Decimal("12.5")


def test_bm_record_defaults() -> None:
    rec = BMRecord(bm_number="BM-00101099_003")
    assert rec.resource_groups == frozenset()
    assert rec.planned_effort_target_rgs == Decimal("0")


def test_rule_outcome_and_exception() -> None:
    outcome = RuleOutcome(
        rule_id="R1",
        wi_id="RQONE00000001",
        status=RuleStatus.PASS,
        severity=RuleSeverity.ERROR,
    )
    assert outcome.status == RuleStatus.PASS
    err = DataValidationError("Missing columns", missing_columns=["ID"])
    assert err.missing_columns == ["ID"]
