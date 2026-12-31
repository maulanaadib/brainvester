from __future__ import annotations

import os
import socket
import uuid
from datetime import datetime, timezone
from pathlib import Path


def write_capture(
    vault: Path,
    *,
    kind: str,
    agent: str,
    content: str,
    device: str | None = None,
    project: str | None = None,
) -> Path:
    now = datetime.now(timezone.utc)
    device_name = (device or socket.gethostname()).lower().replace(" ", "-")
    agent_name = agent.lower().replace(" ", "-")
    short_id = uuid.uuid4().hex[:6]

    if kind == "event":
        target_dir = vault / "crew" / "events"
        filename = f"{now.strftime('%Y-%m-%d_%H%M%S')}_{device_name}_{agent_name}_{short_id}.md"
    else:
        target_dir = vault / "raw" / "inbox" / now.strftime("%Y-%m-%d")
        filename = f"{now.strftime('%H%M%S')}_{device_name}_{agent_name}_{short_id}.md"

    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / filename
    tmp_path = target_dir / f".{filename}.tmp"

    header = [
        "---",
        f"created: {now.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"device: {device_name}",
        f"agent: {agent_name}",
        f"kind: {kind}",
    ]
    if project:
        header.append(f"project: {project}")
    header.append("---\n")

    tmp_path.write_text("\n".join(header) + "\n" + content.strip() + "\n", encoding="utf-8")
    os.replace(tmp_path, final_path)
    return final_path
