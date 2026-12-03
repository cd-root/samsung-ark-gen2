# Root access on the monitor and what the live system shows (2026-11-24)

This supersedes the status in `02-root-attempt.md`. Root works on the monitor
and files can be pulled off it. Nothing has been modified on the monitor: every
session so far ended with `staging cleaned` and `system files unchanged`.

## Result

The public `chris-ritsen/samsung-tv-root` v0.0.13 `archive-root` route gives an
authenticated session as UID 0 on this monitor, which is not on that tool's
tested-model list:

```text
host: 192.0.2.10      runtime: 6.0 (detected)      authenticated: yes
uid: 0  euid: 0  gid: 0  egid: 0       cap eff: 0000003fffffffff
smack: User
preflight capabilities: /usr/bin/dotnet cap_setgid,cap_sys_admin=ei
                        /usr/sbin/sdbd-tarlauncher cap_setgid,cap_setuid=eip
system files unchanged: yes            staging cleaned: yes
```

Evidence: `logs/probe-02.log` (first successful probe). Root is volatile: each
run re-stages and re-launches, and nothing persists across a reboot.

## What it took

1. Developer Mode on (Apps → Settings → `12345`), host IP `192.0.2.20`.
2. SDB (TCP 26101) stayed closed through a first hard reboot. It opened only
   after Developer Mode was turned off and on again through the monitor's own
   restart prompt. I did not establish which part of that mattered; the
   monitor's API reported `developerMode: 1` and the right host IP the whole
   time, so that API field is not proof that SDB is running.
3. Windows Firewall: allow rules now exist for `samsung-tv-root.exe` and
   `python.exe` (Public profile), created by clicking Allow on the prompt.
4. The tool needs `openssl` on the PC's `PATH`; the copy shipped with Git for
   Windows (`C:\Program Files\Git\mingw64\bin`) is used, no install.

## Monitor (observed on the running system)

| Item | Value |
| --- | --- |
| Model / S/W | `LS55CG970NNXGO`, `T-OSCPCWWC-0090-2231.1` |
| OS | Tizen 9.0.0 (Tizen9/TV), `BUILD_ID=T-OSCPCWWC-0090-REL-202607242341` |
| Kernel | Linux 5.4.77 aarch64, built 2026-06-29 |
| SoC | device tree model "Samsung DTV based on OscarP SoC", `samsung,dtv samsung,sdp-oscarp`; Cortex-A76 (CPU part `0xd0b`) |
| Bootargs | `root=/dev/mmcblk0p18 rootfstype=vdfs ro ... model=4koc pba_none product=monitor` |
| Network | `192.0.2.10` on Wi-Fi; PC is `192.0.2.20` |

The build ID equals the downloaded firmware package's build date (2026-07-24),
so the package and the running software are the same build.

Storage and mounts:

- eMMC `mmcblk0` with partitions `p1`–`p24` (7.6 GB); `subroot1` (1.37 GiB) is
  mounted as `/` (vdfs, read-only) and `subroot2` (45 MiB) as `/prd` (vdfs, ro).
- `/factory_peq` = `mmcblk0p22` (squashfs), `/mnt/systemrw` = `p20` (20 MB),
  `/opt` = `p21` (3.9 GB, about 900 MB free, read-write), `/mnt/drm` = `p17`.
- The bootargs name `mmcblk0p18` (1.66 GB) and `p19` as the platform pair; how
  `subroot1`/`subroot2` map onto them was not examined.

Update-service files present in `/usr/share/org.tizen.tv.swu/`:
`itemsAESPassphraseEncrypted.txt` (416 bytes), `itemsSubModelAESPassphraseEncrypted.txt`
(416), `OpenAPIAESPassphraseEncrypted.txt` (80), `OpenAPISubmodelAESPassphraseEncrypted.txt`
(80), `itemsPublicRSAKey.txt`, `itemsPublicSubModelRSAKey.txt`. The updater is
`/usr/apps/org.tizen.tv.swu/bin/SWUMainApp`. These are the inputs for decrypting
the firmware package on the device; not used yet.

Tools on the monitor: `bash`, `curl`, `tar`, `gzip`, `xz`, `base64`, `openssl`,
`toybox`, GNU `split`, `dd`, `hexdump`, `md5sum`, `sha256sum`, `scp`, `sftp`,
`sqlite3`. Absent: `wget`, `nc`, `socat`, `python`, `perl`, `strings`.

## Multi-view components seen so far (listing only, not analyzed)

- Apps, all .NET packages (`*.deps.json`, `author-signature.xml`):
  `com.samsung.tv.multiviewsetupapp`, `com.samsung.tv.multiscreen`,
  `com.samsung.tv.coba.multiscreen`, `com.samsung.tv.multiview-bluetooth-audio`;
  also present and possibly related: `com.samsung.tv.arkwheel`,
  `com.samsung.tv.gamebar`.
- Libraries in `/usr/lib`: `libcapi-multiview-tv.so.0`,
  `libappcore-multiwindow.so.1`, `libapp-core-multi-window-cpp.so.1`,
  `libcapi-window-tv.so.0`, `libcapi-smsource.so.0`, `libsource-api.so`,
  `libtracksource.so`, `libep-system-api-source_pip.so`,
  `libtzsh_kvm_service.so.0`, `libscaler-client.so.0`, `libscaler-server.so.0`,
  `libds-tizen-scaler.so.0`, `libtv-resource-manager.so.1`,
  `libtv-resource-information.so.1`.
- Executables: `/usr/bin/multiscreen.sh`, `/usr/bin/multiscreenstart.sh`,
  `source-service`, `tvs-daemon`, `tvctx-manager`.

So the Multi View and KVM logic is in Tizen software on the monitor, which
answers the open question from note 01: it is in this firmware image.

## Host setup and scripts

Everything runs from the PC's Windows side because the monitor calls back to
the listening host; WSL is in NAT mode and cannot receive those callbacks.

| Piece | Location |
| --- | --- |
| Tool release 0.0.13 | `host-kit/windows/tool/samsung-tv-root-0.0.13-windows-x86_64/` |
| SDB 4.2.36 (Windows) | `host-kit/windows/sdb/data/tools/sdb.exe` |
| Tool source (library) | `host-kit/windows/lib/samsung_tv_root/` |
| Windows Python 3.13 | user install under `AppData\Local\Programs\Python\Python313` |

- `scripts/win.sh -- <windows command>`: runs a Windows command from WSL. This
  shell is entered through `sudo`/`su`, so `WSL_INTEROP` is missing and is
  recovered from an ancestor process; the relay refuses its first call after
  idle, so it warms up and retries once. A process started detached through it
  does not survive; long runs must stay attached to the channel.
- `scripts/arkroot.sh <name> [options]`: one root session via
  `scripts/arkroot.py`, a driver that reuses the tool's own staging, launch
  and cleanup and adds command output plus file pull. Inputs
  `sessions/<name>.txt` (commands) and `sessions/<name>.pull`
  (`<local-name> <remote-path>...`, paths relative to `/`); outputs in
  `sessions/<name>.out/`: `report-*.json` and `<local-name>.tar[.gz]`, each
  archive checked against a SHA-256 computed on the monitor.
- `scripts/show_report.py <session.out>`: print a driver report.
- `host-kit/windows/run-root.ps1` + `sessions/<name>.txt`, read with
  `scripts/show_session.py`: the stock CLI's `archive-root root` (no pull).
- `scripts/tcp_scan.py`, `scripts/ssdp_discover.py`: network inspection.

Quirks of the root channel, measured on this monitor:

- Each command runs as `/usr/bin/setsid /bin/sh -c ...`; stdout and stderr are
  capped at 1 MiB each and the timeout at 300 s.
- Backslashes in a command are doubled on the way to the monitor, so write
  backslash sequences inside double quotes: `tr "\n" " "` arrives as `tr '\n' ' '`,
  whereas `tr '\n' ' '` arrives as two backslashes.
- File read-back is limited to 4 MiB per chunk and to the session's staging
  directory, hence the tar-then-split design. Staging space is the free space
  on `/opt`, about 900 MB per session.

## State of the work

**Update later on 2026-11-24:** the multi-view components were pulled and
decompiled; the findings are in `04-multiview-internals.md` and the proposed
way forward is in `PLAN.md` (draft, awaiting review by a second session; the
owner asked that nothing be implemented before that review).

Done: root, system identification, tool list, component listing.

Not done: decrypting the firmware package. With root there are now two ways
to get plaintext for it without the OscarP key: read the mounted platform/product
images (`/dev/subroot1`, `/dev/subroot2`), or drive the update service's
trusted application on the device. Neither has been tried.

Open questions: whether Multi View layouts are restricted by app logic, by a
feature/configuration flag, or by the video pipeline; where the KVM auto-switch
zones are computed; and how any change can persist, given that a modified
firmware image cannot be signed (note 01).
