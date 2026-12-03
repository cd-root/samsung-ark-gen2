# Root attempt on the monitor — state and procedure (2026-11-24)

**Superseded:** SDB came up later the same day (after Developer Mode was
toggled off and on through the monitor's own restart) and the root probe
succeeded. Current state is in `03-root-access-and-live-system.md`; this note
is kept for the troubleshooting trail.

The user approved attempting root on their own monitor. Nothing has been run
against it yet: Developer Mode is off, so the route cannot start.

## Device (from the monitor's menu, supplied by the user)

| Field | Value |
| --- | --- |
| Model code | `LS55CG970NNXGO` (Odyssey Ark Gen 2) |
| S/W version | `T-OSCPCWWC-0090-2231.1`, `E0371440`, `BT - S` |
| Wired / wireless MAC | `94:e6:ba:xx:xx:01` / `94:e6:ba:xx:xx:02` (OUI = Samsung) |
| Address | `192.0.2.10`, reached over wireless (only the wireless MAC was in the PC's ARP table) |

The S/W version equals the downloaded package (`firm version: 02231.2026-07-24`,
minor 1), so the package is the exact installed build.

## Host network (observed)

- PC LAN address `192.0.2.20` on `192.0.2.0/24`, gateway `192.0.2.1`.
- Windows marks that network `Public`. All firewall profiles are on and there
  is no rule for the tool, so the first callback listener will trigger a
  Windows Firewall prompt.
- WSL runs in NAT mode (`192.0.2.30/20`). The monitor cannot connect into
  WSL, and SSDP multicast from WSL got no responders. The monitor's network API
  ports 8001/8002 and ICMP are reachable from WSL.

## Status

- 2026-11-24: TCP 26101 on the monitor refuses connections, so SDB is not
  listening: Developer Mode is off (or not yet started after a reboot).
- 2026-11-24, later: user enabled Developer Mode, set the host IP and did a
  full power cycle. Still blocked, now with a different cause:
  - The monitor's own discovery API (`http://192.0.2.10:8001/api/v2/`,
    `device` object) reports `developerMode: 1`, `developerIP: 192.0.2.20`
    (matches the PC), `networkType: wireless`, `model: 23_OSCP_GMT9_T09`,
    `modelName: LS55CG970NNXGO`, `TokenAuthSupport: true`.
  - TCP 26101 still returns a reset with TTL 63, the same as the monitor's
    open ports, so the monitor itself refuses; it is not a middlebox.
  - Full TCP scan: 14 open ports (1515, 7000, 7678, 8001, 8002, 8080, 8187,
    9119, 9197, 9999, 15500, 34671, 35729, 43043); `sdb connect` to each
    candidate failed, so SDB is not on another port.
  - Same symptom as `chris-ritsen/samsung-tv-root` issue #4 (Smart Monitor
    M70D: Developer Mode on, host address matches, 26101 refused; no answer
    published). An Odyssey G6 monitor (Tizen 6.5) does get SDB, so it is not
    universal to monitors.
  - No public source found with a fix. Untried on this monitor: the Apps
    panel indicator ("Developer Mode" at the top), toggling Developer Mode
    off/on and letting the monitor restart itself, and a wired connection.
- Host kit staged and checksum-verified (GitHub asset digests for the tool,
  Samsung's package index for SDB):
  - Windows: `host-kit/windows/tool/samsung-tv-root-0.0.13-windows-x86_64/samsung-tv-root.exe`,
    `host-kit/windows/sdb/data/tools/sdb.exe` (SDB 4.2.36). `doctor` reports
    `Ready: yes` on Windows AMD64.
  - Linux copy in scratch: `/var/tmp/samsung-ark-gen2/host-kit/linux/`.

## How the route works (from reading the v0.0.13 source, `archive_root.py`)

1. SDB on the monitor (TCP 26101) must accept the host. Every command then
   runs through the SDB package-name injection (`SVE-2025-50109`) as the sdk
   user and returns its output over a TCP callback to the host, so the
   monitor must be able to connect back to the listening host.
2. It checks `/usr/bin/dotnet` and `/usr/sbin/sdbd-tarlauncher` capabilities,
   the installed .NET runtime (3.1 or 6+) and `tar --to-command`.
3. It generates an RSA key on the host, stages two payload DLLs, a public key,
   a token and a signed `launch.sh` archive under
   `/home/owner/share/tmp/sdk_tools/`, and launches the payload through
   Samsung's signed-archive launcher, which runs the root agent as UID 0.
4. The root agent calls back; the host checks the shared secret, that the peer
   is the monitor, and that uid is 0. `probe` then removes its staging files
   and re-hashes `/etc/passwd` and the sdbd public key to confirm they are
   unchanged.

Because of the callback, run the Windows build on the PC, not the Linux build
inside WSL.

## Running Windows commands from this WSL session

Interop was unset in this shell because the session was entered through
`sudo`/`su`. The session's own socket is still in an ancestor's environment;
`scripts/win.sh` recovers it, warms the relay up and retries once:

```sh
scripts/win.sh --timeout 150 -- '<tool>\samsung-tv-root.exe' --sdb '<sdb>\sdb.exe' doctor
scripts/win.sh --timeout 150 -- '<tool>\samsung-tv-root.exe' --sdb '<sdb>\sdb.exe' archive-root probe 192.0.2.10
scripts/win.sh --timeout 150 -- '<tool>\samsung-tv-root.exe' --sdb '<sdb>\sdb.exe' archive-root root 192.0.2.10 --command 'id'
```

## Steps that need the user

1. On the monitor: Home → Apps → Settings (gear) → highlight App Settings and
   press 1 2 3 4 5 → Developer Mode on → PC IP `192.0.2.20`.
2. Fully restart the monitor (unplug for about a minute if a power press only
   enters standby).
3. Allow `samsung-tv-root.exe` in the Windows Firewall prompt when it appears
   (the network is Public, so tick Public).

Then: confirm TCP 26101 accepts, run `archive-root probe`, and if it reports
`uid: 0`, use `archive-root root ... --command` to read the live system.
