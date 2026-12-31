from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from brainvester.capture import write_capture
from brainvester.cli import cmd_init
from brainvester.git_utils import run_git
from brainvester.leader_lock import acquire_leader_lease, release_leader_lease
from brainvester.secret_guard import scan_and_quarantine
from brainvester.sync_vault import sync_vault


def _configure_git_user(repo: Path) -> None:
    run_git(repo, ["config", "user.name", "Brainvester Test"])
    run_git(repo, ["config", "user.email", "test@brainvester.local"])


class TestBrainvesterCore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.remote = self.root / "remote.git"
        self.remote.mkdir()
        run_git(self.remote, ["init", "--bare", "-b", "main"])

        self.dev_a = self.root / "device-a"
        self.dev_b = self.root / "device-b"
        self.dev_a.mkdir()
        run_git(self.dev_a, ["init", "-b", "main"])
        _configure_git_user(self.dev_a)
        run_git(self.dev_a, ["remote", "add", "origin", str(self.remote)])

        cmd_init(self.dev_a)
        res = sync_vault(self.dev_a, device="laptop-a")
        self.assertEqual(res["status"], "synced")
        self.assertTrue(res["pushed"])

        # Clone into second device
        run_git(self.root, ["clone", str(self.remote), str(self.dev_b)])
        _configure_git_user(self.dev_b)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parallel_append_only_sync_no_conflict(self) -> None:
        p1 = write_capture(
            self.dev_a, kind="event", agent="claudecode", device="laptop-a", content="A worked on API"
        )
        p2 = write_capture(
            self.dev_b, kind="event", agent="opencode", device="laptop-b", content="B fixed UI"
        )
        self.assertTrue(p1.exists())
        self.assertTrue(p2.exists())

        res_a = sync_vault(self.dev_a, device="laptop-a")
        res_b = sync_vault(self.dev_b, device="laptop-b")
        res_a2 = sync_vault(self.dev_a, device="laptop-a")

        self.assertEqual(res_a["status"], "synced")
        self.assertEqual(res_b["status"], "synced")
        self.assertEqual(res_a2["status"], "synced")

        events_a = list((self.dev_a / "crew" / "events").glob("*.md"))
        events_b = list((self.dev_b / "crew" / "events").glob("*.md"))
        self.assertEqual(len(events_a), 2)
        self.assertEqual(len(events_b), 2)

    def test_secret_guard_quarantines_before_commit(self) -> None:
        leak = self.dev_a / "raw" / "inbox" / "leak.md"
        leak.parent.mkdir(parents=True, exist_ok=True)
        leak.write_text("token: ghp_1234567890abcdefghijklmnopQRSTUV\n", encoding="utf-8")

        quarantined = scan_and_quarantine(self.dev_a)
        self.assertEqual(len(quarantined), 1)
        self.assertFalse(leak.exists())
        q_files = list((self.dev_a / ".brain" / "local" / "quarantine").glob("*leak.md"))
        self.assertEqual(len(q_files), 1)

    def test_conflict_fallback_rescues_branch(self) -> None:
        note_a = self.dev_a / "wiki" / "projects" / "demo.md"
        note_b = self.dev_b / "wiki" / "projects" / "demo.md"
        note_a.write_text("# Demo\n\nLine from A\n", encoding="utf-8")
        self.assertEqual(sync_vault(self.dev_a, device="laptop-a")["status"], "synced")

        note_b.write_text("# Demo\n\nConflicting line from B\n", encoding="utf-8")
        res_b = sync_vault(self.dev_b, device="laptop-b")
        self.assertEqual(res_b["status"], "conflict_rescued")
        self.assertTrue(str(res_b["rescue_branch"]).startswith("conflict/laptop-b-"))
        self.assertIn("Line from A", note_b.read_text(encoding="utf-8"))

    def test_atomic_leader_election_single_winner(self) -> None:
        tok_a = acquire_leader_lease(self.dev_a, device="laptop-a", ttl_minutes=15, max_jitter_sec=0)
        self.assertIsNotNone(tok_a)

        # Second device must back off while lease is active
        tok_b = acquire_leader_lease(self.dev_b, device="laptop-b", ttl_minutes=15, max_jitter_sec=0)
        self.assertIsNone(tok_b)

        # After release, second device can acquire
        self.assertTrue(release_leader_lease(self.dev_a, tok_a))
        tok_b2 = acquire_leader_lease(self.dev_b, device="laptop-b", ttl_minutes=15, max_jitter_sec=0)
        self.assertIsNotNone(tok_b2)
        self.assertTrue(release_leader_lease(self.dev_b, tok_b2))


if __name__ == "__main__":
    unittest.main()
