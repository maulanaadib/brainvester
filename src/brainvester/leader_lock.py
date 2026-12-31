from __future__ import annotations

import json
import random
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .git_utils import run_git

LOCK_BRANCH = "lock/leader"
REMOTE_LOCK_REF = f"refs/remotes/origin/{LOCK_BRANCH}"
REMOTE_HEAD_REF = f"refs/heads/{LOCK_BRANCH}"


@dataclass
class LeaseToken:
    holder_device: str
    lease_id: str
    commit_sha: str
    expires_at: str


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _read_remote_lease(vault: Path) -> tuple[str | None, dict | None]:
    fetch = run_git(vault, ["fetch", "origin", f"+{REMOTE_HEAD_REF}:{REMOTE_LOCK_REF}"])
    if not fetch.ok:
        # Remove stale remote tracking ref if lock branch was deleted on remote
        run_git(vault, ["update-ref", "-d", REMOTE_LOCK_REF])
        return None, None
    rev = run_git(vault, ["rev-parse", "--verify", REMOTE_LOCK_REF])
    if not rev.ok:
        return None, None
    old_sha = rev.stdout.strip()
    show = run_git(vault, ["show", f"{old_sha}:lease.json"])
    if not show.ok:
        return old_sha, None
    try:
        return old_sha, json.loads(show.stdout)
    except json.JSONDecodeError:
        return old_sha, None


def acquire_leader_lease(
    vault: Path,
    *,
    device: str | None = None,
    ttl_minutes: int = 20,
    max_jitter_sec: float = 10.0,
) -> LeaseToken | None:
    """Atomically acquire the single-writer compiler leader lease via GitHub CAS."""
    now = datetime.now(timezone.utc)
    old_sha, existing = _read_remote_lease(vault)

    if existing and "expires_at" in existing:
        try:
            if now < _parse_iso(existing["expires_at"]):
                return None
        except ValueError:
            pass

    if max_jitter_sec > 0:
        time.sleep(random.uniform(0.5, max_jitter_sec))

    now = datetime.now(timezone.utc)
    old_sha, existing = _read_remote_lease(vault)
    if existing and "expires_at" in existing:
        try:
            if now < _parse_iso(existing["expires_at"]):
                return None
        except ValueError:
            pass

    device_name = (device or socket.gethostname()).lower().replace(" ", "-")
    lease_id = f"{now.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    expires_at = (now + timedelta(minutes=ttl_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = json.dumps(
        {
            "holder_device": device_name,
            "lease_id": lease_id,
            "acquired_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": expires_at,
        },
        indent=2,
    )

    blob = run_git(vault, ["hash-object", "-w", "--stdin"], input_text=payload + "\n")
    if not blob.ok:
        return None
    tree_line = f"100644 blob {blob.stdout.strip()}\tlease.json\n"
    tree = run_git(vault, ["mktree"], input_text=tree_line)
    if not tree.ok:
        return None

    commit_args = ["commit-tree", tree.stdout.strip(), "-m", f"lease({device_name}): {lease_id}"]
    if old_sha:
        commit_args.extend(["-p", old_sha])
    commit = run_git(vault, commit_args)
    if not commit.ok:
        return None
    commit_sha = commit.stdout.strip()

    if old_sha:
        push = run_git(
            vault,
            [
                "push",
                f"--force-with-lease={REMOTE_HEAD_REF}:{old_sha}",
                "origin",
                f"{commit_sha}:{REMOTE_HEAD_REF}",
            ],
        )
    else:
        push = run_git(vault, ["push", "origin", f"{commit_sha}:{REMOTE_HEAD_REF}"])

    if not push.ok:
        return None

    return LeaseToken(
        holder_device=device_name,
        lease_id=lease_id,
        commit_sha=commit_sha,
        expires_at=expires_at,
    )


def release_leader_lease(vault: Path, token: LeaseToken) -> bool:
    """Release lock ONLY if remote lock still matches our commit_sha."""
    res = run_git(
        vault,
        [
            "push",
            f"--force-with-lease={REMOTE_HEAD_REF}:{token.commit_sha}",
            "origin",
            f":{REMOTE_HEAD_REF}",
        ],
    )
    if res.ok:
        run_git(vault, ["update-ref", "-d", REMOTE_LOCK_REF])
    return res.ok
