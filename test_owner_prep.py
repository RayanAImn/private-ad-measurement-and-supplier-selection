"""Check owner-side preparation against Member 1's plaintext oracle (reference.prepare)."""
import unittest
from reference import ROOT, load_inputs, measure, prepare
from owner_prep import (PrepError, flatten, platform_input, prepare_platform,
                        prepare_retailer, retailer_input)


def row(day, token, amount, sku="CAMPUS-01"):
    return {"date": day, "token": token, "sku": sku, "amount": amount}


class OwnerPrepTests(unittest.TestCase):
    def setUp(self):
        self.m, self.p, self.r, _ = load_inputs(ROOT / "fixtures")

    def both(self, c):
        cfg = self.m["campaigns"][c]
        return (prepare_platform(self.p["exposures"][c]),
                prepare_retailer(self.r["transactions"], self.m["sku"], cfg["start"], cfg["end"]))

    def oracle(self, c):
        return prepare(self.p["exposures"][c], self.r["transactions"], self.m["sku"], self.m["campaigns"][c])

    def test_matches_oracle_layout(self):
        for c in "AB":
            self.assertEqual(self.both(c), self.oracle(c))

    def test_expected_measures(self):
        self.assertEqual(measure(*self.both("A")), (18, 145000))
        self.assertEqual(measure(*self.both("B")), (23, 185000))

    def test_active_row_counts(self):
        for c, (np, nr) in {"A": (19, 19), "B": (24, 23)}.items():
            plat, ret = self.both(c)
            self.assertEqual((sum(a for a, _ in plat), sum(a for a, _, _ in ret)), (np, nr))

    def test_duplicate_exposures_count_once(self):
        self.assertEqual(prepare_platform([5, 5, 5, 3])[:3], [(1, 3), (1, 5), (0, 0)])

    def test_repeat_purchase_refund_and_cap(self):
        ledger = [row("2026-11-01", 7, 60000), row("2026-11-02", 7, 60000),   # capped
                  row("2026-11-02", 8, 500), row("2026-11-03", 8, -900),      # floored at 0, still a buyer
                  row("2026-11-03", 9, -100),                                 # refund only: not a buyer
                  row("2026-10-31", 10, 100), row("2026-11-03", 11, 100, "OTHER")]  # out of window / sku
        out = prepare_retailer(ledger, "CAMPUS-01", "2026-11-01", "2026-11-07")
        self.assertEqual(out[:3], [(1, 7, 100000), (1, 8, 0), (0, 0, 0)])
        self.assertEqual(len(out), 128)

    def test_window_is_inclusive(self):
        ledger = [row("2026-11-01", 1, 10), row("2026-11-07", 2, 20), row("2026-11-08", 3, 30)]
        self.assertEqual(prepare_retailer(ledger, "CAMPUS-01", "2026-11-01", "2026-11-07")[:3],
                         [(1, 1, 10), (1, 2, 20), (0, 0, 0)])

    def test_padding_is_zero(self):
        plat, ret = self.both("A")
        self.assertTrue(all(r == (0, 0) for r in plat[19:]))
        self.assertTrue(all(r == (0, 0, 0) for r in ret[19:]))

    def test_capacity_and_range_errors(self):
        self.assertEqual(len(prepare_platform(range(1, 65))), 64)
        with self.assertRaises(PrepError):
            prepare_platform(range(1, 66))
        with self.assertRaises(PrepError):
            prepare_platform([0])
        with self.assertRaises(PrepError):
            prepare_retailer([row("2026-11-01", t, 1) for t in range(1, 130)], "CAMPUS-01", "2026-11-01", "2026-11-07")

    def test_binding_and_flat_layout(self):
        self.assertEqual(len(flatten(platform_input(self.m, self.p))), 2 * 64 * 2)
        self.assertEqual(len(flatten(retailer_input(self.m, self.r))), 2 * 128 * 3)
        self.r["run_id"] = "other"
        with self.assertRaises(PrepError):
            retailer_input(self.m, self.r)


if __name__ == "__main__":
    unittest.main()
