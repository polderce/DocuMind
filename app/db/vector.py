import json
from collections.abc import Callable

from sqlalchemy.engine import Dialect
from sqlalchemy.types import UserDefinedType


class Vector(UserDefinedType[list[float]]):
    """Use pgvector's text representation with asyncpg's default text codec."""

    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **kw: object) -> str:
        return f"vector({self.dimensions})"

    def bind_processor(self, dialect: Dialect) -> Callable[[list[float]], str]:
        return lambda vector: json.dumps(vector, separators=(",", ":"), allow_nan=False)

    def result_processor(
        self, dialect: Dialect, coltype: object
    ) -> Callable[[str], list[float]]:
        return json.loads
