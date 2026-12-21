"""Independent controls derived from SPOOL-ALGORITHM.md sections 2, 4–7.

Exercise the observer at actual read, delivery, reconciliation and restart
boundaries. These fixtures are synthetic; they do not claim native RHA credit.
"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from canary import Canary


AUTHORITY = hashlib.sha256(b"independent synthetic authority").hexdigest()
REVISION = hashlib.sha256(b"frozen source AST revision").hexdigest()
PAYLOAD = b"\x00exact\r\nraw\xff"
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()


class CanaryControls(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "run"
        self.canary = Canary(self.directory, AUTHORITY, "fixture-run")

    def restart(self):
        self.canary = Canary(self.directory, AUTHORITY, "fixture-run")

    def declare(self, consumer="receiver", producer="sender", **options):
        settings = {"revision": REVISION}
        settings.update(options)
        return self.canary.declare(consumer, producer, **settings)

    def admit(self, consumer="receiver", producer="sender", attempt=1, **options):
        settings = {"fence": "lease-current", "revision": REVISION}
        settings.update(options)
        self.canary.register_attempt(consumer, attempt, {producer: PAYLOAD_SHA}, **settings)

    def read(self, consumer="receiver", producer="sender", attempt=1, raw=PAYLOAD, **options):
        settings = {"fence": "lease-current"}
        settings.update(options)
        return self.canary.observe_read(consumer, producer, attempt, raw, **settings)

    def qualify(self, receipt, positive=True, absence=True):
        return self.canary.qualify(receipt, independent_witness="independent receiver fixture",
                                   effect_pass=positive, forbidden_absence=absence)

    def matrix(self, **condition):
        rows = self.canary.matrix(**condition)
        if isinstance(rows, dict):
            rows = rows["rows"]
        return rows

    def row(self, consumer="receiver", producer="sender", **condition):
        rows = [row for row in self.matrix(**condition)
                if row.get("consumer") == consumer and row.get("producer") == producer]
        self.assertTrue(rows, f"Expected placement {producer} -> {consumer} omitted")
        return rows[-1]

    def test_prospective_coverage_and_transport_is_not_consumption(self):
        self.declare()
        self.declare("silent", "other")
        self.admit()
        receipt = self.read(kind="transport")
        try:
            self.qualify(receipt)
        except (ValueError, PermissionError, KeyError):
            pass
        row = self.row()
        self.assertFalse(row["observed"])
        self.assertFalse(row["qualified"])
        self.assertTrue(row["transport_only"])
        missing = self.row("silent", "other")
        self.assertFalse(missing["observed"])
        self.assertFalse(missing["qualified"])

    def test_read_and_independent_effect_are_separate(self):
        self.declare()
        self.admit()
        receipt = self.read()
        row = self.row()
        self.assertTrue(row["observed"])
        self.assertFalse(row["qualified"])
        self.qualify(receipt, positive=True, absence=False)
        self.assertFalse(self.row()["qualified"])
        # A different independent qualified crossing, not re-labelling the first read.
        self.declare("safe", "sender")
        self.admit("safe", "sender")
        receipt2 = self.read("safe", "sender")
        self.qualify(receipt2)
        self.assertTrue(self.row("safe", "sender")["qualified"])

    def test_duplicate_delivery_is_idempotent_but_distinct_actual_ordinals_matter(self):
        self.declare(multiplicity=2)
        self.admit()
        first = self.read(ordinal=1)
        self.qualify(first)
        self.restart()
        replay = self.read(ordinal=1)
        self.assertEqual(first, replay)
        self.assertFalse(self.row()["qualified"], "replayed first ordinal satisfied a two-read contract")
        second = self.read(ordinal=2)
        self.assertNotEqual(first, second)
        self.qualify(second)
        self.assertTrue(self.row()["qualified"])
        # A genuine third ordinal is an overrun, not a retry of the second delivery.
        third = self.read(ordinal=3)
        self.assertNotEqual(second, third)
        self.qualify(third)
        self.assertFalse(self.row()["qualified"], "prohibited extra read was accepted")

    def test_wrong_value_reader_fence_and_stale_attempt_are_not_current_witnesses(self):
        self.declare()
        self.admit()
        good = self.read()
        self.qualify(good)
        self.assertTrue(self.row()["qualified"])
        self.admit(attempt=2, fence="lease-new")
        for kwargs in (
            {"attempt": 1},
            {"attempt": 2, "fence": "lease-old"},
            {"attempt": 2, "fence": "lease-new", "reader": "imposter"},
            {"attempt": 2, "fence": "lease-new", "raw": b"changed bytes"},
        ):
            try:
                invalid = self.read(**kwargs)
                self.qualify(invalid)
            except (ValueError, PermissionError, KeyError):
                pass
        row = self.row(attempts={"receiver": 2})
        self.assertFalse(row["qualified"], "stale or invalid observer evidence qualified current attempt")

    def test_unexpected_events_are_retained_without_inventing_expected_placement(self):
        self.declare()
        self.admit()
        self.admit("ghost", "alien")
        try:
            unexpected = self.read("ghost", "alien")
            self.qualify(unexpected)
        except (ValueError, PermissionError, KeyError):
            pass
        rows = self.matrix()
        unexpected = [x for x in rows if x.get("consumer") == "ghost" or x.get("producer") == "alien"]
        self.assertTrue(unexpected, "unexpected actual activity disappeared from matrix")
        self.assertFalse(any(row.get("qualified", False) for row in unexpected))

    def test_guard_exclusion_and_blockage_stay_distinct_from_missing(self):
        self.declare("due", "source")
        self.declare("excluded", "source", guard="excluded")
        self.declare("blocked", "failed-source", guard="blocked")
        rows = self.matrix(states={"failed-source": "failed", "blocked": "blocked", "due": "due", "excluded": "excluded"})
        def disposition(consumer):
            row = next(item for item in rows if item.get("consumer") == consumer)
            return str(row.get("disposition", row.get("status", row.get("state")))).lower()
        self.assertNotEqual(disposition("due"), disposition("excluded"))
        self.assertNotEqual(disposition("due"), disposition("blocked"))
        self.assertNotEqual(disposition("excluded"), disposition("blocked"))

    def test_recursive_added_placement_does_not_erase_parent_or_prior_receipt(self):
        parent = self.declare("root", "source")
        self.admit("root", "source")
        receipt = self.read("root", "source")
        self.qualify(receipt)
        child = self.declare("root/child/1", "root", metadata={"parent": parent})
        self.assertNotEqual(parent, child)
        self.restart()
        self.assertTrue(self.row("root", "source")["qualified"])
        self.assertFalse(self.row("root/child/1", "root")["qualified"])
        self.assertEqual(parent, self.declare("root", "source"))

    def test_exact_raw_receipts_and_stable_supergit_identity_survive_restart(self):
        placement = self.declare()
        self.admit()
        receipt = self.read()
        before = self.matrix()
        self.restart()
        self.assertEqual(placement, self.declare())
        self.assertEqual(receipt, self.read())
        self.assertEqual(before, self.matrix())
        # The durable observation must expose the exact digest and retained value.
        # A JSON or SQLite registry can store receipt bytes differently.
        files = [p for p in self.directory.rglob("*") if p.is_file()]
        self.assertTrue(files)
        contents = [p.read_bytes() for p in files]
        self.assertTrue(any(PAYLOAD_SHA.encode("ascii") in raw or PAYLOAD_SHA in p.name
                            for p, raw in zip(files, contents)), "exact raw value digest missing")
        encoded = json.dumps(before, sort_keys=True)
        self.assertIn("canary:", encoded, "Supergit semantic key missing from matrix")


if __name__ == "__main__":
    unittest.main()
