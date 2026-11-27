"""Typed domain exception hierarchy for OptiForge."""

from __future__ import annotations


class OptiForgeError(Exception):
    """Base exception for all domain and engine errors."""

    status_code: int = 400
    code: str = "optiforge_error"

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class SchemaImportError(OptiForgeError):
    """Raised when uploaded CSV/XLSX spreadsheets cannot be parsed or mapped."""

    status_code = 422
    code = "schema_import_error"


class DatasetValidationError(OptiForgeError):
    """Raised when dataset references or constraints are structurally invalid."""

    status_code = 422
    code = "dataset_validation_error"


class InfeasibleProblemError(OptiForgeError):
    """Raised when hard constraints make any valid schedule impossible."""

    status_code = 422
    code = "infeasible_problem"


class ResourceNotFoundError(OptiForgeError):
    """Raised when a dataset, run, or preset is not found."""

    status_code = 404
    code = "not_found"


class OptimisticLockError(OptiForgeError):
    """Raised on concurrent save when client's expected_version is stale."""

    status_code = 409
    code = "optimistic_lock_conflict"
