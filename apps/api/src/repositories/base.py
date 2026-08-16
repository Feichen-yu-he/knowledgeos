"""Declarative base for future SQLAlchemy domain models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all persistent business entities."""
