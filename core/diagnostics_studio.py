"""
Post-Install & Diagnostics Studio for OpCore XHUB Studio.

1. Kernel Panic & OpenCore Log Analyzer (`/Library/Logs/DiagnosticReports/*.panic` + pasted logs)
2. Sleep / Wake & `pmset` Troubleshooter + Safe Hackintosh `pmset` command generator
3. iServices & DRM Health Checker (en0 Built-In, ROM MAC, Serial/MLB/UUID, SIP/AMFI)
4. Dual-Boot Windows/Linux Time Sync (`RealTimeIsUniversal=1` `.reg` exporter)

Zero external dependencies (Python stdlib only).
"""

from __future__ import annotations

import plistlib
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


PANIC_PATTERNS: List[Dict[str, str]] = [
    {
        "pattern": r"OSKext::addKextsFromKextCollection|duplicate.*CFBundleIdentifier",
        "title": "Duplicate Kext Bundle Identifier (AuxKC / KextCollection)",
        "severity": "critical",
        "fix": "Ada 2 kext dengan CFBundleIdentifier sama yang aktif bersamaan (misal AirPortBrcmNIC atau plugin VoodooI2C). Gunakan OCAT -> Validate / EFI Pre-Boot Sanity Auditor untuk menonaktifkan duplikatnya.",
    },
    {
        "pattern": r"AppleIntelCPUPowerManagement|X86PlatformPlugin|ACPI_SMC_PlatformPlugin",
        "title": "CPU Power Management / CFG Lock Panic",
        "severity": "critical",
        "fix": "Aktifkan AppleCpuPmCfgLock & AppleXcpmCfgLock di Kernel -> Quirks, atau matikan CFG Lock di BIOS. Pastikan SSDT-PLUG (Intel <=Gen 11) / CpuTopologyRebuild (Gen 12-14) aktif.",
    },
    {
        "pattern": r"AppleACPIPlatform|ACPI.*Namespace|AE_ALREADY_EXISTS|AE_NOT_FOUND",
        "title": "ACPI / SSDT Namespace Conflict",
        "severity": "critical",
        "fix": "Ada duplikat Device/Method di SSDT atau patch rename bentrok. Pastikan hanya memakai 1 SSDT-UNIFIED.aml dan nonaktifkan SSDT lama yang fungsinya sama.",
    },
    {
        "pattern": r"AMDRadeonX6000|NootRX|WhateverGreen|CoreDisplay|WindowServer|MetalDevice",
        "title": "GPU / Framebuffer / Display Panic",
        "severity": "high",
        "fix": "Cek bentrok WhateverGreen vs NootRX/NootedRed (jangan aktif bersamaan). Untuk WEG + RX 6000 gunakan agdpmod=pikera; untuk NootRX pastikan MinKernel/MaxKernel sesuai versi macOS.",
    },
    {
        "pattern": r"IONVMeController|NVMeFix",
        "title": "NVMe Controller Panic",
        "severity": "high",
        "fix": "Beberapa NVMe (misal Samsung PM981/PM991/Micron 2200S) bermasalah di macOS. Coba tambahkan NVMeFix.kext atau cek firmware SSD.",
    },
    {
        "pattern": r"AppleUSBXHCI|IOUSBHost|XHC",
        "title": "USB Controller / Port Limit Panic",
        "severity": "high",
        "fix": "Lakukan USB Mapping dengan Tab 4 (XHUB USB Mapper) agar jumlah port <= 15 per controller dan nonaktifkan XhciPortLimit di macOS 11.3+.",
    },
    {
        "pattern": r"AMFI|amfi_get_out_of_my_way|Library Validation|AMFIPass",
        "title": "AMFI / Code Signing / OCLP Root Patch Issue",
        "severity": "medium",
        "fix": "Pastikan AMFIPass.kext aktif dan boot-args menyertakan amfi_get_out_of_my_way=1 (atau -amfipassbeta) bila memakai OCLP / WiFiTahoeBridge.",
    },
    {
        "pattern": r"VirtualSMC|SMCProcessor|SMCSuperIO|SMCRadeonSensors",
        "title": "VirtualSMC / Sensor Plugin Panic",
        "severity": "medium",
        "fix": "Pastikan VirtualSMC.kext dimuat SEBELUM semua plugin SMC* di Kernel -> Add, dan SMCSuperIO hanya dipakai di Desktop (bukan Laptop).",
    },
]


def list_macos_panic_logs(limit: int = 12) -> List[Dict[str, Any]]:
    """List recent `.panic` / `.ips` kernel panic logs on macOS."""
    if sys.platform != "darwin":
        return []
    diag_dir = Path("/Library/Logs/DiagnosticReports")
    if not diag_dir.is_dir():
        return []
    files: List[Path] = []
    try:
        for p in diag_dir.iterdir():
            if p.is_file() and (p.name.endswith(".panic") or ("panic" in p.name.lower() and p.name.endswith(".ips"))):
                files.append(p)
    except OSError:
        return []
    files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    out = []
    for p in files[:limit]:
        st = p.stat()
        out.append({
            "name": p.name,
            "path": str(p),
            "size": st.st_size,
            "mtime": int(st.st_mtime),
        })
    return out


def analyze_panic_text(text: str, source_label: str = "Pasted Log") -> Dict[str, Any]:
    """Analyze a kernel panic or OpenCore log and return root-cause hints & suspect kexts."""
    raw = str(text or "")
    findings: List[Dict[str, str]] = []
    for rule in PANIC_PATTERNS:
        if re.search(rule["pattern"], raw, re.IGNORECASE):
            findings.append({
                "title": rule["title"],
                "severity": rule["severity"],
                "fix": rule["fix"],
            })

    # Extract suspect kext bundle IDs mentioned near panic backtrace
    kext_hits = sorted(set(re.findall(r"\b(?:com\.apple\.driver\.[A-Za-z0-9_.-]+|as\.vit9696\.[A-Za-z0-9_.-]+|org\.acidanthera\.[A-Za-z0-9_.-]+|com\.chefkiss\.[A-Za-z0-9_.-]+|ru\.joedm\.[A-Za-z0-9_.-]+|com\.zxystd\.[A-Za-z0-9_.-]+)\b", raw)))
    panic_line = ""
    for line in raw.splitlines():
        if "panic(" in line.lower() or "panic string" in line.lower():
            panic_line = line.strip()[:240]
            break

    return {
        "source": source_label,
        "panic_line": panic_line,
        "findings": findings,
        "suspect_kexts": kext_hits[:20],
        "summary": (
            f"Ditemukan {len(findings)} indikasi penyebab panic."
            if findings
            else "Tidak ada pola panic fatal yang cocok otomatis; periksa suspect kexts atau baris panic utama."
        ),
    }


def analyze_sleep_wake() -> Dict[str, Any]:
    """Inspect macOS `pmset -g` settings and recent Wake Reasons."""
    recommended_cmd = (
        "sudo pmset -a hibernatemode 0 standby 0 autopoweroff 0 powernap 0 proximitywake 0 tcpkeepalive 0"
    )
    if sys.platform != "darwin":
        return {
            "supported": False,
            "pmset_raw": "",
            "settings": {},
            "issues": [],
            "wake_reasons": [],
            "recommended_cmd": recommended_cmd,
        }

    pmset_raw = ""
    settings: Dict[str, str] = {}
    issues: List[Dict[str, str]] = []
    try:
        p = subprocess.run(["pmset", "-g"], capture_output=True, text=True, timeout=5)
        pmset_raw = p.stdout or ""
        for line in pmset_raw.splitlines():
            m = re.match(r"^\s*([a-zA-Z0-9_]+)\s+([^\s(]+)", line)
            if m:
                settings[m.group(1).lower()] = m.group(2)
    except Exception:
        pass

    checks = [
        ("hibernatemode", "0", "hibernatemode bukan 0 — Hibernation sering menyebabkan gagal wake / reboot di Hackintosh."),
        ("powernap", "0", "powernap aktif — dapat memicu wake acak di tengah malam."),
        ("proximitywake", "0", "proximitywake aktif — perangkat Apple sekitar dapat membangunkan Hackintosh."),
        ("tcpkeepalive", "0", "tcpkeepalive aktif — jaringan dapat membangunkan PC saat sleep."),
    ]
    for key, ideal, msg in checks:
        val = settings.get(key)
        if val is not None and val != ideal:
            issues.append({"key": key, "current": val, "recommended": ideal, "message": msg})

    wake_reasons: List[str] = []
    try:
        p2 = subprocess.run(["pmset", "-g", "log"], capture_output=True, text=True, timeout=6)
        for line in (p2.stdout or "").splitlines():
            if "Wake from" in line or "Wake reason" in line or "DarkWake" in line:
                wake_reasons.append(line.strip()[:180])
        wake_reasons = wake_reasons[-12:]
    except Exception:
        pass

    return {
        "supported": True,
        "pmset_raw": pmset_raw.strip(),
        "settings": settings,
        "issues": issues,
        "wake_reasons": wake_reasons,
        "recommended_cmd": recommended_cmd,
    }


def check_iservices_and_drm() -> Dict[str, Any]:
    """Check macOS live iServices readiness (en0 Built-In, Serial/UUID, SIP/AMFI, DRM)."""
    if sys.platform != "darwin":
        return {"supported": False, "checks": [], "summary": "Live iServices check hanya berjalan di macOS."}

    checks: List[Dict[str, Any]] = []

    # 1. Check en0 Built-In
    en0_ok = False
    en0_detail = "en0 tidak ditemukan"
    try:
        p = subprocess.run(["ioreg", "-r", "-c", "IONetworkInterface", "-d", "2", "-a"], capture_output=True, timeout=5)
        if p.returncode == 0 and p.stdout:
            for item in plistlib.loads(p.stdout):
                if item.get("BSD Name") == "en0":
                    builtin = bool(item.get("IOBuiltin"))
                    en0_ok = builtin
                    en0_detail = f"en0 ditemukan (IOBuiltin={builtin})"
                    break
    except Exception as exc:
        en0_detail = f"Gagal cek en0: {exc}"
    checks.append({
        "name": "Ethernet / Network en0 Built-In",
        "ok": en0_ok,
        "detail": en0_detail,
        "hint": "Wajib untuk iMessage & FaceTime. Pastikan en0 berstatus Built-In (via AppleIGC/IntelMausi atau NullEthernet).",
    })

    # 2. Check Platform Serial & Hardware UUID
    serial = ""
    uuid = ""
    model = ""
    try:
        p = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice", "-a"], capture_output=True, timeout=5)
        if p.returncode == 0 and p.stdout:
            devs = plistlib.loads(p.stdout)
            if devs:
                d = devs[0]
                serial = str(d.get("IOPlatformSerialNumber") or "")
                uuid = str(d.get("IOPlatformUUID") or "")
                m_raw = d.get("model")
                model = m_raw.decode("utf-8", "ignore").rstrip("\x00") if isinstance(m_raw, (bytes, bytearray)) else str(m_raw or "")
    except Exception:
        pass
    smbios_ok = bool(serial and uuid and len(serial) >= 10)
    checks.append({
        "name": "SMBIOS Serial & Hardware UUID",
        "ok": smbios_ok,
        "detail": f"Model: {model or '?'} | Serial: {serial[:4] + '****' if serial else 'Missing'} | UUID: {'OK' if uuid else 'Missing'}",
        "hint": "Gunakan Tab 1 -> Copy SMBIOS from Old config.plist agar Serial/MLB/UUID/ROM tetap konsisten.",
    })

    # 3. Check SIP Status
    sip_txt = ""
    try:
        p = subprocess.run(["csrutil", "status"], capture_output=True, text=True, timeout=5)
        sip_txt = (p.stdout or p.stderr or "").strip()
    except Exception:
        sip_txt = "Unknown"
    checks.append({
        "name": "SIP (System Integrity Protection)",
        "ok": True,
        "detail": sip_txt,
        "hint": "Enabled optimal untuk keamanan; Disabled/Custom normal jika memakai OCLP / WiFiTahoeBridge / SimpleHDA.",
    })

    # 4. Check NVRAM boot-args
    boot_args = ""
    try:
        p = subprocess.run(["nvram", "boot-args"], capture_output=True, text=True, timeout=5)
        boot_args = (p.stdout or "").strip()
    except Exception:
        pass
    checks.append({
        "name": "Active NVRAM boot-args",
        "ok": True,
        "detail": boot_args or "(kosong)",
        "hint": "Cek apakah flag penting (seperti -lilubetaall, -ibtcompatbeta di Tahoe, atau alcid=) aktif.",
    })

    passed = sum(1 for c in checks if c["ok"])
    return {
        "supported": True,
        "checks": checks,
        "summary": f"{passed}/{len(checks)} pemeriksaan iServices & sistem lolos.",
    }


def generate_windows_utc_reg() -> str:
    """Generate Windows Registry (.reg) content to fix Dual-Boot macOS/Windows clock drift."""
    return (
        "Windows Registry Editor Version 5.00\r\n\r\n"
        "; Fix Dual-Boot macOS & Windows 7/8-hour clock drift (use UTC hardware clock)\r\n"
        "[HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Control\\TimeZoneInformation]\r\n"
        '"RealTimeIsUniversal"=dword:00000001\r\n'
    )


def export_windows_utc_reg(results_dir: Path) -> str:
    out_dir = Path(results_dir) / "Diagnostics"
    out_dir.mkdir(parents=True, exist_ok=True)
    reg_path = out_dir / "Fix_Windows_UTC_TimeSync.reg"
    reg_path.write_text(generate_windows_utc_reg(), encoding="utf-8")
    return str(reg_path)


def generate_ssdt_ptswak() -> Dict[str, Any]:
    """Generate conditional SSDT-PTSWAK.dsl + required OpenCore ACPI binary rename patches."""
    dsl = """/*
 * SSDT-PTSWAK.dsl — Conditional Sleep/Wake (_PTS & _WAK) Hook
 * KAPAN PERLU DIPAKAI (KONDISI TERTENTU SAJA):
 *  1. Laptop / PC mengalami black screen atau freeze saat bangun dari Sleep (Wake).
 *  2. Laptop dual-GPU (Optimus/Switchable) yang dGPU-nya menyala kembali setelah Sleep.
 *  3. Lampu power tetap menyala / fan tetap berputar saat masuk Sleep.
 *  * JANGAN dipasang jika Sleep/Wake kamu sudah berjalan normal.
 *
 * Wajib disertai binary rename di config.plist -> ACPI -> Patch:
 *  - _PTS to ZPTS (Find: 5F50545301 -> Replace: 5A50545301)
 *  - _WAK to ZWAK (Find: 5F57414B01 -> Replace: 5A57414B01)
 */
DefinitionBlock ("", "SSDT", 2, "OCXH", "PTSWAK", 0x00000000)
{
    External (ZPTS, MethodObj)    // 1 Arguments
    External (ZWAK, MethodObj)    // 1 Arguments

    Method (_PTS, 1, NotSerialized)
    {
        If (_OSI ("Darwin"))
        {
            // Hook sebelum Sleep (S3/S4/S5) — tambahkan call _OFF dGPU jika diperlukan
            If ((Arg0 == 0x05))
            {
                // Shutdown S5 guard
            }
        }
        ZPTS (Arg0)
    }

    Method (_WAK, 1, NotSerialized)
    {
        Local0 = ZWAK (Arg0)
        If (_OSI ("Darwin"))
        {
            // Hook setelah Wake — tambahkan re-init device / dGPU _OFF jika diperlukan
        }
        Return (Local0)
    }
}
"""
    renames = [
        {
            "Comment": "Rename _PTS to ZPTS (for SSDT-PTSWAK)",
            "Count": 0,
            "Enabled": True,
            "Find": bytes.fromhex("5F50545301"),
            "Replace": bytes.fromhex("5A50545301"),
        },
        {
            "Comment": "Rename _WAK to ZWAK (for SSDT-PTSWAK)",
            "Count": 0,
            "Enabled": True,
            "Find": bytes.fromhex("5F57414B01"),
            "Replace": bytes.fromhex("5A57414B01"),
        },
    ]
    return {"dsl": dsl, "renames": renames}


def export_ssdt_ptswak(results_dir: Path) -> Dict[str, str]:
    out_dir = Path(results_dir) / "Diagnostics"
    out_dir.mkdir(parents=True, exist_ok=True)
    data = generate_ssdt_ptswak()
    dsl_path = out_dir / "SSDT-PTSWAK.dsl"
    plist_path = out_dir / "SSDT-PTSWAK_Renames.plist"
    dsl_path.write_text(data["dsl"], encoding="utf-8")
    with plist_path.open("wb") as f:
        plistlib.dump({"ACPI": {"Patch": data["renames"]}}, f, sort_keys=False)
    return {"dsl_path": str(dsl_path), "renames_plist": str(plist_path)}


IGPU_FRAMEBUFFER_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "skl_laptop",
        "label": "Intel Gen 6 Skylake — Laptop (HD 520/530)",
        "ig_platform_id": "00001619",
        "device_id": "16190000",
        "stolenmem": "00003001",
        "fbmem": "00009000",
        "notes": "Standard Skylake mobile framebuffer (19 MB stolenmem, 9 MB fbmem). Untuk macOS Ventura+, spoof ke Kaby Lake (00001659 / 16590000).",
    },
    {
        "id": "kbl_laptop",
        "label": "Intel Gen 7 Kaby Lake — Laptop (HD 620/630 / UHD 620)",
        "ig_platform_id": "00001659",
        "device_id": "16590000",
        "stolenmem": "00003001",
        "fbmem": "00009000",
        "notes": "Cocok untuk ThinkPad / HP / Dell Intel Gen 7 & Gen 8 Kaby Lake-R (i5-8250U / UHD 620).",
    },
    {
        "id": "cfl_laptop",
        "label": "Intel Gen 8/9 Coffee Lake — Laptop (UHD 630 Mobile)",
        "ig_platform_id": "0900A53E",
        "device_id": "",
        "stolenmem": "00003001",
        "fbmem": "00009000",
        "notes": "Standard Coffee Lake-H mobile framebuffer (0x3EA50009).",
    },
    {
        "id": "cfl_desktop_display",
        "label": "Intel Gen 8/9 Coffee Lake — Desktop Display (UHD 630)",
        "ig_platform_id": "07009B3E",
        "device_id": "",
        "stolenmem": "00003001",
        "fbmem": "00009000",
        "notes": "Desktop iGPU driving monitor langsung (0x3E9B0007).",
    },
    {
        "id": "cfl_desktop_headless",
        "label": "Intel Gen 8/9/10 — Desktop Headless Compute (dengan dGPU AMD)",
        "ig_platform_id": "0300913E",
        "device_id": "",
        "stolenmem": "",
        "fbmem": "",
        "notes": "Headless compute / QuickSync (0x3E910003) saat monitor terhubung ke dGPU AMD.",
    },
    {
        "id": "cml_laptop",
        "label": "Intel Gen 10 Comet Lake — Laptop (UHD 620/630)",
        "ig_platform_id": "00009B3E",
        "device_id": "9B3E0000",
        "stolenmem": "00003001",
        "fbmem": "00009000",
        "notes": "Comet Lake mobile (0x3E9B0000) dengan spoof device-id Coffee Lake.",
    },
]


def generate_igpu_framebuffer_patch(preset_id: str = "kbl_laptop") -> Dict[str, Any]:
    preset = next((p for p in IGPU_FRAMEBUFFER_PRESETS if p["id"] == preset_id), IGPU_FRAMEBUFFER_PRESETS[0])
    props: Dict[str, Any] = {
        "AAPL,ig-platform-id": bytes.fromhex(preset["ig_platform_id"]),
    }
    if preset.get("device_id"):
        props["device-id"] = bytes.fromhex(preset["device_id"])
    if preset.get("stolenmem"):
        props["framebuffer-patch-enable"] = bytes.fromhex("01000000")
        props["framebuffer-stolenmem"] = bytes.fromhex(preset["stolenmem"])
    if preset.get("fbmem"):
        props["framebuffer-fbmem"] = bytes.fromhex(preset["fbmem"])

    plist_obj = {"DeviceProperties": {"Add": {"PciRoot(0x0)/Pci(0x2,0x0)": props}}}
    plist_xml = plistlib.dumps(plist_obj, fmt=plistlib.FMT_XML, sort_keys=False).decode("utf-8")
    return {
        "preset": preset,
        "plist_xml": plist_xml,
    }


def export_igpu_framebuffer_patch(results_dir: Path, preset_id: str = "kbl_laptop") -> Dict[str, str]:
    out_dir = Path(results_dir) / "Diagnostics"
    out_dir.mkdir(parents=True, exist_ok=True)
    res = generate_igpu_framebuffer_patch(preset_id)
    out_path = out_dir / f"iGPU_Framebuffer_{res['preset']['id']}.plist"
    out_path.write_text(res["plist_xml"], encoding="utf-8")
    return {"plist_path": str(out_path), "preset_label": res["preset"]["label"]}
