"""Project evaluation (SRS page 10): correctness, privacy boundary, performance, trade-offs.

Run inside the Docker image (needs MP-SPDZ), from the repo root:

    docker run --rm -v "${PWD}:/work/project" coe426-mpspdz python3 evaluate_project.py

Writes evaluation/results.json and evaluation/REPORT.md. Synthetic data only.
To compare security levels, first run it once with CAMPUS_SECURITY=semi-honest (add
`-e CAMPUS_SECURITY=semi-honest` to docker run): that run writes only
evaluation/results_semi-honest.json, which the default (malicious) run adds as section 5.
The plaintext oracle (reference.py) is used here as a trusted test machine would:
it sees all inputs, which the private system never does.
"""
import copy
import json
import platform
import re
import shutil
import statistics
import sys
import time
from datetime import date
from pathlib import Path

import pipeline
import run_member2_tests as m2
from reference import ROOT, SUPPLIERS, best_order, evaluate, load_inputs, measure, prepare
from mpc_security import COMPILE_FLAGS
from supplier_prep import public_params

OUT = ROOT / "evaluation"
WORK = ROOT / "runs" / "evaluation"
FILES = ("manifest", "platform", "retailer", "S1", "S2", "S3")
ROLES = ("marketing", "procurement", "S1", "S2", "S3", "platform", "coordinator")
WARM_RUNS = 5
SCALING_QUANTITIES = (10, 25, 50, 75, 100)
SCALING_RUNS = 3
SEMI_HONEST_RESULTS = "results_semi-honest.json"
_port = [18000]


def next_port():
    _port[0] += 100
    return _port[0]


# ---------------------------------------------------------------- fixtures

def make_fixtures(name, change=None):
    """Copy Member 1's fixtures, apply `change(data)`, bind them to their own run id and snapshot."""
    data = {f: json.loads((ROOT / "fixtures" / (f + ".json")).read_text(encoding="utf-8")) for f in FILES}
    if change:
        change(data)
    for doc in data.values():
        doc["run_id"], doc["snapshot"] = "eval-" + name, "eval-" + name
    folder = WORK / "fixtures" / name
    folder.mkdir(parents=True, exist_ok=True)
    for f, doc in data.items():
        (folder / (f + ".json")).write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return folder


def on_mpr(fn):
    return lambda d: fn(d["manifest"], d["platform"], d["retailer"])


def set_stock(*stock):
    def change(d):
        for s, n in zip(SUPPLIERS, stock):
            d[s]["stock"] = n
    return change


def set_ad_costs(a, b):
    def change(d):
        d["manifest"]["campaigns"]["A"]["ad_cost"], d["manifest"]["campaigns"]["B"]["ad_cost"] = a, b
    return change


def scaling(q):
    def change(d):
        for c in ("A", "B"):
            d["manifest"]["campaigns"][c].update(quantity=q, ad_cost=0)
        for i, s in enumerate(SUPPLIERS):
            d[s].update(stock=50, price=500 + 100 * i)
    return change


CORRECTNESS = {
    "baseline": ("SRS fixture", None),
    "k9": ("A has 9 matched buyers", on_mpr(m2.scenario_k9)),
    "k10": ("A has 10 matched buyers", on_mpr(m2.scenario_k10)),
    "edges": ("64 exposures, refund to 0, second capped buyer, out-of-window row", on_mpr(m2.scenario_edges)),
    "no_stock": ("No supplier stock", set_stock(0, 0, 0)),
    "one_feasible": ("45 units in stock (only A feasible)", set_stock(20, 20, 5)),
    "equal_scores": ("Equal positive scores", set_ad_costs(25000, 25000)),
    "no_positive": ("Scores 0 and -1", set_ad_costs(64000, 64001)),
}


# ---------------------------------------------------------------- running

def parse_operator_log(path):
    """MP-SPDZ's party-0 summary: online time, data sent, rounds (one entry per phase)."""
    text = path.read_text(errors="replace") if path.exists() else ""
    return {
        "mpspdz_time_s": float(m.group(1)) if (m := re.search(r"^Time = ([\d.]+) seconds", text, re.M)) else None,
        "global_data_mb": float(m.group(1)) if (m := re.search(r"Global data sent = ([\d.]+) MB", text)) else None,
        "rounds": int(m.group(1)) if (m := re.search(r"in ~(\d+) rounds", text)) else None,
    }


def run_phases(folder, name, compile_programs=False):
    """Run a job and split MP-SPDZ statistics per phase."""
    work = WORK / "work" / name
    shutil.rmtree(work, ignore_errors=True)
    stats = {}
    orig_phase = pipeline._phase

    def phase(program, clients, port, logs):
        orig_phase(program, clients, port, logs)
        key = "measurement" if program == "campus_psi" else "selection"
        stats[key] = parse_operator_log(logs / "operators.log")
        (logs / ("operators_%s.log" % key)).write_text((logs / "operators.log").read_text(errors="replace"))

    pipeline._phase = phase
    try:
        views, timings = pipeline.run_job(folder, work, port=next_port(), compile_programs=compile_programs)
    finally:
        pipeline._phase = orig_phase
    return views, timings, stats, work / "logs"


def timed(fn, *args):
    t = time.perf_counter()
    fn(*args)
    return time.perf_counter() - t


# ---------------------------------------------------------------- sections

def leak_scan(logs, secret_values):
    hits = []
    for path in logs.glob("*.log"):
        for line in path.read_text(errors="replace").splitlines():
            if m2.METRIC_LINE.match(line) or line.startswith(("Global data", "Data sent")):
                continue
            hits += ["%s: %s" % (path.name, line) for v in secret_values if re.search(r"(?<![\d.])%d(?![\d.])" % v, line)]
    return hits


def secrets_of(folder):
    m, p, r, q = load_inputs(folder)
    values = set()
    for c in ("A", "B"):
        values.add(measure(*prepare(p["exposures"][c], r["transactions"], m["sku"], m["campaigns"][c]))[1])
        plan = best_order(m["campaigns"][c]["quantity"], q)
        if plan:
            values.add(plan[0])
    return sorted(v for v in values if v >= 100)


def correctness_and_privacy():
    pipeline.compile_psi()
    rows, boundary = [], {}
    for name, (description, change) in CORRECTNESS.items():
        folder = make_fixtures(name, change)
        expected = evaluate(*load_inputs(folder))
        pipeline.compile_select(public_params(load_inputs(folder)[0]))
        views, timings, stats, logs = run_phases(folder, name)
        mismatches = [r for r in ROLES if views[r] != expected[r]]
        owner_quiet = all("NO_OUTPUT_RECEIVED" in (logs / (o + ".log")).read_text() for o in ("platform", "retailer"))
        hits = leak_scan(logs, secrets_of(folder))
        rows.append({"scenario": name, "description": description, "match": not mismatches,
                     "mismatched_roles": mismatches, "marketing": views["marketing"],
                     "procurement": views["procurement"], "awards": [views[s]["quantity"] for s in SUPPLIERS],
                     "owners_received_no_output": owner_quiet, "log_leaks": hits[:5]})
        if name in ("k9", "k10"):
            boundary[name] = views["marketing"]["A"]
    return rows, boundary


def role_fields(views):
    def keys(v, prefix=""):
        out = []
        for k, val in v.items():
            out += keys(val, prefix + k + ".") if isinstance(val, dict) else [prefix + k]
        return out
    return {role: keys(views[role]) for role in ROLES}


def performance():
    folder = make_fixtures("perf")
    params = public_params(load_inputs(folder)[0])
    compile_s = {"campus_psi": timed(pipeline.compile_psi),
                 "campus_select": timed(pipeline.compile_select, params)}
    # Cold: first run of this job, programs compiled as part of the run.
    views, cold, cold_stats, _ = run_phases(folder, "perf-cold", compile_programs=True)
    warm = []
    for i in range(WARM_RUNS):
        _, t, s, _ = run_phases(folder, "perf-warm-%d" % i)
        warm.append({**t, "measurement_mpspdz_s": s["measurement"]["mpspdz_time_s"],
                     "selection_mpspdz_s": s["selection"]["mpspdz_time_s"]})
    plain = []
    inputs = load_inputs(folder)
    for _ in range(200):
        plain.append(timed(evaluate, *copy.deepcopy(inputs)))
    totals = [w["total_s"] for w in warm]
    return {
        "compile_s": {k: round(v, 2) for k, v in compile_s.items()},
        "cold_run": cold,
        "warm_runs": warm,
        "warm_total_median_s": round(statistics.median(totals), 2),
        "warm_total_slowest_s": round(max(totals), 2),
        "mpspdz_online_median_s": {
            "measurement": round(statistics.median(w["measurement_mpspdz_s"] for w in warm), 3),
            "selection": round(statistics.median(w["selection_mpspdz_s"] for w in warm), 3)},
        "communication": {k: cold_stats[k] for k in ("measurement", "selection")},
        "plain_median_ms": round(statistics.median(plain) * 1000, 3),
        "overhead_factor": round(statistics.median(totals) / statistics.median(plain)),
        "role_fields": role_fields(views),
    }


def scaling_runs():
    rows = []
    for q in SCALING_QUANTITIES:
        folder = make_fixtures("q%d" % q, scaling(q))
        params = public_params(load_inputs(folder)[0])
        compile_s = timed(pipeline.compile_select, params)
        sel, online, data = [], [], None
        for i in range(SCALING_RUNS):
            views, t, s, _ = run_phases(folder, "q%d-%d" % (q, i))
            sel.append(t["selection_s"])
            online.append(s["selection"]["mpspdz_time_s"])
            data = s["selection"]["global_data_mb"]
        expected = evaluate(*load_inputs(folder))
        rows.append({"quantity": q, "candidates_per_campaign": (q + 1) * (q + 2) // 2,
                     "compile_select_s": round(compile_s, 2), "selection_phase_median_s": round(statistics.median(sel), 2),
                     "selection_mpspdz_median_s": round(statistics.median(online), 3), "selection_data_mb": data,
                     "correct": views["procurement"] == expected["procurement"]})
    return rows


def tradeoffs():
    m, p, r, q = load_inputs(ROOT / "fixtures")
    out = {"capping": {}, "suppression": {}}
    for c in ("A", "B"):
        cfg = m["campaigns"][c]
        audience = set(p["exposures"][c])
        totals = {}
        for row in r["transactions"]:
            if row["sku"] == m["sku"] and cfg["start"] <= row["date"] <= cfg["end"]:
                totals[row["token"]] = totals.get(row["token"], 0) + row["amount"]
        buyers = {t for t in totals if any(x["token"] == t and x["amount"] > 0 and cfg["start"] <= x["date"] <= cfg["end"]
                                           for x in r["transactions"])}
        uncapped = sum(max(0, totals[t]) for t in buyers & audience)
        capped = measure(*prepare(p["exposures"][c], r["transactions"], m["sku"], cfg))[1]
        out["capping"][c] = {"uncapped": uncapped, "capped": capped, "reduction": uncapped - capped}
    # Suppression: A with 9 buyers would still have a positive score, but it is ruled out.
    p9 = copy.deepcopy(p)
    p9["exposures"]["A"] = list(range(1, 10))
    count, spend = measure(*prepare(p9["exposures"]["A"], r["transactions"], m["sku"], m["campaigns"]["A"]))
    cost = best_order(m["campaigns"]["A"]["quantity"], q)[0]
    m_bad_b = copy.deepcopy(m)
    m_bad_b["campaigns"]["B"]["ad_cost"] = 200000
    out["suppression"] = {
        "a_count": count, "a_score_if_released": spend - m["campaigns"]["A"]["ad_cost"] - cost,
        "decision_k9": evaluate(m, p9, r, q)["procurement"].get("campaign", "NO_RECOMMENDATION"),
        "decision_k9_b_unprofitable": evaluate(m_bad_b, p9, r, q)["procurement"]["state"]}
    return out


def environment():
    cpu = next((l.split(":", 1)[1].strip() for l in Path("/proc/cpuinfo").read_text().splitlines()
                if l.startswith("model name")), platform.processor())
    mem = next((int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemTotal")), 0)
    changelog = (pipeline.SPDZ / "CHANGELOG.md").read_text()
    return {"date": date.today().isoformat(), "cpu": cpu, "cpus_available": __import__("os").cpu_count(),
            "memory_gb": round(mem / 1024 ** 2, 1), "os": platform.platform(), "python": platform.python_version(),
            "mpspdz": re.search(r"## ([\d.]+)", changelog).group(1),
            "protocol": "%s (3 parties, %s, 64-bit ring), all on one machine" % (pipeline.PARTY_BINARY, pipeline.SECURITY_LABEL)}


# ---------------------------------------------------------------- report

def sar(h):
    return "SAR {:,.2f}".format(h / 100)


def report(res):
    env, perf = res["environment"], res["performance"]
    L = ["# Evaluation results", "",
         "Generated by `evaluate_project.py` on %s. Synthetic data only." % env["date"], "",
         "**Setup:** %s, %d CPUs available to Docker, %.1f GB RAM; MP-SPDZ %s, %s; Python %s." % (
             env["cpu"], env["cpus_available"], env["memory_gb"], env["mpspdz"], env["protocol"], env["python"]), "",
         "## 1. Correctness (MPC vs plaintext oracle, all 7 role views)", "",
         "| Scenario | Marketing A / B | Decision | Awards S1/S2/S3 | Match |", "|---|---|---|---|---|"]
    for row in res["correctness"]:
        mk = " / ".join("%d, %s" % (v["count"], sar(v["capped_spend"])) if v["state"] == "RELEASED" else "suppressed"
                        for v in (row["marketing"]["A"], row["marketing"]["B"]))
        pr = row["procurement"]
        dec = ("%s, %d units, %s" % (pr["campaign"], pr["quantity"], sar(pr["landed_cost"]))
               if pr["state"] == "RECOMMENDED" else "no recommendation")
        L.append("| %s (%s) | %s | %s | %s | %s |" % (row["scenario"], row["description"], mk, dec,
                                                     "/".join(map(str, row["awards"])), "yes" if row["match"] else "**NO**"))
    ok = sum(r["match"] for r in res["correctness"])
    L += ["", "%d of %d scenarios match the oracle for every role." % (ok, len(res["correctness"])), "",
          "## 2. Privacy boundary", "",
          "- **Threshold 9 vs 10:** with 9 matched buyers marketing receives `%s`; with 10 it receives `%s`." % (
              json.dumps(res["boundary"]["k9"]), json.dumps(res["boundary"]["k10"])),
          "- **Owners receive nothing back:** platform and retailer clients got 0 bytes after sending input in %d of %d runs." % (
              sum(r["owners_received_no_output"] for r in res["correctness"]), len(res["correctness"])),
          "- **Logs:** no spend or plan cost found in any operator or client log (%d of %d runs clean)." % (
              sum(not r["log_leaks"] for r in res["correctness"]), len(res["correctness"])),
          "- **Fields each role receives (baseline):**", "",
          "| Role | Fields |", "|---|---|"]
    for role, fields in perf["role_fields"].items():
        L.append("| %s | %s |" % (role, ", ".join("`%s`" % f for f in fields)))
    L += ["", "Output leakage is separate from protocol secrecy: the released values themselves (exact count and capped "
          "spend, the suppression bit, the winning plan, a supplier's own award) still allow inferences, for example a "
          "supplier that knows its own quote and award learns something about competitors.", "",
          "## 3. Performance", "",
          "| Measure | Value |", "|---|---|",
          "| Compile `campus_psi` / `campus_select` | %.2f s / %.2f s |" % (perf["compile_s"]["campus_psi"], perf["compile_s"]["campus_select"]),
          "| Cold run (first run, compiles included) | %.2f s |" % perf["cold_run"]["total_s"],
          "| Warm runs, %d runs: median / slowest | **%.2f s / %.2f s** |" % (WARM_RUNS, perf["warm_total_median_s"], perf["warm_total_slowest_s"]),
          "| MP-SPDZ online time per phase (median): measurement / selection | %.3f s / %.3f s |" % (
              perf["mpspdz_online_median_s"]["measurement"], perf["mpspdz_online_median_s"]["selection"]),
          "| Data sent, all parties: measurement / selection | %.1f MB / %.1f MB |" % (
              perf["communication"]["measurement"]["global_data_mb"], perf["communication"]["selection"]["global_data_mb"]),
          "| Rounds (party 0): measurement / selection | ~%d / ~%d |" % (
              perf["communication"]["measurement"]["rounds"], perf["communication"]["selection"]["rounds"]),
          "| Plain calculation (reference.py, same fixture, median of 200) | %.3f ms |" % perf["plain_median_ms"],
          "| Overhead of the private run vs plain | about %sx |" % format(perf["overhead_factor"], ","),
          "| SRS target (NFR-05): full fixture in 120 s or less | %s |" % (
              "met" if perf["warm_total_slowest_s"] <= 120 else "**not met**"), "",
          "Warm-run wall time includes local preparation, process start-up and a fixed 1 s wait per phase for the "
          "operators to listen before clients connect. MP-SPDZ's own time includes waiting for client connections and "
          "preprocessing.", "",
          "| Warm run | Preparation | Measurement | Selection | Total |", "|---|---|---|---|---|"]
    for i, w in enumerate(perf["warm_runs"], 1):
        L.append("| %d | %.2f s | %.2f s | %.2f s | %.2f s |" % (i, w["preparation_s"], w["measurement_s"], w["selection_s"], w["total_s"]))
    L += ["", "## 4. Trade-offs", "", "**Order size vs computation** (both campaigns use the same quantity):", "",
          "| Quantity | Splits per campaign | Compile select | Selection phase (median of %d) | MP-SPDZ selection time | Data sent | Correct |" % SCALING_RUNS,
          "|---|---|---|---|---|---|---|"]
    for r in res["scaling"]:
        L.append("| %d | %s | %.2f s | %.2f s | %.3f s | %.1f MB | %s |" % (
            r["quantity"], format(r["candidates_per_campaign"], ","), r["compile_select_s"], r["selection_phase_median_s"],
            r["selection_mpspdz_median_s"], r["selection_data_mb"], "yes" if r["correct"] else "**NO**"))
    first, last = res["scaling"][0], res["scaling"][-1]
    L += ["", "Communication grows with the number of splits (%.1f MB at %d splits, %.1f MB at %s), while the "
          "selection phase on one laptop only grows from %.1f s to %.1f s because fixed start-up costs dominate at "
          "this size. On real networks between separate operators, the data volume and the round count would matter "
          "more." % (
              first["selection_data_mb"], first["candidates_per_campaign"], last["selection_data_mb"],
              format(last["candidates_per_campaign"], ","), first["selection_phase_median_s"],
              last["selection_phase_median_s"])]
    cap, sup = res["tradeoffs"]["capping"], res["tradeoffs"]["suppression"]
    L += ["", "**Spend cap (SAR 1,000 per buyer):** " + "; ".join(
        "campaign %s: %s uncapped vs %s capped (%s lower)" % (c, sar(v["uncapped"]), sar(v["capped"]), sar(v["reduction"]))
        for c, v in cap.items()) + ". The cap limits what one buyer can reveal or dominate, at the cost of a lower revenue proxy.", "",
          "**Suppression (10-buyer threshold):** with %d matched buyers, campaign A would score %s if released, but it is "
          "ruled out; the decision becomes %s. If B were also unprofitable, the result would be %s even though A was "
          "profitable." % (sup["a_count"], sar(sup["a_score_if_released"]), sup["decision_k9"], sup["decision_k9_b_unprofitable"]), "",
          "**Padding:** inputs are always 64 exposures and 128 buyers per campaign, so the measurement cost is fixed "
          "(64 x 128 = 8,192 secret equality tests per campaign) and does not reveal the real list sizes. Larger "
          "padded cohorts grow this cost with the product of the two sizes.", ""]
    L += security_comparison(res)
    return "\n".join(L)


def security_comparison(res):
    """Section 5: the same measurements under the semi-honest protocol, if that run's results exist."""
    other_file = OUT / SEMI_HONEST_RESULTS
    if not other_file.exists():
        return []
    runs = {"semi": json.loads(other_file.read_text(encoding="utf-8")), "mal": res}

    def row(label, f):
        return "| %s | %s | %s |" % (label, f(runs["semi"]), f(runs["mal"]))

    def comm(phase, key, fmt):
        return lambda r: fmt % r["performance"]["communication"][phase][key]

    def correct(r):
        good = sum(1 for x in r["correctness"] if x["match"] and not x["log_leaks"])
        return "%d of %d" % (good, len(r["correctness"]))

    def median_mpc(r):
        m = r["performance"]["mpspdz_online_median_s"]
        return "%.3f s / %.3f s" % (m["measurement"], m["selection"])

    def warm(r):
        p = r["performance"]
        return "%.2f s / %.2f s" % (p["warm_total_median_s"], p["warm_total_slowest_s"])

    binary = lambda r: r["environment"]["protocol"].split()[0]
    return ["## 5. Security level: semi-honest vs malicious", "",
            "Same machine, same scenarios, same compile options (`%s`). The semi-honest column comes from a run "
            "with `CAMPUS_SECURITY=semi-honest` (%s, %s)." % (
                " ".join(COMPILE_FLAGS), SEMI_HONEST_RESULTS, runs["semi"]["environment"]["date"]), "",
            "| Measure | Semi-honest (`%s`) | Malicious with abort (`%s`) |" % (binary(runs["semi"]), binary(runs["mal"])),
            "|---|---|---|",
            row("Scenarios correct, logs clean", correct),
            row("Warm run median / slowest", warm),
            row("Cold run (compiles included)", lambda r: "%.2f s" % r["performance"]["cold_run"]["total_s"]),
            row("MP-SPDZ time: measurement / selection", median_mpc),
            row("Data sent: measurement", comm("measurement", "global_data_mb", "%.1f MB")),
            row("Data sent: selection", comm("selection", "global_data_mb", "%.1f MB")),
            row("Rounds (party 0): measurement", comm("measurement", "rounds", "~%d")),
            row("Rounds (party 0): selection", comm("selection", "rounds", "~%d")),
            row("Overhead vs plain calculation", lambda r: "about %sx" % format(r["performance"]["overhead_factor"], ",")),
            "",
            "Malicious security with abort (honest majority): every share carries an authentication tag (MAC) that "
            "the honest parties check, so a single server that deviates from the protocol is detected and the run "
            "stops without releasing a result. It does not protect against two colluding servers, a server that only "
            "makes the run abort, or owners entering false data. Detection comes from MP-SPDZ's protocol; this "
            "evaluation measures its cost and checks correctness, it does not inject a cheating server.", ""]


def main():
    if not (pipeline.SPDZ / pipeline.RUN_SCRIPT).exists():
        raise SystemExit("MP-SPDZ not found: run inside the Docker image (see docker/README.md)")
    shutil.rmtree(WORK, ignore_errors=True)
    started = time.time()
    res = {"environment": environment()}
    print("performance ...", flush=True)
    res["performance"] = performance()
    print("correctness and privacy ...", flush=True)
    res["correctness"], res["boundary"] = correctness_and_privacy()
    print("scaling ...", flush=True)
    res["scaling"] = scaling_runs()
    res["tradeoffs"] = tradeoffs()
    OUT.mkdir(exist_ok=True)
    if pipeline.LEVEL == "malicious":       # the project default: full report
        (OUT / "results.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        (OUT / "REPORT.md").write_text(report(res), encoding="utf-8", newline="\n")
    else:                                   # comparison data, added to the report as section 5
        (OUT / SEMI_HONEST_RESULTS).write_text(json.dumps(res, indent=2), encoding="utf-8")
    shutil.rmtree(WORK, ignore_errors=True)
    bad = [r["scenario"] for r in res["correctness"] if not r["match"] or r["log_leaks"]] + \
          [r["quantity"] for r in res["scaling"] if not r["correct"]]
    print("done in %.0f s; problems: %s. See evaluation/REPORT.md" % (time.time() - started, bad or "none"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
