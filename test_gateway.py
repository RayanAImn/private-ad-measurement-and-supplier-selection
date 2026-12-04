"""Registry, gateway and web API tests (no MPC: a stand-in pipeline returns reference.py's views)."""
import json
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import demo_presets
import webapp
from gateway import ROLES, Gateway
from pipeline import PipelineError
from reference import ROOT, evaluate, load_inputs
from registry import LEASE_SECONDS, Registry, RegistryError

FIXTURES = ROOT / "fixtures"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class FakePipeline:
    """Stands in for pipeline.run_job: returns the oracle's views, counts calls, can fail."""

    def __init__(self, fail_with=None):
        self.calls, self.fail_with = 0, fail_with

    def __call__(self, fixtures, work):
        self.calls += 1
        Path(work).mkdir(parents=True, exist_ok=True)
        (Path(work) / "share.tmp").write_text("temporary")
        if self.fail_with:
            raise PipelineError(self.fail_with)
        return evaluate(*load_inputs(Path(fixtures))), {"total_s": 0.1}


def manifest():
    return json.loads((FIXTURES / "manifest.json").read_text())


class TempStore(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.clock = Clock()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class RegistryTests(TempStore):
    def setUp(self):
        super().setUp()
        self.reg = Registry(self.dir / "r.sqlite", clock=self.clock)

    def test_states_and_single_commit(self):
        rid = self.reg.approve(manifest())
        self.assertEqual(self.reg.status(rid)["state"], "APPROVED")
        self.assertEqual(self.reg.approve(manifest()), rid)            # same manifest again: no-op
        self.assertEqual(self.reg.begin(rid), "START")
        self.reg.complete(rid, {"total_s": 1})
        self.assertEqual(self.reg.begin(rid), "COMPLETED")             # never recomputed
        events = [e["event"] for e in self.reg.events(rid)]
        self.assertEqual(events, ["CREATED", "APPROVED", "STARTED", "COMPLETED", "REPEAT_RETURNED_COMMITTED"])

    def test_relabel_and_modified_scope_refused(self):
        self.reg.approve(manifest())
        relabeled = dict(manifest(), run_id="demo-999")
        with self.assertRaises(RegistryError) as e:
            self.reg.approve(relabeled)
        self.assertEqual(e.exception.code, "RELABELED_SCOPE")
        modified = manifest()
        modified["campaigns"]["A"]["quantity"] = 41
        with self.assertRaises(RegistryError) as e:
            self.reg.approve(modified)
        self.assertEqual(e.exception.code, "MODIFIED_SCOPE")

    def test_concurrent_start_refused_until_lease_expires(self):
        rid = self.reg.approve(manifest())
        self.reg.begin(rid)
        with self.assertRaises(RegistryError) as e:
            self.reg.begin(rid)
        self.assertEqual(e.exception.code, "RUN_IN_PROGRESS")
        self.clock.now += LEASE_SECONDS + 1                            # crashed worker: lease ran out
        self.assertEqual(self.reg.begin(rid), "START")
        self.assertEqual(self.reg.status(rid)["attempts"], 2)

    def test_parallel_threads_get_one_start(self):
        rid = self.reg.approve(manifest())
        results = []

        def claim():
            try:
                results.append(Registry(self.dir / "r.sqlite", clock=self.clock).begin(rid))
            except RegistryError as e:
                results.append(e.code)

        threads = [threading.Thread(target=claim) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), ["RUN_IN_PROGRESS"] * 7 + ["START"])

    def test_fail_then_retry(self):
        rid = self.reg.approve(manifest())
        self.reg.begin(rid)
        self.reg.fail(rid, "MPC_FAILED")
        self.assertEqual((self.reg.status(rid)["state"], self.reg.status(rid)["error_code"]), ("FAILED", "MPC_FAILED"))
        self.assertEqual(self.reg.begin(rid), "START")
        self.assertIsNone(self.reg.status(rid)["error_code"])

    def test_unknown_or_unapproved(self):
        with self.assertRaises(RegistryError):
            self.reg.begin("nope")
        rid = self.reg.approve(manifest())
        with self.assertRaises(RegistryError):
            self.reg.complete(rid)                                     # not RUNNING


class GatewayTests(TempStore):
    def gw(self, fake):
        return Gateway(self.dir, run_job=fake, clock=self.clock)

    def test_execute_stores_role_scoped_views_once(self):
        fake = FakePipeline()
        gw = self.gw(fake)
        self.assertEqual(gw.execute(FIXTURES)["state"], "COMPLETED")
        expected = evaluate(*load_inputs(FIXTURES))
        for role in ROLES:
            self.assertEqual(gw.view("demo-001", role), expected[role])
        self.assertEqual(gw.execute(FIXTURES)["state"], "COMPLETED")
        self.assertEqual(fake.calls, 1)                                # repeat returns the committed result
        self.assertFalse((self.dir / "work" / "demo-001").exists())    # working copies removed

    def test_failure_releases_nothing_and_retry_works(self):
        gw = self.gw(FakePipeline(fail_with="MPC_FAILED"))
        status = gw.execute(FIXTURES)
        self.assertEqual((status["state"], status["error_code"]), ("FAILED", "MPC_FAILED"))
        self.assertFalse((self.dir / "results" / "demo-001").exists())
        with self.assertRaises(RegistryError):
            gw.view("demo-001", "procurement")
        self.assertFalse((self.dir / "work" / "demo-001").exists())
        gw.run_job = FakePipeline()
        self.assertEqual(gw.execute(FIXTURES)["state"], "COMPLETED")

    def test_recovers_committed_results_without_recomputing(self):
        gw = self.gw(FakePipeline())
        gw.execute(FIXTURES)
        # Simulate a crash after results were committed but before COMPLETED was recorded.
        conn = sqlite3.connect(self.dir / "registry.sqlite")
        conn.execute("UPDATE runs SET state='RUNNING', lease_until=? WHERE run_id='demo-001'", (self.clock.now,))
        conn.commit()
        conn.close()
        self.clock.now += 1
        fake = FakePipeline()
        gw2 = self.gw(fake)
        self.assertEqual(gw2.execute(FIXTURES)["state"], "COMPLETED")
        self.assertEqual(fake.calls, 0)
        self.assertEqual(gw2.registry.events("demo-001")[-1]["event"], "RECOVERED")

    def test_view_access_rules(self):
        gw = self.gw(FakePipeline())
        gw.execute(FIXTURES)
        for run, role, code in [("demo-001", "admin", "UNAUTHORIZED_ROLE"), ("../demo-001", "S1", "NOT_AVAILABLE"),
                                ("demo-404", "S1", "NOT_AVAILABLE")]:
            with self.assertRaises(RegistryError) as e:
                gw.view(run, role)
            self.assertEqual(e.exception.code, code)

    def test_registry_holds_no_business_values(self):
        self.gw(FakePipeline()).execute(FIXTURES)
        conn = sqlite3.connect(self.dir / "registry.sqlite")
        dump = "\n".join(conn.iterdump())
        conn.close()
        for secret in ("145000", "185000", "81000", "121000", "1800", "4000"):
            self.assertNotIn(secret, dump)

    def test_invalid_configuration(self):
        bad = self.dir / "bad"
        shutil.copytree(FIXTURES, bad)
        m = manifest()
        m["campaigns"]["A"]["quantity"] = 0
        (bad / "manifest.json").write_text(json.dumps(m))
        with self.assertRaises(RegistryError) as e:
            self.gw(FakePipeline()).execute(bad)
        self.assertEqual(e.exception.code, "INVALID_CONFIGURATION")


class PresetTests(TempStore):
    def test_presets_build_bound_fixtures(self):
        for name, (run_id, _, _) in demo_presets.PRESETS.items():
            folder = demo_presets.build(name, self.dir)
            m, p, r, q = load_inputs(folder)
            self.assertTrue(all(doc["run_id"] == run_id for doc in [m, p, r, *q]))
            evaluate(m, p, r, q)                                       # valid for the oracle

    def test_all_presets_are_distinct_scopes(self):
        gw = Gateway(self.dir, run_job=FakePipeline(), clock=self.clock)
        for name in demo_presets.PRESETS:
            self.assertEqual(gw.execute(demo_presets.build(name, self.dir))["state"], "COMPLETED", name)


class WebTests(TempStore):
    def setUp(self):
        super().setUp()
        self.server = webapp.serve("127.0.0.1", 0, Gateway(self.dir, run_job=FakePipeline()))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, res.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_page_run_and_role_views(self):
        status, page = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Private Ad Measurement", page)
        status, body = self.call("/api/run", {"preset": "a_below_threshold"})
        self.assertEqual(status, 202)
        for _ in range(100):
            runs = json.loads(self.call("/api/runs")[1])
            if runs["runs"] and runs["runs"][0]["state"] == "COMPLETED" and not runs["active"]:
                break
            time.sleep(0.05)
        expected = evaluate(*load_inputs(self.dir / "presets" / "a_below_threshold" / "fixtures"))
        for role in ROLES:
            status, body = self.call("/api/view?run=demo-002-k9&role=" + role)
            self.assertEqual((status, json.loads(body)["view"]), (200, expected[role]))
        self.assertEqual(json.loads(self.call("/api/view?run=demo-002-k9&role=marketing")[1])["view"]["A"],
                         {"state": "SUPPRESSED"})

    def test_refusals(self):
        self.assertEqual(self.call("/api/view?run=demo-001&role=admin")[0], 403)
        self.assertEqual(self.call("/api/view?run=demo-001&role=S1")[0], 404)
        self.assertEqual(self.call("/api/run", {"preset": "nope"})[0], 409)
        self.assertEqual(self.call("/api/other")[0], 404)


if __name__ == "__main__":
    unittest.main()
