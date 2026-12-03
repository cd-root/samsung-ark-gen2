#!/usr/bin/env python3
"""Reproducibly extract pinned TVService + Multiview reference assemblies and build TvsTimingProbe into impl/g4/timing-probe/out/.

Verifies:
1. Reference assemblies extracted from sessions/pull-02.out/share-mv.tar.gz match pinned sizes & SHA256:
   - usr/share/dotnet.tizen/framework/Tizen.TV.Broadcast.TVService.dll
   - usr/share/dotnet.tizen/framework/Tizen.TV.Multiview.dll
2. Double-build into two isolated temp output dirs produces byte-identical
   TvsTimingProbe.dll and TvsTimingProbe.runtimeconfig.json written to impl/g4/timing-probe/out/.
3. Existing pinned Probe v1/v2 outputs in impl/g4/probe/out/ and impl/g4/probe/out2/ are NEVER modified.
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
REF_DIR = PROBE_DIR / "ref"
CSPROJ = PROBE_DIR / "TvsTimingProbe.csproj"
OUT_DIR = PROBE_DIR / "out"

PINNED_REFS = (
    (
        "usr/share/dotnet.tizen/framework/Tizen.TV.Broadcast.TVService.dll",
        "Tizen.TV.Broadcast.TVService.dll",
        278016,
        "c20adac85b302c968013bbb3fd78923827b5a70f62f8fc5ac0befe5dce4137b0",
    ),
    (
        "usr/share/dotnet.tizen/framework/Tizen.TV.Multiview.dll",
        "Tizen.TV.Multiview.dll",
        16896,
        "423a93e63b55c0e0082f5c5e2cfb2a66450d9e23740a6e6e9e0f67d60aa07041",
    ),
)

PINNED_OTHER_PROBES = {
    REPO_ROOT / "impl/g4/probe/out/TvsProbe.dll": "95f734cd37aa091d62527853d25538a3438510c1241fb5fd304ab054a1285e1a",
    REPO_ROOT / "impl/g4/probe/out/TvsProbe.runtimeconfig.json": "8ebf1afc4a8bfef5f6a7995da4e039ba5be15d2700e72c19dc308c7a21c01271",
    REPO_ROOT / "impl/g4/probe/out2/TvsProbe.dll": "222876d9ee3a1ace15b685b132816baf00055a2bf85c5e53336896a0c923973f",
    REPO_ROOT / "impl/g4/probe/out2/TvsProbe.runtimeconfig.json": "8ebf1afc4a8bfef5f6a7995da4e039ba5be15d2700e72c19dc308c7a21c01271",
}

OUTPUT_FILES = (
    "TvsTimingProbe.dll",
    "TvsTimingProbe.runtimeconfig.json",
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


def ensure_pinned_refs() -> None:
    if not SHARE_TAR.is_file():
        die(f"missing source archive: {SHARE_TAR}")
    REF_DIR.mkdir(parents=True, exist_ok=True)
    with tarfile.open(SHARE_TAR, "r:gz") as tf:
        for tar_member, file_name, expected_size, expected_sha in PINNED_REFS:
            try:
                member = tf.getmember(tar_member)
            except KeyError:
                die(f"archive {SHARE_TAR} missing member {tar_member}")
            fobj = tf.extractfile(member)
            if fobj is None:
                die(f"could not read archive member {tar_member}")
            data = fobj.read()
            if len(data) != expected_size:
                die(f"ref {file_name} size {len(data)} != pinned {expected_size}")
            digest = sha256_bytes(data)
            if digest != expected_sha:
                die(f"ref {file_name} sha256 {digest} != pinned {expected_sha}")
            dest = REF_DIR / file_name
            if not dest.is_file() or dest.read_bytes() != data:
                dest.write_bytes(data)
            print(f"verified ref: {dest.relative_to(REPO_ROOT)} sha256={digest} size={len(data)}")


def verify_other_probes_untouched() -> None:
    for path, expected in PINNED_OTHER_PROBES.items():
        if not path.is_file():
            die(f"pinned probe artifact missing: {path}")
        data = path.read_bytes()
        digest = sha256_bytes(data)
        if digest != expected:
            die(f"pinned probe artifact {path} modified: got {digest}, expected {expected}")
        print(f"verified untouched: {digest}  {len(data):10d}  {path.relative_to(REPO_ROOT)}")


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
    ensure_pinned_refs()
    verify_other_probes_untouched()
    dotnet, env = resolve_dotnet()

    with tempfile.TemporaryDirectory(prefix="tvstimingprobe-build-") as td:
        td_path = Path(td)
        out1, obj1 = td_path / "out1", td_path / "obj1"
        out2, obj2 = td_path / "out2", td_path / "obj2"
        out1.mkdir()
        obj1.mkdir()
        out2.mkdir()
        obj2.mkdir()

        build_once(dotnet, env, out1, obj1, "timing-build#1")
        build_once(dotnet, env, out2, obj2, "timing-build#2")

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        for existing in list(OUT_DIR.iterdir()):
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
            dest = OUT_DIR / name
            dest.write_bytes(b1)
            results.append((dest, h1, len(b1)))

    verify_other_probes_untouched()
    print("=== BUILD SUMMARY (timing-probe out, double-build byte-identical) ===")
    for dest, digest, size in results:
        print(f"{digest}  {size:10d}  {dest.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
