from __future__ import annotations

import json
import os
import random
import socket
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .git_utils import run_git
from .secret_guard import scan_and_quarantine


@contextmanager
def local_mutex(lock_file: Path, stale_seconds: int = 600):
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    acquired = False
    for _ in range(2):
        try:
            fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            payload = json.dumps({"pid": os.getpid(), "ts": time.time()})
            os.write(fd, payload.encode("utf-8"))
            os.close(fd)
            acquired = True
            break
        except FileExistsError:
            try:
                age = time.time() - lock_file.stat().st_mtime
                if age > stale_seconds:
                    lock_file.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            break
    try:
        yield acquired
    finally:
        if acquired:
            lock_file.unlink(missing_ok=True)


def _append_alert(vault: Path, message: str) -> None:
    alerts_log = vault / ".brain" / "local" / "alerts.log"
    alerts_log.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with alerts_log.open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {message}\n")


def _conflict_fallback(vault: Path, device: str, branch: str) -> str:
    run_git(vault, ["rebase", "--abort"])
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    rescue_branch = f"conflict/{device}-{ts}"
    run_git(vault, ["branch", rescue_branch])
    run_git(vault, ["push", "origin", rescue_branch])
    run_git(vault, ["reset", "--hard", f"origin/{branch}"])
    _append_alert(
        vault,
        f"REBASE CONFLICT: local commits saved to branch '{rescue_branch}', {branch} reset to origin/{branch}.",
    )
    return rescue_branch


def sync_vault(
    vault: Path,
    *,
    device: str | None = None,
    branch: str = "main",
    max_retries: int = 3,
) -> dict[str, object]:
    device_name = (device or socket.gethostname()).lower().replace(" ", "-")
    lock_file = vault / ".brain" / "local" / "sync.lock"

    with local_mutex(lock_file) as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "sync already running"}

        # 1. Secret Guard before staging
        quarantined = scan_and_quarantine(vault)

        # 2. Local commit (only when changes exist)
        status_res = run_git(vault, ["status", "--porcelain"])
        committed = False
        if status_res.ok and status_res.stdout.strip():
            run_git(vault, ["add", "-A"])
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            commit_res = run_git(vault, ["commit", "-m", f"sync({device_name}): {ts}"])
            committed = commit_res.ok

        # Ensure repository has at least one commit
        head_check = run_git(vault, ["rev-parse", "--verify", "HEAD"])
        if not head_check.ok:
            return {
                "status": "empty",
                "committed": committed,
                "quarantined": quarantined,
                "reason": "no commits yet",
            }

        # 3. Fetch, Pull --rebase, and Push with retry loop
        for attempt in range(1, max_retries + 1):
            fetch_res = run_git(vault, ["fetch", "origin", branch])
            if not fetch_res.ok:
                # Handle brand-new empty remote where branch does not exist yet
                if "couldn't find remote ref" in fetch_res.stderr.lower():
                    first_push = run_git(vault, ["push", "-u", "origin", branch])
                    if first_push.ok:
                        return {
                            "status": "synced",
                            "committed": committed,
                            "pulled": False,
                            "pushed": True,
                            "quarantined": quarantined,
                        }
                return {
                    "status": "offline",
                    "committed": committed,
                    "quarantined": quarantined,
                    "detail": fetch_res.stderr.strip(),
                }

            head_before = run_git(vault, ["rev-parse", "HEAD"]).stdout.strip()
            pull_res = run_git(vault, ["pull", "--rebase", "origin", branch])
            if not pull_res.ok:
                rescue = _conflict_fallback(vault, device_name, branch)
                return {
                    "status": "conflict_rescued",
                    "rescue_branch": rescue,
                    "quarantined": quarantined,
                }

            head_after = run_git(vault, ["rev-parse", "HEAD"]).stdout.strip()

            ahead = run_git(
                vault, ["rev-list", "--count", f"origin/{branch}..HEAD"]
            ).stdout.strip()
            if ahead == "0" or not ahead:
                return {
                    "status": "synced",
                    "committed": committed,
                    "pulled": head_before != head_after,
                    "pushed": False,
                    "quarantined": quarantined,
                }

            push_res = run_git(vault, ["push", "origin", branch])
            if push_res.ok:
                return {
                    "status": "synced",
                    "committed": committed,
                    "pulled": head_before != head_after,
                    "pushed": True,
                    "quarantined": quarantined,
                }

            if attempt < max_retries:
                time.sleep(random.uniform(1.5, 3.5))

        return {
            "status": "push_failed",
            "committed": committed,
            "quarantined": quarantined,
        }
