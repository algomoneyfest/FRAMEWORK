import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vscode_bridge import Bridge, BridgeError, watch
from vscode_bridge.resume import resume


VS = "11111111-2222-3333-4444-555555555555"
DEST = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class WatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.b = Bridge(self.root / "storage", self.root / "data")
        ws = self.b.storage / ("a" * 32)
        self.file = ws / "chatSessions" / (VS + ".jsonl")
        self.file.parent.mkdir(parents=True)
        (ws / "workspace.json").write_text(
            json.dumps({"workspace": (self.root / "project.code-workspace").as_uri()})
        )
        self.turn = dict(
            requestId="turn1",
            modelId="m/a",
            message="TEST-1 private",
            timestamp=1000,
            modelState={"value": 1, "completedAt": 2000},
            response=[{"value": "sensitive output"}],
        )
        self.save()
        self.b.enable("project")
        self.b.bind("demo", VS)
        self.out = self.root / "result.txt"
        cli = patch("vscode_bridge.watch.shutil.which", return_value="codex.exe")
        cli.start()
        self.addCleanup(cli.stop)

    def save(self, *extra):
        data = dict(sessionId=VS, requests=[self.turn, *extra])
        self.file.write_text(json.dumps({"kind": 0, "v": data}) + "\n", encoding="utf-8")

    def arm(self, name="check-1", **kwargs):
        return watch.arm(
            self.b,
            "demo",
            name,
            destination=DEST,
            request="turn1",
            prefix="TEST-1",
            interval=1,
            settle=1,
            timeout=15,
            **kwargs,
        )

    def event(self, r):
        return watch.classify(r, *self.b._snapshot("demo"))

    def test_auto_continuation_and_wrong_user_thread(self):
        r = self.arm(require=[self.out])
        self.assertEqual(self.event(r), "incomplete")
        self.out.write_text("data")
        self.assertEqual(self.event(r), "outputs_ready")
        self.save(dict(self.turn, requestId="two", message=watch.CONTINUE, modelState={"value": 0}))
        self.assertIsNone(self.event(r))
        self.save(dict(self.turn, requestId="two", message="TEST-11 new"))
        self.assertEqual(self.event(r), "superseded")
        self.save(dict(self.turn, requestId="two", message="TEST-1 resume"))
        self.assertEqual(self.event(r), "outputs_ready")
        self.save(dict(self.turn, requestId="two", message="TEST-1 resume", modelId="different"))
        self.assertEqual(self.event(r), "changed")

    def test_terminal_events_continue_the_same_job(self):
        r = self.arm(require=[self.out])
        self.out.write_text("report")
        second = dict(self.turn, requestId="two", message=watch.CONTINUE)
        auto = dict(
            self.turn,
            requestId="three",
            isSystemInitiated=True,
            terminalExecutionId=VS,
            message=f"[Terminal {VS} notification: command completed. Done]",
        )
        self.save(second, auto, dict(auto, requestId="four"))
        self.assertEqual(self.event(r), "outputs_ready")
        self.save(second, dict(auto, modelState={"value": 0}))
        self.assertIsNone(self.event(r))
        for override in (
            {"isSystemInitiated": False},
            {"terminalExecutionId": DEST},
            {"message": "new task"},
            {"terminalExecutionId": None},
        ):
            self.save(second, dict(auto, **override))
            self.assertEqual(self.event(r), "superseded")
        self.save(dict(self.turn, requestId="other", message="different job"), auto)
        self.assertEqual(self.event(r), "superseded")

    def test_terminal_exit_codes_keep_watch_bound_to_original_request(self):
        job = self.arm(require=[self.out])
        notice = f"[Terminal {VS} notification: command completed with exit code "
        auto = dict(
            self.turn,
            requestId="two",
            isSystemInitiated=True,
            terminalExecutionId=VS,
            message=notice + "1. The terminal has been cleaned up.]\nTerminal output:\nprivate",
        )
        self.save(dict(auto, modelState={"value": 0}))
        self.assertIsNone(self.event(job))
        self.save(auto)
        self.assertEqual(self.event(job), "incomplete")
        self.out.write_text("report")
        for code in ("0", "1", "127", "-1073741510"):
            self.save(dict(auto, message=notice + code + ". Done]"))
            self.assertEqual(self.event(job), "outputs_ready")
        self.save(auto, dict(self.turn, requestId="three", message="another job"))
        self.assertEqual(self.event(job), "superseded")
        self.save(auto)
        with (
            patch.object(watch, "_queue", return_value={"status": "queued"}) as send,
            patch.object(watch.time, "sleep"),
            patch.object(watch.time, "monotonic", side_effect=[0, 2]),
        ):
            self.assertEqual(watch.run(self.b, "check-1")["event"], "outputs_ready")
            self.assertEqual(watch.run(self.b, "check-1")["status"], "queued")
            self.assertEqual(send.call_count, 1)
            self.assertNotIn("private", send.call_args.args[1])

    def test_terminal_exit_code_rejects_unverified_or_malformed_events(self):
        job = self.arm()
        notice = f"[Terminal {VS} notification: command completed with exit code "
        auto = dict(
            self.turn,
            requestId="two",
            isSystemInitiated=True,
            terminalExecutionId=VS,
            message=notice + "1. Done]",
        )
        for override in (
            {"isSystemInitiated": False},
            {"terminalExecutionId": DEST},
            {"terminalExecutionId": None},
            {"message": notice + "1x. Done]"},
            {"message": notice + "1 Done]"},
            {"message": notice + ". Done]"},
        ):
            self.save(dict(auto, **override))
            self.assertEqual(self.event(job), "superseded")

    def test_not_ready(self):
        r = self.arm(require=[self.out])
        self.out.write_bytes(b"")
        self.assertEqual(self.event(r), "incomplete")
        self.out.write_bytes(b"old")
        os.utime(self.out, (0, 0))
        self.assertEqual(self.event(r), "incomplete")
        for state in ("running", "stale", "waiting", "unknown"):
            info, doc = self.b._snapshot("demo")
            self.assertIsNone(watch.classify(r, dict(info, state=state), doc))
        for state in ("cancelled", "failed"):
            self.assertEqual(watch.classify(r, dict(info, state=state), doc), state)
        self.assertIsNone(watch.classify(r, dict(info, pending=1), doc))

    def test_ack_proves_receipt_and_dedup(self):
        r = self.arm()
        s = self.b.status("demo")
        with patch.object(watch, "_queue", return_value={"status": "queued"}) as send:
            result = watch.deliver(self.b, r, s, "turn_ended")
            self.assertEqual(result["status"], "queued")
            msg = send.call_args.args[1]
            self.assertNotIn("sensitive", msg)
            self.assertNotIn("private", msg)
            code = re.search(r"--code ([a-f0-9]{32})", msg)[1]
            self.assertNotIn(code, json.dumps(result))
            other = self.arm("check-2")
            self.assertEqual(watch.deliver(self.b, other, s, "turn_ended")["status"], "duplicate")
            self.assertEqual(send.call_count, 1)
        with patch.dict(os.environ, CODEX_THREAD_ID=VS):
            with self.assertRaises(BridgeError):
                watch.acknowledge(self.b, "check-1", code)
        with patch.dict(os.environ, CODEX_THREAD_ID=DEST):
            with self.assertRaises(BridgeError):
                watch.acknowledge(self.b, "check-1", "invalid")
            watch.acknowledge(self.b, "check-1", code)
            self.assertEqual(watch.status(self.b, "check-1")["status"], "acknowledged")

    def test_worker_observes_transition(self):
        self.turn["modelState"] = {"value": 0}
        self.save()
        self.arm(require=[self.out])

        def complete(_):
            self.turn["modelState"] = {"value": 1, "completedAt": 5000}
            self.save()
            self.out.write_text("complete")

        with (
            patch.object(watch, "_queue", return_value={"status": "queued"}) as send,
            patch.object(watch.time, "sleep") as delay,
            patch.object(watch.time, "monotonic", side_effect=[0, 1, 3]),
        ):
            delay.side_effect = lambda t: complete(t) if not self.out.exists() else None
            self.assertEqual(watch.run(self.b, "check-1")["event"], "outputs_ready")
            watch.run(self.b, "check-1")
            self.assertEqual(send.call_count, 1)

    def test_late_report_not_a_false_completion(self):
        self.arm(require=[self.out])

        def update(_):
            if not self.out.exists() and watch.status(self.b, "check-1").get("waiting_for_outputs"):
                self.assertTrue(watch.status(self.b, "check-1")["waiting_for_outputs"])
                self.out.write_text("report")

        with (
            patch.object(watch, "_queue", return_value={"status": "queued"}) as send,
            patch.object(watch.time, "sleep", side_effect=update),
            patch.object(watch.time, "monotonic", side_effect=[0, 2, 3, 5]),
        ):
            self.assertEqual(watch.run(self.b, "check-1")["event"], "outputs_ready")
            self.assertEqual(send.call_count, 1)

    def test_worker_lock_recovers_and_timeout_never_resends(self):
        self.arm()
        root = watch.directory(self.b, "check-1")
        with watch._lock(root / "worker.lock"):
            with self.assertRaises(BridgeError):
                watch.run(self.b, "check-1")
        with (
            patch.object(
                watch, "_queue", side_effect=watch.subprocess.TimeoutExpired("codex", 35)
            ) as send,
            patch.object(watch.time, "sleep"),
            patch.object(watch.time, "monotonic", side_effect=[0, 2]),
        ):
            self.assertEqual(watch.run(self.b, "check-1")["status"], "uncertain")
            self.assertEqual(watch.run(self.b, "check-1")["status"], "uncertain")
            self.assertEqual(send.call_count, 1)

    def test_background_worker_no_notifications_on_expiry(self):
        self.arm()
        with (
            patch.object(watch, "_queue") as send,
            patch.object(watch.time, "time", return_value=10**11),
        ):
            self.assertEqual(watch.run(self.b, "check-1")["status"], "expired")
            send.assert_not_called()

    def test_one_shot_incomplete_is_opt_in(self):
        self.arm(require=[self.out], notify_incomplete=True)
        with (
            patch.object(watch, "_queue", return_value={"status": "queued"}),
            patch.object(watch.time, "sleep"),
            patch.object(watch.time, "monotonic", side_effect=[0, 2]),
        ):
            self.assertEqual(watch.run(self.b, "check-1")["event"], "incomplete")

    def test_cli_warning_not_ack(self):
        with patch.object(watch.subprocess, "run") as call:
            call.return_value.returncode = 0
            call.return_value.stdout = f"Queued message {VS} for thread {DEST}."
            call.return_value.stderr = "Warning: could not resume"
            v = watch._queue(DEST, "test", False)
            self.assertTrue(v["warning"])
            self.assertEqual(v["status"], "queued")
            call.return_value.stdout = ""
            self.assertEqual(watch._queue(DEST, "test", False)["status"], "uncertain")

    def test_invalid_or_stopped(self):
        for name in ("../x", "a;b", "--", "", "a name"):
            with self.assertRaises(BridgeError):
                self.arm(name)
        self.arm()
        with self.assertRaises(BridgeError):
            self.arm()
        watch.stop(self.b, "check-1")
        self.assertEqual(watch.run(self.b, "check-1")["status"], "stopped")
        self.arm("check-3")
        self.b.enable("project", False)
        self.assertEqual(watch.run(self.b, "check-3")["status"], "disabled")

    def prepare_resume(self, reset=False, ack=True):
        self.turn["response"] = [{"kind": "confirmation", "title": "Continue to iterate?"}]
        if reset:
            self.turn["modelState"]["value"] = 3
            self.turn["response"] = []
            self.turn["result"] = {
                "errorDetails": {
                    "code": "failed",
                    "message": "[ECONNRESET]",
                    "responseIsIncomplete": True,
                }
            }
        self.save()
        self.out.write_text("partial")
        job = self.arm(require=[self.out], notify_incomplete=True)
        event = self.event(job)
        self.assertEqual(event, "failed" if reset else "incomplete")
        with patch.object(watch, "_queue", return_value={"status": "queued"}) as call:
            watch.deliver(self.b, job, self.b.status("demo"), event)
            code = re.search(r"--code ([a-f0-9]{32})", call.call_args.args[1])[1]
        env = patch.dict(os.environ, CODEX_THREAD_ID=DEST)
        env.start()
        self.addCleanup(env.stop)
        if ack:
            watch.acknowledge(self.b, "check-1", code)
        self.b.doctor = lambda key: {"status": "online"}
        self.msg = "TEST-1 Complete the report"
        self.next = dict(
            self.turn,
            requestId="turn2",
            timestamp=3000,
            message=self.msg,
            modelState={"value": 0},
            response=[],
        )

    def send_rpc(self, key, data, timeout):
        self.assertEqual(data["last"], "turn1")
        self.assertEqual(data["id"], VS)
        self.assertEqual(data["message"], self.msg)
        receipt = dict(
            workspace=key,
            id=VS,
            delivery=data["delivery"],
            hash=watch.digest(self.msg),
            previous="turn1",
            status="sent",
        )
        watch.write_json(self.b.home / key / "receipts" / (data["delivery"] + ".json"), receipt)
        return receipt

    def test_pause_with_files_reattaches_without_resending(self):
        self.prepare_resume()
        extra = self.root / "check.json"
        args = (self.b, "check-1", "check-2", self.msg)
        opts = dict(require=[extra], wait_history=0)
        with (
            patch.object(self.b, "_rpc", side_effect=self.send_rpc) as rpc,
            patch.object(watch, "launch", return_value={"status": "started"}) as launch,
        ):
            with self.assertRaisesRegex(BridgeError, "History pending"):
                resume(*args, **opts)
            self.save(self.next)
            result = resume(*args, **opts)
            self.assertEqual(result["request"], "turn2")
            child = resume(*args, **opts)
            self.assertEqual(child["require"], [str(self.out.resolve()), str(extra.resolve())])
            self.assertEqual(child["destination"], DEST)
            self.assertEqual(child["since"], 3000000000)
            self.assertTrue(child["notify_incomplete"])
            with self.assertRaises(BridgeError):
                resume(self.b, "check-1", "other", self.msg)
            self.assertEqual(rpc.call_count, 1)
            self.assertEqual(launch.call_count, 1)

    def test_resume_refuses_unacknowledged_or_different_thread(self):
        self.prepare_resume(ack=False)
        with self.assertRaisesRegex(BridgeError, "Acknowledge"):
            resume(self.b, "check-1", "next", self.msg)

    def test_resume_rejects_mismatches_and_other_confirmations(self):
        self.prepare_resume()
        args = (self.b, "check-1", "next", self.msg)
        with patch.object(self.b, "send") as send:
            with patch.dict(os.environ, CODEX_THREAD_ID=VS), self.assertRaises(BridgeError):
                resume(*args)
            with self.assertRaises(BridgeError):
                resume(*args[:-1], "TEST-11 different study")
            with self.assertRaises(BridgeError):
                resume(*args, retry_reset=True)
            self.turn["response"][-1]["title"] = "Allow this command?"
            self.save()
            with self.assertRaises(BridgeError):
                resume(*args)
            self.turn["response"][-1].update(title="Continue to iterate?", isUsed=True)
            self.save()
            with self.assertRaises(BridgeError):
                resume(*args)
            self.turn["response"][-1]["isUsed"] = False
            self.save(dict(self.turn, requestId="another"))
            with self.assertRaises(BridgeError):
                resume(*args)
            self.save()
            self.arm("competing")
            with self.assertRaisesRegex(BridgeError, "already active"):
                resume(*args)
            send.assert_not_called()

    def test_resume_stops_for_draft_or_model_change(self):
        self.prepare_resume()
        for fields in (
            {"inputState": {"inputText": "draft"}},
            {"inputState": {"attachments": [{}]}},
            {"pendingRequests": [{}]},
            {"requests": [dict(self.turn, modelId="m/b")]},
        ):
            self.save()
            obj = json.loads(self.file.read_text(encoding="utf-8"))
            obj["v"].update(fields)
            self.file.write_text(json.dumps(obj) + "\n", encoding="utf-8")
            with patch.object(self.b, "send") as send, self.assertRaises(BridgeError):
                resume(self.b, "check-1", "next", self.msg)
            send.assert_not_called()

    def test_reset_is_explicit_and_bound_to_error(self):
        self.prepare_resume(reset=True)
        args = (self.b, "check-1", "next", self.msg)
        with self.assertRaises(BridgeError):
            resume(*args)
        self.turn["result"]["errorDetails"]["message"] = "Quota exceeded"
        self.save()
        with self.assertRaises(BridgeError):
            resume(*args, retry_reset=True)
        self.turn["result"]["errorDetails"]["message"] = "[ECONNRESET]"
        self.save()

        def rpc(*a):
            receipt = self.send_rpc(*a)
            self.save(self.next)
            return dict(receipt, request_id="turn2")

        with (
            patch.object(self.b, "_rpc", side_effect=rpc),
            patch.object(watch, "launch", return_value={}),
        ):
            self.assertEqual(resume(*args, retry_reset=True)["request"], "turn2")

    def test_missing_receipt_never_reposts(self):
        self.prepare_resume()
        with patch.object(self.b, "_rpc", return_value={"status": "unknown"}) as rpc:
            for _ in range(2):
                with self.assertRaises(BridgeError):
                    resume(self.b, "check-1", "next", self.msg)
            self.assertEqual(rpc.call_count, 1)
