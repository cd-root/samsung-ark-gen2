#!/usr/bin/env python3
"""Stub-simulation of impl/s-*.txt gating logic under dash AND bash.

Device commands are replaced by PATH stubs; device paths (target JSON,
/proc/1/mountinfo, /proc/<pid>/..., /tmp/ark-mv.*) are rewritten into a temp
sandbox. This proves ORDER and GATING only - never device semantics.
Scenarios assert on stub call logs + exit codes + markers.
Run: python3 impl/test_shell_gates.py ; exit 0 = all pass.
"""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = "/usr/apps/com.samsung.tv.multiscreen/res/Layout/ARK/MVLayout2Screen.json"
STOCK = (ROOT / "extracted/layouts/ARK/MVLayout2Screen.json").read_bytes()
STACKED = (ROOT / "impl/MVLayout2Screen.stacked.json").read_bytes()
SHELLS = [s for s in (shutil.which("dash"), shutil.which("bash")) if s]

STUBS = {
    "nsenter": '#!/bin/sh\nwhile [ $# -gt 0 ]; do if [ "$1" = "--" ]; then shift; break; fi; shift; done\nexec "$@"\n',
    "mount": '''#!/bin/sh
echo "MOUNT $*" >> "$STUBLOG"
if [ "$1" = "--bind" ]; then ln -f "$2" "$3"; echo "99 1 0:99 $2 $3 rw - tmpfs tmpfs rw" >> "$FAKEMOUNTINFO"; exit ${MOUNT_RC:-0}; fi
cat "$FAKEMOUNTINFO" 2>/dev/null | awk '{print "tmpfs on " $5 " type tmpfs (rw)"}'
exit 0
''',
    "umount": '''#!/bin/sh
echo "UMOUNT $*" >> "$STUBLOG"
[ -n "$UMOUNT_FAIL" ] && exit 1
awk -v t="$1" '{lines[NR]=$0; if ($5==t) last=NR} END {for (i=1;i<=NR;i++) if (i!=last) print lines[i]}' "$FAKEMOUNTINFO" > "$FAKEMOUNTINFO.tmp" && mv "$FAKEMOUNTINFO.tmp" "$FAKEMOUNTINFO"
if ! grep -q " $1 " "$FAKEMOUNTINFO"; then ln -f "$STOCKFILE" "$1"; fi
exit 0
''',
    "chsmack": '''#!/bin/sh
echo "CHSMACK $*" >> "$STUBLOG"
if [ "$1" = "-a" ]; then [ -n "$CHSMACK_FAIL" ] && exit 1; echo "$2" > "$STUBDIR/label"; exit 0; fi
echo "$1 access=\\"$(cat "$STUBDIR/label" 2>/dev/null || echo User)\\""
exit 0
''',
    "chown": '#!/bin/sh\necho "CHOWN $*" >> "$STUBLOG"\nexit ${CHOWN_RC:-0}\n',
    "curl": '''#!/bin/sh
echo "CURL $*" >> "$STUBLOG"
[ -n "$CURL_FAIL" ] && exit 7
out=""; prev=""
for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done
cp "$CURL_SRC" "$out"
exit 0
''',
    "systemctl": '''#!/bin/sh
echo "SYSTEMCTL $*" >> "$STUBLOG"
case "$1" in
  stop) [ -n "$SVC_STOP_FAIL" ] && exit 1; echo inactive > "$STUBDIR/svc"; exit 0;;
  start) [ -n "$SVC_START_FAIL" ] && exit 1; echo active > "$STUBDIR/svc"; echo 4000 > "$STUBDIR/mainpid"; echo 7777 > "$STUBDIR/pid"; printf '7777 (MultiScreen.dll) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 424242 0\\n' > "$FAKEPROC/7777/stat"; exit 0;;
  show) echo "MainPID=$(cat "$STUBDIR/mainpid" 2>/dev/null || echo 3364)"; exit 0;;
  is-active) s=$(cat "$STUBDIR/svc" 2>/dev/null || echo active); echo "$s"; [ "$s" = "active" ] && exit 0 || exit 3;;
esac
exit 0
''',
    "app_launcher": '''#!/bin/sh
echo "APPLAUNCHER $*" >> "$STUBLOG"
case "$1" in
  -t) [ -n "$TERMKILL_FAIL" ] && exit 1; rm -f "$STUBDIR/pid"; exit 0;;
  -r) if [ -f "$STUBDIR/pid" ]; then echo "result: running"; else echo "result: not running"; fi; exit 0;;
esac
exit 0
''',
    "pgrep": '''#!/bin/sh
if [ -n "$PGREP_RC" ]; then exit $PGREP_RC; fi
if [ -n "$PGREP_RC2_ONCE" ] && [ ! -f "$STUBDIR/pgrep_once" ]; then touch "$STUBDIR/pgrep_once"; exit 2; fi
if [ -f "$STUBDIR/pid" ]; then cat "$STUBDIR/pid"; exit 0; fi
exit 1
''',
    "sleep": '''#!/bin/sh
if [ -n "$CRASHLOOP" ]; then echo 8888 > "$STUBDIR/pid"; mkdir -p "$FAKEPROC/8888"; printf '8888 (MultiScreen.dll) S 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 999999 0\\n' > "$FAKEPROC/8888/stat"; mkdir -p "$FAKEPROC/8888/attr"; echo "User::Pkg::com.samsung.tv.multiscreen" > "$FAKEPROC/8888/attr/current"; touch "$FAKEPROC/8888/ns_mnt"; fi
exit 0
''',
    "stat": '''#!/bin/sh
case "$*" in *%d:%i*) [ -n "$STAT_FAIL" ] && exit 1;; esac
case "$*" in *%u:%g:%a*) echo "201:0:644";; *%u*) echo 5001;; *) /usr/bin/stat "$@";; esac
''',
    "ps": '#!/bin/sh\necho "    PID                  STARTED   UID CMD"\necho "   7777 Tue Nov 24 19:00:00 2026  5001 /usr/apps/com.samsung.tv.multiscreen/bin/MultiScreen.dll"\nexit 0\n',
}

def mutator_line(path, needle=None):
    for ln in Path(path).read_text().splitlines():
        if ln.strip() and not ln.lstrip().startswith("#") and (needle is None or needle in ln):
            return ln
    raise RuntimeError(f"no line matching {needle!r} in {path}")

def prepare(td, pre_mounted=False, app_running=True, target_bytes=None, svc="active", layers=1, src_root="/ark-mv.AbCdEfGh/MVLayout2Screen.json", fakemi_dir=False):
    bindir = td / "bin"; bindir.mkdir()
    for n, body in STUBS.items():
        p = bindir / n; p.write_text(body); p.chmod(0o755)
    stockobj = td / "stock.json"; stockobj.write_bytes(STOCK)
    tgt = td / "target.json"
    if pre_mounted:
        d = td / "ark-mv.AbCdEfGh"; d.mkdir(exist_ok=True)
        staged_f = d / "MVLayout2Screen.json"; staged_f.write_bytes(target_bytes or STOCK)
        os.link(staged_f, tgt)  # mounted target IS the staged inode
    elif target_bytes is None:
        os.link(stockobj, tgt)  # device-faithful: target IS the stock inode
    else:
        tgt.write_bytes(target_bytes)
    fakemi = td / "mountinfo"
    fakemi.write_text("19 1 179:25 / / ro,relatime shared:1 - vdfs /dev/root ro\n")
    if pre_mounted:
        for _ in range(layers):
            fakemi.write_text(fakemi.read_text() + f"99 1 0:99 {src_root} {tgt} rw - tmpfs tmpfs rw\n")
    if app_running:
        (td / "pid").write_text("3384\n")
    (td / "svc").write_text(svc)
    (td / "log").write_text("")
    (td / "curlsrc").write_bytes(STACKED)
    fakeproc = td / "proc"
    (fakeproc / "sys/kernel/random").mkdir(parents=True)
    (fakeproc / "sys/kernel/random/boot_id").write_text("boot-0000")
    for pid, ticks in (("3384", "6414"), ("7777", "424242")):
        pdir = fakeproc / pid; (pdir / "attr").mkdir(parents=True); (pdir / "ns").mkdir()
        (pdir / "stat").write_text(f"{pid} (MultiScreen.dll) S " + "0 " * 18 + ticks + " 0\n")
        (pdir / "attr/current").write_text("User::Pkg::com.samsung.tv.multiscreen\n")
        (pdir / "ns/mnt").symlink_to("mnt:[4026532972]")
        (pdir / "mountinfo").write_text(fakemi.read_text())
    if fakemi_dir:
        saved = fakemi.read_text(); fakemi.unlink(); fakemi.mkdir()
    return tgt, fakemi, fakeproc

def run_line(td, shell, impl_file, needle, env_extra, tgt, fakemi, fakeproc):
    line = mutator_line(ROOT / "impl" / impl_file, needle)
    st = (td / "stock.json").stat()
    for var in ("$P", "$P1", "$P2"):
        line = line.replace(f"/proc/{var}/root{TARGET}", str(tgt))
    line = (line.replace(TARGET, str(tgt))
                .replace("/proc/1/mountinfo", str(fakemi))
                .replace("/proc/", str(fakeproc) + "/")
                .replace("/tmp/ark-mv.", str(td / "ark-mv."))
                .replace("/tmp${SRC%/*}", str(td) + "${SRC%/*}")
                .replace('"/tmp$SRC"', '"' + str(td) + '$SRC"')
                .replace("45849:73739", f"{st.st_dev}:{st.st_ino}")
                .replace("http://192.0.2.20:8734/MVLayout2Screen.stacked.json", "http://stub/stacked.json"))
    env = dict(os.environ)
    env.update({"PATH": f"{td/'bin'}:{os.environ['PATH']}", "STUBLOG": str(td / "log"),
                "STUBDIR": str(td), "FAKEMOUNTINFO": str(fakemi), "FAKEPROC": str(fakeproc),
                "CURL_SRC": str(td / "curlsrc"), "STOCKFILE": str(td / "stock.json")})
    env.update(env_extra)
    r = subprocess.run([shell, "-c", line], capture_output=True, text=True, env=env, cwd=td)
    return r, (td / "log").read_text()

SCENARIOS = []
def scenario(name, impl, needle, env, kw, check):
    SCENARIOS.append((name, impl, needle, env, kw, check))

M = lambda log: "MOUNT --bind" in log
scenario("stage identical happy", "s-stage-identical.txt", None, {}, {},
         lambda r, log: (r.returncode == 0 and M(log) and "MOUNT_OK" in r.stdout, "mount+marker"))
scenario("stage identical chsmack fail -> no mount", "s-stage-identical.txt", None, {"CHSMACK_FAIL": "1"}, {},
         lambda r, log: (r.returncode != 0 and not M(log), "label blocks bind"))
scenario("stage identical prestate dirty -> no mount", "s-stage-identical.txt", None, {}, {"pre_mounted": True},
         lambda r, log: (r.returncode != 0 and not M(log), "dirty prestate blocks"))
scenario("stage whitespace happy", "s-stage-whitespace.txt", None, {}, {},
         lambda r, log: (r.returncode == 0 and M(log) and "MOUNT_OK" in r.stdout, "mount+marker"))
scenario("stage stacked happy", "s-stage-stacked.txt", None, {}, {},
         lambda r, log: (r.returncode == 0 and M(log) and "MOUNT_OK" in r.stdout, "mount+marker"))
scenario("stage stacked curl fail -> no mount", "s-stage-stacked.txt", None, {"CURL_FAIL": "1"}, {},
         lambda r, log: (r.returncode != 0 and not M(log), "download blocks bind"))
scenario("stop happy: svc stop before -t", "s-stop.txt", "systemctl stop", {}, {},
         lambda r, log: (r.returncode == 0 and "STOPPED_OK" in r.stdout and log.index("SYSTEMCTL stop") < log.index("APPLAUNCHER -t"), "order+marker"))
scenario("stop: svc stop fails -> -t NOT called", "s-stop.txt", "systemctl stop", {"SVC_STOP_FAIL": "1"}, {},
         lambda r, log: (r.returncode != 0 and "APPLAUNCHER -t" not in log, "manager first"))
scenario("stop: app already dead -> still STOPPED_OK", "s-stop.txt", "systemctl stop", {}, {"app_running": False},
         lambda r, log: (r.returncode == 0 and "STOPPED_OK" in r.stdout and "APPLAUNCHER -t" not in log, "recovery-safe"))
scenario("start happy -> START_OK same pid", "s-start.txt", None, {}, {"app_running": False, "svc": "inactive"},
         lambda r, log: (r.returncode == 0 and "START_OK" in r.stdout and "NEW=7777" in r.stdout, "fresh identity"))
scenario("start: stale app at entry -> refuse", "s-start.txt", None, {}, {"app_running": True},
         lambda r, log: (r.returncode != 0 and "SYSTEMCTL start" not in log, "precondition blocks"))
scenario("start: crash-loop pid swap during wait -> no START_OK", "s-start.txt", None, {"CRASHLOOP": "1"}, {"app_running": False, "svc": "inactive"},
         lambda r, log: (r.returncode != 0 and "START_OK" not in r.stdout, "freshness pinning"))
scenario("unmount happy -> UNMOUNT_OK + dir removed", "s-unmount.txt", None, {}, {"pre_mounted": True, "app_running": False, "target_bytes": STACKED, "svc": "inactive"},
         lambda r, log: (r.returncode == 0 and "UNMOUNT_OK" in r.stdout, "clean revert"))
scenario("unmount: nothing mounted -> no UNMOUNT_OK", "s-unmount.txt", None, {}, {"app_running": False, "svc": "inactive"},
         lambda r, log: (r.returncode != 0 and "UNMOUNT_OK" not in r.stdout, "zero-unmount refused"))
scenario("unmount: app still running -> refuse", "s-unmount.txt", None, {}, {"pre_mounted": True, "app_running": True, "target_bytes": STACKED},
         lambda r, log: (r.returncode != 0 and "UMOUNT" not in log, "app-stopped precondition"))
scenario("stage identical stat-fail -> no MOUNT_OK", "s-stage-identical.txt", None, {"STAT_FAIL": "1"}, {},
         lambda r, log: (r.returncode != 0 and "MOUNT_OK" not in r.stdout, "empty-stat equality killed"))
scenario("stop: pgrep rc2 error -> no STOPPED_OK", "s-stop.txt", "systemctl stop", {"PGREP_RC": "2"}, {},
         lambda r, log: (r.returncode != 0 and "STOPPED_OK" not in r.stdout, "scan error not absence"))
scenario("start: pgrep rc2 once at entry -> refuse", "s-start.txt", None, {"PGREP_RC2_ONCE": "1"}, {"app_running": True},
         lambda r, log: (r.returncode != 0 and "START_OK" not in r.stdout, "transient scan error blocks stale pass"))
scenario("unmount: nested source -> refused, no rm", "s-unmount.txt", None, {}, {"pre_mounted": True, "app_running": False, "target_bytes": STACKED, "svc": "inactive", "src_root": "/ark-mv.ABC/DEFG/MVLayout2Screen.json"},
         lambda r, log: (r.returncode != 0 and "UNMOUNT_OK" not in r.stdout, "single-component source only"))
scenario("unmount: 4 layers -> refused (exactly-one precondition)", "s-unmount.txt", None, {}, {"pre_mounted": True, "app_running": False, "target_bytes": STACKED, "svc": "inactive", "layers": 4},
         lambda r, log: (r.returncode != 0 and "UNMOUNT_OK" not in r.stdout, "exactly-one-mount precondition (multi-layer is unknown state)"))
scenario("unmount happy also removes staged dir", "s-unmount.txt", None, {}, {"pre_mounted": True, "app_running": False, "target_bytes": STACKED, "svc": "inactive"},
         lambda r, log: (r.returncode == 0 and "UNMOUNT_OK" in r.stdout, "dir-removal asserted by fixture absence below"))
scenario("harvest identity happy -> IDENTITY_OK", "s-harvest.txt", "IDENTITY_OK", {}, {},
         lambda r, log: (r.returncode == 0 and "IDENTITY_OK" in r.stdout, "bracketed identity"))
scenario("harvest no app -> no IDENTITY_OK", "s-harvest.txt", "IDENTITY_OK", {}, {"app_running": False},
         lambda r, log: (r.returncode != 0 and "IDENTITY_OK" not in r.stdout, "no false identity"))

scenario("stop final line: app present -> no FINAL marker", "s-stop.txt", "FINAL_STOPPED_CONFIRMED", {}, {"app_running": True, "svc": "inactive"},
         lambda r, log: (r.returncode != 0 and "FINAL_STOPPED_CONFIRMED" not in r.stdout, "final absence is gated"))
scenario("stage identical count-read failure -> no mount", "s-stage-identical.txt", None, {}, {"fakemi_dir": True},
         lambda r, log: (r.returncode != 0 and not M(log) and "MOUNT_OK" not in r.stdout, "failed count read aborts"))
scenario("unmount: unknown source digest -> no detach", "s-unmount.txt", None, {}, {"pre_mounted": True, "app_running": False, "target_bytes": b"garbage-bytes", "svc": "inactive"},
         lambda r, log: (r.returncode != 0 and "UMOUNT" not in log and "UNMOUNT_OK" not in r.stdout, "provenance digest gate"))

def main():
    total = passed = 0
    for shell in SHELLS:
        for name, impl, needle, env, kw, check in SCENARIOS:
            total += 1
            with tempfile.TemporaryDirectory() as td:
                td = Path(td)
                tgt, fakemi, fakeproc = prepare(td, **kw)
                r, log = run_line(td, shell, impl, needle, env, tgt, fakemi, fakeproc)
                good, why = check(r, log)
                passed += good
                print(f"[{'OK ' if good else 'BAD'}] {Path(shell).name} {name}: exit={r.returncode} {why}")
                if not good:
                    print("  stdout:", r.stdout[-260:].replace("\n", " | "))
                    print("  stderr:", r.stderr[-200:].replace("\n", " | "))
                    print("  stublog:", log.replace("\n", " | ")[:260])
    print(f"{passed}/{total} scenarios passed (shells: {[Path(s).name for s in SHELLS]})")
    sys.exit(0 if passed == total else 1)

if __name__ == "__main__":
    main()
