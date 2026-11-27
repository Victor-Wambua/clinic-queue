"""Minimal `TextChoices`: a str enum whose members carry a label, like Django's."""

from __future__ import annotations

import enum


class TextChoices(str, enum.Enum):  # noqa: UP042 (mirrors Django's own definition)
    def __new__(cls, value, label=None):
        member = str.__new__(cls, value)
        member._value_ = value
        member.label = label if label is not None else value.replace("_", " ").title()
        return member

    def __str__(self) -> str:
        return str(self.value)

    def __format__(self, spec: str) -> str:
        return format(str(self.value), spec)
