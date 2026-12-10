"""Delete LangGraph checkpoints whose server thread has no conversation row.

The gateway stores conversations under the client thread id, while LangGraph
checkpoints use a deterministic UUID5 of that id (``server_thread_id``).  When a
conversation is deleted from the UI, the checkpoint tables must be cleaned up
too; otherwise orphaned threads keep consuming space and make the state schema
look like it contains duplicate conversations.

Usage::

    uv run python scripts/cleanup_orphan_checkpoints.py          # dry-run
    uv run python scripts/cleanup_orphan_checkpoints.py --yes    # delete

This is intentionally a CLI, not an HTTP endpoint.
"""
from __future__ import annotations

import argparse
import uuid

import psycopg

from erpflow.config import AGENT_DB_SCHEMA, AGENT_DB_URL
from erpflow.state_db import to_libpq_conninfo, validate_schema

_CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")


def server_thread_id(thread_id: str) -> str:
    """Keep in sync with ``app.services.langgraph_client.server_thread_id``."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"erp-agent:{thread_id}"))


def _table(schema: str, name: str) -> str:
    return f"{validate_schema(schema)}.{name}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="actually delete")
    parser.add_argument(
        "--schema",
        default=AGENT_DB_SCHEMA,
        help=f"PostgreSQL schema (default: {AGENT_DB_SCHEMA})",
    )
    args = parser.parse_args()
    schema = validate_schema(args.schema)

    with psycopg.connect(to_libpq_conninfo(AGENT_DB_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT thread_id FROM {_table(schema, 'conversations')}")
            conversation_ids = [row[0] for row in cur.fetchall()]
            if not conversation_ids:
                raise SystemExit(
                    "No conversations found; refusing to delete every checkpoint."
                )
            known = {server_thread_id(thread_id) for thread_id in conversation_ids}

            orphan_counts: dict[str, int] = {}
            orphan_threads: set[str] = set()
            for table in _CHECKPOINT_TABLES:
                cur.execute(
                    f"SELECT thread_id, count(*) FROM {_table(schema, table)} "
                    "GROUP BY thread_id"
                )
                counts = {row[0]: int(row[1]) for row in cur.fetchall()}
                orphans = {thread_id: n for thread_id, n in counts.items() if thread_id not in known}
                orphan_counts[table] = sum(orphans.values())
                orphan_threads.update(orphans)

        print(
            f"conversations={len(conversation_ids)} "
            f"orphan_threads={len(orphan_threads)}"
        )
        for table, count in orphan_counts.items():
            print(f"  {table}: {count} orphan row(s)")

        if not orphan_threads:
            print("Nothing to clean.")
            return
        if not args.yes:
            print("Dry-run only; pass --yes to delete.")
            return

        with conn.transaction():
            with conn.cursor() as cur:
                for table in _CHECKPOINT_TABLES:
                    cur.execute(
                        f"DELETE FROM {_table(schema, table)} "
                        "WHERE thread_id = ANY(%s)",
                        (list(orphan_threads),),
                    )
        print(f"Deleted checkpoints for {len(orphan_threads)} orphan thread(s).")


if __name__ == "__main__":
    main()