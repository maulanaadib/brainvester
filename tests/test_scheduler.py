from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from brainvester.scheduler import (
    build_schedule_artifacts,
    render_linux_systemd_units,
    render_windows_task_xml,
)


class TestBrainvesterScheduler(unittest.TestCase):
    def test_windows_task_xml_valid_and_has_three_triggers(self) -> None:
        vault = Path(r"E:\Vaults\My Second Brain")
        xml_text = render_windows_task_xml(
            vault,
            interval_minutes=5,
            device="laptop-win",
            branch="main",
            python_exe=r"C:\Python312\pythonw.exe",
        )
        root = ET.fromstring(xml_text)
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}

        self.assertIsNotNone(root.find(".//t:TimeTrigger", ns))
        self.assertIsNotNone(root.find(".//t:LogonTrigger", ns))
        self.assertIsNotNone(root.find(".//t:EventTrigger", ns))

        interval = root.find(".//t:TimeTrigger/t:Repetition/t:Interval", ns)
        self.assertIsNotNone(interval)
        self.assertEqual(interval.text, "PT5M")

        subscription = root.find(".//t:EventTrigger/t:Subscription", ns)
        self.assertIsNotNone(subscription)
        self.assertIn("Microsoft-Windows-Power-Troubleshooter", subscription.text or "")
        self.assertIn("EventID=1", subscription.text or "")

        cmd = root.find(".//t:Actions/t:Exec/t:Command", ns)
        args = root.find(".//t:Actions/t:Exec/t:Arguments", ns)
        self.assertEqual(cmd.text, r"C:\Python312\pythonw.exe")
        self.assertIn('-m brainvester --vault "E:\\Vaults\\My Second Brain"', args.text or "")
        self.assertIn("--device laptop-win", args.text or "")

    def test_linux_systemd_and_cron_generation(self) -> None:
        vault = Path("/home/adib/second-brain")
        service, timer, cron = render_linux_systemd_units(
            vault,
            interval_minutes=5,
            device="server-linux",
            branch="main",
            python_exe="/usr/bin/python3",
        )
        self.assertIn("ExecStart=/usr/bin/python3 -m brainvester --vault", service)
        self.assertIn("OnUnitActiveSec=5min", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("*/5 * * * *", cron)
        self.assertIn("@reboot", cron)

    def test_build_artifacts_switches_platform(self) -> None:
        vault = Path("/tmp/vault")
        win = build_schedule_artifacts(vault, target_platform="windows")
        self.assertEqual(win.platform_name, "windows")
        self.assertIn("BrainvesterSync.xml", win.files)

        lin = build_schedule_artifacts(vault, target_platform="linux")
        self.assertEqual(lin.platform_name, "linux")
        self.assertIn("brainvestersync.service", lin.files)
        self.assertIn("brainvestersync.timer", lin.files)
        self.assertIn("brainvestersync.cron", lin.files)

    def test_invalid_interval_raises(self) -> None:
        with self.assertRaises(ValueError):
            render_windows_task_xml(Path("."), interval_minutes=0)


if __name__ == "__main__":
    unittest.main()
