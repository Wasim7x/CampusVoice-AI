"""The two notification emails (pass 6, Stage 3): plain text, with a simple HTML copy.

- student_confirmation: to the address the student gave. Subject "CampusConnect — Support Ticket
  Confirmation"; name, ticket ID, category, description, creation date, status and a short
  confirmation. Replies go to the administrator, when one is set.
- admin_notification: to ADMIN_EMAIL. "New support ticket"; ticket ID, the student's name and
  email, category, the complete description and the creation time. Replies go to the student.

Every value the student typed is escaped in the HTML copy. Header values can't be used to add
headers: the address was validated when the ticket was created, and EmailMessage refuses line
breaks in headers.
"""

from datetime import datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate
from html import escape

from app.models.ticket import Ticket

STUDENT_SUBJECT = "CampusConnect — Support Ticket Confirmation"
ADMIN_SUBJECT = "CampusConnect — New Support Ticket {ticket_id}"
# As on the ticket form and the ticket card (frontend/js/cards.js). The agent's labels in
# ticket_fields.py are phrased for speech ("something else"), so they are not used here.
CATEGORY_LABELS = {
    "placement_registration": "Placement registration",
    "eligibility": "Eligibility",
    "documents": "Documents",
    "technical": "Technical issue",
    "other": "Other",
}
STATUS_LABELS = {"open": "Open", "in_progress": "In progress", "resolved": "Resolved", "closed": "Closed"}
CHANNEL_LABELS = {"form": "the ticket form", "agent": "a conversation with Mira", "api": "the API"}


def created_text(created_at: datetime) -> str:
    """'21 December 2026, 13:02 UTC'. Tickets are stored in UTC, so the email says so."""
    return f"{created_at.day} {created_at:%B %Y, %H:%M} UTC"


def _category(ticket: Ticket) -> str:
    return CATEGORY_LABELS.get(ticket.category, ticket.category)


def _new_message(subject: str, to: Address | str, sender: str | None, reply_to: str | None) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["To"] = to
    if sender:  # otherwise Gmail fills in the connected account itself
        message["From"] = Address("CampusConnect", addr_spec=sender)
    if reply_to:
        message["Reply-To"] = reply_to
    message["Date"] = formatdate(usegmt=True)
    return message


def _html(heading: str, intro: str, rows: list[tuple[str, str]], description: str, footer: str) -> str:
    cells = "".join(
        f'<tr><td style="padding:4px 16px 4px 0;color:#555">{escape(label)}</td>'
        f'<td style="padding:4px 0"><strong>{escape(value)}</strong></td></tr>'
        for label, value in rows
    )
    return (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:15px;color:#1f2937;max-width:560px">'
        f'<h2 style="font-size:18px;margin:0 0 12px">{escape(heading)}</h2>'
        f"<p>{escape(intro)}</p>"
        f'<table style="border-collapse:collapse;margin:12px 0">{cells}</table>'
        '<p style="margin:12px 0 4px;color:#555">Description</p>'
        f'<div style="white-space:pre-wrap;border-left:3px solid #4f46e5;padding:4px 12px">{escape(description)}</div>'
        f'<p style="margin-top:20px;font-size:13px;color:#6b7280">{escape(footer)}</p>'
        "</div>"
    )


def student_confirmation(ticket: Ticket, *, sender: str | None, admin_email: str | None) -> EmailMessage:
    rows = [
        ("Ticket ID", ticket.ticket_id),
        ("Category", _category(ticket)),
        ("Status", STATUS_LABELS.get(ticket.status, ticket.status)),
        ("Created", created_text(ticket.created_at)),
    ]
    intro = (f"Hello {ticket.student_name}, your support ticket has been created. "
             "Keep the ticket ID: you can ask Mira for its status at any time.")
    footer = "This is an automatic message from CampusConnect, the campus helpdesk assistant."
    text = "\n".join([
        f"Hello {ticket.student_name},",
        "",
        "Your support ticket has been created. Keep the ticket ID: you can ask Mira for its status at any time.",
        "",
        *(f"{label + ':':<11} {value}" for label, value in rows),
        "",
        "Description:",
        ticket.description,
        "",
        footer,
    ])
    message = _new_message(STUDENT_SUBJECT, Address(ticket.student_name, addr_spec=ticket.email), sender, admin_email)
    message.set_content(text)
    message.add_alternative(_html("Support ticket confirmation", intro, rows, ticket.description, footer), subtype="html")
    return message


def admin_notification(ticket: Ticket, *, admin_email: str, sender: str | None) -> EmailMessage:
    rows = [
        ("Ticket ID", ticket.ticket_id),
        ("Name", ticket.student_name),
        ("Email", ticket.email),
        ("Category", _category(ticket)),
        ("Status", STATUS_LABELS.get(ticket.status, ticket.status)),
        ("Created", created_text(ticket.created_at)),
        ("Raised via", CHANNEL_LABELS.get(ticket.channel, ticket.channel)),
    ]
    intro = "A new support ticket was created in CampusConnect. Reply to this email to answer the student."
    footer = "Sent automatically by CampusConnect to the administrator address in its settings."
    text = "\n".join([
        "New support ticket",
        "",
        intro,
        "",
        *(f"{label + ':':<11} {value}" for label, value in rows),
        "",
        "Description:",
        ticket.description,
        "",
        footer,
    ])
    message = _new_message(ADMIN_SUBJECT.format(ticket_id=ticket.ticket_id), admin_email, sender, ticket.email)
    message.set_content(text)
    message.add_alternative(_html("New support ticket", intro, rows, ticket.description, footer), subtype="html")
    return message
