"""Domain models for Uruguayan financial news curation and attribution."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def validate_http_url(url: str) -> str:
    """Validate that a URL uses an explicit http or https scheme with a host."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URL must use http or https scheme with a valid host.")
    return cleaned


def normalize_utc_naive(dt: datetime) -> datetime:
    """Normalize an aware or naive datetime to naive UTC."""
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


class NewsSourceType(StrEnum):
    """Supported feed origin types."""

    OFFICIAL = "official"
    CREATOR = "creator"


class FinancialNewsCategory(StrEnum):
    """Financial domains relevant to Uruguayan households."""

    PATENTE = "patente"
    IMPUESTOS = "impuestos"
    DOLAR = "dolar"
    TARIFAS = "tarifas"
    AHORRO = "ahorro"
    SALARIOS = "salarios"
    GENERAL = "general"


class NewsSource(BaseModel):
    """Curated RSS/Atom source configuration."""

    model_config = ConfigDict(frozen=True)

    id: int | None = None
    name: str = Field(min_length=1, max_length=120)
    source_type: NewsSourceType
    feed_url: str
    active: bool = True

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Source name cannot be blank.")
        return stripped

    @field_validator("feed_url")
    @classmethod
    def _validate_feed_url(cls, value: str) -> str:
        return validate_http_url(value)


class RawNewsItem(BaseModel):
    """Normalized item fetched from an external RSS or YouTube Atom feed."""

    model_config = ConfigDict(frozen=True)

    external_id: str = Field(min_length=1, max_length=255)
    source_name: str = Field(min_length=1, max_length=120)
    source_type: NewsSourceType
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(default="", max_length=300)
    url: str
    published_at: datetime

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        return validate_http_url(value)

    @field_validator("published_at")
    @classmethod
    def _normalize_published_at(cls, value: datetime) -> datetime:
        return normalize_utc_naive(value)


class FinancialBrief(BaseModel):
    """Curated financial brief displayed in the dashboard banner with attribution."""

    model_config = ConfigDict(frozen=True)

    id: int | None = None
    external_id: str = Field(min_length=1, max_length=255)
    category: FinancialNewsCategory = FinancialNewsCategory.GENERAL
    headline: str = Field(min_length=1, max_length=200)
    impact_line: str = Field(min_length=1, max_length=280)
    official_source_name: str | None = None
    official_url: str | None = None
    creator_name: str | None = None
    creator_video_title: str | None = None
    creator_video_url: str | None = None
    published_at: datetime
    expires_at: datetime

    @field_validator("official_url", "creator_video_url")
    @classmethod
    def _validate_optional_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        return validate_http_url(stripped)

    @field_validator("published_at", "expires_at")
    @classmethod
    def _normalize_dates(cls, value: datetime) -> datetime:
        return normalize_utc_naive(value)

    @model_validator(mode="after")
    def _validate_attribution_and_window(self) -> FinancialBrief:
        if not self.official_url and not self.creator_video_url:
            raise ValueError(
                "FinancialBrief requires at least official_url or creator_video_url."
            )
        if self.official_url and not (
            self.official_source_name and self.official_source_name.strip()
        ):
            raise ValueError(
                "official_source_name is required when official_url is provided."
            )
        if self.creator_video_url and not (
            self.creator_name and self.creator_name.strip()
        ):
            raise ValueError(
                "creator_name is required when creator_video_url is provided."
            )
        if self.expires_at <= self.published_at:
            raise ValueError("expires_at must be strictly after published_at.")
        return self


class IngestionSummary(BaseModel):
    """Result metrics produced by a background news sync run."""

    model_config = ConfigDict(frozen=True)

    sources_processed: int = 0
    sources_failed: int = 0
    briefs_created: int = 0
    briefs_updated: int = 0
    briefs_linked: int = 0
    items_skipped: int = 0
