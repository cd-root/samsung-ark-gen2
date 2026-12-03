#!/usr/bin/env python3
"""List a remote ZIP's central directory using HTTP range requests.

Downloads only the end-of-central-directory records and the central
directory itself, so a multi-gigabyte archive can be inventoried before
(or without) fetching all of it. Treats every parsed value as untrusted
data: nothing is extracted, written into an archive path, or executed.

Usage:
    python3 -I zip_remote_ls.py <url> [--json <output.json>]
"""
import argparse
import json
import struct
import sys
import urllib.request

EOCD_SIG = 0x06054B50
ZIP64_EOCD_SIG = 0x06064B50
ZIP64_LOCATOR_SIG = 0x07064B50
CENTRAL_SIG = 0x02014B50
METHODS = {0: "store", 8: "deflate", 9: "deflate64", 12: "bzip2", 14: "lzma", 93: "zstd", 99: "aes"}


class RemoteZip:
    def __init__(self, url, chunk=1 << 20):
        self.url = url
        self.chunk = chunk
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=60) as resp:
            self.size = int(resp.headers["Content-Length"])
        self._start = 0
        self._buf = b""

    def read(self, offset, length):
        if offset < 0 or length < 0 or offset + length > self.size:
            raise ValueError(f"range {offset}+{length} outside file of {self.size} bytes")
        if self._buf and self._start <= offset and offset + length <= self._start + len(self._buf):
            start = offset - self._start
            return self._buf[start:start + length]
        req = self.request = urllib.request.Request(
            self.url, headers={"Range": f"bytes={offset}-{offset + length - 1}"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        self._start, self._buf = offset, data
        return data


def locate_central_directory(rz):
    tail_size = min(rz.size, 65557 + 20)
    tail = rz.read(rz.size - tail_size, tail_size)
    eocd_pos = tail.rfind(struct.pack("<I", EOCD_SIG))
    if eocd_pos < 0:
        raise ValueError("no end-of-central-directory record in the file tail")
    disk, cd_disk, disk_entries, total_entries, cd_size, cd_offset, comment_len = struct.unpack(
        "<HHHHIIH", tail[eocd_pos + 4:eocd_pos + 22])
    if cd_offset == 0xFFFFFFFF or cd_size == 0xFFFFFFFF or total_entries == 0xFFFF:
        loc_pos = tail.rfind(struct.pack("<I", ZIP64_LOCATOR_SIG), 0, eocd_pos)
        if loc_pos < 0:
            raise ValueError("ZIP64 sizes but no ZIP64 end-of-central-directory locator")
        z64_eocd_offset = struct.unpack("<Q", tail[loc_pos + 8:loc_pos + 16])[0]
        z64 = rz.read(z64_eocd_offset, 56)
        if struct.unpack("<I", z64[:4])[0] != ZIP64_EOCD_SIG:
            raise ValueError("ZIP64 end-of-central-directory record signature mismatch")
        total_entries, cd_size, cd_offset = struct.unpack("<QQQ", z64[32:56])
    return total_entries, cd_size, cd_offset


def parse_central_directory(data, count):
    pos, entries = 0, []
    for _ in range(count):
        if data[pos:pos + 4] != struct.pack("<I", CENTRAL_SIG):
            raise ValueError(f"central directory entry signature mismatch at {pos}")
        (ver_made, ver_need, flags, method, mtime, mdate, crc, comp_size, uncomp_size,
         name_len, extra_len, comment_len, disk_start, int_attr, ext_attr, local_offset) = struct.unpack(
            "<HHHHHHIIIHHHHHII", data[pos + 4:pos + 46])
        name = data[pos + 46:pos + 46 + name_len].decode("utf-8" if flags & 0x800 else "cp437", "replace")
        extra = data[pos + 46 + name_len:pos + 46 + name_len + extra_len]
        z64_sizes = []
        epos = 0
        while epos + 4 <= len(extra):
            tag, size = struct.unpack("<HH", extra[epos:epos + 4])
            body = extra[epos + 4:epos + 4 + size]
            if tag == 0x0001:
                bpos = 0
                for value in (uncomp_size, comp_size, local_offset, disk_start):
                    if value == 0xFFFFFFFF and bpos + 8 <= len(body):
                        z64_sizes.append(struct.unpack("<Q", body[bpos:bpos + 8])[0])
                        bpos += 8
            epos += 4 + size
        if len(z64_sizes) == 3:
            uncomp_size, comp_size, local_offset = z64_sizes
        entries.append({
            "name": name, "compressed": comp_size, "size": uncomp_size,
            "method": METHODS.get(method, f"method-{method}"), "crc32": f"{crc:08x}",
            "local_header_offset": local_offset, "flags": f"{flags:#06x}",
            "made_by": ver_made, "encrypted": bool(flags & 0x1),
            "dos_time": f"{(mdate >> 9) + 1980:04d}-{(mdate >> 5) & 0xF:02d}-{mdate & 0x1F:02d} "
                        f"{mtime >> 11:02d}:{(mtime >> 5) & 0x3F:02d}:{(mtime & 0x1F) * 2:02d}",
        })
        pos += 46 + name_len + extra_len + comment_len
    return entries


def extract_member(rz, entry, output_path):
    """Fetch one stored/deflated member by range request and verify it before writing."""
    import zlib
    if entry["method"] not in ("store", "deflate") or entry["encrypted"]:
        raise ValueError(f"unsupported member encoding: {entry['method']} encrypted={entry['encrypted']}")
    header = rz.read(entry["local_header_offset"], 30)
    if header[:4] != b"PK\x03\x04":
        raise ValueError("local file header signature mismatch")
    name_len, extra_len = struct.unpack("<HH", header[26:30])
    data_offset = entry["local_header_offset"] + 30 + name_len + extra_len
    payload = b""
    remaining = entry["compressed"]
    while remaining:
        take = min(remaining, 32 << 20)
        payload += rz.read(data_offset, take)
        data_offset += take
        remaining -= take
    data = payload if entry["method"] == "store" else zlib.decompress(payload, -15)
    crc = zlib.crc32(data) & 0xFFFFFFFF
    if len(data) != entry["size"] or f"{crc:08x}" != entry["crc32"]:
        raise ValueError(f"member {entry['name']} failed verification: size {len(data)} crc {crc:08x}")
    with open(output_path, "wb") as handle:
        handle.write(data)
    return len(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("url")
    parser.add_argument("--json", help="also write the entry list to this file")
    parser.add_argument("--extract", action="append", default=[], metavar="NAME=OUTPUT",
                        help="fetch one stored/deflated member and write it to OUTPUT")
    args = parser.parse_args()
    rz = RemoteZip(args.url)
    count, cd_size, cd_offset = locate_central_directory(rz)
    entries = parse_central_directory(rz.read(cd_offset, cd_size), count)
    print(f"file_size={rz.size} entries={len(entries)} central_directory_offset={cd_offset} size={cd_size}")
    total = sum(e["size"] for e in entries)
    print(f"total_uncompressed={total}")
    for e in entries:
        print(f"{e['size']:>12} {e['compressed']:>12} {e['method']:<8} enc={int(e['encrypted'])} "
              f"crc={e['crc32']} {e['dos_time']} {e['name']}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump({"url": args.url, "file_size": rz.size, "entries": entries}, handle, indent=1)
        print(f"wrote {args.json}")
    by_name = {e["name"]: e for e in entries}
    for request in args.extract:
        name, _, output_path = request.partition("=")
        if name not in by_name:
            raise SystemExit(f"no such member: {name}")
        written = extract_member(rz, by_name[name], output_path)
        print(f"extracted {written} bytes: {name} -> {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
