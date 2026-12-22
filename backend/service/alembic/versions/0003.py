"""Batch import, event occurrences and personal calendar conflicts."""

from alembic import op
from backend.service.schema import metadata

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TABLES = (
    "import_batches",
    "import_documents",
    "event_occurrences",
    "import_candidates",
    "import_evidence",
    "import_resolutions",
    "calendar_conflicts",
    "conflict_decisions",
    "notification_preferences",
)


def upgrade():
    for name in TABLES:
        metadata.tables[name].create(op.get_bind())


def downgrade():
    raise RuntimeError("Restore a verified backup instead")
