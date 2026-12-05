#!/usr/bin/env python3
"""Fail-closed session-scoped Landlock executable launcher."""

import argparse
import ctypes
import os
import platform
import pwd
import re
import sys
from pathlib import Path

CREATE = 444
ADD = 445
RESTRICT = 446
PATH_BENEATH = 1
PR_SET_NO_NEW_PRIVS = 38

WRITE_FILE = 1 << 1
MAKE_REMOVE = sum(1 << i for i in range(4, 13))
REFER = 1 << 13
TRUNCATE = 1 << 14
IOCTL_DEV = 1 << 15

class Ruleset(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]

class PathRule(ctypes.Structure):
    _fields_ = [
        ("allowed_access", ctypes.c_uint64),
        ("parent_fd", ctypes.c_int),
    ]

def fail(message):
    raise RuntimeError(message)

def checked_workspace(raw):
    account = pwd.getpwuid(os.geteuid()).pw_name

    if not account.startswith("hermes-"):
        fail("Must run as a dedicated Hermes agent user")

    agent = account.removeprefix("hermes-")
    root = Path("/hermes") / agent / "workspace"
    path = Path(raw)

    if not path.is_absolute():
        fail("Workspace must be absolute")

    if root.is_symlink() or path.is_symlink():
        fail("Symlink workspace refused")

    root_resolved = root.resolve(strict=True)
    resolved = path.resolve(strict=True)

    if root_resolved != root or resolved != path:
        fail("Workspace path redirects through a symlink")

    if path.parent != root:
        fail("Workspace must be a direct session directory")

    if not re.fullmatch(
        r"[0-9]{8}-[0-9]{6}(?:-[0-9]{2,4})?",
        path.name,
    ):
        fail("Invalid session directory label")

    if not path.is_dir() or not root.is_dir():
        fail("Workspace missing")

    if path.stat().st_uid != os.geteuid():
        fail("Workspace owned by wrong user")

    for name in ("tmp", "cache"):
        directory = path / name
        if directory.is_symlink() or not directory.is_dir():
            fail(f"Missing or unsafe workspace {name}")

    return path

def apply_landlock(workspace):
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        fail("Unsupported operating system or architecture")

    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long

    abi = libc.syscall(CREATE, None, 0, 1)

    if abi < 5:
        fail("Landlock ABI 5 or newer required")

    rights = WRITE_FILE | MAKE_REMOVE | REFER | TRUNCATE | IOCTL_DEV

    attr = Ruleset(rights)
    fd = libc.syscall(
        CREATE, ctypes.byref(attr), ctypes.sizeof(attr), 0
    )

    if fd < 0:
        raise OSError(ctypes.get_errno(), "Landlock ruleset")

    def allow(path, access):
        pfd = os.open(
            path, os.O_PATH | os.O_CLOEXEC
        )
        try:
            rule = PathRule(access, pfd)
            result = libc.syscall(
                ADD, fd, PATH_BENEATH,
                ctypes.byref(rule), 0
            )
            if result != 0:
                raise OSError(
                    ctypes.get_errno(),
                    f"Landlock rule for {path}"
                )
        finally:
            os.close(pfd)

    try:
        vault = Path("/hermes/shared/obsidian")

        if vault.is_symlink() or vault.resolve(strict=True) != vault:
            fail("Unsafe shared Obsidian path")

        allow(str(workspace), rights)
        allow(str(vault), rights)

        # Allow normal shell redirection to /dev/null,
        # without granting access to other devices.
        allow("/dev/null", WRITE_FILE | TRUNCATE)

        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "no_new_privs")

        if libc.syscall(RESTRICT, fd, 0) != 0:
            raise OSError(ctypes.get_errno(), "Landlock restrict")
    finally:
        os.close(fd)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    command = list(args.command)
    if command and command[0] == "--":
        command.pop(0)

    if not command:
        fail("No executable supplied")

    workspace = checked_workspace(args.workspace)

    apply_landlock(workspace)

    os.environ["HOME"] = str(workspace)
    os.environ["TMPDIR"] = str(workspace / "tmp")
    os.environ["TMP"] = str(workspace / "tmp")
    os.environ["TEMP"] = str(workspace / "tmp")
    os.environ["XDG_CACHE_HOME"] = str(workspace / "cache")
    os.environ["XDG_CONFIG_HOME"] = str(workspace / ".config")
    os.environ["XDG_DATA_HOME"] = str(workspace / ".local/share")

    original_cwd = Path.cwd()
    if original_cwd != workspace and workspace not in original_cwd.parents:
        fail("Initial working directory outside session")
    if original_cwd.resolve(strict=True) != original_cwd:
        fail("Redirected initial working directory")
    os.chdir(original_cwd)

    os.execvpe(command[0], command, os.environ)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"LANDLOCK DENIED: {exc}", file=sys.stderr)
        sys.exit(77)
