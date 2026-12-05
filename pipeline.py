"""Run one job through both MPC phases (needs MP-SPDZ in ../MP-SPDZ, e.g. the Docker image).

Phase 1 (Member 2): platform and retailer inputs -> campus_psi -> marketing report,
                    secret (spend, eligible) handoff left with the operators.
Phase 2 (Member 3): supplier quotes -> campus_select -> procurement plan and awards.

Each owner prepares only its own file. Every client writes only its own view.
No oracle is used here. Errors raise PipelineError with a safe, generic code.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from mpc_security import COMPILE_FLAGS, LEVEL, PARTY_BINARY, RUN_SCRIPT
from supplier_prep import PrepError, public_params

ROOT = Path(__file__).resolve().parent
SPDZ = (ROOT.parent / "MP-SPDZ").resolve()
SUPPLIERS = ("S1", "S2", "S3")
TIMEOUT = 300
UNLOGGED_CLIENTS = ("marketing", "procurement")
SECURITY_LABEL = "malicious security with abort" if LEVEL == "malicious" else "semi-honest"


class PipelineError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _check_call(cmd, code, cwd=None):
    try:
        res = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise PipelineError("TIMEOUT")
    if res.returncode != 0:
        raise PipelineError(code)


def _phase(program, clients, port, logs):
    """Start the three operators and the clients; wait for all of them."""
    procs, files = {}, []

    def start(name, cmd, **kw):
        if name in UNLOGGED_CLIENTS:
            # These clients print their own authorized result to their own console.
            # The pipeline must not copy that into shared run logs (SRS: no private
            # results in logs), so their console output is discarded here.
            out = subprocess.DEVNULL
        else:
            out = open(logs / (name + ".log"), "w")
            files.append(out)
        procs[name] = subprocess.Popen([str(c) for c in cmd], stdout=out, stderr=subprocess.STDOUT, **kw)

    try:
        start("operators", [RUN_SCRIPT, program], cwd=SPDZ, env={**os.environ, "PORT": str(port)})
        time.sleep(1)
        for name, cmd in clients:
            start(name, cmd)
        deadline, error = time.time() + TIMEOUT, None
        for proc in procs.values():
            try:
                if proc.wait(timeout=max(1, deadline - time.time())) != 0:
                    error = error or "MPC_FAILED"
            except subprocess.TimeoutExpired:
                error = "TIMEOUT"
                break
        if error:
            raise PipelineError(error)
    finally:
        for proc in procs.values():
            if proc.poll() is None:
                proc.kill()
        for f in files:
            f.close()


def compile_psi():
    _check_call(["./compile.py", *COMPILE_FLAGS, ROOT / "mpc" / "campus_psi.mpc"], "COMPILE_FAILED", cwd=SPDZ)


def compile_select(params):
    _check_call(["./compile.py", *COMPILE_FLAGS, ROOT / "mpc" / "campus_select.mpc", *params], "COMPILE_FAILED", cwd=SPDZ)


def run_job(fixtures, work, port=17000, compile_programs=True):
    """Return ({role: view}, timings) for the job described by `fixtures`.

    compile_programs=False reuses bytecode compiled earlier for the same public
    parameters (used by evaluate_project.py to time compilation separately).
    """
    fixtures, work = Path(fixtures).resolve(), Path(work).resolve()
    if not (SPDZ / RUN_SCRIPT).exists():
        raise PipelineError("MPC_BACKEND_MISSING")
    shutil.rmtree(work, ignore_errors=True)
    inputs, outputs, logs = work / "inputs", work / "outputs", work / "logs"
    for d in (inputs, outputs, logs):
        d.mkdir(parents=True)
    py = sys.executable
    try:
        params = public_params(json.loads((fixtures / "manifest.json").read_text(encoding="utf-8")))
    except (PrepError, KeyError, ValueError, OSError):
        raise PipelineError("INVALID_CONFIGURATION")

    started = time.time()
    # Local preparation: each owner reads only the public manifest and its own file.
    for role in ("platform", "retailer"):
        _check_call([py, ROOT / "owner_prep.py", role, "--fixtures", fixtures, "--out", inputs / (role + ".json")],
                    "INPUT_REJECTED")
    for s in SUPPLIERS:
        _check_call([py, ROOT / "supplier_prep.py", s, "--fixtures", fixtures, "--out", inputs / (s + ".json")],
                    "INPUT_REJECTED")
    prepared = time.time()

    # Phase 1: private intersection-sum (Member 2).
    if compile_programs:
        compile_psi()
    client = ROOT / "clients" / "gateway_client.py"
    _phase("campus_psi", [
        ("platform", [py, client, "platform", "--input", inputs / "platform.json"]),
        ("retailer", [py, client, "retailer", "--input", inputs / "retailer.json"]),
        ("marketing", [py, client, "marketing", "--out", outputs / "marketing.json"]),
    ], port, logs)
    measured = time.time()

    # Phase 2: supplier optimization and selection (Member 3).
    if compile_programs:
        compile_select(params)
    client = ROOT / "clients" / "select_client.py"
    _phase("campus_select-" + "-".join(map(str, params)),
           [(s, [py, client, s, "--input", inputs / (s + ".json"), "--out", outputs / (s + ".json")])
            for s in SUPPLIERS] +
           [("procurement", [py, client, "procurement", "--out", outputs / "procurement.json"])],
           port + 20, logs)
    finished = time.time()

    views = {role: json.loads((outputs / (role + ".json")).read_text(encoding="utf-8"))
             for role in ("marketing", "procurement") + SUPPLIERS}
    views["platform"] = {"state": "COMPLETED"}
    views["coordinator"] = {"state": "COMPLETED"}
    timings = {"preparation_s": round(prepared - started, 2), "measurement_s": round(measured - prepared, 2),
               "selection_s": round(finished - measured, 2), "total_s": round(finished - started, 2)}
    return views, timings
