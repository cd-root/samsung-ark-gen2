# Samsung Odyssey Ark Gen 2 firmware — inventory and blocker (2026-11-24)

Goal: two stacked 32:9 PC views on the Ark Gen 2 with KVM auto-switch when the
mouse crosses between them. Step 1 is reverse engineering the firmware.

Status: the package is downloaded, inventoried and intact, but every section and
the section table are AES-encrypted with the platform release key, and no public
key matches. Decryption needs the monitor itself. Nothing has been analyzed at
binary level yet.

## Package (observed)

Source: <https://downloadcenter.samsung.com/content/FM/202609/20260916113443280/T-OSCPCWWC_OS_0090.zip>

| Item | Value |
| --- | --- |
| Zip size / SHA-256 | 3,084,648,625 bytes / `1d798b059011ce812be6aaf0c1f625185588ba0fbabb82c45659b0e245fd54c9` |
| `T-OSCPCWWC-0090/image/upgrade.msd` | 1,546,571,410 bytes, SHA-256 `a0215503…5a24` |
| `T-OSCPCWWC-0080/image/upgrade_OSU.msd` | 1,537,134,258 bytes, SHA-256 `78d03b04…8c5c` |
| `SWU_AUTO_FLAG` | one byte, `0x31` (`1`) |

Each `.msd` MD5 equals the `md5sum` field in its own `info.txt`
(`evidence/00-hashes.txt`). That is integrity against the package metadata, not
a signature check; the device does that during update.

From `info.txt` and `info_OSU.txt` (`evidence/package-meta/`):

| Field | 0090 (full image) | 0080 (OS upgrade image) |
| --- | --- | --- |
| upgrade type | USB | USB, `os upgrade: _OSU` |
| firmware version | 02231, build 2026-07-24 | 06500, build 2026-02-27 |
| device type | Common | Retail |
| used key type | OscarP 2025 TV rel key | oscarp 2024 rel key |
| cipher suite | aes-256-cbc-sha512 | aes-256-cbc-sha512 |
| partitions field | `123456789101213141518192223` | same |

## Container layout (observed)

Both files are `MSDU11` containers in the layout described by the public
SamyGO `msddecrypt` and `theubusu/unixtract` tools, with one difference: the
model header blob starts with 8 unexplained bytes before `Salted__`.

```text
"MSDU11" | unk0 u32 | 0xd8 u32 | 0 u32 | count u32
count x { id u32, offset u64, size u64 }
header_count u32 (=1)
header_count x { offset u64, size u32, label_len u8, label }
header blob: prologue[8] "Salted__" salt[8] ciphertext
sections, back to back, starting at 0x10c2 (0090) / 0x10e2 (0080)
```

- `unk0` is `0xff4393e2` (0090) and `0x7d566f9c` (0080). It is not a CRC-32 of
  the table, the header blob, or their concatenation (tested); purpose unknown.
- The header blob is 4,056 bytes (0090, 252 AES blocks of ciphertext) and 4,088
  bytes (0080, 254 blocks). In the public format such a blob decrypts to a
  "Tizen Software Upgrade Tree Binary Format" table (versions 1.8 and 1.9 are
  documented; this file's version is unknown until it decrypts) holding section
  names, per-section salts, CRC-32 values and RSA signatures.
- Section ids are `1001..1009` in both files.

| id | 0090 offset / size | 0080 offset / size | 1 MiB sample entropy (0090 / 0080) |
| --- | --- | --- | --- |
| 1001 | 4,290 / 1,521,483,792 | 4,322 / 1,512,046,608 | 7.9998 / 7.9998 |
| 1002 | 1,521,488,082 / 11,498,320 | same size | 7.9998 / 7.9998 |
| 1003 | 1,532,986,402 / 4,186,128 | same size | 7.9998 / 7.9998 |
| 1004 | 1,537,172,530 / 3,661,840 | same size | 7.9998 / 7.9998 |
| 1005 | 1,540,834,370 / 3,137,552 | same size | 7.9998 / 7.9999 |
| 1006 | 1,543,971,922 / 1,564,688 | same size | 7.9998 / 7.9998 |
| 1007 | 1,545,536,610 / 917,520 | same size | 7.9998 / 7.9998 |
| 1008 | 1,546,454,130 / 116,240 | same size | 7.9985 / 7.9983 |
| 1009 | 1,546,570,370 / 1,040 | same size | 7.7955 / 7.8172 |

No section carries a recognizable magic in its first 64 bytes and all have
near-maximal entropy, so each is encrypted or compressed; `info.txt` states the
cipher, so encrypted. Full records: `evidence/msd-inventory-0090.json`,
`evidence/msd-inventory-0080-OSU.json`.

Inference, not observation: by order and size these match the nine sections
that public research reports for other 2025 platforms (`platform.img`,
`uImage`, `factory_peq.img`, `secos.bin`, `seret.bin`, `secos_drv.bin`,
`dtb.bin`, `ddr.init`, `sign.bin`); four sizes (`seret.bin`, `secos_drv.bin`,
`dtb.bin`, `sign.bin`) are byte-identical to a published RoseM 2025 image. The
real names are inside the encrypted table.

## Blocker

- `msd_decrypt.py probe` tried the 22 public MSD11 platform keys in
  `unixtract/src/keys.ukf` (2016–2026 platforms, named by platform code, none
  for `T-OSCP*`) and ten fork copies of that table against both header blobs:
  0 matches (`evidence/public-key-probe-*.txt`).
- The `chris-ritsen/samsung-tv-root` issue tracker has no report for
  `T-OSCP` or any Ark model; its nearest evidence is root on an Odyssey G6
  monitor (`T-PTMLWWC-1720.7`, Tizen 6.5) through the archive-launcher route.

## What unblocks it

All three need root on the monitor; the first two give a key or plaintext for
this package, the third skips the package.

1. Decrypt through the monitor's own SWU trusted application (commands 0, 1,
   2: initialize with the device's encrypted passphrase blob and the section
   salt, stream ciphertext, finalize). Documented in
   `BigSant/HyperTizen/docs/FIRMWARE_DECODE_QE77S95F_1296.md` and
   `chris-ritsen/samsung-tv-root/docs/research-notes/AES_EXTRACTION.md`.
   Requires root, an ARM Python runtime on the device, and a per-boot UEP
   bypass for unsigned native code.
2. Recover the platform passphrase on the device (command 3 on older Tizen, or
   the published padding-oracle recovery on Tizen 9), then run
   `msd_decrypt.py extract` here. The per-section CRC-32 is the built-in
   validation.
3. With root, copy the binaries and configuration straight off the running
   system instead of decrypting the update image.

Prerequisites common to all three: Developer Mode on the monitor (SDB on TCP
26101), network reachability from this host, Samsung `sdb`, and the
`samsung-tv-root` archive route, which is untested on this model and stages
files on the monitor during the attempt. Root is volatile (lost on reboot).

## Constraint on the end goal (inference from the public format)

The update package carries an RSA signature over the tree and per section, and
the device verifies it in the secure world. A modified package cannot be
signed without Samsung's private key, so a custom firmware cannot be flashed
through the normal USB path. Any change has to be applied on the running
monitor with root, and re-applied after each boot.

Unknown until binaries are readable: whether Multi View layouts and the KVM
switch zones are decided by Tizen software in this package or by a separate
scaler firmware that the package does not contain.

## Files

- Durable: `/mnt/d/projects/research/samsung-ark-gen2/`
  (`scripts/`, `notes/`, `evidence/`, `firmware/` for the zip copy).
- Scratch (fast local disk): `/var/tmp/samsung-ark-gen2/`
  (`firmware/` zip, `extract/zip/` unpacked package, `extract/head/` 8 MiB
  inflated heads, `extract/ref/` cloned public references: msddecrypt,
  unixtract, msd_OUITH_parser, samsung-tv-root, HyperTizen, vdfs-unpack,
  vdfs4; `extract/ref/forks/` public key tables).
- Scripts (all run with `python3 -I`, paths passed as arguments):
  - `zip_remote_ls.py` — inventory a remote zip by range requests.
  - `zip_member_head.py` — inflate the head of a member from a partial zip.
  - `msd_parse.py` — MSDU11 inventory, no decryption.
  - `msd_decrypt.py` — `probe` key candidates, `extract` with a key.
  - `selftest_msd_decrypt.py` — synthetic-container test of the tool (passes);
    it validates the code path against the published layout, not real firmware.
  - `html_posts_text.py` — plain text from saved forum pages.
