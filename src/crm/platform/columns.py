"""Column helpers shared by every model, following the schema's conventions (crm-schema.md)."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Uuid, func
from sqlalchemy.orm import Mapped, declared_attr, mapped_column


class Keyed:
    """Every table: a UUID primary key and the time the row was created."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Edited:
    """A table marked "edited": an update must name the revision it expects."""

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", default=1)


class InTenant:
    """A business table: it belongs to one workspace, and row security hides the others."""

    @declared_attr
    def tenant_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(Uuid, ForeignKey("tenants.id"), nullable=False, index=True)
