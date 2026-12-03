#!/usr/bin/env python3
"""Self-test for msd_decrypt.py against a synthetic MSDU11 container.

Builds a container from the documented layout (tree format ver. 1.9, one
group descriptor, several item descriptors including an unencrypted section,
an unimplemented descriptor, and both image-version layouts), encrypts it with
a throwaway random key, then runs `msd_decrypt.py extract` and checks that the
written sections equal the original plaintext.

This validates the tool's code paths, not the real-world format: both sides
follow the same published description. On real firmware the per-section CRC-32
in the tree is the independent check.

Usage:
    python3 -I selftest_msd_decrypt.py [--workdir <dir>]
"""
import argparse
import hashlib
import json
import os
import secrets
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

from Crypto.Cipher import AES

SCRIPT = Path(__file__).resolve().parent / "msd_decrypt.py"
MAGIC = b"Tizen Software Upgrade Tree Binary Format ver. 1.9\x00"


def pkcs7(data):
    pad = 16 - len(data) % 16
    return data + bytes([pad]) * pad


def encrypt(key, salt, data):
    iv = hashlib.sha256(salt).digest()[:16]
    return AES.new(key, AES.MODE_CBC, iv).encrypt(pkcs7(data))


def descriptor(tag, body, flag=1):
    return struct.pack("<BII", flag, 4 + len(body), tag) + body


def item(item_id, name, plaintext, encrypted, group_id, rsa_size):
    salt = secrets.token_bytes(8)
    stored = encrypt(KEY, salt, plaintext) if encrypted else plaintext
    sub = [
        descriptor(0x0A, struct.pack("<BB", 1, len(name)) + name),
        descriptor(0x07, struct.pack("<BI", 1, 3)
                   + descriptor(0x12, struct.pack("<BI", 1, zlib.crc32(plaintext) & 0xFFFFFFFF))
                   + descriptor(0x10, struct.pack("<BIH", 1, 7, rsa_size) + secrets.token_bytes(rsa_size))
                   + (descriptor(0x0E, struct.pack("<BB", 1, 8) + salt + struct.pack("<Q", len(stored))) if encrypted else b"")
                   + (b"" if encrypted else descriptor(0x77, secrets.token_bytes(5)))),
        descriptor(0x13, struct.pack("<BI", 1, group_id)),
        descriptor(0x55, secrets.token_bytes(9)),
    ]
    body = struct.pack("<BIBQQH", 1, item_id, 0, len(plaintext), len(stored), 0)
    body += struct.pack("<I", len(sub)) + b"".join(sub)
    return descriptor(0x01, body), stored


def group(group_id, name, padded):
    version_body = struct.pack("<BB", 1, len(name)) + name + (b"\x00" if padded else b"") + struct.pack("<HH", 2231, 1)
    sub = [
        descriptor(0x19, version_body),
        descriptor(0x3D, struct.pack("<BB", 1, 6) + b"Common"),
        descriptor(0x2A, secrets.token_bytes(12)),
    ]
    return descriptor(0x02, struct.pack("<BI", 1, group_id) + struct.pack("<I", len(sub)) + b"".join(sub))


def build(path, workdir):
    global KEY
    KEY = secrets.token_bytes(32)
    sections = [
        (b"platform", secrets.token_bytes(70_000), True),
        (b"uImage", secrets.randbits(8 * 4_096).to_bytes(4_096, "big"), True),
        (b"plain.bin", secrets.randbits(8 * 1_000).to_bytes(1_000, "big"), False),
        (b"dtb.bin", secrets.randbits(8 * 300).to_bytes(300, "big"), True),
    ]
    tree = struct.pack("<IH", 1, 256) + secrets.token_bytes(256) + MAGIC
    tops = [
        group(1, b"T-OSCPCWWC-TEST", padded=False),
        group(2, b"T-OSCPCWWC-TEST", padded=True),
        descriptor(0x37, struct.pack("<BIII", 1, 2_000_000_000, 0, 0)),
        descriptor(0x3A, struct.pack("<BHH", 1, 6500, 0)),
        descriptor(0x23, struct.pack("<BB", 1, 5) + b"cntry" + struct.pack("<B", 3) + b"USA"),
    ]
    stored_sections = []
    for index, (name, plaintext, encrypted) in enumerate(sections):
        entry, stored = item(1001 + index, name, plaintext, encrypted, 1 + index % 2, 256 if index % 2 else 512)
        tops.append(entry)
        stored_sections.append((plaintext, stored))
    tree += struct.pack("<I", len(tops)) + b"".join(tops)

    entry_count = len(sections)
    table_size = 22 + 20 * entry_count
    header_offset = table_size + 4 + 13 + len(b"T-OSCPCWWC-TEST")
    header_blob = secrets.token_bytes(8) + b"Salted__" + (salt := secrets.token_bytes(8)) + encrypt(KEY, salt, tree)
    offset = header_offset + len(header_blob)
    entries, blobs = b"", b""
    for index, (_, stored) in enumerate(stored_sections):
        entries += struct.pack("<IQQ", 1001 + index, offset, len(stored))
        blobs += stored
        offset += len(stored)
    container = b"MSDU11" + struct.pack("<IIII", 0x7D566F9C, 0xD8, 0, entry_count) + entries
    container += struct.pack("<I", 1) + struct.pack("<QIB", header_offset, len(header_blob), 15) + b"T-OSCPCWWC-TEST"
    container += header_blob + blobs
    msd = Path(workdir) / "synthetic.msd"
    msd.write_bytes(container)
    key_file = Path(workdir) / "throwaway-key.hex"
    key_file.write_text(KEY.hex())
    return msd, key_file, sections, header_offset


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workdir")
    args = parser.parse_args()
    workdir = args.workdir or tempfile.mkdtemp(prefix="msd-selftest-")
    os.makedirs(workdir, exist_ok=True)
    msd, key_file, sections, header_offset = build(None, workdir)
    out = Path(workdir) / "out"
    report = Path(workdir) / "report.json"
    probe = subprocess.run([sys.executable, "-I", str(SCRIPT), "probe", str(msd), "--passphrase-file", str(key_file)],
                           capture_output=True, text=True)
    extract = subprocess.run([sys.executable, "-I", str(SCRIPT), "extract", str(msd), "--passphrase-file", str(key_file),
                              "--out", str(out), "--report", str(report)], capture_output=True, text=True)
    print(probe.stdout[-400:], probe.stderr[-400:])
    print(extract.stdout, extract.stderr[-600:])
    failures = []
    if probe.returncode != 0 or "1 matching key" not in probe.stdout:
        failures.append("probe did not report exactly one match")
    if extract.returncode != 0:
        failures.append(f"extract exit code {extract.returncode}")
    for name, plaintext, _ in sections:
        target = out / name.decode()
        if not target.exists() or target.read_bytes() != plaintext:
            failures.append(f"section {name!r} not recovered byte-for-byte")
    if report.exists():
        data = json.loads(report.read_text())
        for record in data["sections"]:
            if record["crc32_ok"] is not True:
                failures.append(f"section {record['name']} crc32_ok={record['crc32_ok']}")
        image = [sub for entry in data["tree"]["top_level"] for sub in entry.get("subdescriptors", [])
                 if sub.get("kind") == "sw_image_version"]
        if len(image) != 2 or any(sub["major"] != 2231 or sub["minor"] != 1 for sub in image):
            failures.append(f"image version descriptors wrong: {image}")
    else:
        failures.append("no report written")
    print(f"\nworkdir: {workdir}\nresult: {'PASS' if not failures else 'FAIL'}")
    for failure in failures:
        print("  -", failure)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
