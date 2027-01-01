"""Explicit, one-shot handoff from an acknowledged notice to a new local watch."""

import re
import shutil
import time
from pathlib import Path

from . import BridgeError, digest, watch, write_json
from .store import read_json, user_text


def _check_turn(bridge, job, retry_reset):
    info, doc = bridge._snapshot(job["target"])
    if (
        info["target"] != job["target"]
        or not info["enabled"]
        or info["model"] != job["model"]
        or info["last_id"] != job["last_id"]
        or info["blocked"]
        or info["pending"]
        or not info["completed"]
        or not watch._linked(doc, job["request"], job["prefix"])
    ):
        raise BridgeError("The watched turn changed or is not safe to resume.")
    last = doc["requests"][-1]
    if retry_reset:
        error = (last.get("result") or {}).get("errorDetails") or {}
        part = (last.get("response") or [None])[-1]
        if (
            job["event"] != "failed"
            or info["state"] != "failed"
            or error.get("code") != "failed"
            or error.get("responseIsIncomplete") is not True
            or "[ECONNRESET]" not in (error.get("message") or "")
            or (isinstance(part, dict) and part.get("kind") == "confirmation")
        ):
            raise BridgeError("No verified connection reset on this failed turn.")
    elif (
        job["event"] != "incomplete"
        or info["state"] != "completed"
        or not watch.iteration_pause(last)
    ):
        raise BridgeError("No pending iteration pause on this turn.")
    for path in (bridge.home / watch.BASE).glob("*/watch.json"):
        if read_json(path)["target"] == job["target"]:
            if watch.status(bridge, path.parent.name)["status"] in watch.PENDING:
                raise BridgeError("Another watch is already active for this chat.")
    if not shutil.which("codex") or bridge.doctor(info["key"])["status"] != "online":
        raise BridgeError("Codex CLI or the trusted VS Code workspace is unavailable.")


def _saved_request(bridge, job, receipt, wait_history):
    """Transcript receipts may arrive before the VS Code session is persisted."""
    end = time.monotonic() + wait_history
    while True:
        info, doc = bridge._snapshot(job["target"])
        if not info["enabled"] or info["model"] != job["model"] or info["target"] != job["target"]:
            raise BridgeError("Destination or model changed after delivery.")
        seq = doc["requests"]
        pos = next((i for i, q in enumerate(seq) if q.get("requestId") == job["last_id"]), None)
        if pos is None:
            raise BridgeError("Original request is no longer in the saved session.")
        if pos + 1 < len(seq):
            req = seq[pos + 1]
            rid = req.get("requestId")
            if (
                not rid
                or (receipt.get("request_id") and receipt["request_id"] != rid)
                or digest(user_text(req).replace("\r\n", "\n").strip()) != receipt["hash"]
                or not watch._linked(doc, rid, job["prefix"])
            ):
                raise BridgeError("Unrelated request after delivery. Check the saved chat.")
            return rid
        if time.monotonic() >= end:
            raise BridgeError("History pending. Repeat the identical command to attach only.")
        time.sleep(min(3, max(0, end - time.monotonic())))


def resume(
    bridge, name, next_name, text, *, select=False, require=(), retry_reset=False, wait_history=120
):
    """Never infer permission from a notice. The caller supplies the follow-up text."""
    parent = watch.directory(bridge, name)
    child = watch.directory(bridge, next_name)
    job = watch.status(bridge, name)
    if job["status"] != "acknowledged" or job["destination"] != watch._destination(None):
        raise BridgeError("Acknowledge the notice in its original Codex thread first.")
    if name.casefold() == next_name.casefold() or not 0 <= wait_history <= 600:
        raise BridgeError("Use a new watch name and a history wait of 0–600 seconds.")
    message = text.replace("\r\n", "\n").strip()
    if (
        not message
        or message.startswith(("/", "@"))
        or "\0" in message
        or len(message.encode()) > 48000
    ):
        raise BridgeError("Provide a plain-text follow-up of 1–48000 UTF-8 bytes.")
    if job["prefix"] and not re.match(re.escape(job["prefix"]) + r"(?:\s|$)", message):
        raise BridgeError("The follow-up must start with the original job prefix.")
    files = list(dict.fromkeys(job["require"] + [str(Path(p).resolve()) for p in require]))
    key = digest(job["target"] + "\n" + job["last_id"])
    delivery = "resume-" + key
    claim = dict(
        delivery=delivery,
        name=next_name,
        hash=digest(message),
        require=files,
        retry_reset=retry_reset,
        select=select,
    )
    marker = parent / "resume.json"
    with watch._lock(parent / "resume.lock"):
        if marker.exists():
            if read_json(marker) != claim:
                raise BridgeError("This watch already has a different continuation.")
            if (child / "watch.json").is_file():
                saved = watch.status(bridge, next_name)
                if saved.get("parent_delivery") != delivery:
                    raise BridgeError("Watch name was taken by another job.")
                return saved
            # An interrupted command can only recover its receipt, never resend.
            receipt = bridge.receipt(delivery)
        else:
            if child.exists():
                raise BridgeError("Choose an unused watch name.")
            _check_turn(bridge, job, retry_reset)
            write_json(marker, claim, exclusive=True)
            receipt = bridge.send(
                job["target"],
                message,
                delivery=delivery,
                select=select,
                expected=job["last_id"],
                timeout=75,
            )
        if (
            receipt.get("status") != "sent"
            or receipt.get("delivery") != delivery
            or receipt.get("previous") != job["last_id"]
            or receipt.get("hash") != claim["hash"]
            or f"{receipt.get('workspace')}:{receipt.get('id')}" != job["target"]
        ):
            raise BridgeError(
                f"Delivery unconfirmed. Check receipt {delivery} before any other action."
            )
        rid = _saved_request(bridge, job, receipt, wait_history)
        record = watch.arm(
            bridge,
            job["target"],
            next_name,
            destination=job["destination"],
            request=rid,
            prefix=job["prefix"],
            require=files,
            desktop=job["desktop"],
            notify_incomplete=True,
            settle=job["settle"],
            interval=job["interval"],
            timeout=max(86400, job["interval"] + 1, job["settle"] + 1),
            parent_delivery=delivery,
            expected_model=job["model"],
        )
        return dict(watch.launch(bridge, record), request=rid, delivery=delivery)
