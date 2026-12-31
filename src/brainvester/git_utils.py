from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CmdResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def run_git(
    vault: Path,
    args: list[str],
    *,
    input_text: str | None = None,
    timeout: int = 60,
) -> CmdResult:
    raw_input = input_text.encode("utf-8") if input_text is not None else None
    proc = subprocess.run(
        ["git", *args],
        cwd=str(vault),
        input=raw_input,
        capture_output=True,
        timeout=timeout,
    )
    return CmdResult(
        proc.returncode,
        proc.stdout.decode("utf-8", errors="replace"),
        proc.stderr.decode("utf-8", errors="replace"),
    )
