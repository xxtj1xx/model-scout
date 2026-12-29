"""Run the review gate in a disposable project. Exit 2 if isolation is unavailable."""
import argparse
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import catalog
import inventory
import patch_lab
import projects
import task_replay


ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = ORIGINAL.replace("a - b", "a + b")
GOAL = "Fix add so it returns the sum of its two arguments. Change only the expression a - b."
TEST = """import unittest
import calc

class Arithmetic(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(calc.add(6, 2), 8)
    def test_negative(self):
        self.assertEqual(calc.add(7, -4), 3)
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def demonstrate(root, model):
    root.mkdir()
    source = root / "calc.py"
    other = root / "labels.py"
    source.write_text(ORIGINAL)
    other.write_text("name = 'first'\n")
    (root / "test_calc.py").write_text(TEST)
    uid = projects.create(dict(root=str(root)))["id"]

    def call(action, **kwargs):
        result = patch_lab.dispatch(dict(action=action, project=uid, **kwargs))
        return result.get("review", result)

    selected = ["calc.py"]
    suite = "Python tests"
    plan = call("plan", goal=GOAL, paths=selected, model=model,
                engine="direct" if model else "standard", check=suite)
    ref = dict(id=plan["id"], planVersion=plan["planVersion"])
    saved = call("list", id=plan["id"])
    require(plan["preview"] == saved["preview"] and ORIGINAL in saved["preview"], "Evidence changed")
    print("Saved task and reloaded the original evidence.", flush=True)
    baseline = call("baseline", check=suite, **ref)["original"]
    if baseline["outcome"] == "blocked":
        require(source.read_text() == ORIGINAL, "Unexpected project change")
        print("Blocked before drafting. Original preserved.", baseline["output"][:400])
        return 2
    require(baseline["outcome"] == "failed" and baseline.get("executed") == 2 and
            "AssertionError" in baseline["output"], "Expected two failing addition checks")
    if model:
        review = call("draft", generation=saved["generation"], **ref)
    else:
        review = call("draft", goal=GOAL, edits=[
            dict(path="calc.py", before="a - b", after="a + b"),
            dict(path="labels.py", before="first", after="second"),
        ])
    require(review["edits"]["calc.py"]["after"] == FIXED, "Expected the exact known fixture edit")
    key = review["id"]
    args = dict(id=key, selected=selected, check=suite)
    checked = call("check", **args)
    require(checked["status"] == "passed" and checked["test"]["executed"] == 2, "Proposal failed")
    outside = "name = 'external change'\n"
    other.write_text(outside)
    require(not call("show", id=key)["approval"], "Stale approval was offered")
    try:
        call("apply", approval=checked["approval"], confirmed=True, **args)
    except ValueError:
        pass
    else:
        raise RuntimeError("Stale approval was accepted")
    require(source.read_text() == ORIGINAL, "Stale attempt changed the source")
    checked = call("check", **args)
    require(checked["status"] == "passed", "Fresh check failed")
    applied = call("apply", approval=checked["approval"], confirmed=True, **args)
    require(source.read_text() == FIXED and other.read_text() == outside, "Wrong files applied")
    replay = task_replay.preview(uid, key)
    require(list(replay["sources"]) == selected and FIXED not in replay["prompt"], "Replay leaked the fix")
    call("undo", approval=applied["approval"], confirmed=True, **args)
    require(source.read_text() == ORIGINAL and other.read_text() == outside, "Undo lost a user edit")
    print("Passed two isolated tests, invalidated a stale approval, applied the selected fix and restored it.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="", help="Generate with this external GGUF ID using Direct CPU")
    parser.add_argument("--list", action="store_true", help="List local candidates without starting a model")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="scout-demo-", dir=ROOT.parent) as tmp:
        # Keep the disposable project outside the private Scout state directory.
        catalog.DATA = Path(tmp) / "data"
        catalog.CACHE = Path(tmp) / "cache"
        catalog.CACHE.mkdir(mode=0o700)
        if args.list:
            for model in inventory.discover().values():
                if (model.fmt == "GGUF" and model.kind in ("text", "vision") and model.complete
                        and sum(part.role == "model" for part in model.parts) == 1):
                    print(model.key, model.title)
            return 0
        return demonstrate(Path(tmp) / "sample", args.model)


if __name__ == "__main__":
    sys.exit(main())
