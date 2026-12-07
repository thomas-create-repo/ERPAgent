"""Data-agent 值对象：SQL 执行结果与表结构。

这里只放纯数据类型，不依赖 SQLAlchemy / 具体数据库，方便测试和替换数据源。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class QueryResult:
    """一次只读查询的结果。"""

    sql: str
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    elapsed_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "sql": self.sql,
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "truncated": self.truncated,
            "elapsed_ms": self.elapsed_ms,
        }


@dataclass(frozen=True)
class TableDescription:
    """数据库 introspection + 语义层描述。"""

    name: str
    description: str = ""
    columns: list[dict[str, Any]] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    foreign_keys: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "table": self.name,
            "description": self.description,
            "columns": self.columns,
            "primary_key": self.primary_key,
            "foreign_keys": self.foreign_keys,
        }


class DataError(RuntimeError):
    """DataAgent 的统一异常基类。

    ``code`` / ``retryable`` 会原样进入工具结果，模型和调用方不需要再解析
    自然语言错误信息，也不需要靠提示词判断“该不该重试”。
    """

    code: str = "DATA_ERROR"
    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "retryable": self.retryable,
            "message": str(self),
        }


class SqlValidationError(DataError):
    """SQL 未通过只读/单语句校验。"""

    code = "SQL_VALIDATION"
    retryable = False


class SqlExecutionError(DataError):
    """SQL 执行失败（连接、权限、语法、超时等）。"""

    code = "SQL_EXECUTION"
    retryable = True
