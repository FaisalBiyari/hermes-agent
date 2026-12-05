"""Per-turn authority for agent-command Landlock children."""
import os
import pwd
import re
import stat
from contextvars import ContextVar
from pathlib import Path

_BOUND_SESSION = ContextVar("hermes_landlock_session_workspace", default="")
_RUNNER = Path("/opt/hermes-session-workspace/landlock_exec.py")
_LABEL = re.compile(r"^\d{8}-\d{6}(?:-\d{2,4})?$")

def _checked_workspace(path):
    user = pwd.getpwuid(os.geteuid()).pw_name
    if not user.startswith("hermes-"):
        raise PermissionError("Dedicated Hermes account required")
    base = Path("/hermes") / user.removeprefix("hermes-") / "workspace"
    configured = os.environ.get("HERMES_WORKSPACE_ROOT")
    if configured != str(base):
        raise PermissionError("Incorrect workspace root")
    if base.resolve(strict=True) != base or base.is_symlink():
        raise PermissionError("Unsafe workspace root")
    target = Path(path)
    if not target.is_absolute() or target.parent != base or not _LABEL.fullmatch(target.name):
        raise PermissionError("Workspace must be a named direct child")
    if target.resolve(strict=True) != target or target.is_symlink():
        raise PermissionError("Workspace path contains a symlink")
    if not target.is_dir() or target.stat().st_uid != os.geteuid():
        raise PermissionError("Workspace must belong to this agent")
    for name in ("tmp", "cache"):
        child = target / name
        if child.is_symlink() or not child.is_dir():
            raise PermissionError("Missing or redirected session tmp/cache")
    return target

def bind_session_workspace(path):
    if not os.environ.get("HERMES_WORKSPACE_ROOT"):
        return None
    verified = _checked_workspace(path)
    _BOUND_SESSION.set(str(verified))
    return verified

def managed_workspace_for_cwd(cwd):
    if not os.environ.get("HERMES_WORKSPACE_ROOT"):
        return None
    bound = _BOUND_SESSION.get()
    if not bound:
        raise PermissionError("No session workspace bound in this task context")
    workspace = _checked_workspace(bound)
    requested = Path(cwd or "")
    if not requested.is_absolute() or requested.resolve(strict=True) != requested:
        raise PermissionError("Invalid or redirected requested working directory")
    if requested != workspace and workspace not in requested.parents:
        raise PermissionError("Requested working directory crosses session boundary")
    if not requested.is_dir():
        raise PermissionError("Requested working directory does not exist")
    return workspace

def guarded_argv(cwd, command):
    workspace = managed_workspace_for_cwd(cwd)
    if workspace is None:
        return list(command)
    info = _RUNNER.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise PermissionError("Unprotected Landlock launcher")
    if not command:
        raise ValueError("Empty command")
    return ["/usr/bin/python3", str(_RUNNER), "--workspace", str(workspace), "--", *command]

def authorized_safe_write_roots():
    """Native file tools must use the active bound session, not the parent root."""
    if not os.environ.get("HERMES_WORKSPACE_ROOT"):
        raise PermissionError("Managed workspace protection is not enabled")
    bound = _BOUND_SESSION.get()
    if not bound:
        raise PermissionError("No bound session: file writes are refused")
    workspace = _checked_workspace(bound)
    shared = Path("/hermes/shared/obsidian")
    if shared.is_symlink() or shared.resolve(strict=True) != shared:
        raise PermissionError("Unsafe shared Obsidian directory")
    return {str(workspace), str(shared)}


def current_bound_workspace():
    """Return the validated workspace bound to this execution context."""
    if not os.environ.get("HERMES_WORKSPACE_ROOT"):
        return None
    bound = _BOUND_SESSION.get()
    return _checked_workspace(bound) if bound else None
