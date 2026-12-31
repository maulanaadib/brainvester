from __future__ import annotations

import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .git_utils import run_git

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI/Anthropic Key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("GitHub Token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private Key Block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("Bearer Token", re.compile(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]{24,}={0,2}")),
]


def _changed_files(vault: Path) -> list[Path]:
    res = run_git(vault, ["status", "--porcelain", "-z", "-uall"])
    if not res.ok or not res.stdout:
        return []

    tokens = res.stdout.split("\0")
    files: list[Path] = []
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        rel_path = entry[3:]
        if status[0] in ("R", "C") and i < len(tokens):
            rel_path = tokens[i]
            i += 1
        if "D" in status:
            continue
        full = vault / Path(rel_path)
        if full.is_file():
            files.append(full)
    return files


def scan_and_quarantine(vault: Path) -> list[tuple[str, str]]:
    """Scan changed/untracked files and quarantine matches to .brain/local/quarantine/."""
    quarantined: list[tuple[str, str]] = []
    quarantine_dir = vault / ".brain" / "local" / "quarantine"
    alerts_log = vault / ".brain" / "local" / "alerts.log"

    for path in _changed_files(vault):
        rel = path.relative_to(vault).as_posix()
        if rel.startswith(".brain/local/"):
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        matched_rule: str | None = None
        for rule_name, pattern in SECRET_PATTERNS:
            if pattern.search(content):
                matched_rule = rule_name
                break

        if matched_rule:
            quarantine_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            dest = quarantine_dir / f"{ts}_{path.name}"
            shutil.move(str(path), str(dest))
            alerts_log.parent.mkdir(parents=True, exist_ok=True)
            with alerts_log.open("a", encoding="utf-8") as f:
                f.write(f"[{ts}] QUARANTINED {rel} -> {dest.name} (rule: {matched_rule})\n")
            quarantined.append((rel, matched_rule))

    return quarantined
