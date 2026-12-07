"""SQL 数据源适配器。

DataAgent 只依赖 :class:`SqlSource` 协议，不直接依赖 PostgreSQL/psycopg。
当前实现基于 SQLAlchemy，因此以后换 MySQL 主要是 URL + 方言差异，
而不是重写 Agent。

安全边界放在执行器里，而不是 prompt 里：

- ``validate_readonly`` 做 AST 校验
- 只读事务（Postgres / MySQL）
- statement timeout
- ``fetchmany(max_rows + 1)`` 限流
"""
from __future__ import annotations

import base64
import time
from datetime import date, datetime
from datetime import time as dt_time
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Connection, Engine

from .sql_guard import normalize_dialect, validate_readonly
from .types import QueryResult, SqlExecutionError, TableDescription


class SqlSource(Protocol):
    """可替换的数据源协议。"""

    dialect: str
    max_rows: int

    def list_tables(self) -> list[str]: ...

    def describe_table(self, table: str) -> TableDescription: ...

    def query(self, sql: str, max_rows: int | None = None) -> QueryResult: ...

    def close(self) -> None: ...


def _jsonable(value: Any) -> Any:
    """把数据库返回值转成 JSON 可序列化类型。"""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date, dt_time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


class SqlAlchemySource:
    """SQLAlchemy 实现，默认用于 PostgreSQL，也可切 MySQL/MariaDB。"""

    def __init__(
        self,
        url: str,
        *,
        schema: str | None = None,
        timeout_seconds: int = 5,
        max_rows: int = 50,
    ) -> None:
        if not (url or "").strip():
            raise ValueError("DATA_DB_URL is empty")
        self._engine: Engine = create_engine(url, pool_pre_ping=True, future=True)
        self.dialect = normalize_dialect(self._engine.dialect.name)
        self.schema = (schema or "").strip() or None
        self.timeout_seconds = max(1, int(timeout_seconds))
        self.max_rows = max(1, int(max_rows))

    # ------------------------------------------------------------------
    # introspection
    # ------------------------------------------------------------------
    def list_tables(self) -> list[str]:
        inspector = inspect(self._engine)
        return sorted(inspector.get_table_names(schema=self.schema))

    def describe_table(self, table: str) -> TableDescription:
        inspector = inspect(self._engine)
        columns = []
        for column in inspector.get_columns(table, schema=self.schema):
            columns.append(
                {
                    "name": column.get("name"),
                    "type": str(column.get("type") or ""),
                    "nullable": bool(column.get("nullable", True)),
                    "default": (
                        None
                        if column.get("default") is None
                        else str(column.get("default"))
                    ),
                }
            )

        primary_key = list(
            inspector.get_pk_constraint(table, schema=self.schema).get(
                "constrained_columns"
            )
            or []
        )
        foreign_keys = [
            {
                "columns": list(fk.get("constrained_columns") or []),
                "referred_table": fk.get("referred_table"),
                "referred_columns": list(fk.get("referred_columns") or []),
            }
            for fk in inspector.get_foreign_keys(table, schema=self.schema)
        ]
        return TableDescription(
            name=table,
            columns=columns,
            primary_key=primary_key,
            foreign_keys=foreign_keys,
        )

    # ------------------------------------------------------------------
    # query
    # ------------------------------------------------------------------
    def _configure_readonly(self, conn: Connection) -> None:
        timeout_ms = self.timeout_seconds * 1000
        if self.dialect == "postgres":
            # 必须是事务里的第一条语句。
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            conn.exec_driver_sql(f"SET LOCAL statement_timeout = {timeout_ms}")
        elif self.dialect in ("mysql", "mariadb"):
            # MySQL 没有 SET LOCAL；MAX_EXECUTION_TIME 只对 SELECT 生效。
            conn.exec_driver_sql(f"SET SESSION MAX_EXECUTION_TIME = {timeout_ms}")
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")

    def query(self, sql: str, max_rows: int | None = None) -> QueryResult:
        limit = min(
            self.max_rows,
            max(1, int(max_rows if max_rows is not None else self.max_rows)),
        )
        normalized = validate_readonly(sql, self.dialect, limit)
        started = time.perf_counter()
        try:
            with self._engine.begin() as conn:
                self._configure_readonly(conn)
                # no_parameters=True：参数集合为空时直接 cursor.execute(statement)，
                # 不把空参数传给 DBAPI。psycopg2 只在“有参数”时才把 % 当占位符，
                # 因此 LIKE '%...%'、JSON、字符串/注释里的冒号都不会被误解析。
                # 不要改回裸 exec_driver_sql（会触发 immutabledict is not a sequence），
                # 也不要用 text()（会把 :name 解析成绑定参数）。
                result = conn.exec_driver_sql(
                    normalized,
                    execution_options={"no_parameters": True},
                )
                columns = list(result.keys())
                fetched = result.fetchmany(limit + 1)
        except Exception as exc:
            raise SqlExecutionError(str(exc)) from exc

        truncated = len(fetched) > limit
        rows = [
            [_jsonable(value) for value in row]
            for row in fetched[:limit]
        ]
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return QueryResult(
            sql=normalized,
            columns=[str(name) for name in columns],
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            elapsed_ms=elapsed_ms,
        )

    def close(self) -> None:
        self._engine.dispose()


__all__ = ["SqlSource", "SqlAlchemySource"]