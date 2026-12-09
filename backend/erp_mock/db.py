"""ERP Mock 数据库连接与初始化。"""
from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine


def _find_env_file() -> Path | None:
    override = os.getenv("ERP_ENV_FILE")
    if override and Path(override).is_file():
        return Path(override)
    for directory in Path(__file__).resolve().parents:
        env_file = directory / ".env"
        if env_file.is_file():
            return env_file
    return None


_env_file = _find_env_file()
if _env_file is not None:
    load_dotenv(_env_file)

DEFAULT_DB_URL = "postgresql+psycopg2://postgres:postgres123@localhost:5432/erp_agent"
DB_URL = os.getenv("ERP_DB_URL", DEFAULT_DB_URL)

_HERE = Path(__file__).resolve().parent
SCHEMA_SQL = (_HERE / "schema.sql").read_text(encoding="utf-8")
SEED_SQL = (_HERE / "seed_data.sql").read_text(encoding="utf-8")

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(DB_URL, pool_pre_ping=True, future=True)
    return _engine


def _to_plain(value: Any) -> Any:
    return float(value) if isinstance(value, Decimal) else value


def rows(result) -> list[dict]:
    return [
        {k: _to_plain(v) for k, v in dict(row).items()}
        for row in result.mappings().all()
    ]


def one(result) -> dict | None:
    data = rows(result)
    return data[0] if data else None


def page_result(records: list[dict], total: int, current: int, size: int) -> dict:
    return {
        "records": records,
        "total": total,
        "current": current,
        "size": size,
        "pages": (total + size - 1) // size if size else 0,
    }


def exec_script(conn, sql: str) -> None:
    dbapi_conn = conn.connection.dbapi_connection
    with dbapi_conn.cursor() as cur:
        cur.execute(sql)


def init_db() -> None:
    engine = get_engine()
    with engine.begin() as conn:
        has_current = conn.execute(
            text("SELECT to_regclass('public.purchase_orders') IS NOT NULL")
        ).scalar_one()
        if has_current:
            supplier_count = conn.execute(
                text("SELECT COUNT(*) FROM suppliers")
            ).scalar_one()
            if supplier_count:
                return
            exec_script(conn, SEED_SQL)
            return

        has_legacy = conn.execute(
            text(
                "SELECT to_regclass('public.orders') IS NOT NULL"
                " OR to_regclass('public.order_detail') IS NOT NULL"
            )
        ).scalar_one()
        if has_legacy:
            raise RuntimeError(
                "检测到不兼容的 ERP 表结构。请换一个空数据库，或先清空现有 ERP 业务表。"
            )

        exec_script(conn, SCHEMA_SQL)
        exec_script(conn, SEED_SQL)
