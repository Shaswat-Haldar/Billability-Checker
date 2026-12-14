"""Typed domain exceptions for the Billability Checker."""


class BillabilityError(Exception):
    """Base exception for all billability checker errors."""


class ConfigError(BillabilityError):
    """Raised when configuration or ruleset YAML is invalid."""


class DataValidationError(BillabilityError):
    """Raised when uploaded input files fail structural or safety validation."""

    def __init__(
        self,
        message: str,
        *,
        missing_columns: list[str] | None = None,
        unexpected_columns: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.missing_columns = missing_columns or []
        self.unexpected_columns = unexpected_columns or []


class RuleExecutionError(BillabilityError):
    """Raised when a rule encounters an unexpected internal error."""
