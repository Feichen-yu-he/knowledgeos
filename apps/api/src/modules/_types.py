"""Small SQLAlchemy type helpers shared by bounded-context models."""

from enum import Enum


def enum_values(enum_class: type[Enum]) -> list[str]:
    """Persist enum values (for example, ``active``) rather than Python member names."""
    return [str(member.value) for member in enum_class]
