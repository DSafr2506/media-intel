from sqlalchemy import (
    MetaData,
    CheckConstraint,
    ForeignKeyConstraint,
    UniqueConstraint,
    Table,
    Column,
    String,
    Text,
    Integer,
    ForeignKey,
    Index,
    LargeBinary,
)

metadata = MetaData()


def table(name, *columns, **kwargs):
    return Table(name, metadata, *columns, **kwargs)


def ident(name="id"):
    return Column(name, String(128), primary_key=True)


def required(name, kind=Text):
    return Column(name, kind, nullable=False)


entries = table(
    "entries",
    ident(),
    required("payload"),
    Column("revision", Integer, nullable=False, server_default="0"),
)
sources = table("sources", ident(), required("payload"))
subscribers = table("subscribers", ident("chat_id"), required("payload"))
settings = table("settings", ident("key"), required("value"))
outbox = table(
    "outbox",
    ident(),
    required("chat_id"),
    required("payload"),
    Column("status", String(20), nullable=False, server_default="pending"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("retry_at", String(40)),
    Column("message_id", Integer),
    Column("error", Text),
    required("created_at", String(40)),
)
users = table(
    "users",
    ident(),
    Column("email", String(254), unique=True, nullable=False),
    required("name", String(100)),
    required("password"),
    required("role", String(20)),
    Column("active", Integer, nullable=False, server_default="1"),
    required("created_at", String(40)),
)
sessions = table(
    "sessions",
    ident(),
    Column(
        "user_id",
        String(128),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    required("csrf"),
    required("expires_at", String(40)),
)
invites = table(
    "invites",
    ident(),
    required("role", String(20)),
    required("expires_at", String(40)),
    Column("used_by", String(128)),
)
plans = table(
    "plans",
    Column(
        "user_id",
        String(128),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("event_id", String(128), ForeignKey("entries.id"), primary_key=True),
    required("decision", String(20)),
    required("note"),
    required("visibility", String(20)),
    required("revision", Integer),
    Column("calendar_revision", Integer, nullable=False, server_default="0"),
    required("updated_at", String(40)),
)
feeds = table(
    "feeds",
    ident(),
    Column(
        "user_id",
        String(128),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    required("created_at", String(40)),
)
audit = table(
    "audit",
    ident(),
    required("actor"),
    required("action"),
    required("target"),
    required("created_at", String(40)),
)
login_attempts = table(
    "login_attempts",
    ident(),
    required("attempts", Integer),
    required("until_at", String(40)),
)
pairings = table(
    "pairings",
    ident(),
    Column(
        "user_id",
        String(128),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    required("kind", String(20)),
    required("expires_at", String(40)),
)
telegram_links = table(
    "telegram_links",
    Column(
        "user_id",
        String(128),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("chat_id", String(128), unique=True, nullable=False),
)
devices = table(
    "devices",
    ident(),
    Column(
        "user_id",
        String(128),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    required("name", String(100)),
    required("created_at", String(40)),
    Column("last_seen", String(40)),
)
revisions = table(
    "event_revisions",
    ident(),
    Column("event_id", String(128), ForeignKey("entries.id"), nullable=False),
    required("payload"),
    required("observed_at", String(40)),
)
service_lock = table(
    "service_lock", Column("id", Integer, primary_key=True), required("value", Integer)
)
Index("outbox_pending", outbox.c.status, outbox.c.retry_at)
Index("sessions_expiry", sessions.c.expires_at)
Index("revisions_event", revisions.c.event_id, revisions.c.observed_at)

source_documents = table(
    "source_documents",
    ident(),
    required("url"),
    required("content_hash", String(64)),
    required("body", LargeBinary),
    required("observed_at", String(40)),
)

conference_series = table(
    "conference_series", ident(), Column("identity", Text, nullable=False, unique=True)
)
conference_editions = table(
    "conference_editions",
    ident(),
    Column(
        "series_id", String(128), ForeignKey("conference_series.id"), nullable=False
    ),
    required("year", Integer),
    Column(
        "event_id", String(128), ForeignKey("entries.id"), nullable=False, unique=True
    ),
    required("seed"),
    required("step", String(32)),
)
Index(
    "series_year",
    conference_editions.c.series_id,
    conference_editions.c.year,
    unique=True,
)
registry_rows = table(
    "registry_rows",
    Column("snapshot", String(64), primary_key=True),
    Column("sheet", Text, primary_key=True),
    Column("row_number", Integer, primary_key=True),
    Column(
        "edition_id", String(128), ForeignKey("conference_editions.id"), nullable=False
    ),
)
registry_aliases = table(
    "registry_aliases",
    Column("event_id", String(128), ForeignKey("entries.id"), primary_key=True),
    Column(
        "edition_id", String(128), ForeignKey("conference_editions.id"), nullable=False
    ),
)

# Keep the original creation path independent of later migrations.
baseline_tables = tuple(metadata.sorted_tables)


def reference(name, target, *, cascade=False, optional=False):
    return Column(
        name,
        String(128),
        ForeignKey(target, ondelete="CASCADE" if cascade else None),
        nullable=optional,
    )


def version():
    return Column("revision", Integer, nullable=False, server_default="1")


import_batches = table(
    "import_batches",
    ident(),
    reference("created_by", "users.id"),
    required("target_year", Integer),
    required("service", String(16)),
    required("status", String(24)),
    version(),
    required("created_at", String(40)),
    required("expires_at", String(40)),
    required("idempotency_key", String(128)),
    required("allow_external_ai", Integer),
    Column("summary", Text),
    UniqueConstraint("created_by", "idempotency_key"),
    CheckConstraint("target_year BETWEEN 2000 AND 2100 AND revision > 0"),
    CheckConstraint("allow_external_ai IN (0,1)"),
)
Index("batch_queue", import_batches.c.status, import_batches.c.created_at)
Index("batch_expiry", import_batches.c.expires_at)

import_documents = table(
    "import_documents",
    ident(),
    reference("batch_id", "import_batches.id", cascade=True),
    required("filename", String(255)),
    required("format", String(8)),
    required("size_bytes", Integer),
    required("sha256", String(64)),
    required("status", String(24)),
    required("rows_found", Integer),
    Column("error", Text),
    UniqueConstraint("batch_id", "id"),
    UniqueConstraint("batch_id", "sha256"),
    CheckConstraint(
        "size_bytes BETWEEN 1 AND 5000000 AND rows_found BETWEEN 0 AND 500"
    ),
)

# Multiple occurrences can share an edition. Each gets its own calendar entry.
event_occurrences = table(
    "event_occurrences",
    ident(),
    reference("event_id", "entries.id"),
    reference("edition_id", "conference_editions.id", optional=True),
    required("series_key", String(128)),
    required("occurrence_key", String(128)),
    UniqueConstraint("event_id"),
    UniqueConstraint("series_key", "occurrence_key"),
)

import_candidates = table(
    "import_candidates",
    ident(),
    reference("batch_id", "import_batches.id", cascade=True),
    reference("occurrence_id", "event_occurrences.id", optional=True),
    required("status", String(24)),
    required("payload"),
    version(),
    UniqueConstraint("batch_id", "id"),
    CheckConstraint("revision > 0"),
)
Index("candidate_review", import_candidates.c.batch_id, import_candidates.c.status)

import_evidence = table(
    "import_evidence",
    ident(),
    required("batch_id", String(128)),
    required("candidate_id", String(128)),
    required("document_id", String(128)),
    required("field", String(128)),
    required("fragment"),
    Column("sheet", String(255)),
    Column("row_number", Integer),
    Column("page", Integer),
    ForeignKeyConstraint(
        ["batch_id", "document_id"],
        ["import_documents.batch_id", "import_documents.id"],
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["batch_id", "candidate_id"],
        ["import_candidates.batch_id", "import_candidates.id"],
        ondelete="CASCADE",
    ),
    CheckConstraint("row_number > 0 AND page > 0"),
)
Index("candidate_evidence", import_evidence.c.candidate_id)

import_resolutions = table(
    "import_resolutions",
    ident(),
    reference("candidate_id", "import_candidates.id", cascade=True),
    reference("actor_id", "users.id"),
    required("revision", Integer),
    required("decision"),
    required("created_at", String(40)),
    UniqueConstraint("candidate_id", "revision"),
)

calendar_conflicts = table(
    "calendar_conflicts",
    ident(),
    reference("user_id", "users.id", cascade=True),
    reference("event_a", "entries.id"),
    reference("event_b", "entries.id", optional=True),
    required("pair_key", String(128)),
    required("schedule_revision", Integer),
    required("status", String(24)),
    required("payload"),
    required("detected_at", String(40)),
    UniqueConstraint("user_id", "pair_key"),
    UniqueConstraint("user_id", "id"),
    CheckConstraint("event_b IS NULL OR event_a < event_b"),
    CheckConstraint("schedule_revision > 0"),
)
Index("personal_conflicts", calendar_conflicts.c.user_id, calendar_conflicts.c.status)

conflict_decisions = table(
    "conflict_decisions",
    ident(),
    required("user_id", String(128)),
    required("conflict_id", String(128)),
    required("schedule_revision", Integer),
    required("action", String(24)),
    Column("snooze_until", String(40)),
    required("created_at", String(40)),
    ForeignKeyConstraint(
        ["user_id", "conflict_id"],
        ["calendar_conflicts.user_id", "calendar_conflicts.id"],
        ondelete="CASCADE",
    ),
    CheckConstraint("schedule_revision > 0"),
    CheckConstraint(
        "(action = 'snooze' AND snooze_until IS NOT NULL) OR "
        "(action IN ('accept','acknowledge') AND snooze_until IS NULL)"
    ),
)
Index(
    "conflict_history",
    conflict_decisions.c.conflict_id,
    conflict_decisions.c.schedule_revision,
)

notification_preferences = table(
    "notification_preferences",
    Column(
        "user_id",
        String(128),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    required("channels"),
    required("minutes_before"),
    version(),
)
