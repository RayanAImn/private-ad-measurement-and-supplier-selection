"""Demo scenarios for the web page, built from Member 1's fixtures (fictional data only).

Each preset is a full, separately approved job with its own run id, so the registry
treats it as its own scope. Files are written under store/presets/<name>/fixtures.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = ("manifest", "platform", "retailer", "S1", "S2", "S3")


def _baseline(data):
    pass


def _a_below_threshold(data):
    data["platform"]["exposures"]["A"] = list(range(1, 10))      # 9 matched buyers


def _no_stock(data):
    for s in ("S1", "S2", "S3"):
        data[s]["stock"] = 0


def _equal_scores(data):
    data["manifest"]["campaigns"]["A"]["ad_cost"] = 25000          # both scores SAR 390


PRESETS = {
    "baseline": ("demo-001", "SRS example: A wins", _baseline),
    "a_below_threshold": ("demo-002-k9", "Campaign A has only 9 matched buyers", _a_below_threshold),
    "no_stock": ("demo-003-nostock", "No supplier has stock", _no_stock),
    "equal_scores": ("demo-004-tie", "A and B have equal scores", _equal_scores),
}


def build(name, store):
    """Write the preset's fixture files and return their folder."""
    run_id, _, change = PRESETS[name]
    data = {f: json.loads((ROOT / "fixtures" / (f + ".json")).read_text(encoding="utf-8")) for f in FILES}
    change(data)
    for doc in data.values():
        # Every owner binds its input to the same approved job. Each preset is a different
        # dataset, so it gets its own snapshot reference; otherwise the registry would
        # correctly refuse it as a relabeled copy of the baseline scope.
        doc["run_id"] = run_id
        doc["snapshot"] = "fixture-v1" if name == "baseline" else "fixture-v1-" + name
    folder = Path(store) / "presets" / name / "fixtures"
    folder.mkdir(parents=True, exist_ok=True)
    for f, doc in data.items():
        (folder / (f + ".json")).write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return folder


def listing():
    return [{"name": n, "run_id": r, "description": d} for n, (r, d, _) in PRESETS.items()]
