"""End-to-end MPC tests for Member 2 (synthetic data only).

For each scenario this script:
  1. writes a scenario copy of Member 1's fixtures under runs/<scenario>/fixtures,
  2. runs owner_prep.py separately for the platform and for the retailer,
  3. starts the three replicated-ring parties (mpc_security.RUN_SCRIPT campus_psi) and the
     platform, retailer and marketing clients,
  4. compares the marketing report with reference.evaluate(...)["marketing"],
  5. checks that platform and retailer clients received no output bytes,
  6. scans operator logs and owner client logs for the scenario's secret counts and spends,
  7. checks the secret Member 3 handoff shares with handoff_check.mpc (reveals one bit).

    python3 run_member2_tests.py                 # all scenarios
    python3 run_member2_tests.py baseline k9     # selected scenarios
"""
import argparse
import copy
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from mpc_security import COMPILE_FLAGS, RUN_SCRIPT
from reference import ROOT, SUPPLIERS, evaluate, load_inputs, measure, prepare

SPDZ = (ROOT.parent / "MP-SPDZ").resolve()
CLIENT = ROOT / "clients" / "gateway_client.py"
PROGRAM = ROOT / "mpc" / "campus_psi.mpc"
CHECK = ROOT / "mpc" / "handoff_check.mpc"
TIMEOUT = 300
# Benchmark lines printed by MP-SPDZ are data-independent protocol metrics.
METRIC_LINE = re.compile(r"^(Running |Time =|Data sent|Global data sent|Using statistical|Trying to run)")


def tx(day, token, amount, sku="CAMPUS-01"):
    return {"date": day, "token": token, "sku": sku, "amount": amount}


def scenario_baseline(m, p, r):
    """Fixture as delivered: duplicates, repeat purchase + refund, cap, padding, A/B overlap."""


def scenario_k9(m, p, r):
    """Campaign A reduced to 9 matched buyers: A must be suppressed."""
    p["exposures"]["A"] = list(range(1, 10))


def scenario_k10(m, p, r):
    """Campaign A with exactly 10 matched buyers: A must be released."""
    p["exposures"]["A"] = list(range(1, 11))


def scenario_edges(m, p, r):
    """Full 64-row platform list with duplicates, a refund to zero, a second capped buyer,
    an out-of-window purchase, and a refund-only token."""
    p["exposures"]["A"] = list(range(1, 65)) + [1, 2, 64]      # 64 distinct, no padding
    r["transactions"] += [
        tx("2026-11-05", 3, -3000),          # token 3: 2500 - 3000 -> floored to 0, still matched
        tx("2026-11-06", 40, 70000), tx("2026-11-07", 40, 70000),   # repeat purchases, capped
        tx("2026-11-08", 41, 9000),          # outside A window (in B, not exposed to B)
        tx("2026-11-02", 42, -400),          # refund only: not a buyer
    ]


SCENARIOS = {f.__name__[len("scenario_"):]: f for f in
             (scenario_baseline, scenario_k9, scenario_k10, scenario_edges)}


def sh(cmd, **kw):
    return subprocess.run(cmd, cwd=SPDZ, capture_output=True, text=True, timeout=TIMEOUT, **kw)


def compile_program(path, *args):
    res = sh(["./compile.py", *COMPILE_FLAGS, str(path), *map(str, args)])
    if res.returncode != 0:
        raise SystemExit("compile failed:\n" + res.stdout + res.stderr)


def run_scenario(name, make, port):
    out = ROOT / "runs" / name
    fx = out / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)
    m, p, r, q = load_inputs(ROOT / "fixtures")
    make(m, p, r)
    for fname, data in [("manifest", m), ("platform", p), ("retailer", r)] + list(zip(SUPPLIERS, q)):
        (fx / (fname + ".json")).write_text(json.dumps(data, indent=1), encoding="utf-8")

    # Oracle (trusted test machine only).
    expected = evaluate(m, p, r, q)["marketing"]
    secrets = {}
    for c in ("A", "B"):
        count, spend = measure(*prepare(p["exposures"][c], r["transactions"], m["sku"], m["campaigns"][c]))
        secrets[c] = (count, spend)

    # Each owner prepares only its own input.
    for role in ("platform", "retailer"):
        res = subprocess.run([sys.executable, str(ROOT / "owner_prep.py"), role, "--fixtures", str(fx),
                              "--out", str(out / (role + "_input.json"))], capture_output=True, text=True)
        if res.returncode != 0:
            raise SystemExit(res.stdout + res.stderr)

    report_file = out / "marketing_report.json"
    report_file.unlink(missing_ok=True)
    logs = {k: open(out / (k + ".out"), "w") for k in ("operators", "platform", "retailer", "marketing")}
    procs = {"operators": subprocess.Popen([RUN_SCRIPT, "campus_psi"], cwd=SPDZ,
                                           env={**os.environ, "PORT": str(port)},
                                           stdout=logs["operators"], stderr=subprocess.STDOUT)}
    time.sleep(1)
    for role, extra in (("platform", ["--input", out / "platform_input.json"]),
                        ("retailer", ["--input", out / "retailer_input.json"]),
                        ("marketing", ["--out", report_file])):
        procs[role] = subprocess.Popen([sys.executable, str(CLIENT), role, *map(str, extra)],
                                       stdout=logs[role], stderr=subprocess.STDOUT)
    codes = {}
    deadline = time.time() + TIMEOUT
    for k, proc in procs.items():
        try:
            codes[k] = proc.wait(timeout=max(1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            proc.kill()
            codes[k] = "timeout"
    for f in logs.values():
        f.close()

    checks = []

    def check(label, ok, detail=""):
        checks.append((label, ok, detail))

    check("all processes exit 0", all(c == 0 for c in codes.values()), str(codes))
    actual = json.loads(report_file.read_text()) if report_file.exists() else None
    check("marketing report == reference", actual == expected,
          "expected %s, actual %s" % (json.dumps(expected), json.dumps(actual)))
    for role in ("platform", "retailer"):
        text = (out / (role + ".out")).read_text()
        check("%s received no output" % role, "-> NO_OUTPUT_RECEIVED" in text, text.strip().splitlines()[-1:] )

    # Leak scan: operator logs (all three parties) and owner client logs.
    scanned = [SPDZ / "logs" / ("campus_psi-%d" % i) for i in range(3)] + \
              [out / "operators.out", out / "platform.out", out / "retailer.out"]
    values = sorted({v for pair in secrets.values() for v in pair})
    hits = []
    for path in scanned:
        for line in path.read_text(errors="replace").splitlines():
            if METRIC_LINE.match(line):
                continue
            for v in values:
                if re.search(r"(?<![\d.])%d(?![\d.])" % v, line):
                    hits.append("%s: %r contains %d" % (path.name, line, v))
    check("no count/spend in operator or owner logs", not hits, "; ".join(hits[:5]) or
          "scanned %d files for %s" % (len(scanned), values))

    # Member 3 handoff: secret spend and eligibility per campaign.
    handoff = []
    for c in ("A", "B"):
        count, spend = secrets[c]
        handoff += [spend, int(count >= 10)]
    compile_program(CHECK, *handoff)
    res = sh([RUN_SCRIPT, "handoff_check-" + "-".join(map(str, handoff))],
             env={**os.environ, "PORT": str(port + 50)})
    check("handoff shares == (spend, eligible) A,B", "HANDOFF_CHECK 1" in res.stdout,
          "expected %s" % handoff)
    return expected, actual, secrets, checks


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", default=list(SCENARIOS))
    args = parser.parse_args()
    compile_program(PROGRAM)
    failed = 0
    summary = {}
    for i, name in enumerate(args.scenarios):
        print("\n=== scenario %s: %s" % (name, SCENARIOS[name].__doc__.strip().splitlines()[0]))
        expected, actual, secrets, checks = run_scenario(name, SCENARIOS[name], 15300 + 100 * i)
        print("    oracle count/spend: %s" % secrets)
        for label, ok, detail in checks:
            print("    [%s] %s  %s" % ("PASSED" if ok else "FAILED", label, detail))
            failed += not ok
        summary[name] = {"expected": expected, "actual": actual,
                         "checks": [{"check": l, "result": "passed" if ok else "failed"} for l, ok, _ in checks]}
    (ROOT / "runs" / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n%s: %d failed check(s). Summary in runs/summary.json" % ("FAIL" if failed else "PASS", failed))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
