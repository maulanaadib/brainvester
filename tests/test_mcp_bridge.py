from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from brainvester.bridge import export_bridge_bundle
from brainvester.cli import cmd_init
from brainvester.mcp_server import BrainvesterMCPServer


class TestBrainvesterMCPAndBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self.vault.mkdir()
        cmd_init(self.vault)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mcp_initialize_list_capture_recall_search_and_read(self) -> None:
        server = BrainvesterMCPServer(self.vault, device="win-test")

        # Initialize
        init_resp = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(init_resp)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "brainvester")

        # Notification returns None
        notif_resp = server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(notif_resp)

        # Tools list
        list_resp = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertEqual(
            tool_names,
            {"brain_recall", "brain_capture", "brain_search", "brain_read_note", "brain_sync"},
        )

        # Capture event
        cap_resp = server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "brain_capture",
                    "arguments": {
                        "kind": "event",
                        "agent": "claudecode",
                        "project": "mabaryo",
                        "text": "Migrated Mabaryo auth middleware to JWT RS256.",
                    },
                },
            }
        )
        self.assertFalse(cap_resp["result"]["isError"])
        cap_payload = json.loads(cap_resp["result"]["content"][0]["text"])
        self.assertTrue(cap_payload["captured"].startswith("crew/events/"))

        # Recall returns CRITICAL_FACTS + captured event
        recall_resp = server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "brain_recall", "arguments": {"max_events": 5, "include_index": True}},
            }
        )
        recall_text = recall_resp["result"]["content"][0]["text"]
        self.assertIn("CRITICAL_FACTS.md", recall_text)
        self.assertIn("JWT RS256", recall_text)
        self.assertIn("index.md", recall_text)

        # Search finds the captured event
        search_resp = server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "brain_search", "arguments": {"query": "RS256", "scope": "events"}},
            }
        )
        hits = json.loads(search_resp["result"]["content"][0]["text"])["results"]
        self.assertEqual(len(hits), 1)
        self.assertIn("RS256", hits[0]["snippet"])

        # Read note inside vault works; path traversal blocked
        read_ok = server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "brain_read_note", "arguments": {"path": "CRITICAL_FACTS.md"}},
            }
        )
        self.assertFalse(read_ok["result"]["isError"])
        self.assertIn("Critical Facts", read_ok["result"]["content"][0]["text"])

        read_escape = server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "brain_read_note", "arguments": {"path": "../../secret.txt"}},
            }
        )
        self.assertTrue(read_escape["result"]["isError"])
        self.assertIn("escapes vault root", read_escape["result"]["content"][0]["text"])

    def test_mcp_serve_stdio_roundtrip(self) -> None:
        server = BrainvesterMCPServer(self.vault)
        in_buf = io.StringIO(
            json.dumps({"jsonrpc": "2.0", "id": 10, "method": "ping"}) + "\n"
            + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            + "{bad json\n"
        )
        out_buf = io.StringIO()
        rc = server.serve_stdio(stdin=in_buf, stdout=out_buf)
        self.assertEqual(rc, 0)
        lines = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["id"], 10)
        self.assertEqual(lines[1]["error"]["code"], -32700)

    def test_bridge_export_creates_all_artifacts(self) -> None:
        out_dir = self.vault / ".brain" / "bridge"
        written = export_bridge_bundle(
            self.vault,
            out_dir=out_dir,
            device="laptop-win",
            python_exe=r"C:\Python312\python.exe",
        )
        self.assertEqual(
            set(written.keys()),
            {"mcp_config", "claude_hooks", "agent_skill", "hermes_guide"},
        )
        for p_str in written.values():
            self.assertTrue(Path(p_str).is_file())

        mcp_json = json.loads(Path(written["mcp_config"]).read_text(encoding="utf-8"))
        self.assertIn("brainvester", mcp_json["mcpServers"])
        self.assertIn("mcp", mcp_json["mcpServers"]["brainvester"]["args"])

        hooks_json = json.loads(Path(written["claude_hooks"]).read_text(encoding="utf-8"))
        self.assertIn("Stop", hooks_json["hooks"])
        self.assertIn("PreCompact", hooks_json["hooks"])

        skill_md = Path(written["agent_skill"]).read_text(encoding="utf-8")
        self.assertIn("brain_recall", skill_md)
        self.assertIn("brain_capture", skill_md)


if __name__ == "__main__":
    unittest.main()
