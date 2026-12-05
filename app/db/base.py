from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared base class for all ORM models. Alembic reads Base.metadata for autogenerate."""

    pass
