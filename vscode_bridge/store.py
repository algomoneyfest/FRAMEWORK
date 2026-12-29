"""Read VS Code's local chat store. No writes to VS Code's databases or transcripts."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

GUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
WORKSPACE = re.compile(r"[a-f0-9]{32}")
STATES = {0: "running", 1: "completed", 2: "cancelled", 3: "failed"}


class BridgeError(Exception):
    """No se pudo verificar o completar la operación."""


def utc(ms):
    return (
        datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="seconds")
        if ms
        else None
    )


def read_json(file: Path):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def workspaces(storage: Path):
    for f in sorted(storage.glob("*/workspace.json")):
        key = f.parent.name
        if not WORKSPACE.fullmatch(key) or not (f.parent / "chatSessions").is_dir():
            continue
        try:
            ws = read_json(f)
            uri = urlparse(ws.get("workspace") or ws.get("folder") or "")
            if uri.scheme != "file" or uri.netloc:
                continue
            loc = re.sub(r"^/([a-zA-Z]:/)", r"\1", unquote(uri.path))
            yield {"key": key, "name": Path(loc).name.removesuffix(".code-workspace"), "path": loc}
        except (OSError, ValueError):
            continue


def index_at(root):
    # SQLite is only a title cache. Its lastResponseState can lag the live session.
    db = root / "state.vscdb"
    if db.exists():
        try:
            con = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.5)
            try:
                row = con.execute(
                    "SELECT value FROM ItemTable WHERE key=?", ("chat.ChatSessionStore.index",)
                ).fetchone()
                if row:
                    return json.loads(row[0]).get("entries", {})
            finally:
                con.close()
        except (sqlite3.Error, ValueError):
            pass
    return {}


def catalog(storage, ws):
    root = storage / ws["key"]
    entries = index_at(root)
    for p in (root / "chatSessions").glob("*.jsonl"):
        sid = p.stem
        if not GUID.fullmatch(sid):
            continue
        rec = entries.get(sid, {})
        if rec.get("isEmpty") or rec.get("isExternal"):
            continue
        try:
            stat = p.stat()
            if not stat.st_size:
                continue
            title = rec.get("title")
            if not title:
                with p.open("rb") as f:
                    match = re.search(rb'"customTitle"\s*:\s*("(?:[^"\\]|\\.)*")', f.read(8192))
                if match:
                    title = json.loads(match[1])
            yield dict(
                workspace=ws["name"],
                key=ws["key"],
                id=sid,
                title=(title or "").strip()[:180],
                updated=utc(stat.st_mtime * 1000),
            )
        except (OSError, ValueError):
            continue


def load_session(file: Path):
    """Replay VS Code JSONL full snapshots and replace/splice deltas, never execute them."""
    doc = None
    try:
        before = file.stat()
        with file.open("rb") as stream:
            for line in stream:
                if not line.strip():
                    continue
                entry = json.loads(line)
                kind = entry["kind"]
                if kind == 0:
                    doc = entry["v"]
                    continue
                node = doc
                for key in entry["k"][:-1]:
                    node = node[key]
                k = entry["k"][-1]
                if kind == 1:
                    if "v" not in entry and isinstance(node, dict):
                        node.pop(k, None)
                    else:
                        node[k] = entry.get("v")
                elif kind == 2:
                    arr = node.setdefault(k, []) if isinstance(node, dict) else node[k]
                    i = entry.get("i", len(arr))
                    if not isinstance(arr, list) or not 0 <= i <= len(arr):
                        raise ValueError("índice de delta inválido")
                    arr[i:] = entry.get("v") or []
                else:
                    raise ValueError("tipo de registro desconocido")
        after = file.stat()
        if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
            raise ValueError("el archivo está cambiando")
        if not isinstance(doc, dict) or doc.get("sessionId") != file.stem:
            raise ValueError("sesión distinta")
        return doc
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OSError) as exc:
        raise BridgeError(
            f"No se pudo reconstruir de forma fiable el hilo {file.stem} ({type(exc).__name__})."
        ) from exc


def user_text(req):
    msg = req.get("message")
    return msg if isinstance(msg, str) else (msg or {}).get("text", "")


def reply(req):
    # Whitelist visible Markdown only. Never return reasoning, tool args or hidden blocks.
    parts = req.get("response") or []
    if req.get("hiddenFromTranscript") or (isinstance(parts, list) and not parts):
        return ""
    if isinstance(parts, str):
        return parts
    output = []
    for p in parts:
        if isinstance(p, str):
            output.append(p)
        elif isinstance(p, dict) and p.get("kind") == "inlineReference":
            ref = p.get("inlineReference")
            if isinstance(ref, dict):
                label = ref.get("fsPath") or ref.get("name") or ref.get("path")
                if isinstance(label, str):
                    output.append(chr(96) + label + chr(96))
        elif isinstance(p, dict) and p.get("kind") in (None, "markdownContent"):
            value = p.get("value")
            if isinstance(value, str):
                output.append(value)
    return re.sub(r"(?m)^\x60{3}[ \t]*\n\s*?^\x60{3}[ \t]*$", "", "".join(output)).strip()


def describe(doc, ws, file):
    requests = doc.get("requests") or []
    last = requests[-1] if requests else {}
    model_state = last.get("modelState") or {}
    state = STATES.get(model_state.get("value"), "unknown" if requests else "empty")
    inp = doc.get("inputState") or {}
    pending = len(doc.get("pendingRequests") or [])
    draft = bool((inp.get("inputText") or "").strip() or inp.get("attachments"))
    if state == "running" and (
        last.get("isPendingConfirmation") or model_state.get("isPendingConfirmation")
    ):
        state = "waiting"
    blocked = []
    if state not in ("completed", "cancelled", "failed") or not model_state.get("completedAt"):
        blocked.append("not_idle")
    if draft:
        blocked.append("draft_or_attachments")
    if pending:
        blocked.append("pending")
    if not last.get("requestId") or last.get("shouldBeRemovedOnSend") or doc.get("isImported"):
        blocked.append("not_sendable")
    selected = (inp.get("selectedModel") or {}).get("identifier")
    if (selected and selected != last.get("modelId")) or not last.get("modelId"):
        blocked.append("model_changed_or_missing")
    tools = [
        p
        for p in last.get("response") or []
        if isinstance(p, dict) and p.get("kind") in ("toolInvocationSerialized", "toolInvocation")
    ]
    tool = tools[-1] if tools else {}
    modified = file.stat().st_mtime
    age = max(0, round(time.time() - modified))
    title = doc.get("customTitle") or index_at(file.parent.parent).get(doc["sessionId"], {}).get(
        "title", ""
    )
    return dict(
        workspace=ws["name"],
        key=ws["key"],
        id=doc["sessionId"],
        target=ws["key"] + ":" + doc["sessionId"],
        source="saved",
        age_seconds=age,
        enabled=ws["enabled"],
        tool_count=len(tools),
        last_tool=tool.get("toolId"),
        mode=(last.get("modeInfo") or {}).get("permissionLevel"),
        title=(title or "").strip()[:180],
        count=len(requests),
        state="stale" if state == "running" and age > 1200 else state,
        updated=utc(modified * 1000),
        model=selected or last.get("modelId"),
        last_id=last.get("requestId"),
        started=utc(last.get("timestamp")),
        completed=utc(model_state.get("completedAt")),
        pending=pending,
        blocked=blocked,
    )
