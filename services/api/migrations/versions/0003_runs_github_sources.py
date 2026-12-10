"""M9: code-run jobs, GitHub connections, document provenance.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = postgresql.TIMESTAMP(timezone=True)


def upgrade() -> None:
    op.add_column("documents", sa.Column("source", postgresql.JSONB(), nullable=True))
    op.create_table(
        "execution_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("code_sha256", sa.Text(), nullable=False),
        sa.Column("test_count", sa.Integer(), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("runner_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.Column("expires_at", TS, nullable=False),
        sa.CheckConstraint(
            "status IN ('queued','running','passed','failed','completed','compile_error','error')",
            name=op.f("ck_execution_jobs_status_known"),
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "user_id"],
            ["sessions.id", "sessions.user_id"],
            name=op.f("fk_execution_jobs_session_id_user_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_execution_jobs_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_execution_jobs")),
    )
    op.create_index(
        op.f("ix_execution_jobs_user_id_created_at"),
        "execution_jobs",
        ["user_id", "created_at"],
    )
    op.create_index(op.f("ix_execution_jobs_expires_at"), "execution_jobs", ["expires_at"])
    op.create_table(
        "github_connections",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("login", sa.Text(), nullable=True),
        sa.Column("device_code_ct", sa.LargeBinary(), nullable=True),
        sa.Column("user_code", sa.Text(), nullable=True),
        sa.Column("verification_uri", sa.Text(), nullable=True),
        sa.Column("device_expires_at", TS, nullable=True),
        sa.Column("poll_interval_s", sa.Integer(), server_default="5", nullable=False),
        sa.Column("next_poll_at", TS, nullable=True),
        sa.Column("token_ct", sa.LargeBinary(), nullable=True),
        sa.Column("refresh_ct", sa.LargeBinary(), nullable=True),
        sa.Column("token_expires_at", TS, nullable=True),
        sa.Column("refresh_expires_at", TS, nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending','active','revoked','error')",
            name=op.f("ck_github_connections_status_known"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_github_connections_user_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_github_connections")),
    )


def downgrade() -> None:
    op.drop_table("github_connections")
    op.drop_index(op.f("ix_execution_jobs_expires_at"), table_name="execution_jobs")
    op.drop_index(op.f("ix_execution_jobs_user_id_created_at"), table_name="execution_jobs")
    op.drop_table("execution_jobs")
    op.drop_column("documents", "source")
