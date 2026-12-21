"""Notification emails after a ticket is saved (pass 6, Stage 3).

TicketService.create() calls `ticket_created()` once the ticket is committed, so the ticket form,
the voice and chat conversation and the plain API all send the same two emails:
  - student_confirmation -> the address the student gave;
  - admin_notification   -> the administrator (saved settings first, then ADMIN_EMAIL in .env).

Guarantees:
  - Ticket creation never fails because of email: every problem becomes a status.
  - "sent" only when Gmail answered with a message ID.
  - At most one of each email per ticket. A row in ticket_notifications (unique per ticket and
    kind) is claimed BEFORE sending. A repeated request (TicketService returns the same ticket as a
    duplicate) sends again only what certainly was not sent: "failed" or "not_configured". After a
    timeout ("unconfirmed") the email may have gone out, so it is never sent again automatically.
  - Delivery is recorded apart from the ticket's status. Log lines hold the ticket ID, the kind and
    a short code: never an address, a message or a token.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.privacy import mask_email
from app.models.notification import TicketNotification
from app.models.ticket import Ticket, utcnow
from app.services import email_templates
from app.services.gmail import GmailClient, GmailError, GmailManager

logger = logging.getLogger("campusconnect.notifications")

STUDENT = "student_confirmation"
ADMIN = "admin_notification"
SENDING, SENT, FAILED, NOT_CONFIGURED, UNCONFIRMED = "sending", "sent", "failed", "not_configured", "unconfirmed"
RETRYABLE = (FAILED, NOT_CONFIGURED)  # certainly not sent: a repeated request may try again


@dataclass(frozen=True)
class EmailOutcome:
    status: str
    error: str | None = None


@dataclass(frozen=True)
class TicketEmails:
    """What happened to a ticket's two emails, in the words the student and Mira are given."""

    student: EmailOutcome
    admin: EmailOutcome

    def note(self, email_masked: str) -> str:
        """One or two plain sentences. Mira repeats only this about emails (prompts/ticket_rules.md)."""
        student = {
            SENT: f"A confirmation email was sent to {email_masked}.",
            NOT_CONFIGURED: "No confirmation email was sent: email isn't set up in this app yet.",
            FAILED: "The confirmation email could not be sent.",
            UNCONFIRMED: "It isn't certain the confirmation email was sent: the email service didn't confirm it.",
            SENDING: "The confirmation email is still being sent.",
        }.get(self.student.status, "No confirmation email was sent.")
        if self.admin.status == SENT:
            admin = "The CampusConnect administrator was notified."
        elif self.admin.status == SENDING:
            admin = "The administrator is being notified."
        else:
            admin = "The administrator was not notified by email."
        return f"{student} {admin}"

    def response_fields(self, email_masked: str) -> dict[str, str]:
        return {
            "user_email_status": self.student.status,
            "admin_email_status": self.admin.status,
            "email_note": self.note(email_masked),
        }


class NotificationService:
    def __init__(self, session_factory: sessionmaker[Session], gmail: GmailManager) -> None:
        self.session_factory = session_factory
        self.gmail = gmail

    def ticket_created(self, ticket: Ticket) -> TicketEmails:
        """Send the emails not sent yet for this (saved) ticket. Never raises."""
        setup, client = self.gmail.setup, self.gmail.client()
        recipients = {STUDENT: ticket.email, ADMIN: setup.admin_email}
        builders: dict[str, Callable[[], EmailMessage]] = {
            STUDENT: lambda: email_templates.student_confirmation(
                ticket, sender=setup.account, admin_email=setup.admin_email),
            ADMIN: lambda: email_templates.admin_notification(
                ticket, admin_email=setup.admin_email or "", sender=setup.account),
        }
        outcomes = {
            kind: self._one(ticket.ticket_id, kind, recipients[kind], builders[kind], client)
            for kind in (STUDENT, ADMIN)
        }
        return TicketEmails(student=outcomes[STUDENT], admin=outcomes[ADMIN])

    def statuses(self, ticket_id: str) -> TicketEmails | None:
        """The recorded outcome of a ticket's emails, or None when none was recorded."""
        try:
            with self.session_factory() as db:
                rows = {r.kind: r for r in db.scalars(
                    select(TicketNotification).where(TicketNotification.ticket_id == ticket_id))}
        except SQLAlchemyError:
            logger.exception("Could not read the email status of %s", ticket_id)
            return None
        if not rows:
            return None
        missing = EmailOutcome(NOT_CONFIGURED, "not_recorded")
        def outcome(kind: str) -> EmailOutcome:
            row = rows.get(kind)
            return EmailOutcome(row.status, row.error) if row else missing
        return TicketEmails(student=outcome(STUDENT), admin=outcome(ADMIN))

    # ---------- one email ----------

    def _one(
        self,
        ticket_id: str,
        kind: str,
        recipient: str | None,
        build: Callable[[], EmailMessage],
        client: GmailClient | None,
    ) -> EmailOutcome:
        try:
            claimed, recorded = self._claim(ticket_id, kind, mask_email(recipient) if recipient else "")
        except SQLAlchemyError:
            # Without a record, a retry could send it twice: better not to send it now.
            logger.exception("Could not record email %s for %s; not sending it", kind, ticket_id)
            return EmailOutcome(FAILED, "notification_store_error")
        if not claimed:
            logger.info("Email %s for %s already %s; not sent again", kind, ticket_id, recorded.status)
            return recorded

        message_id = None
        if client is None:
            outcome = EmailOutcome(NOT_CONFIGURED, "gmail_not_connected")
        elif not recipient:
            outcome = EmailOutcome(NOT_CONFIGURED, "admin_email_missing")
        else:
            try:
                message_id = client.send(build())
                outcome = EmailOutcome(SENT)
            except GmailError as exc:
                outcome = EmailOutcome(FAILED if exc.definite else UNCONFIRMED, exc.code)
            except Exception:
                logger.exception("Email %s for %s failed unexpectedly", kind, ticket_id)
                outcome = EmailOutcome(FAILED, "notification_error")

        try:
            self._record(ticket_id, kind, outcome, message_id)
        except SQLAlchemyError:
            logger.exception("Could not record the outcome of email %s for %s", kind, ticket_id)
        if outcome.status == SENT:
            logger.info("Email %s for %s: sent", kind, ticket_id)
        else:
            logger.warning("Email %s for %s: %s (%s)", kind, ticket_id, outcome.status, outcome.error)
        return outcome

    def _claim(self, ticket_id: str, kind: str, recipient_masked: str) -> tuple[bool, EmailOutcome]:
        """Take the right to send this email. False (with what is recorded) when it was sent, is
        being sent, or may have been sent already."""
        with self.session_factory() as db:
            db.add(TicketNotification(ticket_id=ticket_id, kind=kind, status=SENDING,
                                      recipient_masked=recipient_masked, attempts=1))
            try:
                db.commit()
                return True, EmailOutcome(SENDING)
            except IntegrityError:  # recorded before: a repeated request for the same ticket
                db.rollback()
            row = db.scalars(select(TicketNotification).where(
                TicketNotification.ticket_id == ticket_id, TicketNotification.kind == kind)).one()
            if row.status in RETRYABLE:
                # Only one request can move it from this status to "sending".
                taken = db.execute(
                    update(TicketNotification)
                    .where(TicketNotification.id == row.id, TicketNotification.status == row.status)
                    .values(status=SENDING, attempts=row.attempts + 1, error=None,
                            recipient_masked=recipient_masked, updated_at=utcnow())
                ).rowcount == 1
                db.commit()
                if taken:
                    return True, EmailOutcome(SENDING)
                db.refresh(row)
            return False, EmailOutcome(row.status, row.error)

    def _record(self, ticket_id: str, kind: str, outcome: EmailOutcome, message_id: str | None) -> None:
        with self.session_factory() as db:
            db.execute(
                update(TicketNotification)
                .where(TicketNotification.ticket_id == ticket_id, TicketNotification.kind == kind)
                .values(status=outcome.status, error=outcome.error, gmail_message_id=message_id,
                        updated_at=utcnow())
            )
            db.commit()
