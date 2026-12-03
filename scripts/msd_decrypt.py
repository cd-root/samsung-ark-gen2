#!/usr/bin/env python3
"""Probe or decrypt a Samsung MSDU11 firmware package with candidate MSD11 keys.

Layout and crypto follow the public SamyGO / unixtract description of the
"Tizen Software Upgrade Tree Binary Format ver. 1.9" container:

  * the per-model header blob is 8 prologue bytes, then OpenSSL "Salted__",
    an 8-byte salt and AES-CBC ciphertext;
  * a 16-byte key means AES-128 with IV = MD5(salt); a 32-byte key means
    AES-256 with IV = first 16 bytes of SHA-256(salt);
  * the decrypted tree lists each section's id, name, CRC-32, RSA signature
    and per-section AES salt; sections are raw ciphertext with no header.

`probe` tries every candidate against the header blob and reports matches by
name only. `extract` needs one matching key and writes each decrypted section,
verifying its CRC-32. The firmware and key files are untrusted input: they are
only read. Key bytes are never printed.

Usage:
    python3 -I msd_decrypt.py probe  <upgrade.msd> --keys <keys.ukf> [--collection MSD11]
                                      [--passphrase-file <key.hex>]
    python3 -I msd_decrypt.py extract <upgrade.msd> (--keys <keys.ukf> --key-name <NAME> |
                                      --passphrase-file <key.hex>) --out <dir> [--only NAME ...] [--tree]
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msd_parse  # noqa: E402  (sibling module in this script's own directory)

from Crypto.Cipher import AES  # noqa: E402

TREE_MAGIC_19 = b"Tizen Software Upgrade Tree Binary Format ver. 1.9\x00"
VALIDITY_MARKERS = [
    (256, b"Tizen Software Upgrade Tree Binary Format ver. 1.8"),
    (262, b"Tizen Software Upgrade Tree Binary Format ver. 1.9"),
    (518, b"Tizen Software Upgrade Tree Binary Format ver. 1.9"),
]
SALTED = b"Salted__"
IV_DIGESTS = {16: {"md5": hashlib.md5}, 32: {"sha256": hashlib.sha256, "sha512": hashlib.sha512}}


class TreeError(Exception):
    pass


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, count):
        if self.pos + count > len(self.data):
            raise TreeError(f"truncated tree: need {count} bytes at {self.pos}, have {len(self.data)}")
        chunk = self.data[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def unpack(self, fmt):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def u8(self):
        return self.unpack("<B")

    def u16(self):
        return self.unpack("<H")

    def u32(self):
        return self.unpack("<I")

    def u64(self):
        return self.unpack("<Q")

    def text(self, count):
        return self.take(count).split(b"\x00", 1)[0].decode("ascii", "replace")


def strip_pkcs7(block):
    if not block:
        raise TreeError("decrypted stream is empty")
    pad = block[-1]
    if not 1 <= pad <= 16 or block[-pad:] != bytes([pad]) * pad:
        raise TreeError("invalid PKCS#7 padding")
    return block[:-pad]


def decrypt_region(key, salt, ciphertext, iv_digest=None):
    if len(ciphertext) % 16:
        raise TreeError("ciphertext is not AES-block aligned")
    digest = iv_digest or ("md5" if len(key) == 16 else "sha256")
    iv = IV_DIGESTS[len(key)][digest](salt).digest()[:16]
    return AES.new(key, AES.MODE_CBC, iv).decrypt(ciphertext)


def looks_like_tree(plain):
    return [offset for offset, marker in VALIDITY_MARKERS if plain[offset:offset + len(marker)] == marker]


def load_ukf_collection(path, collection):
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    match = re.search(r'collection\s+"%s"\s*:\s*\{' % re.escape(collection), text)
    if not match:
        raise SystemExit(f"collection {collection!r} not found in {path}")
    body, depth, index = [], 1, match.end()
    while index < len(text) and depth:
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        body.append(char)
        index += 1
    keys = []
    for name, hex_value in re.findall(r'"([^"]+)"\s*:\s*\{\s*x"([0-9A-Fa-f]+)"\s*\}', "".join(body)):
        keys.append((name, bytes.fromhex(hex_value)))
    return keys


def key_fingerprint(key):
    return f"{len(key) * 8}-bit sha256:{hashlib.sha256(key).hexdigest()[:12]}"


def parse_tree(plain):
    """Parse a decrypted ver. 1.9 tree into a dict (observations only).

    Every descriptor is a header (flag u8, size u32, tag u32) followed by a
    body that starts with its own flag byte. `size` counts the tag plus the
    body, so an unknown body is skipped as `size - 4` bytes.
    """
    reader = Reader(plain)
    tree = {"public_key_id": reader.u32(), "signature_size": reader.u16()}
    tree["signature_sha256"] = hashlib.sha256(reader.take(tree["signature_size"])).hexdigest()
    magic = reader.take(len(TREE_MAGIC_19))
    if magic != TREE_MAGIC_19:
        raise TreeError(f"tree magic mismatch: {magic!r}")
    tree["top_level"] = []
    for _ in range(reader.u32()):
        header_flag, size, tag = reader.u8(), reader.u32(), reader.u32()
        entry = {"tag": f"0x{tag:02x}", "size": size, "header_flag": header_flag}
        tree["top_level"].append(entry)
        if tag == 0x01:
            entry["kind"] = "upgrade_item"
            entry["flag"] = reader.u8()
            entry["id"] = reader.u32()
            entry["unknown_flag"] = reader.u8()
            entry["original_size"] = reader.u64()
            entry["processed_size"] = reader.u64()
            entry["unknown"] = reader.u16()
            entry["subdescriptors"] = []
            for _ in range(reader.u32()):
                sub_flag, sub_size, sub_tag = reader.u8(), reader.u32(), reader.u32()
                sub = {"tag": f"0x{sub_tag:02x}", "size": sub_size, "header_flag": sub_flag}
                entry["subdescriptors"].append(sub)
                if sub_tag == 0x0A:
                    sub["kind"] = "partition_version"
                    sub["flag"] = reader.u8()
                    entry["name"] = reader.text(reader.u8())
                elif sub_tag == 0x07:
                    sub["kind"] = "data_processing"
                    sub["flag"] = reader.u8()
                    sub["subdescriptors"] = []
                    for _ in range(reader.u32()):
                        dp_flag, dp_size, dp_tag = reader.u8(), reader.u32(), reader.u32()
                        dp = {"tag": f"0x{dp_tag:02x}", "size": dp_size, "header_flag": dp_flag}
                        sub["subdescriptors"].append(dp)
                        if dp_tag == 0x12:
                            dp["kind"] = "crc32"
                            dp["flag"] = reader.u8()
                            entry["crc32"] = f"{reader.u32():08x}"
                        elif dp_tag == 0x10:
                            dp["kind"] = "rsa_validation"
                            dp["flag"] = reader.u8()
                            entry["rsa_public_key_id"] = reader.u32()
                            signature_size = reader.u16()
                            entry["rsa_signature_size"] = signature_size
                            entry["rsa_signature_sha256"] = hashlib.sha256(reader.take(signature_size)).hexdigest()
                        elif dp_tag == 0x0E:
                            dp["kind"] = "aes_encryption"
                            dp["flag"] = reader.u8()
                            salt_size = reader.u8()
                            entry["aes"] = True
                            entry["salt_hex"] = reader.take(salt_size).hex()
                            entry["aes_processed_size"] = reader.u64()
                        else:
                            dp["kind"] = "unimplemented"
                            reader.take(dp_size - 4)
                elif sub_tag == 0x13:
                    sub["kind"] = "group_info"
                    sub["flag"] = reader.u8()
                    entry["group_id"] = reader.u32()
                else:
                    sub["kind"] = "unimplemented"
                    reader.take(sub_size - 4)
        elif tag == 0x02:
            entry["kind"] = "group"
            entry["flag"] = reader.u8()
            entry["group_id"] = reader.u32()
            entry["subdescriptors"] = []
            for _ in range(reader.u32()):
                sub_flag, sub_size, sub_tag = reader.u8(), reader.u32(), reader.u32()
                sub = {"tag": f"0x{sub_tag:02x}", "size": sub_size, "header_flag": sub_flag}
                entry["subdescriptors"].append(sub)
                if sub_tag == 0x19:
                    sub["kind"] = "sw_image_version"
                    sub["flag"] = reader.u8()
                    name_len = reader.u8()
                    sub["name"] = reader.text(name_len)
                    if sub_size - name_len - 4 == 7:
                        reader.u8()
                    sub["major"] = reader.u16()
                    sub["minor"] = reader.u16()
                elif sub_tag == 0x3D:
                    sub["kind"] = "device_type"
                    sub["flag"] = reader.u8()
                    sub["value"] = reader.text(reader.u8())
                else:
                    sub["kind"] = "unimplemented"
                    reader.take(sub_size - 4)
        elif tag == 0x37:
            entry["kind"] = "secure_downgrade"
            entry["flag"] = reader.u8()
            entry["image_generation_timestamp"] = reader.u32()
            entry["unknown"] = [reader.u32(), reader.u32()]
        elif tag == 0x3A:
            entry["kind"] = "os_upgrade_base_version"
            entry["flag"] = reader.u8()
            entry["version"] = f"{reader.u16()}.{reader.u16():02d}"
        elif tag == 0x23:
            entry["kind"] = "metadata"
            entry["flag"] = reader.u8()
            entry["name"] = reader.text(reader.u8())
            entry["value"] = reader.text(reader.u8())
        else:
            raise TreeError(f"unexpected top-level descriptor 0x{tag:02x} at {reader.pos}")
    tree["trailing_bytes"] = len(plain) - reader.pos
    return tree


def items_of(tree):
    return [entry for entry in tree["top_level"] if entry.get("kind") == "upgrade_item"]


def read_header_blob(handle, header):
    handle.seek(header["offset"])
    return handle.read(header["size"])


def split_salted(blob):
    delta = blob.find(SALTED)
    if delta < 0:
        raise TreeError("no Salted__ marker in header blob")
    return blob[:delta], blob[delta + 8:delta + 16], blob[delta + 16:]


def try_key(key, header_blob):
    prologue, salt, ciphertext = split_salted(header_blob)
    results = []
    for digest in IV_DIGESTS.get(len(key), {}):
        try:
            plain = decrypt_region(key, salt, ciphertext, digest)
        except TreeError as error:
            results.append((digest, None, str(error)))
            continue
        markers = looks_like_tree(plain)
        results.append((digest, plain if markers else None, f"markers={markers}"))
    return prologue, salt, results


def open_container(path):
    info = msd_parse.parse(path, 65536)
    if info.get("layout") != "MSDU11":
        raise SystemExit(f"{path}: unsupported layout {info.get('layout')} (magic {info['magic_ascii']!r})")
    if len(info["headers"]) != 1:
        raise SystemExit(f"{path}: expected exactly one model header, found {len(info['headers'])}")
    return info


def command_probe(args):
    info = open_container(args.msd)
    header = info["headers"][0]
    with open(args.msd, "rb") as handle:
        blob = read_header_blob(handle, header)
    prologue, salt, _ = split_salted(blob)
    print(f"file: {args.msd}\nheader: {header['label_ascii']} off={header['offset']:#x} size={header['size']}")
    print(f"prologue ({len(prologue)} bytes): {prologue.hex()}  salt: {salt.hex()}  ciphertext: {len(blob) - len(prologue) - 16} bytes")
    candidates = []
    if args.keys:
        candidates += load_ukf_collection(args.keys, args.collection)
    if args.passphrase_file:
        candidates.append(("passphrase-file", bytes.fromhex(Path(args.passphrase_file).read_text().split()[0])))
    if not candidates:
        raise SystemExit("no candidates: pass --keys and/or --passphrase-file")
    print(f"\ncandidates: {len(candidates)}")
    matched = []
    for name, key in candidates:
        found = []
        for digest, plain, note in try_key(key, blob)[2]:
            if plain is not None:
                parsed = "tree-parsed"
                try:
                    parse_tree(plain)
                except TreeError as error:
                    parsed = f"tree-parse-failed: {error}"
                found.append((digest, note, parsed))
        if found:
            matched.append(name)
        print(f"  {'MATCH  ' if found else 'no     '} {name:<18} {key_fingerprint(key)}  "
              f"{'; '.join(f'{d}: {n} ({p})' for d, n, p in found)}")
    print(f"\nresult: {len(matched)} matching key(s): {matched}")
    return 0 if matched else 1


def command_extract(args):
    if args.passphrase_file:
        key = bytes.fromhex(Path(args.passphrase_file).read_text().split()[0])
        key_name = "passphrase-file"
    else:
        selected = [item for item in load_ukf_collection(args.keys, args.collection) if item[0] == args.key_name]
        if not selected:
            raise SystemExit(f"key {args.key_name!r} not found in collection {args.collection!r}")
        key_name, key = selected[0]
    info = open_container(args.msd)
    header = info["headers"][0]
    with open(args.msd, "rb") as handle:
        blob = read_header_blob(handle, header)
        _, salt, results = try_key(key, blob)
        digest_name, plain = next(((item[0], item[1]) for item in results if item[1] is not None), (None, None))
        if plain is None:
            raise SystemExit(f"key {key_name!r} does not produce a valid tree: {results}")
        tree = parse_tree(plain)
        if args.tree:
            print(json.dumps(tree, indent=1))
        items = items_of(tree)
        partitions = info["partitions"]
        if len(items) != len(partitions):
            raise SystemExit(f"tree lists {len(items)} items but the container has {len(partitions)} sections")
        for entry in tree["top_level"]:
            for sub in entry.get("subdescriptors", []):
                if sub.get("kind") == "sw_image_version":
                    print(f"image: {sub['name']} {sub['major']}.{sub['minor']:02d}")
                elif sub.get("kind") == "device_type":
                    print(f"device type: {sub['value']}")
            if entry.get("kind") == "metadata":
                print(f"metadata: {entry.get('name')} = {entry.get('value')}")
        print(f"\nkey: {key_name} ({key_fingerprint(key)}, IV digest: {digest_name})")
        print(f"{'id':>5} {'name':<22} {'stored':>12} {'original':>12} {'crc32':>8}  aes  rsa   section_id/offset/size")
        report = []
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        for index, item in enumerate(items):
            section = partitions[index]
            selected = not args.only or item.get("name") in args.only
            print(f"{item['id']:>5} {item.get('name', '?'):<22} {section['size']:>12} {item.get('original_size', 0):>12} "
                  f"{item.get('crc32', '-'):>8}  {'yes' if item.get('aes') else 'no':<3}  "
                  f"{item.get('rsa_signature_size', '-'):>4}  {section['id']}/{section['offset']}/{section['size']}"
                  f"{'' if selected else '  (skipped)'}")
            if not selected:
                continue
            if section["id"] != item["id"]:
                raise SystemExit(f"section id {section['id']} does not match tree item id {item['id']}")
            handle.seek(section["offset"])
            stored = handle.read(section["size"])
            plain_section = stored
            if item.get("aes"):
                plain_section = strip_pkcs7(decrypt_region(key, bytes.fromhex(item["salt_hex"]), stored, digest_name))
            crc = f"{zlib.crc32(plain_section) & 0xFFFFFFFF:08x}"
            crc_ok = None if "crc32" not in item else crc == item["crc32"]
            target = out / Path(item.get("name", f"section_{item['id']}")).name
            target.write_bytes(plain_section)
            head = plain_section[:64]
            report.append({
                "id": item["id"], "name": item.get("name"), "section": section, "path": str(target),
                "bytes": len(plain_section), "crc32": crc, "expected_crc32": item.get("crc32"), "crc32_ok": crc_ok,
                "sha256": hashlib.sha256(plain_section).hexdigest(), "head_hex": head[:16].hex(),
                "head_ascii": "".join(chr(b) if 32 <= b < 127 else "." for b in head[:16]),
            })
            print(f"       -> {target}  {len(plain_section)} bytes  crc32 {'ok' if crc_ok else 'MISMATCH' if crc_ok is False else 'n/a'}"
                  f"  head={report[-1]['head_ascii']!r}")
        if args.report:
            Path(args.report).write_text(json.dumps({"msd": args.msd, "key_name": key_name, "tree": tree,
                                                     "sections": report}, indent=1), encoding="utf-8")
            print(f"\nwrote {args.report}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("probe", "extract"):
        sub = commands.add_parser(name)
        sub.add_argument("msd")
        sub.add_argument("--keys", help="ukf key file with an MSD11 collection")
        sub.add_argument("--collection", default="MSD11")
        sub.add_argument("--passphrase-file", help="file holding one key as hex (16 or 32 bytes)")
        if name == "extract":
            sub.add_argument("--key-name")
            sub.add_argument("--out", required=True)
            sub.add_argument("--only", nargs="*", help="decrypt only these section names")
            sub.add_argument("--tree", action="store_true", help="print the full descriptor tree")
            sub.add_argument("--report", help="write a JSON report here")
    args = parser.parse_args()
    if args.command == "extract" and not args.passphrase_file and not (args.keys and args.key_name):
        parser.error("extract needs --passphrase-file, or --keys together with --key-name")
    try:
        return command_probe(args) if args.command == "probe" else command_extract(args)
    except (TreeError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
