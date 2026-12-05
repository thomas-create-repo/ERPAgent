"""Remove legacy local artifact directories after RustFS has been verified.

Legacy paths:
  backend/.sandbox/users/*/user-data/{uploads,outputs}
  backend/download/*

This script never touches RustFS. It lists first; pass --yes to delete.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from erpflow.config import BACKEND_ROOT, DOWNLOAD_DIR

LEGACY_SANDBOX = BACKEND_ROOT / ".sandbox"


def _files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return [p for p in root.rglob("*") if p.is_file() and not p.is_symlink()]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes", action="store_true", help="actually delete")
    args = parser.parse_args()

    for root in (LEGACY_SANDBOX, DOWNLOAD_DIR):
        files = _files(root)
        print(f"{root}: {len(files)} file(s)")
        if args.yes and root.exists():
            shutil.rmtree(root, ignore_errors=True)
            print(f"  removed {root}")
        elif not args.yes:
            for path in files[:20]:
                print(f"  {path}")
            if len(files) > 20:
                print(f"  ... and {len(files) - 20} more")


if __name__ == "__main__":
    main()
