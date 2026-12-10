"""Session flow: "coaching" (default, existing rows) or "mock_interview".

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("flow", sa.Text(), server_default="coaching", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_sessions_flow_known"), "sessions", "flow IN ('coaching', 'mock_interview')"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_sessions_flow_known"), "sessions", type_="check")
    op.drop_column("sessions", "flow")
