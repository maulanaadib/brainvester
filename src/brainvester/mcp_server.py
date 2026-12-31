from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .capture import write_capture
from .sync_vault import sync_vault

PROTOCOL_VERSION = "2024-11-05"


def _safe_resolve_inside(vault: Path, rel_path: str) -> Path:
    root = vault.resolve()
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path escapes vault root: {rel_path}") from exc
    return target


def tool_brain_recall(
    vault: Path,
    *,
    max_events: int = 10,
    include_index: bool = False,
) -> dict[str, Any]:
    parts: list[str] = []

    critical = vault / "CRITICAL_FACTS.md"
    if critical.is_file():
        parts.append("## CRITICAL_FACTS.md\n" + critical.read_text(encoding="utf-8", errors="replace").strip())
    else:
        parts.append("## CRITICAL_FACTS.md\n(not found)")

    events_dir = vault / "crew" / "events"
    event_files = sorted(
        (p for p in events_dir.glob("*.md") if p.is_file()),
        key=lambda p: p.name,
        reverse=True,
    )[: max(0, min(max_events, 50))]

    if event_files:
        ev_blocks: list[str] = []
        for ev in reversed(event_files):
            body = ev.read_text(encoding="utf-8", errors="replace").strip()
            ev_blocks.append(f"### {ev.name}\n{body}")
        parts.append("## Recent crew/events\n" + "\n\n".join(ev_blocks))
    else:
        parts.append("## Recent crew/events\n(no events yet)")

    if include_index:
        idx = vault / "index.md"
        if idx.is_file():
            parts.append("## index.md\n" + idx.read_text(encoding="utf-8", errors="replace").strip())

    return {
        "events_count": len(event_files),
        "text": "\n\n---\n\n".join(parts),
    }


def tool_brain_search(
    vault: Path,
    *,
    query: str,
    scope: str = "wiki",
    limit: int = 10,
) -> list[dict[str, Any]]:
    terms = [t.lower() for t in re.findall(r"[A-Za-z0-9_\-]{2,}", query)]
    if not terms:
        return []

    if scope == "wiki":
        roots = [vault / "wiki", vault / "index.md"]
    elif scope == "events":
        roots = [vault / "crew" / "events"]
    elif scope == "raw":
        roots = [vault / "raw"]
    else:
        roots = [vault / "wiki", vault / "crew" / "events", vault / "raw", vault / "index.md"]

    candidates: list[Path] = []
    for r in roots:
        if r.is_file():
            candidates.append(r)
        elif r.is_dir():
            candidates.extend(p for p in r.rglob("*.md") if p.is_file())

    scored: list[tuple[int, Path, str]] = []
    for path in candidates:
        rel = path.relative_to(vault).as_posix()
        if rel.startswith(".brain/"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        low_text = text.lower()
        low_name = rel.lower()
        score = 0
        for term in terms:
            if term in low_name:
                score += 5
            count = low_text.count(term)
            if count:
                score += min(count, 10)
        if score > 0:
            snippet = _extract_snippet(text, terms)
            scored.append((score, path, snippet))

    scored.sort(key=lambda item: (-item[0], item[1].as_posix()))
    results: list[dict[str, Any]] = []
    for score, path, snippet in scored[: max(1, min(limit, 30))]:
        results.append(
            {
                "path": path.relative_to(vault).as_posix(),
                "score": score,
                "snippet": snippet,
            }
        )
    return results


def _extract_snippet(text: str, terms: list[str], max_chars: int = 360) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for idx, line in enumerate(lines):
        low = line.lower()
        if any(t in low for t in terms):
            window = " ".join(lines[max(0, idx - 1) : idx + 3])
            return window[:max_chars]
    return " ".join(lines[:4])[:max_chars]


TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "brain_recall",
        "description": (
            "Load low-token session startup context from the Second Brain vault: "
            "CRITICAL_FACTS.md plus the latest crew/events handoff notes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_events": {
                    "type": "integer",
                    "default": 10,
                    "description": "Number of latest crew/events notes to include (max 50).",
                },
                "include_index": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also include wiki index.md catalog.",
                },
            },
        },
    },
    {
        "name": "brain_capture",
        "description": (
            "Atomically append a unique Markdown note to crew/events (3-5 line cross-agent handoff) "
            "or raw/inbox (session decisions, fixes, and raw notes). Never edits wiki/ directly."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["agent", "text"],
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["event", "inbox"],
                    "default": "event",
                },
                "agent": {
                    "type": "string",
                    "description": "Calling agent name (e.g. claudecode, opencode, hermes, orca, t3code).",
                },
                "project": {
                    "type": "string",
                    "description": "Optional project slug.",
                },
                "text": {
                    "type": "string",
                    "description": "Markdown content to capture.",
                },
            },
        },
    },
    {
        "name": "brain_search",
        "description": "Search notes in the local Second Brain vault (wiki, events, raw, or all).",
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "description": "Search keywords."},
                "scope": {
                    "type": "string",
                    "enum": ["wiki", "events", "raw", "all"],
                    "default": "wiki",
                },
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "brain_read_note",
        "description": "Read a specific Markdown note inside the Second Brain vault by relative path.",
        "inputSchema": {
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Vault-relative path (e.g. wiki/projects/mabaryo.md or index.md).",
                },
                "max_chars": {"type": "integer", "default": 12000},
            },
        },
    },
    {
        "name": "brain_sync",
        "description": "Trigger one mutex-guarded atomic Git sync cycle (secret guard -> commit -> pull --rebase -> push).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "branch": {"type": "string", "default": "main"},
            },
        },
    },
]


class BrainvesterMCPServer:
    def __init__(self, vault: Path, *, device: str | None = None) -> None:
        self.vault = vault.expanduser().resolve()
        self.device = device

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications have no id and expect no reply
        if method == "notifications/initialized" or (req_id is None and str(method).startswith("notifications/")):
            return None

        if method == "initialize":
            return self._ok(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "brainvester", "version": __version__},
                },
            )

        if method == "ping":
            return self._ok(req_id, {})

        if method == "tools/list":
            return self._ok(req_id, {"tools": TOOLS_SCHEMA})

        if method == "tools/call":
            return self._handle_tool_call(req_id, params)

        return self._err(req_id, -32601, f"Method not found: {method}")

    def _handle_tool_call(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "brain_recall":
                res = tool_brain_recall(
                    self.vault,
                    max_events=int(args.get("max_events", 10)),
                    include_index=bool(args.get("include_index", False)),
                )
                return self._tool_text(req_id, res["text"])

            if name == "brain_capture":
                agent = str(args.get("agent", "")).strip()
                text = str(args.get("text", "")).strip()
                if not agent or not text:
                    return self._tool_text(req_id, "Error: 'agent' and 'text' are required.", is_error=True)
                created = write_capture(
                    self.vault,
                    kind=str(args.get("kind", "event")),
                    agent=agent,
                    content=text,
                    device=self.device,
                    project=args.get("project"),
                )
                rel = created.relative_to(self.vault).as_posix()
                return self._tool_text(req_id, json.dumps({"captured": rel}, indent=2))

            if name == "brain_search":
                query = str(args.get("query", "")).strip()
                hits = tool_brain_search(
                    self.vault,
                    query=query,
                    scope=str(args.get("scope", "wiki")),
                    limit=int(args.get("limit", 10)),
                )
                return self._tool_text(req_id, json.dumps({"query": query, "results": hits}, indent=2))

            if name == "brain_read_note":
                rel_path = str(args.get("path", "")).strip()
                max_chars = int(args.get("max_chars", 12000))
                target = _safe_resolve_inside(self.vault, rel_path)
                if not target.is_file():
                    return self._tool_text(req_id, f"Note not found: {rel_path}", is_error=True)
                content = target.read_text(encoding="utf-8", errors="replace")[:max_chars]
                return self._tool_text(req_id, content)

            if name == "brain_sync":
                res = sync_vault(
                    self.vault,
                    device=self.device,
                    branch=str(args.get("branch", "main")),
                )
                return self._tool_text(req_id, json.dumps(res, indent=2))

            return self._tool_text(req_id, f"Unknown tool: {name}", is_error=True)
        except Exception as exc:
            return self._tool_text(req_id, f"Tool error: {exc}", is_error=True)

    @staticmethod
    def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    @staticmethod
    def _tool_text(req_id: Any, text: str, *, is_error: bool = False) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "isError": is_error,
            },
        }

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                resp = self._err(None, -32700, f"Parse error: {exc}")
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()
                continue
            resp = self.handle_request(req)
            if resp is not None:
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()
        return 0
