"""只读 SQL 校验。

DataAgent 的 SQL 来自 LLM，不能直接交给数据库执行。这里用 sqlglot 做
AST 级别的校验，而不是字符串前缀匹配：

- 只允许单条语句
- 只允许 SELECT / WITH / UNION 等查询
- 禁止 INSERT/UPDATE/DELETE/DDL/COPY/Command
- 禁止 SELECT ... INTO / FOR UPDATE
- 禁止常见危险函数（pg_sleep、load_file 等）
- 没有 LIMIT 时自动加 LIMIT，避免全表结果把上下文撑爆

不同数据库的方言由 ``normalize_dialect`` 归一化；以后接 MySQL 只需要
在数据源适配器里传入 ``mysql``。
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from .types import SqlValidationError

_DIALECT_ALIASES = {
    "postgres": "postgres",
    "postgresql": "postgres",
    "pgsql": "postgres",
    "mysql": "mysql",
    "mariadb": "mariadb",
    "sqlite": "sqlite",
    "duckdb": "duckdb",
}

# 这些节点只要出现在 AST 里就拒绝。用类名判断，避免不同 sqlglot 版本
# 某些节点不存在时导入期直接失败。
_FORBIDDEN_NODE_NAMES = frozenset(
    {
        "Insert",
        "Update",
        "Delete",
        "Drop",
        "Create",
        "Alter",
        "Command",
        "TruncateTable",
        "Merge",
        "Copy",
        "Grant",
        "Revoke",
        "Into",
        "Lock",
    }
)

_ALLOWED_ROOT_NAMES = frozenset({"Select", "Union", "Intersect", "Except", "Subquery"})

_DANGEROUS_FUNCTIONS = frozenset(
    {
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        "dblink",
        "dblink_exec",
        "lo_import",
        "lo_export",
        "read_file",
        "load_file",
        "sleep",
        "benchmark",
    }
)


def normalize_dialect(value: str | None) -> str:
    """把 SQLAlchemy / 环境变量里的方言名归一化成 sqlglot 方言名。"""
    raw = (value or "postgres").strip().lower()
    return _DIALECT_ALIASES.get(raw, raw)


def _parse(sql: str, dialect: str):
    try:
        statements = sqlglot.parse(sql, read=dialect or None)
    except ParseError as exc:
        raise SqlValidationError(f"SQL 解析失败: {exc}") from exc
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise SqlValidationError("只允许执行单条 SQL")
    return statements[0]


def validate_readonly(sql: str, dialect: str = "postgres", max_rows: int = 50) -> str:
    """校验 SQL 并返回规范化后的单条只读语句。

    Args:
        sql: LLM 生成的 SQL。
        dialect: 目标数据库方言（postgres/mysql/...）。
        max_rows: 最大返回行数；没有 LIMIT 时自动补 ``LIMIT max_rows + 1``。

    Raises:
        SqlValidationError: 语句为空、多条、包含写操作或危险结构。
    """
    text = (sql or "").strip()
    if not text:
        raise SqlValidationError("SQL 不能为空")

    target = normalize_dialect(dialect)
    tree = _parse(text, target)

    if type(tree).__name__ not in _ALLOWED_ROOT_NAMES:
        raise SqlValidationError("只允许 SELECT / WITH / UNION 查询")

    for node in tree.walk():
        node_name = type(node).__name__
        if node_name in _FORBIDDEN_NODE_NAMES:
            raise SqlValidationError(f"不允许的 SQL 结构: {node_name}")

        # DataAgent 只执行自包含 SQL，不接受绑定参数。:name / %(name)s 在
        # PostgreSQL 里本来就不是合法占位符，提前拒绝比让 DBAPI 报
        # “tuple/dict is not a sequence”更明确，也避免模型反复改写重试。
        if isinstance(node, (exp.Placeholder, exp.Parameter)):
            raise SqlValidationError(
                "SQL 不能包含 :name / %(name)s / $1 绑定参数；"
                "请使用字面量，例如 LIKE '%后制动片%'",
                code="BIND_PARAM_UNSUPPORTED",
                retryable=False,
            )

        if isinstance(node, exp.Anonymous):
            function_name = (node.name or "").strip().lower()
            if function_name in _DANGEROUS_FUNCTIONS:
                raise SqlValidationError(f"不允许的函数: {function_name}")

    # 没有 LIMIT 时补一个，多取一条用于判断 truncated。
    if tree.args.get("limit") is None:
        tree = tree.limit(max(1, int(max_rows)) + 1)

    try:
        return tree.sql(dialect=target or None)
    except Exception as exc:  # sqlglot 不能生成该方言时，保留原 SQL 更安全
        raise SqlValidationError(f"SQL 方言转换失败: {exc}") from exc


__all__ = ["normalize_dialect", "validate_readonly"]