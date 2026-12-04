"""Member 3 tests: the MPC selection algorithm (plaintext mirror) against reference.py."""
import copy
import random
import unittest

import select_sim
from clients.select_client import parse_procurement
from reference import ROOT, SUPPLIERS, best_order, evaluate, load_inputs, measure, prepare
from supplier_prep import PrepError, public_params, supplier_input


def mpc_views(m, p, r, q):
    """What procurement and each supplier would receive from campus_psi + campus_select."""
    measures = {}
    for c in ("A", "B"):
        count, spend = measure(*prepare(p["exposures"][c], r["transactions"], m["sku"], m["campaigns"][c]))
        measures[c] = {"spend": spend, "eligible": int(count >= 10)}
    qa, qb, ada, adb = public_params(m)
    quotes = [{"price": x["price"], "stock": x["stock"], "shipping": x["shipping"]} for x in q]
    raw, awards = select_sim.run(measures, quotes, {"A": qa, "B": qb}, {"A": ada, "B": adb})
    views = {"procurement": parse_procurement(raw)}
    views.update({s: {"quantity": n} for s, n in zip(SUPPLIERS, awards)})
    return views


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.m, self.p, self.r, self.q = load_inputs(ROOT / "fixtures")

    def assert_matches_reference(self):
        expected = evaluate(self.m, self.p, self.r, self.q)
        actual = mpc_views(self.m, self.p, self.r, self.q)
        for role in ("procurement",) + SUPPLIERS:
            self.assertEqual(actual[role], expected[role], role)
        return actual

    def test_srs_baseline(self):
        out = self.assert_matches_reference()
        self.assertEqual(out["procurement"]["allocation"], {"S1": 25, "S2": 15, "S3": 0})
        self.assertEqual(out["procurement"]["landed_cost"], 81000)

    def test_losing_plan_b(self):
        plan = select_sim.best_plan(self.q, 60)
        self.assertEqual((plan["cost"], plan["x1"], plan["x2"], plan["x3"], plan["feasible"]),
                         (121000, 25, 35, 0, 1))

    def test_a_suppressed_b_wins(self):
        self.p["exposures"]["A"] = list(range(1, 10))
        self.assertEqual(self.assert_matches_reference()["procurement"]["campaign"], "B")

    def test_zero_stock_no_recommendation(self):
        for quote in self.q:
            quote["stock"] = 0
        out = self.assert_matches_reference()
        self.assertEqual(out["procurement"], {"state": "NO_RECOMMENDATION"})

    def test_equal_positive_score_picks_a(self):
        self.m["campaigns"]["A"]["ad_cost"] = 25000
        self.assertEqual(self.assert_matches_reference()["procurement"]["campaign"], "A")

    def test_zero_and_negative_scores(self):
        self.m["campaigns"]["A"]["ad_cost"] = 64000
        self.m["campaigns"]["B"]["ad_cost"] = 64001
        self.assertEqual(self.assert_matches_reference()["procurement"], {"state": "NO_RECOMMENDATION"})

    def test_only_one_campaign_feasible(self):
        for quote, stock in zip(self.q, (20, 20, 5)):
            quote["stock"] = stock          # 45 units: A (40) feasible, B (60) not
        self.assertEqual(self.assert_matches_reference()["procurement"]["campaign"], "A")

    def test_cost_tie_keeps_first_split(self):
        quotes = [{"price": 100, "shipping": 50, "stock": 2} for _ in SUPPLIERS]
        plan = select_sim.best_plan(quotes, 2)
        self.assertEqual((plan["cost"], plan["x1"], plan["x2"], plan["x3"]), (250, 0, 0, 2))

    def test_full_quantity_100(self):
        quotes = [{"price": 1000 + 7 * i, "shipping": 3000 * i, "stock": 40} for i in range(3)]
        plan = select_sim.best_plan(quotes, 100)
        cost, split = best_order(100, quotes)
        self.assertEqual((plan["cost"], (plan["x1"], plan["x2"], plan["x3"])), (cost, split))

    def test_random_plans_match_oracle(self):
        rng = random.Random(426)
        for _ in range(400):
            quantity = rng.choice([1, 2, 3, rng.randint(1, 30), rng.randint(1, 100)])
            quotes = [{"price": rng.choice([1, 100, rng.randint(1, 100_000)]),
                       "stock": rng.choice([0, quantity // 3, rng.randint(0, 100)]),
                       "shipping": rng.choice([0, 5000, rng.randint(0, 500_000)])} for _ in SUPPLIERS]
            if rng.random() < 0.3:          # force cost ties
                quotes[1] = dict(quotes[0])
            plan, oracle = select_sim.best_plan(quotes, quantity), best_order(quantity, quotes)
            if oracle is None:
                self.assertEqual(plan["feasible"], 0)
            else:
                self.assertEqual((plan["feasible"], plan["cost"], (plan["x1"], plan["x2"], plan["x3"])),
                                 (1, oracle[0], oracle[1]))

    def test_random_end_to_end_decisions(self):
        rng = random.Random(7)
        base = (self.m, self.p, self.r, self.q)
        for _ in range(150):
            self.m, self.p, self.r, self.q = copy.deepcopy(base)
            for c in ("A", "B"):
                self.m["campaigns"][c]["quantity"] = rng.randint(1, 60)
                self.m["campaigns"][c]["ad_cost"] = rng.randint(0, 150_000)
                self.p["exposures"][c] = rng.sample(range(1, 40), rng.randint(5, 30))
            for quote in self.q:
                quote.update(price=rng.randint(500, 4000), stock=rng.randint(0, 40),
                             shipping=rng.randint(0, 9000))
            self.assert_matches_reference()


class SupplierPrepTests(unittest.TestCase):
    def setUp(self):
        self.m, _, _, self.q = load_inputs(ROOT / "fixtures")

    def test_valid_quote(self):
        self.assertEqual(supplier_input(self.m, self.q[0], "S1"),
                         {"run_id": "demo-001", "role": "S1", "quote": [1800, 25, 4000]})
        self.assertEqual(public_params(self.m), [40, 60, 20000, 25000])

    def test_rejects_bad_quotes(self):
        for change in ({"price": 0}, {"price": 100_001}, {"stock": -1}, {"stock": 101},
                       {"shipping": 500_001}, {"price": 18.5}, {"sku": "OTHER"}, {"run_id": "x"}):
            bad = dict(self.q[0], **change)
            with self.assertRaises(PrepError, msg=str(change)):
                supplier_input(self.m, bad, "S1")
        with self.assertRaises(PrepError):
            supplier_input(self.m, self.q[0], "S2")       # S2 cannot submit S1's quote


if __name__ == "__main__":
    unittest.main()
