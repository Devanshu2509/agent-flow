"""sent_emails and tickets for the mock side-effect tools

Revision ID: 8c3f0a6e2b71
Revises: 5b1e2c7d9a40
Create Date: 2026-12-23 10:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8c3f0a6e2b71"
down_revision: str | Sequence[str] | None = "5b1e2c7d9a40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def create_effect_table(name: str, *columns: str) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        *[sa.Column(column, sa.Text(), nullable=False) for column in columns],
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], name=op.f(f"fk_{name}_run_id_runs")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
    )
    op.create_index(op.f(f"ix_{name}_run_id"), name, ["run_id"])


def upgrade() -> None:
    create_effect_table("sent_emails", "recipient", "subject", "body")
    create_effect_table("tickets", "title", "queue")


def downgrade() -> None:
    op.drop_table("tickets")
    op.drop_table("sent_emails")
