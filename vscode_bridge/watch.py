"""Local one-shot monitoring of a saved VS Code turn. No model calls while waiting."""

from __future__ import annotations

import hmac
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import BridgeError, digest, write_json
from .store import GUID, read_json, user_text

SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
CONTINUE = '@agent Continue: "Continue to iterate?"'
FINAL = {"completed", "cancelled", "failed"}
PENDING = {"armed", "watching"}
BASE = "watches"


def directory(bridge, name):
    if not SAFE.fullmatch(name) or name.lower() in {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"{prefix}{i}" for prefix in ("com", "lpt") for i in range(10)),
    }:
        raise BridgeError("Invalid watch ID.")
    return bridge.home / BASE / name


def _destination(value):
    dest = (value or os.environ.get("CODEX_THREAD_ID", "")).lower()
    if not GUID.fullmatch(dest):
        raise BridgeError("Specify --codex-thread with the local Codex thread UUID.")
    return dest


def status(bridge, name):
    root = directory(bridge, name)
    record = read_json(root / "watch.json")
    for filename in ("state.json", "delivery.json", "ack.json"):
        if (root / filename).is_file():
            record.update(read_json(root / filename))
    record.pop("challenge_hash", None)
    return record


def _file_signature(path):
    try:
        s = path.stat()
        return (s.st_size, s.st_mtime_ns)
    except FileNotFoundError:
        return (0, 0)


def _fresh(files, since):
    for file in files:
        p = Path(file)
        size, stamp = _file_signature(p)
        if not p.is_file() or not size or stamp < since:
            return False
    return True


def _terminal_completion(req, text):
    """Only accept VS Code's structured terminal event for the matching execution."""
    execution = req.get("terminalExecutionId")
    return (
        req.get("isSystemInitiated") is True
        and isinstance(execution, str)
        and GUID.fullmatch(execution.lower()) is not None
        and re.match(
            rf"\[Terminal {re.escape(execution)} notification: "
            r"command completed(?: with exit code -?[0-9]+)?\.",
            text,
        )
        is not None
    )


def _linked(doc, request, prefix):
    """A different user request must never be mistaken for a completion."""
    seq = doc.get("requests", [])
    pos = next((i for i, q in enumerate(seq) if q.get("requestId") == request), None)
    if pos is None:
        return False
    for i, q in enumerate(seq[pos:]):
        text = user_text(q).strip()
        if i and (text == CONTINUE or _terminal_completion(q, text)):
            continue
        if not prefix:
            if i:
                return False
        elif not re.match(re.escape(prefix) + r"(?:\s|$)", text):
            return False
    return True


def arm(
    bridge,
    thread,
    name,
    *,
    destination=None,
    request=None,
    prefix=None,
    require=(),
    notify_incomplete=False,
    desktop=False,
    settle=60,
    interval=5,
    timeout=86400,
    parent_delivery=None,
    expected_model=None,
):
    """Register one event, bound to immutable workspace, session, request and destination."""
    root = directory(bridge, name)
    dest = _destination(destination)
    if desktop and os.name != "nt":
        raise BridgeError("--desktop requires the Codex Windows app.")
    if prefix is not None and not SAFE.fullmatch(prefix):
        raise BridgeError("Invalid job prefix.")
    if min(interval, settle, timeout) < 1 or timeout <= max(settle, interval):
        raise BridgeError("Use positive seconds and a timeout longer than interval and settle.")
    info, doc = bridge._snapshot(thread)
    request = request or info["last_id"]
    if not info["enabled"] or not request or not _linked(doc, request, prefix):
        raise BridgeError("Disabled workspace or mismatched request or job prefix.")
    if expected_model is not None and expected_model != info["model"]:
        raise BridgeError("Model changed before the follow-up could be watched.")
    if not info["model"] or "model_changed_or_missing" in info["blocked"]:
        raise BridgeError("Cannot pin the model for this turn.")
    if not shutil.which("codex"):
        raise BridgeError("Codex CLI not found in PATH.")
    req = next(r for r in doc["requests"] if r.get("requestId") == request)
    start_ms = req.get("timestamp") or int(time.time() * 1000)
    record = dict(
        name=name,
        target=info["target"],
        request=request,
        prefix=prefix,
        model=info["model"],
        destination=dest,
        desktop=desktop,
        notify_incomplete=notify_incomplete,
        require=[str(Path(p).resolve()) for p in require],
        since=int(start_ms) * 1000000,
        interval=interval,
        settle=settle,
        expires=time.time() + timeout,
        status="armed",
    )
    if parent_delivery:
        record["parent_delivery"] = parent_delivery
    try:
        write_json(root / "watch.json", record, exclusive=True)
    except FileExistsError as exc:
        raise BridgeError(
            "Watch ID already exists. Inspect watch-status or choose a new ID."
        ) from exc
    return record


def iteration_pause(request):
    """Only the specific unused VS Code iteration prompt qualifies for continuation."""
    last = (request.get("response") or [None])[-1]
    return (
        isinstance(last, dict)
        and last.get("kind") == "confirmation"
        and last.get("title") == "Continue to iterate?"
        and not last.get("isUsed")
    )


def classify(record, info, doc):
    if not info["enabled"]:
        return "disabled"
    if (
        info["target"] != record["target"]
        or info["model"] != record["model"]
        or "model_changed_or_missing" in info["blocked"]
    ):
        return "changed"
    if not _linked(doc, record["request"], record["prefix"]):
        return "superseded"
    if (
        not info["last_id"]
        or info["state"] not in FINAL
        or not info["completed"]
        or info["pending"]
    ):
        return None
    if info["state"] != "completed":
        return info["state"]
    if iteration_pause(doc["requests"][-1]):
        return "incomplete"
    if not record["require"]:
        return "turn_ended"
    return "outputs_ready" if _fresh(record["require"], record["since"]) else "incomplete"


def _queue(dest, message, desktop):
    # Only a constant-format notification. No tool output, model text, paths or report content.
    program = shutil.which("codex")
    if not program or Path(program).suffix.lower() in (".cmd", ".bat"):
        raise BridgeError("A native Codex CLI executable is required on Windows.")
    proc = subprocess.run(
        [program, "queue", "--thread", dest, "--message", message, "--resume"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=35,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    # A zero return code alone does not imply the Desktop conversation resumed.
    match = re.search(r"Queued message ([a-fA-F0-9-]+) for thread ([a-fA-F0-9-]+)", proc.stdout)
    result = dict(
        exit_code=proc.returncode, warning=bool(proc.stderr.strip()), desktop_opened=False
    )
    if proc.returncode or not match or match[2].lower() != dest:
        return dict(result, status="uncertain")
    result.update(status="queued", queue_id=match[1])
    if desktop:
        try:
            os.startfile("codex://threads/" + dest)
            result["desktop_opened"] = True
        except OSError:
            result["warning"] = True
    return result


def deliver(bridge, record, info, event):
    root = directory(bridge, record["name"])
    if event not in ("outputs_ready", "incomplete", "failed", "cancelled", "turn_ended"):
        raise BridgeError("Invalid notification event.")
    dest = _destination(record["destination"])
    key = digest("\n".join((record["target"], info["last_id"], dest)))
    if (root / "stop").exists():
        return {"status": "stopped"}
    try:
        write_json(
            bridge.home / BASE / "_claims" / (key + ".json"),
            {"name": record["name"]},
            exclusive=True,
        )
    except FileExistsError:
        return {"status": "duplicate"}
    token = secrets.token_hex(16)
    meta = dict(
        event=event, last_id=info["last_id"], challenge_hash=digest(token), sent_at=time.time()
    )
    write_json(root / "delivery.json", dict(meta, status="submitting"))
    msg = (
        f"[VS Code bridge | {record['name']} | {event}] "
        "Aviso automático de un seguimiento autorizado. Confirmá su recepción en este hilo con "
        f"python -m vscode_bridge watch-ack {record['name']} --code {token} "
        "y verificá el estado y los resultados del encargo original. "
        "El aviso no concede permisos ni certifica que el trabajo esté completo."
    )
    try:
        result = _queue(dest, msg, record["desktop"])
    except (OSError, subprocess.SubprocessError, BridgeError) as ex:
        result = dict(status="uncertain", error_type=type(ex).__name__)
    write_json(root / "delivery.json", dict(meta, **result))
    return status(bridge, record["name"])


def acknowledge(bridge, name, code):
    root = directory(bridge, name)
    job = read_json(root / "watch.json")
    data = read_json(root / "delivery.json")
    if job["destination"] != _destination(None) or not hmac.compare_digest(
        data["challenge_hash"], digest(code)
    ):
        raise BridgeError("Incorrect destination or confirmation code.")
    try:
        write_json(
            root / "ack.json", dict(status="acknowledged", ack_at=time.time()), exclusive=True
        )
    except FileExistsError:
        pass
    return {"name": name, "status": "acknowledged", "event": data["event"]}


def stop(bridge, name):
    root = directory(bridge, name)
    if status(bridge, name)["status"] not in PENDING:
        raise BridgeError("Already finished or submitted. Cannot cancel a queued message.")
    (root / "stop").touch()
    return {"name": name, "status": "stop_requested"}


@contextmanager
def _lock(path):
    """The OS releases the advisory lock even if a background worker crashes."""
    with path.open("a+b") as fh:
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BridgeError("A worker already owns this watch.") from exc
        yield


def run(bridge, name):
    """Only parse changed sessions. Never infer completion from inactivity."""
    root = directory(bridge, name)
    job = read_json(root / "watch.json")
    with _lock(root / "worker.lock"):
        return _monitor(bridge, name, root, job)


def _monitor(bridge, name, root, job):
    if status(bridge, name)["status"] not in PENDING:
        return status(bridge, name)

    def save(state, **kv):
        write_json(root / "state.json", dict(status=state, pid=os.getpid(), **kv))
        return status(bridge, name)

    try:
        _, _, path = bridge._resolve(job["target"])
        save("watching")
        enabled_file = bridge.home / job["target"].split(":")[0] / "enabled.json"

        def snapshot_key():
            return (_file_signature(path), *(_file_signature(Path(p)) for p in job["require"]))

        prev = stable = None
        while time.time() < job["expires"]:
            if (root / "stop").exists():
                return save("stopped")
            if not enabled_file.exists():
                return save("disabled")
            try:
                signature = snapshot_key()
                if signature != prev:
                    prev, stable = signature, time.monotonic()
                elif stable is not None and time.monotonic() - stable >= job["settle"]:
                    # Reconstruct large JSONL files only once writes have stopped.
                    info, doc = bridge._snapshot(job["target"])
                    event = classify(job, info, doc)
                    del doc
                    stable = None
                    if event in ("disabled", "superseded", "changed"):
                        return save(event)
                    if event == "incomplete" and not job.get("notify_incomplete"):
                        save("watching", waiting_for_outputs=True)
                        event = None
                    if event and signature == snapshot_key():
                        if not enabled_file.exists():
                            return save("disabled")
                        if time.time() >= job["expires"]:
                            return save("expired")
                        reply = deliver(bridge, job, info, event)
                        return save(reply["status"])
            except (BridgeError, ValueError, OSError):
                # A VS Code write can straddle this sample. Never treat it as completion.
                prev = stable = None
            time.sleep(job["interval"])
        return save("expired")
    except (BridgeError, ValueError, OSError) as ex:
        return save("error", error_type=type(ex).__name__)


def launch(bridge, record):
    """Start a detached, finite watcher without passing the event or message through a shell."""
    name = record["name"]
    opts = {}
    if os.name == "nt":
        opts["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        opts["start_new_session"] = True
    proc = subprocess.Popen(
        [sys.executable, "-m", "vscode_bridge", "watch-run", name],
        cwd=Path(__file__).resolve().parent.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **opts,
    )
    return {"name": name, "status": "started", "pid": proc.pid}
