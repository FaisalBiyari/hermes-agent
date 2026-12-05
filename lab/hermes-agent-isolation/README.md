# Hermes Agent — Multi-Agent Host Isolation Kit

How we run **multiple Hermes agents as separate Unix users on one host**, each with its own
home, workspace, and gateway — while sharing one vault. The key property: a profile's new
session — and every terminal session it spawns — **automatically gets the right working
space and HOME, with no gateway restart per session**.

## The trick in one line

The profile's identity lives in the **systemd unit's process environment**
(`HOME`, `HERMES_HOME`, `XDG_*`, `PATH`, `WorkingDirectory`) — the gateway inherits it once
at start, every session and spawned shell inherits it from the process. Per-session config
switching is never needed.

## Layout convention

```
/hermes/<agent>/                 # user root
    CUTOVER-READY                # gate file — unit refuses to start without it
    home/                        # = HOME = HERMES_HOME (config, .env, data)
    workspace/                   # = WorkingDirectory
/hermes/shared/                  # shared vault (group `hermes`, ACL-managed)
/opt/hermes-agent-instances/<agent>/   # per-agent git checkout + .hermes/bin launchers
```

- One Unix user per agent (`ziyad`, `sultan`) + shared group `hermes` (agents + human).
- A `hermes` group member sees `/hermes/shared` fully r/w; everything else stays `o::---`.

## Files here

| File | Role |
|---|---|
| `hermes-gateway-<agent>.service` | Isolated per-profile gateway; env defines the profile's world |
| `10-lcm-commands.conf` | Drop-in example (`systemctl edit` pattern for per-unit flags) |
| `hermes-shared-acl-fix` | One-shot: setfacl + default-ACL + setgid policy on `/hermes/shared` |
| `hermes-shared-acl-watch` | inotify watcher — fixes ACLs on every `create`/`moved_to` |
| `hermes-shared-acl-reconcile.service` + `.timer` | 5-min belt-and-braces reconciliation |

Replace `<agent>` (e.g. `ziyad`) to clone the pattern for another profile.

## Cutover procedure (multiplexer → isolated)

1. Create user + group; build the trees above.
2. Clone/provision the instance checkout; run the installer so `.hermes/bin` launchers exist.
3. Copy per-profile `.env` (secrets stay **out of git** — mode `0600`).
4. Install unit, **do not create `CUTOVER-READY` yet** — `ConditionPathExists` keeps it inert.
5. `systemctl daemon-reload && systemctl start hermes-gateway@<agent>` stays gated until:
6. `touch /hermes/<agent>/CUTOVER-READY && systemctl restart hermes-gateway-<agent>.service`
7. Keep pre-change launcher backups as `*.before-isolation` (rollback path).

## Why terminal sessions "just get it"

The gateway spawns shells as a child process → they inherit its env (`HOME`, `PATH`, cwd).
Because each profile now has **its own gateway unit**, the env is baked at gateway start,
identical for all sessions — no per-session reload, no shared-gateway restart storm, and one
profile's changes can never leak into another's terminal.

## Not included (deliberately)

- `.env` files — bot tokens/webhook secrets never touch the repo.
- The instance checkouts themselves — provision via the standard Hermes installer.
