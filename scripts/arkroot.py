#!/usr/bin/env python3
"""One authenticated root session on the Odyssey Ark Gen 2, with file pull.

This is a thin driver around the public `samsung-tv-root` package (v0.0.13
source, standard library only). It reuses that tool's own archive-launcher
route unchanged for the parts that touch the monitor's persistent storage:
target checks, payload staging, the signed launch, and cleanup. Inside the
resulting root session it adds two things the stock CLI lacks:

  * a list of shell commands, each run as root with its output kept;
  * pulling remote files: a tar is created in the tool's own staging
    directory, split into chunks under the agent's 4 MiB READFILE limit and
    read back over the authenticated channel, then checked against a SHA-256
    computed on the monitor.

Run it on the Windows PC that the monitor can call back to:

  python arkroot.py --lib <dir containing samsung_tv_root> --sdb sdb.exe
                   --payloads <dir with SamsungTvRoot.dll> --out <dir>
                   [--commands FILE] [--pull FILE] [--gzip N]

`--commands`: one shell command per line ('#' starts a comment). Each
command's stdout and stderr are capped at 1 MiB by the on-device agent.
`--pull`: `<local-name> <remote-path>...` per line; paths are relative to /.
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import time
import traceback
from pathlib import Path

TV = "192.0.2.10"
CHUNK_BYTES = 3900 * 1024


def read_lines(path):
    if not path:
        return []
    text = Path(path).read_text(encoding="utf-8-sig")
    return [line.rstrip("\r") for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


async def run_command(connection, command, report, timeout):
    entry = {"command": command}
    try:
        result = await connection.execute(command, timeout)
        entry.update(exit_code=result.exit_code, timed_out=result.timed_out, stdout=result.stdout, stderr=result.stderr)
    except Exception as error:
        entry.update(error=f"{type(error).__name__}: {error}")
    report["commands"].append(entry)
    print(f"[cmd] exit={entry.get('exit_code')} {command[:110]}", flush=True)
    return entry


async def pull(connection, staging, local_name, paths, out, report, timeout, gzip):
    entry = {"name": local_name, "paths": paths}
    report["pulls"].append(entry)
    remote_tar = f"{staging}/{local_name}.tar" + (".gz" if gzip >= 0 else "")
    # Keep only paths that exist: the monitor's tar reports a missing path as an
    # error, and the shell on the monitor expands globs in the path list.
    present = await run_command(connection, "cd / && ls -d " + " ".join(paths) + " 2>/dev/null", report, timeout)
    existing = present.get("stdout", "").split()
    if not existing:
        entry["error"] = "none of the requested paths exist"
        return
    entry["paths"] = existing
    creator = f"cd / && tar -cf {'-' if gzip >= 0 else remote_tar} {' '.join(existing)}"
    if gzip >= 0:
        creator += f" | gzip -{gzip} > {remote_tar}"
    made = await run_command(connection, creator + "; echo rc=$?", report, timeout)
    if made.get("exit_code") != 0 or "rc=0" not in made.get("stdout", ""):
        entry["error"] = "tar did not finish cleanly"
        return
    meta = await run_command(connection, f"sha256sum {remote_tar}; wc -c < {remote_tar}", report, timeout)
    fields = meta.get("stdout", "").split()
    # `sha256sum FILE; wc -c < FILE` prints "<digest> <path>" then "<size>".
    if len(fields) < 3 or not re.fullmatch(r"[0-9a-f]{64}", fields[0]) or not fields[-1].isdigit():
        entry["error"] = "could not read size or digest of the remote archive"
        return
    expected_sha, expected_size = fields[0], int(fields[-1])
    if expected_size > 800 * 1024 * 1024:
        entry["error"] = f"archive of {expected_size} bytes is too large for one session"
        return
    prefix = f"{staging}/{local_name}.part."
    await run_command(connection, f"rm -f {prefix}*; split -b {CHUNK_BYTES} -d -a 3 {remote_tar} {prefix}", report, timeout)
    listing = await run_command(connection, f"ls {prefix}* | sort", report, timeout)
    parts = listing.get("stdout", "").split()
    started = time.monotonic()
    data = bytearray()
    try:
        for number, part in enumerate(parts, 1):
            piece = await connection.read_file(part, 600)
            data += piece.data
    except Exception as error:
        entry["error"] = f"read failed after {len(data)} bytes: {type(error).__name__}: {error}"
    entry.update(bytes=len(data), chunks=len(parts), seconds=round(time.monotonic() - started, 1))
    entry["sha256_ok"] = hashlib.sha256(data).hexdigest() == expected_sha and len(data) == expected_size
    if entry.get("sha256_ok"):
        target = out / (local_name + ".tar" + (".gz" if gzip >= 0 else ""))
        target.write_bytes(data)
        entry["file"] = str(target)
    await run_command(connection, f"rm -f {prefix}* {remote_tar}", report, timeout)
    print(f"[pull] {local_name}: {entry.get('bytes')} bytes in {entry.get('chunks')} chunk(s), "
          f"sha256 {'ok' if entry.get('sha256_ok') else 'MISMATCH'} {entry.get('error', '')}", flush=True)


async def session(args, commands, pulls):
    sys.path.insert(0, args.lib)
    os.environ["SDB"] = args.sdb
    from samsung_tv_root import archive_root as route
    from samsung_tv_root.root_agent import RootAgentServer, generate_secret
    from samsung_tv_root.sdb import SdbClient, find_sdb, route_callback_host

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    payloads = Path(args.payloads)
    callback = args.callback_host or route_callback_host(TV)
    bind = args.bind_host or callback
    report = {"tv": TV, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "commands": [], "pulls": [], "errors": []}
    client = SdbClient(find_sdb(), TV, timeout=args.sdb_timeout)
    assessment = await asyncio.to_thread(route._check_target, client, None)
    for name in route.PAYLOAD_FILES:
        if not (payloads / name).is_file():
            raise SystemExit(f"missing payload {payloads / name}")
    report["runtime"] = assessment.runtime
    package = "archive-root-" + secrets.token_hex(8)
    staging = f"{route.STAGING_ROOT}/{package}"
    report["package"] = package
    server = RootAgentServer(bind, 0, TV, generate_secret(), require_root=True)
    await server.start()
    launch_task = None
    staged = False
    try:
        with tempfile.TemporaryDirectory(prefix="arkroot-") as temp:
            directory = Path(temp)
            route._prepare_artifacts(directory, assessment.runtime, package, callback, server.listening_port, server.secret)
            staged = True
            await asyncio.to_thread(route._stage, client, directory, payloads, package)
            # client.capture waits for the on-device launcher, which lives for the
            # WHOLE session (accept + every command). Budget accordingly instead
            # of accept_timeout+20, which could kill the capture mid-session.
            capture_timeout = min(2400.0, args.accept_timeout + max(len(commands), 1) * args.command_timeout + 60)
            launch_task = asyncio.create_task(asyncio.to_thread(
                client.capture, f"/usr/bin/dotnet {staging}/SamsungTvArchiveRoot.dll {package}",
                callback_host=callback, bind_host=bind, timeout=capture_timeout))
            connection = await server.accept(args.accept_timeout)
            try:
                identity = await connection.ping()
                report["identity"] = {"uid": identity.uid, "euid": identity.euid, "gid": identity.gid,
                                      "cap_eff": identity.effective_capabilities, "smack": identity.smack_label.strip()}
                print(f"[root] uid={identity.uid} cap={identity.effective_capabilities}", flush=True)
                for command in commands:
                    entry = await run_command(connection, command, report, args.command_timeout)
                    if entry.get("error") or entry.get("timed_out") or entry.get("exit_code") != 0:
                        report["errors"].append(
                            f"aborted after failed command (exit={entry.get('exit_code')}, "
                            f"timed_out={entry.get('timed_out')}): {command[:80]}")
                        break
                for line in pulls:
                    local_name, *paths = line.split()
                    if paths:
                        await pull(connection, staging, local_name, paths, out, report, args.command_timeout, args.gzip)
            finally:
                try:
                    await connection.shutdown()
                except Exception:
                    pass
            launch_result = await asyncio.wait_for(launch_task, timeout=15)
            if "[exit:0]" not in launch_result.output:
                report["errors"].append("launcher exited unsuccessfully: " + launch_result.output.strip()[:500])
    except Exception as error:
        report["errors"].append(f"{type(error).__name__}: {error}")
        traceback.print_exc()
    finally:
        await server.close()
        if launch_task is not None and not launch_task.done():
            try:
                await asyncio.wait_for(launch_task, timeout=5)
            except Exception:
                pass
        if staged:
            try:
                report["staging_cleaned"] = await asyncio.to_thread(route._cleanup, client, package)
            except Exception as error:
                report["errors"].append(f"cleanup: {type(error).__name__}: {error}")
        try:
            final = await asyncio.to_thread(route._capture, client, route.SYSTEM_HASH_COMMAND)
            report["system_files_unchanged"] = final == assessment.original_hashes
        except Exception as error:
            report["errors"].append(f"system-file verification: {type(error).__name__}: {error}")
        report["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        target = out / f"report-{time.strftime('%Y%m%d-%H%M%S')}.json"
        target.write_text(json.dumps(report, indent=1), encoding="utf-8")
        print(f"[done] report {target} errors={len(report['errors'])} staging_cleaned={report.get('staging_cleaned')} "
              f"system_files_unchanged={report.get('system_files_unchanged')}", flush=True)
        # Report is durable on disk. Exit hard: a still-blocked capture worker
        # thread would otherwise hold interpreter shutdown for its full timeout.
        sys.stdout.flush(); sys.stderr.flush()
        os._exit(1 if report["errors"] else 0)
    return 1 if report["errors"] else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lib", required=True)
    parser.add_argument("--sdb", required=True)
    parser.add_argument("--payloads", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--commands")
    parser.add_argument("--pull")
    parser.add_argument("--gzip", type=int, default=-1, help="gzip level for pulled archives; -1 stores the tar raw")
    parser.add_argument("--command-timeout", type=float, default=120.0)
    parser.add_argument("--sdb-timeout", type=float, default=60.0)
    parser.add_argument("--accept-timeout", type=float, default=60.0)
    parser.add_argument("--callback-host")
    parser.add_argument("--bind-host")
    args = parser.parse_args()
    git_openssl = r"C:\Program Files\Git\mingw64\bin"
    if Path(git_openssl).is_dir():
        # The route signs its launch archive with an openssl binary; the copy
        # shipped with Git for Windows is enough, on PATH for this process only.
        os.environ["PATH"] = git_openssl + ";" + os.environ.get("PATH", "")
    return asyncio.run(session(args, read_lines(args.commands), read_lines(args.pull)))


if __name__ == "__main__":
    # os._exit: a still-blocked client.capture worker thread (accept-timeout
    # failure path) must not hold process exit after the report is written.
    _rc = main()
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(_rc)
