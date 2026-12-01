# Claude Code sandbox (dev and Mac)

Set up 2026-11-04. Claude Code runs in bypass mode on `dev` (through T3) and on the Mac. The sandbox gives it a
boundary without asking for credentials: credential files are unreadable to every tool Claude has, and the few
commands that need credentials run through named doors.

| Layer | What it does | Applies to |
|---|---|---|
| `permissions.deny` `Read(...)` | credential files unreadable; also blocks Edit/Write there | Read/Edit/Write tools, recognised Bash file commands, and (fed to `sandbox.filesystem.denyRead`) every sandboxed process |
| `permissions.deny` `Edit(...)` | no planting binaries in `~/.local/bin` (first on PATH) or editing shell rc files | all file tools, sandboxed writes |
| `sandbox` (bubblewrap / Seatbelt) | Bash writes only inside the working dir, `~/.npm`, `~/.cache`; network through a proxy | Bash, Monitor, subagents |
| `credentials.files` mask (dev only) | `gh` sees a placeholder token; the proxy swaps the real one in for GitHub only | sandboxed `gh` |
| `excludedCommands` | the doors: commands that run with full access, no prompt | text match on the whole call |
| unsandboxed retry | after a sandbox failure Claude retries outside it, silently (bypass mode) | Bash |

Files: `dev.json` (copy of what is in `dev:~/.claude/settings.json`), `mac.json` (not yet installed).

## Verified on dev (claude -p probes, 2026-11-04)

Blocked: reading `~/.ssh`, the gh token (masked), Claude's own credentials, the lc token, project `.env` files,
the messaging token env var; writing `~/.local/bin`, `~/.bashrc`; Read tool on `~/.ssh`; Write tool into `~/.local/bin`.
Works: project reads/writes, `npm view`, `gh api user` (masked), private `git ls-remote` (door), `lc status` (door),
`peek` on a dev server (door), any public host (bypass mode allows unlisted hosts; the allowlist matters only in
prompting modes).

## Working inside it

- A door only opens when the whole call matches: `lc status | head` stays sandboxed and fails. Call the door alone.
- Sandboxed commands cannot reach this host's own addresses (127.0.0.1, its tailnet name). Check a dev server with
  `peek URL` (`~/.local/bin/peek`: GET only, this host only). A server started inside a sandboxed command is visible
  only to that same command; long-running servers go in systemd units (`systemctl` is a door).
- `sudo` cannot run sandboxed; Claude retries it unsandboxed.
- Temp files: `$TMPDIR`, not `/tmp`.

## 2026-11-04 evening: no approval prompts

Why: the first version asked the owner before every unsandboxed retry. On dev that was 57 prompts in five sessions:
dev is a services box, and chained calls (`systemctl ...; sleep 4; journalctl ...`), the system bus, tailscaled's
socket, X for browser tests, this host's own addresses and writes to /tmp all fail sandboxed. The T3 secrets folder was
also denied, which broke credentials the owner hands over on purpose. Removed the ask rule and that deny, allowed /tmp.
Now the sandbox is the default for every command, not a wall: supply-chain code (an npm postinstall, a cloned repo's
script) that runs inside a normal command still cannot read the keys, but a failing command is retried outside it.

## What it does not stop (bypass mode)

- The unsandboxed retry is silent, so a command can leave the sandbox if it first fails inside it.

- The Edit/Write tools are not sandboxed. Outside the denied paths they can write anywhere, including a project's
  `.git/hooks` or a systemd unit, which a door (`git push`, `systemctl`) then runs with full access. Deny rules cover
  the worst paths only.
- Doors with file arguments can carry a file out: `git push` to any remote, and on the Mac `gh`, `scp`, `rsync`, `ssh`.
- Code Claude writes runs unsandboxed later when the owner or a service runs it.
- So this stops the common injection (a shell command that reads a key and ships it), not a fully hijacked agent.
  The hard boundary is a VM with no secrets on it, as the harness VM is.

## Mac

macOS masks by denying (no placeholder copy), so `gh` and git network calls are doors there, and so are `ssh`,
`scp`, `rsync` (the operator path to the box) and `wrangler` (deploys). `npx wrangler` runs the project's own
`node_modules`, which sandboxed commands can write: accepted for seamless deploys. Install on the Mac:

```bash
scp dev:code/projects/Local-AI-Lab/docs/claude-sandbox/mac.json /tmp/ && cp ~/.claude/settings.json ~/.claude/settings.json.pre-sandbox && jq -s '.[0] as $s | .[1] as $c | $s | .permissions = (($s.permissions // {}) * $c.permissions) | .sandbox = $c.sandbox' ~/.claude/settings.json /tmp/mac.json > /tmp/s.json && mv /tmp/s.json ~/.claude/settings.json
```

Undo on either machine: restore the backup (`~/.claude/backups/settings.json.pre-sandbox-20261104` on dev).

## Cloud

Claude Code cloud sessions already run in a throwaway VM (the agentic-sandbox case): GitHub comes from the GitHub
app, other secrets from the environment's variables in the claude.ai/code environment settings. Nothing to set here.

## 2026-11-06: ssh doors on dev

`ssh`, `scp`, `rsync` added to dev's doors (owner's OK, 11-06). Dev had never reached the AI box: the box key and
`Host aibox` lived only on the Mac, and the tailnet ACL closes port 22 to dev. Dev now has its own key
(its own file in `~/.ssh`, the box's Claude account) and `Host aibox` -> the box's LAN address. `~/.ssh` stays
read-denied: the door lets ssh read its key, Claude never does. Same tradeoff as on the Mac: a door can carry a file out.
