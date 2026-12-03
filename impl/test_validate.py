#!/usr/bin/env python3
"""Self-test for impl/validate_layout.py (v3).

Each case mutates the stacked JSON (object-level or raw-text level), runs the
validator CLI, and asserts BOTH the exit code AND that the diagnostic output
contains the expected substring. Requires impl/deser built: if the DLL is
missing the suite fails (exit 2) instead of silently skipping the .NET stage.

Run: python3 impl/test_validate.py ; exit 0 = all expectations met.
"""
import copy, json, os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAND = ROOT / "impl/MVLayout2Screen.stacked.json"
DLL = ROOT / "impl/deser/bin/Debug/net8.0/DeserCheck.dll"
K = "L_Screen2_DEFAULT_LL"
BASE_TEXT = CAND.read_text()
BASE = json.loads(BASE_TEXT)

def E(d): return d[K]

# (label, kind, mutator, expected_exit, expected_substring_in_output)
OBJ = "obj"; TXT = "txt"
CASES = [
    ("clean control", OBJ, lambda d: None, 0, "ALL CHECKS PASSED"),
    ("float child H", OBJ, lambda d: E(d)["Layout"]["Layout"][0].__setitem__("H", 67.5), 1, "first difference"),
    ("int32 overflow MiniMap_W", OBJ, lambda d: E(d)["Layout"]["Layout"][0].__setitem__("MiniMap_W", 3000000000), 1, "first difference"),
    ("MinWidth float", OBJ, lambda d: E(d)["Layout"].__setitem__("MinWidth", 1.5), 1, "first difference"),
    ("MinWidth nonzero", OBJ, lambda d: E(d)["Layout"].__setitem__("MinWidth", 500), 1, "first difference"),
    ("Name non-string", OBJ, lambda d: E(d)["Layout"].__setitem__("Name", 5), 1, "first difference"),
    ("child LayoutTypes Table", OBJ, lambda d: E(d)["Layout"]["Layout"][0].__setitem__("LayoutTypes", "Table"), 1, "first difference"),
    ("child LayoutTypes bogus", OBJ, lambda d: E(d)["Layout"]["Layout"][0].__setitem__("LayoutTypes", "BOGUS"), 1, "first difference"),
    ("nested grandchild node", OBJ, lambda d: E(d)["Layout"]["Layout"][0].__setitem__("Layout", [{"W": 10, "H": 10, "LayoutTypes": "FlexH", "Screen": "ScreenInfo1"}]), 1, "first difference"),
    ("Layout null on child", OBJ, lambda d: E(d)["Layout"]["Layout"][0].__setitem__("Layout", None), 1, "first difference"),
    ("Layout false on child", OBJ, lambda d: E(d)["Layout"]["Layout"][0].__setitem__("Layout", False), 1, "first difference"),
    ("Layout object on child", OBJ, lambda d: E(d)["Layout"]["Layout"][0].__setitem__("Layout", {}), 1, "first difference"),
    ("MiniMap deleted", OBJ, lambda d: E(d)["Layout"]["Layout"][0].pop("MiniMap_W"), 1, "first difference"),
    ("MiniMap negative", OBJ, lambda d: E(d)["Layout"].__setitem__("MiniMap_W", -999), 1, "first difference"),
    ("ScreenSizeType Large", OBJ, lambda d: E(d)["ScreenInfo"]["ScreenInfo1"].__setitem__("ScreenSizeType", "Large"), 1, "first difference"),
    ("ScreenInfo99 key", OBJ, lambda d: E(d)["ScreenInfo"].__setitem__("ScreenInfo99", copy.deepcopy(E(d)["ScreenInfo"]["ScreenInfo1"])), 1, "first difference"),
    ("ActionMap drop ToControl", OBJ, lambda d: E(d)["ActionMap"].pop("Screen1_ToControl"), 1, "first difference"),
    ("root back to FlexH", OBJ, lambda d: E(d)["Layout"].__setitem__("LayoutTypes", "FlexH"), 1, "first difference"),
    ("sibling entry touched", OBJ, lambda d: d["L_Screen2_SL_LL"].__setitem__("LayoutSizeType", "LS"), 1, "first difference"),
    # raw-text mutations (invisible to json.dumps-based tests)
    ("txt duplicate exact key H", TXT, lambda t: t.replace('"H": 68', '"H": 67.5, "H": 68', 1), 1, "duplicate key"),
    ("txt case-variant w/h smuggle", TXT, lambda t: t.replace('"W": 240,', '"W": 240, "w": 1, "h": 1,', 1), 1, "case-colliding duplicate"),
    ("txt lowercase layouttypes extra", TXT, lambda t: t.replace('"LayoutTypes": "FlexV"', '"LayoutTypes": "FlexV", "layouttypes": "BOGUS"', 1), 1, "case-colliding"),
    ("txt duplicate target entry garbage-first", TXT, lambda t: '{"L_Screen2_DEFAULT_LL": {"LayoutID": "GARBAGE"}, ' + t[1:], 1, "duplicate key"),
    ("txt top-level entry reorder", TXT, lambda t: _reorder(t), 1, "first difference"),
    ("txt trailing comma", TXT, lambda t: t.replace('"ScreenCount": "Screen2",', '"ScreenCount": "Screen2",,', 1), 1, "does not parse"),
    ("txt NaN literal", TXT, lambda t: t.replace('"H": 68', '"H": NaN', 1), 1, "does not parse"),
]

def _reorder(text):
    d = json.loads(text)
    keys = list(d.keys())
    keys.remove(K); keys.append(K)
    return json.dumps({k: d[k] for k in keys}, indent=2)

def main():
    if not DLL.exists():
        print(f"FATAL: {DLL} not built - suite refuses to skip the .NET stage (dotnet build impl/deser)")
        sys.exit(2)
    bad = 0
    with tempfile.TemporaryDirectory() as td:
        for label, kind, mut, exp_exit, exp_sub in CASES:
            if kind == OBJ:
                d = copy.deepcopy(BASE); mut(d); content = json.dumps(d)
            else:
                content = mut(BASE_TEXT)
            if label != "clean control" and content == BASE_TEXT:
                bad += 1; print(f"[BAD] mutation was a no-op: {label}"); continue
            p = Path(td) / "mut.json"; p.write_text(content)
            r = subprocess.run([sys.executable, str(ROOT / "impl/validate_layout.py"), str(p)],
                               capture_output=True, text=True)
            out = r.stdout + r.stderr
            good = (r.returncode == exp_exit) and (exp_sub in out)
            if not good: bad += 1
            print(f"[{'OK ' if good else 'BAD'}] exit={r.returncode} exp={exp_exit} substr={'yes' if exp_sub in out else 'NO'}  {label}")
            if not good:
                print("   output:", " | ".join(out.strip().splitlines()[-3:])[:300])
    # default candidate, dotnet on by default
    r = subprocess.run([sys.executable, str(ROOT / "impl/validate_layout.py")], capture_output=True, text=True)
    good = r.returncode == 0 and "ALL CHECKS PASSED" in r.stdout
    print(f"[{'OK ' if good else 'BAD'}] default candidate exit={r.returncode}")
    if not good: bad += 1
    # --no-dotnet must say PARTIAL, never ALL CHECKS PASSED
    r = subprocess.run([sys.executable, str(ROOT / "impl/validate_layout.py"), "--no-dotnet"], capture_output=True, text=True)
    good = r.returncode == 0 and "PARTIAL RESULT" in r.stdout and "ALL CHECKS PASSED" not in r.stdout
    print(f"[{'OK ' if good else 'BAD'}] --no-dotnet partial banner exit={r.returncode}")
    if not good: bad += 1
    # deser direct: stock file with --expect-stock must pass; stacked must fail it
    env = dict(os.environ); env.setdefault("DOTNET_ROOT", "/usr/local/share/dotnet")
    r = subprocess.run(["dotnet", str(DLL), "--expect-stock", str(ROOT / "extracted/layouts/ARK/MVLayout2Screen.json")],
                       capture_output=True, text=True, env=env)
    good = r.returncode == 0 and "ASSERTS PASSED" in r.stdout
    print(f"[{'OK ' if good else 'BAD'}] deser --expect-stock on stock")
    if not good: bad += 1
    r = subprocess.run(["dotnet", str(DLL), "--expect-stock", str(CAND)], capture_output=True, text=True, env=env)
    good = r.returncode == 1
    print(f"[{'OK ' if good else 'BAD'}] deser --expect-stock rejects stacked")
    if not good: bad += 1
    print(f"{len(CASES) + 4} cases, {bad} mismatches")
    sys.exit(1 if bad else 0)

if __name__ == "__main__":
    main()
