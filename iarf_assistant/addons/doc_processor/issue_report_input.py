"""The shape of an issue report at the tool, so that a refusal names the field."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, WithJsonSchema

from .extraction_issues import (
    KEY_PATTERN,
    MAX_REFERENCES,
    MAX_SUGGESTED_READINGS,
    IssueReportValidationError,
    checked_reference_url,
    checked_text,
)


def _text(maximum: int, *, nonempty: bool = False) -> Callable[[str], str]:
    def check(value: str) -> str:
        try:
            return checked_text(value, maximum, nonempty=nonempty)
        except IssueReportValidationError as error:
            reason = (
                f"has more than {maximum:,} characters"
                if error.code == "issue_report_limit"
                else "is empty or holds control characters"
            )
            raise ValueError(reason) from None

    return check


def _url(value: str) -> str:
    try:
        return checked_reference_url(value)
    except IssueReportValidationError:
        message = "is not a complete http or https address of at most 2,048 characters"
        raise ValueError(message) from None


def _schema(maximum: int, minimum: int = 0) -> WithJsonSchema:
    limits = {"minLength": minimum} if minimum else {}
    return WithJsonSchema({"type": "string", "maxLength": maximum, **limits})


class IssueReference(BaseModel):
    """A source that supports or explains a report."""

    model_config = ConfigDict(extra="forbid", strict=True)

    url: Annotated[str, AfterValidator(_url), _schema(2048, 1)]
    title: Annotated[str, AfterValidator(_text(300)), _schema(300)]
    note: Annotated[str, AfterValidator(_text(1000)), _schema(1000)]


class IssueReport(BaseModel):
    """One uncertainty or problem of an extraction."""

    model_config = ConfigDict(extra="forbid", strict=True)

    key: str = Field(
        pattern=f"^{KEY_PATTERN}$",
        description="Your own name for the report: a letter, then letters, digits, _ or -.",
    )
    kind: Literal[
        "ambiguous_text",
        "name_check",
        "structure",
        "diagram",
        "source_damage",
        "other",
    ]
    excerpt: Annotated[str, AfterValidator(_text(2000)), _schema(2000)]
    reason: Annotated[str, AfterValidator(_text(2000, nonempty=True)), _schema(2000, 1)]
    suggested_readings: list[
        Annotated[str, AfterValidator(_text(500)), _schema(500)]
    ] = Field(max_length=MAX_SUGGESTED_READINGS)
    references: list[IssueReference] = Field(max_length=MAX_REFERENCES)


__all__ = ["IssueReference", "IssueReport"]
