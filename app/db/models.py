"""PostgreSQL schema for incidents, RCA reports and historical evidence."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

EMBEDDING_DIMENSIONS = 1536


class Base(DeclarativeBase):
    # Stable constraint names make later Alembic migrations predictable.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class APIKey(Base):
    """One independently revocable developer credential."""

    __tablename__ = "api_keys"

    __table_args__ = (
        CheckConstraint(
            "daily_limit > 0",
            name="positive_daily_limit",
        ),
        CheckConstraint(
            "requests_today >= 0",
            name="nonnegative_requests_today",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid4,
        server_default=text("gen_random_uuid()"),
    )

    # Identifies the developer without exposing their credential.
    user_email: Mapped[str] = mapped_column(
        String(320),
        nullable=False,
        index=True,
    )

    # Only the SHA-256 digest is stored.
    key_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
    )

    # Short prefix helps identify keys during administration.
    key_prefix: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    daily_limit: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=50,
        server_default=text("50"),
    )

    requests_today: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    # Usage resets automatically on the next UTC day.
    usage_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )

    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'processing', 'completed', 'failed')",
            name="valid_status",
        ),
        Index("ix_incidents_service_timestamp", "service_name", "timestamp"),
        Index("ix_incidents_status_created", "status", "created_at"),
    )

    # UUIDs are safe to expose as public incident identifiers.
    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid4, server_default=text("gen_random_uuid()")
    )

    # Existing webhook incidents remain admin-owned.
    api_key_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("api_keys.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    # Distinguishes production incidents from editor findings.
    source: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="webhook",
        server_default=text("'webhook'"),
    )

    # Prevents repeated scans from creating duplicate incidents.
    finding_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        unique=True,
    )

    service_name: Mapped[str] = mapped_column(String(128), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Retain raw evidence separately from the normalized error signature.
    logs: Mapped[str] = mapped_column(Text, nullable=False)
    stack_trace: Mapped[str | None] = mapped_column(Text)
    error_signature: Mapped[str | None] = mapped_column(String(512))

    # Track the asynchronous workflow without exposing internal exceptions to clients.
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'queued'")
    )
    failure_reason: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Prevent implicit database IO during async attribute access.
    report: Mapped["RCAReport | None"] = relationship(
        back_populates="incident",
        cascade="save-update, merge, delete, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )


class RCAReport(Base):
    __tablename__ = "rca_reports"
    __table_args__ = (
        CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 1",
            name="valid_confidence",
        ),
        CheckConstraint(
            "affected_line IS NULL OR affected_line > 0",
            name="positive_line",
        ),
        CheckConstraint(
            "iteration_count >= 0 AND iteration_count <= 2",
            name="valid_iterations",
        ),
        CheckConstraint(
            "jsonb_typeof(primary_evidence) = 'array'",
            name="evidence_is_array",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid4, server_default=text("gen_random_uuid()")
    )

    # Unique foreign key guarantees at most one final RCA report per incident.
    incident_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("incidents.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    root_cause_summary: Mapped[str] = mapped_column(Text, nullable=False)
    primary_evidence: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False
    )
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    iteration_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )

    # Unknown locations and unverified fixes remain NULL rather than being invented.
    affected_file: Mapped[str | None] = mapped_column(Text)
    affected_line: Mapped[int | None] = mapped_column(Integer)
    fix_explanation: Mapped[str | None] = mapped_column(Text)
    patch: Mapped[str | None] = mapped_column(Text)  # Unified git diff
    draft_pr_url: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    incident: Mapped["Incident"] = relationship(
        back_populates="report", lazy="raise"
    )


class PostMortem(Base):
    __tablename__ = "post_mortems"
    __table_args__ = (
        Index(
            "ix_post_mortems_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid4, server_default=text("gen_random_uuid()")
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    service_name: Mapped[str | None] = mapped_column(String(128), index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)

    # All stored/query vectors must have 1536 dimensions and share one embedding model.
    embedding: Mapped[list[float]] = mapped_column(
        Vector(1536), nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
