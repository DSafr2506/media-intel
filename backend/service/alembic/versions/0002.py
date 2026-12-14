"""Persistent series, editions and source row provenance."""

from alembic import op
from backend.service.schema import (
    conference_series,
    conference_editions,
    registry_rows,
    registry_aliases,
)

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    # 0001 uses current metadata on fresh installations.
    for table in (
        conference_series,
        conference_editions,
        registry_rows,
        registry_aliases,
    ):
        table.create(op.get_bind(), checkfirst=True)


def downgrade():
    raise RuntimeError("Restore a verified backup instead")
