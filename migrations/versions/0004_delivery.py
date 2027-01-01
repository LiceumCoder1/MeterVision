"""Калибровка, жизненный цикл уведомлений и доставка."""

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"


def upgrade():
    op.add_column("meters", sa.Column("calibration", sa.String()))
    op.add_column("notifications", sa.Column("kind", sa.String()))
    op.add_column(
        "notifications",
        sa.Column("active", sa.Boolean(), nullable=False, server_default="1"),
    )
    op.execute("UPDATE notifications SET active=0")
    op.execute("""UPDATE notifications SET active=1,kind=a.kind FROM anomalies a
    WHERE notifications.id=(SELECT max(n.id) FROM notifications n WHERE n.reading_id=a.reading_id AND n.message=a.message)
    AND (SELECT count(*) FROM anomalies b WHERE b.reading_id=a.reading_id AND b.message=a.message)=1""")
    op.create_index("uq_notice", "notifications", ["reading_id", "kind"], unique=True)
    with op.batch_alter_table(
        "billing_events",
        recreate="always",
        table_args=(
            sa.CheckConstraint(
                "status IN ('pending','sending','retry','sent','failed')"
            ),
        ),
    ) as b:
        for name in ("payload", "last_error", "response"):
            b.add_column(sa.Column(name, sa.String()))
        for name in ("next_at", "attempts"):
            b.add_column(
                sa.Column(name, sa.Integer(), server_default="0", nullable=False)
            )
        b.add_column(sa.Column("delivered_at", sa.Integer()))
    op.execute(
        "UPDATE billing_events SET status='failed',last_error='Нет снимка старой версии' WHERE status!='sent'"
    )
    op.create_index("ix_due", "billing_events", ["status", "next_at"])


def downgrade():
    op.drop_index("ix_due", table_name="billing_events")
    op.execute(
        "UPDATE billing_events SET status='pending' WHERE status IN ('retry','sending')"
    )
    with op.batch_alter_table(
        "billing_events",
        recreate="always",
        table_args=(sa.CheckConstraint("status IN ('pending','sent','failed')"),),
    ) as b:
        for name in (
            "payload",
            "last_error",
            "response",
            "next_at",
            "attempts",
            "delivered_at",
        ):
            b.drop_column(name)
    op.drop_index("uq_notice", table_name="notifications")
    op.drop_column("notifications", "kind")
    op.drop_column("notifications", "active")
    op.drop_column("meters", "calibration")
