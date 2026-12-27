"""Safe classification for worker logs. Never render exception messages."""
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.ai_budget import BudgetDeferred


def safe_error_category(exc: Exception) -> str:
    if isinstance(exc, SQLAlchemyError):
        return "database"
    if isinstance(exc, BudgetDeferred):
        return "budget_deferred"
    if isinstance(exc, HTTPException):
        return "ai_service"
    if isinstance(exc, TimeoutError) or type(exc).__name__.endswith("Timeout"):
        return "timeout"
    if isinstance(exc, (ValueError, TypeError, KeyError, IndexError)):
        return "validation"
    return "worker_error"
