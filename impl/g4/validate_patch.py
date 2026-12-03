#!/usr/bin/env python3
"""Validate patched MSView.dll builds (noop and ratio32) for Ark G4.

Stdlib only. Modeled on impl/validate_layout.py.
Usage:
    python3 impl/g4/validate_patch.py [noop|ratio|all]   (default: all)

Importable API for tests:
    from validate_patch import validate
    res = validate(path, kind)  # kind in ("noop", "ratio"); bool(res) is True iff all checks pass
"""
from __future__ import annotations

import dataclasses
import difflib
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

G4_DIR = Path(__file__).resolve().parent
REPO_ROOT = G4_DIR.parent.parent
ORIG_DLL = G4_DIR / "orig" / "MSView.dll"
OUT_DIR = G4_DIR / "out"
ARKPATCH_BIN = G4_DIR / "patch" / "bin" / "out" / "ArkPatch"

PINNED_ORIG_SHA256 = "006beb1eb26954f52edaefed07d023cc6336c8098d315316b971d67389490620"
PINNED_ORIG_SIZE = 3874816

APP_LAUNCHER = "MSView.Controls.Common.AppLauncher"
PE_MACHINE_I386 = 0x014C
COMIMAGE_FLAGS_ILONLY = 0x00000001

BUILD_SPECS: dict[str, dict[str, Any]] = {
    "noop": {
        "dll": OUT_DIR / "MSView.noop.dll",
        "diff": OUT_DIR / "MSView.noop.applauncher.diff.txt",
        "label": "MSView.noop.dll",
        "added": {"Mark", "MarkS1", "MarkS2"},
        "changed": {
            ("06001035", f"{APP_LAUNCHER}::LaunchTVViewerAppWithSourceInfo"),
            ("0600103b", f"{APP_LAUNCHER}::GetScreenRatioValue"),
        },
        "expect_marker": True,
    },
    "ratio": {
        "dll": OUT_DIR / "MSView.ratio32.dll",
        "diff": OUT_DIR / "MSView.ratio32.applauncher.diff.txt",
        "label": "MSView.ratio32.dll",
        "added": {"IsStacked", "ResolveTargetState"},
        "changed": {
            ("06001035", f"{APP_LAUNCHER}::LaunchTVViewerAppWithSourceInfo"),
            ("06001036", f"{APP_LAUNCHER}::LaunchTVViewerAppWithSource"),
            ("0600103b", f"{APP_LAUNCHER}::GetScreenRatioValue"),
        },
        "expect_marker": False,
    },
}

_INSPECT_TYPE_RE = re.compile(r"^== TYPE (\S+) base=")
_INSPECT_METHOD_RE = re.compile(r"^-- METHOD ([0-9a-fA-F]{8}) (.+?) sig=")
_INSPECT_INSTR_RE = re.compile(r"^\s+(\d+)\s+([a-z0-9_.]+)(?:\s+(.*))?$")
_INSPECT_EH_RE = re.compile(
    r"^\s+EH\s+(\S+)\s+try\s+(\d+)-(\d+)\s+handler\s+(\d+)-(\d+)\s+catch\s*(.*)$"
)
_CS_METHOD_RE = re.compile(
    r"^\t(?:public|private|protected|internal)\s+"
    r"(?:static\s+|override\s+|virtual\s+|async\s+|new\s+|sealed\s+|extern\s+|unsafe\s+)*"
    r"[\w<>?\[\],.\s]+\s+(\w+)\s*\("
)


@dataclasses.dataclass
class ValidationResult:
    kind: str
    path: Path
    ok: bool
    passes: list[str] = dataclasses.field(default_factory=list)
    failures: list[str] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)
    counts: dict[str, int] = dataclasses.field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.ok


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve_dotnet_env() -> dict[str, str]:
    env = dict(os.environ)
    candidates: list[Path] = []
    if env.get("DOTNET_ROOT"):
        candidates.append(Path(env["DOTNET_ROOT"]) / "dotnet")
    candidates.append(Path("/usr/local/share/dotnet/dotnet"))
    which = shutil.which("dotnet")
    if which:
        candidates.append(Path(which))
    candidates.append(Path("/root/.dotnet8/dotnet"))

    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            env["DOTNET_ROOT"] = str(cand.parent)
            env["PATH"] = f"{cand.parent}:{env.get('PATH', '')}"
            break
    env["DOTNET_ROLL_FORWARD"] = "LatestMajor"
    return env


def resolve_ilspycmd() -> Path | None:
    cand = Path.home() / ".dotnet" / "tools" / "ilspycmd"
    if cand.is_file() and os.access(cand, os.X_OK):
        return cand
    which = shutil.which("ilspycmd")
    if which:
        return Path(which)
    return None


def parse_pe_clr(data: bytes) -> dict[str, Any]:
    """Parse PE/COFF + CLR (IMAGE_COR20_HEADER) fields in pure Python."""
    size = len(data)
    if size < 0x40:
        raise ValueError(f"file too small for DOS header ({size} bytes)")
    if data[:2] != b"MZ":
        raise ValueError(f"bad DOS magic: {data[:2]!r}")
    lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if lfanew + 24 > size:
        raise ValueError(f"e_lfanew 0x{lfanew:x} out of range (file size {size})")
    if data[lfanew : lfanew + 4] != b"PE\x00\x00":
        raise ValueError(f"bad PE signature at 0x{lfanew:x}: {data[lfanew:lfanew+4]!r}")

    machine, num_sections, _, _, _, opt_size, _ = struct.unpack_from(
        "<HHIIIHH", data, lfanew + 4
    )
    opt_off = lfanew + 24
    if opt_off + opt_size > size or opt_size < 2:
        raise ValueError(f"optional header out of bounds (off=0x{opt_off:x}, size={opt_size})")

    magic = struct.unpack_from("<H", data, opt_off)[0]
    if magic == 0x010B:  # PE32
        num_rva_off = opt_off + 92
        dd_off = opt_off + 96
    elif magic == 0x020B:  # PE32+
        num_rva_off = opt_off + 108
        dd_off = opt_off + 112
    else:
        raise ValueError(f"unknown OptionalHeader magic: 0x{magic:04x}")

    if num_rva_off + 4 > opt_off + opt_size:
        raise ValueError("optional header too small for NumberOfRvaAndSizes")
    num_rva = struct.unpack_from("<I", data, num_rva_off)[0]
    if num_rva <= 14:
        raise ValueError(f"NumberOfRvaAndSizes={num_rva} lacks CLR directory (index 14)")
    cli_dir_off = dd_off + 14 * 8
    if cli_dir_off + 8 > opt_off + opt_size or cli_dir_off + 8 > size:
        raise ValueError("CLR data directory entry out of bounds")
    cli_rva, cli_size = struct.unpack_from("<II", data, cli_dir_off)
    if cli_rva == 0 or cli_size < 72:
        raise ValueError(f"missing/invalid CLR header directory: rva=0x{cli_rva:x} size={cli_size}")

    sec_off = opt_off + opt_size
    if sec_off + num_sections * 40 > size:
        raise ValueError(f"section table truncated (num_sections={num_sections})")

    sections = []
    cli_foff = None
    for i in range(num_sections):
        s_off = sec_off + i * 40
        raw_name = data[s_off : s_off + 8].rstrip(b"\x00").decode("ascii", "replace")
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, s_off + 8)
        if rsize > 0 and rptr + rsize > size:
            raise ValueError(
                f"section {raw_name!r} raw data truncated (rptr=0x{rptr:x}, rsize=0x{rsize:x}, file={size})"
            )
        sections.append(
            {"name": raw_name, "vsize": vsize, "va": va, "rsize": rsize, "rptr": rptr}
        )
        span = max(vsize, rsize)
        if cli_foff is None and va <= cli_rva < va + span:
            delta = cli_rva - va
            if delta + 72 > rsize:
                raise ValueError(f"CLR header extends past section {raw_name!r} raw data")
            cli_foff = rptr + delta

    if cli_foff is None:
        raise ValueError(f"CLR header RVA 0x{cli_rva:x} not mapped by any section")
    if cli_foff + 72 > size:
        raise ValueError(f"CLR header at 0x{cli_foff:x} truncated")

    (
        cb,
        maj_rt,
        min_rt,
        md_rva,
        md_size,
        cor_flags,
        _entry_point,
        _res_rva,
        _res_size,
        sn_rva,
        sn_size,
        _cm_rva,
        _cm_size,
        _vt_rva,
        _vt_size,
        _ea_rva,
        _ea_size,
        mnh_rva,
        mnh_size,
    ) = struct.unpack_from("<IHHIIIIIIIIIIIIIIII", data, cli_foff)

    if cb < 72:
        raise ValueError(f"IMAGE_COR20_HEADER.cb={cb} < 72")
    if md_rva == 0 or md_size == 0:
        raise ValueError(f"IMAGE_COR20_HEADER.MetaData empty: ({md_rva}, {md_size})")

    return {
        "machine": machine,
        "magic": magic,
        "num_sections": num_sections,
        "sections": sections,
        "cli_rva": cli_rva,
        "cli_size": cli_size,
        "cli_foff": cli_foff,
        "runtime_version": (maj_rt, min_rt),
        "cor_flags": cor_flags,
        "strong_name_signature": (sn_rva, sn_size),
        "managed_native_header": (mnh_rva, mnh_size),
    }


def run_arkpatch_dump(dll: Path, env: dict[str, str]) -> dict[str, tuple[str, str]]:
    """Run `ArkPatch dump` and return {token_hex: (Type::Method, sha256)}."""
    with tempfile.TemporaryDirectory(prefix="arkval-dump-") as td:
        out_txt = Path(td) / "dump.txt"
        r = subprocess.run(
            [str(ARKPATCH_BIN), "dump", str(dll), str(out_txt)],
            env=env,
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            err = (r.stderr or r.stdout).strip().splitlines()
            tail = err[-1] if err else "no output"
            raise RuntimeError(f"ArkPatch dump failed (exit {r.returncode}): {tail}")
        if not out_txt.is_file():
            raise RuntimeError("ArkPatch dump produced no output file")
        lines = out_txt.read_text(encoding="utf-8").splitlines()

    methods: dict[str, tuple[str, str]] = {}
    for lineno, line in enumerate(lines, 1):
        if not line.strip():
            continue
        first_sp = line.find(" ")
        last_sp = line.rfind(" ")
        if first_sp <= 0 or last_sp <= first_sp:
            raise RuntimeError(f"malformed dump line {lineno}: {line!r}")
        token = line[:first_sp].lower()
        fullname = line[first_sp + 1 : last_sp]
        digest = line[last_sp + 1 :].lower()
        if len(token) != 8 or len(digest) != 64:
            raise RuntimeError(f"malformed token/hash on dump line {lineno}: {line!r}")
        if token in methods:
            raise RuntimeError(f"duplicate method token {token} in dump of {dll}")
        methods[token] = (fullname, digest)
    if not methods:
        raise RuntimeError(f"ArkPatch dump returned 0 methods for {dll}")
    return methods


def run_arkpatch_inspect(
    dll: Path, type_sub: str, meth_sub: str, env: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """Run `ArkPatch inspect` and parse exact methods on `type_sub`."""
    r = subprocess.run(
        [str(ARKPATCH_BIN), "inspect", str(dll), type_sub, meth_sub],
        env=env,
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        err = (r.stderr or r.stdout).strip().splitlines()
        tail = err[-1] if err else "no output"
        raise RuntimeError(f"ArkPatch inspect failed (exit {r.returncode}): {tail}")

    parsed: dict[str, dict[str, Any]] = {}
    cur_type: str | None = None
    cur_method: dict[str, Any] | None = None

    for line in r.stdout.splitlines():
        tm = _INSPECT_TYPE_RE.match(line)
        if tm:
            cur_type = tm.group(1)
            cur_method = None
            continue
        if cur_type != type_sub:
            continue
        mm = _INSPECT_METHOD_RE.match(line)
        if mm:
            token = mm.group(1).lower()
            full_sig = mm.group(2)
            # Extract method name between "::" and "("
            mname = full_sig
            if "::" in full_sig:
                after_cc = full_sig.split("::", 1)[1]
                mname = after_cc.split("(", 1)[0]
            cur_method = {
                "token": token,
                "name": mname,
                "full": full_sig,
                "instrs": [],
                "ehs": [],
            }
            parsed[mname] = cur_method
            continue
        if cur_method is None:
            continue
        em = _INSPECT_EH_RE.match(line)
        if em:
            cur_method["ehs"].append(
                {
                    "type": em.group(1),
                    "try_start": int(em.group(2)),
                    "try_end": int(em.group(3)),
                    "handler_start": int(em.group(4)),
                    "handler_end": int(em.group(5)),
                    "catch": em.group(6).strip(),
                }
            )
            continue
        im = _INSPECT_INSTR_RE.match(line)
        if im:
            cur_method["instrs"].append(
                (int(im.group(1)), im.group(2), (im.group(3) or "").strip())
            )
    return parsed


def run_ilspycmd(dll: Path, env: dict[str, str]) -> list[str]:
    ilspy = resolve_ilspycmd()
    if ilspy is None:
        raise RuntimeError("ilspycmd not found (expected ~/.dotnet/tools/ilspycmd or PATH)")
    r = subprocess.run(
        [str(ilspy), str(dll), "-t", APP_LAUNCHER],
        env=env,
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        err = (r.stderr or r.stdout).strip().splitlines()
        tail = err[-1] if err else "no output"
        raise RuntimeError(f"ilspycmd failed (exit {r.returncode}): {tail}")
    lines = r.stdout.splitlines()
    if not lines:
        raise RuntimeError(f"ilspycmd produced empty output for {dll}")
    return lines


def find_diff_enclosing_methods(
    orig_lines: list[str], build_lines: list[str]
) -> tuple[set[str], list[str]]:
    """Heuristic: locate enclosing AppLauncher method name for every changed C# line."""

    def enclosing_method(lines: list[str], idx: int) -> str | None:
        for j in range(min(idx, len(lines) - 1), -1, -1):
            ln = lines[j]
            m = _CS_METHOD_RE.match(ln)
            if m:
                return m.group(1)
            if ln.startswith("public class ") or ln.startswith("namespace "):
                return None
        return None

    methods: set[str] = set()
    top_level_other: list[str] = []
    sm = difflib.SequenceMatcher(None, orig_lines, build_lines)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        for i in range(i1, i2):
            stripped = orig_lines[i].strip()
            if not stripped or stripped.startswith("using "):
                continue
            m = enclosing_method(orig_lines, i)
            if m is None:
                top_level_other.append(f"orig:{i+1}: {stripped[:80]}")
            else:
                methods.add(m)
        for j in range(j1, j2):
            stripped = build_lines[j].strip()
            if not stripped or stripped.startswith("using "):
                continue
            m = enclosing_method(build_lines, j)
            if m is None:
                top_level_other.append(f"build:{j+1}: {stripped[:80]}")
            else:
                methods.add(m)
    return methods, top_level_other


def _check_il_shape_ratio(
    dll: Path, env: dict[str, str], record_pass, record_fail
) -> None:
    # 1. IsStacked
    try:
        is_stacked_map = run_arkpatch_inspect(dll, APP_LAUNCHER, "IsStacked", env)
    except RuntimeError as e:
        record_fail(f"[il-shape:IsStacked] {e}")
        is_stacked_map = {}

    if "IsStacked" not in is_stacked_map:
        record_fail("[il-shape:IsStacked] method IsStacked not found on AppLauncher")
    else:
        instrs = is_stacked_map["IsStacked"]["instrs"]
        r4_ops = [op for _, oc, op in instrs if oc == "ldc.r4"]
        missing_floats = [lit for lit in ("240", "68", "67") if lit not in r4_ops]
        if missing_floats or r4_ops.count("240") < 2:
            record_fail(
                f"[il-shape:IsStacked] ldc.r4 literals mismatch: got {r4_ops}, expected 240 (x2), 68, 67"
            )
        else:
            record_pass(f"[il-shape:IsStacked] ldc.r4 literals present: {r4_ops}")

        try_get_calls = [
            (idx, op)
            for idx, oc, op in instrs
            if oc in ("call", "callvirt")
            and "Dictionary`2<MSView.Models.MVLayout.ScreenInfo," in op
            and "::TryGetValue(" in op
        ]
        if len(try_get_calls) < 2:
            record_fail(
                f"[il-shape:IsStacked] expected >=2 Dictionary<ScreenInfo,...>::TryGetValue calls, found {len(try_get_calls)}"
            )
        else:
            record_pass(
                f"[il-shape:IsStacked] Dictionary<ScreenInfo,...>::TryGetValue calls={len(try_get_calls)}"
            )

        layout_cmp_ok = False
        for k in range(len(instrs) - 2):
            _, oc0, op0 = instrs[k]
            _, oc1, _ = instrs[k + 1]
            _, oc2, _ = instrs[k + 2]
            if (
                oc0 in ("call", "callvirt")
                and "::get_LayoutTypes()" in op0
                and oc1 == "ldc.i4.0"
                and oc2 in ("bne.un", "bne.un.s", "beq", "beq.s", "ceq")
            ):
                layout_cmp_ok = True
                break
        if not layout_cmp_ok:
            record_fail(
                "[il-shape:IsStacked] missing get_LayoutTypes() compared against ldc.i4.0 (FlexV)"
            )
        else:
            record_pass(
                "[il-shape:IsStacked] get_LayoutTypes() compared against ldc.i4.0 (FlexV)"
            )

        has_layout_key = any(
            oc == "ldstr" and op == '"L_Screen2_DEFAULT_LL"' for _, oc, op in instrs
        )
        if not has_layout_key:
            record_fail('[il-shape:IsStacked] missing ldstr "L_Screen2_DEFAULT_LL"')
        else:
            record_pass('[il-shape:IsStacked] ldstr "L_Screen2_DEFAULT_LL" present')

    # 2. GetScreenRatioValue
    try:
        gsr_map = run_arkpatch_inspect(dll, APP_LAUNCHER, "GetScreenRatioValue", env)
    except RuntimeError as e:
        record_fail(f"[il-shape:GetScreenRatioValue] {e}")
        gsr_map = {}

    if "GetScreenRatioValue" not in gsr_map:
        record_fail(
            "[il-shape:GetScreenRatioValue] method GetScreenRatioValue not found on AppLauncher"
        )
    else:
        instrs = gsr_map["GetScreenRatioValue"]["instrs"]
        idx_is_stacked = next(
            (
                idx
                for idx, oc, op in instrs
                if oc in ("call", "callvirt") and f"{APP_LAUNCHER}::IsStacked(" in op
            ),
            None,
        )
        idx_32_9 = next(
            (idx for idx, oc, op in instrs if oc == "ldstr" and op == '"32_9"'),
            None,
        )
        idx_map = next(
            (
                idx
                for idx, oc, op in instrs
                if oc == "ldsfld" and f"{APP_LAUNCHER}::ScreenRatioValueMap" in op
            ),
            None,
        )
        if idx_is_stacked is None or idx_32_9 is None or idx_map is None:
            record_fail(
                f"[il-shape:GetScreenRatioValue] missing expected IL anchor: "
                f"IsStacked={idx_is_stacked} ldstr_32_9={idx_32_9} ScreenRatioValueMap={idx_map}"
            )
        elif not (idx_is_stacked < idx_32_9 < idx_map):
            record_fail(
                f"[il-shape:GetScreenRatioValue] wrong order: "
                f"IsStacked@{idx_is_stacked}, ldstr 32_9@{idx_32_9}, ScreenRatioValueMap@{idx_map}"
            )
        else:
            record_pass(
                f"[il-shape:GetScreenRatioValue] IsStacked@{idx_is_stacked} < ldstr \"32_9\"@{idx_32_9} "
                f"< ScreenRatioValueMap@{idx_map}"
            )


def _check_il_shape_noop(
    dll: Path, env: dict[str, str], record_pass, record_fail
) -> None:
    # 1. Mark
    try:
        mark_map = run_arkpatch_inspect(dll, APP_LAUNCHER, "Mark", env)
    except RuntimeError as e:
        record_fail(f"[il-shape:Mark] {e}")
        mark_map = {}

    if "Mark" not in mark_map:
        record_fail("[il-shape:Mark] method Mark not found on AppLauncher")
    else:
        m = mark_map["Mark"]
        instrs = m["instrs"]
        ehs = m["ehs"]
        idx_path = next(
            (
                idx
                for idx, oc, op in instrs
                if oc == "ldstr" and op == '"/run/user/5001/ark-g4-marker.log"'
            ),
            None,
        )
        idx_append = next(
            (
                idx
                for idx, oc, op in instrs
                if oc in ("call", "callvirt") and "System.IO.File::AppendAllText(" in op
            ),
            None,
        )
        if idx_path is None:
            record_fail('[il-shape:Mark] missing ldstr "/run/user/5001/ark-g4-marker.log"')
        else:
            record_pass(f'[il-shape:Mark] ldstr "/run/user/5001/ark-g4-marker.log"@{idx_path}')

        if idx_append is None:
            record_fail("[il-shape:Mark] missing call to System.IO.File::AppendAllText")
        else:
            covering_eh = [
                eh
                for eh in ehs
                if eh["type"] == "Catch"
                and eh["catch"] == "System.Exception"
                and eh["try_start"] <= idx_append < eh["try_end"]
            ]
            if not covering_eh:
                record_fail(
                    f"[il-shape:Mark] File::AppendAllText@{idx_append} not covered by EH Catch(System.Exception); ehs={ehs}"
                )
            else:
                eh0 = covering_eh[0]
                record_pass(
                    f"[il-shape:Mark] File::AppendAllText@{idx_append} inside "
                    f"EH Catch(System.Exception) try {eh0['try_start']}-{eh0['try_end']} "
                    f"handler {eh0['handler_start']}-{eh0['handler_end']}"
                )

    # 2. GetScreenRatioValue must NOT call IsStacked
    try:
        gsr_map = run_arkpatch_inspect(dll, APP_LAUNCHER, "GetScreenRatioValue", env)
    except RuntimeError as e:
        record_fail(f"[il-shape:GetScreenRatioValue] {e}")
        gsr_map = {}

    if "GetScreenRatioValue" not in gsr_map:
        record_fail(
            "[il-shape:GetScreenRatioValue] method GetScreenRatioValue not found on AppLauncher"
        )
    else:
        instrs = gsr_map["GetScreenRatioValue"]["instrs"]
        bad_refs = [
            (idx, oc, op) for idx, oc, op in instrs if "IsStacked" in op
        ]
        if bad_refs:
            record_fail(
                f"[il-shape:GetScreenRatioValue] noop unexpectedly references IsStacked: {bad_refs}"
            )
        else:
            record_pass("[il-shape:GetScreenRatioValue] does not reference IsStacked")


def validate(
    path: str | Path,
    kind: str,
    *,
    diff_out: str | Path | None = None,
    orig_path: str | Path = ORIG_DLL,
    verbose: bool = True,
    _cache: dict[str, Any] | None = None,
) -> ValidationResult:
    """Validate a candidate patched DLL against `kind` ('noop' or 'ratio')."""
    if kind not in BUILD_SPECS:
        raise ValueError(f"unknown build kind {kind!r}; expected one of {sorted(BUILD_SPECS)}")

    spec = BUILD_SPECS[kind]
    dll_path = Path(path)
    orig = Path(orig_path)
    res = ValidationResult(kind=kind, path=dll_path, ok=True)

    def record_pass(msg: str) -> None:
        line = f"PASS [{kind}]: {msg}"
        res.passes.append(line)
        if verbose:
            print(line)

    def record_fail(msg: str) -> None:
        line = f"FAIL [{kind}]: {msg}"
        res.failures.append(line)
        res.ok = False
        if verbose:
            print(line)

    def record_warn(msg: str) -> None:
        line = f"WARNING [{kind}]: {msg}"
        res.warnings.append(line)
        if verbose:
            print(line)

    # 1. Orig input pin (size + sha256) BEFORE anything else.
    if not orig.is_file():
        record_fail(f"[orig-pin] missing original DLL: {orig}")
        return res
    orig_bytes = orig.read_bytes()
    orig_sha = sha256_bytes(orig_bytes)
    if len(orig_bytes) != PINNED_ORIG_SIZE or orig_sha != PINNED_ORIG_SHA256:
        record_fail(
            f"[orig-pin] original DLL mismatch: size={len(orig_bytes)} (expected {PINNED_ORIG_SIZE}), "
            f"sha256={orig_sha} (expected {PINNED_ORIG_SHA256})"
        )
        return res
    record_pass(f"[orig-pin] {orig.name} size={len(orig_bytes)} sha256={orig_sha[:16]}...")

    # Require built ArkPatch binary
    if not ARKPATCH_BIN.is_file() or not os.access(ARKPATCH_BIN, os.X_OK):
        record_fail(
            f"[tool] built ArkPatch binary not found at {ARKPATCH_BIN}; "
            f"run: python3 impl/g4/build_patch.py"
        )
        return res

    if not dll_path.is_file():
        record_fail(f"[input] candidate DLL not found: {dll_path}")
        return res

    dll_bytes = dll_path.read_bytes()
    dll_sha = sha256_bytes(dll_bytes)
    record_pass(f"[input] {dll_path} size={len(dll_bytes)} sha256={dll_sha}")

    # 2. PE / CLR header validation (pure Python)
    pe_parsed = True
    try:
        pe = parse_pe_clr(dll_bytes)
    except ValueError as e:
        pe_parsed = False
        record_fail(f"[pe-clr] PE/CLR header parse error: {e}")
    else:
        pe_ok = True
        if pe["machine"] != PE_MACHINE_I386:
            record_fail(
                f"[pe-clr] Machine=0x{pe['machine']:04x} != expected 0x{PE_MACHINE_I386:04x}"
            )
            pe_ok = False
        if (pe["cor_flags"] & COMIMAGE_FLAGS_ILONLY) == 0:
            record_fail(
                f"[pe-clr] CORFLAGS=0x{pe['cor_flags']:08x} missing ILOnly bit (0x1)"
            )
            pe_ok = False
        if pe["strong_name_signature"] != (0, 0):
            record_fail(
                f"[pe-clr] StrongNameSignature={pe['strong_name_signature']} != (0, 0)"
            )
            pe_ok = False
        if pe["managed_native_header"] != (0, 0):
            record_fail(
                f"[pe-clr] ManagedNativeHeader={pe['managed_native_header']} != (0, 0)"
            )
            pe_ok = False
        if pe_ok:
            record_pass(
                f"[pe-clr] Machine=0x{pe['machine']:04x} CORFLAGS=0x{pe['cor_flags']:08x} (ILOnly) "
                f"StrongName=(0,0) ManagedNativeHeader=(0,0)"
            )

    if not pe_parsed:
        # Unparseable/truncated PE: no point invoking downstream tools on broken headers.
        return res

    env = resolve_dotnet_env()

    # 3. Method-diff via `ArkPatch dump`
    try:
        if _cache is not None and "orig_dump" in _cache and orig == ORIG_DLL:
            orig_dump = _cache["orig_dump"]
        else:
            orig_dump = run_arkpatch_dump(orig, env)
            if _cache is not None and orig == ORIG_DLL:
                _cache["orig_dump"] = orig_dump
    except RuntimeError as e:
        record_fail(f"[method-diff] failed dumping orig: {e}")
        return res

    build_dump = None
    try:
        build_dump = run_arkpatch_dump(dll_path, env)
    except RuntimeError as e:
        record_fail(f"[method-diff] failed dumping candidate: {e}")

    if build_dump is not None:
        orig_tokens = set(orig_dump.keys())
        build_tokens = set(build_dump.keys())
        removed_tokens = sorted(orig_tokens - build_tokens)
        added_tokens = sorted(build_tokens - orig_tokens)
        common_tokens = sorted(orig_tokens & build_tokens)

        renamed = [
            (t, orig_dump[t][0], build_dump[t][0])
            for t in common_tokens
            if orig_dump[t][0] != build_dump[t][0]
        ]
        changed_set = {
            (t, orig_dump[t][0])
            for t in common_tokens
            if orig_dump[t][1] != build_dump[t][1]
        }
        unchanged_count = len(common_tokens) - len(changed_set)

        res.counts = {
            "orig_methods": len(orig_dump),
            "build_methods": len(build_dump),
            "common": len(common_tokens),
            "unchanged": unchanged_count,
            "changed": len(changed_set),
            "added": len(added_tokens),
            "removed": len(removed_tokens),
        }

        diff_ok = True
        if removed_tokens:
            sample = [f"{t} {orig_dump[t][0]}" for t in removed_tokens[:5]]
            record_fail(f"[method-diff] removed methods != NONE ({len(removed_tokens)}): {sample}")
            diff_ok = False
        if renamed:
            record_fail(f"[method-diff] renamed common methods ({len(renamed)}): {renamed[:5]}")
            diff_ok = False

        # Added set check: must all be on AppLauncher with exact method-name suffixes
        prefix = f"{APP_LAUNCHER}::"
        bad_added = []
        added_suffixes: list[str] = []
        for t in added_tokens:
            fn = build_dump[t][0]
            if not fn.startswith(prefix):
                bad_added.append(f"{t} {fn}")
            else:
                added_suffixes.append(fn[len(prefix) :])

        expected_added = spec["added"]
        if (
            bad_added
            or len(added_suffixes) != len(set(added_suffixes))
            or set(added_suffixes) != expected_added
        ):
            record_fail(
                f"[method-diff] added methods mismatch: got {sorted(added_suffixes)} "
                f"(non-AppLauncher={bad_added}), expected {sorted(expected_added)}"
            )
            diff_ok = False

        expected_changed = spec["changed"]
        if changed_set != expected_changed:
            extra = sorted(changed_set - expected_changed)
            missing = sorted(expected_changed - changed_set)
            record_fail(
                f"[method-diff] changed methods mismatch: extra={extra[:5]} (total {len(extra)}), "
                f"missing={missing}"
            )
            diff_ok = False

        if kind == "noop":
            has_is_stacked = any(
                fn == f"{APP_LAUNCHER}::IsStacked" for fn, _ in build_dump.values()
            )
            if has_is_stacked:
                record_fail("[method-diff] noop unexpectedly contains AppLauncher::IsStacked")
                diff_ok = False

        if diff_ok:
            record_pass(
                f"[method-diff] orig={len(orig_dump)} build={len(build_dump)} "
                f"common={len(common_tokens)} unchanged={unchanged_count} "
                f"changed={len(changed_set)} added={len(added_tokens)} ({sorted(added_suffixes)}) "
                f"removed=0"
            )

    # 4. IL shape via `ArkPatch inspect`
    if kind == "ratio":
        _check_il_shape_ratio(dll_path, env, record_pass, record_fail)
    else:
        _check_il_shape_noop(dll_path, env, record_pass, record_fail)

    # 5. String-heap negatives on raw bytes (UTF-16LE)
    marker_utf16 = "ark-g4-marker".encode("utf-16le")
    r32_utf16 = "32_9".encode("utf-16le")
    r16_utf16 = "16_9".encode("utf-16le")

    has_marker = marker_utf16 in dll_bytes
    has_32_9 = r32_utf16 in dll_bytes
    has_16_9 = r16_utf16 in dll_bytes

    str_ok = True
    if spec["expect_marker"] and not has_marker:
        record_fail('[string-heap] noop missing UTF-16LE "ark-g4-marker"')
        str_ok = False
    elif not spec["expect_marker"] and has_marker:
        record_fail('[string-heap] ratio unexpectedly contains UTF-16LE "ark-g4-marker"')
        str_ok = False
    if not has_32_9:
        record_fail('[string-heap] missing UTF-16LE "32_9"')
        str_ok = False
    if not has_16_9:
        record_fail('[string-heap] missing UTF-16LE "16_9"')
        str_ok = False
    if str_ok:
        record_pass(
            f'[string-heap] UTF-16LE ark-g4-marker={has_marker} (expected {spec["expect_marker"]}), '
            f'32_9={has_32_9}, 16_9={has_16_9}'
        )

    # 6. Decompile-diff artifact via `ilspycmd`
    try:
        if _cache is not None and "orig_decompile" in _cache and orig == ORIG_DLL:
            orig_cs = _cache["orig_decompile"]
        else:
            orig_cs = run_ilspycmd(orig, env)
            if _cache is not None and orig == ORIG_DLL:
                _cache["orig_decompile"] = orig_cs
        build_cs = run_ilspycmd(dll_path, env)
    except RuntimeError as e:
        record_fail(f"[decompile-diff] {e}")
        return res

    diff_lines = list(
        difflib.unified_diff(
            orig_cs,
            build_cs,
            fromfile="orig/MSView.dll:MSView.Controls.Common.AppLauncher.cs",
            tofile=f"{spec['label']}:MSView.Controls.Common.AppLauncher.cs",
            lineterm="",
        )
    )
    if not diff_lines:
        record_fail("[decompile-diff] unified diff vs orig AppLauncher is empty")
        return res

    if diff_out is not None:
        diff_path = Path(diff_out)
        diff_path.parent.mkdir(parents=True, exist_ok=True)
        diff_path.write_text("\n".join(diff_lines) + "\n", encoding="utf-8")

    allowed_methods = {
        fn.split("::", 1)[1] for _, fn in spec["changed"]
    } | set(spec["added"])
    touched_methods, top_level_other = find_diff_enclosing_methods(orig_cs, build_cs)
    outside_methods = sorted(touched_methods - allowed_methods)

    hunk_count = sum(1 for ln in diff_lines if ln.startswith("@@ "))
    out_note = f" wrote={Path(diff_out).relative_to(REPO_ROOT)}" if diff_out is not None else ""
    if outside_methods or top_level_other:
        record_warn(
            f"[decompile-diff] enclosing-method regex heuristic flagged entries outside "
            f"whitelist+added (advisory only; ArkPatch dump-diff is decisive): "
            f"outside_methods={outside_methods} top_level={top_level_other[:3]}"
        )
        record_pass(
            f"[decompile-diff] non-empty diff ({len(diff_lines)} lines, {hunk_count} hunks{out_note}); "
            f"heuristic warning noted above"
        )
    else:
        record_pass(
            f"[decompile-diff] non-empty diff ({len(diff_lines)} lines, {hunk_count} hunks{out_note}); "
            f"enclosing methods={sorted(touched_methods)} subset of whitelist+added "
            f"(regex heuristic; ArkPatch dump-diff is decisive)"
        )

    return res


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) > 1 or (args and args[0] not in ("noop", "ratio", "all")):
        print("Usage: python3 impl/g4/validate_patch.py [noop|ratio|all]", file=sys.stderr)
        return 2
    mode = args[0] if args else "all"
    kinds = ["noop", "ratio"] if mode == "all" else [mode]

    cache: dict[str, Any] = {}
    all_ok = True
    for kind in kinds:
        spec = BUILD_SPECS[kind]
        print(f"=== VALIDATING {kind} ({spec['dll'].relative_to(REPO_ROOT)}) ===")
        res = validate(spec["dll"], kind, diff_out=spec["diff"], _cache=cache)
        if not res.ok:
            all_ok = False

    if all_ok:
        print(f"ALL CHECKS PASSED ({', '.join(kinds)})")
        return 0
    print(f"VALIDATION FAILED ({', '.join(kinds)})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
