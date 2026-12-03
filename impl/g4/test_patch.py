#!/usr/bin/env python3
"""Self-test suite for impl/g4/validate_patch.py.

Stdlib only. Modeled on impl/test_validate.py.
Uses temporary directory copies and never mutates impl/g4/orig or impl/g4/out.
Exit 0 iff all tests pass; exit 1 on test failure; exit 2 if prerequisites are missing.
"""
from __future__ import annotations

import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
G4_DIR = Path(__file__).resolve().parent
if str(G4_DIR) not in sys.path:
    sys.path.insert(0, str(G4_DIR))

import validate_patch as vp  # noqa: E402


def _check_prereqs() -> list[str]:
    missing = []
    for p in (
        vp.ORIG_DLL,
        vp.ARKPATCH_BIN,
        vp.BUILD_SPECS["noop"]["dll"],
        vp.BUILD_SPECS["ratio"]["dll"],
    ):
        if not p.is_file():
            missing.append(str(p))
    return missing


def _find_text_section(data: bytes) -> dict:
    pe = vp.parse_pe_clr(data)
    for sec in pe["sections"]:
        if sec["name"] == ".text":
            return sec
    raise RuntimeError(".text section not found")


def main() -> int:
    missing = _check_prereqs()
    if missing:
        print(
            f"FATAL: missing prerequisites ({', '.join(missing)}); "
            "run: python3 impl/g4/build_patch.py",
            file=sys.stderr,
        )
        return 2

    orig_dll = vp.ORIG_DLL
    noop_dll = vp.BUILD_SPECS["noop"]["dll"]
    ratio_dll = vp.BUILD_SPECS["ratio"]["dll"]

    # Record hashes of real inputs/outputs to verify zero mutation.
    pre_hashes = {
        p: vp.sha256_bytes(p.read_bytes()) for p in (orig_dll, noop_dll, ratio_dll)
    }

    cache: dict = {}
    results: list[tuple[str, bool, str]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        results.append((name, passed, detail))
        tag = "PASS" if passed else "FAIL"
        print(f"[{tag}] {name}  ({detail})")

    with tempfile.TemporaryDirectory(prefix="arkpatch-test-") as td_str:
        td = Path(td_str)

        noop_copy = td / "MSView.noop.copy.dll"
        ratio_copy = td / "MSView.ratio32.copy.dll"
        orig_copy = td / "MSView.orig.copy.dll"
        shutil.copy2(noop_dll, noop_copy)
        shutil.copy2(ratio_dll, ratio_copy)
        shutil.copy2(orig_dll, orig_copy)

        # 1. validate noop PASS
        r = vp.validate(noop_copy, "noop", diff_out=None, verbose=False, _cache=cache)
        ok = (
            bool(r)
            and r.counts.get("orig_methods") == 5984
            and r.counts.get("build_methods") == 5987
            and r.counts.get("changed") == 2
            and r.counts.get("added") == 3
            and r.counts.get("removed") == 0
        )
        record(
            "validate noop PASS",
            ok,
            f"ok={r.ok} counts={r.counts}" if ok else f"failures={r.failures}",
        )

        # 2. validate ratio PASS
        r = vp.validate(ratio_copy, "ratio", diff_out=None, verbose=False, _cache=cache)
        ok = (
            bool(r)
            and r.counts.get("orig_methods") == 5984
            and r.counts.get("build_methods") == 5986
            and r.counts.get("changed") == 3
            and r.counts.get("added") == 2
            and r.counts.get("removed") == 0
        )
        record(
            "validate ratio PASS",
            ok,
            f"ok={r.ok} counts={r.counts}" if ok else f"failures={r.failures}",
        )

        # 3. orig-presented-as-ratio FAIL
        r = vp.validate(orig_copy, "ratio", diff_out=None, verbose=False, _cache=cache)
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[pe-clr]" in joined) and ("[method-diff]" in joined)
        record(
            "orig-presented-as-ratio FAIL",
            ok,
            f"ok={r.ok} failures={len(r.failures)}",
        )

        # 4. orig-presented-as-noop FAIL
        r = vp.validate(orig_copy, "noop", diff_out=None, verbose=False, _cache=cache)
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[pe-clr]" in joined) and ("[method-diff]" in joined)
        record(
            "orig-presented-as-noop FAIL",
            ok,
            f"ok={r.ok} failures={len(r.failures)}",
        )

        # 5. ratio-presented-as-noop FAIL
        r = vp.validate(ratio_copy, "noop", diff_out=None, verbose=False, _cache=cache)
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[method-diff]" in joined) and ("[string-heap]" in joined)
        record(
            "ratio-presented-as-noop FAIL",
            ok,
            f"ok={r.ok} failures={len(r.failures)}",
        )

        # 6. noop-presented-as-ratio FAIL
        r = vp.validate(noop_copy, "ratio", diff_out=None, verbose=False, _cache=cache)
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[method-diff]" in joined) and ("[string-heap]" in joined)
        record(
            "noop-presented-as-ratio FAIL",
            ok,
            f"ok={r.ok} failures={len(r.failures)}",
        )

        # 7. truncated copy FAIL
        ratio_bytes = ratio_copy.read_bytes()
        trunc_copy = td / "MSView.ratio32.truncated.dll"
        trunc_copy.write_bytes(ratio_bytes[:512])
        r = vp.validate(trunc_copy, "ratio", diff_out=None, verbose=False, _cache=cache)
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[pe-clr]" in joined)
        record(
            "truncated copy FAIL",
            ok,
            f"ok={r.ok} first_fail={r.failures[0] if r.failures else 'none'}",
        )

        # 8. single-byte flip inside .text of a ratio copy (non-whitelisted method string in #US)
        text_sec = _find_text_section(ratio_bytes)
        text_start = text_sec["rptr"]
        text_end = text_start + text_sec["rsize"]
        needle = "BoostRequestByAppId".encode("utf-16le")
        off_str = ratio_bytes.find(needle, text_start, text_end)
        assert off_str != -1 and text_start <= off_str < text_end, (
            "expected BoostRequestByAppId UTF-16LE inside .text"
        )
        flipped_us = bytearray(ratio_bytes)
        flipped_us[off_str] ^= 0x01  # 1-bit / 1-byte flip inside .text
        flip_us_path = td / "MSView.ratio32.flip_text_us.dll"
        flip_us_path.write_bytes(bytes(flipped_us))
        r = vp.validate(flip_us_path, "ratio", diff_out=None, verbose=False, _cache=cache)
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[method-diff]" in joined)
        record(
            "single-byte flip inside .text (non-whitelisted method) FAIL",
            ok,
            f"ok={r.ok} offset=0x{off_str:x} in .text [0x{text_start:x},0x{text_end:x}) "
            f"first_fail={r.failures[0] if r.failures else 'none'}",
        )

        # 9. single-byte flip inside .text IL code region of a ratio copy FAIL
        off_il = text_start + 0x1000
        assert text_start <= off_il < text_end
        flipped_il = bytearray(ratio_bytes)
        flipped_il[off_il] ^= 0xFF
        flip_il_path = td / "MSView.ratio32.flip_text_il.dll"
        flip_il_path.write_bytes(bytes(flipped_il))
        r = vp.validate(flip_il_path, "ratio", diff_out=None, verbose=False, _cache=cache)
        ok = (not r.ok) and len(r.failures) > 0
        record(
            "single-byte flip inside .text (IL/code offset) FAIL",
            ok,
            f"ok={r.ok} offset=0x{off_il:x} first_fail={r.failures[0] if r.failures else 'none'}",
        )

        # 10. noop copy with marker string mutated/removed FAIL
        noop_bytes = noop_copy.read_bytes()
        marker_old = "ark-g4-marker".encode("utf-16le")
        marker_new = "ark-g4-xxxxxx".encode("utf-16le")
        assert marker_old in noop_bytes and len(marker_old) == len(marker_new)
        noop_nomark_bytes = noop_bytes.replace(marker_old, marker_new)
        noop_nomark_path = td / "MSView.noop.nomarker.dll"
        noop_nomark_path.write_bytes(noop_nomark_bytes)
        r = vp.validate(noop_nomark_path, "noop", diff_out=None, verbose=False, _cache=cache)
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[string-heap]" in joined) and ("[il-shape:Mark]" in joined)
        record(
            "noop-with-marker-string-removed FAIL",
            ok,
            f"ok={r.ok} failures={len(r.failures)}",
        )

        # 11. ratio copy with CORFLAGS ILOnly bit cleared FAIL
        pe_ratio = vp.parse_pe_clr(ratio_bytes)
        flags_off = pe_ratio["cli_foff"] + 16
        cleared = bytearray(ratio_bytes)
        old_flags = struct.unpack_from("<I", cleared, flags_off)[0]
        struct.pack_into("<I", cleared, flags_off, old_flags & ~vp.COMIMAGE_FLAGS_ILONLY)
        no_ilonly_path = td / "MSView.ratio32.no_ilonly.dll"
        no_ilonly_path.write_bytes(bytes(cleared))
        r = vp.validate(no_ilonly_path, "ratio", diff_out=None, verbose=False, _cache=cache)
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[pe-clr]" in joined) and ("ILOnly" in joined)
        record(
            "ratio-with-ILOnly-cleared FAIL",
            ok,
            f"ok={r.ok} first_fail={r.failures[0] if r.failures else 'none'}",
        )

        # 12. wrong orig input hash refusal FAIL
        bad_orig_bytes = bytearray(orig_copy.read_bytes())
        bad_orig_bytes[-1] ^= 0x01
        bad_orig_path = td / "MSView.orig.tampered.dll"
        bad_orig_path.write_bytes(bytes(bad_orig_bytes))
        r = vp.validate(
            ratio_copy, "ratio", diff_out=None, orig_path=bad_orig_path, verbose=False
        )
        joined = "\n".join(r.failures)
        ok = (not r.ok) and ("[orig-pin]" in joined)
        record(
            "wrong-orig-input-hash refusal FAIL",
            ok,
            f"ok={r.ok} first_fail={r.failures[0] if r.failures else 'none'}",
        )

    # Verify zero mutation of original/output files
    post_hashes = {
        p: vp.sha256_bytes(p.read_bytes()) for p in (orig_dll, noop_dll, ratio_dll)
    }
    unmodified = pre_hashes == post_hashes
    record(
        "originals-unmodified check",
        unmodified,
        "all 3 pinned DLL sha256 unchanged" if unmodified else "MUTATION DETECTED",
    )

    total = len(results)
    passed_cnt = sum(1 for _, ok, _ in results if ok)
    failed_cnt = total - passed_cnt
    print(f"\nSUMMARY: {passed_cnt}/{total} tests passed ({failed_cnt} failed)")
    return 0 if failed_cnt == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
