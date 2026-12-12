"""Persist customer submission idempotency keys."""
from alembic import op
import sqlalchemy as sa

revision = "0003_submissions"
down_revision = "0002_usage_counters"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "submissions",
        sa.Column("customer_email", sa.String(200), primary_key=True),
        sa.Column("request_key", sa.String(128), primary_key=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("ticket_id", sa.String(64), sa.ForeignKey("tickets.ticket_id"), nullable=False, unique=True),
    )


def downgrade():
    op.drop_table("submissions")
