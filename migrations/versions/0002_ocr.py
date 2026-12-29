"""Диагностика и область распознавания."""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("readings", sa.Column("ocr_details", sa.String(), nullable=True))
    op.add_column("readings", sa.Column("ocr_region", sa.String(), nullable=True))


def downgrade():
    op.drop_column("readings", "ocr_region")
    op.drop_column("readings", "ocr_details")
