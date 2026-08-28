"""Explicit PostgreSQL adapter; never imported by the default Demo profile."""

from database.metadata import SCHEMA_NAME

__all__ = ["SCHEMA_NAME"]
