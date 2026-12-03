#!/usr/bin/env python3
"""Send one SSDP M-SEARCH and list the devices that answer.

Used to locate a Samsung monitor on the local network by its announcement.
One multicast query is sent (the same request any UPnP control point sends);
each responder's IP, search target and description URL are printed. For
responders that identify themselves as Samsung, the device description is
fetched and its model fields are shown. Nothing is written or controlled.

Usage:
    python3 -I ssdp_discover.py [--wait 4] [--match samsung]
"""
import argparse
import re
import socket
import sys
import time
import urllib.request

MSEARCH = (
    "M-SEARCH * HTTP/1.1\r\n"
    "HOST: 239.255.255.250:1900\r\n"
    'MAN: "ssdp:discover"\r\n'
    "MX: 2\r\n"
    "ST: ssdp:all\r\n"
    "\r\n"
)


def fetch_description(location):
    request = urllib.request.Request(location, headers={"User-Agent": "curl/8.5.0"})
    with urllib.request.urlopen(request, timeout=4) as response:
        text = response.read(262144).decode("utf-8", "replace")
    fields = {}
    for name in ("friendlyName", "manufacturer", "modelName", "modelNumber", "modelDescription", "deviceType"):
        match = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
        if match:
            fields[name] = re.sub(r"\s+", " ", match.group(1)).strip()[:120]
    return fields


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wait", type=float, default=4.0)
    parser.add_argument("--match", default="samsung")
    args = parser.parse_args()
    responders = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("0.0.0.0", 0))
        probe.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        probe.settimeout(0.5)
        port = probe.getsockname()[1]
        sent = probe.sendto(MSEARCH.encode("ascii"), ("239.255.255.250", 1900))
        print(f"sent {sent}-byte M-SEARCH from UDP port {port}; listening {args.wait:g}s")
        deadline = time.monotonic() + args.wait
        while time.monotonic() < deadline:
            try:
                data, address = probe.recvfrom(65535)
            except socket.timeout:
                continue
            headers = {}
            for line in data.decode("utf-8", "replace").splitlines():
                if ":" in line:
                    name, _, value = line.partition(":")
                    headers[name.strip().upper()] = value.strip()
            responders[address[0]] = headers
    print(f"responders: {len(responders)}")
    for ip, headers in sorted(responders.items(), key=lambda item: tuple(int(p) for p in item[0].split("."))):
        line = " ".join(f"{name}={headers[name]}" for name in ("ST", "SERVER", "LOCATION") if name in headers)
        is_match = args.match.lower() in line.lower()
        print(f"  {ip:<15} {'MATCH ' if is_match else '      '}{line[:200]}")
        if is_match and "LOCATION" in headers:
            try:
                print(f"                  description: {fetch_description(headers['LOCATION'])}")
            except Exception as error:  # description servers are varied; report and move on
                print(f"                  description unavailable: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
