"""Application error types and consistent JSON error responses.

Every error the API returns (validation failure, not-found, ingestion
rejection, unexpected failure) is shaped the same way:

    {"error": {"code": "...", "message": "...", "details": {...}}}

so frontend/API consumers never have to special-case error shapes.
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.logging import get_logger

logger = get_logger(__name__)


class AppError(Exception):
    """Base class for all application errors with a stable error code."""

    code: str = "internal_error"
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class InvalidRepositoryUrlError(AppError):
    code = "invalid_repository_url"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


class UnsupportedRepositoryHostError(AppError):
    code = "unsupported_repository_host"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


class RepositoryNotFoundError(AppError):
    code = "repository_not_found"
    status_code = status.HTTP_404_NOT_FOUND


class AnalysisJobNotFoundError(AppError):
    code = "analysis_job_not_found"
    status_code = status.HTTP_404_NOT_FOUND


class NodeNotFoundError(AppError):
    code = "node_not_found"
    status_code = status.HTTP_404_NOT_FOUND


class RepositoryUnavailableError(AppError):
    """Repository does not exist, is private, or GitHub metadata could not be resolved."""

    code = "repository_unavailable"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


class RepositoryTooLargeError(AppError):
    code = "repository_too_large"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


class CloneTimeoutError(AppError):
    code = "clone_timeout"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


class CloneFailedError(AppError):
    code = "clone_failed"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


class SourceSnapshotUnavailableError(AppError):
    """Neither the job's own clone workspace nor a fresh exact-commit
    fetch could produce the analyzed commit's actual source — raised by
    app/services/semantic/function_context.py, never satisfied by
    substituting a different commit's content."""

    code = "source_snapshot_unavailable"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


class SemanticGenerationJobNotFoundError(AppError):
    code = "semantic_generation_job_not_found"
    status_code = status.HTTP_404_NOT_FOUND


class SemanticExplanationNotFoundError(AppError):
    code = "semantic_explanation_not_found"
    status_code = status.HTTP_404_NOT_FOUND


class UnsupportedNodeTypeError(AppError):
    """A semantic-explanation request targeted a node that is not a
    function or method (Phase 3B's explicit scope)."""

    code = "unsupported_node_type"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


def _error_body(code: str, message: str, details: dict[str, Any] | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(exc.code, exc.message, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_error_body(
                "validation_error",
                "Request payload failed validation.",
                {"errors": exc.errors()},
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception while processing %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_error_body("internal_error", "An unexpected error occurred."),
        )
