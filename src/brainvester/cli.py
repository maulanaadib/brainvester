from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .bridge import export_bridge_bundle
from .capture import write_capture
from .leader_lock import acquire_leader_lease, release_leader_lease
from .mcp_server import BrainvesterMCPServer
from .scheduler import (
    DEFAULT_TASK_NAME,
    build_schedule_artifacts,
    install_schedule,
    schedule_status,
    uninstall_schedule,
)
from .sync_vault import sync_vault

VAULT_GITIGNORE = """# Obsidian UI & cache
.obsidian/workspace.json
.obsidian/workspace-mobile.json
.obsidian/workspaces.json
.obsidian/graph.json
.obsidian/plugins/*/data.json

# Local runtime state, lockfiles & hybrid search indexes
.brain/local/
*.tmp
*.bak
*.lock
*.sqlite
*.sqlite3
*.db
.qmd/
.embeddings/
vector_store/

# Heavy binaries (extract text to raw/clippings/*.md instead)
*.pdf
*.png
*.jpg
*.jpeg
*.webp
*.gif
*.mp4
*.mov
*.mp3
*.wav
*.m4a
*.zip
*.tar.gz
*.7z
*.exe
*.bin
*.docx
*.xlsx
*.pptx

# Secrets & OS junk
.env
.env.*
*.pem
*.key
.DS_Store
Thumbs.db
desktop.ini
*.sync-conflict-*
"""

VAULT_GITATTRIBUTES = "* text=auto eol=lf\n"

STARTER_FILES: dict[str, str] = {
    ".gitignore": VAULT_GITIGNORE,
    ".gitattributes": VAULT_GITATTRIBUTES,
    "_SCHEMA.md": (
        "# Second Brain Schema\n\n"
        "- `raw/` is append-only (never rewritten by compiler).\n"
        "- `crew/events/` stores 3-5 line cross-agent handoff notes (unique file per event).\n"
        "- `wiki/` is maintained by the active single-writer compiler using AI-first format "
        "(`## For future agent` at top, YAML frontmatter, and `<!-- @user -->` blocks preserved).\n"
        "- Changes to `_SCHEMA.md` must go through a Pull Request (`proposal/*`).\n"
    ),
    "CRITICAL_FACTS.md": (
        "---\nupdated: YYYY-MM-DD\n---\n\n"
        "# Critical Facts (~120 tokens max)\n\n"
        "- **Owner:** <Your Name>\n"
        "- **Timezone:** Asia/Jakarta (WIB)\n"
        "- **Active Projects:** <List 2-4 active projects>\n"
        "- **Preferences:** <Language & working style>\n"
    ),
    "SOUL.md": "# Soul & Long-Term Direction\n\nFill this from 40-questions reflections.\n",
    "index.md": "# Wiki Index\n\n<!-- One line per wiki page maintained by compiler -->\n",
    "log.md": "# Compiler Log\n\n<!-- Chronological ingest/lint log and processed SHA-256 hashes -->\n",
}

STARTER_DIRS = [
    "raw/inbox",
    "raw/clippings",
    "wiki/projects",
    "wiki/concepts",
    "wiki/decisions",
    "wiki/entities",
    "wiki/reviews",
    "crew/events",
    ".brain/local",
]


def _resolve_vault(arg_vault: str | None) -> Path:
    raw = arg_vault or os.environ.get("OBSIDIAN_VAULT_PATH") or "."
    return Path(raw).expanduser().resolve()


def cmd_init(vault: Path) -> int:
    for rel_dir in STARTER_DIRS:
        dir_path = vault / rel_dir
        dir_path.mkdir(parents=True, exist_ok=True)
        if not rel_dir.startswith(".brain/local"):
            keep = dir_path / ".gitkeep"
            if not keep.exists():
                keep.write_text("", encoding="utf-8")
    for rel_file, body in STARTER_FILES.items():
        target = vault / rel_file
        if not target.exists():
            target.write_text(body, encoding="utf-8")
    print(f"Initialized brainvester vault structure at: {vault}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="brainvester",
        description="Git-backed multi-agent Second Brain CLI for Obsidian vaults",
    )
    parser.add_argument("--vault", help="Path to local Obsidian vault (or set OBSIDIAN_VAULT_PATH)")
    parser.add_argument("--device", help="Device label (default: hostname)")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Scaffold 3-layer Obsidian Second Brain structure in a private repo")

    p_sync = sub.add_parser(
        "sync",
        help="Run one atomic sync cycle (secret guard -> commit -> pull --rebase -> push)",
    )
    p_sync.add_argument("--branch", default="main")

    p_cap = sub.add_parser("capture", help="Atomically write a unique note to raw/inbox or crew/events")
    p_cap.add_argument("--kind", choices=["inbox", "event"], default="event")
    p_cap.add_argument("--agent", required=True, help="Agent name (e.g. claudecode, opencode, hermes, orca)")
    p_cap.add_argument("--project", help="Optional project name")
    p_cap.add_argument("--text", help="Note content (or pipe via stdin)")

    p_elect = sub.add_parser("elect-test", help="Test atomic leader lease acquire & immediate release")
    p_elect.add_argument("--ttl", type=int, default=20)
    p_elect.add_argument("--jitter", type=float, default=3.0)

    p_sched = sub.add_parser(
        "schedule",
        help="Manage background auto-sync scheduler (5-min interval + logon + on-wake)",
    )
    sched_sub = p_sched.add_subparsers(dest="schedule_action", required=True)

    p_s_prev = sched_sub.add_parser("preview", help="Render scheduler config without installing")
    p_s_prev.add_argument("--interval", type=int, default=5, help="Interval in minutes (default: 5)")
    p_s_prev.add_argument("--branch", default="main")
    p_s_prev.add_argument("--platform", choices=["auto", "windows", "linux"], default="auto")
    p_s_prev.add_argument("--task-name", default=DEFAULT_TASK_NAME)

    p_s_inst = sched_sub.add_parser("install", help="Install background auto-sync scheduler on this OS")
    p_s_inst.add_argument("--interval", type=int, default=5, help="Interval in minutes (default: 5)")
    p_s_inst.add_argument("--branch", default="main")
    p_s_inst.add_argument("--task-name", default=DEFAULT_TASK_NAME)
    p_s_inst.add_argument("--dry-run", action="store_true")

    p_s_uninst = sched_sub.add_parser("uninstall", help="Remove installed auto-sync scheduler")
    p_s_uninst.add_argument("--task-name", default=DEFAULT_TASK_NAME)

    p_s_stat = sched_sub.add_parser("status", help="Check installed auto-sync scheduler status")
    p_s_stat.add_argument("--task-name", default=DEFAULT_TASK_NAME)

    sub.add_parser("mcp", help="Run zero-dependency MCP stdio server for AI clients")

    p_bridge = sub.add_parser(
        "bridge",
        help="Export MCP configs, Claude Code hooks, Hermes guide, and Agent Skills",
    )
    bridge_sub = p_bridge.add_subparsers(dest="bridge_action", required=True)
    p_b_exp = bridge_sub.add_parser("export", help="Write bridge bundle to vault/.brain/bridge or --out")
    p_b_exp.add_argument("--out", help="Optional output directory (default: <vault>/.brain/bridge)")
    p_b_exp.add_argument("--python", dest="python_exe", help="Optional Python executable path for configs")

    args = parser.parse_args(argv)
    vault = _resolve_vault(args.vault)

    if args.command == "init":
        return cmd_init(vault)

    if args.command == "sync":
        result = sync_vault(vault, device=args.device, branch=args.branch)
        print(json.dumps(result, indent=2))
        return 0 if result["status"] in ("synced", "skipped", "offline", "empty") else 1

    if args.command == "capture":
        content = args.text if args.text is not None else sys.stdin.read()
        if not content.strip():
            print("Error: empty capture content.", file=sys.stderr)
            return 2
        created = write_capture(
            vault,
            kind=args.kind,
            agent=args.agent,
            content=content,
            device=args.device,
            project=args.project,
        )
        print(f"Captured: {created}")
        return 0

    if args.command == "elect-test":
        token = acquire_leader_lease(
            vault, device=args.device, ttl_minutes=args.ttl, max_jitter_sec=args.jitter
        )
        if not token:
            print(json.dumps({"elected": False, "reason": "another leader holds an active lease"}))
            return 0
        try:
            print(json.dumps({"elected": True, "lease": token.__dict__}, indent=2))
        finally:
            released = release_leader_lease(vault, token)
            print(json.dumps({"released": released}))
        return 0

    if args.command == "schedule":
        if args.schedule_action == "preview":
            artifacts = build_schedule_artifacts(
                vault,
                interval_minutes=args.interval,
                device=args.device,
                branch=args.branch,
                target_platform=args.platform,
                task_name=args.task_name,
            )
            for fname, body in artifacts.files.items():
                print(f"=== {fname} ===")
                print(body.rstrip())
                print()
            for note in artifacts.notes:
                print(f"NOTE: {note}")
            return 0

        if args.schedule_action == "install":
            res = install_schedule(
                vault,
                interval_minutes=args.interval,
                device=args.device,
                branch=args.branch,
                task_name=args.task_name,
                dry_run=args.dry_run,
            )
            print(json.dumps(res, indent=2))
            return 0 if res["status"] in ("installed", "dry_run", "written_manual_enable") else 1

        if args.schedule_action == "uninstall":
            res = uninstall_schedule(task_name=args.task_name)
            print(json.dumps(res, indent=2))
            return 0

        if args.schedule_action == "status":
            res = schedule_status(task_name=args.task_name)
            print(json.dumps(res, indent=2))
            return 0

    if args.command == "mcp":
        server = BrainvesterMCPServer(vault, device=args.device)
        return server.serve_stdio()

    if args.command == "bridge":
        if args.bridge_action == "export":
            out_dir = Path(args.out).expanduser().resolve() if args.out else None
            written = export_bridge_bundle(
                vault,
                out_dir=out_dir,
                device=args.device,
                python_exe=args.python_exe,
            )
            print(json.dumps(written, indent=2))
            return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
