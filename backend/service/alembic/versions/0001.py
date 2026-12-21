"""Initial team schema; legacy import is a separate verified operation."""

from alembic import op
from backend.service.schema import baseline_tables, metadata

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    metadata.create_all(op.get_bind(), tables=baseline_tables)
    op.execute("INSERT INTO service_lock(id,value) VALUES(1,0)")


def downgrade():
    raise RuntimeError(
        "Destructive downgrade disabled; restore a verified backup instead"
    )
