"""Store the selected demonstration address and its coordinates."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("service_requests") as batch:
        batch.add_column(sa.Column("map_address_id", sa.String(40)))
        batch.add_column(sa.Column("map_address", sa.String(255)))
        batch.add_column(sa.Column("latitude", sa.Double()))
        batch.add_column(sa.Column("longitude", sa.Double()))
        batch.drop_constraint("ck_service_requests_location_nonempty", type_="check")
        batch.create_check_constraint(
            "ck_service_requests_location",
            """
            (map_address_id IS NULL AND map_address IS NULL
                AND latitude IS NULL AND longitude IS NULL
                AND length(trim(location)) > 0)
            OR
            (map_address_id IS NOT NULL AND map_address IS NOT NULL
                AND latitude IS NOT NULL AND longitude IS NOT NULL
                AND length(trim(map_address)) > 0)
            """,
        )


def downgrade() -> None:
    # PostgreSQL остановит откат, если адрес с уточнениями превышает 255 символов.
    op.execute(
        """
        UPDATE service_requests
        SET location = map_address
            || CASE WHEN location = '' THEN '' ELSE ', ' || location END
        WHERE map_address IS NOT NULL
        """
    )
    with op.batch_alter_table("service_requests") as batch:
        batch.drop_constraint("ck_service_requests_location", type_="check")
        batch.drop_column("longitude")
        batch.drop_column("latitude")
        batch.drop_column("map_address")
        batch.drop_column("map_address_id")
        batch.create_check_constraint(
            "ck_service_requests_location_nonempty", "length(trim(location)) > 0"
        )
