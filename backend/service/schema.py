from sqlalchemy import (
    MetaData,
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
