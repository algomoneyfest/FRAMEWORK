import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from vscode_bridge import Bridge, BridgeError
from vscode_bridge.store import reply

ONE = "01234567-abcd-4412-8899-012345678901"
TWO = "abcdef12-abcd-4412-8899-012345678901"


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "TEST_ONLY").touch()
        self.bridge = Bridge(self.root / "storage", self.root / "CodexVSCodeBridge/v1")
        self.ws = self.fixture("a", "demo", ONE)
        self.fixture("a", "demo", TWO)
        self.bridge.enable("demo")
        self.bridge.bind("first", ONE)

    def fixture(self, k, name, sid):
        d = self.bridge.storage / (k * 32)
        (d / "chatSessions").mkdir(parents=True, exist_ok=True)
        (d / "workspace.json").write_text(
            json.dumps({"workspace": (self.root / (name + ".code-workspace")).as_uri()})
        )
        record = {
            "sessionId": sid,
            "customTitle": "Investigación",
            "requests": [
                {
                    "requestId": "request_" + sid,
                    "modelId": "m/a",
                    "modelState": {"value": 1, "completedAt": 1000},
                    "message": {"text": "previo"},
                    "response": [{"kind": "thinking", "value": "privado"}, {"value": "visible"}],
                }
            ],
        }
        (d / "chatSessions" / (sid + ".jsonl")).write_text(
            json.dumps({"kind": 0, "v": record}) + "\n", encoding="utf-8"
        )
        return d

    def append(self, entry):
        with (self.ws / "chatSessions" / (ONE + ".jsonl")).open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def test_names_and_id_collisions(self):
        self.fixture("b", "otro", ONE)
        with self.assertRaises(BridgeError):
            self.bridge.status(ONE)
        self.assertEqual(self.bridge.status("first")["workspace"], "demo")
        self.assertEqual(self.bridge.status("otro:" + ONE)["workspace"], "otro")
        self.assertEqual(len(self.bridge.list_threads(search="Investigación")), 3)
        with self.assertRaises(BridgeError):
            self.bridge.bind("first", TWO)
        with self.assertRaises(BridgeError):
            self.bridge.send_many({"first": "hola", "demo:" + ONE: "hola2"})

    def test_visible_content(self):
        self.assertEqual(self.bridge.result("first")["text"], "visible")
        self.assertEqual(
            reply({"response": [{"kind": "toolInvocationSerialized", "value": "no"}, "texto"]}),
            "texto",
        )
        self.assertEqual(reply({"response": [{"value": "no"}], "hiddenFromTranscript": True}), "")

    def test_replay_and_busy(self):
        self.append(
            {"kind": 2, "k": ["requests", 0, "response"], "i": 1, "v": [{"value": "actualizado"}]}
        )
        self.append({"kind": 1, "k": ["requests", 0, "modelState"], "v": {"value": 0}})
        self.assertEqual(self.bridge.result("first")["text"], "actualizado")
        self.assertEqual(self.bridge.status("first")["state"], "running")
        with self.assertRaises(BridgeError):
            self.bridge.send("first", "nuevo")

    def test_draft(self):
        self.append({"kind": 1, "k": ["inputState"], "v": {"inputText": "borrador"}})
        with self.assertRaises(BridgeError):
            self.bridge.send("first", "prueba")

    def test_preconditions(self):
        with self.assertRaises(BridgeError):
            self.bridge.send("first", "previo")
        with self.assertRaises(BridgeError):
            self.bridge.send("first", "otro", expected="wrong")
        with self.assertRaises(BridgeError):
            self.bridge.send("first", "/new")
        with self.assertRaises(BridgeError):
            self.bridge.send("first", "hola", delivery="../../bad")
        self.bridge.enable("demo", False)
        with self.assertRaises(BridgeError):
            self.bridge.send("first", "algo")

    def test_timeout(self):
        self.assertEqual(self.bridge.send("first", "prueba", timeout=1)["status"], "unknown")
        self.assertFalse(list(self.bridge.home.rglob("ask-*")))

    @unittest.skipUnless(os.name == "nt" and shutil.which("node"), "VS Code Windows")
    def test_loopback_multithread(self):
        process = subprocess.Popen(
            ["node", str(Path(__file__).with_name("host.js")), str(self.root), ONE]
        )
        try:
            b = self.bridge
            self.assertTrue(b.probe("first", timeout=6)["matches"])
            self.assertFalse(b.probe(TWO, timeout=6)["matches"])
            wrong = b.send(TWO, "no enviar sin seleccionar", timeout=6)
            self.assertEqual(wrong["status"], "rejected")
            self.assertFalse((self.root / "events").exists())
            jobs = {"first": "Línea 1\ncálculo de €", "demo:" + TWO: "otro trabajo"}
            result = b.send_many(jobs, select=True, batch_id="batch_001", timeout=6)
            self.assertEqual([r["status"] for r in result.values()], ["sent", "sent"])
            b.send_many(jobs, select=True, batch_id="batch_001", timeout=6)
            with self.assertRaises(BridgeError):
                b.send("first", "mensaje cambiado", delivery=result["first"]["delivery"])
            events = [
                json.loads(line)
                for line in (self.root / "events").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(
                [(e["current"], e["input"]) for e in events if e["op"] == "send"],
                list(zip([ONE, TWO], jobs.values())),
            )
            for file in b.home.rglob("*"):
                if file.is_file():
                    self.assertNotIn("otro trabajo", file.read_text(encoding="utf-8"))
        finally:
            process.terminate()
            process.wait(timeout=5)
