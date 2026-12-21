"""Public data contracts. User identity and verification decisions stay server-side."""

from datetime import date, datetime, timezone
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    model_validator,
    field_validator,
)
from pydantic.alias_generators import to_camel

MAX_FILES = 10
MAX_FILE = 5_000_000
MAX_ROWS = 500
MAX_BATCH_ROWS = 2000

Id = Annotated[str, Field(min_length=1, max_length=128)]
Year = Annotated[int, Field(ge=2000, le=2100)]
BatchStatus = Literal[
    "created",
    "uploading",
    "queued",
    "processing",
    "review_required",
    "ready",
    "applying",
    "completed",
    "partial",
    "failed",
    "cancelled",
    "expired",
]
DocumentStatus = Literal[
    "uploaded", "queued", "processing", "processed", "duplicate", "failed"
]
ImportStatus = Literal["new", "update", "existing", "duplicate", "conflict", "invalid"]
ConflictStatus = Literal[
    "open", "acknowledged", "snoozed", "accepted", "resolved", "obsolete"
]
Channel = Literal["in_app", "telegram"]


class Contract(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class BatchCreate(Contract):
    target_year: Year
    service: Literal["conference", "local", "auto"] = "auto"
    allow_external_ai: bool = Field(False, strict=True)


class ImportSummary(Contract):
    rows: int = Field(ge=0, le=MAX_BATCH_ROWS)
    new: int = Field(ge=0)
    updates: int = Field(ge=0)
    duplicates: int = Field(ge=0)
    existing: int = Field(ge=0)
    conflicts: int = Field(ge=0)
    invalid: int = Field(ge=0)

    @model_validator(mode="after")
    def totals(self):
        if (
            self.rows
            != self.new
            + self.updates
            + self.duplicates
            + self.existing
            + self.conflicts
            + self.invalid
        ):
            raise ValueError("Row counts do not match")
        return self


class ImportBatch(BatchCreate):
    batch_id: Id
    created_by: Id
    created_at: AwareDatetime
    expires_at: AwareDatetime
    status: BatchStatus
    revision: int = Field(ge=1)
    files_total: int = Field(ge=0, le=MAX_FILES)
    files_processed: int = Field(ge=0)
    files_failed: int = Field(ge=0)
    progress: int = Field(ge=0, le=100)
    summary: ImportSummary

    @model_validator(mode="after")
    def valid_batch(self):
        if (
            self.expires_at <= self.created_at
            or self.files_processed + self.files_failed > self.files_total
        ):
            raise ValueError("Inconsistent batch metadata")
        return self


class ImportDocument(Contract):
    document_id: Id
    batch_id: Id
    filename: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f]+$")
    format: Literal["xlsx", "csv", "pdf", "docx", "txt"]
    size_bytes: int = Field(gt=0, le=MAX_FILE)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: DocumentStatus
    rows_found: int = Field(ge=0, le=MAX_ROWS)
    error: str | None = Field(default=None, max_length=500)


class ImportManifest(Contract):
    batch_id: Id
    revision: int = Field(ge=1)
    documents: list[ImportDocument] = Field(min_length=1, max_length=MAX_FILES)

    @model_validator(mode="after")
    def check_documents(self):
        if any(d.batch_id != self.batch_id for d in self.documents):
            raise ValueError("Document from a different batch")
        for field in ("document_id", "sha256"):
            if len({getattr(d, field) for d in self.documents}) != len(self.documents):
                raise ValueError("Duplicate document")
        if sum(d.rows_found for d in self.documents) > MAX_BATCH_ROWS:
            raise ValueError("Batch row limit exceeded")
        return self


class SourceRef(Contract):
    document_id: Id
    sheet: str | None = Field(default=None, max_length=255)
    row: int | None = Field(default=None, ge=1)
    page: int | None = Field(default=None, ge=1)


class Evidence(SourceRef):
    field: Id
    fragment: str = Field(min_length=1, max_length=4000)


class EventSchedule(Contract):
    year: Year
    date_precision: Literal[
        "datetime", "date", "date_range", "month", "quarter", "year", "unknown"
    ]
    start: AwareDatetime | date | None = None
    end: AwareDatetime | date | None = None
    timezone: str | None = None
    month: int | None = Field(default=None, ge=1, le=12)
    quarter: int | None = Field(default=None, ge=1, le=4)

    @field_validator("start", "end", mode="before")
    @classmethod
    def calendar_value(cls, value):
        if value is not None and not isinstance(value, date):
            if not isinstance(value, str) or (len(value) != 10 and "T" not in value):
                raise ValueError("Expected an ISO date or timestamp")
            if len(value) == 10:
                return date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def check_precision(self):
        precision = self.date_precision
        if (self.month is not None) != (precision == "month") or (
            self.quarter is not None
        ) != (precision == "quarter"):
            raise ValueError("Specify only the applicable month or quarter")
        try:
            zone = ZoneInfo(self.timezone) if self.timezone else None
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Unknown time zone") from exc
        if precision == "datetime":
            if not zone or not isinstance(self.start, datetime):
                raise ValueError("Timed event needs a start and IANA zone")
            for instant in (self.start, self.end):
                if instant is not None and (
                    not isinstance(instant, datetime)
                    or instant.astimezone(zone).utcoffset() != instant.utcoffset()
                ):
                    raise ValueError("Time offset must agree with the event zone")
            if self.end and self.end.astimezone(timezone.utc) <= self.start.astimezone(
                timezone.utc
            ):
                raise ValueError("Invalid timed interval")
        elif precision in ("date", "date_range"):
            if type(self.start) is not date or (
                precision == "date" and self.end is not None
            ):
                raise ValueError("Expected a calendar date")
            # In source documents the last day is inclusive.
            if precision == "date_range" and (
                type(self.end) is not date or self.end <= self.start
            ):
                raise ValueError("Invalid date range")
        elif self.start is not None or self.end is not None:
            raise ValueError("Approximate dates cannot reserve time")
        if self.start and self.start.year != self.year:
            raise ValueError("Start year differs from edition year")
        return self


class EventFields(EventSchedule):
    service: Literal["conference", "local"]
    title: str = Field(min_length=1, max_length=400)
    event_type: Id
    organizer: str | None = None
    country: str | None = None
    city: str | None = None
    venue: str | None = None
    attendance_mode: Literal["online", "offline", "hybrid"] | None = None
    registration_deadline: AwareDatetime | date | None = None
    registration_url: HttpUrl | None = None
    official_url: HttpUrl | None = None
    price: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    topics: list[Id] = Field(default_factory=list, max_length=50)
    description: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def safe_links(self):
        for url in (self.registration_url, self.official_url):
            if url and (url.scheme != "https" or url.username or url.password):
                raise ValueError("Expected an HTTPS link without credentials")
        return self


class EventCandidate(EventFields):
    candidate_id: Id
    batch_id: Id
    occurrence_id: Id | None = None
    source_refs: list[SourceRef] = Field(min_length=1)
    evidence: list[Evidence] = Field(default_factory=list)
    import_status: ImportStatus
    verification_status: Literal[
        "pending", "verified", "disputed", "stale", "cancelled"
    ] = "pending"

    @model_validator(mode="after")
    def check_sources(self):
        documents = {ref.document_id for ref in self.source_refs}
        if any(e.document_id not in documents for e in self.evidence):
            raise ValueError("Evidence must refer to a source document")
        return self


class ApplySelection(Contract):
    candidate_ids: list[Id] = Field(min_length=1, max_length=MAX_BATCH_ROWS)

    @model_validator(mode="after")
    def unique_selection(self):
        if len(set(self.candidate_ids)) != len(self.candidate_ids):
            raise ValueError("Repeated candidate")
        return self


class CalendarConflict(Contract):
    conflict_id: Id
    scope: Literal["personal", "catalog"]
    event_a: Id
    event_b: Id | None = None
    type: Literal[
        "full_overlap",
        "partial_overlap",
        "nested",
        "same_day",
        "travel",
        "external_busy",
    ]
    severity: Literal["low", "medium", "high"]
    certainty: Literal["exact", "potential"]
    overlap_start: AwareDatetime | None = None
    overlap_end: AwareDatetime | None = None
    duration_minutes: float | None = Field(default=None, gt=0)
    status: ConflictStatus
    reason: str = Field(min_length=1, max_length=500)
    detected_at: AwareDatetime
    schedule_revision: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_conflict(self):
        if self.type == "external_busy":
            if self.scope != "personal" or self.event_b is not None:
                raise ValueError("External busy time must be private")
        elif not self.event_b or self.event_a >= self.event_b:
            raise ValueError("Expected two distinct event IDs in canonical order")
        values = (self.overlap_start, self.overlap_end, self.duration_minutes)
        if self.certainty == "potential" or self.type in ("travel", "same_day"):
            if any(v is not None for v in values):
                raise ValueError("No exact interval for a potential conflict or travel")
        elif (
            any(v is None for v in values)
            or (
                self.overlap_end.astimezone(timezone.utc)
                - self.overlap_start.astimezone(timezone.utc)
            ).total_seconds()
            / 60
            != self.duration_minutes
        ):
            raise ValueError("Inconsistent overlap duration")
        return self


class ConflictDecision(Contract):
    schedule_revision: int = Field(ge=1)
    action: Literal["acknowledge", "accept", "snooze"]
    until: AwareDatetime | None = None

    @model_validator(mode="after")
    def check_snooze(self):
        if (self.action == "snooze") != (self.until is not None):
            raise ValueError("Only snooze needs an end time")
        return self


class ConflictReminders(Contract):
    channels: set[Channel]
    minutes_before: set[Annotated[int, Field(gt=0, le=43200)]] = Field(max_length=10)


class ConflictNotification(Contract):
    notification_id: Id
    user_id: Id
    type: Literal["calendar_conflict"]
    conflict_id: Id
    schedule_revision: int = Field(ge=1)
    channel: Channel
    scheduled_at: AwareDatetime
    status: Literal["pending", "sending", "sent", "failed", "cancelled", "uncertain"]
    deduplication_key: Id
    attempts: int = Field(ge=0)
