"""Dialect-safe SQLAlchemy column types for PostgreSQL/pgvector and SQLite."""

import uuid
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import CHAR, JSON, TypeDecorator
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID


class UUIDType(TypeDecorator):
    """Platform-independent UUID: native UUID on PostgreSQL, CHAR(36) on SQLite."""

    impl = CHAR(36)
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PG_UUID(as_uuid=True))
        return dialect.type_descriptor(CHAR(36))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
        return str(value) if isinstance(value, uuid.UUID) else str(uuid.UUID(str(value)))

    def process_result_value(self, value: Any, _dialect: Any) -> uuid.UUID | None:
        if value is None:
            return None
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


class EmbeddingVectorType(TypeDecorator):
    """Vector embedding column: pgvector Vector(dim) on PostgreSQL, JSON list on SQLite."""

    impl = Vector(1536)
    cache_ok = True
    # Expose pgvector's cosine_distance (<=>) comparator for native HNSW index queries.
    comparator_factory = Vector.comparator_factory

    def __init__(self, dimensions: int = 1536, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.dimensions = dimensions

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Vector(self.dimensions))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        vector = [float(x) for x in value]
        if len(vector) != self.dimensions:
            raise ValueError(
                f"Expected embedding of dimension {self.dimensions}, got {len(vector)}."
            )
        return vector

    def process_result_value(self, value: Any, _dialect: Any) -> list[float] | None:
        if value is None:
            return None
        return [float(x) for x in value]


# Portable JSON column: JSONB on PostgreSQL, JSON on SQLite
JSONType = JSON().with_variant(JSONB(), "postgresql")
