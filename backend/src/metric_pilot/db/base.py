"""SQLAlchemy declarative base scoped to the app schema."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all MetricPilot metadata and session models."""

    metadata = MetaData(schema="app")
