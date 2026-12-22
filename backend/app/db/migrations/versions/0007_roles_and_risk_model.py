"""Add roles, open listings and the risk model setting, and index checks by date

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-22
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # All empty for existing assets: nobody has chosen a role, and the next
    # check fills in what it sees, including which listings are open.
    existing = _columns("hostnames")
    with op.batch_alter_table("hostnames", schema=None) as batch_op:
        for name in ("role", "seen_role"):
            if name not in existing:
                batch_op.add_column(sa.Column(name, sa.String(length=10), nullable=True))
        if "open_listings" not in existing:
            batch_op.add_column(sa.Column("open_listings", sa.JSON(), nullable=True))
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("check_histories")}
    if "ix_check_histories_hostname_created" not in indexes:
        op.create_index("ix_check_histories_hostname_created", "check_histories", ["hostname_id", "created", "id"])
    # 1 for every install: score 2 is a preview until 2.0, and an upgrade must
    # not move anyone's scores.
    if "risk_model" not in _columns("app_settings"):
        with op.batch_alter_table("app_settings", schema=None) as batch_op:
            batch_op.add_column(sa.Column("risk_model", sa.Integer(), nullable=False, server_default="1"))


def downgrade() -> None:
    op.drop_index("ix_check_histories_hostname_created", table_name="check_histories")
    with op.batch_alter_table("app_settings", schema=None) as batch_op:
        batch_op.drop_column("risk_model")
    with op.batch_alter_table("hostnames", schema=None) as batch_op:
        batch_op.drop_column("open_listings")
        batch_op.drop_column("seen_role")
        batch_op.drop_column("role")
