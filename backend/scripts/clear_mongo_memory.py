"""Delete legacy Mongo memory (dev-only).

V2 stores memory in PostgreSQL. This script removes the old memory namespaces
from ``langgraph_store`` so nothing stale is left behind. It never touches
checkpoints (conversations) or skills unless explicitly asked.

Usage:
    python scripts/clear_mongo_memory.py --dry-run
    python scripts/clear_mongo_memory.py
    python scripts/clear_mongo_memory.py --include-skills
"""
from __future__ import annotations

import argparse
import os
import sys

from pymongo import MongoClient

DEFAULT_URI = "mongodb://localhost:27017"
MEMORY_ROOTS = ("memories", "user-preferences")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--include-skills", action="store_true",
        help="also delete persisted-skills (checkpoints are never touched)",
    )
    args = parser.parse_args()

    uri = os.getenv("MONGODB_URI", DEFAULT_URI)
    db_name = os.getenv("MONGODB_DB_NAME", "erp_agent")
    roots = list(MEMORY_ROOTS)
    if args.include_skills:
        roots.append("persisted-skills")

    client = MongoClient(uri, serverSelectionTimeoutMS=3000)
    try:
        client.admin.command("ping")
    except Exception as exc:
        print(f"Mongo unavailable: {exc}", file=sys.stderr)
        return 1

    collection = client[db_name]["langgraph_store"]
    query = {"namespace.0": {"$in": roots}}
    count = collection.count_documents(query)
    print(f"Matched {count} documents in {db_name}.langgraph_store, roots={roots}")
    if args.dry_run:
        print("Dry run: nothing deleted.")
        return 0

    result = collection.delete_many(query)
    print(f"Deleted {result.deleted_count} documents.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())