"""Independent binding and exact durable export controls for Canary."""
import ast
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from canary import Canary, canonical, prepare_ast

AUTH = sha256(b"binding fixture admitted authority").hexdigest()


class CanaryBindingControls(unittest.TestCase):
    def test_prepare_declares_independent_sites_then_captures_real_expression_once(self):
        source = (
            "results = []\n"
            "def produce():\n"
            "    results.append('one effect')\n"
            "    return 7\n"
            "def consume():\n"
            "    return produce()\n"
            "value = (consume(), consume())\n")
        tree = ast.parse(source)
        call = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "produce")
        claims = [
            {"id": "real-call", "line": call.lineno, "col": call.col_offset,
             "end_line": call.end_lineno, "end_col": call.end_col_offset,
             "consumer": "consume", "producer": "produce",
             "expected_digest": sha256(canonical(7)).hexdigest(), "multiplicity": 2},
            {"id": "unobservable", "line": 99, "col": 0, "end_line": 99, "end_col": 2,
             "consumer": "consume", "producer": "unknown",
             "expected_digest": sha256(canonical(7)).hexdigest(), "multiplicity": 1},
        ]
        with tempfile.TemporaryDirectory() as temp:
            observer = Canary(Path(temp) / "evidence", AUTH, "binding")
            code, callback, gaps = prepare_ast(observer, source, claims, attempt=1, fence="lease")
            self.assertEqual(gaps, ["unobservable"])
            before = {row["site"]: row for row in observer.matrix()}
            self.assertEqual(set(before), {"real-call", "unobservable"})
            self.assertEqual(before["real-call"]["expected_count"], 2)
            self.assertEqual(before["real-call"]["actual_count"], 0)
            self.assertEqual(before["unobservable"]["disposition"], "unknown")
            env = {"__canary_read__": callback}
            plain = {}
            exec(source, plain)
            exec(code, env)
            self.assertEqual(env["value"], plain["value"])
            self.assertEqual(env["results"], ["one effect", "one effect"])
            rows = {row["site"]: row for row in observer.matrix()}
            self.assertEqual(rows["real-call"]["actual_count"], 2)
            self.assertFalse(rows["real-call"]["qualified"])
            for observation in rows["real-call"]["observations"]:
                self.assertTrue(observer.qualify(observation["receipt"],
                                independent_witness="verified real fixture output",
                                effect_pass=True, forbidden_absence=True))
            after = {row["site"]: row for row in observer.matrix()}
            self.assertTrue(after["real-call"]["qualified"])
            self.assertEqual(after["unobservable"]["disposition"], "unknown")
            self.assertFalse(after["unobservable"]["qualified"])

    def make_registry(self, root):
        observer = Canary(root, AUTH, "flush")
        observer.declare("reader", "producer", revision="source")
        raw = b"exact\r\nvalue"
        observer.register_attempt("reader", 1, {"producer": sha256(raw).hexdigest()},
                                  revision="source", fence="lease")
        receipt = observer.observe_read("reader", "producer", 1, raw, fence="lease")
        observer.qualify(receipt, independent_witness="fixture", effect_pass=True, forbidden_absence=True)
        return observer

    def test_exact_outbox_flush_and_idempotent_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_registry(root / "registry")
            pending = {item["key"]: canonical(item["payload"]) for item in observer.pending_outbox()}
            destination = root / "export"
            observer.flush(destination)
            files = {path.stem: path.read_bytes() for path in destination.glob("*.json")}
            raw_files = {path.stem: path.read_bytes() for path in (destination / "raw").glob("*.bin")}
            literal = b"exact\r\nvalue"
            self.assertEqual(raw_files, {sha256(literal).hexdigest(): literal})
            self.assertEqual(files, pending)
            self.assertTrue(all(sha256(raw).hexdigest() == key for key, raw in files.items()))
            self.assertEqual(observer.pending_outbox(), [])
            observer = Canary(root / "registry", AUTH, "flush")
            observer.flush(destination)
            replay = {path.stem: path.read_bytes() for path in destination.glob("*.json")}
            self.assertEqual(replay, pending)
            replay_raw = {path.stem: path.read_bytes() for path in (destination / "raw").glob("*.bin")}
            self.assertEqual(replay_raw, raw_files)

    def test_conflicting_destination_receipt_remains_pending_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_registry(root / "registry")
            # Discover the exact export file naming using a separate identical registry;
            # no implementation-specific extension or directory layout is assumed.
            reference = self.make_registry(root / "reference")
            reference.flush(root / "reference-export")
            original = observer.pending_outbox()[0]
            key = original["key"]
            example = next(path for path in (root / "reference-export").rglob("*")
                           if path.is_file() and path.stem == key)
            destination = root / "export"
            conflict = destination / example.relative_to(root / "reference-export")
            conflict.parent.mkdir(parents=True)
            conflict.write_bytes(b"conflicting existing bytes")
            try:
                observer.flush(destination)
            except (ValueError, OSError, RuntimeError):
                pass
            self.assertEqual(conflict.read_bytes(), b"conflicting existing bytes")
            self.assertIn(key, [item["key"] for item in observer.pending_outbox()])
            observer = Canary(root / "registry", AUTH, "flush")
            self.assertIn(key, [item["key"] for item in observer.pending_outbox()])

    def test_conflicting_raw_sidecar_holds_exact_pending_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_registry(root / "registry")
            pending = observer.pending_outbox()
            read = next(item for item in pending if item["payload"]["kind"] == "raw-read")
            literal = b"exact\r\nvalue"
            key = read["key"]
            raw_digest = sha256(literal).hexdigest()
            self.assertEqual(read["payload"]["data"]["receipt_sha256"], raw_digest)
            destination = root / "export"
            conflict = destination / "raw" / (raw_digest + ".bin")
            conflict.parent.mkdir(parents=True)
            conflict.write_bytes(b"conflicting raw bytes")
            with self.assertRaises((ValueError, OSError, RuntimeError)):
                observer.flush(destination)
            self.assertEqual(conflict.read_bytes(), b"conflicting raw bytes")
            self.assertFalse((destination / (key + ".json")).exists())
            self.assertIn(key, [item["key"] for item in observer.pending_outbox()])
            observer = Canary(root / "registry", AUTH, "flush")
            self.assertIn(key, [item["key"] for item in observer.pending_outbox()])

    def test_guard_actual_read_remains_observed_without_qualification(self):
        with tempfile.TemporaryDirectory() as temp:
            observer = Canary(Path(temp) / "registry", AUTH, "guards")
            raw = b"actual input"
            for guard in ("unknown", "excluded"):
                observer.declare(guard, "producer", guard=guard, revision="source")
                observer.register_attempt(guard, 1, {"producer": sha256(raw).hexdigest()},
                                          revision="source", fence="lease")
                receipt = observer.observe_read(guard, "producer", 1, raw, fence="lease")
                self.assertFalse(observer.qualify(receipt, independent_witness="observed effect",
                                                 effect_pass=True, forbidden_absence=True))
            matrix = {item["consumer"]: item for item in observer.matrix()}
            self.assertTrue(matrix["unknown"]["observed"])
            self.assertFalse(matrix["unknown"]["qualified"])
            self.assertEqual(matrix["unknown"]["disposition"], "unknown")
            self.assertTrue(matrix["excluded"]["observed"])
            self.assertFalse(matrix["excluded"]["qualified"])
            self.assertEqual(matrix["excluded"]["disposition"], "unexpected")


if __name__ == "__main__":
    unittest.main()
