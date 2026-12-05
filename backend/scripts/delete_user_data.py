"""Delete one user's RustFS artifacts and runtime staging.

This is intentionally a CLI, not a public HTTP endpoint: the gateway has no
auth layer yet. Wire it to an authenticated admin API later.
"""
from __future__ import annotations

import argparse

from erpflow.backends.artifact_service import artifact_service
from erpflow.backends.user_data import clear_user_data


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("user_id")
    parser.add_argument("--yes", action="store_true", help="actually delete")
    args = parser.parse_args()

    if not args.yes:
        records = artifact_service.list(args.user_id, include_superseded=True)
        print(f"user={args.user_id} artifacts={len(records)} (dry-run; pass --yes)")
        for record in records:
            print(f"  {record.kind:6} {record.relative_path}  {record.size} bytes")
        return

    deleted = artifact_service.delete_by_user(args.user_id)
    clear_user_data(args.user_id)
    print(f"deleted {deleted} artifact(s) for {args.user_id}")


if __name__ == "__main__":
    main()
