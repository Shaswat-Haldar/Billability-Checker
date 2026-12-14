"""Data-quality checks separated from billability rule verdicts."""

from __future__ import annotations

from datetime import date, timedelta

from billability.domain.models import DataQualityFinding, DataQualitySeverity


def check_mcr_staleness(
    record_dates: set[date],
    *,
    reference_date: date,
    stale_after_days: int,
) -> list[DataQualityFinding]:
    """Emit a warning if the MCR snapshot record date is older than stale_after_days."""
    findings: list[DataQualityFinding] = []
    if not record_dates:
        findings.append(
            DataQualityFinding(
                code="MCR_RECORD_DATE_MISSING",
                severity=DataQualitySeverity.WARNING,
                message="MCR plan has no valid Record Date; snapshot freshness cannot be verified.",
            )
        )
        return findings

    latest_record = max(record_dates)
    age_days = (reference_date - latest_record).days
    if age_days > stale_after_days:
        cutoff = reference_date - timedelta(days=stale_after_days)
        findings.append(
            DataQualityFinding(
                code="MCR_SNAPSHOT_STALE",
                severity=DataQualitySeverity.WARNING,
                message=(
                    f"MCR snapshot Record Date ({latest_record.isoformat()}) is {age_days} days "
                    f"older than reference date ({reference_date.isoformat()}); "
                    f"threshold is {stale_after_days} days (cutoff {cutoff.isoformat()})."
                ),
            )
        )
    return findings
