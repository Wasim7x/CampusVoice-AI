"""The `tickets` table."""

from datetime import UTC, datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.privacy import mask_email
from app.database.session import Base


def utcnow() -> datetime:
    """Current UTC time without tzinfo. SQLite has no timezone type, so every timestamp is stored
    as naive UTC and marked as UTC again when it leaves the API (see schemas/ticket.py)."""
    return datetime.now(UTC).replace(tzinfo=None)


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # internal only, never exposed
    ticket_id: Mapped[str] = mapped_column(String(9), unique=True, index=True)  # public "CC-7K4M2Q"
    student_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(254), index=True)  # stored lower-case
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")
    channel: Mapped[str] = mapped_column(String(10), default="api")  # "api", "agent" or "form"
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    @property
    def email_masked(self) -> str:
        return mask_email(self.email)

    def __repr__(self) -> str:  # never include personal data in reprs (they end up in logs)
        return f"<Ticket {self.ticket_id} status={self.status}>"
