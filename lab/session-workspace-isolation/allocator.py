#!/usr/bin/env python3
"""Persistent, concurrency-safe Hermes session workspace allocator."""

import argparse
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Riyadh")
LABEL = re.compile(r"^\d{8}-\d{6}(?:-\d{2,4})?$")


def checked_root(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError("Workspace root missing or is a symlink")
    if root.stat().st_uid != os.geteuid():
        raise RuntimeError("Workspace root belongs to another user")
    return root


def checked_folder(root, label):
    if not LABEL.fullmatch(label):
        raise RuntimeError("Invalid stored workspace label")
    folder = root / label
    if folder.is_symlink() or not folder.is_dir():
        raise RuntimeError("Session workspace missing or unsafe")
    return folder


def registry_path(root):
    """Store real session mappings in private Hermes control-plane state.

    Test roots are supported solely as disposable direct children of the
    workspace root. Real Hermes sessions always use the home registry.
    """
    import pwd

    root = checked_root(root)
    username = pwd.getpwuid(os.geteuid()).pw_name
    if not username.startswith("hermes-"):
        raise RuntimeError("Dedicated Hermes account required")

    agent = username.removeprefix("hermes-")
    expected = Path("/hermes") / agent / "workspace"

    if root != expected:
        permitted = (
            ".workspace-selftest-",
            ".integration-test-",
            ".turn-binding-test-",
        )
        if root.parent != expected or not root.name.startswith(permitted):
            raise RuntimeError("Unexpected test workspace root")
        return root / ".session-workspaces.sqlite3"

    home = expected.parent / "home"
    if home.is_symlink() or home.resolve(strict=True) != home:
        raise RuntimeError("Unsafe Hermes state home")
    if home.stat().st_uid != os.geteuid():
        raise RuntimeError("Hermes state home owned by another user")

    state = home / ".session-registry"
    state.mkdir(mode=0o700, exist_ok=True)
    if state.is_symlink() or state.resolve(strict=True) != state:
        raise RuntimeError("Unsafe session registry directory")
    if state.stat().st_uid != os.geteuid():
        raise RuntimeError("Session registry owned by another user")

    database = state / "session-workspaces.sqlite3"
    if database.is_symlink():
        raise RuntimeError("Session registry database is a symlink")
    return database


def allocate(root, session_id):
    root = checked_root(root)

    if (
        not isinstance(session_id, str)
        or not session_id.strip()
        or len(session_id) > 512
        or "\0" in session_id
    ):
        raise ValueError("Invalid session ID")

    database = registry_path(root)

    if database.is_symlink():
        raise RuntimeError("Workspace registry is a symlink")

    with closing(sqlite3.connect(
        database, timeout=30, isolation_level=None
    )) as db:
        db.execute("PRAGMA busy_timeout=30000")
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                label TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            )
        """)

        db.execute("BEGIN IMMEDIATE")

        try:
            row = db.execute(
                "SELECT label FROM sessions WHERE session_id=?",
                (session_id,)
            ).fetchone()

            if row:
                folder = checked_folder(root, row[0])
                db.commit()
                return folder

            now = datetime.now(TZ)
            base = now.strftime("%Y%m%d-%H%M%S")

            for number in range(1001):
                label = (
                    base if number == 0
                    else f"{base}-{number:02d}"
                )
                folder = root / label

                try:
                    folder.mkdir(mode=0o770)
                except FileExistsError:
                    continue

                try:
                    folder.chmod(0o770)

                    for subdir in ("tmp", "cache"):
                        child = folder / subdir
                        child.mkdir(mode=0o770)
                        child.chmod(0o770)

                    db.execute(
                        "INSERT INTO sessions VALUES (?, ?, ?)",
                        (session_id, label, now.isoformat())
                    )
                    db.commit()
                    return folder

                except Exception:
                    db.rollback()
                    raise

            raise RuntimeError(
                "No collision-free session label available"
            )

        except Exception:
            db.rollback()
            raise


def selftest(root):
    root = checked_root(root)

    with tempfile.TemporaryDirectory(
        prefix=".workspace-selftest-",
        dir=root
    ) as temp:
        test_root = Path(temp)

        first = allocate(test_root, "test-session-1")
        repeated = allocate(test_root, "test-session-1")
        second = allocate(test_root, "test-session-2")

        assert first == repeated
        assert first != second
        assert LABEL.fullmatch(first.name)
        assert LABEL.fullmatch(second.name)
        assert (first / "tmp").is_dir()
        assert (first / "cache").is_dir()

        test_file = first / "test.txt"
        test_file.write_text("workspace-isolated")
        assert test_file.read_text() == "workspace-isolated"

        print("PASS: Timestamp naming")
        print("PASS: Persistent session mapping")
        print("PASS: Distinct session directories")
        print("PASS: Temporary/cache subdirectories")
        print("PASS: Actual file read/write")

    print("PASS: Self-test cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("allocate", "selftest"))
    parser.add_argument("--root", required=True)
    parser.add_argument("--session-id")
    args = parser.parse_args()

    if args.action == "selftest":
        selftest(args.root)
    else:
        if not args.session_id:
            parser.error("--session-id is required")
        print(allocate(args.root, args.session_id))
