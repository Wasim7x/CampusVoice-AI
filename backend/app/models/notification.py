"""The `ticket_notifications` table: one row per ticket and email (pass 6, Stage 3).

The delivery status of each email is kept here, apart from the ticket's own status, so the
`tickets` table is unchanged (an existing database needs no migration: the new table is created
at startup). The unique (ticket_id, kind) pair is what stops a repeated request from sending the
same email twice: a row is claimed before sending (services/notifications.py).

Statuses:
  sending        claimed, being sent now
  sent           Gmail confirmed it with a message ID (gmail_message_id)
  failed         Gmail refused it, or could not be reached: it certainly was not sent
  not_configured Gmail is not connected, or no administrator email is set
  unconfirmed    no clear answer (a timeout or server error): it may have been sent, so it is
                 never sent again automatically
`error` is a short code (gmail_auth_failed ...), never text from Google, an address or a token.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.session import Base
from app.models.ticket import utcnow


class TicketNotification(Base):
    __tablename__ = "ticket_notifications"
    __table_args__ = (UniqueConstraint("ticket_id", "kind", name="uq_ticket_notification_kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[str] = mapped_column(String(9), ForeignKey("tickets.ticket_id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # "student_confirmation" or "admin_notification"
    status: Mapped[str] = mapped_column(String(20))
    recipient_masked: Mapped[str] = mapped_column(String(254), default="")  # the full address is not copied here
    gmail_message_id: Mapped[str | None] = mapped_column(String(64), default=None)
    error: Mapped[str | None] = mapped_column(String(40), default=None)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    def __repr__(self) -> str:
        return f"<TicketNotification {self.ticket_id} {self.kind} status={self.status}>"
