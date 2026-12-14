"""Pluggable capacity model strategies for R5b (effort fits window)."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class FTEBand:
    """Single effort band mapping upper planned-hours threshold to max implied FTE."""

    up_to: Decimal | None
    max_fte: Decimal


@dataclass(frozen=True)
class CapacityCheckResult:
    """Result of evaluating effort capacity over an available working-day window."""

    required_days: int
    available_days: int
    implied_fte: Decimal
    max_allowed_fte: Decimal
    exceeds_limit: bool


class CapacityModel(ABC):
    """Strategy interface for checking whether planned effort fits a time window."""

    @abstractmethod
    def evaluate(
        self,
        *,
        planned_hours: Decimal,
        available_days: int,
        hours_per_day: Decimal,
    ) -> CapacityCheckResult:
        """Compute required days, implied FTE, and whether the capacity limit is exceeded."""


class FTEBandCapacityModel(CapacityModel):
    """Default capacity model using configurable planned-hours FTE bands."""

    def __init__(self, bands: list[FTEBand]) -> None:
        if not bands:
            raise ValueError("FTEBandCapacityModel requires at least one band.")
        self.bands = bands

    @classmethod
    def from_params(cls, raw_bands: list[dict[str, Any]] | None) -> FTEBandCapacityModel:
        """Build an FTEBandCapacityModel from YAML params, falling back to default bands."""
        if not raw_bands:
            return cls(
                [
                    FTEBand(up_to=Decimal("100"), max_fte=Decimal("1")),
                    FTEBand(up_to=Decimal("1000"), max_fte=Decimal("3")),
                    FTEBand(up_to=Decimal("10000"), max_fte=Decimal("10")),
                    FTEBand(up_to=None, max_fte=Decimal("40")),
                ]
            )
        parsed: list[FTEBand] = []
        for entry in raw_bands:
            up_to_raw = entry.get("up_to")
            up_to = Decimal(str(up_to_raw)) if up_to_raw is not None else None
            max_fte = Decimal(str(entry["max_fte"]))
            parsed.append(FTEBand(up_to=up_to, max_fte=max_fte))
        return cls(parsed)

    def _max_fte_for_hours(self, planned_hours: Decimal) -> Decimal:
        for band in self.bands:
            if band.up_to is None or planned_hours <= band.up_to:
                return band.max_fte
        return self.bands[-1].max_fte

    def evaluate(
        self,
        *,
        planned_hours: Decimal,
        available_days: int,
        hours_per_day: Decimal,
    ) -> CapacityCheckResult:
        required_days = math.ceil(planned_hours / hours_per_day)
        if available_days <= 0:
            return CapacityCheckResult(
                required_days=required_days,
                available_days=available_days,
                implied_fte=Decimal("999999.9"),
                max_allowed_fte=self._max_fte_for_hours(planned_hours),
                exceeds_limit=True,
            )
        implied_fte = (Decimal(required_days) / Decimal(available_days)).quantize(Decimal("0.1"))
        max_fte = self._max_fte_for_hours(planned_hours)
        return CapacityCheckResult(
            required_days=required_days,
            available_days=available_days,
            implied_fte=implied_fte,
            max_allowed_fte=max_fte,
            exceeds_limit=implied_fte > max_fte,
        )
