#!/usr/bin/env python3
"""TCP connect scan of one host, listing the ports that accept connections.

Used to see which services a monitor exposes (for example whether SDB is
listening on an unexpected port). It only opens TCP connections and, for each
open port, reads whatever banner the service sends first; nothing is sent.

Usage:
    python3 -I tcp_scan.py <ipv4> [--ports 1-65535] [--concurrency 400] [--timeout 1.5]
"""
import argparse
import asyncio
import sys
import time


async def probe(host, port, sem, timeout, results):
    async with sem:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        except (OSError, asyncio.TimeoutError):
            return
        banner = b""
        try:
            banner = await asyncio.wait_for(reader.read(96), timeout=1.0)
        except (OSError, asyncio.TimeoutError, asyncio.LimitOverrunError):
            pass
        try:
            writer.close()
            await writer.wait_closed()
        except OSError:
            pass
        results[port] = banner


def parse_ports(text):
    ports = []
    for part in text.split(","):
        if "-" in part:
            low, high = part.split("-", 1)
            ports.extend(range(int(low), int(high) + 1))
        elif part:
            ports.append(int(part))
    return ports


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("host")
    parser.add_argument("--ports", default="1-65535")
    parser.add_argument("--concurrency", type=int, default=400)
    parser.add_argument("--timeout", type=float, default=1.5)
    args = parser.parse_args()

    async def run():
        sem = asyncio.Semaphore(args.concurrency)
        results = {}
        started = time.monotonic()
        await asyncio.gather(*(probe(args.host, port, sem, args.timeout, results) for port in parse_ports(args.ports)))
        return results, time.monotonic() - started

    results, elapsed = asyncio.run(run())
    print(f"host {args.host}: {len(results)} open TCP port(s) in {elapsed:.1f}s")
    for port in sorted(results):
        banner = "".join(chr(b) if 32 <= b < 127 else "." for b in results[port])
        print(f"  {port:<6} {banner}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
