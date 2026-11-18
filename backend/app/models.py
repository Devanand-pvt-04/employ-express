from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(100))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    preference: Mapped["Preference"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class Preference(Base):
    """Every search setting for one user. Nothing here is hardcoded in code (PREF-4)."""

    __tablename__ = "preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # [{"title": "Backend Engineer", "synonyms": ["Backend Developer", "SDE"]}]
    roles: Mapped[list] = mapped_column(JSON, default=list)
    stacks: Mapped[list] = mapped_column(JSON, default=list)
    exp_min: Mapped[float | None] = mapped_column(default=None)
    exp_max: Mapped[float | None] = mapped_column(default=None)
    locations: Mapped[list] = mapped_column(JSON, default=list)
    work_modes: Mapped[list] = mapped_column(JSON, default=list)  # remote / hybrid / onsite
    notice_period_days: Mapped[int | None] = mapped_column(Integer, default=None)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    current_ctc: Mapped[float | None] = mapped_column(default=None)
    expected_ctc: Mapped[float | None] = mapped_column(default=None)
    include_keywords: Mapped[list] = mapped_column(JSON, default=list)
    exclude_keywords: Mapped[list] = mapped_column(JSON, default=list)
    excluded_companies: Mapped[list] = mapped_column(JSON, default=list)
    score_threshold: Mapped[int] = mapped_column(Integer, default=60)
    digest_size: Mapped[int] = mapped_column(Integer, default=15)
    digest_time: Mapped[str] = mapped_column(String(5), default="08:00")  # HH:MM, user's timezone
    notify_email: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_telegram: Mapped[bool] = mapped_column(Boolean, default=True)
    ghosted_after_days: Mapped[int] = mapped_column(Integer, default=21)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    user: Mapped[User] = relationship(back_populates="preference")


class Credential(Base):
    """Connection settings per user and service. Secrets are encrypted at rest (SET-4)."""

    __tablename__ = "credentials"
    __table_args__ = (UniqueConstraint("user_id", "kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # imap / smtp / telegram / ollama
    settings: Mapped[dict] = mapped_column(JSON, default=dict)  # non-secret fields
    secret_encrypted: Mapped[str | None] = mapped_column(Text, default=None)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, default=None)
    last_test_message: Mapped[str | None] = mapped_column(Text, default=None)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SetupProgress(Base):
    """Which setup checklist steps a user has ticked off (SET-2)."""

    __tablename__ = "setup_progress"
    __table_args__ = (UniqueConstraint("user_id", "step_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    step_key: Mapped[str] = mapped_column(String(64))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
