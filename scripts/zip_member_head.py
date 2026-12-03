#!/usr/bin/env python3
"""Inflate the first N bytes of a stored/deflated ZIP member from a local file.

Works on a partially downloaded archive, so the head of a multi-gigabyte
member can be examined before the whole file has arrived. The member is
treated as untrusted data and is only decompressed, never executed.

Usage:
    python3 -I zip_member_head.py <zip> <local_header_offset> <output> <bytes>
"""
import struct
import sys
import zlib


def main():
    if len(sys.argv) != 5:
        raise SystemExit(__doc__.splitlines()[0] + "\nusage: zip_member_head.py <zip> <local_header_offset> <output> <bytes>")
    zip_path, offset_text, output_path, wanted_text = sys.argv[1:]
    offset, wanted = int(offset_text, 0), int(wanted_text, 0)
    with open(zip_path, "rb") as archive:
        archive.seek(offset)
        header = archive.read(30)
        if header[:4] != b"PK\x03\x04":
            raise SystemExit(f"no local file header at {offset:#x}")
        method, = struct.unpack_from("<H", header, 8)
        name_len, extra_len = struct.unpack_from("<HH", header, 26)
        name = archive.read(name_len).decode("utf-8", "replace")
        archive.seek(extra_len, 1)
        if method not in (0, 8):
            raise SystemExit(f"unsupported compression method {method}")
        produced = 0
        with open(output_path, "wb") as out:
            if method == 0:
                remaining = wanted
                while remaining > 0:
                    chunk = archive.read(min(remaining, 8 << 20))
                    if not chunk:
                        break
                    out.write(chunk)
                    remaining -= len(chunk)
                    produced += len(chunk)
            else:
                decompressor = zlib.decompressobj(-15)
                while produced < wanted and not decompressor.eof:
                    chunk = archive.read(8 << 20)
                    if not chunk:
                        break
                    data = decompressor.decompress(chunk, wanted - produced)
                    out.write(data)
                    produced += len(data)
    print(f"member={name!r} method={method} wrote={produced} of {wanted} requested -> {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
