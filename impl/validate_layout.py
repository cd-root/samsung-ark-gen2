#!/usr/bin/env python3
"""Validate a candidate MVLayout2Screen.json (v3, cycle-2 hardened).

Usage: validate_layout.py [candidate.json] [--no-dotnet]
Default candidate impl/MVLayout2Screen.stacked.json. The .NET stage runs by
default (exit 2 if impl/deser DLL missing/stale; override path via DESER_DLL).
--no-dotnet prints a PARTIAL result banner, never ALL CHECKS PASSED.

Primary proof (no restore-and-mask): the candidate must equal, with ordered
keys and strict leaf types at every level, the EXPECTED file built here from
stock + exactly the 13 approved scalar edits in L_Screen2_DEFAULT_LL
(root FlexH->FlexV; child W/H/MiniMap_W x2; ScreenInfo Position/Size x2).
JSON is parsed with duplicate-key rejection (exact AND case-insensitive,
because the device deserializer is PropertyNameCaseInsensitive) and
NaN/Infinity rejection. On top of that, a contract walk checks the C# enum /
int / LayoutParam surface file-wide for explicit failure messages, and
ActionMap targets resolve against the 23-file Ark runtime list
(literal-first; size/switch actions only via orientation suffix, no bare
literal shortcut for switch). Enum vocabularies load from the exact MSView
source files (fail-closed). Exit 0 pass / 1 fail / 2 usage or environment.
"""
import copy, json, os, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAYOUTS = ROOT / "extracted/layouts"
STOCK = LAYOUTS / "ARK/MVLayout2Screen.json"
KEY = "L_Screen2_DEFAULT_LL"
ENUM_DIR = ROOT / "decompiled/MSView/MSView.Models.MVLayout"
INT32_MIN, INT32_MAX = -2147483648, 2147483647

ARK_FILES = [
    "ARK/MVLayout1Screen.json", "ARK/MVLayout2Screen.json", "ARK/MVLayout3Screen.json",
    "ARK/MVLayout4Screen.json", "ARK/MVLayout5Screen.json",
    "Reverse/ARK/MVLayoutReverse3Screen.json", "Reverse/ARK/MVLayoutReverse4Screen.json",
    "Reverse/ARK/MVLayoutReverse5Screen.json",
    "MVLayoutPIP.json", "MVLayoutControl.json", "MVLayoutSingleView.json",
    "UltraWide/MVLayoutUltraWide1Screen.json", "UltraWide/MVLayoutUltraWide2Screen.json",
    "UltraWide/MVLayoutUltraWide3Screen.json",
    "Sero/ARK/MVLayoutSero1Screen.json", "Sero/ARK/MVLayoutSero2Screen.json",
    "Sero/ARK/MVLayoutSero3Screen.json", "Sero/MVLayoutSeroPIP.json",
    "Sero/ARK/MVLayoutSeroControl.json",
    "UltraWide/Sero/ARK/MVLayoutUltraWideSero1Screen.json",
    "UltraWide/Sero/ARK/MVLayoutUltraWideSero2Screen.json",
    "UltraWide/Sero/ARK/MVLayoutUltraWideSero3Screen.json",
    "Sero/MVLayoutSeroSingleView.json",
]
FLUX_LAYOUTTYPES = {"FlexV", "FlexH", "Linear", "Frame", "Table", "Box", "None"}
FLUX_ALIGNS = {"none", "TopLeft", "TopCenter", "TopRight", "CenterLeft", "Center",
               "CenterRight", "BottomLeft", "BottomCenter", "BottomRight"}
SIZE_ACTIONS = re.compile(r"^Screen\d_To(Small|MediumSmall|Medium|MediumLarge|Large)$")
SWITCH_ACTIONS = {"Screen_Switch", "Column_Switch"}
ORIENT_SUFFIXES = ["_LL", "_LP", "_PL", "_PP"]

def fail(msg, code=1):
    print(f"FAIL: {msg}"); sys.exit(code)

def ok(msg):
    print(f"PASS: {msg}")

class DupError(ValueError):
    pass

def no_dups(pairs):
    seen, seen_fold, out = set(), set(), {}
    for k, v in pairs:
        if k in seen:
            raise DupError(f"duplicate key {k!r}")
        if k.casefold() in seen_fold:
            raise DupError(f"case-colliding duplicate key {k!r} (device deserializer is case-insensitive)")
        seen.add(k); seen_fold.add(k.casefold()); out[k] = v
    return out

def no_const(x):
    raise DupError(f"non-finite constant {x}")

def load(p, strict=True):
    try:
        text = Path(p).read_text(encoding="utf-8-sig")
        if strict:
            return json.loads(text, object_pairs_hook=no_dups, parse_constant=no_const)
        return json.loads(text)
    except SystemExit:
        raise
    except Exception as e:
        fail(f"{p} does not parse (strict): {e}")

def parse_enum(cs_name, enum_name):
    f = ENUM_DIR / cs_name
    if not f.exists():
        fail(f"enum source missing: {f} (fail-closed)", 2)
    text = f.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"enum\s+" + enum_name + r"\s*\{(.*?)\}", text, re.S)
    if not m:
        fail(f"enum {enum_name} not found in {f} (fail-closed)", 2)
    members = [re.sub(r"=.*$", "", s).strip() for s in m.group(1).replace("\n", " ").split(",")]
    members = [s for s in members if s]
    if len(members) < 2:
        fail(f"enum {enum_name} parsed to {members} (fail-closed)", 2)
    return set(members)

def vocab():
    return {
        "RotationType": parse_enum("DeviceRotationType.cs", "DeviceRotationType"),
        "ScreenCount": parse_enum("ScreenType.cs", "ScreenType"),
        "LayoutSizeType": parse_enum("LayoutSizeType.cs", "LayoutSizeType"),
        "ScreenRotationType": parse_enum("ScreenRotationType.cs", "ScreenRotationType"),
        "ScreenSizeType": parse_enum("ScreenSizeType.cs", "ScreenSizeType"),
        "ScreenInfo": parse_enum("ScreenInfo.cs", "ScreenInfo"),
        "LayoutChangeAction": parse_enum("LayoutChangeAction.cs", "LayoutChangeAction"),
    }

def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)

def is_int32(v):
    return is_int(v) and INT32_MIN <= v <= INT32_MAX

def expected_from(stock):
    exp = copy.deepcopy(stock)
    e = exp[KEY]
    e["Layout"]["LayoutTypes"] = "FlexV"
    for child, h in zip(e["Layout"]["Layout"], (68, 67)):
        child["W"] = 240; child["H"] = h; child["MiniMap_W"] = 23
    e["ScreenInfo"]["ScreenInfo1"]["Position"] = {"x": 0, "y": 0}
    e["ScreenInfo"]["ScreenInfo1"]["Size"] = {"w": 240, "h": 68}
    e["ScreenInfo"]["ScreenInfo2"]["Position"] = {"x": 0, "y": 68}
    e["ScreenInfo"]["ScreenInfo2"]["Size"] = {"w": 240, "h": 67}
    return exp

def strict_equal(a, b, path):
    """Ordered-key, type-strict deep equality. Returns first difference path or None."""
    if type(a) is not type(b):
        # int vs float with equal value still differs in JSON text semantics for int fields
        return f"{path}: type {type(a).__name__} != {type(b).__name__} ({a!r} vs {b!r})"
    if isinstance(a, dict):
        if list(a.keys()) != list(b.keys()):
            return f"{path}: key order/set {[k for k in a]} != {[k for k in b]}"
        for k in a:
            r = strict_equal(a[k], b[k], f"{path}.{k}")
            if r: return r
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: list length {len(a)} != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            r = strict_equal(x, y, f"{path}[{i}]")
            if r: return r
        return None
    if a != b:
        return f"{path}: {a!r} != {b!r}"
    return None

def check_layout_tree(node, path):
    if not isinstance(node, dict):
        fail(f"{path} not an object")
    for k in ("W", "H", "MiniMap_W", "MiniMap_H", "MinWidth"):
        if k in node and not is_int32(node[k]):
            fail(f"{path}.{k}={node[k]!r} not int32 (C# int; bad value aborts whole list load)")
    for k in ("Name", "ThemeBackgroundColorChip", "Screen"):
        if k in node and node[k] is not None and not isinstance(node[k], str):
            fail(f"{path}.{k}={node[k]!r} not string")
    if "LayoutTypes" in node and node["LayoutTypes"] not in FLUX_LAYOUTTYPES:
        fail(f"{path}.LayoutTypes={node['LayoutTypes']!r} not in FLUX LayoutTypes")
    lp = node.get("LayoutParam")
    if lp is not None:
        if not isinstance(lp, dict):
            fail(f"{path}.LayoutParam not an object")
        if "Align" in lp and lp["Align"] not in FLUX_ALIGNS:
            fail(f"{path}.LayoutParam.Align={lp['Align']!r} not in FLUX Aligns")
        if "ItemGap" in lp and not is_int32(lp["ItemGap"]):
            fail(f"{path}.LayoutParam.ItemGap={lp['ItemGap']!r} not int32")
        if "Priority" in lp and (not is_int32(lp["Priority"]) or lp["Priority"] > 100):
            fail(f"{path}.LayoutParam.Priority={lp['Priority']!r} invalid (real setter throws above 100)")
        if "Padding" in lp:
            if not isinstance(lp["Padding"], dict):
                fail(f"{path}.LayoutParam.Padding not an object")
            for side in ("Top", "Bottom", "Left", "Right", "All"):
                if side in lp["Padding"] and not is_int32(lp["Padding"][side]):
                    fail(f"{path}.LayoutParam.Padding.{side} not int32")
    lay = node.get("Layout")
    if lay is not None:
        if not isinstance(lay, list):
            fail(f"{path}.Layout not a list (C# List<MVLayoutJson>)")
        for i, c in enumerate(lay):
            check_layout_tree(c, f"{path}.Layout[{i}]")

def check_entry(name, e, V, ark_ids):
    if not isinstance(e, dict):
        fail(f"{name} not an object")
    for field in ("RotationType", "ScreenCount", "LayoutSizeType"):
        if field in e and e[field] not in V[field]:
            fail(f"{name}.{field}={e[field]!r} not in {field} enum")
    if e.get("Layout") is not None:
        check_layout_tree(e["Layout"], f"{name}.Layout")
    for si, info in (e.get("ScreenInfo") or {}).items():
        if si not in V["ScreenInfo"]:
            fail(f"{name}.ScreenInfo key {si!r} not in ScreenInfo enum")
        if not isinstance(info, dict):
            fail(f"{name}.ScreenInfo.{si} not an object")
        for field in ("ScreenRotationType", "ScreenSizeType"):
            if field in info and info[field] not in V[field]:
                fail(f"{name}.ScreenInfo.{si}.{field}={info[field]!r} not in {field} enum")
        for sect in ("Position", "Size"):
            for axis, v in (info.get(sect) or {}).items():
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    fail(f"{name}.ScreenInfo.{si}.{sect}.{axis} not numeric")
    orient = name[-2:] if name[-2:] in ("LL", "LP", "PL", "PP") else None
    for act, tgt in (e.get("ActionMap") or {}).items():
        if act not in V["LayoutChangeAction"]:
            fail(f"{name}.ActionMap key {act!r} not in LayoutChangeAction enum")
        if SIZE_ACTIONS.match(act):
            # GetScreenSizeChangeNextLayout: literal first, then current-orientation suffix.
            cands = [tgt] + ([tgt + "_" + orient] if orient else []) + [tgt + s for s in ORIENT_SUFFIXES]
            if not any(c in ark_ids for c in cands):
                fail(f"{name}.ActionMap[{act}]={tgt!r} unresolvable (size-change resolver, Ark list)")
        elif act in SWITCH_ACTIONS:
            # GetScreenSwitchNextLayout: target + SWAPPED orientation of the current layout.
            swapped = orient[::-1] if orient else None
            if not (swapped and (tgt + "_" + swapped) in ark_ids):
                fail(f"{name}.ActionMap[{act}]={tgt!r} unresolvable (switch resolver needs swapped-orientation target, Ark list)")
        elif tgt not in ark_ids:
            fail(f"{name}.ActionMap[{act}]={tgt!r} unresolvable (literal, Ark list)")

def main():
    argv = sys.argv[1:]
    use_dotnet = "--no-dotnet" not in argv
    argv = [a for a in argv if a != "--no-dotnet"]
    if len(argv) > 1 or any(a.startswith("--") for a in argv):
        fail("usage: validate_layout.py [candidate.json] [--no-dotnet]", 2)
    cand = Path(argv[0]) if argv else ROOT / "impl/MVLayout2Screen.stacked.json"

    V = vocab()
    ok(f"enum vocabularies parsed from MSView sources (LayoutChangeAction={len(V['LayoutChangeAction'])})")

    ark_ids = set()
    for rel in ARK_FILES:
        p = LAYOUTS / rel
        if not p.exists():
            fail(f"Ark-list file missing: {rel} (fail-closed)", 2)
        ark_ids |= set(load(p, strict=False).keys())
    ok(f"Ark runtime list: {len(ARK_FILES)} files, {len(ark_ids)} layout ids")

    import hashlib
    if hashlib.sha256(STOCK.read_bytes()).hexdigest() != "d4a4dedaf8e269d3e0cfb7480bfc47ec151a74a9e6f9c8c701245c55f4d788db":
        fail("stock input sha256 != pinned device-verified stock", 2)
    stock = load(STOCK, strict=False)
    if KEY not in stock:
        fail(f"stock file lacks {KEY}", 2)
    new = load(cand)  # strict: dup/case-colliding keys, NaN rejected here
    if not isinstance(new, dict):
        fail("candidate top level is not a JSON object")
    ok("candidate parses strict (no duplicate/case-colliding keys, no NaN/Infinity)")

    exp = expected_from(stock)
    diff = strict_equal(new, exp, "$")
    if diff:
        # Distinguish top-level shape problems for a clearer first message.
        fail(f"candidate != stock+13 approved scalars; first difference at {diff}")
    ok("candidate == stock + exactly the 13 approved scalar edits (ordered, type-strict)")

    for name, e in new.items():
        if not isinstance(e, dict):
            fail(f"entry {name} is not an object")
        check_entry(name, e, V, ark_ids)
    ok("whole file passes C# enum/int32/LayoutParam/ActionMap contract walk")

    for req in ("Screen1_ToControl", "Screen2_ToControl", "Device_Rotate"):
        if req not in new[KEY].get("ActionMap", {}):
            fail(f"required action {req} missing")
    ok("required Control/Rotate actions present")

    if use_dotnet:
        dll = Path(os.environ.get("DESER_DLL", ROOT / "impl/deser/bin/Debug/net8.0/DeserCheck.dll"))
        src = ROOT / "impl/deser/Program.cs"
        if not dll.exists():
            fail(f"DeserCheck.dll not built: {dll} (dotnet build impl/deser)", 2)
        if src.exists() and dll.stat().st_mtime < src.stat().st_mtime:
            fail("DeserCheck.dll is older than Program.cs - rebuild (dotnet build impl/deser)", 2)
        env = dict(os.environ); env.setdefault("DOTNET_ROOT", "/usr/local/share/dotnet")
        try:
            r = subprocess.run(["dotnet", str(dll), "--expect-stacked", str(cand)],
                               capture_output=True, text=True, env=env)
        except FileNotFoundError:
            fail("dotnet executable not found on PATH", 2)
        sys.stdout.write(r.stdout)
        if r.stderr.strip():
            print(r.stderr.strip()[:2000])
        if r.returncode != 0:
            fail(".NET deserialize/assert check failed")
        ok(".NET deserialize + typed-geometry asserts clean")
        print("ALL CHECKS PASSED")
    else:
        print("PARTIAL RESULT: python checks passed; .NET stage skipped (--no-dotnet)")

if __name__ == "__main__":
    main()
