"""Save AI review results and the draft text revision."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("service_requests") as batch:
        batch.add_column(
            sa.Column("text_revision", sa.Integer(), server_default="0", nullable=False)
        )
        batch.add_column(sa.Column("ai_check_status", sa.String(13)))
        batch.add_column(sa.Column("ai_questions", sa.JSON()))
        batch.create_check_constraint(
            "ai_check_status",
            "ai_check_status IN ('ready', 'needs_details', 'unavailable')",
        )


def downgrade() -> None:
    with op.batch_alter_table("service_requests") as batch:
        batch.drop_constraint("ai_check_status", type_="check")
        batch.drop_column("ai_questions")
        batch.drop_column("ai_check_status")
        batch.drop_column("text_revision")
