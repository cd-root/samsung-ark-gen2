#!/usr/bin/env python3
"""Build impl/g4/out/MSView.noop.dll and impl/g4/out/MSView.ratio32.dll.

Asserts pinned SHA-256 of impl/g4/orig/MSView.dll, builds the ArkPatch dnlib
tool in Release mode, runs both noop and ratio builds twice to distinct temp
paths to verify byte-identical determinism, installs to impl/g4/out/, and
prints SHA-256 + byte size of each artifact.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

G4_DIR = Path(__file__).resolve().parent
ORIG_DLL = G4_DIR / "orig" / "MSView.dll"
PATCH_CSPROJ = G4_DIR / "patch" / "Patch.csproj"
TOOL_OUT_DIR = G4_DIR / "patch" / "bin" / "out"
OUT_DIR = G4_DIR / "out"

PINNED_ORIG_SHA256 = "006beb1eb26954f52edaefed07d023cc6336c8098d315316b971d67389490620"
PINNED_ORIG_SIZE = 3874816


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


def build_deterministic(
    dotnet: str,
    tool_dll: Path,
    mode: str,
    dest: Path,
    env: dict[str, str],
) -> tuple[str, int]:
    with tempfile.TemporaryDirectory(prefix=f"arkpatch-{mode}-") as td:
        t1 = Path(td) / f"run1.{mode}.dll"
        t2 = Path(td) / f"run2.{mode}.dll"
        run_cmd([dotnet, str(tool_dll), mode, str(ORIG_DLL), str(t1)], env, f"{mode}#1")
        run_cmd([dotnet, str(tool_dll), mode, str(ORIG_DLL), str(t2)], env, f"{mode}#2")
        b1 = t1.read_bytes()
        b2 = t2.read_bytes()
        h1 = sha256_bytes(b1)
        h2 = sha256_bytes(b2)
        if b1 != b2:
            die(f"{mode} build is NOT byte-deterministic: run1={h1} ({len(b1)} B) != run2={h2} ({len(b2)} B)")
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b1)
        return h1, len(b1)


def main() -> None:
    if not ORIG_DLL.is_file():
        die(f"missing input DLL: {ORIG_DLL}")
    orig_bytes = ORIG_DLL.read_bytes()
    orig_sha = sha256_bytes(orig_bytes)
    if len(orig_bytes) != PINNED_ORIG_SIZE:
        die(f"input size {len(orig_bytes)} != pinned {PINNED_ORIG_SIZE}")
    if orig_sha != PINNED_ORIG_SHA256:
        die(f"input sha256 {orig_sha} != pinned {PINNED_ORIG_SHA256}")
    print(f"verified input: {ORIG_DLL} sha256={orig_sha} size={len(orig_bytes)}")

    dotnet, env = resolve_dotnet()
    run_cmd(
        [dotnet, "build", str(PATCH_CSPROJ), "-c", "Release", "-o", str(TOOL_OUT_DIR), "--nologo"],
        env,
        "dotnet-build",
    )
    tool_dll = TOOL_OUT_DIR / "ArkPatch.dll"
    if not tool_dll.is_file():
        die(f"built tool not found: {tool_dll}")

    results = []
    for mode, out_name in (("noop", "MSView.noop.dll"), ("ratio", "MSView.ratio32.dll")):
        dest = OUT_DIR / out_name
        digest, size = build_deterministic(dotnet, tool_dll, mode, dest, env)
        results.append((dest, digest, size))

    print("=== BUILD SUMMARY ===")
    for dest, digest, size in results:
        print(f"{digest}  {size:10d}  {dest.relative_to(G4_DIR.parent.parent)}")


if __name__ == "__main__":
    main()
