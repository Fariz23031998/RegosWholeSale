from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

PRINT_JOB_PENDING = "pending"
PRINT_JOB_SENT = "sent"
PRINT_JOB_FAILED = "failed"
PRINT_JOB_DEAD = "dead"


class PrintJob(Base, TimestampMixin):
    """Print Service job waiting for a successful result from a station."""

    __tablename__ = "print_jobs"
    __table_args__ = (Index("ix_print_jobs_company_status", "company_id", "status"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    station_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    assigned_station_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    printer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=PRINT_JOB_PENDING)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
