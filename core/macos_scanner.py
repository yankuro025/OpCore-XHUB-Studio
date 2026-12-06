"""
macos_scanner.py - Live hardware scanner for macOS (no sudo required).
Queries sysctl, ioreg (IOPCIDevice / AppleSmartBattery / IODeviceTree),
and system_profiler to build a ReportValidator-compliant Report.json
directly from the running macOS system.
"""
from __future__ import annotations

import json
import plistlib
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from Scripts.datasets import chipset_data, gpu_data


def _run_cmd(args: List[str], timeout: int = 15) -> bytes:
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=timeout)
    except Exception:
        return b""


def _sysctl(key: str) -> str:
    raw = _run_cmd(["sysctl", "-n", key], timeout=5)
    return raw.decode("utf-8", errors="replace").strip()


def _le_hex(raw: Any, nbytes: int) -> str:
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < nbytes:
        return ""
    val = int.from_bytes(raw[:nbytes], "little")
    return f"{val:0{nbytes * 2}X}"


def _decode_str(raw: Any) -> str:
    if isinstance(raw, (bytes, bytearray)):
        return raw.rstrip(b"\x00").decode("utf-8", errors="replace").strip()
    if isinstance(raw, str):
        return raw.strip()
    return ""


def _parse_acpi_and_pci_path(acpi_raw: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Convert macOS ioreg acpi-path such as:
      'IOACPIPlane:/_SB/PC00@0/PEG1@10000/PEGP@0/BRG0@0/GFX0@0'
    into:
      acpi_path = '\\_SB.PC00.PEG1.PEGP.BRG0.GFX0'
      pci_path  = 'PciRoot(0x0)/Pci(0x1,0x0)/Pci(0x0,0x0)/Pci(0x0,0x0)/Pci(0x0,0x0)'
    """
    if not acpi_raw:
        return None, None
    s = acpi_raw.strip()
    if ":/" in s:
        s = s.split(":/", 1)[1]
    parts = [p for p in s.strip("/").split("/") if p]
    if not parts or not parts[0].upper().startswith("_SB"):
        return None, None

    acpi_segs: List[str] = ["_SB"]
    pci_segs: List[str] = []

    for idx, seg in enumerate(parts[1:]):
        if "@" in seg:
            name, addr_s = seg.split("@", 1)
        else:
            name, addr_s = seg, ""
        clean_name = re.sub(r"[^A-Z0-9_]", "", name.upper())
        if not clean_name:
            continue
        acpi_segs.append(clean_name)

        if idx == 0:
            # Host bridge e.g. PC00@0 / PCI0@0
            try:
                root_idx = int(addr_s, 16) if addr_s else 0
            except ValueError:
                root_idx = 0
            pci_segs.append(f"PciRoot(0x{root_idx:x})")
        else:
            try:
                addr = int(addr_s, 16) if addr_s else 0
            except ValueError:
                addr = 0
            dev = (addr >> 16) & 0x1F
            func = addr & 0x7
            pci_segs.append(f"Pci(0x{dev:x},0x{func:x})")

    acpi_path = "\\" + ".".join(acpi_segs) if len(acpi_segs) >= 2 else None
    pci_path = "/".join(pci_segs) if len(pci_segs) >= 2 else None
    return acpi_path, pci_path


def _guess_intel_codename(brand: str, is_laptop: bool) -> str:
    b = brand.upper()
    if "ULTRA" in b and "2" in b:
        return "Arrow Lake-H" if is_laptop else "Arrow Lake-S"
    if "ULTRA" in b:
        return "Meteor Lake-H" if is_laptop else "Meteor Lake-H"
    if "14TH GEN" in b or re.search(r"I[3579]-14\d{3}", b):
        return "Raptor Lake-H" if is_laptop else "Raptor Lake-S"
    if "13TH GEN" in b or re.search(r"I[3579]-13\d{3}", b):
        return "Raptor Lake-H" if is_laptop else "Raptor Lake-S"
    if "12TH GEN" in b or re.search(r"I[3579]-12\d{3}", b):
        return "Alder Lake-H" if is_laptop else "Alder Lake-S"
    if "11TH GEN" in b or re.search(r"I[3579]-11\d{3}", b):
        return "Tiger Lake-H" if is_laptop else "Rocket Lake-S"
    if "10TH GEN" in b or re.search(r"I[3579]-10\d{3}", b):
        return "Comet Lake-H" if is_laptop else "Comet Lake-S"
    if re.search(r"I[3579]-[89]\d{3}", b):
        return "Coffee Lake-H" if is_laptop else "Coffee Lake-S"
    if re.search(r"I[3579]-7\d{3}", b):
        return "Kaby Lake-H" if is_laptop else "Kaby Lake"
    if re.search(r"I[3579]-6\d{3}", b):
        return "Skylake"
    if re.search(r"I[3579]-5\d{3}", b):
        return "Broadwell"
    if re.search(r"I[3579]-4\d{3}", b):
        return "Haswell"
    if re.search(r"I[3579]-3\d{3}", b):
        return "Ivy Bridge"
    if re.search(r"I[3579]-2\d{3}", b):
        return "Sandy Bridge"
    return "Comet Lake-H" if is_laptop else "Comet Lake-S"


def _guess_amd_codename(brand: str, is_laptop: bool) -> str:
    b = brand.upper()
    if re.search(r"9\d{3}", b):
        return "Strix Point" if is_laptop else "Granite Ridge"
    if re.search(r"8\d{3}", b):
        return "Hawk Point" if is_laptop else "Phoenix"
    if re.search(r"7\d{3}", b):
        return "Phoenix" if is_laptop else "Raphael"
    if re.search(r"6\d{3}", b):
        return "Rembrandt"
    if re.search(r"5\d{3}", b):
        return "Cezanne" if is_laptop else "Vermeer"
    if re.search(r"4\d{3}", b):
        return "Renoir"
    if re.search(r"3\d{3}", b):
        return "Picasso" if is_laptop else "Matisse"
    if re.search(r"2\d{3}", b):
        return "Raven Ridge" if is_laptop else "Pinnacle Ridge"
    return "Vermeer"


def _lookup_gpu_codename(vendor: str, dev_id_str: str, model: str) -> str:
    """Lookup GPU codename from OpCore's gpu_data.py when possible."""
    try:
        for attr in dir(gpu_data):
            obj = getattr(gpu_data, attr)
            if isinstance(obj, dict):
                for codename, ids in obj.items():
                    if isinstance(ids, (list, tuple, set)) and dev_id_str in ids:
                        return str(codename)
                    if isinstance(ids, dict) and dev_id_str in ids:
                        return str(codename)
    except Exception:
        pass
    m = model.upper()
    if vendor == "AMD":
        if "6600" in m or "6650" in m:
            return "Navi 23"
        if "6800" in m or "6900" in m or "6950" in m:
            return "Navi 21"
        if "6700" in m or "6750" in m:
            return "Navi 22"
        if "5700" in m or "5600" in m:
            return "Navi 10"
        if "5500" in m:
            return "Navi 14"
        if "RX 580" in m or "RX 570" in m or "RX 590" in m or "RX 480" in m:
            return "Polaris 20"
        return "Navi 23"
    if vendor == "Intel":
        return "UHD Graphics"
    return "Unknown"


def _detect_chipset(pci_entries: List[Dict[str, Any]], is_amd: bool) -> str:
    known_chipsets = (
        getattr(chipset_data, "AMDChipsets", [])
        if is_amd
        else getattr(chipset_data, "IntelChipsets", [])
    )
    # Inspect LPC/eSPI bridge (class 060100) or system devices for known chipset token
    all_models = " ".join(e["model"] for e in pci_entries if e.get("model"))
    for cs in sorted(known_chipsets, key=len, reverse=True):
        if cs and re.search(rf"\b{re.escape(cs)}\b", all_models, re.I):
            return cs
    # Fallback by common Intel/AMD LPC/PCH PCI device IDs
    lpc_map = {
        "8086-7A84": "Z690",
        "8086-7A85": "H670",
        "8086-7A86": "B660",
        "8086-7A87": "H610",
        "8086-7A04": "Z790",
        "8086-7A05": "H770",
        "8086-7A06": "B760",
        "8086-4385": "Z590",
        "8086-4384": "B560",
        "8086-0685": "Z490",
        "8086-A305": "Z390",
        "8086-A2C9": "Z370",
    }
    for e in pci_entries:
        if e["dev_id"] in lpc_map:
            return lpc_map[e["dev_id"]]
    return "B550" if is_amd else "Z690"


def _detect_is_laptop(hw_sp: Dict[str, Any]) -> bool:
    batt = _run_cmd(["ioreg", "-r", "-c", "AppleSmartBattery", "-d", "1"], timeout=5)
    if b"AppleSmartBattery" in batt:
        return True
    model_id = str(hw_sp.get("machine_model", "")).lower()
    if "macbook" in model_id:
        return True
    return False


def _unique_name(target: Dict[str, Any], base_name: str) -> str:
    name = base_name.strip() or "Unknown PCI Device"
    if name not in target:
        return name
    i = 2
    while f"{name} #{i}" in target:
        i += 1
    return f"{name} #{i}"


def scan_macos_hardware_report(output_path: Optional[Path] = None) -> Dict[str, Any]:
    """
    Scan the live macOS machine and return a ReportValidator-compliant dict.
    If output_path is provided, writes the JSON file there as well.
    """
    if sys.platform != "darwin":
        raise RuntimeError("Live macOS hardware scan is only supported on macOS.")

    # 1. system_profiler hardware overview
    hw_sp: Dict[str, Any] = {}
    sp_raw = _run_cmd(["system_profiler", "SPHardwareDataType", "-json"], timeout=15)
    if sp_raw:
        try:
            sp_json = json.loads(sp_raw.decode("utf-8", errors="replace"))
            items = sp_json.get("SPHardwareDataType", [])
            if items and isinstance(items[0], dict):
                hw_sp = items[0]
        except Exception:
            pass

    is_laptop = _detect_is_laptop(hw_sp)
    platform = "Laptop" if is_laptop else "Desktop"

    # 2. CPU info via sysctl
    cpu_brand = _sysctl("machdep.cpu.brand_string") or hw_sp.get("cpu_type") or "Intel Processor"
    cpu_vendor_raw = _sysctl("machdep.cpu.vendor")
    if "AMD" in cpu_vendor_raw.upper() or "AMD" in cpu_brand.upper() or "RYZEN" in cpu_brand.upper():
        cpu_mfg = "AMD"
        cpu_codename = _guess_amd_codename(cpu_brand, is_laptop)
    else:
        cpu_mfg = "Intel"
        cpu_codename = _guess_intel_codename(cpu_brand, is_laptop)

    phys_cores = _sysctl("hw.physicalcpu") or "4"
    if not phys_cores.isdigit():
        phys_cores = "4"

    feats_raw = f"{_sysctl('machdep.cpu.features')} {_sysctl('machdep.cpu.leaf7_features')}".upper()
    simd_list = [f for f in ("SSE", "SSE2", "SSE3", "SSSE3", "SSE4.1", "SSE4.2", "AVX", "AVX2") if f in feats_raw]
    simd_str = ", ".join(simd_list) if simd_list else "SSE, SSE2, SSE3, SSSE3, SSE4.1, SSE4.2"

    # 3. Live PCI devices via ioreg
    pci_raw = _run_cmd(["ioreg", "-r", "-c", "IOPCIDevice", "-d", "1", "-a"], timeout=15)
    pci_nodes: List[Dict[str, Any]] = []
    if pci_raw:
        try:
            parsed = plistlib.loads(pci_raw)
            if isinstance(parsed, list):
                pci_nodes = parsed
        except Exception:
            pass

    pci_entries: List[Dict[str, Any]] = []
    for node in pci_nodes:
        if not isinstance(node, dict):
            continue
        vid = _le_hex(node.get("vendor-id"), 2)
        did = _le_hex(node.get("device-id"), 2)
        if not vid or not did:
            continue
        cc = _le_hex(node.get("class-code"), 3)
        sub_vid = _le_hex(node.get("subsystem-vendor-id"), 2)
        sub_did = _le_hex(node.get("subsystem-id"), 2)
        subsys = f"{sub_did}{sub_vid}" if (sub_vid and sub_did) else ""
        io_name = str(node.get("IORegistryEntryName") or "")
        model = _decode_str(node.get("model")) or io_name or f"PCI Device {vid}:{did}"
        acpi_path, pci_path = _parse_acpi_and_pci_path(str(node.get("acpi-path") or ""))
        pci_entries.append({
            "vid": vid,
            "did": did,
            "dev_id": f"{vid}-{did}",
            "class_code": cc,
            "subsys": subsys,
            "io_name": io_name,
            "model": model,
            "acpi_path": acpi_path,
            "pci_path": pci_path,
        })

    gpus: Dict[str, Any] = {}
    network: Dict[str, Any] = {}
    sound: Dict[str, Any] = {}
    usb_ctrls: Dict[str, Any] = {}
    storage: Dict[str, Any] = {}
    sys_devs: Dict[str, Any] = {}

    vendor_map = {"8086": "Intel", "1002": "AMD", "10DE": "NVIDIA"}

    for e in pci_entries:
        cc = e["class_code"]
        base_entry: Dict[str, Any] = {
            "Bus Type": "PCI",
            "Device ID": e["dev_id"],
        }
        if e["subsys"]:
            base_entry["Subsystem ID"] = e["subsys"]
        if e["pci_path"]:
            base_entry["PCI Path"] = e["pci_path"]
        if e["acpi_path"]:
            base_entry["ACPI Path"] = e["acpi_path"]

        if cc.startswith("03"):
            gpu_mfg = vendor_map.get(e["vid"], "AMD" if "AMD" in e["model"].upper() else "Intel")
            dev_type = "Integrated GPU" if (gpu_mfg == "Intel" and e["io_name"].upper() in ("IGPU", "GFX0")) else "Discrete GPU"
            if gpu_mfg == "Intel":
                dev_type = "Integrated GPU"
            gpu_entry: Dict[str, Any] = {
                "Manufacturer": gpu_mfg,
                "Codename": _lookup_gpu_codename(gpu_mfg, e["dev_id"], e["model"]),
                "Device ID": e["dev_id"],
                "Device Type": dev_type,
            }
            if e["subsys"]:
                gpu_entry["Subsystem ID"] = e["subsys"]
            if e["pci_path"]:
                gpu_entry["PCI Path"] = e["pci_path"]
            if e["acpi_path"]:
                gpu_entry["ACPI Path"] = e["acpi_path"]
            gpus[_unique_name(gpus, e["model"])] = gpu_entry
        elif cc.startswith("02"):
            network[_unique_name(network, e["model"])] = base_entry
        elif cc.startswith("0403"):
            snd_entry: Dict[str, Any] = {
                "Bus Type": "PCI",
                "Device ID": e["dev_id"],
            }
            if e["subsys"]:
                snd_entry["Subsystem ID"] = e["subsys"]
            sound[_unique_name(sound, e["model"])] = snd_entry
        elif cc.startswith("0C03"):
            usb_ctrls[_unique_name(usb_ctrls, e["model"])] = base_entry
        elif cc.startswith("01"):
            storage[_unique_name(storage, e["model"])] = base_entry
        else:
            sys_devs[_unique_name(sys_devs, e["model"])] = base_entry

    # 4. Motherboard & BIOS metadata
    chipset = _detect_chipset(pci_entries, is_amd=(cpu_mfg == "AMD"))
    machine_model = str(hw_sp.get("machine_model") or "Hackintosh Mac")
    machine_name = str(hw_sp.get("machine_name") or "")
    mobo_name = f"{machine_name} ({machine_model}) [Live macOS]".strip() if machine_name else f"{machine_model} [Live macOS]"
    boot_rom = str(hw_sp.get("boot_rom_version") or "UEFI")

    report: Dict[str, Any] = {
        "Motherboard": {
            "Name": mobo_name,
            "Chipset": chipset,
            "Platform": platform,
        },
        "BIOS": {
            "Version": boot_rom,
            "Release Date": "Live macOS",
            "System Type": "x64-based",
            "Firmware Type": "UEFI",
            "Secure Boot": "Disabled",
        },
        "CPU": {
            "Manufacturer": cpu_mfg,
            "Processor Name": cpu_brand,
            "Codename": cpu_codename,
            "Core Count": phys_cores,
            "CPU Count": "01",
            "SIMD Features": simd_str,
        },
        "GPU": gpus,
        "Network": network,
        "Sound": sound,
        "USB Controllers": usb_ctrls,
        "Input": {},
        "Storage Controllers": storage,
        "System Devices": sys_devs,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return report
