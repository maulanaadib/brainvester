from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape


DEFAULT_TASK_NAME = "BrainvesterSync"


@dataclass
class ScheduleArtifacts:
    platform_name: str
    task_name: str
    files: dict[str, str]
    notes: list[str]


def _resolve_python_executable(prefer_windowless: bool = True) -> str:
    exe = Path(sys.executable)
    if prefer_windowless and os.name == "nt":
        pythonw = exe.with_name("pythonw.exe")
        if pythonw.exists():
            return str(pythonw)
    return str(exe)


def _build_sync_args(vault: Path, device: str | None, branch: str) -> list[str]:
    args = ["-m", "brainvester", "--vault", str(vault)]
    if device:
        args.extend(["--device", device])
    args.extend(["sync", "--branch", branch])
    return args


def _quote_windows_args(args: list[str]) -> str:
    quoted: list[str] = []
    for arg in args:
        if any(ch in arg for ch in (' ', '\t', '"')):
            quoted.append('"' + arg.replace('"', '\\"') + '"')
        else:
            quoted.append(arg)
    return " ".join(quoted)


def _quote_posix_args(args: list[str]) -> str:
    import shlex

    return " ".join(shlex.quote(a) for a in args)


def render_windows_task_xml(
    vault: Path,
    *,
    interval_minutes: int = 5,
    device: str | None = None,
    branch: str = "main",
    python_exe: str | None = None,
) -> str:
    if interval_minutes < 1:
        raise ValueError("interval_minutes must be >= 1")

    exe = python_exe or _resolve_python_executable(prefer_windowless=True)
    args_str = _quote_windows_args(_build_sync_args(vault, device, branch))
    start_boundary = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    wake_query = (
        "<QueryList>"
        '<Query Id="0" Path="System">'
        '<Select Path="System">'
        "*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1]]"
        "</Select>"
        "</Query>"
        "</QueryList>"
    )

    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Brainvester automatic multi-agent Obsidian vault sync (every {interval_minutes}m + logon + wake).</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT{interval_minutes}M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>{xml_escape(start_boundary)}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
    <LogonTrigger>
      <Delay>PT15S</Delay>
      <Enabled>true</Enabled>
    </LogonTrigger>
    <EventTrigger>
      <Delay>PT15S</Delay>
      <Enabled>true</Enabled>
      <Subscription>{xml_escape(wake_query)}</Subscription>
    </EventTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{xml_escape(exe)}</Command>
      <Arguments>{xml_escape(args_str)}</Arguments>
      <WorkingDirectory>{xml_escape(str(vault))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def render_linux_systemd_units(
    vault: Path,
    *,
    interval_minutes: int = 5,
    device: str | None = None,
    branch: str = "main",
    python_exe: str | None = None,
) -> tuple[str, str, str]:
    if interval_minutes < 1:
        raise ValueError("interval_minutes must be >= 1")

    exe = python_exe or _resolve_python_executable(prefer_windowless=False)
    args_str = _quote_posix_args(_build_sync_args(vault, device, branch))
    exec_cmd = f"{exe} {args_str}"

    service = f"""[Unit]
Description=Brainvester Obsidian Second Brain Sync
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory={vault}
ExecStart={exec_cmd}
"""

    timer = f"""[Unit]
Description=Run Brainvester Sync every {interval_minutes} minutes and after boot/wake

[Timer]
OnBootSec=30s
OnUnitActiveSec={interval_minutes}min
Persistent=true
AccuracySec=15s

[Install]
WantedBy=timers.target
"""

    cron = (
        f"@reboot sleep 20 && {exec_cmd} >/dev/null 2>&1\n"
        f"*/{interval_minutes} * * * * {exec_cmd} >/dev/null 2>&1\n"
    )
    return service, timer, cron


def build_schedule_artifacts(
    vault: Path,
    *,
    interval_minutes: int = 5,
    device: str | None = None,
    branch: str = "main",
    target_platform: str = "auto",
    task_name: str = DEFAULT_TASK_NAME,
    python_exe: str | None = None,
) -> ScheduleArtifacts:
    resolved = target_platform.lower()
    if resolved == "auto":
        resolved = "windows" if platform.system().lower() == "windows" else "linux"

    if resolved == "windows":
        xml = render_windows_task_xml(
            vault,
            interval_minutes=interval_minutes,
            device=device,
            branch=branch,
            python_exe=python_exe,
        )
        return ScheduleArtifacts(
            platform_name="windows",
            task_name=task_name,
            files={f"{task_name}.xml": xml},
            notes=[
                f"Triggers: every {interval_minutes} min + OnLogon (15s delay) + OnWake (Power-Troubleshooter EventID 1, 15s delay).",
                "Battery-friendly: runs on battery and catches up missed runs automatically (StartWhenAvailable=true).",
            ],
        )

    service, timer, cron = render_linux_systemd_units(
        vault,
        interval_minutes=interval_minutes,
        device=device,
        branch=branch,
        python_exe=python_exe,
    )
    unit_base = task_name.lower().replace(" ", "-")
    return ScheduleArtifacts(
        platform_name="linux",
        task_name=unit_base,
        files={
            f"{unit_base}.service": service,
            f"{unit_base}.timer": timer,
            f"{unit_base}.cron": cron,
        },
        notes=[
            "Install systemd user units under ~/.config/systemd/user/ and enable with: systemctl --user enable --now <unit>.timer",
            "Or paste the .cron snippet into `crontab -e` for headless servers without systemd user sessions.",
        ],
    )


def install_schedule(
    vault: Path,
    *,
    interval_minutes: int = 5,
    device: str | None = None,
    branch: str = "main",
    task_name: str = DEFAULT_TASK_NAME,
    dry_run: bool = False,
) -> dict[str, object]:
    artifacts = build_schedule_artifacts(
        vault,
        interval_minutes=interval_minutes,
        device=device,
        branch=branch,
        target_platform="auto",
        task_name=task_name,
    )

    if dry_run:
        return {
            "status": "dry_run",
            "platform": artifacts.platform_name,
            "task_name": artifacts.task_name,
            "files": list(artifacts.files.keys()),
            "notes": artifacts.notes,
        }

    if artifacts.platform_name == "windows":
        xml_content = next(iter(artifacts.files.values()))
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".xml", encoding="utf-16", delete=False
        ) as tmp:
            tmp.write(xml_content)
            tmp_path = Path(tmp.name)
        try:
            proc = subprocess.run(
                ["schtasks", "/Create", "/TN", task_name, "/XML", str(tmp_path), "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            return {
                "status": "installed" if proc.returncode == 0 else "error",
                "platform": "windows",
                "task_name": task_name,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
                "notes": artifacts.notes,
            }
        finally:
            tmp_path.unlink(missing_ok=True)

    # Linux: install systemd user units if systemctl is available
    systemd_dir = Path.home() / ".config" / "systemd" / "user"
    systemd_dir.mkdir(parents=True, exist_ok=True)
    unit_base = artifacts.task_name
    (systemd_dir / f"{unit_base}.service").write_text(
        artifacts.files[f"{unit_base}.service"], encoding="utf-8"
    )
    (systemd_dir / f"{unit_base}.timer").write_text(
        artifacts.files[f"{unit_base}.timer"], encoding="utf-8"
    )

    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
        en = subprocess.run(
            ["systemctl", "--user", "enable", "--now", f"{unit_base}.timer"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return {
            "status": "installed" if en.returncode == 0 else "written_manual_enable",
            "platform": "linux",
            "task_name": f"{unit_base}.timer",
            "unit_dir": str(systemd_dir),
            "stdout": en.stdout.strip(),
            "stderr": en.stderr.strip(),
        }

    return {
        "status": "written_manual_enable",
        "platform": "linux",
        "task_name": unit_base,
        "unit_dir": str(systemd_dir),
        "notes": artifacts.notes,
    }


def uninstall_schedule(*, task_name: str = DEFAULT_TASK_NAME) -> dict[str, object]:
    if platform.system().lower() == "windows":
        proc = subprocess.run(
            ["schtasks", "/Delete", "/TN", task_name, "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return {
            "status": "uninstalled" if proc.returncode == 0 else "not_found",
            "platform": "windows",
            "task_name": task_name,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }

    unit_base = task_name.lower().replace(" ", "-")
    systemd_dir = Path.home() / ".config" / "systemd" / "user"
    if shutil.which("systemctl"):
        subprocess.run(
            ["systemctl", "--user", "disable", "--now", f"{unit_base}.timer"],
            capture_output=True,
        )
    for suffix in (".service", ".timer"):
        (systemd_dir / f"{unit_base}{suffix}").unlink(missing_ok=True)
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    return {"status": "uninstalled", "platform": "linux", "task_name": unit_base}


def schedule_status(*, task_name: str = DEFAULT_TASK_NAME) -> dict[str, object]:
    if platform.system().lower() == "windows":
        proc = subprocess.run(
            ["schtasks", "/Query", "/TN", task_name, "/FO", "LIST", "/V"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return {
            "installed": proc.returncode == 0,
            "platform": "windows",
            "task_name": task_name,
            "detail": (proc.stdout if proc.returncode == 0 else proc.stderr).strip(),
        }

    unit_base = task_name.lower().replace(" ", "-")
    if shutil.which("systemctl"):
        proc = subprocess.run(
            ["systemctl", "--user", "status", f"{unit_base}.timer", "--no-pager"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return {
            "installed": proc.returncode == 0,
            "platform": "linux",
            "task_name": f"{unit_base}.timer",
            "detail": (proc.stdout or proc.stderr).strip(),
        }
    return {"installed": False, "platform": "linux", "task_name": unit_base, "detail": "systemctl not found"}
