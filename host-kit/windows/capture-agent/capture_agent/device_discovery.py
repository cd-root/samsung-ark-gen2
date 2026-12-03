"""Read-only, non-invasive DirectShow / WDM video capture device presence inspection.

This module inspects Windows registry metadata (KSCATEGORY_VIDEO_CAPTURE and
DirectShow CLSID_VideoInputDeviceCategory) to report present video capture
devices and match configurable friendly-name patterns (e.g., Elgato Game Capture
4K Pro) while excluding unwanted virtual devices (e.g., OBS Virtual Camera).

SAFETY GUARANTEE:
- Strictly read-only registry inspection (winreg KEY_READ).
- Never instantiates DirectShow filters, never opens device handles, and never
  claims/locks a capture pin.
- Safe to import and call on Linux/WSL (returns an empty list unless simulated
  devices are supplied).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
import re
import sys

DEFAULT_CAPTURE_INCLUDE_PATTERNS: tuple[str, ...] = (
    r"Elgato.*4K\s*Pro",
    r"Game\s*Capture\s*4K\s*Pro",
    r"Elgato.*Game\s*Capture",
)

DEFAULT_CAPTURE_EXCLUDE_PATTERNS: tuple[str, ...] = (
    r"OBS\s*Virtual\s*Camera",
)

_KS_VIDEO_CAPTURE_GUID = "{65e8773d-8f56-11d0-a3b9-00a0c9223196}"
_DSHOW_VIDEO_INPUT_CLSID = "{860BB310-5D01-11d0-BD3B-00A0C911CE86}"


@dataclass(frozen=True)
class CaptureDeviceInfo:
    """Metadata describing a video capture device observed via read-only enumeration."""

    friendly_name: str
    source: str
    device_path: str = ""
    present: bool = True
    matched: bool = False
    ignored: bool = False
    ignore_reason: str = ""


@dataclass(frozen=True)
class CaptureDeviceCheckResult:
    """Evaluated outcome of matching discovered capture devices against patterns."""

    all_devices: tuple[CaptureDeviceInfo, ...]
    matched_devices: tuple[CaptureDeviceInfo, ...]
    ignored_devices: tuple[CaptureDeviceInfo, ...]
    other_devices: tuple[CaptureDeviceInfo, ...]
    platform_supported: bool

    @property
    def target_present(self) -> bool:
        return bool(self.matched_devices)


def evaluate_capture_devices(
    devices: Sequence[CaptureDeviceInfo],
    include_patterns: Sequence[re.Pattern[str]],
    exclude_patterns: Sequence[re.Pattern[str]],
    *,
    platform_supported: bool = True,
) -> CaptureDeviceCheckResult:
    """Classify capture devices using exclude-first, then include regex patterns."""
    evaluated: list[CaptureDeviceInfo] = []
    matched: list[CaptureDeviceInfo] = []
    ignored: list[CaptureDeviceInfo] = []
    other: list[CaptureDeviceInfo] = []

    for dev in devices:
        haystacks = [dev.friendly_name, dev.device_path]
        excluded_by: str | None = None
        for pat in exclude_patterns:
            if any(pat.search(h) for h in haystacks if h):
                excluded_by = pat.pattern
                break

        if excluded_by is not None:
            item = replace(
                dev,
                matched=False,
                ignored=True,
                ignore_reason=f"excluded by pattern {excluded_by!r}",
            )
            evaluated.append(item)
            ignored.append(item)
            continue

        is_match = False
        if dev.present:
            if not include_patterns:
                is_match = True
            else:
                is_match = any(
                    pat.search(h) is not None
                    for pat in include_patterns
                    for h in haystacks
                    if h
                )

        item = replace(dev, matched=is_match, ignored=False, ignore_reason="")
        evaluated.append(item)
        if is_match:
            matched.append(item)
        else:
            other.append(item)

    return CaptureDeviceCheckResult(
        all_devices=tuple(evaluated),
        matched_devices=tuple(matched),
        ignored_devices=tuple(ignored),
        other_devices=tuple(other),
        platform_supported=platform_supported,
    )


def _read_reg_str(winreg_mod: object, key: object, value_name: str) -> str:
    try:
        val, _ = winreg_mod.QueryValueEx(key, value_name)  # type: ignore[attr-defined]
        if isinstance(val, str):
            return val.strip()
    except OSError:
        pass
    return ""


def _read_reg_dword(winreg_mod: object, key: object, value_name: str) -> int | None:
    try:
        val, _ = winreg_mod.QueryValueEx(key, value_name)  # type: ignore[attr-defined]
        if isinstance(val, int) and not isinstance(val, bool):
            return int(val)
    except OSError:
        pass
    return None


def _enum_subkey_names(winreg_mod: object, key: object) -> list[str]:
    names: list[str] = []
    idx = 0
    while True:
        try:
            names.append(winreg_mod.EnumKey(key, idx))  # type: ignore[attr-defined]
            idx += 1
        except OSError:
            break
    return names


def _check_ks_subkey_linked(winreg_mod: object, interface_key: object, ref_subkeys: list[str]) -> bool:
    """Return True if Control\\Linked == 1 on the interface key or any of its reference subkeys."""
    candidates = ["Control"] + [f"{sub}\\Control" for sub in ref_subkeys if sub.startswith("#")]
    saw_linked_value = False
    for rel in candidates:
        try:
            with winreg_mod.OpenKey(interface_key, rel, 0, winreg_mod.KEY_READ) as ctrl:  # type: ignore[attr-defined]
                linked = _read_reg_dword(winreg_mod, ctrl, "Linked")
                if linked is not None:
                    saw_linked_value = True
                    if linked != 0:
                        return True
        except OSError:
            continue
    # If Windows didn't create a Control\Linked subkey, treat as not actively present
    return False if not saw_linked_value else False


def _read_ks_friendly_name(winreg_mod: object, interface_key: object, ref_subkeys: list[str]) -> str:
    direct = _read_reg_str(winreg_mod, interface_key, "FriendlyName")
    if direct:
        return direct
    for rel in (
        "#GLOBAL\\Device Parameters",
        "Device Parameters",
        *[f"{sub}\\Device Parameters" for sub in ref_subkeys if sub.startswith("#")],
    ):
        try:
            with winreg_mod.OpenKey(interface_key, rel, 0, winreg_mod.KEY_READ) as dp:  # type: ignore[attr-defined]
                name = _read_reg_str(winreg_mod, dp, "FriendlyName")
                if name:
                    return name
        except OSError:
            continue
    return ""


def enumerate_windows_capture_devices(*, include_not_present: bool = False) -> list[CaptureDeviceInfo]:
    """Read-only enumeration of DirectShow/WDM video capture devices on Windows.

    Returns an empty list on non-Windows platforms. Never opens a capture pin.
    """
    if sys.platform != "win32":
        return []

    import winreg

    devices: list[CaptureDeviceInfo] = []
    seen_present_names: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()

    # 1. Active WDM/KS video capture interfaces (hardware PCIe/USB capture cards, UVC devices)
    ks_root = rf"SYSTEM\CurrentControlSet\Control\DeviceClasses\{_KS_VIDEO_CAPTURE_GUID}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, ks_root, 0, winreg.KEY_READ) as root_key:
            for iface_name in _enum_subkey_names(winreg, root_key):
                try:
                    with winreg.OpenKey(root_key, iface_name, 0, winreg.KEY_READ) as iface_key:
                        ref_subkeys = _enum_subkey_names(winreg, iface_key)
                        present = _check_ks_subkey_linked(winreg, iface_key, ref_subkeys)
                        if not present and not include_not_present:
                            continue
                        friendly = _read_ks_friendly_name(winreg, iface_key, ref_subkeys)
                        if not friendly:
                            continue
                        dev_path = _read_reg_str(winreg, iface_key, "DeviceInstance") or iface_name
                        dedup = (friendly.casefold(), dev_path.casefold())
                        if dedup in seen_keys:
                            continue
                        seen_keys.add(dedup)
                        if present:
                            seen_present_names.add(friendly.casefold())
                        devices.append(
                            CaptureDeviceInfo(
                                friendly_name=friendly,
                                source="win32_ks_capture",
                                device_path=dev_path,
                                present=present,
                            )
                        )
                except OSError:
                    continue
    except OSError:
        pass

    # 2. DirectShow Video Input Device category (captures software sources like OBS Virtual Camera)
    dshow_root = rf"SOFTWARE\Classes\CLSID\{_DSHOW_VIDEO_INPUT_CLSID}\Instance"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, dshow_root, 0, winreg.KEY_READ) as ds_key:
            for inst_name in _enum_subkey_names(winreg, ds_key):
                try:
                    with winreg.OpenKey(ds_key, inst_name, 0, winreg.KEY_READ) as ikey:
                        friendly = _read_reg_str(winreg, ikey, "FriendlyName")
                        if not friendly:
                            continue
                        if friendly.casefold() in seen_present_names:
                            continue
                        dev_path = _read_reg_str(winreg, ikey, "DevicePath") or inst_name
                        dedup = (friendly.casefold(), dev_path.casefold())
                        if dedup in seen_keys:
                            continue
                        seen_keys.add(dedup)
                        seen_present_names.add(friendly.casefold())
                        devices.append(
                            CaptureDeviceInfo(
                                friendly_name=friendly,
                                source="win32_dshow_clsid",
                                device_path=dev_path,
                                present=True,
                            )
                        )
                except OSError:
                    continue
    except OSError:
        pass

    devices.sort(key=lambda d: (not d.present, d.friendly_name.casefold(), d.source))
    return devices
