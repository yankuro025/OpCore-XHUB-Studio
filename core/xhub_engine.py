"""
xhub_engine.py - Cross-platform ACPI-based USB port mapping engine (XHUB/HUBX method)
Derived from 5T33Z0/XHUB-Mapper v3.2.0 and enhanced for Windows, macOS, and Linux:
  - Live macOS IORegistry introspection when running on macOS
  - Hardware Sniffer Report.json USB Controller correlation on Windows/Linux/offline
  - Shared cross-platform iasl toolchain (integrates with OpCore-Simplify's DSDT/iasl)
  - Optional single-file unified SSDT merging via core.acpi_merger
  - Conflicting USB kext cleanup & XhciPortLimit enforcement in OpenCore config.plist
"""
from __future__ import annotations

__version__ = "3.2.0-unified"

import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from core.acpi_merger import merge_and_compile_ssdts, decompile_aml_to_dsl

MAX_PORTS = 15
HUBS = {"RHUB": "XHUB", "HUBN": "HUBX"}
RENAMES = {"XHC1": "SHCI", "EHC1": "EH01", "EHC2": "EH02"}
SUSPECT_CONTROLLERS = set(RENAMES.keys())

CONFLICTING_USB_KEXTS = {
    "usbports.kext",
    "usbmap.kext",
    "utbmap.kext",
    "utbdefault.kext",
    "usbtoolbox.kext",
    "usbinjectall.kext",
}

PORT_TYPES = {
    "typea": 0x00,
    "mini-ab": 0x01,
    "expresscard": 0x02,
    "usb3-a": 0x03,
    "usb3-b": 0x04,
    "usb3-micro-b": 0x05,
    "usb3-micro-ab": 0x06,
    "usb3-power-b": 0x07,
    "typec-hs": 0x08,
    "typec-switch": 0x09,
    "typec-noswitch": 0x0A,
    "internal": 0xFF,
}
TYPE_ALIASES = {"usb2": 0x00, "usb3": 0x03}
TYPE_NAMES = {v: k for k, v in PORT_TYPES.items()}

DEFAULT_PLD_BUFFER = [
    "/* 0000 */  0x81, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,",
    "/* 0008 */  0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00",
]

INTERNAL_HINT = (
    "Built-in devices (Bluetooth, laptop webcam, card reader ...) sit on ports that must be "
    "set to type 'internal' (0xFF) to operate reliably."
)

IASL_URL_MACOS = "https://raw.githubusercontent.com/acidanthera/MaciASL/master/Dist/iasl-stable"


class UserError(Exception):
    """Actionable error for end users."""


# ---------------------------------------------------------------------------
# String & Identifier Sanitization
# ---------------------------------------------------------------------------

def sanitize_comment(text: Any) -> str:
    if not text:
        return ""
    s = re.sub(r"[\r\n\t]+", " ", str(text))
    s = re.sub(r" {2,}", " ", s).strip()
    return s.replace("*/", "* /")


def sanitize_asl_name(raw_name: str, fallback_prefix: str = "HS", index: int = 1) -> str:
    name = str(raw_name).strip()
    m_port = re.match(r"^Port\s*(\d+)$", name, re.IGNORECASE)
    if m_port:
        num = int(m_port.group(1))
        return f"{fallback_prefix}{num:02d}"
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", name)
    if not cleaned:
        return f"{fallback_prefix}{index:02d}"
    return (cleaned + "____")[:4]


# ---------------------------------------------------------------------------
# Live macOS IORegistry & Cross-Platform Report.json Correlation
# ---------------------------------------------------------------------------

@dataclass
class LiveController:
    name: str
    acpi_path: str
    pci_address: Optional[int]
    pci_debug: str
    driver: str
    active_ports: List[str] = field(default_factory=list)


def parse_ioreg_pcidebug(debug_str: str) -> Optional[int]:
    if not debug_str:
        return None
    s = debug_str.strip().strip('"')
    m_dec = re.match(r"^(\d+):(\d+):(\d+)$", s)
    if m_dec:
        dev, fn = int(m_dec.group(2)), int(m_dec.group(3))
        return (dev << 16) | fn
    m_hex = re.match(r"^[0-9A-Fa-f]{2}:([0-9A-Fa-f]{2})\.([0-9A-Fa-f])$", s)
    if m_hex:
        dev, fn = int(m_hex.group(1), 16), int(m_hex.group(2), 16)
        return (dev << 16) | fn
    return None


def parse_pci_path_address(pci_path: str) -> Optional[int]:
    """Extract leaf (dev << 16) | fn from OpenCore PCI Path like PciRoot(0x0)/Pci(0x14,0x0)."""
    if not pci_path:
        return None
    matches = re.findall(r"Pci\(\s*(0x[0-9A-Fa-f]+|\d+)\s*,\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", pci_path)
    if not matches:
        return None
    dev_s, fn_s = matches[-1]
    try:
        return (int(dev_s, 0) << 16) | int(fn_s, 0)
    except ValueError:
        return None


def parse_name_pci_address(node_name: str) -> Optional[int]:
    if "@" not in node_name:
        return None
    raw = node_name.split("@")[-1].strip()
    if "," in raw:
        parts = raw.split(",")
        try:
            return (int(parts[0], 16) << 16) | int(parts[1], 16)
        except ValueError:
            return None
    try:
        val = int(raw, 16)
        return (val << 16) if val <= 0x1F else val
    except ValueError:
        return None


def normalize_path_tokens(path: str) -> List[str]:
    cleaned = path.replace("IOACPIPlane:", "").strip()
    raw_segs = [s.split("@")[0] for s in re.split(r"[./]", cleaned) if s]
    norm = []
    for s in raw_segs:
        token = s.strip("\\_").upper()
        if token:
            norm.append(token)
    return norm


def get_live_xhci_controllers() -> List[LiveController]:
    """Query macOS IORegistry on darwin; returns [] cleanly on Windows/Linux."""
    if sys.platform != "darwin":
        return []
    cmd = ["/usr/sbin/ioreg", "-lw0", "-p", "IOService"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=15)
        if res.returncode != 0 or not res.stdout:
            return []
        raw_lines = res.stdout.splitlines()
    except Exception:
        return []

    controllers: List[LiveController] = []
    current_pci: Optional[Dict[str, Any]] = None

    pci_pattern = re.compile(r"\+-o\s+([^<]+?)\s*<class\s+IOPCIDevice,", re.I)
    driver_pattern = re.compile(r"\+-o\s+([^<]+?)\s*<class\s+([A-Za-z0-9_]*USB[A-Za-z0-9_]*),", re.I)
    port_pattern = re.compile(r"\+-o\s+([A-Za-z0-9_]+)@[0-9A-Fa-f]+\s*<class\s+[A-Za-z0-9]*USB[A-Za-z0-9]*Port,", re.I)
    prop_pattern = re.compile(r'^[|\s]*"([^"]+)"\s*=\s*(.*)$')
    non_controllers = ("Port", "Hub", "Device", "Interface", "PacketFilter", "Endpoint", "Pipe", "Descriptor")

    def finalize_pci(pci_data: Dict[str, Any]) -> None:
        if not pci_data.get("is_usb_host"):
            return
        props = pci_data.get("props", {})
        raw_acpi = props.get("acpi-path", "").strip('"')
        pcidebug = props.get("pcidebug", "").strip('"')
        pci_addr = parse_ioreg_pcidebug(pcidebug)
        if pci_addr is None:
            pci_addr = parse_name_pci_address(pci_data["name"])
        driver = pci_data.get("driver") or "AppleUSBHostController"
        controllers.append(
            LiveController(
                name=pci_data["name"].split("@")[0],
                acpi_path=raw_acpi,
                pci_address=pci_addr,
                pci_debug=pcidebug or "Unknown",
                driver=driver,
                active_ports=pci_data.get("ports", []),
            )
        )

    for line in raw_lines:
        m_pci = pci_pattern.search(line)
        if m_pci:
            if current_pci:
                finalize_pci(current_pci)
            current_pci = {
                "name": m_pci.group(1).strip(),
                "props": {},
                "driver": None,
                "ports": [],
                "is_usb_host": False,
            }
            continue
        if not current_pci:
            continue
        if not current_pci["driver"]:
            m_drv = driver_pattern.search(line)
            if m_drv:
                drv_name = m_drv.group(2).strip()
                if not any(x in drv_name for x in non_controllers):
                    current_pci["driver"] = drv_name
                    current_pci["is_usb_host"] = True
                continue
        m_port = port_pattern.search(line)
        if m_port:
            current_pci["ports"].append(m_port.group(1).strip())
            continue
        m_prop = prop_pattern.match(line)
        if m_prop:
            key, val = m_prop.group(1), m_prop.group(2).strip()
            if not current_pci["driver"] or key in ("acpi-path", "pcidebug", "class-code"):
                if key not in current_pci["props"]:
                    current_pci["props"][key] = val
                if key == "class-code" and re.search(r"[0-9a-f]{2}030c", val.lower()):
                    current_pci["is_usb_host"] = True

    if current_pci:
        finalize_pci(current_pci)
    return controllers


def live_controllers_from_hardware_report(hardware_report: Optional[dict]) -> List[LiveController]:
    """
    Cross-platform active controller detection from OpCore-Simplify's Report.json.
    Allows Windows and Linux users to isolate real physical USB controllers from ghost ACPI hubs!
    """
    if not isinstance(hardware_report, dict):
        return []
    usb_ctrls = hardware_report.get("USB Controllers", {})
    if not isinstance(usb_ctrls, dict):
        return []
    result: List[LiveController] = []
    for ctrl_name, props in usb_ctrls.items():
        if not isinstance(props, dict):
            continue
        acpi_path = props.get("ACPI Path", "") or ""
        pci_path = props.get("PCI Path", "") or ""
        pci_addr = parse_pci_path_address(pci_path)
        leaf = normalize_path_tokens(acpi_path)[-1] if acpi_path else ctrl_name[:8]
        result.append(
            LiveController(
                name=leaf,
                acpi_path=acpi_path,
                pci_address=pci_addr,
                pci_debug=pci_path or props.get("Device ID", "Hardware Report"),
                driver=f"Report.json ({ctrl_name})",
                active_ports=[],
            )
        )
    return result


def _extract_vid_pid(instance_id: str) -> str:
    m = re.search(r"VID_([0-9A-Fa-f]{4}).*?PID_([0-9A-Fa-f]{4})", instance_id or "", re.I)
    if m:
        return f"{m.group(1).upper()}:{m.group(2).upper()}"
    m_bt = re.search(r"([0-9A-Fa-f]{4})[:&]([0-9A-Fa-f]{4})", instance_id or "")
    if m_bt:
        return f"{m_bt.group(1).upper()}:{m_bt.group(2).upper()}"
    return ""


def _scan_windows_usb_devices() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Enumerate active present USB controllers and connected USB devices on Windows via PowerShell."""
    if os.name != "nt":
        return [], []

    ps_script = r"""
$ErrorActionPreference = 'SilentlyContinue'
$usbRaw = @(Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\*' -and $_.InstanceId -notlike '*&MI_*' })
$usbIds = @($usbRaw | ForEach-Object { $_.InstanceId })
$usbPropMap = @{}
if ($usbIds.Count -gt 0) {
  foreach ($prop in (Get-PnpDeviceProperty -InstanceId $usbIds -KeyName 'DEVPKEY_Device_LocationInfo','DEVPKEY_Device_BusReportedDeviceDesc','DEVPKEY_Device_Parent')) {
    if (-not $usbPropMap.ContainsKey($prop.InstanceId)) { $usbPropMap[$prop.InstanceId] = @{} }
    $usbPropMap[$prop.InstanceId][$prop.KeyName] = $prop.Data
  }
}
$usbDevs = @($usbRaw | ForEach-Object {
  $id = $_.InstanceId
  $pm = $usbPropMap[$id]
  [PSCustomObject]@{
    Name = $_.FriendlyName
    BusDesc = if ($pm) { $pm['DEVPKEY_Device_BusReportedDeviceDesc'] } else { $null }
    InstanceId = $id
    Class = $_.Class
    Status = [string]$_.Status
    Location = if ($pm) { $pm['DEVPKEY_Device_LocationInfo'] } else { $null }
    Parent = if ($pm) { $pm['DEVPKEY_Device_Parent'] } else { $null }
  }
})
$ctrlRaw = @(Get-PnpDevice -PresentOnly -Class USB | Where-Object { $_.InstanceId -like 'PCI\*' -or $_.InstanceId -like 'ACPI\*' })
$ctrlIds = @($ctrlRaw | ForEach-Object { $_.InstanceId })
$ctrlBiosMap = @{}
if ($ctrlIds.Count -gt 0) {
  foreach ($prop in (Get-PnpDeviceProperty -InstanceId $ctrlIds -KeyName 'DEVPKEY_Device_BiosDeviceName')) {
    $ctrlBiosMap[$prop.InstanceId] = $prop.Data
  }
}
$ctrls = @($ctrlRaw | ForEach-Object {
  $id = $_.InstanceId
  [PSCustomObject]@{
    Name = $_.FriendlyName
    InstanceId = $id
    Status = [string]$_.Status
    Bios = $ctrlBiosMap[$id]
  }
})
[PSCustomObject]@{ Controllers = $ctrls; Devices = $usbDevs } | ConvertTo-Json -Depth 4 -Compress
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return [], []
        payload = json.loads(proc.stdout.strip())
    except Exception:
        return [], []

    raw_ctrls = payload.get("Controllers") or []
    if isinstance(raw_ctrls, dict):
        raw_ctrls = [raw_ctrls]
    raw_devs = payload.get("Devices") or []
    if isinstance(raw_devs, dict):
        raw_devs = [raw_devs]

    ctrl_bios_by_id: Dict[str, str] = {}
    ctrls: List[Dict[str, Any]] = []
    for c in raw_ctrls:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("InstanceId") or "")
        bios = str(c.get("Bios") or "")
        if cid and bios:
            ctrl_bios_by_id[cid.upper()] = bios
        ctrls.append({
            "name": str(c.get("Name") or cid or "USB Controller"),
            "acpi_path": bios,
            "pci_address": cid,
            "driver": "Windows PnP",
            "active_ports": [],
            "source": "Windows PnP",
        })

    dev_by_id: Dict[str, Dict[str, Any]] = {}
    for d in raw_devs:
        if isinstance(d, dict) and d.get("InstanceId"):
            dev_by_id[str(d["InstanceId"]).upper()] = d

    def resolve_root_location(d: Dict[str, Any]) -> Tuple[Optional[int], str, str, str]:
        """Walk parent chain up to USB\\ROOT_HUB* so external hubs map to exact motherboard _ADR port."""
        cur = d
        visited: Set[str] = set()
        via_hub = ""
        while cur:
            cid = str(cur.get("InstanceId") or "").upper()
            if cid in visited:
                break
            visited.add(cid)
            parent_id = str(cur.get("Parent") or "").upper()
            if parent_id.startswith("USB\\ROOT_HUB"):
                root_hub = dev_by_id.get(parent_id, {})
                ctrl_id = str(root_hub.get("Parent") or "")
                ctrl_acpi = ctrl_bios_by_id.get(ctrl_id.upper(), "")
                loc_str = str(cur.get("Location") or "")
                m_p = re.search(r"Port_#(\d+)\.Hub_#(\d+)", loc_str, re.I)
                root_port = int(m_p.group(1)) if m_p else None
                return root_port, ctrl_acpi, ctrl_id, via_hub
            if parent_id in dev_by_id:
                parent_dev = dev_by_id[parent_id]
                if not via_hub:
                    via_hub = str(parent_dev.get("BusDesc") or parent_dev.get("Name") or "")
                cur = parent_dev
            else:
                break
        loc_str = str(d.get("Location") or "")
        m_p = re.search(r"Port_#(\d+)\.Hub_#(\d+)", loc_str, re.I)
        fallback_port = int(m_p.group(1)) if m_p else None
        return fallback_port, "", str(d.get("Parent") or ""), via_hub

    devices: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    for d in raw_devs:
        if not isinstance(d, dict):
            continue
        inst_id = str(d.get("InstanceId") or "")
        if not inst_id or inst_id in seen_ids:
            continue
        # Skip multi-interface child duplicates (&MI_01, &MI_02...)
        if re.search(r"&MI_\d+", inst_id, re.I):
            continue
        seen_ids.add(inst_id)

        name = str(d.get("BusDesc") or d.get("Name") or inst_id)
        upper_id = inst_id.upper()
        is_root = upper_id.startswith("USB\\ROOT_HUB")
        is_hub = is_root or bool(re.search(r"\bHUB\b", name, re.I))
        if is_root:
            continue

        loc = str(d.get("Location") or "")
        root_port, ctrl_acpi, ctrl_id, via_hub = resolve_root_location(d)
        m_port = re.search(r"Port_#(\d+)\.Hub_#(\d+)", loc, re.I)
        if root_port is not None and via_hub:
            port_hint = f"Root Port #{root_port} (via {via_hub})"
        elif m_port:
            port_hint = f"Port #{int(m_port.group(1))} (Hub #{int(m_port.group(2))})"
        else:
            port_hint = loc or "-"
        dev_class = str(d.get("Class") or "")
        is_bt = "BLUETOOTH" in (name + " " + dev_class).upper()

        devices.append({
            "name": name,
            "vid_pid": _extract_vid_pid(inst_id) or "-",
            "port_hint": port_hint,
            "root_port": root_port,
            "ctrl_acpi_path": ctrl_acpi,
            "ctrl_id": ctrl_id,
            "via_hub": via_hub,
            "location": loc,
            "parent": ctrl_acpi or str(d.get("Parent") or ""),
            "is_hub": is_hub,
            "is_bluetooth": is_bt,
            "source": "Windows PnP",
        })

    return ctrls, devices


def _scan_macos_usb_devices() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Enumerate active USB controllers & attached IOUSBHostDevice entries on macOS via ioreg."""
    if sys.platform != "darwin":
        return [], []

    ctrls = [
        {
            "name": lc.name,
            "acpi_path": lc.acpi_path,
            "pci_address": lc.pci_debug,
            "driver": lc.driver,
            "active_ports": list(lc.active_ports),
            "source": "macOS IORegistry",
        }
        for lc in get_live_xhci_controllers()
    ]

    devices: List[Dict[str, Any]] = []
    try:
        res = subprocess.run(
            ["/usr/sbin/ioreg", "-p", "IOUSB", "-l", "-w", "0"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
        )
        if res.returncode == 0 and res.stdout:
            current: Optional[Dict[str, Any]] = None
            dev_re = re.compile(r"\+-o\s+([^<]+?)\s*<class\s+(?:IOUSBHostDevice|AppleUSBHostDevice|IOUSBDevice),", re.I)
            prop_re = re.compile(r'^[|\s]*"([^"]+)"\s*=\s*(.*)$')

            def flush_dev(item: Optional[Dict[str, Any]]) -> None:
                if not item:
                    return
                props = item["props"]
                name = props.get("USB Product Name", "").strip('"') or item["raw_name"].split("@")[0].strip()
                if "Root Hub Simulation" in name or "XHCI Root Hub" in name:
                    return
                vid = props.get("idVendor", "")
                pid = props.get("idProduct", "")
                try:
                    vid_pid = f"{int(vid, 0):04X}:{int(pid, 0):04X}" if vid and pid else "-"
                except ValueError:
                    vid_pid = "-"
                port_num = props.get("PortNum", "")
                try:
                    root_port = int(port_num, 0) if port_num else None
                except ValueError:
                    root_port = None
                speed = props.get("Device Speed", "")
                speed_map = {"0": "USB 1.0", "1": "USB 1.1", "2": "USB 2.0", "3": "USB 3.0", "4": "USB 3.1+"}
                spd_txt = speed_map.get(speed, "")
                port_hint = f"Port #{port_num}" if port_num else "-"
                if spd_txt:
                    port_hint = f"{port_hint} ({spd_txt})"
                devices.append({
                    "name": name,
                    "vid_pid": vid_pid,
                    "port_hint": port_hint,
                    "root_port": root_port,
                    "ctrl_acpi_path": "",
                    "via_hub": "",
                    "location": props.get("locationID", ""),
                    "parent": props.get("USB Address", ""),
                    "is_hub": "HUB" in name.upper(),
                    "is_bluetooth": "BLUETOOTH" in name.upper(),
                    "source": "macOS IORegistry",
                })

            for line in res.stdout.splitlines():
                m_dev = dev_re.search(line)
                if m_dev:
                    flush_dev(current)
                    current = {"raw_name": m_dev.group(1).strip(), "props": {}}
                    continue
                if current:
                    m_p = prop_re.match(line)
                    if m_p:
                        k, v = m_p.group(1), m_p.group(2).strip()
                        if k not in current["props"]:
                            current["props"][k] = v
            flush_dev(current)
    except Exception:
        pass

    return ctrls, devices


def scan_live_usb_devices(
    hardware_report: Optional[dict] = None,
    live_os: bool = True,
) -> Dict[str, Any]:
    """
    Gather active USB controllers and connected/known USB devices from:
      - macOS IORegistry (darwin, when live_os=True)
      - Windows PnP PowerShell (nt, when live_os=True)
      - OpCore-Simplify Hardware Report (Report.json) offline hints
    """
    controllers: List[Dict[str, Any]] = []
    devices: List[Dict[str, Any]] = []
    sources_used: List[str] = []

    if live_os:
        if sys.platform == "darwin":
            mac_ctrls, mac_devs = _scan_macos_usb_devices()
            controllers.extend(mac_ctrls)
            devices.extend(mac_devs)
            if mac_ctrls or mac_devs:
                sources_used.append("macOS IORegistry")
        elif os.name == "nt":
            win_ctrls, win_devs = _scan_windows_usb_devices()
            controllers.extend(win_ctrls)
            devices.extend(win_devs)
            if win_ctrls or win_devs:
                sources_used.append("Windows PnP")

    if isinstance(hardware_report, dict):
        rep_ctrls = live_controllers_from_hardware_report(hardware_report)
        existing_paths = {c.get("acpi_path") for c in controllers if c.get("acpi_path")}
        for lc in rep_ctrls:
            if lc.acpi_path and lc.acpi_path in existing_paths:
                continue
            controllers.append({
                "name": lc.name,
                "acpi_path": lc.acpi_path,
                "pci_address": lc.pci_debug,
                "driver": lc.driver,
                "active_ports": list(lc.active_ports),
                "source": "Report.json",
            })
        if rep_ctrls and "Report.json" not in sources_used:
            sources_used.append("Report.json")

        bt_map = hardware_report.get("Bluetooth") or {}
        if isinstance(bt_map, dict):
            existing_bt = {d.get("vid_pid") for d in devices if d.get("vid_pid") and d.get("vid_pid") != "-"}
            for bt_name, props in bt_map.items():
                if not isinstance(props, dict):
                    continue
                if str(props.get("Bus Type", "")).upper() not in ("USB", ""):
                    continue
                vid_pid = _extract_vid_pid(str(props.get("Device ID", ""))) or "-"
                if vid_pid != "-" and vid_pid in existing_bt:
                    continue
                devices.append({
                    "name": f"{bt_name} (Internal Bluetooth)",
                    "vid_pid": vid_pid,
                    "port_hint": "Internal -> 0xFF",
                    "location": "Report.json Bluetooth",
                    "parent": "USB (Internal Header)",
                    "is_hub": False,
                    "is_bluetooth": True,
                    "source": "Report.json",
                })

    return {
        "platform": sys.platform,
        "live_os_scanned": bool(live_os),
        "sources": sources_used,
        "scanned_at": time.strftime("%H:%M:%S"),
        "controllers": controllers,
        "devices": devices,
    }


def _match_acpi_controller_tokens(c_path: str, target_acpi_path: str) -> bool:
    c_tokens = normalize_path_tokens(c_path)
    t_tokens = normalize_path_tokens(target_acpi_path)
    if not c_tokens or not t_tokens:
        return False
    if c_tokens == t_tokens:
        return True
    if len(c_tokens) == len(t_tokens) and len(c_tokens) >= 2 and c_tokens[:-1] == t_tokens[:-1]:
        cl, tl = c_tokens[-1], t_tokens[-1]
        if cl == tl or RENAMES.get(cl) == tl or RENAMES.get(tl) == cl:
            return True
    if len(c_tokens) >= 3 and len(t_tokens) >= 3 and c_tokens[:3] == t_tokens[:3]:
        cl, tl = c_tokens[-1], t_tokens[-1]
        if cl == tl or RENAMES.get(cl) == tl or RENAMES.get(tl) == cl or "XHC" in cl:
            return True
    return False


def apply_live_usb_to_controllers(
    controllers: List[dict],
    live_usb: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Apply scanned live USB controllers & connected devices directly onto XHUB controller ports:
      - Marks matching ACPI controllers ACTIVE (`is_live = True`).
      - Maps connected USB devices by root `_ADR` (or active IOReg port name) onto ports:
        enables `keep = True`, sets `live_active = True`, fills Label/Comment when auto-managed/empty,
        and automatically sets Bluetooth ports to `internal` (`0xFF`).
    """
    summary: Dict[str, Any] = {"controllers_matched": 0, "ports_applied": 0, "bt_ports": []}
    if not controllers or not isinstance(live_usb, dict):
        return summary

    live_ctrls = live_usb.get("controllers") or []
    live_devs = live_usb.get("devices") or []

    # Build LiveController wrappers for controller liveness correlation
    matched_ctrl_indices: Set[int] = set()
    for idx, c in enumerate(controllers):
        for p in c.get("ports", []):
            p["live_active"] = False
            p["live_devices"] = []

        matched_lc = None
        for lc in live_ctrls:
            if lc.get("acpi_path") and _match_acpi_controller_tokens(c.get("path", ""), lc["acpi_path"]):
                matched_lc = lc
                break
        if matched_lc is None and len(live_ctrls) == 1 and len(controllers) == 1:
            matched_lc = live_ctrls[0]

        if matched_lc is not None:
            c["is_live"] = True
            c["live_info"] = (
                f"ACTIVE ({matched_lc.get('name') or matched_lc.get('acpi_path')}, "
                f"{matched_lc.get('source', 'Live USB')})"
            )
            matched_ctrl_indices.add(idx)

            active_port_names = set(matched_lc.get("active_ports") or [])
            if active_port_names:
                for p in c.get("ports", []):
                    if p.get("name") in active_port_names and p.get("adr") is not None and not p["name"].upper().startswith("USR"):
                        p["keep"] = True
                        p["live_active"] = True
                        if not p.get("label"):
                            p["label"] = "detected in IORegistry"
                            p["label_auto"] = True
                        summary["ports_applied"] += 1

    # Single-live-controller fallback when devices have no controller ACPI path (e.g. macOS IORegistry)
    live_indices = [i for i, c in enumerate(controllers) if c.get("is_live")]
    default_ctrl_idx = live_indices[0] if len(live_indices) == 1 else (0 if len(controllers) == 1 else None)

    for idx, c in enumerate(controllers):
        # Collect devices belonging to this controller keyed by integer root_port
        by_root_port: Dict[int, List[Dict[str, Any]]] = {}
        for dev in live_devs:
            if not isinstance(dev, dict):
                continue
            rp = dev.get("root_port")
            if rp is None:
                continue
            dev_ctrl = dev.get("ctrl_acpi_path") or ""
            belongs = False
            if dev_ctrl:
                belongs = _match_acpi_controller_tokens(c.get("path", ""), dev_ctrl)
            elif default_ctrl_idx == idx:
                belongs = True
            if belongs:
                by_root_port.setdefault(int(rp), []).append(dev)

        for p in c.get("ports", []):
            p_adr = to_int(p.get("adr")) if p.get("adr") is not None else None
            if p_adr is None or p["name"].upper().startswith("USR"):
                continue
            devs_on_port = by_root_port.get(p_adr)
            if not devs_on_port:
                continue

            # Format concise label: prefer leaf device names, include hub if devices are behind it
            hubs = [d["name"] for d in devs_on_port if d.get("is_hub")]
            leaves = [d["name"] for d in devs_on_port if not d.get("is_hub")]
            if hubs and leaves:
                shown_leaves = ", ".join(leaves[:2]) + (f" +{len(leaves) - 2}" if len(leaves) > 2 else "")
                label_text = f"{hubs[0]} ({shown_leaves})"
            elif leaves:
                label_text = ", ".join(leaves[:2]) + (f" +{len(leaves) - 2}" if len(leaves) > 2 else "")
            else:
                label_text = hubs[0]

            p["keep"] = True
            p["live_active"] = True
            p["live_devices"] = [
                {"name": d.get("name", ""), "vid_pid": d.get("vid_pid", "-")}
                for d in devs_on_port
            ]
            if not p.get("label") or p.get("label") == "detected in IORegistry" or p.get("label_auto"):
                p["label"] = sanitize_comment(label_text)
                p["label_auto"] = True

            if any(d.get("is_bluetooth") for d in devs_on_port):
                p["type"] = "internal"
                if not c.get("bt_hint"):
                    c["bt_hint"] = p["name"]
                summary["bt_ports"].append(f"{c.get('path', '')}.{p['name']}")

            if idx not in matched_ctrl_indices:
                c["is_live"] = True
                matched_ctrl_indices.add(idx)
            summary["ports_applied"] += 1

    summary["controllers_matched"] = len(matched_ctrl_indices)
    return summary


def is_controller_live(c: dict, live_controllers: List[LiveController]) -> Tuple[bool, Optional[LiveController]]:
    c_path_tokens = normalize_path_tokens(c["path"])
    c_adr_int = to_int(c["ctrl_adr"]) if c.get("ctrl_adr") is not None else None

    for lc in live_controllers:
        if lc.acpi_path:
            lc_tokens = normalize_path_tokens(lc.acpi_path)
            if c_path_tokens == lc_tokens:
                return True, lc
            if len(c_path_tokens) == len(lc_tokens) and len(c_path_tokens) >= 2:
                if c_path_tokens[:-1] == lc_tokens[:-1]:
                    c_leaf, lc_leaf = c_path_tokens[-1], lc_tokens[-1]
                    if c_leaf == lc_leaf or RENAMES.get(c_leaf) == lc_leaf or RENAMES.get(lc_leaf) == c_leaf:
                        return True, lc
            if len(lc_tokens) >= 3 and len(c_path_tokens) >= 3:
                if c_path_tokens[:3] == lc_tokens[:3]:
                    if len(c_path_tokens) >= len(lc_tokens) and c_path_tokens[:len(lc_tokens)] == lc_tokens:
                        return True, lc
                    c_leaf, lc_leaf = c_path_tokens[-1], lc_tokens[-1]
                    if (
                        c_leaf == lc_leaf
                        or RENAMES.get(c_leaf) == lc_leaf
                        or RENAMES.get(lc_leaf) == c_leaf
                        or "XHC" in c_leaf
                    ):
                        return True, lc

        if c_adr_int is not None and lc.pci_address is not None and c_adr_int != 0:
            if c_adr_int == lc.pci_address:
                c_leaf = c_path_tokens[-1] if c_path_tokens else ""
                lc_name = lc.name.upper()
                if (
                    c_leaf == lc_name
                    or RENAMES.get(c_leaf) == lc_name
                    or RENAMES.get(lc_name) == c_leaf
                    or "XHC" in c_leaf
                    or "EHC" in c_leaf
                ):
                    return True, lc
    return False, None


# ---------------------------------------------------------------------------
# Path & Numeric Helpers
# ---------------------------------------------------------------------------

def parse_num(tok: Any) -> Optional[int]:
    if tok is None:
        return None
    if isinstance(tok, int):
        return tok
    s = str(tok).strip()
    named = {"zero": 0, "one": 1, "ones": 0xFFFFFFFFFFFFFFFF}
    if s.lower() in named:
        return named[s.lower()]
    try:
        return int(s, 0)
    except ValueError:
        return None


def to_int(v: Any) -> int:
    return v if isinstance(v, int) else int(str(v).strip(), 0)


def parse_type(value: Any) -> int:
    if isinstance(value, int):
        v = value
    else:
        s = str(value).strip().lower()
        if s in PORT_TYPES:
            return PORT_TYPES[s]
        if s in TYPE_ALIASES:
            return TYPE_ALIASES[s]
        try:
            v = int(s, 0)
        except ValueError:
            raise ValueError(f"unknown port type '{value}'")
    if not (0 <= v <= 0x0A or v == 0xFF):
        raise ValueError(f"port type 0x{v:02X} is reserved")
    return v


def hx(v: Optional[int]) -> Optional[str]:
    return None if v is None else f"0x{v:02X}"


def hx32(v: Optional[int]) -> Optional[str]:
    return None if v is None else f"0x{v:08X}"


def natural_key(p: Union[Path, str]) -> List[Union[int, str]]:
    name = p.name if isinstance(p, Path) else str(p)
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def norm_seg(seg: str) -> str:
    return (seg.strip() + "____")[:4]


def norm_path(raw: str, base: str = "\\") -> str:
    raw = raw.strip()
    if raw.startswith("\\"):
        base_segs: List[str] = []
        raw = raw[1:]
    else:
        base_segs = [s for s in base.lstrip("\\").split(".") if s]
        while raw.startswith("^"):
            raw = raw[1:]
            if base_segs:
                base_segs.pop()
    segs = base_segs + [norm_seg(s) for s in raw.split(".") if s]
    return "\\" + ".".join(segs)


# ---------------------------------------------------------------------------
# AST & ASL Token Parsing
# ---------------------------------------------------------------------------

_MASK_RE = re.compile(r'"(?:\\.|[^"\\])*"|/\*.*?\*/|//[^\n]*', re.S)
HDR_RE = re.compile(r"^(Device|Scope)\s*\(\s*([^,()\s]+)\s*\)$")
METHOD_RE = re.compile(r"^Method\s*\(\s*([A-Za-z0-9_]{4})\s*[,)]")
CONST_RE = re.compile(r"\bName\s*\(\s*([A-Za-z0-9_]{4})\s*,\s*(0[xX][0-9A-Fa-f]+|\d+|Zero|One)\s*\)")
ADR_RE = re.compile(r"\bName\s*\(\s*_ADR\s*,\s*([^)\s]+)\s*\)")
DBPN_RE = re.compile(r"\bName\s*\(\s*DBPN\s*,\s*([^)\s]+)\s*\)")
EXT_RE = re.compile(r"\bExternal\s*\(\s*([^,()\s]+)\s*,\s*(\w+)")
DSDT_RE = re.compile(r'DefinitionBlock\s*\(\s*"[^"]*"\s*,\s*"DSDT"')


def mask(src: str) -> str:
    def repl(m: re.Match) -> str:
        t = m.group(0)
        if t.startswith('"'):
            return '""'
        return " " if t.startswith("/*") else ""
    return _MASK_RE.sub(repl, src)


@dataclass
class Node:
    header: str
    open: int
    close: int = -1
    parent: Optional[Node] = None
    children: List[Node] = field(default_factory=list)
    kind: str = "other"
    path: str = ""


def parse_tree(src: str) -> Node:
    root = Node(header="", open=-1, close=len(src))
    stack = [root]
    boundary = 0
    for m in re.finditer(r"[{}]", src):
        pos = m.start()
        if m.group() == "{":
            chunk = src[boundary:pos].rstrip()
            header = chunk.rsplit("\n", 1)[-1].strip()
            node = Node(header=header, open=pos, parent=stack[-1])
            stack[-1].children.append(node)
            stack.append(node)
        elif len(stack) > 1:
            stack.pop().close = pos
        boundary = pos + 1
    for n in stack[1:]:
        n.close = len(src)
    return root


def resolve(node: Node, base: str) -> None:
    m = HDR_RE.match(node.header)
    if m:
        node.kind = m.group(1)
        node.path = norm_path(m.group(2), base)
    else:
        node.path = base
    for c in node.children:
        resolve(c, node.path)


def walk(node: Node):
    yield node
    for c in node.children:
        yield from walk(c)


def own_text(node: Node, src: str) -> str:
    parts, pos = [], node.open + 1
    for c in node.children:
        parts.append(src[pos:c.open])
        pos = c.close + 1
    parts.append(src[pos:node.close])
    return "".join(parts)


def text_wo_devices(node: Node, src: str) -> str:
    parts, pos = [], node.open + 1
    for c in node.children:
        parts.append(src[pos:c.open])
        if c.kind not in ("Device", "Scope"):
            parts.append(text_wo_devices(c, src))
        pos = c.close + 1
    parts.append(src[pos:node.close])
    return "".join(parts)


def device_children(node: Node):
    for c in node.children:
        if c.kind == "Device":
            yield c
        elif c.kind == "other":
            yield from device_children(c)


def externals_of(src: str) -> Dict[str, str]:
    return {norm_path(m.group(1), "\\"): m.group(2) for m in EXT_RE.finditer(src)}


# ---------------------------------------------------------------------------
# ASL Expression Evaluator
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"\s*(0[xX][0-9A-Fa-f]+|\d+|[A-Za-z_\\^][\w.\\^]*|[(),+\-*&|^]|<<|>>)")
_NUM_RE = re.compile(r"0[xX][0-9A-Fa-f]+|\d+")
_NAME_RE = re.compile(r"[A-Za-z_\\^][\w.\\^]*")

_OPS: Dict[str, Callable[[int, int], int]] = {
    "Add": lambda a, b: a + b,
    "Subtract": lambda a, b: a - b,
    "Multiply": lambda a, b: a * b,
    "And": lambda a, b: a & b,
    "Or": lambda a, b: a | b,
    "Xor": lambda a, b: a ^ b,
    "ShiftLeft": lambda a, b: (a << (b & 0x3F)) & 0xFFFFFFFFFFFFFFFF,
    "ShiftRight": lambda a, b: (a >> (b & 0x3F)),
}


def tokenize(text: str) -> Optional[List[str]]:
    text, toks, pos = text.strip(), [], 0
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m:
            return None
        toks.append(m.group(1))
        pos = m.end()
    return toks


def return_exprs(body: str) -> List[str]:
    out = []
    for m in re.finditer(r"\bReturn\s*\(", body):
        depth, i = 1, m.end()
        while i < len(body) and depth:
            ch = body[i]
            depth += (ch == "(") - (ch == ")")
            i += 1
        if depth == 0:
            out.append(body[m.end():i - 1])
    return out


def eval_returns(body: str, ctx: Tuple[Dict[str, List[str]], Dict[str, int]], depth: int = 0) -> Optional[Set[int]]:
    exprs = return_exprs(body)
    if not exprs:
        return None
    out = set()
    for e in exprs:
        toks = tokenize(e)
        v = eval_tokens(toks, ctx, depth) if toks else None
        if v is None:
            return None
        out |= v
    return out


def eval_tokens(toks: List[str], ctx: Tuple[Dict[str, List[str]], Dict[str, int]], depth: int = 0) -> Optional[Set[int]]:
    methods, consts = ctx
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else None

    def take():
        pos[0] += 1
        return toks[pos[0] - 1]

    def call(name: str, args: List[Set[int]]) -> Optional[Set[int]]:
        if name in _OPS and len(args) == 2:
            return {_OPS[name](a, b) for a in args[0] for b in args[1]}
        if name == "Not" and len(args) == 1:
            return {~a & 0xFFFFFFFFFFFFFFFF for a in args[0]}
        if args or depth >= 5 or name not in methods:
            return None
        out = set()
        for body in methods[name]:
            v = eval_returns(body, ctx, depth + 1)
            if v is None:
                return None
            out |= v
        return out or None

    def term() -> Optional[Set[int]]:
        t = peek()
        if t is None:
            return None
        take()
        if t == "(":
            v = expr()
            if v is None or peek() != ")":
                return None
            take()
            return v
        if _NUM_RE.fullmatch(t):
            n = parse_num(t)
            return None if n is None else {n}
        if _NAME_RE.fullmatch(t):
            name = t.rsplit(".", 1)[-1].lstrip("\\^")
            if peek() == "(":
                take()
                args = []
                while peek() not in (")", None):
                    a = expr()
                    if a is None:
                        return None
                    args.append(a)
                    if peek() == ",":
                        take()
                if peek() != ")":
                    return None
                take()
                return call(name, args)
            lit = {"Zero": 0, "One": 1}.get(name, consts.get(name))
            return None if lit is None else {lit}
        return None

    def expr() -> Optional[Set[int]]:
        left = term()
        while left is not None and peek() in ("+", "-", "*", "&", "|", "^", "<<", ">>"):
            op = take()
            right = term()
            if right is None:
                return None
            if op == "+":
                left = {a + b for a in left for b in right}
            elif op == "-":
                left = {a - b for a in left for b in right}
            elif op == "*":
                left = {a * b for a in left for b in right}
            elif op == "&":
                left = {a & b for a in left for b in right}
            elif op == "|":
                left = {a | b for a in left for b in right}
            elif op == "^":
                left = {a ^ b for a in left for b in right}
            elif op == "<<":
                left = {(a << (b & 0x3F)) & 0xFFFFFFFFFFFFFFFF for a in left for b in right}
            elif op == ">>":
                left = {a >> (b & 0x3F) for a in left for b in right}
        return left

    result = expr()
    return result if result is not None and pos[0] == len(toks) else None


# ---------------------------------------------------------------------------
# Ports & Hub Extraction
# ---------------------------------------------------------------------------

def upc_info(node: Node, src: str) -> Tuple[bool, Optional[int], Optional[int]]:
    for c in node.children:
        if "_UPC" in c.header:
            body = c.children[0] if c.children else c
            vals = [parse_num(t) for t in src[body.open + 1:body.close].split(",")]
            if len(vals) >= 2 and vals[0] is not None and vals[1] is not None:
                return True, vals[0], vals[1]
            return True, None, None
    return False, None, None


def pld_info(node: Node, src: str) -> Optional[List[str]]:
    for c in node.children:
        if "_PLD" in c.header:
            body = src[c.open + 1:c.close]
            m = re.search(r"Buffer\s*\([^)]*\)\s*\{([^}]*)\}", body, re.S)
            if m:
                lines = [line.strip() for line in m.group(1).strip().splitlines() if line.strip()]
                return lines or None
    return None


def parse_port(node: Node, src: str, ctx=None) -> Optional[dict]:
    m = ADR_RE.search(own_text(node, src))
    adr = parse_num(m.group(1)) if m else None
    note, cands = "", None
    if adr is None and ctx is not None:
        for c in node.children:
            if re.search(r"\bMethod\s*\(\s*_ADR\b", c.header):
                body = src[c.open + 1:c.close]
                vals = eval_returns(body, ctx)
                if vals:
                    if len(vals) == 1:
                        adr = next(iter(vals))
                        note = "_ADR is computed by the table"
                    else:
                        cands = sorted(vals)
                break
    if adr is None and cands is None:
        vals = {parse_num(x.group(1)) for x in ADR_RE.finditer(text_wo_devices(node, src))} - {None}
        if len(vals) == 1:
            adr, note = vals.pop(), "found inside conditional block"
    if adr is None and cands is None:
        return None
    declared, conn, ptype = upc_info(node, src)
    pld_lines = pld_info(node, src)
    return {
        "name": node.path.rpartition(".")[2],
        "adr": adr,
        "conn": conn,
        "type": ptype,
        "dyn": declared and conn is None,
        "adr_note": note,
        "adr_candidates": cands,
        "pld_lines": pld_lines,
    }


def adr_diagnosis(pdefs) -> str:
    devs = [(n, s, l) for n, s, l in pdefs if n.kind == "Device"]
    if not devs:
        return "no Device definition in loaded tables"
    n, s, l = devs[0]
    where = Path(l).name
    for c in n.children:
        if re.search(r"\b(?:Method|Name)\s*\(\s*_ADR\b", c.header):
            return f"{where}: _ADR is computed: " + " ".join(s[c.open + 1:c.close].split())[:90]
    return f"{where}: Device found, but declares no valid _ADR"


def merge_upc(p: dict, entries) -> None:
    if p["conn"] is not None and p.get("pld_lines"):
        return
    for n, s, _ in entries:
        if p["conn"] is None:
            declared, conn, ptype = upc_info(n, s)
            if conn is not None:
                p.update(conn=conn, type=ptype, dyn=False)
            elif declared:
                p["dyn"] = True
        if not p.get("pld_lines"):
            pld = pld_info(n, s)
            if pld:
                p["pld_lines"] = pld


def hub_has_sta(entries) -> bool:
    for h, src, _ in entries:
        if any(re.search(r"\bMethod\s*\(\s*_STA\b", c.header) for c in h.children):
            return True
        if re.search(r"\bName\s*\(\s*_STA\b", own_text(h, src)):
            return True
    return False


def oem_state(p: dict) -> str:
    v = p.get("orig_connectable")
    if v is None:
        return "dyn" if p.get("upc_dynamic") else "?"
    return "on" if to_int(v) else "off"


def oem_on_count(c: dict) -> int:
    return sum(oem_state(p) == "on" for p in c["ports"])


def layout_adr(items: list, p: dict, adr_of: Callable[[dict], Optional[int]]) -> Optional[int]:
    def kind(q):
        mm = re.fullmatch(r"(HS|USR|SS)(\d+)", q["name"].upper())
        return (mm.group(1), int(mm.group(2))) if mm else (None, 0)

    k, n = kind(p)
    if k == "HS":
        return n
    if k is None:
        return None
    hs_vals = [adr_of(q) for q in items if kind(q)[0] == "HS" and adr_of(q) is not None]
    hs_max = max(hs_vals) if hs_vals else max([kind(q)[1] for q in items if kind(q)[0] == "HS"] or [0])
    if k == "USR":
        return hs_max + n
    usr_vals = [adr_of(q) for q in items if kind(q)[0] == "USR" and adr_of(q) is not None]
    usr_end = max(usr_vals) if usr_vals else hs_max + sum(kind(q)[0] == "USR" for q in items)
    return usr_end + n


def infer_adrs(ports: list) -> List[str]:
    def get(q):
        return to_int(q["adr"]) if q.get("adr") else None

    filled = []
    for p in ports:
        if p.get("adr"):
            continue
        val = layout_adr(ports, p, get)
        if val is not None:
            p["adr"] = hx(val)
            p["adr_note"] = "inferred from layout"
            filled.append(p["name"])
    return filled


@dataclass
class Table:
    label: str
    src: str
    nodes: list
    externals: dict
    is_dsdt: bool
    dbpn: Optional[int]

    @property
    def name(self) -> str:
        return Path(self.label).name


def collect_hub(t: Table, n: Node, tables, by_path, preselect: str, ctx) -> dict:
    hub_path = n.path
    ctrl_path, _, seg = hub_path.rpartition(".")
    depth = hub_path.count(".")
    below = hub_path + "."
    entries = by_path[hub_path]

    cond = ""
    anc = n.parent
    while anc is not None:
        if re.match(r"^(If|ElseIf|Else)\b", anc.header):
            cond = " ".join(anc.header.split())[:120]
            break
        anc = anc.parent

    m = ADR_RE.search(own_text(n, t.src))
    hub_adr = (parse_num(m.group(1)) if m else 0) or 0

    ctrl_adr = None
    for h, hsrc, _ in by_path.get(ctrl_path, []):
        if h.kind == "Device":
            mm = ADR_RE.search(own_text(h, hsrc))
            ctrl_adr = parse_num(mm.group(1)) if mm else None
            if ctrl_adr is not None:
                break

    refs = []
    for o in tables:
        if o is t:
            continue
        if (
            ctrl_path in o.externals
            or hub_path in o.externals
            or any(p.startswith(below) for p in o.externals)
            or any(x.kind == "Scope" and (x.path == hub_path or x.path.startswith(below)) for x in o.nodes)
        ):
            refs.append(o)

    names: Dict[str, Set[str]] = {}

    def add(name, tname):
        names.setdefault(name, set()).add(tname)

    for h, _, hlabel in entries:
        for c in device_children(h):
            add(c.path.rpartition(".")[2], Path(hlabel).name)
    for o in refs:
        for p, typ in o.externals.items():
            if p.startswith(below) and p.count(".") == depth + 1 and typ == "DeviceObj":
                add(p.rpartition(".")[2], o.name)
        for x in o.nodes:
            if x.kind == "Scope" and x.path.startswith(below) and x.path.count(".") == depth + 1:
                add(x.path.rpartition(".")[2], o.name)

    ports = []
    for name in names:
        pdefs = by_path.get(f"{hub_path}.{name}", [])
        port = None
        for pn, psrc, plabel in pdefs:
            if pn.kind == "Device":
                port = parse_port(pn, psrc, ctx)
                if port:
                    port["table"] = Path(plabel).name
                    break
        if port is None:
            port = {
                "name": name, "adr": None, "conn": None, "type": None, "dyn": False,
                "adr_note": adr_diagnosis(pdefs), "adr_candidates": None,
                "table": sorted(names[name])[0], "pld_lines": None,
            }
        merge_upc(port, pdefs)
        ports.append(port)

    for p in ports:
        cands = p.get("adr_candidates")
        if p["adr"] is None and cands:
            want = layout_adr(ports, p, lambda q: q["adr"])
            if want in cands:
                p["adr"] = want
                p["adr_note"] = f"inferred: {hx(want)} matches layout"
            else:
                p["adr_note"] = f"runtime candidate: {', '.join(hx(x) for x in cands)}"
    ports.sort(key=lambda p: (p["adr"] is None, p["adr"] or 0, p["name"]))

    plist = []
    for p in ports:
        name, conn, ot = p["name"], p["conn"], p["type"]
        if ot is not None and (ot <= 0x0A or ot == 0xFF):
            tv = ot
        else:
            tv = 0x03 if name.upper().startswith("SS") else 0x00
        if p["adr"] is None or name.upper().startswith("USR"):
            keep = False
        elif preselect == "all":
            keep = True
        elif preselect == "none":
            keep = False
        else:
            keep = bool(conn)
        plist.append({
            "name": name,
            "adr": hx(p["adr"]),
            "keep": keep,
            "type": TYPE_NAMES.get(tv, tv),
            "label": "",
            "orig_connectable": hx(conn),
            "orig_type": hx(ot),
            "upc_dynamic": bool(p.get("dyn")),
            "adr_note": p.get("adr_note", ""),
            "table": p["table"],
            "pld_lines": p.get("pld_lines"),
        })
    return {
        "path": ctrl_path,
        "hub": seg,
        "new_hub": HUBS[seg],
        "rename": RENAMES.get(ctrl_path.rpartition(".")[2]),
        "in_dsdt": t.is_dsdt,
        "conditional": bool(cond),
        "condition": cond,
        "hub_adr": hx(hub_adr),
        "ctrl_adr": hx32(ctrl_adr),
        "hub_has_sta": hub_has_sta(entries),
        "source": t.label,
        "referenced_by": sorted(o.name for o in refs),
        "tables": sorted({t.name} | {o.name for o in refs}),
        "ports": plist,
    }


def correlate_controllers(controllers: List[dict], hardware_report: Optional[dict] = None) -> List[dict]:
    """Correlate scanned ACPI hubs against live macOS IORegistry or Report.json USB Controllers."""
    live_controllers = get_live_xhci_controllers()
    source_tag = "IORegistry"
    if not live_controllers and hardware_report:
        live_controllers = live_controllers_from_hardware_report(hardware_report)
        source_tag = "Hardware Report"

    for c in controllers:
        is_live, live_obj = is_controller_live(c, live_controllers)
        c["is_live"] = is_live
        if is_live and live_obj:
            c["live_info"] = f"ACTIVE ({live_obj.pci_debug}, {source_tag}: {live_obj.driver})"
            if live_obj.active_ports:
                for p in c["ports"]:
                    if p["name"] in live_obj.active_ports and not p["label"]:
                        p["label"] = "detected in IORegistry"
        else:
            c["live_info"] = (
                "DORMANT ACPI HUB (Unused/Ghost)"
                if live_controllers
                else "OFFLINE ACPI HUB (No live OS/Report correlation)"
            )
    return controllers


def scan_sources(
    sources: List[Tuple[str, str]],
    preselect: str = "connectable",
    hardware_report: Optional[dict] = None,
) -> List[dict]:
    tables, by_path = [], {}
    methods, consts = {}, {}
    for label, text in sources:
        src = mask(text)
        root = parse_tree(src)
        resolve(root, "\\")
        nodes = list(walk(root))
        dm = DBPN_RE.search(text)
        tables.append(
            Table(label, src, nodes, externals_of(src), bool(DSDT_RE.search(text)), parse_num(dm.group(1)) if dm else None)
        )
        for n in nodes:
            if n.kind in ("Device", "Scope"):
                by_path.setdefault(n.path, []).append((n, src, label))
            mm = METHOD_RE.match(n.header)
            if mm:
                methods.setdefault(mm.group(1), []).append(src[n.open + 1:n.close])
        for cm in CONST_RE.finditer(src):
            val = parse_num(cm.group(2))
            if val is not None:
                consts.setdefault(cm.group(1), val)
    ctx = (methods, consts)

    hub_tables = [t for t in tables if t.is_dsdt] + [t for t in tables if not t.is_dsdt]
    found = {}
    for t in hub_tables:
        for n in t.nodes:
            if n.kind != "Device":
                continue
            ctrl_path, _, seg = n.path.rpartition(".")
            if seg in HUBS and ctrl_path and n.path not in found:
                found[n.path] = collect_hub(t, n, tables, by_path, preselect, ctx)

    result = sorted(found.values(), key=lambda c: (-oem_on_count(c), -len(c["ports"]), c["path"]))
    correlate_controllers(result, hardware_report=hardware_report)
    # Prioritize live/active controllers first, then highest port count (e.g. main chipset XHCI over 4-port TBDU)
    result.sort(key=lambda c: (not c.get("is_live", False), -oem_on_count(c), -len(c["ports"]), c["path"]))

    # Auto-infer missing _ADR on computed ports (e.g. Intel SSPA()/USRA() methods) so SS01-SS10 are ready immediately
    for c in result:
        infer_adrs(c["ports"])

    bt = next((t.dbpn for t in tables if t.dbpn), None)
    if bt:
        bt_name = f"HS{bt:02d}"
        for c in result:
            if any(p["name"] == bt_name for p in c["ports"]):
                c["bt_hint"] = bt_name
    return result


# ---------------------------------------------------------------------------
# Cross-Platform iasl Toolchain (Shares OpCore-Simplify's Scripts/iasl)
# ---------------------------------------------------------------------------

def app_root() -> Path:
    return Path(__file__).resolve().parent.parent


def tools_dir() -> Path:
    return app_root() / "tools"


def results_dir() -> Path:
    p = app_root() / "Results"
    p.mkdir(parents=True, exist_ok=True)
    return p


def find_iasl(explicit: Optional[str] = None) -> Optional[str]:
    exe = "iasl.exe" if os.name == "nt" else "iasl"
    cands: List[Optional[str]] = [explicit] if explicit else []
    cands.extend([
        str(app_root() / "Scripts" / exe),
        str(tools_dir() / exe),
        str(tools_dir() / "iasl"),
    ])
    for name in ("iasl", "iasl.exe", "iasl-stable", "iasl-dev"):
        cands.append(shutil.which(name))
    if sys.platform == "darwin":
        cands.extend([
            f"/Applications/MaciASL.app/Contents/MacOS/{n}"
            for n in ("iasl62", "iasl-stable", "iasl-dev", "iasl")
        ])
        cands.extend(["/opt/homebrew/bin/iasl", "/usr/local/bin/iasl"])

    for c in cands:
        if c and Path(c).is_file():
            try:
                r = subprocess.run([c, "-v"], capture_output=True, text=True, timeout=5)
                if "version" in (r.stdout + r.stderr).lower() or "asl" in (r.stdout + r.stderr).lower():
                    return str(c)
            except Exception:
                pass
    return None


def download_iasl_cross_platform() -> Optional[str]:
    """Use OpCore-Simplify's cross-platform DSDT.check_iasl() when available, with macOS fallback."""
    try:
        from Scripts import dsdt
        d = dsdt.DSDT()
        if d.iasl and Path(d.iasl).is_file():
            return str(d.iasl)
    except Exception:
        pass

    if sys.platform == "darwin":
        dest = tools_dir() / "iasl"
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            req = urllib.request.Request(IASL_URL_MACOS, headers={"User-Agent": "Mozilla/5.0 (Macintosh)"})
            with urllib.request.urlopen(req, timeout=30) as resp, open(dest, "wb") as f:
                shutil.copyfileobj(resp, f)
            dest.chmod(dest.stat().st_mode | 0o111)
            if find_iasl(str(dest)):
                return str(dest)
        except Exception:
            pass
    return None


class Iasl:
    def __init__(self, explicit: Optional[str] = None, auto_download: bool = True):
        self.explicit = explicit
        self.auto = auto_download
        self._path: Optional[str] = None

    def get(self) -> Optional[str]:
        if not self._path:
            self._path = find_iasl(self.explicit)
        if not self._path and self.auto:
            self._path = download_iasl_cross_platform()
        return self._path


# ---------------------------------------------------------------------------
# Loading ACPI Tables
# ---------------------------------------------------------------------------

def check_path(raw: str) -> Optional[Path]:
    test = raw.strip()
    if not test:
        return None
    if (test.startswith('"') and test.endswith('"')) or (test.startswith("'") and test.endswith("'")):
        test = test[1:-1]
    if os.name != "nt":
        test = test.replace("\\ ", " ").replace("\\(", "(").replace("\\)", ")")
    if test.startswith("~"):
        test = os.path.expanduser(test)
    p = Path(test).resolve()
    return p if p.exists() else None


def parse_dropped(raw: str) -> List[Path]:
    p = check_path(raw)
    if p:
        return [p]
    try:
        tokens = shlex.split(raw, posix=(os.name != "nt"))
    except ValueError:
        return []
    found = [check_path(t) for t in tokens]
    return [x for x in found if x is not None] if tokens and all(found) else []


def table_signature(path: Path) -> Optional[str]:
    try:
        if path.stat().st_size < 36:
            return None
        with path.open("rb") as f:
            hdr = f.read(36)
        return hdr[:4].decode("ascii", errors="replace") if re.fullmatch(rb"[A-Z0-9]{4}", hdr[:4]) else None
    except OSError:
        return None


def gather_tables(path: Path) -> Tuple[List[Path], List[Path]]:
    dsls, tables = [], []
    if path.is_dir():
        for f in sorted(path.iterdir(), key=natural_key):
            if f.is_file():
                if f.suffix.lower() == ".dsl":
                    dsls.append(f)
                elif table_signature(f) in ("DSDT", "SSDT"):
                    tables.append(f)
        if not dsls and not tables:
            for sub in ("ACPI", "OC/ACPI", "EFI/OC/ACPI"):
                sub_dir = path / sub
                if sub_dir.is_dir():
                    return gather_tables(sub_dir)
    elif path.is_file():
        if path.suffix.lower() == ".dsl":
            dsls.append(path)
        elif table_signature(path) in ("DSDT", "SSDT"):
            tables.append(path)
    return dsls, tables


def decompile_amls(tables: List[Path], iasl: str, workdir: Path):
    copies = []
    for a in sorted(tables, key=lambda t: (0 if table_signature(t) == "DSDT" else 1, natural_key(t))):
        c = workdir / a.name
        shutil.copy2(a, c)
        copies.append(c)

    def present(c):
        want = c.with_suffix(".dsl").name.lower()
        for f in workdir.iterdir():
            if f.name.lower() == want and f.stat().st_size > 0:
                return f
        return None

    subprocess.run([iasl, "-da", "-dl", *[c.name for c in copies]], cwd=str(workdir), capture_output=True)
    for c in [x for x in copies if not present(x)]:
        subprocess.run([iasl, "-dl", c.name], cwd=str(workdir), capture_output=True)

    out_files = [f for f in (present(c) for c in copies) if f]
    failed = [c.name for c in copies if not present(c)]
    return out_files, failed


def load_acpi(paths: List[Path], iasl: Iasl) -> Tuple[List[Tuple[str, str]], List[str]]:
    dsls, tables = [], []
    for p in paths:
        d, t = gather_tables(p)
        dsls += d
        tables += t
    if not dsls and not tables:
        raise UserError("No DSDT/SSDT tables found in specified path.")

    have = {f.stem.lower() for f in dsls}
    tables = [t for t in tables if t.stem.lower() not in have]
    failed_list: List[str] = []
    if tables:
        iasl_path = iasl.get()
        if not iasl_path:
            raise UserError("Decompilation required, but no functional iasl compiler found.")
        keep_dir = results_dir() / "decompiled"
        keep_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="xhub_") as tmp:
            converted, failed_list = decompile_amls(tables, iasl_path, Path(tmp))
            for f in converted:
                dest = keep_dir / f.name
                shutil.copy2(f, dest)
                dsls.append(dest)

    dsls.sort(key=lambda f: (0 if f.stem.upper().startswith("DSDT") else 1, natural_key(f)))
    return [(str(f), f.read_text(encoding="utf-8", errors="replace")) for f in dsls], failed_list


# ---------------------------------------------------------------------------
# SSDT-XHUB Generation & OpenCore Installation
# ---------------------------------------------------------------------------

def prepare(cfg: dict, emit_disabled: bool = False):
    errors, warnings, out = [], [], []
    for c in cfg.get("controllers", []):
        path = norm_path(c["path"], "\\")
        hub = c["hub"].upper()
        new_hub = c.get("new_hub") or HUBS.get(hub, "XHUB")

        parsed = []
        for p in c.get("ports", []):
            if p.get("adr") in (None, ""):
                if p.get("keep"):
                    errors.append(f"{path}.{p.get('name')}: Missing _ADR.")
                continue
            parsed.append({
                "name": sanitize_asl_name(p.get("name", "PRT_")),
                "adr": to_int(p["adr"]),
                "type": parse_type(p.get("type", "typea")),
                "keep": bool(p.get("keep")),
                "label": sanitize_comment(p.get("label", "")),
                "pld_lines": p.get("pld_lines"),
            })

        kept = [p for p in parsed if p["keep"]]
        if not kept:
            continue
        if len(kept) > MAX_PORTS:
            errors.append(f"{path}: {len(kept)} ports selected (macOS limit is {MAX_PORTS})")

        parent, _, old_name = path.rpartition(".")
        new_name = str(c.get("rename") or "").upper()
        new_path = f"{parent}.{new_name}" if new_name else path

        emitted = kept + ([p for p in parsed if not p["keep"]] if emit_disabled else [])
        out.append({
            "path": new_path,
            "hub": hub,
            "new_hub": new_hub,
            "rename": (old_name, new_name) if new_name else None,
            "conditional": bool(c.get("conditional")),
            "hub_adr": to_int(c.get("hub_adr", 0)),
            "ports": [{**p, "connectable": 0xFF if p["keep"] else 0x00} for p in emitted],
            "kept": len(kept),
        })
    return out, errors, warnings


def render_port(p: dict) -> List[str]:
    clean_label = sanitize_comment(p.get("label", ""))
    label = f"  // {clean_label}" if clean_label else ""
    pld_lines = p.get("pld_lines") or DEFAULT_PLD_BUFFER
    lines = [
        f"        Device ({p['name']})",
        "        {",
        f"            Name (_ADR, 0x{p['adr']:02X}){label}",
        "            Method (_UPC, 0, NotSerialized)",
        "            {",
        "                Return (Package (0x04)",
        "                {",
        f"                    0x{p['connectable']:02X},",
        f"                    0x{p['type']:02X},",
        "                    Zero,",
        "                    Zero",
        "                })",
        "            }",
        "",
        "            Method (_PLD, 0, NotSerialized)",
        "            {",
        "                Return (Package (0x01)",
        "                {",
        f"                    Buffer (0x{len(pld_lines) * 8:02X})",
        "                    {",
    ]
    for pl in pld_lines:
        lines.append(f"                        {pl}")
    lines.extend([
        "                    }",
        "                })",
        "            }",
        "        }",
    ])
    return lines


def sta_method(cond: str, darwin_val: str, oem_val: str, indent: str) -> List[str]:
    return [
        f"{indent}Method (_STA, 0, NotSerialized)",
        f"{indent}{{",
        f"{indent}    If ({cond})",
        f"{indent}    {{",
        f"{indent}        Return ({darwin_val})",
        f"{indent}    }}",
        f"{indent}    Else",
        f"{indent}    {{",
        f"{indent}        Return ({oem_val})",
        f"{indent}    }}",
        f"{indent}}}",
    ]


def render_ssdt(controllers: list, oem_id: str = "OCLT", table_id: str = "XHUB", darwin: str = "osi") -> str:
    cond = "OSDW ()" if darwin == "osdw" else '_OSI ("Darwin")'
    lines = [f'DefinitionBlock ("", "SSDT", 2, "{oem_id}", "{table_id}", 0x00000000)', "{"]
    for c in controllers:
        lines.append(f"    External ({c['path'].lstrip(chr(92))}.{c['hub']}, DeviceObj)")
    if darwin == "osdw":
        lines.append("    External (OSDW, MethodObj)")

    for c in controllers:
        hub_full = f"{c['path']}.{c['hub']}"
        body = [
            "",
            f"    // ---- {c['path']}: {c['hub']} -> {c['new_hub']} ({c['kept']} active ports) ----",
            f"    Scope ({hub_full})",
            "    {",
        ]
        body += sta_method(cond, "Zero", "0x0F", "        ")
        body += [
            "    }",
            "",
            f"    Device ({c['path']}.{c['new_hub']})",
            "    {",
            f"        Name (_ADR, 0x{c['hub_adr']:02X})",
        ]
        body += sta_method(cond, "0x0F", "Zero", "        ")
        for p in c["ports"]:
            body += [""] + render_port(p)
        body += ["    }"]
        if c.get("conditional"):
            body = (
                [f"    If (CondRefOf ({hub_full}))", "    {"]
                + [f"    {l}" if l else "" for l in body]
                + ["    }"]
            )
        lines += body
    lines.append("}\n")
    return "\n".join(lines)


def generate_xhub_dsl_text(
    controllers_cfg: list,
    oem_id: str = "OCLT",
    table_id: str = "XHUB",
    emit_disabled: bool = False,
    darwin: str = "osi",
) -> Tuple[Optional[str], List[dict], List[str], List[str]]:
    """Return (dsl_text, prepared_controllers, errors, warnings) without touching disk."""
    prepared, errors, warnings = prepare({"controllers": controllers_cfg}, emit_disabled)
    if errors:
        return None, prepared, errors, warnings
    if not prepared:
        return None, [], ["No active USB ports selected on any controller."], warnings
    dsl_text = render_ssdt(prepared, oem_id=oem_id, table_id=table_id, darwin=darwin)
    return dsl_text, prepared, [], warnings


def compile_dsl(dsl: Path, iasl: Iasl) -> Tuple[Optional[Path], str]:
    path = iasl.get()
    if not path:
        return None, "iasl compiler not found."
    r = subprocess.run([path, dsl.name], cwd=str(dsl.parent), capture_output=True, text=True, errors="replace")
    log = (r.stdout or "") + "\n" + (r.stderr or "")
    if r.returncode != 0:
        return None, log
    aml = dsl.with_suffix(".aml")
    return (aml if aml.exists() else None), log


def resolve_oc_dir(oc_dir: Path) -> Path:
    if (oc_dir / "EFI" / "OC").is_dir():
        return oc_dir / "EFI" / "OC"
    if (oc_dir / "OC").is_dir():
        return oc_dir / "OC"
    if oc_dir.name.upper() == "ACPI" and oc_dir.parent.is_dir():
        return oc_dir.parent
    return oc_dir


def install_to_efi(
    aml_or_dsl: Path,
    oc_dir: Path,
    renames=(),
    clean_usb_kexts: bool = True,
    merge_into_single_ssdt: bool = True,
    unified_name: str = "SSDT-UNIFIED",
    iasl: Optional[Iasl] = None,
) -> Dict[str, Any]:
    """
    Install XHUB SSDT into an OpenCore EFI folder.
    When merge_into_single_ssdt=True, merges all existing .aml tables in EFI/OC/ACPI
    with the new XHUB SSDT into ONE single unified SSDT (e.g. SSDT-UNIFIED.aml),
    removing scattered .aml files so EFI/OC/ACPI contains ONLY 1 .aml file!
    """
    oc_dir = resolve_oc_dir(oc_dir)
    cfg_path = oc_dir / "config.plist"
    if not cfg_path.is_file():
        raise UserError(f"config.plist not found in {oc_dir}")

    acpi_dir = oc_dir / "ACPI"
    acpi_dir.mkdir(exist_ok=True)

    backup = cfg_path.with_name(f"config.plist.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(cfg_path, backup)
    with cfg_path.open("rb") as f:
        cfg = plistlib.load(f)

    final_aml_name = aml_or_dsl.with_suffix(".aml").name
    merged_list: List[str] = []

    if merge_into_single_ssdt:
        iasl_bin = (iasl.get() if iasl else find_iasl())
        sources: List[Tuple[str, str]] = []
        # Gather existing .aml files in EFI/OC/ACPI (excluding previous unified/xhub to avoid double-merge)
        for existing in sorted(acpi_dir.iterdir(), key=natural_key):
            if existing.is_file() and existing.suffix.lower() == ".aml":
                if existing.stem.lower() in (unified_name.lower(), "ssdt-xhub"):
                    continue
                if iasl_bin:
                    dec = decompile_aml_to_dsl(existing, iasl_bin)
                    if dec:
                        sources.append((existing.name, dec))
        # Add our XHUB source
        if aml_or_dsl.suffix.lower() == ".dsl":
            xhub_dsl = aml_or_dsl.read_text(encoding="utf-8", errors="replace")
        else:
            xhub_dsl = decompile_aml_to_dsl(aml_or_dsl, iasl_bin) if iasl_bin else None
            if not xhub_dsl and aml_or_dsl.with_suffix(".dsl").is_file():
                xhub_dsl = aml_or_dsl.with_suffix(".dsl").read_text(encoding="utf-8", errors="replace")

        if xhub_dsl:
            sources.append(("SSDT-XHUB.dsl", xhub_dsl))

        if sources and iasl_bin:
            mres = merge_and_compile_ssdts(
                sources=sources,
                output_dir=acpi_dir,
                iasl_path=iasl_bin,
                output_name=unified_name,
                clean_other_amls=True,
            )
            if mres.success and mres.aml_path:
                # Remove temporary .dsl inside EFI/OC/ACPI to keep EFI clean
                if mres.dsl_path.is_file():
                    try:
                        mres.dsl_path.unlink()
                    except OSError:
                        pass
                final_aml_name = mres.aml_path.name
                merged_list = mres.merged_sources
            else:
                raise UserError(f"Failed to compile merged SSDT:\n{mres.compiler_output}")
        else:
            shutil.copy2(aml_or_dsl, acpi_dir / aml_or_dsl.name)
            final_aml_name = aml_or_dsl.name
    else:
        shutil.copy2(aml_or_dsl, acpi_dir / aml_or_dsl.name)
        final_aml_name = aml_or_dsl.name

    acpi = cfg.setdefault("ACPI", {})
    if merge_into_single_ssdt and merged_list:
        acpi["Add"] = [{
            "Comment": f"Unified SSDT ({', '.join(merged_list)})",
            "Enabled": True,
            "Path": final_aml_name,
        }]
    else:
        adds = acpi.setdefault("Add", [])
        for e in adds:
            if e.get("Path") == final_aml_name:
                e["Enabled"] = True
                break
        else:
            adds.append({"Comment": "USB map (XHUB method)", "Enabled": True, "Path": final_aml_name})

    patches = acpi.setdefault("Patch", [])
    for old, new in renames:
        want = (old.encode("ascii"), new.encode("ascii"))
        for e in patches:
            if (e.get("Find"), e.get("Replace")) == want:
                e["Enabled"] = True
                break
        else:
            patches.append({
                "Base": "", "BaseSkip": 0, "Comment": f"{old} to {new}", "Count": 0, "Enabled": True,
                "Find": want[0], "Limit": 0, "Mask": b"", "OemTableId": b"", "Replace": want[1],
                "ReplaceMask": b"", "Skip": 0, "TableLength": 0, "TableSignature": b"",
            })

    disabled_kexts: List[str] = []
    if clean_usb_kexts:
        kernel = cfg.setdefault("Kernel", {})
        for k in kernel.get("Add", []):
            bpath = str(k.get("BundlePath", "")).lower()
            if bpath in CONFLICTING_USB_KEXTS and k.get("Enabled", True):
                k["Enabled"] = False
                disabled_kexts.append(k.get("BundlePath", ""))
        quirks = kernel.setdefault("Quirks", {})
        quirks["XhciPortLimit"] = False

    with cfg_path.open("wb") as f:
        plistlib.dump(cfg, f, sort_keys=False)

    return {
        "oc_dir": str(oc_dir),
        "installed_aml": str(acpi_dir / final_aml_name),
        "merged_sources": merged_list,
        "backup": str(backup),
        "disabled_usb_kexts": disabled_kexts,
    }


# ---------------------------------------------------------------------------
# Universal Port Map Ingestion (ports.json / USBToolBox usb.json / USBMap plist)
# ---------------------------------------------------------------------------

def decode_usbmap_address(val: Any) -> Optional[int]:
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, bytes):
        return int.from_bytes(val[:4], "little")
    s = str(val).strip()
    if re.fullmatch(r"[0-9A-Fa-f]{8}", s):
        return int.from_bytes(bytes.fromhex(s), "little")
    return parse_num(s)


def parse_usbmap_controllers(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    controllers: List[Dict[str, Any]] = []
    if "IOKitPersonalities" in doc and isinstance(doc["IOKitPersonalities"], dict):
        for personality_key, personality in doc["IOKitPersonalities"].items():
            if not isinstance(personality, dict):
                continue
            merge_props = personality.get("IOProviderMergeProperties", {})
            raw_ports = merge_props.get("ports", {})
            if not isinstance(raw_ports, dict):
                continue
            ctrl_name = (personality.get("IONameMatch") or personality_key.split("-")[-1]).split("@")[0].strip()
            parsed_ports: List[Dict[str, Any]] = []
            for p_key, p_val in raw_ports.items():
                if not isinstance(p_val, dict):
                    continue
                is_disabled = (
                    str(p_key).startswith("#")
                    or bool(p_val.get("disabled", False))
                    or p_val.get("enabled") is not True
                    or ("#port" in p_val and "port" not in p_val)
                    or ("#usb-port-number" in p_val and "usb-port-number" not in p_val)
                )
                raw_addr = (
                    p_val.get("port") or p_val.get("#port")
                    or p_val.get("usb-port-number") or p_val.get("#usb-port-number") or p_key
                )
                address = decode_usbmap_address(raw_addr)
                conn = p_val.get("UsbConnector", p_val.get("usb-port-type", p_val.get("connector", 0)))
                if isinstance(p_val.get("type_override"), int):
                    conn = p_val["type_override"]
                parsed_ports.append({
                    "name": str(p_key).lstrip("#"),
                    "address": address,
                    "type": parse_type(conn),
                    "label": sanitize_comment(p_val.get("Comment") or p_val.get("comment") or ""),
                    "enabled": not is_disabled,
                })
            if parsed_ports:
                controllers.append({"name": ctrl_name, "acpi_path": None, "ports": parsed_ports})
    elif isinstance(doc, dict):
        for ctrl_key, c_val in doc.items():
            if not isinstance(c_val, dict):
                continue
            raw_ports = c_val.get("ports", {})
            if not isinstance(raw_ports, dict):
                continue
            ctrl_name = str(ctrl_key).split("@")[0].strip()
            parsed_ports = []
            for p_key, p_val in raw_ports.items():
                if not isinstance(p_val, dict):
                    continue
                is_disabled = (
                    str(p_key).startswith("#")
                    or bool(p_val.get("disabled", False))
                    or p_val.get("enabled") is not True
                    or ("#port" in p_val and "port" not in p_val)
                    or ("#usb-port-number" in p_val and "usb-port-number" not in p_val)
                )
                raw_addr = p_val.get("port") or p_val.get("#port") or p_val.get("usb-port-number") or p_key
                address = decode_usbmap_address(raw_addr)
                conn = p_val.get("UsbConnector", p_val.get("connector", 0))
                if isinstance(p_val.get("type_override"), int):
                    conn = p_val["type_override"]
                parsed_ports.append({
                    "name": p_val.get("name") or str(p_key).lstrip("#"),
                    "address": address,
                    "type": parse_type(conn),
                    "label": sanitize_comment(p_val.get("comment") or p_val.get("Comment") or ""),
                    "enabled": not is_disabled,
                })
            if parsed_ports:
                controllers.append({"name": ctrl_name, "acpi_path": c_val.get("acpi_path"), "ports": parsed_ports})
    return controllers


def apply_usbmap_to_acpi_controllers(
    acpi_controllers: List[Dict[str, Any]],
    usbmap_controllers: List[Dict[str, Any]],
) -> Tuple[int, int]:
    total_acpi_ports = sum(len(c.get("ports", [])) for c in acpi_controllers)
    matched_enabled_count = 0
    for acpi_ctrl in acpi_controllers:
        acpi_tokens = normalize_path_tokens(acpi_ctrl["path"])
        acpi_leaf = acpi_tokens[-1] if acpi_tokens else ""
        matched_usb_ctrl = None
        for uc in usbmap_controllers:
            if uc.get("acpi_path") and normalize_path_tokens(uc["acpi_path"]) == acpi_tokens:
                matched_usb_ctrl = uc
                break
            uc_name = uc["name"].upper()
            if uc_name == acpi_leaf or RENAMES.get(acpi_leaf) == uc_name or RENAMES.get(uc_name) == acpi_leaf:
                matched_usb_ctrl = uc
                break
        if not matched_usb_ctrl and len(acpi_controllers) == 1 and len(usbmap_controllers) == 1:
            matched_usb_ctrl = usbmap_controllers[0]
        if not matched_usb_ctrl:
            continue

        usbmap_by_adr = {up["address"]: up for up in matched_usb_ctrl["ports"] if up["address"] is not None}
        for ap in acpi_ctrl.get("ports", []):
            adr_val = to_int(ap["adr"]) if ap.get("adr") is not None else None
            if adr_val is not None and adr_val in usbmap_by_adr:
                up = usbmap_by_adr[adr_val]
                if up["enabled"]:
                    ap["keep"] = True
                    ap["type"] = TYPE_NAMES.get(up["type"], up["type"])
                    if up["label"]:
                        ap["label"] = up["label"]
                    matched_enabled_count += 1
                else:
                    ap["keep"] = False
                    if up["label"]:
                        ap["label"] = up["label"]
            else:
                ap["keep"] = False
    return matched_enabled_count, total_acpi_ports


def normalize_imported_data(doc: Any) -> dict:
    if isinstance(doc, dict) and "controllers" in doc and isinstance(doc["controllers"], list):
        if doc["controllers"] and "identifiers" not in doc["controllers"][0]:
            for ctrl in doc["controllers"]:
                for p in ctrl.get("ports", []):
                    p["label"] = sanitize_comment(p.get("label", ""))
                    p["name"] = sanitize_asl_name(p.get("name", "PRT_"))
            return doc

    if isinstance(doc, list) or (isinstance(doc, dict) and "controllers" in doc):
        raw_ctrls = doc if isinstance(doc, list) else doc["controllers"]
        ctrls = []
        for i, c in enumerate(raw_ctrls):
            ident = c.get("identifiers", {})
            acpi_raw = ident.get("acpi_path") or c.get("acpi_path") or f"\\_SB.PCI0.XHC{i}"
            acpi_path = norm_path(acpi_raw, "\\")
            ports = []
            for p_idx, p in enumerate(c.get("ports", []), 1):
                idx = p.get("index")
                raw_type = p.get("type", p.get("class", 0))
                type_val = parse_type(raw_type) if raw_type is not None else 0
                raw_name = str(p.get("name", f"P{idx}"))
                m_num = re.search(r"\d+", raw_name)
                num = int(m_num.group(0)) if m_num else (idx or p_idx)
                is_ss = p.get("class") == 3 or type_val in (0x03, 0x0A) or "ss" in raw_name.lower()
                safe_name = sanitize_asl_name(raw_name, fallback_prefix=("SS" if is_ss else "HS"), index=num)
                ports.append({
                    "name": safe_name, "adr": hx(idx), "keep": bool(p.get("selected", True)),
                    "type": TYPE_NAMES.get(type_val, type_val), "label": sanitize_comment(p.get("comment", "")),
                    "orig_connectable": hx(0xFF if p.get("selected") else 0x00), "orig_type": hx(type_val),
                    "upc_dynamic": False, "adr_note": "", "table": "USBToolBox",
                })
            ctrls.append({
                "path": acpi_path, "hub": "RHUB", "new_hub": "XHUB",
                "rename": RENAMES.get(acpi_path.rpartition(".")[2]), "in_dsdt": True,
                "conditional": False, "condition": "", "hub_adr": "0x00", "ctrl_adr": None,
                "hub_has_sta": False, "source": "USBToolBox", "referenced_by": [],
                "tables": ["USBToolBox"], "ports": ports,
            })
        return {"controllers": ctrls}

    if isinstance(doc, dict):
        usbmap_ctrls = parse_usbmap_controllers(doc)
        if usbmap_ctrls:
            ctrls = []
            for uc in usbmap_ctrls:
                acpi_raw = uc.get("acpi_path") or f"\\_SB.PCI0.{uc['name']}"
                acpi_path = norm_path(acpi_raw, "\\")
                ports = []
                for p_idx, up in enumerate(uc["ports"], 1):
                    safe_name = sanitize_asl_name(up["name"], fallback_prefix=("SS" if up["type"] == 0x03 else "HS"), index=p_idx)
                    ports.append({
                        "name": safe_name, "adr": hx(up["address"]), "keep": bool(up["enabled"]),
                        "type": TYPE_NAMES.get(up["type"], up["type"]), "label": up["label"],
                        "orig_connectable": hx(0xFF if up["enabled"] else 0x00), "orig_type": hx(up["type"]),
                        "upc_dynamic": False, "adr_note": "", "table": "USBMap",
                    })
                ctrls.append({
                    "path": acpi_path, "hub": "RHUB", "new_hub": "XHUB",
                    "rename": RENAMES.get(acpi_path.rpartition(".")[2]), "in_dsdt": True,
                    "conditional": False, "condition": "", "hub_adr": "0x00", "ctrl_adr": None,
                    "hub_has_sta": False, "source": "USBMap", "referenced_by": [],
                    "tables": ["USBMap"], "ports": ports,
                })
            return {"controllers": ctrls}

    raise UserError("Unsupported port map format.")


def read_ports_json(path: Path) -> dict:
    try:
        raw = path.read_bytes()
        try:
            doc = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            doc = plistlib.loads(raw)
        doc = normalize_imported_data(doc)
        for controller in doc.get("controllers", []):
            src_str = controller.get("source", "")
            if src_str and src_str not in ("USBToolBox", "USBMap"):
                source = Path(src_str)
                if not source.is_absolute():
                    source = path.parent / source
                controller["source"] = str(source.resolve())
        return doc
    except Exception as e:
        raise UserError(f"Cannot read {path.name}: {e}")


def write_ports_json(path: Path, controllers: list) -> None:
    doc = {"controllers": []}
    for controller in controllers:
        entry = controller.copy()
        src_str = entry.get("source", "")
        if src_str and src_str not in ("USBToolBox", "USBMap"):
            try:
                entry["source"] = os.path.relpath(Path(src_str), start=path.parent)
            except ValueError:
                entry["source"] = str(src_str)
        doc["controllers"].append(entry)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def parse_selection(spec: str, ports: list) -> List[int]:
    idx: Set[int] = set()
    for tok in re.split(r"[,\s]+", spec.strip()):
        if not tok:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", tok)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            for i in range(min(a, b), max(a, b) + 1):
                if 1 <= i <= len(ports):
                    idx.add(i - 1)
        elif tok.isdigit():
            i = int(tok)
            if 1 <= i <= len(ports):
                idx.add(i - 1)
        else:
            hit = [i for i, p in enumerate(ports) if p.get("name", "").strip().lower() == tok.lower()]
            if hit:
                idx.add(hit[0])
    return sorted(idx)
