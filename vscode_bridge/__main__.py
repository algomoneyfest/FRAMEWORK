"""Command-line JSON interface. Standard input is UTF-8."""

import argparse
import json
import sys
from pathlib import Path
from . import Bridge, BridgeError


def parser():
    p = argparse.ArgumentParser(
        prog="bridge", description="Consultar y dirigir hilos locales de VS Code."
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    for op in ["workspaces", "aliases"]:
        sub.add_parser(op)
    for op in ["enable", "disable", "doctor"]:
        sub.add_parser(op).add_argument("workspace")
    q = sub.add_parser("list")
    q.add_argument("-w", "--workspace")
    q.add_argument("-s", "--search", default="")
    q.add_argument("-n", "--limit", type=int, default=30)
    q = sub.add_parser("bind")
    q.add_argument("alias")
    q.add_argument("thread")
    q.add_argument("--replace", action="store_true")
    q = sub.add_parser("status")
    q.add_argument("threads", nargs="+")
    sub.add_parser("probe").add_argument("thread")
    q = sub.add_parser("result")
    q.add_argument("thread")
    q.add_argument("--request")
    q = sub.add_parser("wait")
    q.add_argument("thread")
    q.add_argument("--timeout", type=int, default=300)
    q.add_argument("--interval", type=int, default=4)
    for op in ["send", "batch"]:
        q = sub.add_parser(op)
        q.add_argument(
            "--select",
            action="store_true",
            help="Permitir que VS Code muestre el hilo en una pestaña si está inactivo.",
        )
        q.add_argument("--timeout", type=int, default=45)
        if op == "send":
            q.add_argument("thread")
            q.add_argument("--expected", help="Último request_id esperado")
            q.add_argument("--delivery", help="ID único de entrega repetible (8-96 caracteres)")
            g = q.add_mutually_exclusive_group(required=True)
            g.add_argument("--file", help="Archivo UTF-8 o - para stdin")
            g.add_argument("--text")
        else:
            q.add_argument("file", help="Objeto JSON con un mensaje por alias o ID")
            q.add_argument("--batch-id", required=True)
    sub.add_parser("receipt").add_argument("delivery")
    q = sub.add_parser("watch", help="One local notification when a VS Code request ends")
    q.add_argument("thread")
    q.add_argument("--name", required=True)
    q.add_argument("--codex-thread", help="Destination UUID, default CODEX_THREAD_ID")
    q.add_argument("--request", help="Pin an existing request ID")
    q.add_argument("--prefix", help="Follow only this job prefix and automatic continuations")
    q.add_argument("--require", action="append", default=[], metavar="FILE")
    q.add_argument(
        "--notify-incomplete",
        action="store_true",
        help="Notify if a turn ends without the requested files",
    )
    q.add_argument("--desktop", action="store_true", help="Open the Codex thread on Windows")
    q.add_argument("--background", action="store_true")
    q.add_argument("--settle", type=int, default=60)
    q.add_argument("--interval", type=int, default=5)
    q.add_argument("--timeout", type=int, default=86400)
    q = sub.add_parser(
        "watch-resume", help="Send one authorized follow-up and watch its saved turn"
    )
    q.add_argument("name", help="Acknowledged watch in this Codex thread")
    q.add_argument("--next", required=True, help="Unique name for the next watch")
    q.add_argument("--file", required=True, help="UTF-8 continuation instruction or - for stdin")
    q.add_argument(
        "--select", action="store_true", help="Allow selecting the original VS Code chat"
    )
    q.add_argument("--require", action="append", default=[], help="Additional required output")
    q.add_argument("--retry-econnreset", action="store_true", help="Only for a verified ECONNRESET")
    q.add_argument(
        "--wait-history", type=int, default=120, help="Seconds to wait for saved history"
    )
    for op in ("watch-run", "watch-status", "watch-stop", "watch-ack"):
        q = sub.add_parser(op)
        q.add_argument("name")
        if op == "watch-ack":
            q.add_argument("--code", required=True)
    return p


def source(file):
    return (
        sys.stdin.buffer.read().decode("utf-8-sig")
        if file == "-"
        else Path(file).read_text(encoding="utf-8-sig")
    )


def unique(items):
    data = dict(items)
    if len(items) != len(data):
        raise BridgeError("El JSON incluye destinos duplicados.")
    return data


def execute(a):
    b = Bridge()
    if a.cmd.startswith("watch"):
        from . import watch

        if a.cmd == "watch":
            job = watch.arm(
                b,
                a.thread,
                a.name,
                destination=a.codex_thread,
                request=a.request,
                prefix=a.prefix,
                require=a.require,
                notify_incomplete=a.notify_incomplete,
                desktop=a.desktop,
                settle=a.settle,
                interval=a.interval,
                timeout=a.timeout,
            )
            return watch.launch(b, job) if a.background else watch.run(b, a.name)
        if a.cmd == "watch-resume":
            from .resume import resume

            return resume(
                b,
                a.name,
                a.next,
                source(a.file),
                select=a.select,
                require=a.require,
                retry_reset=a.retry_econnreset,
                wait_history=a.wait_history,
            )
        if a.cmd == "watch-ack":
            return watch.acknowledge(b, a.name, a.code)
        if a.cmd == "watch-stop":
            return watch.stop(b, a.name)
        if a.cmd == "watch-status":
            return watch.status(b, a.name)
        return watch.run(b, a.name)
    if a.cmd == "workspaces":
        return b.workspaces()
    if a.cmd == "aliases":
        return b.aliases()
    if a.cmd in ("enable", "disable"):
        return b.enable(a.workspace, a.cmd == "enable")
    if a.cmd == "doctor":
        return b.doctor(a.workspace)
    if a.cmd == "list":
        return b.list_threads(a.workspace, a.search, a.limit)
    if a.cmd == "bind":
        return b.bind(a.alias, a.thread, replace=a.replace)
    if a.cmd == "status":
        return b.statuses(a.threads)
    if a.cmd == "probe":
        return b.probe(a.thread)
    if a.cmd == "result":
        return b.result(a.thread, a.request)
    if a.cmd == "wait":
        return b.wait(a.thread, timeout=a.timeout, interval=a.interval)
    if a.cmd == "send":
        msg = source(a.file) if a.file is not None else a.text
        return b.send(
            a.thread,
            msg,
            select=a.select,
            delivery=a.delivery,
            expected=a.expected,
            timeout=a.timeout,
        )
    if a.cmd == "batch":
        batch = json.loads(source(a.file), object_pairs_hook=unique)
        if not isinstance(batch, dict) or not all(
            isinstance(t, str) and t.strip() for t in batch.values()
        ):
            raise BridgeError("El lote debe contener mensajes no vacíos.")
        return b.send_many(batch, select=a.select, batch_id=a.batch_id, timeout=a.timeout)
    if a.cmd == "receipt":
        return b.receipt(a.delivery)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = parser().parse_args()
    try:
        result = execute(args)
        rows = result.values() if args.cmd in ("batch", "status") else [result]
        bad = any(
            isinstance(r, dict)
            and (
                r.get("error")
                or r.get("status")
                in (
                    "rejected",
                    "unknown",
                    "in_flight",
                    "uncertain",
                    "error",
                    "expired",
                    "superseded",
                    "changed",
                    "duplicate",
                )
            )
            for r in rows
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if bad else 0
    except (BridgeError, OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
