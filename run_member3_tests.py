"""End-to-end MPC tests for Member 3 (synthetic data only). Needs MP-SPDZ (Linux/macOS/WSL).

For each scenario this script:
  1. runs Member 2's campus_psi scenario (run_member2_tests.run_scenario), which leaves the
     secret (spend, eligible) handoff shares in MP-SPDZ/Persistence,
  2. writes the scenario's supplier quotes and runs supplier_prep.py once per supplier,
  3. compiles campus_select with the manifest's public quantities and ad costs, starts the
     three operators and the S1, S2, S3 and procurement clients,
  4. compares procurement's view and each supplier's award with reference.evaluate(...),
  5. scans operator logs for the scenario's spends and plan costs.

One-time setup in MP-SPDZ: Scripts/setup-clients.sh 7   (client certificates C0..C6)

    python3 run_member3_tests.py                 # all scenarios
    python3 run_member3_tests.py baseline k9     # selected scenarios
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

import run_member2_tests as m2
from mpc_security import RUN_SCRIPT
from reference import ROOT, SUPPLIERS, best_order, evaluate, load_inputs
from supplier_prep import public_params

SPDZ = m2.SPDZ
CLIENT = ROOT / "clients" / "select_client.py"
PROGRAM = ROOT / "mpc" / "campus_select.mpc"
TIMEOUT = 300


def set_ad_costs(a, b):
    def change(m, q):
        m["campaigns"]["A"]["ad_cost"], m["campaigns"]["B"]["ad_cost"] = a, b
    return change


def set_stock(*stock):
    def change(m, q):
        for quote, s in zip(q, stock):
            quote["stock"] = s
    return change


# name: (description, change to manifest/platform/retailer for campus_psi, change to manifest/quotes)
SCENARIOS = {
    "baseline": ("SRS fixture: A wins with (25, 15, 0) at SAR 810", m2.scenario_baseline, None),
    "k9": ("A suppressed (9 matches): B wins", m2.scenario_k9, None),
    "zero_stock": ("No supplier has stock: NO_RECOMMENDATION", m2.scenario_baseline, set_stock(0, 0, 0)),
    "tie": ("Equal positive scores: A wins", m2.scenario_baseline, set_ad_costs(25000, 25000)),
    "no_positive": ("Scores 0 and -1: NO_RECOMMENDATION", m2.scenario_baseline, set_ad_costs(64000, 64001)),
    "one_feasible": ("45 units in stock: only A (40) is feasible", m2.scenario_baseline, set_stock(20, 20, 5)),
    "max_quantity": ("Worst case: 100 units per campaign, 5,151 splits each", m2.scenario_baseline,
                     lambda m, q: [m["campaigns"][c].update(quantity=100, ad_cost=0) for c in ("A", "B")]
                     + [quote.update(stock=50, price=500 + 100 * i) for i, quote in enumerate(q)]),
}


def run_scenario(name, port):
    description, change_mpr, change_mq = SCENARIOS[name]
    tag = "m3_" + name

    def make(m, p, r):
        change_mpr(m, p, r)
        if change_mq:                       # manifest changes must reach campus_psi's fixtures too
            change_mq(m, [dict(x) for x in load_inputs(ROOT / "fixtures")[3]])

    # Phase 1: Member 2's measurement, unchanged.
    _, _, secrets, psi_checks = m2.run_scenario(tag, make, port)
    out = ROOT / "runs" / tag
    fx = out / "fixtures"
    m, p, r, q = load_inputs(fx)
    if change_mq:
        change_mq(m, q)
    for supplier, quote in zip(SUPPLIERS, q):
        (fx / (supplier + ".json")).write_text(json.dumps(quote, indent=1), encoding="utf-8")
    expected = evaluate(m, p, r, q)          # oracle, trusted test machine only

    # Phase 2: each supplier prepares only its own quote.
    for supplier in SUPPLIERS:
        res = subprocess.run([sys.executable, str(ROOT / "supplier_prep.py"), supplier, "--fixtures", str(fx),
                              "--out", str(out / (supplier + "_input.json"))], capture_output=True, text=True)
        if res.returncode != 0:
            raise SystemExit(res.stdout + res.stderr)

    params = public_params(m)
    m2.compile_program(PROGRAM, *params)
    program = "campus_select-" + "-".join(map(str, params))
    outputs = {role: out / (role + "_view.json") for role in SUPPLIERS + ("procurement",)}
    for f in outputs.values():
        f.unlink(missing_ok=True)

    started = time.time()
    logs = {k: open(out / ("select_" + k + ".out"), "w") for k in ("operators",) + SUPPLIERS + ("procurement",)}
    procs = {"operators": subprocess.Popen([RUN_SCRIPT, program], cwd=SPDZ,
                                           env={**os.environ, "PORT": str(port + 20)},
                                           stdout=logs["operators"], stderr=subprocess.STDOUT)}
    time.sleep(1)
    for role in SUPPLIERS:
        procs[role] = subprocess.Popen([sys.executable, str(CLIENT), role, "--input", str(out / (role + "_input.json")),
                                        "--out", str(outputs[role])], stdout=logs[role], stderr=subprocess.STDOUT)
    procs["procurement"] = subprocess.Popen([sys.executable, str(CLIENT), "procurement", "--out",
                                             str(outputs["procurement"])], stdout=logs["procurement"],
                                            stderr=subprocess.STDOUT)
    codes, deadline = {}, time.time() + TIMEOUT
    for k, proc in procs.items():
        try:
            codes[k] = proc.wait(timeout=max(1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            proc.kill()
            codes[k] = "timeout"
    elapsed = time.time() - started
    for f in logs.values():
        f.close()

    checks = [("phase 1 (campus_psi): " + label, ok, detail) for label, ok, detail in psi_checks]
    checks.append(("all selection processes exit 0", all(c == 0 for c in codes.values()), str(codes)))
    for role, path in outputs.items():
        actual = json.loads(path.read_text()) if path.exists() else None
        checks.append(("%s view == reference" % role, actual == expected[role],
                       "expected %s, actual %s" % (json.dumps(expected[role]), json.dumps(actual))))

    # Leak scan: spends and both campaigns' best plan costs must not appear in operator logs.
    secret_values = {spend for _, spend in secrets.values()}
    for c in ("A", "B"):
        plan = best_order(m["campaigns"][c]["quantity"], q)
        if plan:
            secret_values.add(plan[0])
    secret_values = sorted(v for v in secret_values if v >= 100)
    scanned = [SPDZ / "logs" / ("%s-%d" % (program, i)) for i in range(3)] + [out / "select_operators.out"]
    hits = []
    for path in scanned:
        text = path.read_text(errors="replace") if path.exists() else ""
        for line in text.splitlines():
            if m2.METRIC_LINE.match(line):
                continue
            hits += ["%s: %r" % (path.name, line) for v in secret_values
                     if re.search(r"(?<![\d.])%d(?![\d.])" % v, line)]
    checks.append(("no spend or plan cost in operator logs", not hits,
                   "; ".join(hits[:5]) or "scanned %d files for %s" % (len(scanned), secret_values)))
    return description, expected, elapsed, checks


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", default=list(SCENARIOS))
    args = parser.parse_args()
    if not (SPDZ / "Player-Data" / "C6.pem").exists():
        raise SystemExit("Missing client certificates C3..C6: run Scripts/setup-clients.sh 7 in " + str(SPDZ))
    m2.compile_program(m2.PROGRAM)
    failed, summary = 0, {}
    for i, name in enumerate(args.scenarios):
        print("\n=== scenario %s: %s" % (name, SCENARIOS[name][0]))
        description, expected, elapsed, checks = run_scenario(name, 16300 + 100 * i)
        print("    selection phase: %.1f s" % elapsed)
        for label, ok, detail in checks:
            print("    [%s] %s  %s" % ("PASSED" if ok else "FAILED", label, detail))
            failed += not ok
        summary[name] = {"description": description, "expected_procurement": expected["procurement"],
                         "selection_seconds": round(elapsed, 2),
                         "checks": [{"check": l, "result": "passed" if ok else "failed"} for l, ok, _ in checks]}
    (ROOT / "runs").mkdir(exist_ok=True)
    (ROOT / "runs" / "member3_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n%s: %d failed check(s). Summary in runs/member3_summary.json" % ("FAIL" if failed else "PASS", failed))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
