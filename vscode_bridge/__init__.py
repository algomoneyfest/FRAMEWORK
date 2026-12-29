"""Codex ↔ VS Code: local, explicit routing to existing chat sessions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

from .store import (
    GUID,
    WORKSPACE,
    BridgeError,
    catalog,
    describe,
    load_session,
    read_json,
    reply,
    user_text,
    workspaces,
)

__all__ = ["Bridge", "BridgeError"]
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}")
DELIVERY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{7,95}")


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_json(path, data, *, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(uuid.uuid4().hex + ".part")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        if exclusive:
            os.link(tmp, path)
        else:
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class Bridge:
    def __init__(self, storage=None, home=None):
        self.storage = (
            Path(storage) if storage else Path(os.environ["APPDATA"], "Code/User/workspaceStorage")
        )
        self.home = Path(home) if home else Path(os.environ["APPDATA"], "CodexVSCodeBridge/v1")

    def workspaces(self):
        return [
            {**w, "enabled": (self.home / w["key"] / "enabled.json").is_file()}
            for w in workspaces(self.storage)
        ]

    def _workspace(self, name):
        if not name:
            raise BridgeError("Especificá un espacio de trabajo.")
        found = [
            w for w in self.workspaces() if name.casefold() in (w["name"].casefold(), w["key"])
        ]
        if len(found) != 1:
            raise BridgeError("Espacio de trabajo inexistente o ambiguo. Usá su clave completa.")
        return found[0]

    def enable(self, workspace, enabled=True):
        w = self._workspace(workspace)
        f = self.home / w["key"] / "enabled.json"
        if enabled:
            if not f.exists() or read_json(f).get("path") != w["path"]:
                write_json(
                    f, {"key": w["key"], "path": w["path"], "since": int(time.time() * 1000)}
                )
        else:
            f.unlink(missing_ok=True)
        return {**w, "enabled": enabled}

    def aliases(self):
        p = self.home / "aliases.json"
        return read_json(p) if p.exists() else {}

    def bind(self, alias, thread, *, replace=False):
        if not NAME.fullmatch(alias) or GUID.fullmatch(alias.lower()):
            raise BridgeError("Alias inválido.")
        ws, sid, _ = self._resolve(thread)
        a = self.aliases()
        record = {"key": ws["key"], "id": sid}
        if alias in a and a[alias] != record and not replace:
            raise BridgeError("Ese alias ya existe. Indicá --replace para cambiarlo.")
        a[alias] = record
        write_json(self.home / "aliases.json", a)
        return {alias: record}

    def list_threads(self, workspace=None, search="", limit=30):
        if limit < 1:
            raise BridgeError("El límite debe ser positivo.")
        spaces = [self._workspace(workspace)] if workspace else self.workspaces()
        a = self.aliases()
        rows = []
        for ws in spaces:
            for r in catalog(self.storage, ws):
                r["target"] = ws["key"] + ":" + r["id"]
                r["aliases"] = [
                    k for k, v in a.items() if (v["key"], v["id"]) == (ws["key"], r["id"])
                ]
                if search.casefold() in " ".join([r["title"], r["id"], *r["aliases"]]).casefold():
                    rows.append(r)
        return sorted(rows, key=lambda r: r["updated"], reverse=True)[:limit]

    def _resolve(self, target):
        a = self.aliases().get(target)
        key, sid = (a["key"], a["id"]) if a else ("", target.lower())
        if not key and ":" in sid:
            space, sid = sid.split(":", 1)
            key = self._workspace(space)["key"]
        if not GUID.fullmatch(sid) or (key and not WORKSPACE.fullmatch(key)):
            raise BridgeError(
                "Usá el ID completo de un hilo o un alias registrado, nunca un título parcial."
            )
        matches = []
        for w in self.workspaces():
            p = self.storage / w["key"] / "chatSessions" / (sid + ".jsonl")
            if (not key or w["key"] == key) and p.is_file():
                matches.append((w, sid, p))
        if len(matches) != 1:
            raise BridgeError(
                f"Hilo desconocido o ambiguo: {target}. Indicá workspace:UUID o el campo target de list."
            )
        return matches[0]

    def _snapshot(self, target):
        ws, _, file = self._resolve(target)
        for attempt in range(2):
            try:
                doc = load_session(file)
                return describe(doc, ws, file), doc
            except BridgeError:
                if attempt:
                    raise
                time.sleep(0.15)

    def status(self, thread):
        return self._snapshot(thread)[0]

    def statuses(self, threads):
        return self._each(threads, self.status)

    @staticmethod
    def _each(threads, method):
        out = {}
        for target in threads:
            try:
                out[target] = method(target)
            except (BridgeError, OSError, ValueError) as exc:
                out[target] = {"error": str(exc)}
        return out

    def result(self, thread, request_id=None):
        info, doc = self._snapshot(thread)
        req = next(
            (
                r
                for r in reversed(doc["requests"])
                if not r.get("hiddenFromTranscript")
                and (
                    r.get("requestId") == request_id
                    if request_id
                    else not r.get("isSystemInitiated")
                    and not user_text(r).startswith("[Terminal ")
                )
            ),
            None,
        )
        if req is None:
            raise BridgeError("No hay una respuesta visible para esa solicitud.")
        return {
            "id": info["id"],
            "request_id": req.get("requestId"),
            "thread_state": info["state"],
            "text": reply(req),
        }

    def wait(self, thread, timeout=300, interval=4):
        end = time.monotonic() + timeout
        while True:
            s = self.status(thread)
            if s["state"] not in ("running", "waiting") or time.monotonic() >= end:
                return s
            time.sleep(min(max(interval, 1), max(0, end - time.monotonic())))

    def _rpc(self, key, payload, timeout):
        root = self.home / key
        if not (root / "enabled.json").is_file():
            raise BridgeError(
                "Envío desactivado para este espacio. Usá enable con su nombre o clave."
            )
        if not 1 <= timeout <= 120:
            raise BridgeError("Timeout fuera de rango (1–120 s).")
        now = int(time.time() * 1000)
        nonce = uuid.uuid4().hex
        job = root / ("ask-" + nonce + ".json")
        answer = root / ("reply-" + nonce + ".json")
        envelope = {
            **payload,
            "v": 1,
            "workspace": key,
            "nonce": nonce,
            "created": now,
            "expires": now + int(timeout * 1000),
        }
        write_json(job, envelope, exclusive=True)
        deadline = time.monotonic() + timeout + 0.8
        try:
            while time.monotonic() < deadline:
                if answer.exists():
                    receipt = read_json(answer)
                    if receipt.get("nonce") != nonce or receipt.get("workspace") != key:
                        raise BridgeError("Respuesta del puente no verificable.")
                    return receipt
                time.sleep(0.15)
            if payload["action"] == "send":
                return {
                    "status": "unknown",
                    "delivery": payload["delivery"],
                    "id": payload["id"],
                    "error": "Sin acuse. Consultá receipt antes de reintentar.",
                }
            raise BridgeError(
                "Sin respuesta. Verificá que ese workspace esté abierto y sea de confianza."
            )
        finally:
            job.unlink(missing_ok=True)
            answer.unlink(missing_ok=True)

    def doctor(self, workspace, timeout=6):
        w = self._workspace(workspace)
        return self._rpc(w["key"], {"action": "ping"}, timeout)

    @staticmethod
    def _envelope(info, doc, select):
        return dict(
            id=info["id"],
            count=info["count"],
            model=info["model"],
            last=info["last_id"],
            select=bool(select),
            history=digest("\n".join(r.get("requestId") or "" for r in doc["requests"])),
        )

    def probe(self, thread, timeout=25):
        info, doc = self._snapshot(thread)
        return self._rpc(
            info["key"], dict(action="probe", **self._envelope(info, doc, False)), timeout
        )

    def receipt(self, delivery):
        if not DELIVERY.fullmatch(delivery):
            raise BridgeError("ID de entrega inválido.")
        files = list(self.home.glob("*/receipts/" + delivery + ".json"))
        if len(files) != 1:
            raise BridgeError("No existe un acuse único para ese ID.")
        return read_json(files[0])

    def send(self, thread, message, *, select=False, delivery=None, expected=None, timeout=45):
        if not isinstance(message, str):
            raise BridgeError("Mensaje inválido.")
        message = message.replace("\r\n", "\n").strip()
        if not message or "\0" in message or len(message.encode("utf-8")) > 48000:
            raise BridgeError("El texto debe ocupar entre 1 y 48000 bytes UTF-8.")
        if message.startswith(("/", "@")):
            raise BridgeError(
                "Solo texto para el agente actual, sin comandos ni menciones iniciales."
            )
        ws, sid, _ = self._resolve(thread)
        delivery = delivery if delivery is not None else uuid.uuid4().hex
        if not DELIVERY.fullmatch(delivery):
            raise BridgeError("Usá un ID de entrega de 8–96 caracteres alfanuméricos, - o _.")
        if any(self.home.glob("*/receipts/" + delivery + ".json")):
            existing = self.receipt(delivery)
            if (
                existing.get("workspace") != ws["key"]
                or existing.get("id") != sid
                or existing.get("hash") != digest(message)
            ):
                raise BridgeError("Entrega ya utilizada con otro mensaje o hilo.")
            return existing
        info, doc = self._snapshot(thread)
        if info["blocked"]:
            raise BridgeError("Hilo no disponible: " + ", ".join(info["blocked"]))
        if expected and info["last_id"] != expected:
            raise BridgeError("Cambió la última solicitud.")
        if user_text(doc["requests"][-1]).strip().replace("\r\n", "\n") == message:
            raise BridgeError("La última solicitud ya contiene ese mensaje.")
        envelope = dict(
            action="send", delivery=delivery, message=message, **self._envelope(info, doc, select)
        )
        return self._rpc(ws["key"], envelope, timeout)

    def send_many(self, messages, *, select=False, batch_id=None, timeout=45):
        """One distinct instruction per thread. No fan-out from search results."""
        if not isinstance(messages, dict) or not messages:
            raise BridgeError("Se requiere un objeto con destinos explícitos y textos.")
        ids = {}
        for target, msg in messages.items():
            if (
                not isinstance(target, str)
                or not isinstance(msg, str)
                or not msg.strip()
                or msg.strip().startswith(("/", "@"))
                or "\0" in msg
                or len(msg.encode()) > 48000
            ):
                raise BridgeError("Destino o mensaje de lote inválido.")
            ws, sid, _ = self._resolve(target)
            ids[target] = ws["key"] + ":" + sid
        if len(ids) != len(set(ids.values())):
            raise BridgeError("Hay dos destinos para el mismo hilo.")
        batch_id = batch_id or uuid.uuid4().hex
        if not DELIVERY.fullmatch(batch_id):
            raise BridgeError("ID de lote inválido.")
        return self._each(
            messages,
            lambda t: self.send(
                ids[t],
                messages[t],
                select=select,
                timeout=timeout,
                delivery=digest(batch_id + ":" + ids[t])[:32],
            ),
        )
