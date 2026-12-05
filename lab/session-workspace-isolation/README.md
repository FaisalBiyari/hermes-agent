# Session-Workspace Isolation — per-conversation working space for Hermes

The lab subsystem running on our Hermes host (`ubuntu-hermes`) since 2026-10-27.
**Every conversation gets its own timestamped workspace + sandbox — and terminals pick it
up automatically, with no gateway restart.**

## What you get

- **New session → fresh workspace**: `/hermes/<agent>/workspace/20261205-220130-01`
  (timestamp labels; sessions get matching titles).
- **Compression rotation keeps the space**: when context compaction mints a child session,
  the child is *aliased* to the parent's workspace (SQLite registry) — the agent's files
  survive the session restart, strangers don't share them.
- **Terminals follow the conversation**: cached terminal environments are keyed by bound
  workspace; stale CWDs from earlier `/new` routes are discarded; a cross-session cached
  snapshot/agent is **refused**, not reused.
- **Landlock sandbox on every agent command**: shells, background-ish spawns and code
  kernels launch through a root-owned launcher that confines writes to the bound
  workspace (+ shared vault).

## Files in this branch

| Path | Role |
|---|---|
| `agent/hermes_workspace_bridge.py` | session → workspace binding, compression aliasing, titles (in-tree) |
| `tools/hermes_landlock_guard.py` | per-turn bound-workspace authority + guarded argv (in-tree) |
| 14 modified files (`agent/*`, `gateway/*`, `tools/*`) | hook points + managed-mode enforcement (see diff) |
| `allocator.py` | deploy file → `/opt/hermes-session-workspace/allocator.py` (root:root 0755) |
| `landlock_exec.py` | deploy file → `/opt/hermes-session-workspace/landlock_exec.py` (root:root 0755 — guard verifies owner+mode) |
| `hermes-isolated@.service` + `dropins/` | unit template; `40-workspace.conf` injects `HERMES_WORKSPACE_ROOT` |

## Deployment shape (required by the guards)

- Dedicated Unix account per agent: `hermes-<name>`, home `/hermes/<name>/home`,
  workspace root exactly `/hermes/<name>/workspace`.
- Workspace dirs must be real dirs (no symlinks), owned by the agent, each with `tmp/`
  and `cache/` children (allocator creates them).
- `HERMES_WORKSPACE_ROOT` env activates the whole subsystem — unset ⇒ upstream behavior
  untouched.
- `/opt/hermes-session-workspace/` owned root:root, not group-writable (enforced at exec).

## Caveats (as shipped on our box)

- **Background terminal spawns are disabled** in managed mode until sandbox integration.
- `HERMES_ADAM_SMOKE_NO_AUTOWORK=1` gates cron/housekeeping autowork for smoke tests.
- This branch is based on `bf0203a7` — the exact commit the six agent instances run.

## Provenance

Extracted 2026-12-05 from six production instances (identical uncommitted patches,
md5-verified), read live over SSH with per-file sha256 match, archived, secret-scanned.
Faisal Biyari's lab work; packaged by Ziyad.
