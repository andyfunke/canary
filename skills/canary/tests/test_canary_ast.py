"""Evaluation-order, durable transaction and reciprocal provenance controls."""
import ast
import base64
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from canary import Canary, canonical, instrument_ast

AUTHORITY = hashlib.sha256(b"frozen AST example source").hexdigest()
REVISION = hashlib.sha256(b"frozen AST revision").hexdigest()


def site(node, identifier):
    return {"id": identifier, "line": node.lineno, "col": node.col_offset,
            "end_line": node.end_lineno, "end_col": node.end_col_offset}


class CanaryASTControls(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "run"
        self.canary = Canary(self.directory, AUTHORITY, "ast-run")

    def register(self, identifier, value, multiplicity=1):
        self.canary.declare("handler", "input", site=identifier,
                            revision=REVISION, multiplicity=multiplicity)
        self.canary.register_attempt("handler", 1,
                                     {"input": hashlib.sha256(canonical(value)).hexdigest()},
                                     revision=REVISION, fence="lease")

    def test_load_repetitions_and_side_effecting_call_are_observed_once_each(self):
        source = (
            "counter = []\n"
            "def next_value():\n"
            "    counter.append('called')\n"
            "    return 7\n"
            "x = 7\n"
            "def read():\n"
            "    return x\n"
            "result = (read(), read(), next_value())\n")
        tree = ast.parse(source)
        load = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.Name) and node.id == "x" and isinstance(node.ctx, ast.Load))
        call = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "next_value")
        self.canary.declare("handler", "input", site="x-load", revision=REVISION, multiplicity=2)
        self.canary.declare("handler", "input", site="next-call", revision=REVISION, multiplicity=1)
        self.canary.register_attempt("handler", 1,
                                     {"input": hashlib.sha256(canonical(7)).hexdigest()},
                                     revision=REVISION, fence="lease")
        ordinals = {}
        def observe(identifier, value):
            ordinals[identifier] = ordinals.get(identifier, 0) + 1
            return self.canary.capture_value("handler", "input", 1, value,
                ordinal=ordinals[identifier], fence="lease", site=identifier)
        code, uncovered = instrument_ast(source, [site(load, "x-load"), site(call, "next-call")])
        self.assertEqual(uncovered, [])
        plain, observed = {}, {"__canary_read__": observe}
        exec(source, plain)
        exec(code, observed)
        self.assertEqual(plain["result"], observed["result"])
        self.assertEqual(plain["counter"], ["called"])
        self.assertEqual(observed["counter"], plain["counter"])
        self.assertEqual(ordinals, {"x-load": 2, "next-call": 1})
        rows = {r["site"]: r for r in self.canary.matrix()}
        self.assertEqual(rows["x-load"]["actual_count"], 2)
        self.assertEqual(rows["next-call"]["actual_count"], 1)

    def test_read_survives_later_failure_and_failed_expression_does_not_fire(self):
        source = (
            "def consume(): return 7\n"
            "def crash(): raise LookupError('original expression')\n"
            "def handler():\n"
            "    previous = consume()\n"
            "    return crash()\n"
            "handler()\n")
        tree = ast.parse(source)
        calls = {node.func.id: node for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.canary.declare("handler", "input", site="consume", revision=REVISION)
        self.canary.declare("handler", "input", site="crash", revision=REVISION)
        self.canary.register_attempt("handler", 1,
                                     {"input": hashlib.sha256(canonical(7)).hexdigest()},
                                     revision=REVISION, fence="lease")
        def observe(identifier, value):
            return self.canary.capture_value("handler", "input", 1, value,
                                             fence="lease", site=identifier)
        code, gaps = instrument_ast(source, [site(calls["consume"], "consume"), site(calls["crash"], "crash")])
        self.assertEqual(gaps, [])
        with self.assertRaisesRegex(LookupError, "original expression"):
            exec(code, {"__canary_read__": observe})
        self.canary = Canary(self.directory, AUTHORITY, "ast-run")
        rows = {r["site"]: r for r in self.canary.matrix()}
        self.assertEqual(rows["consume"]["actual_count"], 1)
        self.assertEqual(rows["crash"]["actual_count"], 0)
        self.assertFalse(rows["crash"]["qualified"])

    def test_unsafe_annotation_pattern_and_formatted_value_are_explicit_gaps(self):
        cases = [
            ("from __future__ import annotations\ndef f(x:int): return x\n",
             lambda node: isinstance(node, ast.Name) and node.id == "int"),
            ("match 1:\n    case 1: result = 7\n",
             lambda node: isinstance(node, ast.MatchValue)),
            ("x = 7\nresult = f'{x}'\n", lambda node: isinstance(node, ast.FormattedValue)),
        ]
        for source, predicate in cases:
            with self.subTest(source=source):
                tree = ast.parse(source)
                target = next(n for n in ast.walk(tree) if predicate(n))
                if isinstance(target, ast.MatchValue):
                    target = target.value  # Literal pattern cannot be a Call expression.
                code, gaps = instrument_ast(source, [site(target, "unsafe"),
                    {"id": "absent", "line": 99, "col": 0, "end_line": 99, "end_col": 1}])
                self.assertEqual(set(gaps), {"unsafe", "absent"})
                before, after = {}, {"__canary_read__": lambda *_: self.fail("unsafe site observed")}
                exec(source, before)
                exec(code, after)
                if "result" in before:
                    self.assertEqual(before["result"], after["result"])
                if "f" in before:
                    self.assertEqual(before["f"].__annotations__, after["f"].__annotations__)

    def test_outbox_replay_and_receipt_trace_recover_current_exact_linkage(self):
        self.register("actual", 7)
        raw = canonical(7)
        receipt = self.canary.observe_read("handler", "input", 1, raw, site="actual", fence="lease")
        row = self.canary.matrix()[0]
        self.canary.qualify(receipt, independent_witness="actual fixture", effect_pass=True,
                            forbidden_absence=True)
        pending = self.canary.pending_outbox()
        read_events = [item for item in pending if item["payload"]["kind"] == "raw-read"]
        self.assertEqual(len(read_events), 1)
        read_key = read_events[0]["key"]
        self.canary = Canary(self.directory, AUTHORITY, "ast-run")
        self.assertEqual(self.canary.pending_outbox(), pending)
        delivered_again = self.canary.observe_read("handler", "input", 1, raw, site="actual", fence="lease")
        self.assertEqual(delivered_again, receipt)
        self.assertEqual(self.canary.pending_outbox(), pending)
        self.canary.acknowledge(read_key)
        self.canary = Canary(self.directory, AUTHORITY, "ast-run")
        self.assertNotIn(read_key, [item["key"] for item in self.canary.pending_outbox()])
        trace = self.canary.trace(receipt)
        self.assertTrue(any(item["key"] == row["placement_key"] for item in trace["placements"]))
        self.assertTrue(any(item["occurrence_key"] == row["occurrence_key"] for item in trace["occurrences"]))
        self.assertEqual(base64.b64decode(trace["reads"][0]["raw_base64"]), raw)
        self.assertTrue(trace["judgments"][0]["qualified"])


if __name__ == "__main__":
    unittest.main()
