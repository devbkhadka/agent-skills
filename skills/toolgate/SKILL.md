---
name: toolgate
description: Discover configured ToolGate profiles, inspect available services and schemas, execute CLI/REST tools through ToolGate, and request or claim grant/action approvals without exposing bearer tokens.
---

# ToolGate

Use the `toolgate` CLI for all ToolGate interactions. **Never** read `profiles.json` or `.toolgate/claimed.json` directly, and **never** pass raw bearer tokens in `curl` or shell commands — `toolgate` loads tokens in-process and scrubs output.

## 1. Check Available Profiles (Zero Network Requests)

```bash
toolgate profiles          # lists configured profiles + active local claimed profiles
toolgate config show       # resolved URL, CA cert, profiles file, claimed file, active profile
```

- **Configured profiles** live in `TOOLGATE_PROFILES_FILE` (default `~/.config/toolgate/profiles.json`) — e.g. `baseline` (zero grants, used for discovery & approval requests) plus machine-specific profiles like `mobile`.
- **Claimed profiles** live locally in `TOOLGATE_CLAIMED_FILE` (default `./.toolgate/claimed.json`, auto-gitignored, `0600`) and expire automatically.
- Pick a profile with `--profile <name>` (`-p <name>`). Precedence: `--profile` > `TOOLGATE_PROFILE` > manifest `default`.

## 2. Discover Services & Commands

```bash
toolgate services
toolgate describe <tool>
toolgate describe <tool> <subcommand...>
```

Discovery shows what the active profile can run (`allowed`, `conditional`) and what it can request (`requestable`).

## 3. Invoke Tools

```bash
# CLI tool
toolgate [-p <profile>] call <tool> -- <argv...>

# REST tool
toolgate [-p <profile>] rest <tool> <METHOD> <path> [--query k=v]... [--body '<json>']
```

If a call returns `403`, inspect the structured error (`requiredLevel`, `grantedLevel`, `approvalRequest`, `flagNearMisses`, `suggestions`) before retrying or requesting approval.

## 4. Request & Claim Grant Approvals (Immutable Tokens)

All tokens are immutable: approving a request never mutates `baseline` or any shared profile. Instead, claiming mints a fresh single-grant token saved locally in `./.toolgate/claimed.json`.

```bash
# 1. Request minimal needed scope/level (use --resource when the tool is resource-scoped)
toolgate [-p <profile>] approval request <tool> <level> --reason "<concise reason>" [--resource <id>]

# 2. Share the approval ID and verificationCode with the user so they can approve in ToolGate Admin.

# 3. Wait & auto-claim (or claim directly once user confirms)
toolgate [-p <profile>] approval wait <id> [--timeout 300] [--name <local-profile>]
toolgate [-p <profile>] approval claim <id> [--name <local-profile>]
toolgate [-p <profile>] approval status <id>

# 4. Run the elevated call using the printed claimed profile name
toolgate -p <claimed-profile> call <tool> -- <argv...>
```

## 5. One-Time Per-Call Action Approvals

When a tool/rule supports single-execution action approval instead of a persistent grant:

```bash
toolgate [-p <profile>] action request <tool> --reason "<reason>" -- <argv...>
toolgate [-p <profile>] action request <tool> --reason "<reason>" --rest <METHOD> <path> [--query k=v] [--body '<json>']
toolgate [-p <profile>] action status <id>
toolgate [-p <profile>] action execute <id>
```

## Configuration Precedence

Highest → lowest:
1. CLI flags: `--url`, `--ca-cert`, `--profile`, `--profiles-file`, `--claimed-file`
2. Env vars: `TOOLGATE_URL`, `TOOLGATE_CA_CERT`, `TOOLGATE_PROFILE`, `TOOLGATE_PROFILES_FILE`, `TOOLGATE_CLAIMED_FILE`
3. Per-profile `url` / `caCert` in `profiles.json`
4. Top-level `url` / `caCert` / `default` in `profiles.json`
