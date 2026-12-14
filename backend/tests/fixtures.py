"""Synthetic fixture generator for RQO and MCR Excel workbooks (fixed seed, no real data)."""

from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

import openpyxl

RQO_HEADERS = [
    "ID",
    "Type",
    "Title",
    "Account Number",
    "RQ1 Effort",
    "LC-State",
    "Assignee",
    "Extra_Col_1",
]

MCR_HEADERS = [
    "MCR ID",
    "Resource Group ID",
    "MCR ID Status",
    "Planned Efforts",
    "MCR Start Date",
    "MCR End Date",
    "Record Date",
    "Unit of Measure",
    "Unused_MCR_Col",
]


def generate_synthetic_workbooks(
    out_dir: Path,
    *,
    seed: int = 42,
    extra_mcr_rows: int = 0,
) -> tuple[Path, Path]:
    """Create synthetic RQO and MCR .xlsx files exercising all data quirks."""
    rng = random.Random(seed)

    rqo_path = out_dir / "synthetic_rqo.xlsx"
    mcr_path = out_dir / "synthetic_mcr.xlsx"

    wb_rqo = openpyxl.Workbook()
    ws_inbox = wb_rqo.active
    assert ws_inbox is not None
    ws_inbox.title = "Inbox"
    ws_inbox.append(RQO_HEADERS)
    ws_inbox.append(
        [
            "RQONE00000001",
            "W",
            "Valid single BM",
            "bm-00101099_003\u00a0",
            100.0,
            "In Work",
            "Alice Smith",
            "ignored",
        ]
    )
    ws_inbox.append(
        [
            "RQONE00000002",
            "W",
            "Two BMs in cell",
            "BM-00101099_003  BM-00101099_006",
            50.0,
            "Open",
            "Bob Jones",
            "ignored",
        ]
    )
    ws_inbox.append(
        [
            "RQONE00000003",
            "BC",
            "Baseline container",
            "",
            None,
            "Done",
            "",
            "ignored",
        ]
    )
    ws_inbox.append(
        [
            "RQONE00000004",
            "I-FD",
            "Malformed BM",
            "BM-123",
            25.0,
            "Open",
            "Carol",
            "ignored",
        ]
    )

    ws_cas = wb_rqo.create_sheet("CaS")
    ws_cas.append(RQO_HEADERS)
    ws_cas.append(
        [
            "RQONE00000005",
            "I-FD/IRM",
            "Missing BM",
            "",
            10.0,
            "Open",
            "Dave",
            "ignored",
        ]
    )
    # Duplicate ID across sheets
    ws_cas.append(
        [
            "RQONE00000001",
            "W",
            "Duplicate WI",
            "BM-00101099_003",
            10.0,
            "Open",
            "Alice Smith",
            "ignored",
        ]
    )

    # Ignored sheets
    ws_avail = wb_rqo.create_sheet("Team_Availability")
    ws_avail.append(["Name", "Hours"])
    ws_avail.append(["Alice", 40])

    ws_curve = wb_rqo.create_sheet("Load_Curve")
    ws_curve.append(["Week", "Load"])
    ws_curve.append(["2026-W50", 100])

    wb_rqo.save(rqo_path)

    # MCR workbook
    wb_mcr = openpyxl.Workbook()
    ws_mcr = wb_mcr.active
    assert ws_mcr is not None
    ws_mcr.title = "Sheet1"
    ws_mcr.append(MCR_HEADERS)
    ws_mcr.append(
        [
            "BM-00101099_003",
            "1040205",
            "WORK",
            500.0,
            "2026-10-01",
            "2027-06-30",
            "2026-09-24",
            "H",
            "extra",
        ]
    )
    ws_mcr.append(
        [
            "BM-00101099_006",
            "1021253",
            "HOLD",
            200.0,
            "2026-11-01",
            "2027-03-31",
            "2026-09-24",
            "H",
            "extra",
        ]
    )

    base_start = date(2026, 1, 1)
    for i in range(extra_mcr_rows):
        bm = f"BM-{90000000 + (i // 5):08d}_001"
        rg = rng.choice(["1040205", "1040201", "1020550", "9999999"])
        st = rng.choice(["WORK", "PLAN", "HOLD"])
        eff = round(rng.uniform(0, 500), 2)
        sd = (base_start + timedelta(days=rng.randint(0, 30))).isoformat()
        ed = (base_start + timedelta(days=rng.randint(180, 500))).isoformat()
        ws_mcr.append([bm, rg, st, eff, sd, ed, "2026-09-24", "H", "extra"])

    wb_mcr.save(mcr_path)
    return rqo_path, mcr_path
