"""PostgreSQL schema (SQLAlchemy Core). Alembic migrations create exactly this;
`tests/test_postgres.py` fails if the migrated database and this metadata drift.

Tenant isolation is enforced by the database as well as by queries: every
user-owned row carries `user_id`, and child rows reference their parent through a
composite `(id, user_id)` foreign key, so a row can never point at another user's
session or document even if application code is wrong.
"""

from __future__ import annotations

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP

SCHEMA_REVISION = "0004"  # must equal the Alembic head; checked by /health/ready

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s",
        "pk": "pk_%(table_name)s",
    }
)

TS = TIMESTAMP(timezone=True)


def _created() -> Column[object]:
    return Column("created_at", TS, nullable=False, server_default=func.now())


users = Table(
    "users",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("external_subject", Text, nullable=False, unique=True),
    Column("display_name", Text, nullable=False),
    Column("plan", Text, nullable=False, server_default="free"),
    Column("preferences", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    _created(),
    Column("deleted_at", TS),
)

sessions = Table(
    "sessions",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("mode", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("company", Text),
    # Pasted job description: stored only for sessions with save_content (see repository).
    Column("job_description", Text),
    Column("language", Text, nullable=False),
    Column("answer_length", Text, nullable=False),
    Column("default_style", Text, nullable=False),
    Column("code_language", Text, nullable=False),
    Column("save_content", Boolean, nullable=False),
    Column("auto_suggest", Boolean, nullable=False),
    # "coaching" (live/practice coaching) or "mock_interview" (simulated interviewer drill).
    Column("flow", Text, nullable=False, server_default="coaching"),
    Column("retention_days", Integer, nullable=False),
    Column("consent", JSONB),
    Column("consent_version", Text),
    Column("consent_at", TS),
    _created(),
    Column("started_at", TS),
    Column("ended_at", TS),
    Column("question_count", Integer, nullable=False, server_default="0"),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("retention_days BETWEEN 1 AND 365", name="retention_days_range"),
    CheckConstraint("flow IN ('coaching', 'mock_interview')", name="flow_known"),
    Index(None, "user_id", "created_at"),
)

documents = Table(
    "documents",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("filename", Text, nullable=False),
    Column("doc_type", Text, nullable=False),
    Column("mime", Text, nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("object_key", Text, nullable=False),
    Column("parse_status", Text, nullable=False),
    Column("error", Text),
    Column("page_count", Integer),
    Column("chunk_count", Integer, nullable=False, server_default="0"),
    Column("synthetic", Boolean, nullable=False, server_default="false"),
    # Provenance of imported sources (GitHub repo, ref, commit); NULL for uploads.
    Column("source", JSONB),
    _created(),
    UniqueConstraint("id", "user_id"),
    Index(None, "user_id", "created_at"),
)

session_documents = Table(
    "session_documents",
    metadata,
    Column("session_id", Uuid, nullable=False),
    Column("document_id", Uuid, nullable=False),
    Column("user_id", Uuid, nullable=False),
    Column("position", Integer, nullable=False),
    PrimaryKeyConstraint("session_id", "document_id"),
    ForeignKeyConstraint(
        ["session_id", "user_id"], ["sessions.id", "sessions.user_id"], ondelete="CASCADE"
    ),
    ForeignKeyConstraint(
        ["document_id", "user_id"], ["documents.id", "documents.user_id"], ondelete="CASCADE"
    ),
    Index(None, "document_id"),
)

document_chunks = Table(
    "document_chunks",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("document_id", Uuid, nullable=False),
    Column("user_id", Uuid, nullable=False),
    Column("ordinal", Integer, nullable=False),
    Column("section", Text, nullable=False),
    Column("location", Text, nullable=False),
    Column("text", Text, nullable=False),
    # Dimension-less: vectors from different models/dimensions may coexist during a
    # re-embed; retrieval only compares vectors whose embedding_model matches.
    Column("embedding", Vector()),
    Column("embedding_model", Text),
    ForeignKeyConstraint(
        ["document_id", "user_id"], ["documents.id", "documents.user_id"], ondelete="CASCADE"
    ),
    UniqueConstraint("document_id", "ordinal"),
    CheckConstraint("(embedding IS NULL) = (embedding_model IS NULL)", name="embedding_has_model"),
    Index(None, "user_id", "document_id"),
)


def _content_table(name: str, id_column: str, *extra: Column[object]) -> Table:
    """Retained session content (only written for save_content sessions)."""
    return Table(
        name,
        metadata,
        Column("session_id", Uuid, nullable=False),
        Column("user_id", Uuid, nullable=False),
        Column(id_column, Uuid, nullable=False),
        Column("seq", BigInteger, Identity(), nullable=False),
        *extra,
        Column("payload", JSONB, nullable=False),
        PrimaryKeyConstraint("session_id", id_column),
        ForeignKeyConstraint(
            ["session_id", "user_id"], ["sessions.id", "sessions.user_id"], ondelete="CASCADE"
        ),
    )


transcript_segments = _content_table(
    "transcript_segments",
    "segment_id",
    Column("source", Text, nullable=False),
    Column("speaker_label", Text, nullable=False),
    Column("start_ms", BigInteger, nullable=False),
    Column("end_ms", BigInteger, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("text", Text, nullable=False),
)

questions = _content_table(
    "questions",
    "question_id",
    Column("revision", Integer, nullable=False),
    Column("text", Text, nullable=False),
    Column("confidence", Float, nullable=False),
    Column("kind", Text, nullable=False),
    Column("source_segment_ids", ARRAY(Uuid), nullable=False),
)

answers = _content_table(
    "answers",
    "answer_id",
    Column("question_id", Uuid, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("evidence_ids", ARRAY(Text), nullable=False),
    Column("latency_ms", Integer),
)

practice_reviews = Table(
    "practice_reviews",
    metadata,
    Column("session_id", Uuid, primary_key=True),
    Column("user_id", Uuid, nullable=False),
    Column("rubric_version", Text),
    Column("model_id", Text),
    Column("payload", JSONB, nullable=False),
    _created(),
    ForeignKeyConstraint(
        ["session_id", "user_id"], ["sessions.id", "sessions.user_id"], ondelete="CASCADE"
    ),
)

usage_events = Table(
    "usage_events",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    # No FK: metering survives deletion of the session's content (no content stored here).
    Column("session_id", Uuid),
    Column("provider", Text, nullable=False),
    Column("metric", Text, nullable=False),
    Column("units", Numeric(18, 3), nullable=False),
    Column("idempotency_key", Text, nullable=False, unique=True),
    _created(),
    CheckConstraint("units >= 0", name="units_non_negative"),
    Index(None, "user_id", "created_at"),
)

idempotency_keys = Table(
    "idempotency_keys",
    metadata,
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("scope", Text, nullable=False),
    Column("key", Text, nullable=False),
    Column("value", JSONB, nullable=False),
    _created(),
    PrimaryKeyConstraint("user_id", "scope", "key"),
    Index(None, "created_at"),
)

deletion_jobs = Table(
    "deletion_jobs",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid, nullable=False),
    Column("target_type", Text, nullable=False),
    Column("target_id", Text, nullable=False),
    Column("status", Text, nullable=False, server_default="pending"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("retry_at", TS, nullable=False, server_default=func.now()),
    Column("last_error", Text),
    _created(),
    Column("completed_at", TS),
    Index(None, "status", "retry_at"),
)

budget_days = Table(
    "budget_days",
    metadata,
    Column("day", Date, primary_key=True),
    Column("spent_usd", Numeric(14, 6), nullable=False, server_default="0"),
)

budget_holds = Table(
    "budget_holds",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("day", Date, ForeignKey("budget_days.day", ondelete="CASCADE"), nullable=False),
    Column("usd", Numeric(14, 6), nullable=False),
    _created(),
    Index(None, "day"),
)


# ---------------------------------------------------------------------- M9 (0003)

execution_jobs = Table(
    "execution_jobs",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("session_id", Uuid),
    Column("language", Text, nullable=False),
    Column("status", Text, nullable=False),
    # The source code is never stored: only its hash, for idempotency and audit.
    Column("code_sha256", Text, nullable=False),
    Column("test_count", Integer, nullable=False),
    Column("result", JSONB),
    Column("runner_ms", Integer, nullable=False, server_default="0"),
    _created(),
    Column("finished_at", TS),
    Column("expires_at", TS, nullable=False),
    ForeignKeyConstraint(
        ["session_id", "user_id"], ["sessions.id", "sessions.user_id"], ondelete="CASCADE"
    ),
    CheckConstraint(
        "status IN ('queued','running','passed','failed','completed','compile_error','error')",
        name="status_known",
    ),
    Index(None, "user_id", "created_at"),
    Index(None, "expires_at"),
)

github_connections = Table(
    "github_connections",
    metadata,
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("status", Text, nullable=False),
    Column("login", Text),
    # AES-256-GCM ciphertext (app.secretbox); never plaintext tokens.
    Column("device_code_ct", LargeBinary),
    Column("user_code", Text),
    Column("verification_uri", Text),
    Column("device_expires_at", TS),
    Column("poll_interval_s", Integer, nullable=False, server_default="5"),
    Column("next_poll_at", TS),
    Column("token_ct", LargeBinary),
    Column("refresh_ct", LargeBinary),
    Column("token_expires_at", TS),
    Column("refresh_expires_at", TS),
    Column("error", Text),
    _created(),
    Column("updated_at", TS, nullable=False, server_default=func.now()),
    CheckConstraint("status IN ('pending','active','revoked','error')", name="status_known"),
)

# ---------------------------------------------------------------------- M10 (0004)

billing_customers = Table(
    "billing_customers",
    metadata,
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("provider", Text, nullable=False),
    Column("customer_id", Text, nullable=False),
    _created(),
    PrimaryKeyConstraint("user_id", "provider"),
    UniqueConstraint("provider", "customer_id"),
)

subscriptions = Table(
    "subscriptions",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("provider", Text, nullable=False),
    Column("customer_id", Text, nullable=False),
    Column("subscription_id", Text, nullable=False),
    Column("plan", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("cancel_at_period_end", Boolean, nullable=False, server_default="false"),
    Column("current_period_end", TS),
    _created(),
    Column("updated_at", TS, nullable=False, server_default=func.now()),
    UniqueConstraint("provider", "subscription_id"),
    Index(None, "user_id"),
)

# Webhook deliveries (dedupe + audit). No payload, no FK: billing records are kept
# separately from user content and outlive account deletion where law requires.
billing_events = Table(
    "billing_events",
    metadata,
    Column("provider", Text, nullable=False),
    Column("event_id", Text, nullable=False),
    Column("event_type", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("user_id", Uuid),
    Column("error", Text),
    Column("received_at", TS, nullable=False, server_default=func.now()),
    Column("processed_at", TS),
    PrimaryKeyConstraint("provider", "event_id"),
    CheckConstraint("status IN ('received','processed','ignored','failed')", name="status_known"),
)

# Outstanding plan-quota reservations, shared by every API process.
quota_holds = Table(
    "quota_holds",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("metric", Text, nullable=False),
    Column("units", Numeric(18, 3), nullable=False),
    _created(),
    CheckConstraint("units >= 0", name="units_non_negative"),
    Index(None, "user_id", "metric"),
    Index(None, "created_at"),
)
