"""Rule evaluation pipeline, dependency resolution, and WI/BM roll-up."""

from __future__ import annotations

import csv
import logging
import secrets
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from billability import __version__
from billability.config.schema import RuleConfig, RulesetConfig
from billability.domain.models import (
    BMRecord,
    BMVerdict,
    DataQualityFinding,
    RuleOutcome,
    RuleSeverity,
    RuleStatus,
    RunMetadata,
    RunResult,
    Verdict,
    WIVerdict,
    WorkItem,
)
from billability.ingestion.normalisers import parse_date
from billability.rules import EvaluationContext, create_rule

logger = logging.getLogger("billability.engine")


def load_holidays_csv(path: Path | None) -> frozenset[date]:
    """Load holiday dates from a CSV file with a 'date' column."""
    if path is None or not path.is_file():
        return frozenset()
    holidays: set[date] = set()
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            raw = row.get("date")
            parsed, _ = parse_date(raw)
            if parsed is not None:
                holidays.add(parsed)
    return frozenset(holidays)


def resolve_rule_order(rules: list[RuleConfig]) -> list[RuleConfig]:
    """Topologically sort enabled rules by depends_on while preserving declaration order."""
    enabled = [r for r in rules if r.enabled]
    by_id = {r.id: r for r in enabled}
    ordered: list[RuleConfig] = []
    visited: set[str] = set()

    def visit(rule_id: str) -> None:
        if rule_id in visited or rule_id not in by_id:
            return
        for dep in by_id[rule_id].depends_on:
            visit(dep)
        visited.add(rule_id)
        ordered.append(by_id[rule_id])

    for r in enabled:
        visit(r.id)
    return ordered


def _compute_bm_demands(
    work_items: tuple[WorkItem, ...],
) -> tuple[dict[str, Decimal], dict[str, int]]:
    """Sum RQ1 Effort per BM over single-BM work items (excluding multi-BM items)."""
    sums: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    counts: dict[str, int] = defaultdict(int)
    for wi in work_items:
        if len(wi.bm_numbers) == 1:
            bm = wi.bm_numbers[0]
            counts[bm] += 1
            if wi.rq1_effort is not None:
                sums[bm] += wi.rq1_effort
    return dict(sums), dict(counts)


def run_evaluation(
    *,
    ruleset: RulesetConfig,
    work_items: tuple[WorkItem, ...],
    bm_records: dict[str, BMRecord],
    reference_date: date,
    rqo_filename: str,
    rqo_sha256: str,
    mcr_filename: str,
    mcr_sha256: str,
    mcr_row_count: int = 0,
    mcr_distinct_ids: int = 0,
    data_quality_findings: tuple[DataQualityFinding, ...] = (),
    holidays: frozenset[date] = frozenset(),
    user: str = "local",
    run_id: str | None = None,
) -> RunResult:
    """Execute all enabled rules in dependency order and roll up WI and BM verdicts."""
    actual_run_id = run_id or secrets.token_hex(16)
    bm_demand_sums, bm_wi_counts = _compute_bm_demands(work_items)

    ctx = EvaluationContext(
        ruleset=ruleset,
        work_items=work_items,
        bm_records=bm_records,
        reference_date=reference_date,
        bm_demand_sums=bm_demand_sums,
        bm_wi_counts=bm_wi_counts,
        holidays=holidays,
    )

    ordered_rules = resolve_rule_order(ruleset.rules)
    # Track outcomes keyed by (wi_id, bm_number_or_none, rule_id)
    outcome_index: dict[tuple[str, str | None, str], RuleOutcome] = {}
    wi_outcomes: dict[str, list[RuleOutcome]] = defaultdict(list)
    internal_errors: list[str] = []

    for rule_cfg in ordered_rules:
        try:
            rule = create_rule(rule_cfg)
            raw_outcomes = rule.evaluate(ctx)
        except Exception as exc:
            err_msg = f"ERROR: rule {rule_cfg.id} failed internally ({type(exc).__name__})"
            logger.error("Rule %s failed internally with %s", rule_cfg.id, type(exc).__name__)
            internal_errors.append(err_msg)
            raw_outcomes = [
                RuleOutcome(
                    rule_id=rule_cfg.id,
                    wi_id=wi.wi_id,
                    bm_number=None,
                    status=RuleStatus.ERROR,
                    severity=RuleSeverity.ERROR,
                    comment=f"ERROR: rule {rule_cfg.id} failed internally",
                )
                for wi in work_items
            ]

        for out in raw_outcomes:
            gated_out = _apply_dependency_gate(out, rule_cfg.depends_on, outcome_index)
            outcome_index[(gated_out.wi_id, gated_out.bm_number, gated_out.rule_id)] = gated_out
            wi_outcomes[gated_out.wi_id].append(gated_out)

    max_len = ruleset.output.max_comment_length
    wi_verdicts: list[WIVerdict] = []
    ok_count = 0
    not_ok_count = 0
    warning_wi_count = 0
    rule_failure_counts: dict[str, int] = {r.id: 0 for r in ordered_rules}

    for wi in work_items:
        outcomes = tuple(
            sorted(
                wi_outcomes.get(wi.wi_id, []),
                key=lambda o: (o.rule_id, o.bm_number or ""),
            )
        )
        failed_ids_set: set[str] = set()
        comment_parts: list[str] = []
        has_warnings = False

        for o in outcomes:
            if o.status == RuleStatus.ERROR or (
                o.status == RuleStatus.FAIL and o.severity == RuleSeverity.ERROR
            ):
                failed_ids_set.add(o.rule_id)
                if o.comment:
                    comment_parts.append(o.comment)
            elif (
                o.status == RuleStatus.FAIL and o.severity == RuleSeverity.WARNING
            ) or o.status == RuleStatus.WARN:
                has_warnings = True
                if o.comment:
                    comment_parts.append(o.comment)

            if o.warnings:
                has_warnings = True
                for w in o.warnings:
                    if w not in comment_parts:
                        comment_parts.append(w)

        for fid in failed_ids_set:
            rule_failure_counts[fid] = rule_failure_counts.get(fid, 0) + 1

        verdict = Verdict.NOT_OK if failed_ids_set else Verdict.OK
        if verdict == Verdict.OK:
            ok_count += 1
        else:
            not_ok_count += 1
        if has_warnings:
            warning_wi_count += 1

        joined_comments = "; ".join(dict.fromkeys(comment_parts))
        if len(joined_comments) > max_len:
            joined_comments = joined_comments[: max_len - 3].rstrip() + "..."

        wi_verdicts.append(
            WIVerdict(
                work_item=wi,
                verdict=verdict,
                outcomes=outcomes,
                failed_rules=tuple(sorted(failed_ids_set)),
                comments=joined_comments,
                has_warnings=has_warnings,
            )
        )

    bm_verdicts = _rollup_bm_verdicts(wi_verdicts)

    metadata = RunMetadata(
        run_id=actual_run_id,
        timestamp_utc=datetime.now(UTC),
        ruleset_id=ruleset.ruleset.id,
        ruleset_version=ruleset.ruleset.version,
        engine_version=__version__,
        reference_date=reference_date,
        rqo_filename=rqo_filename,
        rqo_sha256=rqo_sha256,
        mcr_filename=mcr_filename,
        mcr_sha256=mcr_sha256,
        total_wis=len(wi_verdicts),
        ok_count=ok_count,
        not_ok_count=not_ok_count,
        warning_wi_count=warning_wi_count,
        dq_issue_count=len(data_quality_findings),
        mcr_row_count=mcr_row_count,
        mcr_distinct_ids=mcr_distinct_ids,
        user=user,
    )

    return RunResult(
        metadata=metadata,
        wi_verdicts=tuple(wi_verdicts),
        bm_verdicts=tuple(bm_verdicts),
        data_quality_findings=data_quality_findings,
        rule_failure_counts=rule_failure_counts,
        internal_errors=tuple(internal_errors),
    )


def _apply_dependency_gate(
    outcome: RuleOutcome,
    depends_on: list[str],
    outcome_index: dict[tuple[str, str | None, str], RuleOutcome],
) -> RuleOutcome:
    """Skip outcome if any dependency rule failed, errored, or was skipped."""
    if not depends_on:
        return outcome

    blocked_statuses = {RuleStatus.FAIL, RuleStatus.ERROR, RuleStatus.SKIPPED, RuleStatus.NA}
    for dep_id in depends_on:
        dep_out = outcome_index.get((outcome.wi_id, outcome.bm_number, dep_id))
        if dep_out is None:
            dep_out = outcome_index.get((outcome.wi_id, None, dep_id))
        if dep_out is not None and dep_out.status in blocked_statuses:
            return RuleOutcome(
                rule_id=outcome.rule_id,
                wi_id=outcome.wi_id,
                bm_number=outcome.bm_number,
                status=RuleStatus.SKIPPED,
                severity=outcome.severity,
            )
    return outcome


def _rollup_bm_verdicts(wi_verdicts: list[WIVerdict]) -> list[BMVerdict]:
    """Aggregate WI verdicts per BM Number."""
    by_bm: dict[str, list[WIVerdict]] = defaultdict(list)
    for wv in wi_verdicts:
        for bm in wv.work_item.bm_numbers:
            by_bm[bm].append(wv)

    results: list[BMVerdict] = []
    for bm in sorted(by_bm):
        items = by_bm[bm]
        ok_cnt = sum(1 for wv in items if wv.verdict == Verdict.OK)
        not_ok_cnt = len(items) - ok_cnt
        failing: set[str] = set()
        for wv in items:
            for o in wv.outcomes:
                if (
                    o.bm_number == bm
                    and (
                        o.status == RuleStatus.ERROR
                        or (o.status == RuleStatus.FAIL and o.severity == RuleSeverity.ERROR)
                    )
                ) or (o.bm_number is None and o.rule_id in wv.failed_rules):
                    failing.add(o.rule_id)
        results.append(
            BMVerdict(
                bm_number=bm,
                verdict=Verdict.OK if not_ok_cnt == 0 else Verdict.NOT_OK,
                wi_count=len(items),
                ok_count=ok_cnt,
                not_ok_count=not_ok_cnt,
                failing_rules=tuple(sorted(failing)),
                wi_ids=tuple(wv.work_item.wi_id for wv in items),
            )
        )
    return results
