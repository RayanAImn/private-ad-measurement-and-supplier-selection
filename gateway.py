"""Gateway: approve a job, run it once through the MPC pipeline, store role-scoped results.

    python3 gateway.py run [--fixtures DIR]      approve and execute (or return the committed result)
    python3 gateway.py status [RUN_ID]           public run status (all runs if no id)
    python3 gateway.py view RUN_ID ROLE          one role's authorized view
    python3 gateway.py reset --yes               delete the local demo store

Storage (store/, git-ignored, fictional data only):
    store/registry.sqlite            status and metadata only (registry.py)
    store/results/<run_id>/<role>.json   one file per recipient, written before COMPLETED
    store/work/<run_id>/             temporary inputs, shares and logs, removed after each attempt
"""
import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

import pipeline
from registry import Registry, RegistryError
from supplier_prep import PrepError, public_params

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "store"
ROLES = ("marketing", "procurement", "S1", "S2", "S3", "platform", "coordinator")
RUN_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class Gateway:
    def __init__(self, store=STORE, run_job=None, clock=time.time):
        self.store = Path(store)
        (self.store / "results").mkdir(parents=True, exist_ok=True)
        self.registry = Registry(self.store / "registry.sqlite", clock=clock)
        self.run_job = run_job or pipeline.run_job

    def _final(self, run_id):
        return self.store / "results" / run_id

    def _has_all_results(self, run_id):
        return all((self._final(run_id) / (r + ".json")).exists() for r in ROLES)

    def execute(self, fixtures):
        """Run the job in `fixtures` once. Returns its public status."""
        try:
            manifest = json.loads((Path(fixtures) / "manifest.json").read_text(encoding="utf-8"))
            public_params(manifest)
            if not RUN_ID.match(str(manifest.get("run_id", ""))):
                raise PrepError("run id")
        except (PrepError, KeyError, ValueError, OSError):
            raise RegistryError("INVALID_CONFIGURATION")
        run_id = self.registry.approve(manifest)
        if self.registry.begin(run_id) == "COMPLETED":
            return self.registry.status(run_id)
        if self._has_all_results(run_id):
            # Crash after results were committed but before COMPLETED: recover, do not recompute.
            self.registry.complete(run_id, recovered=True)
            return self.registry.status(run_id)

        work = self.store / "work" / run_id
        staging = self.store / "results" / (run_id + ".staging")
        try:
            views, timings = self.run_job(fixtures, work)
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True)
            for role in ROLES:
                (staging / (role + ".json")).write_text(json.dumps(views[role], indent=2), encoding="utf-8")
            shutil.rmtree(self._final(run_id), ignore_errors=True)   # drop any partial leftovers
            staging.replace(self._final(run_id))       # commit results before marking COMPLETED
            self.registry.complete(run_id, timings)
        except pipeline.PipelineError as e:
            self.registry.fail(run_id, e.code)
        except Exception:
            self.registry.fail(run_id, "INTERNAL_ERROR")
        finally:
            shutil.rmtree(work, ignore_errors=True)    # NFR-06: no working copies left behind
            shutil.rmtree(staging, ignore_errors=True)
        return self.registry.status(run_id)

    def view(self, run_id, role):
        """Return only `role`'s authorized result for a completed run."""
        if role not in ROLES:
            raise RegistryError("UNAUTHORIZED_ROLE")
        status = self.registry.status(run_id) if RUN_ID.match(run_id or "") else None
        if status is None or status["state"] != "COMPLETED":
            raise RegistryError("NOT_AVAILABLE")
        return json.loads((self._final(run_id) / (role + ".json")).read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--fixtures", type=Path, default=ROOT / "fixtures")
    p = sub.add_parser("status")
    p.add_argument("run_id", nargs="?")
    p = sub.add_parser("view")
    p.add_argument("run_id")
    p.add_argument("role", choices=ROLES)
    p = sub.add_parser("reset")
    p.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    if args.cmd == "reset":
        if not args.yes:
            parser.error("reset deletes %s; pass --yes" % STORE)
        shutil.rmtree(STORE, ignore_errors=True)
        print("store removed")
        return
    gw = Gateway()
    try:
        if args.cmd == "run":
            out = gw.execute(args.fixtures)
        elif args.cmd == "status":
            out = gw.registry.status(args.run_id) if args.run_id else gw.registry.runs()
        else:
            out = gw.view(args.run_id, args.role)
    except RegistryError as e:
        print(json.dumps({"error": e.code}))
        sys.exit(1)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
