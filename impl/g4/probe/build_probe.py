#!/usr/bin/env python3
"""Reproducibly extract pinned TVService reference assembly and build Probe v2 into impl/g4/probe/out2/.

Verifies:
1. Reference assembly usr/share/dotnet.tizen/framework/Tizen.TV.Broadcast.TVService.dll
   extracted from sessions/pull-02.out/share-mv.tar.gz matches pinned size and SHA256.
2. Double-build into two isolated temp output dirs produces byte-identical
   TvsProbe.dll and TvsProbe.runtimeconfig.json written to impl/g4/probe/out2/.
3. Pinned Probe v1 outputs in impl/g4/probe/out/ are NEVER modified and still match their
   pinned SHA256 digests.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PROBE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PROBE_DIR.parent.parent.parent
SHARE_TAR = REPO_ROOT / "sessions" / "pull-02.out" / "share-mv.tar.gz"
TAR_MEMBER = "usr/share/dotnet.tizen/framework/Tizen.TV.Broadcast.TVService.dll"
REF_DIR = PROBE_DIR / "ref"
REF_DLL = REF_DIR / "Tizen.TV.Broadcast.TVService.dll"
CSPROJ = PROBE_DIR / "TvsProbe.csproj"
OUT_V1_DIR = PROBE_DIR / "out"
OUT_V2_DIR = PROBE_DIR / "out2"

PINNED_REF_SHA256 = "c20adac85b302c968013bbb3fd78923827b5a70f62f8fc5ac0befe5dce4137b0"
PINNED_REF_SIZE = 278016

PINNED_V1_OUT = {
    "TvsProbe.dll": "95f734cd37aa091d62527853d25538a3438510c1241fb5fd304ab054a1285e1a",
    "TvsProbe.runtimeconfig.json": "8ebf1afc4a8bfef5f6a7995da4e039ba5be15d2700e72c19dc308c7a21c01271",
}

OUTPUT_FILES = (
    "TvsProbe.dll",
    "TvsProbe.runtimeconfig.json",
)


def die(msg: str) -> None:
    sys.exit(f"FATAL: {msg}")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve_dotnet() -> tuple[str, dict[str, str]]:
    env = dict(os.environ)
    candidates = []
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
            return str(cand), env
    die("dotnet SDK not found (tried DOTNET_ROOT, /usr/local/share/dotnet, PATH)")


def ensure_pinned_ref() -> None:
    if not SHARE_TAR.is_file():
        die(f"missing source archive: {SHARE_TAR}")
    with tarfile.open(SHARE_TAR, "r:gz") as tf:
        try:
            member = tf.getmember(TAR_MEMBER)
        except KeyError:
            die(f"archive {SHARE_TAR} missing member {TAR_MEMBER}")
        fobj = tf.extractfile(member)
        if fobj is None:
            die(f"could not read archive member {TAR_MEMBER}")
        data = fobj.read()

    if len(data) != PINNED_REF_SIZE:
        die(f"ref assembly size {len(data)} != pinned {PINNED_REF_SIZE}")
    digest = sha256_bytes(data)
    if digest != PINNED_REF_SHA256:
        die(f"ref assembly sha256 {digest} != pinned {PINNED_REF_SHA256}")

    REF_DIR.mkdir(parents=True, exist_ok=True)
    if not REF_DLL.is_file() or REF_DLL.read_bytes() != data:
        REF_DLL.write_bytes(data)
    print(f"verified ref: {REF_DLL.relative_to(REPO_ROOT)} sha256={digest} size={len(data)}")


def verify_v1_out_untouched() -> None:
    for name, expected in PINNED_V1_OUT.items():
        p = OUT_V1_DIR / name
        if not p.is_file():
            die(f"pinned v1 artifact missing: {p}")
        data = p.read_bytes()
        digest = sha256_bytes(data)
        if digest != expected:
            die(f"pinned v1 artifact {p} modified: got {digest}, expected {expected}")
        print(f"verified v1 untouched: {digest}  {len(data):10d}  {p.relative_to(REPO_ROOT)}")


def run_cmd(cmd: list[str], env: dict[str, str], label: str) -> None:
    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if r.stdout:
        for line in r.stdout.rstrip().splitlines():
            print(f"[{label}] {line}")
    if r.returncode != 0:
        if r.stderr:
            for line in r.stderr.rstrip().splitlines():
                print(f"[{label} stderr] {line}", file=sys.stderr)
        die(f"{label} failed with exit code {r.returncode}: {' '.join(cmd)}")


def build_once(dotnet: str, env: dict[str, str], out_dir: Path, obj_dir: Path, label: str) -> None:
    # BaseIntermediateOutputPath MUST end with a trailing separator for MSBuild.
    base_obj = str(obj_dir) + os.sep
    run_cmd(
        [
            dotnet,
            "build",
            str(CSPROJ),
            "-c",
            "Release",
            "-o",
            str(out_dir),
            f"-p:BaseIntermediateOutputPath={base_obj}",
            "--nologo",
        ],
        env,
        label,
    )


def main() -> None:
    ensure_pinned_ref()
    verify_v1_out_untouched()
    dotnet, env = resolve_dotnet()

    with tempfile.TemporaryDirectory(prefix="tvsprobe2-build-") as td:
        td_path = Path(td)
        out1, obj1 = td_path / "out1", td_path / "obj1"
        out2, obj2 = td_path / "out2", td_path / "obj2"
        out1.mkdir()
        obj1.mkdir()
        out2.mkdir()
        obj2.mkdir()

        build_once(dotnet, env, out1, obj1, "v2-build#1")
        build_once(dotnet, env, out2, obj2, "v2-build#2")

        OUT_V2_DIR.mkdir(parents=True, exist_ok=True)
        # Remove any stale files in OUT_V2_DIR not in OUTPUT_FILES
        for existing in list(OUT_V2_DIR.iterdir()):
            if existing.is_file() and existing.name not in OUTPUT_FILES:
                existing.unlink()

        results = []
        for name in OUTPUT_FILES:
            p1, p2 = out1 / name, out2 / name
            if not p1.is_file() or not p2.is_file():
                die(f"expected build output missing: {name}")
            b1, b2 = p1.read_bytes(), p2.read_bytes()
            h1, h2 = sha256_bytes(b1), sha256_bytes(b2)
            if b1 != b2:
                die(f"{name} is NOT byte-deterministic: run1={h1} ({len(b1)} B) != run2={h2} ({len(b2)} B)")
            dest = OUT_V2_DIR / name
            dest.write_bytes(b1)
            results.append((dest, h1, len(b1)))

    verify_v1_out_untouched()
    print("=== BUILD SUMMARY (v2 out2, double-build byte-identical) ===")
    for dest, digest, size in results:
        print(f"{digest}  {size:10d}  {dest.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
