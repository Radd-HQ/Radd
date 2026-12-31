"""d1048mailraw: where the email copies of deleted issues are (RADD-1048)

`mail_messages` cascades with its issue, taking the only pointer to the stored copy of the
email with it, so nothing could ever delete those bytes. Deleting an issue now records the
pointer here, and the cleanup works through it.

Copies orphaned before this revision are not recoverable from the database.

Revision ID: d1048mailraw
Revises: d1572actorrecent
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from alembic import op

revision = "d1048mailraw"
down_revision = "d1572actorrecent"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mail_raw_discards",
        sa.Column("storage_name", sa.String(length=255), nullable=False),
        sa.Column("host_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["host_id"], ["storage_hosts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("storage_name"),
    )


def downgrade():
    op.drop_table("mail_raw_discards")
