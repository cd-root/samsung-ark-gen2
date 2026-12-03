#!/usr/bin/env python3
"""Host-side gate check for one arkroot session report (v3, strict).

Usage: check_report.py --name <session> --impl-file impl/<file>.txt
       --marker IDX:EXACT_LINE [--marker ...] [--forbid SUBSTR ...]
       --since EPOCH_SECONDS

Picks the report with the MAXIMUM started timestamp; an unparseable report
file with a newer mtime fails the gate (no silent fallback to older reports).
Verifies: sessions txt bytes == impl file; command list exact/order; every
command exit_code exactly int 0, timed_out exactly False, no "error" key,
stdout/stderr are strings < 1,000,000 bytes without the agent truncation
notice; errors == [], pulls == []; staging_cleaned/system_files_unchanged
exactly true; identity dict with int uid == 0 and int euid == 0; tv pinned;
finished present and >= started; started within [since-5, now+300];
each marker is an EXACT full stdout line of its command index; forbidden
substrings absent from stdout AND stderr. Exit 0 met / 1 not met / 2 usage.
"""
import argparse, datetime, glob, json, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_TV = "192.0.2.10"
TRUNCATION_NOTICE = "exceeded the 1 MiB capture limit"

def cmd_lines(text):
    return [ln.rstrip("\r") for ln in text.splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--impl-file", required=True)
    ap.add_argument("--marker", action="append", default=[])
    ap.add_argument("--forbid", action="append", default=[])
    ap.add_argument("--since", type=float, required=True)
    a = ap.parse_args()
    if not a.name or any(c in a.name for c in "*?[]/"):
        print("FAIL: session name contains glob/path characters"); return 2
    if not a.marker:
        print("FAIL: at least one --marker is required"); return 2
    markers = []
    for m in a.marker:
        if ":" not in m:
            print(f"FAIL: marker {m!r} lacks CMDINDEX: prefix"); return 2
        idx, text = m.split(":", 1)
        if not (idx.isascii() and idx.isdigit()) or not text:
            print(f"FAIL: marker {m!r} malformed"); return 2
        markers.append((int(idx), text))

    impl_bytes = (ROOT / a.impl_file).read_bytes()
    sess_txt = ROOT / "sessions" / f"{a.name}.txt"
    if not sess_txt.exists():
        print(f"FAIL: {sess_txt} missing"); return 1
    if sess_txt.read_bytes() != impl_bytes:
        print("FAIL: sessions file differs from reviewed impl file"); return 1
    expected = cmd_lines(impl_bytes.decode("utf-8-sig"))
    for idx, _ in markers:
        if idx >= len(expected):
            print(f"FAIL: marker index {idx} >= command count {len(expected)}"); return 2

    files = glob.glob(str(ROOT / "sessions" / f"{a.name}.out" / "report-*.json"))
    if not files:
        print("FAIL: no report found"); return 1
    if len(files) != 1:
        print(f"FAIL: expected exactly one report for a fresh session, found {len(files)}"); return 1
    parsed, unparseable_newest_mtime = [], 0.0
    for cand in files:
        p = Path(cand)
        try:
            r = json.loads(p.read_text())
            ts = datetime.datetime.fromisoformat(r["started"]).timestamp()
            parsed.append((ts, cand, r))
        except Exception:
            unparseable_newest_mtime = max(unparseable_newest_mtime, p.stat().st_mtime)
    if not parsed:
        print("FAIL: no parseable report"); return 1
    parsed.sort(key=lambda x: x[0])
    started_ts, report_path, r = parsed[-1]
    if unparseable_newest_mtime >= Path(report_path).stat().st_mtime:
        print("FAIL: newest report file is unparseable (refusing older fallback)"); return 1
    if started_ts < a.since - 5:
        print("FAIL: newest report predates this invocation (stale)"); return 1
    if started_ts > time.time() + 300:
        print("FAIL: report started implausibly in the future"); return 1
    print(f"report: {report_path} started={r.get('started')} finished={r.get('finished')}")

    bad = []
    if r.get("tv") != EXPECTED_TV:
        bad.append(f"tv={r.get('tv')!r} != {EXPECTED_TV}")
    try:
        fin_ts = datetime.datetime.fromisoformat(r["finished"]).timestamp()
        if fin_ts < started_ts:
            bad.append("finished < started")
        if fin_ts > time.time() + 300:
            bad.append("finished implausibly in the future")
    except Exception:
        bad.append("finished missing/unparseable")
    cmds = r.get("commands")
    if not isinstance(cmds, list) or not cmds:
        bad.append("commands missing/empty"); cmds = []
    got = [c.get("command", "") if isinstance(c, dict) else "" for c in cmds]
    if got != expected:
        bad.append(f"command list mismatch: report {len(got)} vs file {len(expected)}")
    for i, c in enumerate(cmds):
        if not isinstance(c, dict):
            bad.append(f"cmd {i} not an object"); continue
        if type(c.get("exit_code")) is not int or c.get("exit_code") != 0:
            bad.append(f"cmd {i} exit_code={c.get('exit_code')!r}")
        if c.get("timed_out") is not False:
            bad.append(f"cmd {i} timed_out={c.get('timed_out')!r}")
        if "error" in c:
            bad.append(f"cmd {i} has error field: {c['error']!r}")
        for stream in ("stdout", "stderr"):
            v = c.get(stream)
            if not isinstance(v, str):
                bad.append(f"cmd {i} {stream} not a string: {type(v).__name__}")
            elif len(v.encode("utf-8", "replace")) >= 1_000_000 or TRUNCATION_NOTICE in v:
                bad.append(f"cmd {i} {stream} truncated at capture limit")
    if r.get("errors") != []:
        bad.append(f"errors not exactly []: {r.get('errors')!r}")
    if r.get("pulls") != []:
        bad.append(f"pulls not exactly [] (gate sessions never pull): {r.get('pulls')!r}")
    if r.get("staging_cleaned") is not True:
        bad.append("staging_cleaned is not true")
    if r.get("system_files_unchanged") is not True:
        bad.append("system_files_unchanged is not true")
    ident = r.get("identity")
    if not isinstance(ident, dict):
        bad.append(f"identity not an object: {ident!r}")
    else:
        for k in ("uid", "euid"):
            if type(ident.get(k)) is not int or ident.get(k) != 0:
                bad.append(f"identity.{k}={ident.get(k)!r} != int 0")

    for idx, text in markers:
        if idx >= len(cmds) or not isinstance(cmds[idx], dict):
            bad.append(f"marker cmd {idx} missing/not an object"); continue
        c = cmds[idx]
        lines = [(ln[:-1] if ln.endswith("\r") else ln)
                 for ln in (c.get("stdout") or "").split("\n")] if isinstance(c.get("stdout"), str) else []
        if text not in lines:
            bad.append(f"marker not an exact stdout line of cmd {idx}: {text!r}")
    for s in a.forbid:
        for i, c in enumerate(cmds):
            if isinstance(c, dict) and (s in (c.get("stdout") or "") or s in (c.get("stderr") or "")):
                bad.append(f"forbidden substring {s!r} in cmd {i} output")

    if bad:
        print("GATE: NOT MET")
        for b in bad: print(" -", b)
        return 1
    print(f"GATE: MET ({len(cmds)} commands, {len(markers)} exact markers)")
    return 0

if __name__ == "__main__":
    sys.exit(main())
