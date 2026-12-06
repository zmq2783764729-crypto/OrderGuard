"""Track short-transaction investigation claims."""
from alembic import op
import sqlalchemy as sa

revision = "8e52a0b891c4"
down_revision = "45ca7676968e"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("anomaly_cases", sa.Column("investigation_attempt_id", sa.UUID(), nullable=True))
    op.add_column("anomaly_cases", sa.Column("investigation_started_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("anomaly_cases", "investigation_started_at")
    op.drop_column("anomaly_cases", "investigation_attempt_id")
