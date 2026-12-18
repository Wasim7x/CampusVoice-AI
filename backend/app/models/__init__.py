"""SQLAlchemy ORM models. Importing this package registers every table with Base.metadata."""

from app.models.ticket import Ticket

__all__ = ["Ticket"]
