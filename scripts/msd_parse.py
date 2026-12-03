#!/usr/bin/env python3
"""Inventory a Samsung upgrade .msd firmware container without decrypting it.

Parses the MSDU10/MSDU11 layout documented by the SamyGO msddecrypt tool
(partition table followed by per-model "OUIT" header blobs), and for every
partition and header blob reports location, size, a magic/entropy sample and
OpenSSL `Salted__` markers. The file is treated as untrusted data: it is
only read, never executed.

Usage:
    python3 -I msd_parse.py <upgrade.msd> [--json <out.json>] [--sample 65536]
"""
import argparse
import collections
import json
import math
import struct
import sys

SALTED = b"Salted__"


def shannon_entropy(data):
    if not data:
        return 0.0
    counts = collections.Counter(data)
    total = len(data)
    return -sum((n / total) * math.log2(n / total) for n in counts.values())


def ascii_preview(data):
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def magic_guess(data):
    known = [
        (b"hsqs", "squashfs (le)"), (b"sqsh", "squashfs (be)"), (b"\x1f\x8b\x08", "gzip"),
        (b"\xfd7zXZ\x00", "xz"), (b"\x5d\x00\x00", "lzma"), (b"BZh", "bzip2"),
        (b"\x04\x22\x4d\x18", "lz4"), (b"\x28\xb5\x2f\xfd", "zstd"), (b"ELF", "ELF"),
        (b"\x7fELF", "ELF"), (b"uImage", "uImage legacy header at 0x24?"),
        (b"\x27\x05\x19\x56", "uImage"), (b"FDT", "flat device tree?"),
        (b"\xd0\x0d\xfe\xed", "FDT"), (b" Salted__", "openssl salted (offset 1)"),
        (b"OTAU", "OTAU"), (b"SWU", "SWU"), (b"EPK", "EPK"), (b"PK\x03\x04", "zip"),
        (b"Cr24", "chrome extension"), (b"VSVM", "samsung VM"),
    ]
    for magic, label in known:
        if data.startswith(magic):
            return label
    return ""


def parse(path, sample_size):
    handle = open(path, "rb")
    size = handle.seek(0, 2)
    handle.seek(0)
    head = handle.read(1 << 20)
    magic = head[:6]
    info = {"path": path, "file_size": size, "magic_hex": magic.hex(),
            "magic_ascii": ascii_preview(magic), "partitions": [], "headers": []}
    if magic == b"MSDU10":
        (nitems,) = struct.unpack_from("<I", head, 6)
        pos = 10
        for _ in range(nitems):
            pid, offs, psize = struct.unpack_from("<III", head, pos)
            pos += 12
            info["partitions"].append({"id": pid, "offset": offs, "size": psize})
        (nhdr,) = struct.unpack_from("<I", head, pos)
        pos += 4
        for _ in range(nhdr):
            offs, hsize, label_len = struct.unpack_from("<IIB", head, pos)
            pos += 9
            label = head[pos:pos + label_len]
            pos += label_len
            info["headers"].append({"label_ascii": ascii_preview(label), "label_hex": label.hex(),
                                    "offset": offs, "size": hsize})
        info["layout"] = "MSDU10"
    elif magic == b"MSDU11":
        unk0, unk1, unk2, nitems = struct.unpack_from("<IIII", head, 6)
        info["unknown_words"] = [unk0, unk1, unk2]
        pos = 22
        for _ in range(nitems):
            pid, offs, psize = struct.unpack_from("<IQQ", head, pos)
            pos += 20
            info["partitions"].append({"id": pid, "offset": offs, "size": psize})
        (nhdr,) = struct.unpack_from("<I", head, pos)
        pos += 4
        for _ in range(nhdr):
            offs, hsize, label_len = struct.unpack_from("<QIB", head, pos)
            pos += 13
            label = head[pos:pos + label_len]
            pos += label_len
            info["headers"].append({"label_ascii": ascii_preview(label), "label_hex": label.hex(),
                                    "offset": offs, "size": hsize})
        info["layout"] = "MSDU11"
    else:
        info["layout"] = "unknown"
        info["head_hex"] = head[:512].hex()
        return info

    for header in info["headers"]:
        handle.seek(header["offset"])
        blob = handle.read(header["size"])
        header["read"] = len(blob)
        delta = blob.find(SALTED)
        header["salted_offset"] = delta
        if delta >= 0:
            header["salt_hex"] = blob[delta + 8:delta + 16].hex()
            body = blob[delta + 16:]
            header["ciphertext_length"] = len(body)
            header["ciphertext_blocks"] = len(body) / 16.0
            header["ciphertext_entropy"] = round(shannon_entropy(body), 4)
        if header["read"] < 4096:
            header["head_hex"] = blob[:96].hex()
            header["head_ascii"] = ascii_preview(blob[:96])
            header["tail_hex"] = blob[-48:].hex()
            header["tail_ascii"] = ascii_preview(blob[-48:])

    for part in info["partitions"]:
        handle.seek(part["offset"])
        sample = handle.read(min(sample_size, part["size"]))
        part["sample_entropy"] = round(shannon_entropy(sample), 4)
        part["sample_magic"] = magic_guess(sample)
        part["head_hex"] = sample[:64].hex()
        part["head_ascii"] = ascii_preview(sample[:64])
        salted = sample.find(SALTED)
        if salted >= 0:
            part["salted_offset"] = salted
            part["salt_hex"] = sample[salted + 8:salted + 16].hex()
        if part["size"] >= 64:
            handle.seek(part["offset"] + part["size"] - 64)
            tail = handle.read(64)
            if len(tail) < 64:
                part["tail_beyond_file"] = True
                continue
            part["tail_hex"] = tail.hex()
            pad = tail[-1]
            if 1 <= pad <= 16 and tail[-pad:] == bytes([pad]) * pad:
                part["pkcs7_padding"] = pad
    handle.close()
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("msd")
    parser.add_argument("--json")
    parser.add_argument("--sample", type=int, default=65536)
    args = parser.parse_args()
    info = parse(args.msd, args.sample)
    print(f"file: {info['path']}\nsize: {info['file_size']}  magic: {info['magic_ascii']!r} "
          f"({info['magic_hex']})  layout: {info['layout']}")
    if "unknown_words" in info:
        print("unknown words:", [hex(w) for w in info["unknown_words"]])
    if info["layout"] == "unknown":
        for i in range(0, len(info["head_hex"]), 64):
            print(f"  {i // 2:04x}: {info['head_hex'][i:i + 64]}")
        return 0
    end = max([p["offset"] + p["size"] for p in info["partitions"]] +
              [h["offset"] + h["size"] for h in info["headers"]] + [0])
    print(f"highest byte used: {end}  trailing bytes: {info['file_size'] - end}")
    print(f"\nheaders [{len(info['headers'])}]")
    for h in info["headers"]:
        print(f"  {h['label_ascii']:<14} off={h['offset']:#x} size={h['size']} salted_at={h.get('salted_offset')} "
              f"salt={h.get('salt_hex')} ct_len={h.get('ciphertext_length')} ct_blocks={h.get('ciphertext_blocks')} "
              f"H={h.get('ciphertext_entropy')}")
    print(f"\npartitions [{len(info['partitions'])}]")
    print(f"  {'id':>3} {'offset':>12} {'size':>12} {'entropy':>8}  {'pad':>3}  magic / head")
    for p in info["partitions"]:
        print(f"  {p['id']:>3} {p['offset']:>12} {p['size']:>12} {p['sample_entropy']:>8}  {p.get('pkcs7_padding', '-'):>3}  "
              f"{p['sample_magic']} {p['head_ascii']}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as out:
            json.dump(info, out, indent=1)
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
