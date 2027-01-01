"""Настройки по ресурсу, версии доступа и индексы административных выборок."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

INDEXES = [
    ("ix_reading_period", "readings", ["status", "taken_at"]),
    ("ix_events_time", "anomalies", ["created_at"]),
    ("ix_audit_time", "audit_log", ["created_at"]),
    ("ix_policy_resource", "anomaly_settings", ["kind", "id"]),
]


def upgrade():
    op.add_column("anomaly_settings", sa.Column("kind", sa.String(), nullable=True))
    op.add_column(
        "users", sa.Column("revision", sa.Integer(), server_default="1", nullable=False)
    )
    for name, table, cols in INDEXES:
        op.create_index(name, table, cols)


def downgrade():
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_column("users", "revision")
    op.drop_column("anomaly_settings", "kind")
