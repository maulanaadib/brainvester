from __future__ import annotations

import json
import sys
from pathlib import Path


def render_mcp_config(
    vault: Path,
    *,
    device: str | None = None,
    python_exe: str | None = None,
) -> dict[str, object]:
    exe = python_exe or sys.executable
    args = ["-m", "brainvester", "--vault", str(vault)]
    if device:
        args.extend(["--device", device])
    args.append("mcp")
    return {
        "mcpServers": {
            "brainvester": {
                "command": exe,
                "args": args,
                "env": {
                    "OBSIDIAN_VAULT_PATH": str(vault),
                },
            }
        }
    }


def render_claude_hooks_config(
    vault: Path,
    *,
    device: str | None = None,
    python_exe: str | None = None,
) -> dict[str, object]:
    exe = python_exe or sys.executable
    dev_flag = f' --device "{device}"' if device else ""
    sync_cmd = f'"{exe}" -m brainvester --vault "{vault}"{dev_flag} sync'
    return {
        "hooks": {
            "Stop": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": sync_cmd,
                        }
                    ],
                }
            ],
            "PreCompact": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": sync_cmd,
                        }
                    ],
                }
            ],
        }
    }


def render_agent_skill_md(vault: Path) -> str:
    return f"""---
name: brainvester-second-brain
description: Shared Git-backed Obsidian Second Brain protocol for multi-agent recall and append-only capture.
---

# Brainvester Second Brain Skill

Use this skill whenever starting a coding/planning session, recalling past project decisions, or recording important outcomes so other AI agents (Claude Code, OpenCode, Hermes, Orca, T3 Code) stay synchronized.

## Golden Rules

1. **Never run raw `git` commands inside the vault** (`{vault}`). Always let Brainvester's mutex-guarded sync daemon or `brain_sync` handle Git to avoid `.git/index.lock` races across parallel agents.
2. **Progressive Disclosure (Save Tokens):**
   - On session start, call `brain_recall` (reads `CRITICAL_FACTS.md` + latest 10 `crew/events/` notes, ~500-800 tokens).
   - Only read `index.md` or call `brain_search` + `brain_read_note` when you need project-specific architecture, decisions, or best practices.
   - Never dump entire `wiki/` directories or raw multi-thousand-line code files into context or capture notes.
3. **Append-Only Writes:**
   - Do **not** directly rewrite `wiki/` pages during normal coding sessions (reserved for the active single-writer compiler).
   - Record short cross-agent handoffs (3-5 lines: project, decision, what changed, next step) via `brain_capture(kind="event", agent="<your-agent>", ...)`.
   - Record deeper session notes, bug root-causes, and architectural decisions via `brain_capture(kind="inbox", agent="<your-agent>", ...)`.
4. **Preserve Human Edits & Schema Governance:**
   - Never modify `<!-- @user -->` blocks or `_SCHEMA.md` directly on `main`. Propose schema updates as notes or via Pull Requests.
"""


def render_hermes_bridge_md(vault: Path, *, python_exe: str | None = None) -> str:
    exe = python_exe or "python3"
    return f"""# Hermes & Multi-Agent Bridge Guide

## 1. Point All Agents on This Machine to One Local Vault

Set one shared environment variable:

```bash
export OBSIDIAN_VAULT_PATH="{vault}"
```

## 2. MCP Clients (Claude Code, OpenCode, Orca, T3 Code)

Merge `mcp-config.json` into your client's MCP configuration file. Every client gets:
- `brain_recall` — low-token startup context (`CRITICAL_FACTS.md` + latest `crew/events/`)
- `brain_capture` — atomic unique-file writes to `crew/events/` or `raw/inbox/`
- `brain_search` & `brain_read_note` — local lexical search and safe vault reader
- `brain_sync` — mutex-guarded `secret_guard -> commit -> pull --rebase -> push`

## 3. Hermes Server Cron Integration (Honcho Dump -> `raw/inbox/`)

Pipe daily Honcho recaps directly into `brainvester capture` (atomic write, zero conflict):

```bash
cat /path/to/honcho_recap.md | {exe} -m brainvester --vault "{vault}" --device server-linux capture --kind inbox --agent hermes
{exe} -m brainvester --vault "{vault}" --device server-linux sync
```

## 4. Agent Skills Folder

Copy `skills/brainvester-second-brain/SKILL.md` into `.agents/skills/brainvester-second-brain/SKILL.md` (or `~/.claude/skills/` / Hermes skills directory) so every agent follows the same progressive-disclosure & append-only protocol.
"""


def export_bridge_bundle(
    vault: Path,
    *,
    out_dir: Path | None = None,
    device: str | None = None,
    python_exe: str | None = None,
) -> dict[str, str]:
    target_dir = (out_dir or (vault / ".brain" / "bridge")).expanduser().resolve()
    skill_dir = target_dir / "skills" / "brainvester-second-brain"
    skill_dir.mkdir(parents=True, exist_ok=True)

    written: dict[str, str] = {}

    mcp_path = target_dir / "mcp-config.json"
    mcp_path.write_text(
        json.dumps(render_mcp_config(vault, device=device, python_exe=python_exe), indent=2) + "\n",
        encoding="utf-8",
    )
    written["mcp_config"] = str(mcp_path)

    hooks_path = target_dir / "claude-code-hooks.json"
    hooks_path.write_text(
        json.dumps(render_claude_hooks_config(vault, device=device, python_exe=python_exe), indent=2) + "\n",
        encoding="utf-8",
    )
    written["claude_hooks"] = str(hooks_path)

    skill_path = skill_dir / "SKILL.md"
    skill_path.write_text(render_agent_skill_md(vault), encoding="utf-8")
    written["agent_skill"] = str(skill_path)

    hermes_path = target_dir / "hermes-bridge.md"
    hermes_path.write_text(render_hermes_bridge_md(vault, python_exe=python_exe), encoding="utf-8")
    written["hermes_guide"] = str(hermes_path)

    return written
