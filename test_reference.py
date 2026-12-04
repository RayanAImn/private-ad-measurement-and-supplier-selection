import json
import unittest
from reference import ROOT, SUPPLIERS, best_order, evaluate, load_inputs, measure, prepare


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.m, self.p, self.r, self.q = load_inputs(ROOT / "fixtures")

    def run_case(self):
        return evaluate(self.m, self.p, self.r, self.q)

    def test_baseline_and_losing_plan(self):
        self.assertEqual(self.run_case(), json.loads((ROOT / "expected/baseline.json").read_text()))
        self.assertEqual(best_order(60, self.q), (121000, (25, 35, 0)))

    def test_release_boundary(self):
        self.p["exposures"]["A"] = list(range(1, 10))
        out = self.run_case()
        self.assertEqual(out["marketing"]["A"], {"state": "SUPPRESSED"})
        self.assertEqual(out["procurement"]["campaign"], "B")
        self.p["exposures"]["A"].append(10)
        self.assertEqual(self.run_case()["marketing"]["A"]["count"], 10)

    def test_padding_cap_and_overlap(self):
        for c, expected in [('A',(18,145000)), ('B',(23,185000))]:
            slots = prepare(self.p["exposures"][c], self.r["transactions"], self.m["sku"], self.m["campaigns"][c])
            self.assertEqual(tuple(map(len,slots)), (64,128))
            self.assertEqual(measure(*slots), expected)

    def test_shipping_and_lexicographic_tie(self):
        for quote in self.q:
            quote.update(price=100, shipping=50, stock=2)
        self.assertEqual(best_order(2,self.q), (250,(0,0,2)))

    def test_zero_stock(self):
        for quote in self.q:
            quote["stock"] = 0
        out = self.run_case()
        self.assertEqual(out["procurement"], {"state":"NO_RECOMMENDATION"})
        self.assertTrue(all(out[s] == {"quantity":0} for s in SUPPLIERS))

    def test_zero_and_negative_scores(self):
        self.m["campaigns"]["A"]["ad_cost"] = 64000
        self.m["campaigns"]["B"]["ad_cost"] = 64001
        self.assertEqual(self.run_case()["procurement"], {"state":"NO_RECOMMENDATION"})

    def test_equal_positive_score(self):
        self.m["campaigns"]["A"]["ad_cost"] = 25000
        self.assertEqual(self.run_case()["procurement"]["campaign"], "A")

    def test_oversized_distinct_input(self):
        self.p["exposures"]["A"] = list(range(1,66))
        with self.assertRaises(ValueError):
            self.run_case()

    def test_missing_quote_and_wrong_binding(self):
        self.q.pop()
        with self.assertRaises(ValueError):
            self.run_case()
        self.q = load_inputs(ROOT / "fixtures")[3]
        self.q[0]["sku"] = "OTHER"
        with self.assertRaises(ValueError):
            self.run_case()


if __name__ == "__main__":
    unittest.main()
