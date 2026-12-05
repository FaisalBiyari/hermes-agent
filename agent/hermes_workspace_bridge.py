"""Connect Hermes sessions to timestamped workspaces."""

import importlib.util
import os
import sqlite3
from functools import lru_cache
from pathlib import Path

ALLOCATOR = Path("/opt/hermes-session-workspace/allocator.py")


@lru_cache(maxsize=1)
def _allocator():
    spec = importlib.util.spec_from_file_location(
        "_hermes_workspace_allocator", ALLOCATOR
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Workspace allocator unavailable")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _root(root=None):
    raw = root if root is not None else os.environ.get(
        "HERMES_WORKSPACE_ROOT", ""
    )
    if not raw:
        return None
    return _allocator().checked_root(raw)


def _connect(root):
    database = _allocator().registry_path(root)

    if database.is_symlink():
        raise RuntimeError("Workspace registry symlink refused")

    conn = sqlite3.connect(
        database, timeout=30, isolation_level=None
    )

    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS compression_aliases (
                session_id TEXT PRIMARY KEY,
                canonical_id TEXT NOT NULL
            )
        """)
        return conn
    except BaseException:
        conn.close()
        raise


def workspace_for_session(session_id, *, root=None):
    base = _root(root)

    if base is None:
        return None

    if not isinstance(session_id, str) or not session_id.strip():
        raise RuntimeError("Missing Hermes session ID")

    with _connect(base) as db:
        row = db.execute(
            "SELECT canonical_id FROM compression_aliases "
            "WHERE session_id=?",
            (session_id,)
        ).fetchone()

        canonical_id = row[0] if row else session_id

    return _allocator().allocate(base, canonical_id)


def link_compression_workspace(parent_id, child_id, *, root=None):
    base = _root(root)

    if base is None:
        return

    if not parent_id or not child_id or parent_id == child_id:
        raise RuntimeError("Invalid compression session IDs")

    with _connect(base) as db:
        db.execute("BEGIN IMMEDIATE")

        try:
            parent_alias = db.execute(
                "SELECT canonical_id FROM compression_aliases "
                "WHERE session_id=?",
                (parent_id,)
            ).fetchone()

            canonical = (
                parent_alias[0] if parent_alias else parent_id
            )

            parent = db.execute(
                "SELECT label FROM sessions WHERE session_id=?",
                (canonical,)
            ).fetchone()

            if parent is None:
                raise RuntimeError(
                    "Parent session workspace not allocated"
                )

            _allocator().checked_folder(base, parent[0])

            direct = db.execute(
                "SELECT label FROM sessions WHERE session_id=?",
                (child_id,)
            ).fetchone()

            if direct and direct[0] != parent[0]:
                raise RuntimeError(
                    "Child already has another workspace"
                )

            linked = db.execute(
                "SELECT canonical_id FROM compression_aliases "
                "WHERE session_id=?",
                (child_id,)
            ).fetchone()

            if linked and linked[0] != canonical:
                raise RuntimeError(
                    "Conflicting compression workspace alias"
                )

            if not direct and not linked:
                db.execute(
                    "INSERT INTO compression_aliases VALUES (?, ?)",
                    (child_id, canonical)
                )

            db.commit()

        except BaseException:
            db.rollback()
            raise



def bind_agent_workspace(agent, *, task_id=None):
    """Bind both the conversation and its actual execution task."""
    if not os.environ.get("HERMES_WORKSPACE_ROOT"):
        return None

    session_id = getattr(agent, "session_id", None)
    folder = workspace_for_session(session_id)

    if folder is None:
        raise RuntimeError("Required session workspace unavailable")

    from tools.hermes_landlock_guard import bind_session_workspace
    bind_session_workspace(str(folder))
    from tools.terminal_tool import register_task_env_overrides
    from agent.runtime_cwd import set_session_cwd

    execution_id = (
        task_id if task_id is not None
        else getattr(agent, "_current_task_id", None)
    )

    identifiers = {session_id}

    if execution_id is not None:
        if not isinstance(execution_id, str) or not execution_id.strip():
            raise RuntimeError("Invalid execution task ID")
        identifiers.add(execution_id)

    for identifier in identifiers:
        register_task_env_overrides(
            identifier,
            {"cwd": str(folder)}
        )

    set_session_cwd(str(folder))
    agent.session_cwd = str(folder)

    return folder


def timestamp_session_title(agent):
    """Name an untitled persistent session after its workspace."""
    if not os.environ.get("HERMES_WORKSPACE_ROOT"):
        return None

    session_id = getattr(agent, "session_id", None)
    db = getattr(agent, "_session_db", None)

    if db is None:
        return None

    folder = workspace_for_session(session_id)

    existing = db.get_session_title(session_id)
    if existing:
        return existing

    result = db.set_session_title(session_id, folder.name)
    if result is False:
        raise RuntimeError("Unable to set timestamp session title")

    return folder.name
