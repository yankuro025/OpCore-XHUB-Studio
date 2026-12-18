"""
pci_cosmetic.py - Cross-platform PCI Cosmetic SSDT generator for OpCore XHUB Studio.

Ports PCI path, slot-name, class-code, and ACPI root-bridge EISA encoding logic from
Hackintool's PCIDevice.swift to Python/Windows, and emits conflict-safe ACPI SSDT
(_DSM with Apple UUID a0b5b7c6-1318-441c-b0c9-fe695eaf949b guarded by _OSI("Darwin"))
specifically targeting PCI devices unsupported in macOS.

Anti-conflict guarantees with Tool Hackie (OpCore-Simplify + XHUB-Mapper):
- Never mutates DeviceProperties in config.plist (zero overlap with functional patches).
- Inspects loaded DSDT/SSDTs and captured Tool Hackie SSDTs to auto-skip any ACPI path
  that already declares Method (_DSM) or powers off the device via Method (_OFF).
- Outputs standalone SSDT-PCICOSM.dsl/.aml OR merges cleanly into SSDT-UNIFIED.aml
  via core.acpi_merger.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from core import xhub_engine as xhub


APPLE_DSM_UUID = "a0b5b7c6-1318-441c-b0c9-fe695eaf949b"


class PCIVendor:
    AMD = 0x1002
    INTEL = 0x8086
    NVIDIA = 0x10DE


# Standard PCI Base Class / Subclass -> macOS System Information device_type labels
PCI_CLASS_NAMES: Dict[Tuple[int, int], str] = {
    (0x01, 0x01): "IDE Controller",
    (0x01, 0x04): "RAID Controller",
    (0x01, 0x06): "SATA Controller",
    (0x01, 0x08): "NVME Controller",
    (0x02, 0x00): "Ethernet",
    (0x02, 0x80): "Airport",
    (0x03, 0x00): "Display Controller",
    (0x03, 0x02): "Display Controller",
    (0x03, 0x80): "Display Controller",
    (0x04, 0x01): "Audio Controller",
    (0x04, 0x03): "Audio Controller",
    (0x04, 0x80): "Multimedia Controller",
    (0x05, 0x00): "SRAM Controller",
    (0x06, 0x00): "Host Bridge",
    (0x06, 0x01): "ISA Bridge",
    (0x06, 0x04): "PCI Bridge",
    (0x07, 0x80): "IMEI Controller",
    (0x08, 0x05): "Card Reader",
    (0x08, 0x80): "Gaussian Mixture Model",
    (0x0C, 0x03): "USB Controller",
    (0x0C, 0x05): "SMBus Controller",
    (0x0C, 0x80): "SPI Controller",
    (0x0D, 0x11): "Bluetooth Controller",
    (0x0D, 0x80): "Airport",
    (0x10, 0x80): "Encryption Controller",
    (0x11, 0x80): "Thermal Controller",
}

PCI_BASE_CLASS_FALLBACK: Dict[int, str] = {
    0x01: "Mass storage controller",
    0x02: "Network controller",
    0x03: "Display controller",
    0x04: "Multimedia controller",
    0x05: "Memory controller",
    0x06: "Bridge",
    0x07: "Communication controller",
    0x08: "Generic system peripheral",
    0x09: "Input device controller",
    0x0B: "Processor",
    0x0C: "Serial bus controller",
    0x0D: "Wireless controller",
    0x10: "Encryption controller",
    0x11: "Signal processing controller",
}

CATEGORY_TO_DEVICE_TYPE: Dict[str, str] = {
    "GPU": "Display controller",
    "Discrete GPU": "Display controller",
    "Integrated GPU": "VGA compatible controller",
    "Network": "Network controller",
    "WiFi": "Network controller",
    "Ethernet": "Ethernet controller",
    "Sound": "Audio device",
    "Storage Controllers": "Mass storage controller",
    "SD Controller": "SD Host controller",
    "Biometric": "Biometric controller",
    "Bluetooth": "Bluetooth controller",
    "USB Controllers": "USB controller",
}


@dataclass
class PCICosmeticDevice:
    """Normalized PCI device entry for cosmetic SSDT generation."""

    name: str
    acpi_path: str
    device_path: str
    slot_name: str
    device_type: str
    vendor_id: int = 0
    device_id: int = 0
    class_code: int = 0
    unsupported_in_macos: bool = True
    source: str = "report"  # "report" | "windows_pnp"
    enabled: bool = True
    conflict_reason: str = ""
    injection_mode: str = "acpi_dsm"  # "acpi_dsm" | "acpi_replace" | "acpi_child" | "acpi_new" | "acpi_xhci_dsm" | "acpi_gpu_switch" | "blocked"
    target_device_name: str = ""  # Replacement/Child/New device name (e.g. HDEF/IMEI/SSD0/SRAM/SPIC/PLMT/GFX0/HDAU)
    layout_id: Optional[int] = None  # Optional Audio layout-id (e.g. 1, 11, 12, 66) injected in _DSM
    spoof_device_id: str = ""  # Optional 16-bit PCI device-id hex (e.g. "43A0") injected in _DSM

    @property
    def can_enable(self) -> bool:
        return self.injection_mode in ("acpi_dsm", "acpi_replace", "acpi_child", "acpi_new", "acpi_xhci_dsm", "acpi_gpu_switch", "device_properties")

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["can_enable"] = self.can_enable
        d["vendor_hex"] = f"0x{self.vendor_id:04X}" if self.vendor_id else ""
        d["device_hex"] = f"0x{self.device_id:04X}" if self.device_id else ""
        d["class_hex"] = f"0x{self.class_code:06X}" if self.class_code else ""
        return d


# ---------------------------------------------------------------------------
# Helpers ported from Hackintool PCIDevice.swift
# ---------------------------------------------------------------------------

def shadow_id_from_name(name: str) -> Optional[int]:
    """Port of PCIDevice.shadowID(fromName:): 'pci8086,9b41' -> (0x9b41 << 16) | 0x8086."""
    if not name or not name.startswith("pci") or "," not in name:
        return None
    parts = name[3:].split(",")
    if len(parts) != 2:
        return None
    try:
        vendor = int(parts[0], 16)
        device = int(parts[1], 16)
    except ValueError:
        return None
    return (device << 16) | vendor


def bus_device_function(pci_debug: Optional[str]) -> str:
    """Port of PCIDevice.busDeviceFunction(fromPCIDebug:)."""
    if not pci_debug:
        return "00:00.0"
    nums = [int(tok) for tok in re.split(r"[:()]", pci_debug) if tok.isdigit()]
    if len(nums) < 3:
        return "00:00.0"
    return f"{nums[0]:02X}:{nums[1]:02X}.{nums[2]:X}"


def acpi_device_path(pnp: str, uid: int) -> str:
    """
    Port of PCIDevice.acpiDevicePath(pnp:uid:).
    Encodes PNP ID (e.g. 'PNP0A03', 'PNP0A08') into EFI ACPI device path node.
    """
    raw = (pnp or "").strip().upper()
    if len(raw) <= 3:
        return f"Acpi(0x00000000,0x{uid:X})"
    try:
        pnp_num = int(raw[3:], 16)
    except ValueError:
        pnp_num = 0
    b0, b1, b2 = ord(raw[0]), ord(raw[1]), ord(raw[2])
    compressed = (((b0 - 0x40) & 0x1F) << 10) | (((b1 - 0x40) & 0x1F) << 5) | ((b2 - 0x40) & 0x1F)
    eisa_id = compressed + (pnp_num << 16)
    if (eisa_id & 0xFFFF) != 0x41D0:
        return f"Acpi(0x{eisa_id:08X},0x{uid:X})"
    number = eisa_id >> 16
    if number in (0x0A03, 0x0A08):
        return f"PciRoot(0x{uid:X})"
    return f"Acpi(PNP{number:04X},0x{uid:X})"


def class_code_to_device_type(class_code: int, fallback: str = "PCI Device") -> str:
    """Map 24-bit PCI class code (0xBBSSPP) to a human-readable device_type."""
    if not class_code:
        return fallback
    base = (class_code >> 16) & 0xFF
    sub = (class_code >> 8) & 0xFF
    return PCI_CLASS_NAMES.get((base, sub)) or PCI_BASE_CLASS_FALLBACK.get(base) or fallback


def slot_name_from_device_path(device_path: str) -> str:
    """
    Derive Hackintool-style AAPL,slot-name (e.g. 'Internal@0,28,0/0,0') from an EFI
    DevicePath like 'PciRoot(0x0)/Pci(0x1C,0x0)/Pci(0x0,0x0)'.
    """
    if not device_path:
        return "Internal@0,0,0"
    root_m = re.search(r"PciRoot\(\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", device_path, re.I)
    uid = int(root_m.group(1), 0) if root_m else 0
    pci_nodes = re.findall(r"Pci\(\s*(0x[0-9A-Fa-f]+|\d+)\s*,\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", device_path, re.I)
    if not pci_nodes:
        return f"Internal@{uid},0,0"
    segs = [f"{int(d, 0)},{int(f, 0)}" for d, f in pci_nodes]
    return f"Internal@{uid}," + "/".join(segs)


def normalize_acpi_path_for_asl(raw_path: str) -> str:
    """
    Convert Windows BiosDeviceName ('\\_SB.PCI0.RP01.PXSX') or IOACPIPlane paths
    into canonical 4-char padded ASL path ('\\_SB_.PCI0.RP01.PXSX').
    Returns '' if path is invalid or empty.
    """
    if not raw_path:
        return ""
    s = str(raw_path).strip().replace("IOACPIPlane:", "").replace("/", ".")
    s = re.sub(r"@[0-9A-Fa-f,]+", "", s)
    s = s.strip(".")
    if not s:
        return ""
    parts = [p.strip() for p in s.lstrip("\\").split(".") if p.strip()]
    if not parts:
        return ""
    clean_parts: List[str] = []
    for p in parts:
        # Validate ASL NameSeg characters
        seg = re.sub(r"[^A-Za-z0-9_]", "", p).upper()
        if not seg:
            return ""
        clean_parts.append(xhub.norm_seg(seg))
    return "\\" + ".".join(clean_parts)


def parse_ven_dev_from_string(raw: str) -> Tuple[int, int]:
    """Parse Vendor ID and Device ID from '8086-A36D' or 'PCI\\VEN_8086&DEV_A36D...'."""
    if not raw:
        return 0, 0
    m = re.search(r"VEN_([0-9A-Fa-f]{4})&DEV_([0-9A-Fa-f]{4})", raw, re.I)
    if m:
        return int(m.group(1), 16), int(m.group(2), 16)
    m2 = re.match(r"^\s*([0-9A-Fa-f]{4})[-:]([0-9A-Fa-f]{4})\s*$", raw)
    if m2:
        return int(m2.group(1), 16), int(m2.group(2), 16)
    return 0, 0


def _sanitize_asl_string(text: str, max_len: int = 96) -> str:
    s = re.sub(r"[\r\n\t]+", " ", str(text or "")).strip()
    s = s.replace("\\", " ").replace('"', "'").replace("*/", "* /")
    s = re.sub(r" {2,}", " ", s)
    return s[:max_len] or "PCI Device"


# ---------------------------------------------------------------------------
# Anti-Conflict Scanner (DSDT + OEM SSDTs + Tool Hackie Captured SSDTs)
# ---------------------------------------------------------------------------

def scan_acpi_conflicts(
    acpi_sources: Sequence[Tuple[str, str]],
) -> Tuple[Set[str], Set[str], Set[str]]:
    """
    Scan all loaded ACPI DSL sources (DSDT, OEM SSDTs, Tool Hackie SSDTs) and return:
      (paths_with_dsm, paths_with_off, defined_device_paths)
    All paths are normalized via xhub.norm_path (e.g. '\\_SB_.PCI0.RP01.PXSX').
    """
    paths_with_dsm: Set[str] = set()
    paths_with_off: Set[str] = set()
    defined_devices: Set[str] = set()

    for _, raw_src in acpi_sources:
        if not raw_src or not raw_src.strip():
            continue
        masked = xhub.mask(raw_src)
        tree = xhub.parse_tree(masked)
        xhub.resolve(tree, "\\")
        for node in xhub.walk(tree):
            if node.kind == "Device" and node.path:
                defined_devices.add(node.path)
            if node.kind in ("Device", "Scope") and node.path:
                for child in node.children:
                    hdr = child.header
                    if re.search(r"\bMethod\s*\(\s*_DSM\b", hdr):
                        paths_with_dsm.add(node.path)
                    elif re.search(r"\bMethod\s*\(\s*_OFF\b", hdr):
                        paths_with_off.add(node.path)
    return paths_with_dsm, paths_with_off, defined_devices


# ISA/LPC bridges that must stay blocked (EC/PMCR already live here; no PCIe child endpoint)
BLOCKED_ISA_LEAVES: Set[str] = {"LPCB", "SBRG", "LPC0"}

# Root-bus chipset devices that can be cleanly replaced under Darwin (_STA=0 -> Apple Device)
REPLACEMENT_NAME_MAP: Dict[str, str] = {
    "HDAS": "HDEF",
    "AZAL": "HDEF",
    "HECI": "IMEI",
    "MEI_": "IMEI",
    "SAT0": "SATA",
    "SATA": "SATX",
    "GFX0": "IGPU",
    "GLAN": "GIGE",
}

# PCIe Root Port / SMBus bridges -> attach cosmetic _DSM to a safe Child Endpoint Device (never touch bridge _DSM!)
_PCIE_BRIDGE_RE = re.compile(r"^(PEG\d|RP\d{2}|GPP[0-9A-F]|GP\d{2})$", re.I)


def _pci_adr_from_device_path(device_path: str) -> Optional[int]:
    """Extract leaf (dev << 16) | fn from EFI DevicePath like PciRoot(0x0)/Pci(0x1F,0x3)."""
    matches = re.findall(r"Pci\(\s*(0x[0-9A-Fa-f]+|\d+)\s*,\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", device_path or "", re.I)
    if not matches:
        return None
    dev_s, fn_s = matches[-1]
    try:
        return (int(dev_s, 0) << 16) | int(fn_s, 0)
    except ValueError:
        return None


def _pick_child_endpoint_name(leaf: str, device_type: str, existing_children: Set[str]) -> str:
    """Pick a clean 4-char Apple-style child endpoint device name that doesn't collide."""
    leaf_u = leaf.upper().rstrip("_")
    dtype_l = (device_type or "").lower()
    if leaf_u in ("SBUS", "SMBU"):
        candidates = ["BUS0", "BUS1", "SMB0", "COSM"]
    elif "nvme" in dtype_l or "storage" in dtype_l or leaf_u == "PEG0":
        candidates = ["SSD0", "NVME", "NVM0", "DEV0"]
    elif "ethernet" in dtype_l:
        candidates = ["GIGE", "ETH0", "LAN0", "DEV0"]
    elif "network" in dtype_l or "wireless" in dtype_l or "airport" in dtype_l:
        candidates = ["ARPT", "WLAN", "WIF0", "DEV0"]
    elif "card reader" in dtype_l or "sd" in dtype_l:
        candidates = ["SDHC", "SDXC", "CARD", "DEV0"]
    elif "display" in dtype_l or "vga" in dtype_l or leaf_u == "PEG1":
        candidates = ["PEGX", "GFX0", "GPU0", "DEV0"]
    else:
        candidates = ["DEV0", "COSM", "EP00", "PCI0"]
    for c in candidates:
        if c not in existing_children:
            return c
    return "CSM0"


def _parse_asl_int(tok: str) -> Optional[int]:
    t = (tok or "").strip()
    if t == "Zero":
        return 0
    if t == "One":
        return 1
    try:
        return int(t, 0)
    except ValueError:
        return None


def _scan_acpi_adr_map(
    acpi_sources: Sequence[Tuple[str, str]],
) -> Dict[Tuple[str, int], str]:
    """
    Build {(parent_acpi_path, adr_int): child_4char_name} from decompiled DSDT/SSDTs.
    Enables universal GPU root-port resolution across Intel Gen 6-10 (PCI0.PEG0),
    Intel Gen 11-14 (PC00.PEG1), and AMD Ryzen (PCI0.GPP8 / GPP0).
    """
    adr_map: Dict[Tuple[str, int], str] = {}
    adr_re = re.compile(r"\bName\s*\(\s*_ADR\s*,\s*(Zero|One|0x[0-9A-Fa-f]+|\d+)\s*\)")
    for _, raw_src in acpi_sources:
        if not raw_src or not raw_src.strip():
            continue
        masked = xhub.mask(raw_src)
        tree = xhub.parse_tree(masked)
        xhub.resolve(tree, "\\")
        for node in xhub.walk(tree):
            if node.kind != "Device" or not node.path:
                continue
            parent_p, _, leaf = node.path.rpartition(".")
            if not parent_p or not leaf:
                continue
            # Check direct body before first nested Device/Scope/Method
            body = masked[node.open : min(node.close, node.open + 350)]
            m = adr_re.search(body)
            if m:
                val = _parse_asl_int(m.group(1))
                if val is not None:
                    adr_map.setdefault((parent_p, val), leaf)
    return adr_map


def _resolve_gpu_acpi_path_from_dsdt(
    dev: PCICosmeticDevice,
    adr_map: Dict[Tuple[str, int], str],
    defined_devices: Set[str],
) -> None:
    """
    Resolve the exact ACPI path for a discrete GPU or GPU HDMI/DP Audio device
    by walking its EFI PCI Path hops against the target machine's DSDT _ADR tree.
    """
    pci_nodes = re.findall(r"Pci\(\s*(0x[0-9A-Fa-f]+|\d+)\s*,\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", dev.device_path or "", re.I)
    if len(pci_nodes) < 2:
        return
    segs = dev.acpi_path.lstrip("\\").split(".")
    root_bus = "\\" + ".".join(segs[:2]) if len(segs) >= 2 else "\\_SB_.PCI0"
    if root_bus not in defined_devices:
        for cand in ("\\_SB_.PC00", "\\_SB_.PCI0"):
            if cand in defined_devices:
                root_bus = cand
                break

    leaf_name = dev.target_device_name or ("HDAU" if "audio" in (dev.device_type or "").lower() else "GFX0")
    cur_path = root_bus
    brg_idx = 0
    # Walk all hops except the final endpoint (GFX0/HDAU)
    for hop_idx, (d_s, f_s) in enumerate(pci_nodes[:-1]):
        adr_val = (int(d_s, 0) << 16) | int(f_s, 0)
        found = adr_map.get((cur_path, adr_val))
        if found:
            cur_path = f"{cur_path}.{found}"
        else:
            if hop_idx == 0:
                # Fallback if DSDT wasn't loaded: PCI0 -> PEG0 (Gen6-10), PC00 -> PEG1 (Gen11-14), dev 3 -> GPP8 (AMD)
                d_num = int(d_s, 0)
                if d_num == 3:
                    fb = "GPP8"
                elif root_bus.endswith("PC00") and d_num == 1:
                    fb = "PEG1"
                elif d_num == 1:
                    fb = "PEG0"
                else:
                    fb = f"RP{d_num:02X}"[:4]
                cur_path = f"{cur_path}.{fb}"
            elif hop_idx == 1 and (f"{cur_path}.PEGP" in defined_devices):
                cur_path = f"{cur_path}.PEGP"
            else:
                cur_path = f"{cur_path}.BRG{brg_idx}"
                brg_idx += 1

    dev.acpi_path = f"{cur_path}.{leaf_name}"


def apply_conflict_checks(
    devices: List[PCICosmeticDevice],
    acpi_sources: Sequence[Tuple[str, str]] = (),
    existing_device_properties: Optional[Dict[str, Any]] = None,
) -> List[PCICosmeticDevice]:
    """
    Annotate devices using the 100% Full-SSDT, zero-rename strategy proven on Z690:
      1. Clean devices (no OEM _DSM, not a bridge) -> `acpi_dsm` (direct Scope + _DSM)
      2. Root-bus devices with OEM _DSM (e.g. HDAS/HECI/SAT0) -> `acpi_replace`
         (Darwin-only disable OEM _STA + clean Apple replacement device at same _ADR)
      3. PCIe Root Port / SMBus bridges (PEG0/PEG1/RPxx/SBUS) -> `acpi_child`
         (attaches clean child endpoint Device at _ADR 0x00 without touching bridge _DSM!)
      4. ISA/LPC bridge (LPCB) -> `blocked` (EC/PMCR already live here)
    ZERO _DSM->XDSM binary rename patches and ZERO DeviceProperties clutter!
    """
    dsm_paths, off_paths, defined_devices = scan_acpi_conflicts(acpi_sources)
    adr_map = _scan_acpi_adr_map(acpi_sources)
    dp_paths_lower = {k.lower() for k in (existing_device_properties or {}).keys()}

    # Track children per parent path so child endpoint names never collide
    children_by_parent: Dict[str, Set[str]] = {}
    for dp in defined_devices:
        par, _, ch = dp.rpartition(".")
        if par and ch:
            children_by_parent.setdefault(par, set()).add(ch.upper())

    seen_acpi: Set[str] = set()
    for dev in devices:
        dev.conflict_reason = ""
        is_synthetic_new = (dev.injection_mode == "acpi_new")
        is_gpu_switch = (dev.injection_mode == "acpi_gpu_switch")
        is_safe_dp = (dev.injection_mode == "device_properties")
        if not is_synthetic_new and not is_gpu_switch and not is_safe_dp:
            dev.injection_mode = "acpi_dsm"
            dev.target_device_name = ""
        norm = normalize_acpi_path_for_asl(dev.acpi_path)

        if not norm:
            dev.conflict_reason = "Missing or invalid ACPI Path"
            dev.injection_mode = "blocked"
            dev.enabled = False
            continue
        dev.acpi_path = norm

        if norm in seen_acpi:
            dev.conflict_reason = "Duplicate ACPI Path"
            dev.injection_mode = "blocked"
            dev.enabled = False
            continue
        seen_acpi.add(norm)

        if is_safe_dp:
            dev.conflict_reason = "GPU Audio -> Safe DeviceProperties (zero ACPI PEG1 risk)"
            continue

        if is_gpu_switch:
            _resolve_gpu_acpi_path_from_dsdt(dev, adr_map, defined_devices)
            dev.conflict_reason = f"GPU Switch -> Full SSDT ({dev.target_device_name})"
            continue

        if is_synthetic_new:
            # Device has no OEM ACPI node (e.g. SRAM / SPIC / PLMT) -> declare clean Darwin-only Device under root bus
            if norm in defined_devices:
                dev.injection_mode = "acpi_dsm"
            else:
                dev.conflict_reason = f"Not in DSDT -> Full SSDT New Device ({dev.target_device_name})"
                continue

        parent_path, _, raw_leaf = norm.rpartition(".")
        leaf_clean = raw_leaf.rstrip("_").upper()
        base_cls = (dev.class_code >> 16) & 0xFF
        sub_cls = (dev.class_code >> 8) & 0xFF

        # 1. ISA/LPC bridge stays blocked (no PCIe child endpoint, EC/PMCR already attached)
        if leaf_clean in BLOCKED_ISA_LEAVES or (base_cls == 0x06 and sub_cls == 0x01):
            dev.conflict_reason = "ISA/LPC Bridge (EC/PMCR already attached; skipped)"
            dev.injection_mode = "blocked"
            dev.enabled = False
            continue

        # 2. PCIe Root Port Bridges (PEG0/PEG1/RPxx) -> Child Endpoint Device
        if (
            _PCIE_BRIDGE_RE.match(leaf_clean)
            or (base_cls == 0x06 and sub_cls == 0x04)
        ):
            existing_ch = children_by_parent.setdefault(norm, set())
            child_name = _pick_child_endpoint_name(leaf_clean, dev.device_type, existing_ch)
            existing_ch.add(child_name)
            dev.injection_mode = "acpi_child"
            dev.target_device_name = child_name
            dev.conflict_reason = f"Bridge protected -> Full SSDT Child Endpoint ({child_name} @ _ADR 0x00)"
            continue

        # 3. Chipset device with existing OEM _DSM (e.g. HDAS/HECI/SAT0/SBUS/XHCI)
        if norm in dsm_paths:
            # For xHCI USB controller: NEVER disable _STA (keeps SSDT-XHUB alive!);
            # use surgical single-device XHCI._DSM -> XDSM rename + Full SSDT _DSM!
            if leaf_clean.startswith(("XHC", "EHC")) or (base_cls == 0x0C and sub_cls == 0x03):
                dev.injection_mode = "acpi_xhci_dsm"
                dev.target_device_name = leaf_clean
                dev.enabled = True
                dev.conflict_reason = "Full SSDT _DSM + surgical XHCI._DSM->XDSM (SSDT-XHUB safe)"
                continue
            pci_adr = _pci_adr_from_device_path(dev.device_path)
            if parent_path and pci_adr is not None:
                repl_name = REPLACEMENT_NAME_MAP.get(raw_leaf.upper()) or REPLACEMENT_NAME_MAP.get(leaf_clean)
                if not repl_name:
                    repl_name = (leaf_clean[:3] + "X").ljust(4, "X")[:4]
                existing_siblings = children_by_parent.setdefault(parent_path, set())
                if repl_name in existing_siblings:
                    repl_name = (leaf_clean[:2] + "CS").ljust(4, "X")[:4]
                existing_siblings.add(repl_name)
                dev.injection_mode = "acpi_replace"
                dev.target_device_name = repl_name
                dev.conflict_reason = f"Existing _DSM -> Full SSDT Replacement ({raw_leaf.rstrip('_')} -> {repl_name})"
            else:
                dev.conflict_reason = "Existing Method (_DSM) in DSDT (no PCI _ADR for replacement)"
                dev.injection_mode = "blocked"
                dev.enabled = False
            continue

        # 4. Powered-off device
        if norm in off_paths:
            dev.conflict_reason = "Device has Method (_OFF) in ACPI (powered off)"
            dev.injection_mode = "blocked"
            dev.enabled = False
            continue

        if dev.device_path and dev.device_path.lower() in dp_paths_lower:
            dev.conflict_reason = "Already configured in OpenCore DeviceProperties"
            dev.injection_mode = "blocked"
            dev.enabled = False

    assign_smart_slot_names(devices)
    return devices


def assign_smart_slot_names(devices: Sequence[PCICosmeticDevice]) -> None:
    """
    Auto-assign clean, meaningful AAPL,slot-name & refined device_type based on
    each device's real function and physical motherboard positioning:
      - Discrete GPU & GPU HDMI/DP Audio (PEG1 x16) -> "Slot-1"
      - NVMe M.2 SSDs -> "Slot-2" (CPU PEG0), "Slot-3" (Chipset RPxx), ...
      - PCIe add-in Wi-Fi cards (e.g. Broadcom BCM94360) -> next "Slot-N"
      - Onboard SATA / Ethernet / Audio / Chipset / iGPU -> "Built-In"
      - Other PCIe add-in cards -> next "Slot-N"
    Preserves custom user-edited slot names (only replaces empty or raw Internal@...).
    """
    extra_slot_idx = 2

    # Sort NVMe assignment so CPU-direct PEG0 always gets Slot-2 before chipset RPxx
    nvme_devs: List[PCICosmeticDevice] = []
    for dev in devices:
        name_low = (dev.name or "").lower()
        dtype_low = (dev.device_type or "").lower()
        base_cls = (dev.class_code >> 16) & 0xFF
        sub_cls = (dev.class_code >> 8) & 0xFF
        is_nvme = (
            (base_cls == 0x01 and sub_cls == 0x08)
            or "nvme" in name_low
            or "non-volatile" in dtype_low
        )
        if is_nvme:
            nvme_devs.append(dev)
            if dtype_low in ("mass storage controller", "storage controllers", "pci device", ""):
                dev.device_type = "Non-Volatile memory controller"

    nvme_devs.sort(key=lambda d: (0 if ".PEG0." in (d.acpi_path or "").upper() else 1, d.acpi_path or ""))
    nvme_slot_map: Dict[int, str] = {}
    for d in nvme_devs:
        nvme_slot_map[id(d)] = f"Slot-{extra_slot_idx}"
        extra_slot_idx += 1

    for dev in devices:
        # Refine SATA device_type if generic
        name_low = (dev.name or "").lower()
        dtype_low = (dev.device_type or "").lower()
        acpi_up = (dev.acpi_path or "").upper()
        base_cls = (dev.class_code >> 16) & 0xFF
        sub_cls = (dev.class_code >> 8) & 0xFF

        if ("sata" in name_low or "ahci" in name_low or (base_cls == 0x01 and sub_cls == 0x06)):
            if dtype_low in ("mass storage controller", "storage controllers", ""):
                dev.device_type = "SATA controller"
        elif "ethernet" in name_low or "i225" in name_low or "i219" in name_low or "realtek pcie gbe" in name_low:
            if dtype_low in ("network controller", ""):
                dev.device_type = "Ethernet controller"

        # Only overwrite auto-generated Internal@... or empty slot_name
        cur_slot = (dev.slot_name or "").strip()
        if cur_slot and not cur_slot.startswith("Internal@"):
            continue

        if id(dev) in nvme_slot_map:
            dev.slot_name = nvme_slot_map[id(dev)]
            continue

        # Integrated GPU (iGPU: Intel UHD/Iris/HD Graphics, AMD APU, Pci(0x2,0x0), IGPU, root-bus GFX0) -> Built-In
        pci_nodes = re.findall(r"Pci\(\s*(0x[0-9A-Fa-f]+|\d+)\s*,\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", dev.device_path or "", re.I)
        is_igpu = (
            "integrated" in dtype_low
            or ".IGPU" in acpi_up
            or (len(pci_nodes) == 1 and int(pci_nodes[0][0], 0) == 2 and int(pci_nodes[0][1], 0) == 0)
            or (dev.vendor_id == PCIVendor.INTEL and (base_cls == 0x03 or "graphics" in name_low or "uhd" in name_low or "iris" in name_low))
            or "radeon(tm) graphics" in name_low
        )
        if is_igpu:
            dev.slot_name = "Built-In"
            continue

        if (
            dev.injection_mode == "acpi_gpu_switch"
            or base_cls == 0x03
            or "gpu-controller" in dtype_low
            or "display" in dtype_low
            or "hdmi/dp audio" in name_low
            or ".PEG1." in acpi_up
            or ".GPP8." in acpi_up
        ):
            dev.slot_name = "Slot-1"
            continue

        # PCIe add-in Wi-Fi cards (e.g. Broadcom BCM94360 0x14E4 on RPxx) -> Slot-N
        is_addin_wifi = (
            dev.vendor_id == 0x14E4
            and (base_cls == 0x02 or "802.11" in name_low or "wi-fi" in name_low or "wireless" in name_low or "network" in dtype_low)
        )
        if is_addin_wifi:
            dev.slot_name = f"Slot-{extra_slot_idx}"
            extra_slot_idx += 1
            continue

        # Onboard chipset / network / audio / SATA / USB / GNA / HECI / SMBus / SPI / SRAM / PLMT -> Built-In
        is_onboard = (
            dev.injection_mode in ("acpi_replace", "acpi_new", "acpi_xhci_dsm")
            or any(tag in acpi_up for tag in (".GNA0", ".HDAS", ".HECI", ".SAT0", ".SBUS", ".XHCI", ".SPIC", ".SRAM", ".PLMT"))
            or any(k in dtype_low for k in ("network", "ethernet", "audio", "sata", "usb", "smbus", "ram", "serial bus", "signal processing", "system peripheral", "communication"))
        )
        if is_onboard:
            dev.slot_name = "Built-In"
        else:
            dev.slot_name = f"Slot-{extra_slot_idx}"
            extra_slot_idx += 1


# ---------------------------------------------------------------------------
# Device Discovery: (1) Hardware Report.json & (2) Live Windows PnP
# ---------------------------------------------------------------------------

def extract_from_hardware_report(
    org_report: Optional[dict],
    customized_hardware: Optional[dict] = None,
    disabled_devices: Optional[dict] = None,
    only_unsupported: bool = True,
) -> List[PCICosmeticDevice]:
    """
    Extract PCI devices from OpCore-Simplify's Hardware Report + disabled_devices.
    By default targets devices unsupported/disabled in macOS.
    """
    results: List[PCICosmeticDevice] = []
    seen_acpi: Set[str] = set()

    def _add_entry(display_name: str, props: dict, category: str, unsupported: bool) -> None:
        if not isinstance(props, dict):
            return
        bus_type = str(props.get("Bus Type", "PCI") or "PCI").upper()
        if bus_type and "PCI" not in bus_type:
            return
        raw_acpi = props.get("ACPI Path", "") or ""
        norm_acpi = normalize_acpi_path_for_asl(raw_acpi)
        if not norm_acpi or norm_acpi in seen_acpi:
            return
        seen_acpi.add(norm_acpi)

        pci_path = str(props.get("PCI Path", "") or "").strip()
        ven_id, dev_id = parse_ven_dev_from_string(str(props.get("Device ID", "") or ""))
        dev_type_raw = str(props.get("Device Type", "") or "").strip()
        if not dev_type_raw or "unknown" in dev_type_raw.lower():
            dev_type = CATEGORY_TO_DEVICE_TYPE.get(category, f"{category} Controller" if category else "PCI Device")
        else:
            dev_type = CATEGORY_TO_DEVICE_TYPE.get(dev_type_raw, dev_type_raw)

        # Clean prefix like "Discrete GPU: NVIDIA ..." -> "NVIDIA ..."
        clean_name = display_name.split(": ", 1)[1] if ": " in display_name else display_name
        slot = slot_name_from_device_path(pci_path) if pci_path else "Internal@0,0,0"

        results.append(
            PCICosmeticDevice(
                name=_sanitize_asl_string(clean_name),
                acpi_path=norm_acpi,
                device_path=pci_path,
                slot_name=slot,
                device_type=_sanitize_asl_string(dev_type),
                vendor_id=ven_id,
                device_id=dev_id,
                class_code=0,
                unsupported_in_macos=unsupported,
                source="report",
                enabled=(True if not only_unsupported else unsupported),
            )
        )

    # 1. All unsupported / disabled devices from HardwareCustomizer
    for label, props in (disabled_devices or {}).items():
        cat = label.split(": ", 1)[0] if ": " in label else "PCI"
        _add_entry(label, props, cat, unsupported=True)

    # 2. Scan full hardware report for any other PCI devices (unsupported or optional all)
    if isinstance(org_report, dict):
        pci_categories = (
            "GPU",
            "Network",
            "Sound",
            "Storage Controllers",
            "SD Controller",
            "Biometric",
            "USB Controllers",
        )
        supported_acpi: Set[str] = set()
        if isinstance(customized_hardware, dict):
            for cat in pci_categories:
                for _, props in (customized_hardware.get(cat) or {}).items():
                    if isinstance(props, dict) and props.get("ACPI Path"):
                        supported_acpi.add(normalize_acpi_path_for_asl(props["ACPI Path"]))

        for cat in pci_categories:
            section = org_report.get(cat)
            if not isinstance(section, dict):
                continue
            for dev_name, props in section.items():
                if not isinstance(props, dict):
                    continue
                norm_acpi = normalize_acpi_path_for_asl(props.get("ACPI Path", ""))
                compat = props.get("Compatibility")
                is_unsupported = (
                    (compat is not None and (not compat or compat[0] is None))
                    or (bool(supported_acpi) and norm_acpi and norm_acpi not in supported_acpi)
                )
                if only_unsupported and not is_unsupported:
                    continue
                _add_entry(dev_name, props, cat, unsupported=bool(is_unsupported))

        # 3. Companion Discrete GPU HDMI/DP Audio -> Safe DeviceProperties ONLY (never touch PEG1 ACPI!)
        root_bus = "\\_SB_.PC00"
        for d in results:
            segs = d.acpi_path.lstrip("\\").split(".")
            if len(segs) >= 2:
                root_bus = "\\" + ".".join(segs[:2])
                break
        gpus = org_report.get("GPU") or {}
        sounds = org_report.get("Sound") or {}
        for gpu_name, gprops in gpus.items():
            if not isinstance(gprops, dict):
                continue
            pci_path = str(gprops.get("PCI Path") or "").strip()
            if not pci_path:
                continue
            ven_id, _ = parse_ven_dev_from_string(str(gprops.get("Device ID") or ""))
            if ven_id not in (0x1002, 0x10DE):
                continue
            for sname, sprops in sounds.items():
                if not isinstance(sprops, dict):
                    continue
                c_ven, c_dev = parse_ven_dev_from_string(str(sprops.get("Controller Device ID") or ""))
                if c_ven == ven_id:
                    codename = str(gprops.get("Codename") or "").strip()
                    audio_label = f"{codename} HDMI/DP Audio Controller" if codename else f"{sname} (HDMI/DP)"
                    hdau_pci = re.sub(r"Pci\(\s*0x0\s*,\s*0x0\s*\)$", "Pci(0x0,0x1)", pci_path, flags=re.I)
                    hdau_acpi = f"{root_bus}.PEG1.HDAU"
                    if hdau_acpi not in seen_acpi and hdau_pci != pci_path:
                        seen_acpi.add(hdau_acpi)
                        results.append(
                            PCICosmeticDevice(
                                name=_sanitize_asl_string(audio_label),
                                acpi_path=hdau_acpi,
                                device_path=hdau_pci,
                                slot_name="Slot-1",
                                device_type="Audio device",
                                vendor_id=c_ven,
                                device_id=c_dev,
                                class_code=0x040300,
                                unsupported_in_macos=False,
                                source="report",
                                enabled=True,
                                injection_mode="device_properties",
                                target_device_name="HDAU",
                            )
                        )
                    break

    return results


_DSDT_PCI_HINTS: Dict[str, Tuple[str, str, int]] = {
    "IGPU": ("Intel Integrated Graphics (IGPU)", "VGA compatible controller", 0x030000),
    "GFX0": ("Graphics Controller (GFX0)", "VGA compatible controller", 0x030000),
    "VGA_": ("AMD Radeon Vega Integrated Graphics (VGA)", "VGA compatible controller", 0x030000),
    "PEGP": ("Discrete Graphics (PEGP)", "Display controller", 0x030000),
    "NVDR": ("NVIDIA Discrete GPU (NVDR)", "3D controller", 0x030200),
    "PSP_": ("AMD Platform Security Processor (PSP)", "Encryption controller", 0x108000),
    "MP2C": ("AMD Sensor Fusion Hub (MP2C)", "System peripheral", 0x088000),
    "SMB_": ("SMBus Controller (SMB)", "SMBus", 0x0C0500),
    "SDIO": ("SD Host Controller (SDIO)", "SD Host controller", 0x080500),
    "HDAS": ("HD Audio Controller (HDAS)", "Audio device", 0x040300),
    "HDEF": ("HD Audio Controller (HDEF)", "Audio device", 0x040300),
    "AZAL": ("HD Audio Controller (AZAL)", "Audio device", 0x040300),
    "CAVS": ("Intel cAVS Audio Controller (CAVS)", "Audio device", 0x040300),
    "HDAU": ("HDMI / DP Audio Controller (HDAU)", "Audio device", 0x040300),
    "XHCI": ("USB xHCI Host Controller (XHCI)", "USB controller", 0x0C0330),
    "XHC": ("USB xHCI Host Controller (XHC)", "USB controller", 0x0C0330),
    "XHC0": ("USB xHCI Host Controller (XHC0)", "USB controller", 0x0C0330),
    "XHC1": ("USB xHCI Host Controller (XHC1)", "USB controller", 0x0C0330),
    "XDCI": ("USB xDCI Device Controller (XDCI)", "USB controller", 0x0C03FE),
    "CNVW": ("Intel CNVi Wireless Controller (CNVW)", "Network controller", 0x028000),
    "GLAN": ("Intel Gigabit Ethernet (GLAN)", "Ethernet controller", 0x020000),
    "GIGE": ("Gigabit Ethernet Controller (GIGE)", "Ethernet controller", 0x020000),
    "IGBE": ("Intel Gigabit Ethernet (IGBE)", "Ethernet controller", 0x020000),
    "SAT0": ("SATA AHCI Controller (SAT0)", "SATA controller", 0x010601),
    "SATA": ("SATA AHCI Controller (SATA)", "SATA controller", 0x010601),
    "NVME": ("NVMe Storage Controller (NVME)", "Non-Volatile memory controller", 0x010802),
    "NVM0": ("NVMe Storage Controller (NVM0)", "Non-Volatile memory controller", 0x010802),
    "HECI": ("Intel Management Engine (HECI)", "Communication controller", 0x078000),
    "IMEI": ("Intel Management Engine (IMEI)", "Communication controller", 0x078000),
    "SBUS": ("SMBus Controller (SBUS)", "SMBus", 0x0C0500),
    "SMBU": ("SMBus Controller (SMBU)", "SMBus", 0x0C0500),
    "LPCB": ("LPC / eSPI Controller (LPCB)", "ISA bridge", 0x060100),
    "MCHC": ("Host Bridge (MCHC)", "Host bridge", 0x060000),
    "MC": ("Host Bridge (MC)", "Host bridge", 0x060000),
    "SRAM": ("Shared SRAM Controller (SRAM)", "RAM memory", 0x050000),
    "GNA0": ("Intel GNA Scoring Accelerator (GNA0)", "System peripheral", 0x088000),
    "PLMT": ("Intel Platform Monitoring Telemetry (PLMT)", "Signal processing controller", 0x118000),
    "DPTF": ("Intel Dynamic Tuning (DPTF)", "Signal processing controller", 0x118000),
    "B0D4": ("Intel Thermal Subsystem (B0D4)", "Signal processing controller", 0x118000),
    "SPI0": ("Serial IO SPI Controller (SPI0)", "Serial bus controller", 0x0C8000),
    "SPI1": ("Serial IO SPI Controller (SPI1)", "Serial bus controller", 0x0C8000),
    "I2C0": ("Serial IO I2C Controller 0 (I2C0)", "Serial bus controller", 0x0C8000),
    "I2C1": ("Serial IO I2C Controller 1 (I2C1)", "Serial bus controller", 0x0C8000),
    "I2C2": ("Serial IO I2C Controller 2 (I2C2)", "Serial bus controller", 0x0C8000),
    "I2C3": ("Serial IO I2C Controller 3 (I2C3)", "Serial bus controller", 0x0C8000),
    "THC0": ("Touch Host Controller 0 (THC0)", "Input device controller", 0x098000),
    "THC1": ("Touch Host Controller 1 (THC1)", "Input device controller", 0x098000),
}

_DSDT_BRIDGE_RE = re.compile(r"^(RP\d\d|PEG\d|GPP[0-9A-F]|GP1[78]|BRG\d|P0P\d|PC\d\d|PCI\d)$")


def extract_from_acpi_sources(
    acpi_sources: Sequence[Tuple[str, str]],
) -> List[PCICosmeticDevice]:
    """
    Extract PCI devices directly from decompiled DSDT/SSDT sources when
    Report.json is not loaded, by walking Device (...) nodes with _ADR under
    PCI0/PC00 root bridges.
    """
    adr_re = re.compile(r"\bName\s*\(\s*_ADR\s*,\s*(Zero|One|0x[0-9A-Fa-f]+|\d+)\s*\)")
    seen_paths: Set[str] = set()
    results: List[PCICosmeticDevice] = []

    for _, raw_src in acpi_sources or ():
        if not raw_src or not raw_src.strip():
            continue
        masked = xhub.mask(raw_src)
        tree = xhub.parse_tree(masked)
        xhub.resolve(tree, "\\")

        # Map each node path -> its parsed _ADR so we can build full PciRoot(...)/Pci(...) paths
        path_adr: Dict[str, int] = {}
        nodes_in_order = list(xhub.walk(tree))
        for node in nodes_in_order:
            if node.kind != "Device" or not node.path:
                continue
            body = masked[node.open : min(node.close, node.open + 350)]
            m = adr_re.search(body)
            if m:
                val = _parse_asl_int(m.group(1))
                if val is not None:
                    path_adr[node.path] = val

        for node in nodes_in_order:
            if node.kind != "Device" or not node.path:
                continue
            norm_path = normalize_acpi_path_for_asl(node.path)
            if not norm_path or norm_path in seen_paths:
                continue
            segs = norm_path.lstrip("\\").split(".")
            # Must sit under \_SB_.PCI0 or \_SB_.PC00 (depth 3 or 4)
            if len(segs) < 3 or len(segs) > 4:
                continue
            if segs[0] != "_SB_" or segs[1] not in ("PCI0", "PC00"):
                continue
            # Skip USB root hubs / ports
            if any(s in ("RHUB", "HUBN") for s in segs):
                continue

            leaf = segs[-1]
            # Skip pure root-port / host-bridge containers
            if _DSDT_BRIDGE_RE.match(leaf):
                continue
            # Require a valid PCI _ADR on this device
            adr_val = path_adr.get(node.path)
            if adr_val is None:
                continue
            dev_num = (adr_val >> 16) & 0xFFFF
            func_num = adr_val & 0xFFFF
            if dev_num > 0x1F or func_num > 0x7:
                continue

            # Build EFI PCI path from ancestors
            pci_hops = ["PciRoot(0x0)"]
            if len(segs) == 4:
                parent_path = node.path.rpartition(".")[0]
                p_adr = path_adr.get(parent_path)
                if p_adr is None:
                    continue
                pci_hops.append(f"Pci(0x{(p_adr >> 16) & 0x1F:x},0x{p_adr & 0x7:x})")
            pci_hops.append(f"Pci(0x{dev_num:x},0x{func_num:x})")
            dev_path = "/".join(pci_hops)

            if leaf in _DSDT_PCI_HINTS:
                label, dtype, ccode = _DSDT_PCI_HINTS[leaf]
            elif leaf == "PXSX" and len(segs) == 4:
                label, dtype, ccode = (f"PCIe Endpoint ({segs[2]}.{leaf})", "PCI Device", 0x000000)
            else:
                label, dtype, ccode = (f"ACPI PCI Device ({leaf})", "PCI Device", 0x000000)

            seen_paths.add(norm_path)
            results.append(
                PCICosmeticDevice(
                    name=label,
                    acpi_path=norm_path,
                    device_path=dev_path,
                    slot_name=slot_name_from_device_path(dev_path),
                    device_type=dtype,
                    class_code=ccode,
                    unsupported_in_macos=True,
                    source="dsdt",
                    enabled=True,
                )
            )

    assign_smart_slot_names(results)
    return results


_WIN_PCI_PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$devs = Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'PCI\*' }
$out = @()
foreach ($d in $devs) {
    $props = Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName @(
        'DEVPKEY_Device_BiosDeviceName',
        'DEVPKEY_Device_Address',
        'DEVPKEY_Device_Parent',
        'DEVPKEY_Device_CompatibleIds'
    )
    $map = @{}
    foreach ($p in $props) { $map[$p.KeyName] = $p.Data }
    $out += [PSCustomObject]@{
        Name       = $d.FriendlyName
        Class      = $d.Class
        InstanceId = $d.InstanceId
        BiosName   = $map['DEVPKEY_Device_BiosDeviceName']
        Address    = $map['DEVPKEY_Device_Address']
        Parent     = $map['DEVPKEY_Device_Parent']
        CompatIds  = @($map['DEVPKEY_Device_CompatibleIds'])
    }
}
$out | ConvertTo-Json -Depth 4 -Compress
"""


def _parse_class_code_from_compat_ids(compat_ids: Iterable[str]) -> int:
    for cid in compat_ids or ():
        m = re.search(r"PCI\\CC_([0-9A-Fa-f]{6})", str(cid), re.I)
        if m:
            return int(m.group(1), 16)
    for cid in compat_ids or ():
        m = re.search(r"PCI\\CC_([0-9A-Fa-f]{4})", str(cid), re.I)
        if m:
            return int(m.group(1), 16) << 8
    return 0


def _build_windows_efi_path(
    inst_id: str,
    by_id: Dict[str, Dict[str, Any]],
) -> Tuple[str, str]:
    """
    Walk parent chain of Windows PnP PCI devices up to ACPI root bridge (PNP0A03/PNP0A08)
    and return (device_path, slot_name) matching Hackintool's PCIDevice.swift.
    """
    pci_pairs: List[Tuple[int, int]] = []
    cur = inst_id
    visited: Set[str] = set()
    root_pnp = "PNP0A03"
    root_uid = 0

    while cur and cur not in visited:
        visited.add(cur)
        if cur.upper().startswith("ACPI\\"):
            m = re.match(r"^ACPI\\([^\\]+)\\([0-9A-Fa-f]+)", cur, re.I)
            if m:
                root_pnp = m.group(1).upper()
                try:
                    root_uid = int(m.group(2), 16)
                except ValueError:
                    root_uid = 0
            break
        node = by_id.get(cur)
        if not node:
            break
        addr = node.get("Address")
        if isinstance(addr, int):
            dev = (addr >> 16) & 0xFFFF
            fn = addr & 0xFFFF
            pci_pairs.append((dev, fn))
        cur = str(node.get("Parent") or "")

    pci_pairs.reverse()
    root_node = acpi_device_path(root_pnp, root_uid)
    if not pci_pairs:
        return root_node, f"Internal@{root_uid},0,0"
    dev_path = root_node + "/" + "/".join(f"Pci(0x{d:X},0x{f:X})" for d, f in pci_pairs)
    slot_name = f"Internal@{root_uid}," + "/".join(f"{d},{f}" for d, f in pci_pairs)
    return dev_path, slot_name


def scan_windows_pci_devices(
    supported_acpi_paths: Optional[Set[str]] = None,
    only_unsupported: bool = False,
) -> List[PCICosmeticDevice]:
    """
    Scan live PCI devices on Windows via built-in PowerShell Get-PnpDeviceProperty.
    Produces exact ACPI Path (BiosDeviceName), EFI DevicePath, AAPL,slot-name,
    Vendor/Device ID, and Class Code.
    """
    if os.name != "nt":
        return []

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _WIN_PCI_PS_SCRIPT],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=30,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    try:
        raw_items = json.loads(proc.stdout.strip())
    except json.JSONDecodeError:
        return []

    if isinstance(raw_items, dict):
        raw_items = [raw_items]
    if not isinstance(raw_items, list):
        return []

    by_id: Dict[str, Dict[str, Any]] = {}
    for item in raw_items:
        iid = str(item.get("InstanceId") or "")
        if iid:
            by_id[iid] = item

    supported_norm = {normalize_acpi_path_for_asl(p) for p in (supported_acpi_paths or set()) if p}
    devices: List[PCICosmeticDevice] = []
    seen_acpi: Set[str] = set()

    # Detect root PCI bus ACPI name (e.g. \_SB_.PC00 vs \_SB_.PCI0) from devices that have BiosName
    root_bus_acpi = "\\_SB_.PCI0"
    for item in raw_items:
        bn = normalize_acpi_path_for_asl(str(item.get("BiosName") or ""))
        if bn:
            segs = bn.lstrip("\\").split(".")
            if len(segs) >= 2:
                root_bus_acpi = "\\" + ".".join(segs[:2])
                break

    for item in raw_items:
        iid = str(item.get("InstanceId") or "")
        bios_name = str(item.get("BiosName") or "")
        ven_id, dev_id = parse_ven_dev_from_string(iid)
        class_code = _parse_class_code_from_compat_ids(item.get("CompatIds") or [])
        dev_type = class_code_to_device_type(class_code, fallback=str(item.get("Class") or "PCI Device"))
        dev_path, slot_name = _build_windows_efi_path(iid, by_id)
        name = _sanitize_asl_string(item.get("Name") or f"PCI Device {ven_id:04X}:{dev_id:04X}")

        norm_acpi = normalize_acpi_path_for_asl(bios_name)
        is_new_acpi = False
        new_dev_name = ""

        if not norm_acpi:
            # Handle direct root-bus endpoints missing from OEM DSDT (e.g. SRAM, SPIC, PLMT, Thermal)
            parent_id = str(item.get("Parent") or "").upper()
            pci_nodes = re.findall(r"Pci\(\s*(0x[0-9A-Fa-f]+|\d+)\s*,\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", dev_path, re.I)
            base_cls = (class_code >> 16) & 0xFF
            sub_cls = (class_code >> 8) & 0xFF
            # Only synthesize genuine direct root-bus non-bridge chipset endpoints (Parent must be ACPI\PNP0A0x)
            if (
                not parent_id.startswith("ACPI\\")
                or len(pci_nodes) != 1
                or (base_cls == 0x06 and sub_cls in (0x00, 0x01, 0x04))
                or base_cls == 0x03
                or ven_id in (0x1002, 0x10DE)
            ):
                continue
            d_num, f_num = int(pci_nodes[0][0], 0), int(pci_nodes[0][1], 0)
            if d_num == 0:
                continue
            name_low = name.lower()
            if "sram" in name_low or (base_cls == 0x05 and sub_cls == 0x00):
                new_dev_name = "SRAM"
            elif "spi" in name_low or (base_cls == 0x0C and sub_cls == 0x80):
                new_dev_name = "SPIC"
            elif "platform monitoring" in name_low or "telemetry" in name_low or (base_cls == 0x11 and sub_cls == 0x80):
                new_dev_name = "PLMT"
            else:
                new_dev_name = f"P{d_num:02X}{f_num:X}"[:4]
            norm_acpi = f"{root_bus_acpi}.{new_dev_name}"
            is_new_acpi = True

        if not norm_acpi or norm_acpi in seen_acpi:
            continue
        seen_acpi.add(norm_acpi)

        # Heuristic for macOS-unsupported PCI devices when no report is loaded
        base_cls = (class_code >> 16) & 0xFF
        is_unsupported = False
        if supported_norm:
            is_unsupported = norm_acpi not in supported_norm
        else:
            if ven_id == PCIVendor.NVIDIA and base_cls == 0x03:
                is_unsupported = True
            elif base_cls in (0x05, 0x07, 0x08, 0x0D, 0x10, 0x11):
                is_unsupported = True

        if only_unsupported and not is_unsupported:
            continue

        devices.append(
            PCICosmeticDevice(
                name=name,
                acpi_path=norm_acpi,
                device_path=dev_path,
                slot_name=slot_name,
                device_type=_sanitize_asl_string(dev_type),
                vendor_id=ven_id,
                device_id=dev_id,
                class_code=class_code,
                unsupported_in_macos=is_unsupported,
                source="windows_pnp",
                enabled=(True if not only_unsupported else is_unsupported),
                injection_mode=("acpi_new" if is_new_acpi else "acpi_dsm"),
                target_device_name=new_dev_name,
            )
        )

    devices.sort(key=lambda d: (not d.unsupported_in_macos, d.acpi_path))
    return devices


# ---------------------------------------------------------------------------
# SSDT-PCICOSM ASL Generator
# ---------------------------------------------------------------------------

def _parse_spoof_device_id(raw: str) -> Optional[int]:
    """Parse a 16-bit PCI device-id like '43A0', '0x43A0', or '14E4-43A0' -> 0x43A0."""
    s = (raw or "").strip().upper()
    if not s:
        return None
    if "-" in s:
        s = s.split("-")[-1].strip()
    elif ":" in s:
        s = s.split(":")[-1].strip()
    s = s.removeprefix("0X")
    if not re.fullmatch(r"[0-9A-F]{1,4}", s):
        return None
    return int(s, 16)


def _u32_le_bytes_asl(val: int) -> str:
    b = int(val & 0xFFFFFFFF).to_bytes(4, "little")
    return ", ".join(f"0x{x:02X}" for x in b)


def _apple_short_name(dtype: str, model: str, fallback: str = "") -> str:
    """Return Apple-style 4-char PCI 'name' for _DSM (matches Andresha SSDT.aml convention)."""
    if fallback:
        return fallback
    dt = (dtype or "").lower()
    ml = (model or "").lower()
    if "nvme" in dt or "non-volatile" in dt:
        return "NVME"
    if "audio" in dt:
        return "HDAU" if ("hdmi" in ml or "dp" in ml or "navi" in ml or "radeon" in ml or "nvidia" in ml) else "HDEF"
    if "ethernet" in dt:
        return "GIGE"
    if "airport" in dt or "wireless" in dt or "network" in dt:
        return "ARPT"
    if "display" in dt or "gpu" in dt or "vga" in dt:
        return "GFX0"
    if "imei" in dt or "communication" in dt:
        return "IMEI"
    if "smbus" in dt:
        return "SBUS"
    if "spi" in dt or "serial bus" in dt:
        return "SPIC"
    if "sram" in dt or "ram" in dt:
        return "SRAM"
    if "gaussian" in dt or "gna" in ml:
        return "GNA0"
    if "thermal" in dt or "signal" in dt:
        return "THRM"
    if "usb" in dt:
        return "XHCI"
    if "card reader" in dt or "sd" in dt:
        return "SDHC"
    return ""


def _render_dsm_block(
    cond: str,
    slot: str,
    dtype: str,
    model: str,
    indent: str = "        ",
    layout_id: Optional[int] = None,
    spoof_device_id: str = "",
    spoof_name: str = "",
    apple_nvme_spoof: bool = False,
) -> List[str]:
    eff_slot = "Built-In" if apple_nvme_spoof else slot
    entries: List[Tuple[str, List[str]]] = [
        ("AAPL,slot-name", [f'"{eff_slot}"']),
        ("device_type", [f'"{dtype}"']),
        ("model", [f'"{model}"']),
    ]
    eff_name = spoof_name or _apple_short_name(dtype, model)
    if eff_name:
        entries.append(("name", [f'"{_sanitize_asl_string(eff_name)}"']))
    if layout_id is not None and int(layout_id) > 0:
        entries.append(("layout-id", [_u32_le_bytes_asl(int(layout_id))]))
    if (
        (layout_id is not None and int(layout_id) > 0)
        or ("audio" in (dtype or "").lower() and "hdmi" not in (model or "").lower() and "dp" not in (model or "").lower())
        or ("nvme" in (dtype or "").lower() or "non-volatile" in (dtype or "").lower())
    ):
        entries.append(("built-in", ["0x00"]))
    if apple_nvme_spoof:
        entries.append(("io-device-location", ['"SSD"']))
        if not spoof_device_id:
            entries.append(("vendor-id", [_u32_le_bytes_asl(0x144D)]))
            entries.append(("device-id", [_u32_le_bytes_asl(0xA804)]))
    dev_id_int = _parse_spoof_device_id(spoof_device_id)
    if dev_id_int is not None:
        entries.append(("device-id", [_u32_le_bytes_asl(dev_id_int)]))

    pkg_cnt = len(entries) * 2
    out = [
        f"{indent}Method (_DSM, 4, NotSerialized)",
        f"{indent}{{",
        f"{indent}    If ({cond})",
        f"{indent}    {{",
        f'{indent}        If (LEqual (Arg0, ToUUID ("{APPLE_DSM_UUID}")))',
        f"{indent}        {{",
        f"{indent}            If (LEqual (Arg2, Zero))",
        f"{indent}            {{",
        f"{indent}                Return (Buffer (One)",
        f"{indent}                {{",
        f"{indent}                     0x03",
        f"{indent}                }})",
        f"{indent}            }}",
        "",
        f"{indent}            Return (Package (0x{pkg_cnt:02X})",
        f"{indent}            {{",
    ]
    for idx_e, (kname, buf_lines) in enumerate(entries):
        is_last = idx_e == len(entries) - 1
        if kname == "built-in":
            buf_hdr = "Buffer (One)"
        elif kname in ("layout-id", "device-id", "vendor-id"):
            buf_hdr = "Buffer (0x04)"
        else:
            buf_hdr = "Buffer ()"
        comma = "" if is_last else ","
        out.append(f'{indent}                "{kname}",')
        out.append(f"{indent}                {buf_hdr}")
        out.append(f"{indent}                {{")
        for bl in buf_lines:
            out.append(f"{indent}                    {bl}")
        out.append(f"{indent}                }}{comma}")
    out.extend([
        f"{indent}            }})",
        f"{indent}        }}",
        f"{indent}    }}",
        "",
        f"{indent}    Return (Zero)",
        f"{indent}}}",
    ])
    return out


def _render_darwin_sta(cond: str, darwin_ret: str, other_ret: str, indent: str = "            ") -> List[str]:
    return [
        f"{indent}Method (_STA, 0, NotSerialized)",
        f"{indent}{{",
        f"{indent}    If ({cond})",
        f"{indent}    {{",
        f"{indent}        Return ({darwin_ret})",
        f"{indent}    }}",
        f"{indent}    Else",
        f"{indent}    {{",
        f"{indent}        Return ({other_ret})",
        f"{indent}    }}",
        f"{indent}}}",
    ]


def generate_pci_cosmetic_dsl(
    devices: Sequence[PCICosmeticDevice],
    oem_id: str = "OCXH",
    table_id: str = "PCICOSM",
    darwin_check: str = "osi",
    brand_prefix: str = "",
    apple_nvme_label: bool = False,
) -> Tuple[Optional[str], List[PCICosmeticDevice], List[str]]:
    """
    Generate a clean, 100% Full-SSDT SSDT-PCICOSM.dsl with ZERO _DSM->XDSM renames:
      - `acpi_dsm`: direct Scope (path) { Method (_DSM) ... }
      - `acpi_replace`: Darwin-only disable OEM (_STA=0) + clean replacement Device at same _ADR
      - `acpi_child`: clean Child Endpoint Device at _ADR 0x00 under PCIe/SMBus bridge
    Returns (dsl_text_or_None, included_devices, warnings).
    """
    included: List[PCICosmeticDevice] = []
    warnings: List[str] = []

    for dev in devices:
        if not dev.enabled:
            continue
        if dev.injection_mode == "device_properties":
            continue  # Handled safely via config.plist DeviceProperties, never written to SSDT
        if not dev.can_enable:
            warnings.append(f"Skipped {dev.acpi_path} ({dev.name}): {dev.conflict_reason}")
            continue
        norm = normalize_acpi_path_for_asl(dev.acpi_path)
        if not norm:
            warnings.append(f"Skipped {dev.name}: invalid ACPI path '{dev.acpi_path}'")
            continue
        included.append(dev)

    if not included:
        return None, [], warnings

    safe_oem = re.sub(r"[^A-Za-z0-9]", "", oem_id)[:6] or "OCXH"
    safe_tbl = re.sub(r"[^A-Za-z0-9]", "", table_id)[:8] or "PCICOSM"
    use_osdw = darwin_check == "osdw"

    lines: List[str] = [
        "/*",
        " * SSDT-PCICOSM - 100% Full-SSDT PCI Cosmetic Properties for macOS",
        " * Generated by OpCore XHUB Studio (Replacement Device + Child Endpoint pattern)",
        " * Zero _DSM->XDSM bridge renames & zero DeviceProperties clutter.",
        " */",
        f'DefinitionBlock ("", "SSDT", 2, "{safe_oem}", "{safe_tbl}", 0x00000000)',
        "{",
    ]

    if use_osdw:
        lines.append("    External (OSDW, MethodObj)")

    ext_dev_set: List[str] = []
    ext_mth_set: List[str] = []

    def _add_ext(p: str) -> None:
        clean_p = p.lstrip("\\")
        if clean_p and clean_p not in ext_dev_set:
            ext_dev_set.append(clean_p)

    def _add_ext_mth(p: str) -> None:
        clean_p = p.lstrip("\\")
        if clean_p and clean_p not in ext_mth_set:
            ext_mth_set.append(clean_p)

    gpu_switch_groups: Dict[str, List[PCICosmeticDevice]] = {}

    for dev in included:
        if dev.injection_mode == "acpi_replace":
            parent_p, _, _ = dev.acpi_path.rpartition(".")
            _add_ext(parent_p)
            _add_ext(dev.acpi_path)
        elif dev.injection_mode == "acpi_new":
            parent_p, _, _ = dev.acpi_path.rpartition(".")
            _add_ext(parent_p)
        elif dev.injection_mode == "acpi_xhci_dsm":
            _add_ext(dev.acpi_path)
            _add_ext_mth(f"{dev.acpi_path}.XDSM")
        elif dev.injection_mode == "acpi_gpu_switch":
            # Strip leaf (GFX0/HDAU) + any synthetic BRG* bridges to find real DSDT external base scope
            segs = dev.acpi_path.lstrip("\\").split(".")
            cut = len(segs) - 1
            while cut > 2 and re.match(r"^BRG\d+$", segs[cut - 1]):
                cut -= 1
            base_scope = "\\" + ".".join(segs[:cut])
            _add_ext(base_scope)
            gpu_switch_groups.setdefault(base_scope, []).append(dev)
        else:
            _add_ext(dev.acpi_path)

    for ext_path in ext_dev_set:
        lines.append(f"    External ({ext_path}, DeviceObj)")
    for ext_mth in ext_mth_set:
        lines.append(f"    External ({ext_mth}, MethodObj)")

    lines.append("")

    cond = "OSDW ()" if use_osdw else '_OSI ("Darwin")'
    clean_prefix = _sanitize_asl_string(brand_prefix or "").strip()

    def _is_nvme_device(dev_obj: PCICosmeticDevice, raw_model: str = "") -> bool:
        return (
            (dev_obj.class_code >> 8) == 0x0108
            or "nvme" in (dev_obj.device_type or "").lower()
            or "non-volatile" in (dev_obj.device_type or "").lower()
            or "nvme" in (raw_model or dev_obj.name or "").lower()
        )

    def _apply_cosmetic_model(raw_model: str, dev_obj: PCICosmeticDevice) -> str:
        if apple_nvme_label and _is_nvme_device(dev_obj, raw_model):
            return "Apple SSD Controller"
        if clean_prefix and not raw_model.lower().startswith(clean_prefix.lower()):
            return _sanitize_asl_string(f"{clean_prefix} {raw_model}")
        return raw_model

    for dev in included:
        if dev.injection_mode == "acpi_gpu_switch":
            continue  # Emitted grouped below
        slot = _sanitize_asl_string(dev.slot_name or "Built-In")
        dtype = _sanitize_asl_string(dev.device_type or "PCI Device")
        model = _apply_cosmetic_model(_sanitize_asl_string(dev.name or "PCI Device"), dev)
        is_nvme_dev = _is_nvme_device(dev, dev.name or "")
        ven_str = f" [{dev.vendor_id:04X}:{dev.device_id:04X}]" if dev.vendor_id else ""

        if dev.injection_mode == "acpi_dsm":
            lines.extend([
                f"    // {model}{ven_str} ({dev.device_path or dev.acpi_path})",
                f"    Scope ({dev.acpi_path})",
                "    {",
            ])
            lines.extend(
                _render_dsm_block(
                    cond, slot, dtype, model, indent="        ",
                    layout_id=dev.layout_id, spoof_device_id=dev.spoof_device_id,
                    apple_nvme_spoof=(apple_nvme_label and is_nvme_dev),
                )
            )
            lines.extend(["    }", ""])

        elif dev.injection_mode == "acpi_xhci_dsm":
            lines.extend([
                f"    // {model}{ven_str} (XHCI protected: _DSM->XDSM keeps SSDT-XHUB alive)",
                f"    Scope ({dev.acpi_path})",
                "    {",
                "        Method (_DSM, 4, NotSerialized)",
                "        {",
                f"            If ({cond})",
                "            {",
                '                If (LEqual (Arg0, ToUUID ("a0b5b7c6-1318-441c-b0c9-fe695eaf949b")))',
                "                {",
                "                    If (LEqual (Arg2, Zero))",
                "                    {",
                "                        Return (Buffer (One) { 0x03 })",
                "                    }",
                "                    Return (Package (0x06)",
                "                    {",
                f'                        "AAPL,slot-name", Buffer () {{ "{slot}" }},',
                f'                        "device_type", Buffer () {{ "{dtype}" }},',
                f'                        "model", Buffer () {{ "{model}" }}',
                "                    })",
                "                }",
                "            }",
                "            If (CondRefOf (XDSM))",
                "            {",
                "                Return (XDSM (Arg0, Arg1, Arg2, Arg3))",
                "            }",
                "            Return (Buffer (One) { 0x00 })",
                "        }",
                "    }",
                "",
            ])

        elif dev.injection_mode == "acpi_child":
            child_name = dev.target_device_name or "DEV0"
            lines.extend([
                f"    // {model}{ven_str} -> Child Endpoint {child_name} (bridge protected)",
                f"    Scope ({dev.acpi_path})",
                "    {",
                f"        Device ({child_name})",
                "        {",
                "            Name (_ADR, Zero)",
            ])
            lines.extend(_render_darwin_sta(cond, "0x0F", "Zero", indent="            "))
            lines.append("")
            lines.extend(
                _render_dsm_block(
                    cond, slot, dtype, model, indent="            ",
                    layout_id=dev.layout_id, spoof_device_id=dev.spoof_device_id,
                    apple_nvme_spoof=(apple_nvme_label and is_nvme_dev),
                )
            )
            lines.extend(["        }", "    }", ""])

        elif dev.injection_mode == "acpi_new":
            parent_p, _, leaf_n = dev.acpi_path.rpartition(".")
            new_name = dev.target_device_name or leaf_n or "COSM"
            pci_adr = _pci_adr_from_device_path(dev.device_path) or 0
            lines.extend([
                f"    // {model}{ven_str} -> Full SSDT New Device ({new_name} @ 0x{pci_adr:08X})",
                f"    Scope ({parent_p})",
                "    {",
                f"        Device ({new_name})",
                "        {",
                f"            Name (_ADR, 0x{pci_adr:08X})",
            ])
            lines.extend(_render_darwin_sta(cond, "0x0F", "Zero", indent="            "))
            lines.append("")
            lines.extend(
                _render_dsm_block(
                    cond, slot, dtype, model, indent="            ",
                    layout_id=dev.layout_id, spoof_device_id=dev.spoof_device_id,
                    apple_nvme_spoof=(apple_nvme_label and is_nvme_dev),
                )
            )
            lines.extend(["        }", "    }", ""])

        elif dev.injection_mode == "acpi_replace":
            parent_p, _, oem_leaf = dev.acpi_path.rpartition(".")
            repl_name = dev.target_device_name or "COSM"
            pci_adr = _pci_adr_from_device_path(dev.device_path) or 0
            is_sata_repl = repl_name in ("SATA", "SATX") or (dev.class_code >> 8) == 0x0106
            is_smbus_repl = (
                repl_name in ("SBUX", "SMBU", "SBUS")
                or oem_leaf.upper().rstrip("_") in ("SBUS", "SMBU")
                or (dev.class_code >> 8) == 0x0C05
            )
            # Only apply Intel AHCI spoof (pci8086,a182) when vendor is confirmed Intel 0x8086
            sata_spoof_name = "pci8086,a182" if (is_sata_repl and dev.vendor_id == PCIVendor.INTEL) else ""
            lines.extend([
                f"    // {model}{ven_str} -> Darwin-only Replacement ({oem_leaf} -> {repl_name})",
                f"    Scope ({dev.acpi_path})",
                "    {",
            ])
            lines.extend(_render_darwin_sta(cond, "Zero", "0x0F", indent="        "))
            lines.extend([
                "    }",
                "",
                f"    Scope ({parent_p})",
                "    {",
                f"        Device ({repl_name})",
                "        {",
                f"            Name (_ADR, 0x{pci_adr:08X})",
            ])
            lines.extend(_render_darwin_sta(cond, "0x0F", "Zero", indent="            "))
            lines.append("")
            lines.extend(
                _render_dsm_block(
                    cond, slot, dtype, model, indent="            ",
                    layout_id=dev.layout_id, spoof_device_id=dev.spoof_device_id,
                    spoof_name=sata_spoof_name,
                )
            )
            if is_sata_repl:
                lines.append("")
                for prt_i in range(6):
                    adr_hex = f"0x{prt_i:04X}FFFF" if prt_i > 0 else "0xFFFF"
                    lines.extend([
                        f"            Device (PRT{prt_i})",
                        "            {",
                        f"                Name (_ADR, {adr_hex})",
                        '                Name (_CID, "hdd-power-off")',
                        "            }",
                    ])
            if is_smbus_repl:
                lines.extend([
                    "",
                    "            // Native AppleSMBusPCI / AppleSMBusController child device",
                    "            Device (BUS0)",
                    "            {",
                    '                Name (_CID, "smbus")',
                    "                Name (_ADR, Zero)",
                    "                Device (DVL0)",
                    "                {",
                    "                    Name (_ADR, 0x57)",
                    '                    Name (_CID, "diagsvault")',
                    "                    Method (_DSM, 4, NotSerialized)",
                    "                    {",
                    "                        If (!Arg2)",
                    "                        {",
                    "                            Return (Buffer (One) { 0x03 })",
                    "                        }",
                    '                        Return (Package (0x02) { "address", 0x57 })',
                    "                    }",
                    "                }",
                    "            }",
                ])
            lines.extend(["        }", "    }", ""])

    # Emit grouped GPU PCIe Switch devices (e.g. PEG1.PEGP -> BRG0 -> GFX0 + HDAU, or AMD GPP8 -> BRG0 -> BRG1 -> GFX0 + HDAU)
    for base_scope, gdevs in gpu_switch_groups.items():
        base_segs = base_scope.lstrip("\\").split(".")
        first_segs = gdevs[0].acpi_path.lstrip("\\").split(".")
        brg_chain = [s for s in first_segs[len(base_segs):-1] if re.match(r"^BRG\d+$", s)]
        lines.append(f"    // Discrete GPU & HDMI/DP Audio under {base_scope}")
        lines.append(f"    Scope ({base_scope})")
        lines.append("    {")
        ind = "        "
        for bname in brg_chain:
            lines.extend([
                f"{ind}Device ({bname})",
                f"{ind}{{",
                f"{ind}    Name (_ADR, Zero)",
            ])
            lines.extend(_render_darwin_sta(cond, "0x0F", "Zero", indent=ind + "    "))
            lines.append("")
            ind += "    "
        for d in gdevs:
            slot = _sanitize_asl_string(d.slot_name or "Slot-1")
            dtype = _sanitize_asl_string(d.device_type or "gpu-controller")
            model = _sanitize_asl_string(d.name or "Discrete GPU")
            dname = d.target_device_name or ("HDAU" if "audio" in dtype.lower() else "GFX0")
            adr_str = "One" if dname == "HDAU" else "Zero"
            lines.extend([
                f"{ind}Device ({dname})",
                f"{ind}{{",
                f"{ind}    Name (_ADR, {adr_str})",
            ])
            lines.extend(_render_darwin_sta(cond, "0x0F", "Zero", indent=ind + "    "))
            lines.append("")
            lines.extend(
                _render_dsm_block(
                    cond, slot, dtype, model, indent=ind + "    ",
                    layout_id=d.layout_id, spoof_device_id=d.spoof_device_id,
                )
            )
            lines.append(f"{ind}}}")
        for _ in reversed(brg_chain):
            ind = ind[:-4]
            lines.append(f"{ind}}}")
        lines.extend(["    }", ""])

    lines.append("}")
    lines.append("")
    return "\n".join(lines), included, warnings


def build_dsm_rename_patches(devices: Sequence[PCICosmeticDevice]) -> List[Dict[str, Any]]:
    """
    Emit ONLY surgical single-device _DSM -> XDSM rename for protected XHCI USB controllers
    (so XHCI stays enabled for SSDT-XHUB while getting Full-SSDT cosmetic properties).
    Zero bridge renames (PEG0/PEG1/RPxx/LPCB are NEVER touched).
    """
    patches: List[Dict[str, Any]] = []
    seen_bases: Set[str] = set()
    for dev in devices:
        if not dev.enabled or dev.injection_mode != "acpi_xhci_dsm":
            continue
        # Convert \_SB_.PC00.XHCI -> \_SB.PC00.XHCI (OpenCore Base path format)
        segs = [s.rstrip("_") for s in dev.acpi_path.lstrip("\\").split(".") if s]
        base = "\\" + ".".join(segs)
        if base in seen_bases:
            continue
        seen_bases.add(base)
        patches.append({
            "Base": base,
            "BaseSkip": 0,
            "Comment": f"PCI Cosmetic: Rename {segs[-1]}._DSM to XDSM (preserves SSDT-XHUB)",
            "Count": 1,
            "Enabled": True,
            "Find": b"_DSM",
            "Limit": 0,
            "Mask": b"",
            "OemTableId": b"",
            "Replace": b"XDSM",
            "ReplaceMask": b"",
            "Skip": 0,
            "TableLength": 0,
            "TableSignature": b"DSDT",
        })
    return patches


def inject_cosmetic_device_properties(
    config_data: Dict[str, Any],
    devices: Sequence[PCICosmeticDevice],
) -> List[str]:
    """
    Non-destructively inject cosmetic properties (AAPL,slot-name, device_type, model)
    into config.plist -> DeviceProperties -> Add for all enabled devices routed to
    `device_properties` fallback (e.g. devices that already have Method (_DSM) in DSDT).
    Uses setdefault so existing functional properties (layout-id, ig-platform-id, built-in)
    are NEVER overwritten!
    """
    dp_add = config_data.setdefault("DeviceProperties", {}).setdefault("Add", {})
    injected_paths: List[str] = []

    for dev in devices:
        if not dev.enabled or dev.injection_mode != "device_properties":
            continue
        path = (dev.device_path or "").strip()
        if not path:
            continue
        entry = dp_add.setdefault(path, {})
        if not isinstance(entry, dict):
            continue
        entry.setdefault("AAPL,slot-name", _sanitize_asl_string(dev.slot_name or "Internal@0,0,0"))
        entry.setdefault("device_type", _sanitize_asl_string(dev.device_type or "PCI Device"))
        entry.setdefault("model", _sanitize_asl_string(dev.name or "PCI Device"))
        injected_paths.append(path)

    return injected_paths
