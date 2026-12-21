"""Exact currently pinned placement revision controls."""
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from canary import Canary


class CanaryRevisionControls(unittest.TestCase):
    def test_placement_amendment_reopens_old_receipt_without_new_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            canary = Canary(Path(temp) / "run", "same-authority", "same-run")
            raw = b"approved input"
            first = canary.declare("reader", "producer", revision="AST-v1")
            canary.register_attempt("reader", 1, {"producer": sha256(raw).hexdigest()},
                                   revision="AST-v1", fence="lease")
            receipt = canary.observe_read("reader", "producer", 1, raw, fence="lease")
            self.assertTrue(canary.qualify(receipt, independent_witness="verified old effect",
                                           effect_pass=True, forbidden_absence=True))
            before = canary.matrix()[0]
            self.assertTrue(before["qualified"])
            same_key = canary.declare("reader", "producer", revision="AST-v2")
            self.assertEqual(first, same_key)
            self.assertFalse(canary.qualify(receipt, independent_witness="late verifier",
                                            effect_pass=True, forbidden_absence=True))
            after = canary.matrix()[0]
            self.assertFalse(after["qualified"])
            self.assertEqual(after["disposition"], "stale")
            self.assertEqual(after["observations"][0]["receipt"], receipt)
            canary.register_attempt("reader", 2, {"producer": sha256(raw).hexdigest()},
                                    revision="AST-v2", fence="corrected-lease")
            current = canary.observe_read("reader", "producer", 2, raw, fence="corrected-lease")
            self.assertNotEqual(current, receipt)
            self.assertTrue(canary.qualify(current, independent_witness="verified current effect",
                                           effect_pass=True, forbidden_absence=True))
            self.assertTrue(canary.matrix()[0]["qualified"])


if __name__ == "__main__":
    unittest.main()
