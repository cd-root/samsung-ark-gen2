#!/usr/bin/env python3
"""Stub-simulation of MSView.dll impl/s-*-msview*.txt gating logic under dash AND bash.

Device commands are replaced by PATH stubs; device paths (target MSView.dll,
/proc/1/mountinfo, /proc/<pid>/..., /tmp/ark-mv-dll.*) are rewritten into a temp
sandbox. This proves ORDER, GATING, and dual-mount non-interference only - never
device semantics. Scenarios assert on stub call logs + exit codes + markers + fs state.
Run: python3 impl/test_shell_gates_msview.py ; exit 0 = all pass.
"""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = "/usr/apps/com.samsung.tv.coba.msview/shared/res/MSView.dll"
JSON_TARGET = "/usr/apps/com.samsung.tv.multiscreen/res/Layout/ARK/MVLayout2Screen.json"
JSON_MOUNT_LINE = (
    f"88 1 0:88 /ark-mv.JsonTest/MVLayout2Screen.json {JSON_TARGET} rw - tmpfs tmpfs rw\n"
)
STOCK = (ROOT / "impl/g4/orig/MSView.dll").read_bytes()
NOOP = (ROOT / "impl/g4/out/MSView.noop.dll").read_bytes()
RATIO = (ROOT / "impl/g4/out/MSView.ratio32.dll").read_bytes()
SHELLS = [s for s in (shutil.which("dash"), shutil.which("bash")) if s]

STUBS = {
    "nsenter": (
        '#!/bin/sh\n'
        'while [ $# -gt 0 ]; do if [ "$1" = "--" ]; then shift; break; fi; shift; done\n'
        'exec "$@"\n'
    ),
    "mount": '''#!/bin/sh
echo "MOUNT $*" >> "$STUBLOG"
if [ "$1" = "--bind" ]; then
  ln -f "$2" "$3"
  rel="${2#$STUBDIR}"
  echo "99 1 0:99 $rel $3 rw - tmpfs tmpfs rw" >> "$FAKEMOUNTINFO"
  exit ${MOUNT_RC:-0}
fi
cat "$FAKEMOUNTINFO" 2>/dev/null | awk '{print "tmpfs on " $5 " type tmpfs (rw)"}'
exit 0
''',
    "umount": '''#!/bin/sh
echo "UMOUNT $*" >> "$STUBLOG"
[ -n "$UMOUNT_FAIL" ] && exit 1
if [ -z "$UMOUNT_KEEP_ENTRY" ]; then
  awk -v t="$1" '{lines[NR]=$0; if ($5==t) last=NR} END {for (i=1;i<=NR;i++) if (i!=last) print lines[i]}' "$FAKEMOUNTINFO" > "$FAKEMOUNTINFO.tmp" && mv "$FAKEMOUNTINFO.tmp" "$FAKEMOUNTINFO"
  if ! awk -v t="$1" '$5==t {found=1} END {exit(found?0:1)}' "$FAKEMOUNTINFO"; then
    ln -f "$STOCKFILE" "$1"
  fi
fi
exit 0
''',
    "chsmack": '''#!/bin/sh
echo "CHSMACK $*" >> "$STUBLOG"
if [ "$1" = "-a" ]; then
  [ -n "$CHSMACK_FAIL" ] && exit 1
  if [ -n "$CHSMACK_STAGED_LABEL" ]; then
    echo "$CHSMACK_STAGED_LABEL" > "$STUBDIR/staged_label"
  else
    echo "$2" > "$STUBDIR/staged_label"
  fi
  exit 0
fi
if [ "$1" = "$TARGETFILE" ]; then
  lbl="${CHSMACK_STOCK_LABEL:-_}"
  echo "$1 access=\\"$lbl\\""
  exit 0
fi
lbl=$(cat "$STUBDIR/staged_label" 2>/dev/null || echo "User")
echo "$1 access=\\"$lbl\\""
exit 0
''',
    "chown": '#!/bin/sh\necho "CHOWN $*" >> "$STUBLOG"\nexit ${CHOWN_RC:-0}\n',
    "curl": '''#!/bin/sh
echo "CURL $*" >> "$STUBLOG"
[ -n "$CURL_FAIL" ] && exit 7
out=""; prev=""; url=""
for a in "$@"; do
  if [ "$prev" = "-o" ]; then out="$a"; fi
  case "$a" in http://*|https://*) url="$a";; esac
  prev="$a"
done
case "$url" in
  http://192.0.2.20:8734/MSView.noop.dll)
    src="$CURL_NOOP_SRC"
    [ -n "$CURL_WRONG_BYTES" ] && src="$CURL_RATIO_SRC"
    ;;
  http://192.0.2.20:8734/MSView.ratio32.dll)
    src="$CURL_RATIO_SRC"
    [ -n "$CURL_WRONG_BYTES" ] && src="$CURL_NOOP_SRC"
    ;;
  *)
    echo "CURL_UNKNOWN_URL $url" >> "$STUBLOG"
    exit 22
    ;;
esac
cp "$src" "$out"
exit 0
''',
    "systemctl": '''#!/bin/sh
echo "SYSTEMCTL $*" >> "$STUBLOG"
case "$1" in
  is-active)
    s=$(cat "$STUBDIR/svc" 2>/dev/null || echo active)
    echo "$s"
    [ "$s" = "active" ] && exit 0 || exit 3
    ;;
esac
exit 0
''',
    "pgrep": '''#!/bin/sh
if [ -n "$PGREP_RC" ]; then exit $PGREP_RC; fi
if [ -f "$STUBDIR/pid" ]; then cat "$STUBDIR/pid"; exit 0; fi
exit 1
''',
    "stat": '''#!/bin/sh
case "$*" in *%d:%i*) [ -n "$STAT_FAIL" ] && exit 1; exec /usr/bin/stat "$@";; esac
case "$*" in
  *%u:%g:%a:%s*)
    if [ -n "$STAT_STOCK_META" ]; then echo "$STAT_STOCK_META"; exit 0; fi
    p=""
    for a in "$@"; do p="$a"; done
    sz=$(/usr/bin/stat -c %s "$p") || exit 1
    echo "0:0:644:$sz"
    exit 0
    ;;
  *%u:%g:%a*)
    echo "${STAT_STAGED_META:-0:0:644}"
    exit 0
    ;;
  *%u*)
    echo 5001
    exit 0
    ;;
  *)
    exec /usr/bin/stat "$@"
    ;;
esac
''',
}


def cmd_line(path, idx=0):
    cmds = [
        ln.rstrip("\r")
        for ln in Path(path).read_text().splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    return cmds[idx]


def exact_line(stdout, marker):
    return marker in stdout.splitlines()


def parse_kv(stdout):
    out = {}
    for tok in stdout.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
    return out


def prepare(
    td,
    pre_mounted=False,
    json_mounted=False,
    app_running=True,
    target_bytes=None,
    svc="active",
    layers=1,
    src_root="/ark-mv-dll.AbCdEfGh/MSView.dll",
    fakemi_dir=False,
):
    bindir = td / "bin"
    bindir.mkdir()
    for n, body in STUBS.items():
        p = bindir / n
        p.write_text(body)
        p.chmod(0o755)
    stockobj = td / "stock.dll"
    stockobj.write_bytes(STOCK)
    tgt = td / "target.dll"
    staged_dir = None
    staged_file = None
    if pre_mounted:
        rel = src_root.lstrip("/")
        staged_file = td / rel
        staged_dir = staged_file.parent
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_file.write_bytes(target_bytes if target_bytes is not None else NOOP)
        os.link(staged_file, tgt)  # mounted target IS the staged inode
    elif target_bytes is None:
        os.link(stockobj, tgt)  # device-faithful: target IS the stock inode
    else:
        tgt.write_bytes(target_bytes)
    fakemi = td / "mountinfo"
    mi = "19 1 179:25 / / ro,relatime shared:1 - vdfs /dev/root ro\n"
    if json_mounted:
        mi += JSON_MOUNT_LINE
    if pre_mounted:
        for _ in range(layers):
            mi += f"99 1 0:99 {src_root} {tgt} rw - tmpfs tmpfs rw\n"
    fakemi.write_text(mi)
    if app_running:
        (td / "pid").write_text("3384\n")
    (td / "svc").write_text(svc)
    (td / "log").write_text("")
    noop_src = td / "curl_noop.dll"
    noop_src.write_bytes(NOOP)
    ratio_src = td / "curl_ratio.dll"
    ratio_src.write_bytes(RATIO)
    fakeproc = td / "proc"
    (fakeproc / "sys/kernel/random").mkdir(parents=True)
    (fakeproc / "sys/kernel/random/boot_id").write_text("boot-0000\n")
    for pid, ticks in (("3384", "6414"), ("7777", "424242")):
        pdir = fakeproc / pid
        (pdir / "attr").mkdir(parents=True)
        (pdir / "ns").mkdir()
        (pdir / "stat").write_text(f"{pid} (MultiScreen.dll) S " + "0 " * 18 + ticks + " 0\n")
        (pdir / "attr/current").write_text("User::Pkg::com.samsung.tv.multiscreen\n")
        (pdir / "ns/mnt").symlink_to("mnt:[4026532972]")
        (pdir / "mountinfo").write_text(mi)
    if fakemi_dir:
        fakemi.unlink()
        fakemi.mkdir()
    return {
        "tgt": tgt,
        "fakemi": fakemi,
        "fakeproc": fakeproc,
        "stockobj": stockobj,
        "noop_src": noop_src,
        "ratio_src": ratio_src,
        "staged_dir": staged_dir,
        "staged_file": staged_file,
    }


def run_line(td, shell, impl_file, cmd_idx, env_extra, fx):
    line = cmd_line(ROOT / "impl" / impl_file, cmd_idx)
    tgt, fakemi, fakeproc = fx["tgt"], fx["fakemi"], fx["fakeproc"]
    for var in ("$P", "$P1", "$P2"):
        line = line.replace(f"/proc/{var}/root{TARGET}", str(tgt))
    line = (
        line.replace(TARGET, str(tgt))
        .replace("/proc/1/mountinfo", str(fakemi))
        .replace("/proc/", str(fakeproc) + "/")
        .replace("/tmp/ark-mv-dll.", str(td / "ark-mv-dll."))
        .replace("/tmp${SRC%/*}", str(td) + "${SRC%/*}")
        .replace('"/tmp$SRC"', '"' + str(td) + '$SRC"')
    )
    env = dict(os.environ)
    env.update(
        {
            "PATH": f"{td / 'bin'}:{os.environ['PATH']}",
            "STUBLOG": str(td / "log"),
            "STUBDIR": str(td),
            "FAKEMOUNTINFO": str(fakemi),
            "FAKEPROC": str(fakeproc),
            "TARGETFILE": str(tgt),
            "STOCKFILE": str(fx["stockobj"]),
            "CURL_NOOP_SRC": str(fx["noop_src"]),
            "CURL_RATIO_SRC": str(fx["ratio_src"]),
        }
    )
    env.update(env_extra)
    r = subprocess.run([shell, "-c", line], capture_output=True, text=True, env=env, cwd=td)
    return r, (td / "log").read_text()


SCENARIOS = []


def scenario(name, impl, cmd_idx, env, kw, check):
    SCENARIOS.append((name, impl, cmd_idx, env, kw, check))


M = lambda log: "MOUNT --bind" in log
M_COUNT = lambda log: log.count("MOUNT --bind")
U = lambda log: "UMOUNT " in log
U_COUNT = lambda log: log.count("UMOUNT ")


def check_stage_happy(expected_bytes):
    def _chk(r, log, fx):
        kv = parse_kv(r.stdout)
        ok = (
            r.returncode == 0
            and M_COUNT(log) == 1
            and exact_line(r.stdout, "MOUNT_OK")
            and "STOCK_DEVINO" in kv
            and "STAGED_DEVINO" in kv
            and kv["STAGED_DEVINO"] != kv["STOCK_DEVINO"]
            and fx["tgt"].read_bytes() == expected_bytes
        )
        return ok, "mount once + MOUNT_OK + devino!=stock + bytes"
    return _chk


def check_unmount_happy(r, log, fx):
    mi = fx["fakemi"].read_text()
    ok = (
        r.returncode == 0
        and U_COUNT(log) == 1
        and exact_line(r.stdout, "UNMOUNT_OK")
        and str(fx["tgt"]) not in mi
        and fx["tgt"].read_bytes() == STOCK
        and fx["staged_dir"] is not None
        and not fx["staged_dir"].exists()
    )
    return ok, "umount once + UNMOUNT_OK + stock restored + dir removed"


# Stage happy paths (line 0 mutator + line 1 observation)
scenario(
    "stage-noop happy",
    "s-stage-msview-noop.txt",
    0,
    {},
    {},
    check_stage_happy(NOOP),
)
scenario(
    "stage-noop observation line -> APP_OBSERVATION_OK",
    "s-stage-msview-noop.txt",
    1,
    {},
    {"pre_mounted": True, "target_bytes": NOOP, "app_running": True},
    lambda r, log, fx: (
        r.returncode == 0 and exact_line(r.stdout, "APP_OBSERVATION_OK"),
        "app observation marker",
    ),
)
scenario(
    "stage-ratio happy",
    "s-stage-msview-ratio.txt",
    0,
    {},
    {},
    check_stage_happy(RATIO),
)
scenario(
    "stage-ratio observation line -> APP_OBSERVATION_OK",
    "s-stage-msview-ratio.txt",
    1,
    {},
    {"pre_mounted": True, "target_bytes": RATIO, "app_running": True},
    lambda r, log, fx: (
        r.returncode == 0 and exact_line(r.stdout, "APP_OBSERVATION_OK"),
        "app observation marker",
    ),
)

# Stage refusal / abort gates
scenario(
    "stage-noop refuses when target mount already present",
    "s-stage-msview-noop.txt",
    0,
    {},
    {"pre_mounted": True, "target_bytes": NOOP},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "dirty prestate blocks bind",
    ),
)
scenario(
    "stage-ratio refuses when target mount already present",
    "s-stage-msview-ratio.txt",
    0,
    {},
    {"pre_mounted": True, "target_bytes": RATIO},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "dirty prestate blocks bind",
    ),
)
scenario(
    "stage-noop refuses on wrong stock digest",
    "s-stage-msview-noop.txt",
    0,
    {},
    {"target_bytes": b"tampered-stock-dll"},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "wrong stock digest blocks bind",
    ),
)
scenario(
    "stage-noop refuses on wrong stock metadata",
    "s-stage-msview-noop.txt",
    0,
    {"STAT_STOCK_META": "5001:0:644:3874816"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "wrong stock uid:gid:mode:size blocks bind",
    ),
)
scenario(
    "stage-noop refuses on wrong stock SMACK label",
    "s-stage-msview-noop.txt",
    0,
    {"CHSMACK_STOCK_LABEL": "User"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "wrong stock SMACK label blocks bind",
    ),
)
scenario(
    "stage-noop aborts without mount on curl failure",
    "s-stage-msview-noop.txt",
    0,
    {"CURL_FAIL": "1"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "curl fail blocks bind",
    ),
)
scenario(
    "stage-ratio aborts without mount on curl failure",
    "s-stage-msview-ratio.txt",
    0,
    {"CURL_FAIL": "1"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "curl fail blocks bind",
    ),
)
scenario(
    "stage-noop aborts without mount on downloaded-digest mismatch",
    "s-stage-msview-noop.txt",
    0,
    {"CURL_WRONG_BYTES": "1"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "dl digest mismatch blocks bind",
    ),
)
scenario(
    "stage-ratio aborts without mount on downloaded-digest mismatch",
    "s-stage-msview-ratio.txt",
    0,
    {"CURL_WRONG_BYTES": "1"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "dl digest mismatch blocks bind",
    ),
)
scenario(
    "stage-noop metadata mismatch (chsmack stub wrong label) aborts without mount",
    "s-stage-msview-noop.txt",
    0,
    {"CHSMACK_STAGED_LABEL": "User"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "wrong staged SMACK label blocks bind",
    ),
)
scenario(
    "stage-noop chsmack -a failure aborts without mount",
    "s-stage-msview-noop.txt",
    0,
    {"CHSMACK_FAIL": "1"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "chsmack -a fail blocks bind",
    ),
)
scenario(
    "stage-noop stat-fail -> no mount, no MOUNT_OK",
    "s-stage-msview-noop.txt",
    0,
    {"STAT_FAIL": "1"},
    {},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "failed stat aborts pre-bind",
    ),
)
scenario(
    "stage-noop count-read failure -> no mount",
    "s-stage-msview-noop.txt",
    0,
    {},
    {"fakemi_dir": True},
    lambda r, log, fx: (
        r.returncode != 0 and not M(log) and not exact_line(r.stdout, "MOUNT_OK"),
        "failed mountinfo read aborts",
    ),
)

# Unmount happy paths
scenario(
    "unmount happy after noop",
    "s-unmount-msview.txt",
    0,
    {},
    {"pre_mounted": True, "app_running": False, "target_bytes": NOOP, "svc": "inactive"},
    check_unmount_happy,
)
scenario(
    "unmount happy after ratio",
    "s-unmount-msview.txt",
    0,
    {},
    {"pre_mounted": True, "app_running": False, "target_bytes": RATIO, "svc": "inactive"},
    check_unmount_happy,
)

# Unmount refusal / abort gates
scenario(
    "unmount refuses while app running (pgrep rc 0)",
    "s-unmount-msview.txt",
    0,
    {},
    {"pre_mounted": True, "app_running": True, "target_bytes": NOOP, "svc": "inactive"},
    lambda r, log, fx: (
        r.returncode != 0
        and not U(log)
        and not exact_line(r.stdout, "UNMOUNT_OK")
        and fx["staged_file"].exists(),
        "app-stopped precondition",
    ),
)
scenario(
    "unmount refuses on pgrep rc 2 error",
    "s-unmount-msview.txt",
    0,
    {"PGREP_RC": "2"},
    {"pre_mounted": True, "app_running": False, "target_bytes": NOOP, "svc": "inactive"},
    lambda r, log, fx: (
        r.returncode != 0
        and not U(log)
        and not exact_line(r.stdout, "UNMOUNT_OK")
        and fx["staged_file"].exists(),
        "pgrep scan error blocks unmount",
    ),
)
scenario(
    "unmount refuses while unit active",
    "s-unmount-msview.txt",
    0,
    {},
    {"pre_mounted": True, "app_running": False, "target_bytes": NOOP, "svc": "active"},
    lambda r, log, fx: (
        r.returncode != 0
        and "SVC_NOT_STOPPED" in r.stdout
        and not U(log)
        and not exact_line(r.stdout, "UNMOUNT_OK")
        and fx["staged_file"].exists(),
        "unit-stopped precondition",
    ),
)
scenario(
    "unmount refuses unexpected source root (wrong prefix)",
    "s-unmount-msview.txt",
    0,
    {},
    {
        "pre_mounted": True,
        "app_running": False,
        "target_bytes": NOOP,
        "svc": "inactive",
        "src_root": "/ark-mv.AbCdEfGh/MSView.dll",
    },
    lambda r, log, fx: (
        r.returncode != 0
        and "UNEXPECTED_SOURCE" in r.stdout
        and not U(log)
        and not exact_line(r.stdout, "UNMOUNT_OK")
        and fx["staged_file"].exists(),
        "ark-mv-dll prefix required",
    ),
)
scenario(
    "unmount refuses unexpected source root (nested path)",
    "s-unmount-msview.txt",
    0,
    {},
    {
        "pre_mounted": True,
        "app_running": False,
        "target_bytes": NOOP,
        "svc": "inactive",
        "src_root": "/ark-mv-dll.ABC/DEFG/MSView.dll",
    },
    lambda r, log, fx: (
        r.returncode != 0
        and "UNEXPECTED_SOURCE" in r.stdout
        and not U(log)
        and not exact_line(r.stdout, "UNMOUNT_OK")
        and fx["staged_file"].exists(),
        "single-component source only",
    ),
)
scenario(
    "unmount refuses unknown staged digest",
    "s-unmount-msview.txt",
    0,
    {},
    {"pre_mounted": True, "app_running": False, "target_bytes": b"garbage-dll", "svc": "inactive"},
    lambda r, log, fx: (
        r.returncode != 0
        and "UNKNOWN_SOURCE_DIGEST" in r.stdout
        and not U(log)
        and not exact_line(r.stdout, "UNMOUNT_OK")
        and fx["staged_file"].exists(),
        "provenance digest gate",
    ),
)
scenario(
    "unmount refuses multi-layer mount (layers=2)",
    "s-unmount-msview.txt",
    0,
    {},
    {
        "pre_mounted": True,
        "app_running": False,
        "target_bytes": NOOP,
        "svc": "inactive",
        "layers": 2,
    },
    lambda r, log, fx: (
        r.returncode != 0
        and not U(log)
        and not exact_line(r.stdout, "UNMOUNT_OK")
        and fx["staged_file"].exists(),
        "exactly-one-mount precondition",
    ),
)
scenario(
    "unmount stops (no rm) when post-umount recount nonzero",
    "s-unmount-msview.txt",
    0,
    {"UMOUNT_KEEP_ENTRY": "1"},
    {"pre_mounted": True, "app_running": False, "target_bytes": NOOP, "svc": "inactive"},
    lambda r, log, fx: (
        r.returncode != 0
        and U_COUNT(log) == 1
        and not exact_line(r.stdout, "UNMOUNT_OK")
        and fx["staged_file"].exists()
        and fx["staged_dir"].exists(),
        "nonzero recount blocks rm/rmdir",
    ),
)

# Dual-mount non-interference with JSON layout mount
scenario(
    "dual-mount: stage-noop succeeds with JSON mount present",
    "s-stage-msview-noop.txt",
    0,
    {},
    {"json_mounted": True, "pre_mounted": False},
    lambda r, log, fx: (
        r.returncode == 0
        and M_COUNT(log) == 1
        and exact_line(r.stdout, "MOUNT_OK")
        and JSON_MOUNT_LINE in fx["fakemi"].read_text()
        and str(fx["tgt"]) in fx["fakemi"].read_text(),
        "JSON mount does not block DLL stage",
    ),
)
scenario(
    "dual-mount: stage-noop refuses only when DLL mount also present",
    "s-stage-msview-noop.txt",
    0,
    {},
    {"json_mounted": True, "pre_mounted": True, "target_bytes": NOOP},
    lambda r, log, fx: (
        r.returncode != 0
        and not M(log)
        and not exact_line(r.stdout, "MOUNT_OK")
        and JSON_MOUNT_LINE in fx["fakemi"].read_text(),
        "DLL mount still blocks DLL stage; JSON intact",
    ),
)
scenario(
    "dual-mount: unmount removes only DLL line, keeps JSON line",
    "s-unmount-msview.txt",
    0,
    {},
    {
        "json_mounted": True,
        "pre_mounted": True,
        "app_running": False,
        "target_bytes": RATIO,
        "svc": "inactive",
    },
    lambda r, log, fx: (
        r.returncode == 0
        and U_COUNT(log) == 1
        and exact_line(r.stdout, "UNMOUNT_OK")
        and JSON_MOUNT_LINE in fx["fakemi"].read_text()
        and str(fx["tgt"]) not in fx["fakemi"].read_text()
        and fx["tgt"].read_bytes() == STOCK
        and not fx["staged_dir"].exists(),
        "JSON mount preserved, only DLL detached+cleaned",
    ),
)


def main():
    if not SHELLS:
        print("FAIL: neither dash nor bash found", file=sys.stderr)
        sys.exit(2)
    total = passed = 0
    per_shell = {}
    for shell in SHELLS:
        sname = Path(shell).name
        s_pass = s_tot = 0
        for name, impl, cmd_idx, env, kw, check in SCENARIOS:
            total += 1
            s_tot += 1
            with tempfile.TemporaryDirectory() as td:
                td = Path(td)
                fx = prepare(td, **kw)
                r, log = run_line(td, shell, impl, cmd_idx, env, fx)
                good, why = check(r, log, fx)
                passed += bool(good)
                s_pass += bool(good)
                print(f"[{'OK ' if good else 'BAD'}] {sname} {name}: exit={r.returncode} {why}")
                if not good:
                    print("  stdout:", r.stdout[-260:].replace("\n", " | "))
                    print("  stderr:", r.stderr[-200:].replace("\n", " | "))
                    print("  stublog:", log.replace("\n", " | ")[:260])
        per_shell[sname] = (s_pass, s_tot)
    summary = ", ".join(f"{k}={v[0]}/{v[1]}" for k, v in per_shell.items())
    print(f"{passed}/{total} scenarios passed ({summary})")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
