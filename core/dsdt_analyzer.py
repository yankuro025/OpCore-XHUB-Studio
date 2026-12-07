"""
dsdt_analyzer.py - Automatic ACPI Patch & Kext recommendation engine powered
directly by DSDT / SSDT ASL inspection (works even WITHOUT Report.json!).

Detects platform (Laptop vs Desktop), EC/AWAC/HPET/PRW/I2C/PS2/Audio/GPU/OEM
signatures directly from decompiled DSDT/SSDT sources and auto-selects matching
OpCore-Simplify ACPI patches and Kexts with human-readable reasons.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from core import xhub_engine as xhub


def _is_sta_always_zero(body: str) -> bool:
    """Return True if a Device body defines Method (_STA) that unconditionally returns Zero."""
    m = re.search(r'\bMethod\s*\(\s*_STA\b[^{]*\{([^}]{0,400})\}', body, re.I | re.S)
    if not m:
        return False
    inner = m.group(1)
    if re.search(r'\b(If|Else|Switch)\b', inner, re.I):
        return False
    returns = re.findall(r'\bReturn\s*\(\s*([^)]+)\s*\)', inner, re.I)
    if not returns:
        return False
    return all(r.strip().upper() in ("ZERO", "0", "0X0", "0X00") for r in returns)


def _strip_external_lines(text: str) -> str:
    """Remove top-level External (...) declarations so they don't cause false device hits."""
    return re.sub(r'^\s*External\s*\([^)]*\).*$', '', text, flags=re.M | re.I)


def analyze_dsdt_sources(
    sources: List[Tuple[str, str]],
    xhub_active: bool = True,
    platform_override: str | None = None,
) -> Dict[str, Any]:
    """
    Analyze list of (label, asl_text) tables (DSDT + SSDTs) and return:
      - platform: "Laptop" or "Desktop" (honors Report.json platform_override when provided)
      - signals: dict of detected ACPI hardware signatures
      - acpi_patches: dict[patch_name -> reason]
      - kexts: dict[kext_name -> reason]
      - needs_report_for: list of hardware categories not encoded in DSDT (PCI IDs)
    """
    combined = "\n".join(text for _, text in sources if text)
    no_ext = _strip_external_lines(combined)
    upper = no_ext.upper()
    upper_full = combined.upper()

    # 1. AST / Scope-aware inspection via xhub tree parser
    #    Distinguishes real active Laptop devices from disabled AMI Desktop stubs (_STA -> Zero)!
    active_battery = False
    active_lid = False
    has_dgpu_off_scoped = False
    has_ec_wide_fields = False
    has_thunderbolt = False
    has_card_reader = False
    ec_region_names: set[str] = set()

    for _, raw_src in sources:
        if not raw_src or not raw_src.strip():
            continue
        masked = xhub.mask(raw_src)
        tree = xhub.parse_tree(masked)
        xhub.resolve(tree, "\\")
        for rname in re.findall(r'\bOperationRegion\s*\(\s*([A-Z0-9_]+)\s*,\s*EmbeddedControl\b', masked, re.I):
            ec_region_names.add(rname.upper())
        for rname in ec_region_names:
            for fm in re.finditer(rf'\bField\s*\(\s*{re.escape(rname)}\b[^{{]*\{{([^}}]*)\}}', masked, re.I | re.S):
                if re.search(r'\b[A-Z0-9_]{4}\s*,\s*(16|32|64)\b', fm.group(1)):
                    has_ec_wide_fields = True
                    break

        for node in xhub.walk(tree):
            if node.kind != "Device" or not node.path:
                continue
            clean_path = node.path.lstrip("\\")
            parent_p, _, leaf = clean_path.rpartition(".")
            leaf = leaf.upper()
            parent_leaf = parent_p.rpartition(".")[2].upper() if parent_p else ""
            body = masked[node.open : node.close]
            body_up = body.upper()
            disabled_sta = _is_sta_always_zero(body)

            if ('"PNP0C0A"' in body_up or re.match(r'^BAT[0-9A-Z]$', leaf)) and not disabled_sta:
                active_battery = True
            if ('"PNP0C0D"' in body_up or re.match(r'^LID[0-9A-Z]?$', leaf)) and not disabled_sta:
                active_lid = True
            if leaf in ("PEGP", "DGFX", "DGP0") and parent_leaf != "VMD0":
                if re.search(r'\bMETHOD\s*\(\s*_OFF\b', body_up):
                    has_dgpu_off_scoped = True
            if leaf in ("TBT0", "TDM0", "TR00", "NHI0"):
                has_thunderbolt = True
            if leaf in ("RTSX", "SDXC") or '"10EC52' in body_up:
                has_card_reader = True

    has_battery = active_battery
    has_lid = active_lid
    has_backlight = bool(re.search(r'\bMETHOD\s*\(\s*_BCM\b|\bMETHOD\s*\(\s*_BCL\b|\bDEVICE\s*\(\s*PNLF\b', upper))
    if platform_override in ("Desktop", "Laptop"):
        platform = platform_override
        is_laptop = platform == "Laptop"
    else:
        is_laptop = has_battery or has_lid or has_backlight
        platform = "Laptop" if is_laptop else "Desktop"

    # 2. Detect core ACPI / Bus / Power / Input / Audio / OEM signatures
    has_ec = bool(re.search(r'"PNP0C09"', upper))
    has_awac = bool(re.search(r'"ACPI000E"|\bDEVICE\s*\(\s*AWAC\b|EXTERNAL\s*\(\s*\\_SB_\.AWAC\b', upper_full))
    has_rtc = bool(re.search(r'"PNP0B00"', upper))
    has_cpu_obj = bool(re.search(r'\bPROCESSOR\s*\(|"ACPI0007"', upper))
    has_xhc = bool(re.search(r'\bDEVICE\s*\(\s*(XHC[0-9I_]?|XHCI|RHUB|HUBN)\b', upper))
    has_hpet = bool(re.search(r'"PNP0103"|\bDEVICE\s*\(\s*HPET\b', upper))
    has_prw_pkg = bool(re.search(r'\bNAME\s*\(\s*_PRW\s*,\s*PACKAGE\s*\([^)]*\)\s*\{\s*0X(0D|6D)\b', upper))
    has_prw_method = bool(re.search(r'\bMETHOD\s*\(\s*(GPRW|UPRW)\b', upper)) or has_prw_pkg
    has_osi_win = bool(re.search(r'_OSI\s*\(\s*"WINDOWS', upper))
    has_sbus = bool(re.search(r'\bDEVICE\s*\(\s*(SBUS|SMBU|BUS0)\b', upper))
    has_mchc = bool(re.search(r'\bDEVICE\s*\(\s*MCHC\b', upper))
    has_pmcr = bool(re.search(r'\bDEVICE\s*\(\s*PMCR\b', upper))
    has_als = bool(re.search(r'"ACPI0008"|\bDEVICE\s*\(\s*ALS[0D]\b', upper))
    has_imei = bool(re.search(r'\bDEVICE\s*\(\s*(IMEI|HECI|MEI_)\b', upper))
    has_amd_gpp = bool(re.search(r'\bDEVICE\s*\(\s*(GP13|GP17|GP18|GPP[0-9A-F]|BXBR)\b|"AMDI00[0-9]{2}"', upper))
    has_amd_igpu = has_amd_gpp and bool(re.search(r'\bDEVICE\s*\(\s*(VGA[0-9_]?|GFX0|IGPU|GP17|LCD0)\b', upper))
    has_igpu = has_amd_igpu or bool(re.search(r'\bDEVICE\s*\(\s*(IGPU|GFX0|VID_|PEGP|PEG0|PEG1|GPU0|VGA[0-9_]?)\b', upper))
    has_hdef = bool(re.search(r'\bDEVICE\s*\(\s*(HDEF|HDAS|AZAL|CAVS|HDAU|B0D3)\b', upper))
    has_cnvw = bool(re.search(r'\bDEVICE\s*\(\s*CNVW\b', upper))
    has_glan = bool(re.search(r'\bDEVICE\s*\(\s*(GLAN|GIGE|IGBE)\b', upper))
    has_ps2 = bool(re.search(r'"PNP0303"|"PNP0F13"|\bDEVICE\s*\(\s*(PS2K|PS2M|KBC0)\b', upper))
    has_i2c_hid_std = bool(re.search(r'"PNP0C50"|"ACPI0C50"', upper))
    has_amd_i2c = bool(re.search(r'"AMDI0010"|"AMDI0011"', upper))
    has_i2c_hid = has_i2c_hid_std or bool(re.search(r'\bDEVICE\s*\(\s*(TPD0|TPAD|ELAN|SYNA|ALPS)\b', upper))
    has_gpio = bool(re.search(r'"INT3450"|"INT3451"|"INT34BB"|"INT34C5"|"INT34C6"|"INTC1055"|"AMDI0030"|"AMD0030"|\bDEVICE\s*\(\s*GPI0\b', upper))
    has_elan = bool(re.search(r'"ELAN[0-9A-F]{4}"|\bDEVICE\s*\(\s*ELAN\b', upper))
    has_syna = bool(re.search(r'"SYNA[0-9A-F]{4}"|"SYN[0-9A-F]{4}"', upper))
    has_fte = bool(re.search(r'"FTE[0-9A-F]{4}"', upper))
    has_alps = bool(re.search(r'"ALP[0-9A-F]{4}"|"DLL0', upper))
    has_thinkpad_tp = bool(re.search(r'"LEN0268"|"LEN00[0-9A-F]{2}"', upper))
    has_asus = bool(re.search(r'"ATK0100"|"ATK3001"|"ATK4002"|"ASUS[0-9A-F]{4}"|"ASUS', upper))
    has_lenovo = bool(re.search(r'"VPC2004"|"LEN0|"LEN2', upper))
    has_hp = bool(re.search(r'"HPQ[0-9A-F]{4}"|"HPQOEM"', upper))
    has_dell = bool(re.search(r'"DLL0|"DELL\b|\bDELL\s+INC', upper))
    has_acer = bool(re.search(r'"ACRSYS"|"ACR[0-9A-F]{4}"', upper))
    has_huawei = bool(re.search(r'"HUAWEI"|"HWA[0-9A-F]{4}"', upper))
    has_surface = bool(re.search(r'"MSHW0', upper))
    has_nvme = bool(re.search(r'\bDEVICE\s*\(\s*(NVME|NVM0|ANS2|PXSX|SAT0|SATA)\b', upper))
    has_hedt_unc = bool(re.search(r'\bDEVICE\s*\(\s*UNC0\b', upper))
    has_pc00 = bool(re.search(r'\bDEVICE\s*\(\s*PC00\b', upper))
    has_alder_sig = bool(re.search(r'\bDEVICE\s*\(\s*(PLMT|VMD0|GNA0)\b', upper))
    has_intel_hybrid = (
        (not has_amd_gpp)
        and has_pc00
        and has_awac
        and (has_alder_sig or len(re.findall(r'"ACPI0007"', upper)) >= 20)
    )
    has_dgpu_off = is_laptop and has_igpu and has_dgpu_off_scoped
    has_adp1 = bool(re.search(r'"ACPI0003"|\bDEVICE\s*\(\s*ADP[01]\b', upper))
    has_nonzero_mutex = bool(re.search(r'\bMUTEX\s*\(\s*[A-Z0-9_]+\s*,\s*(?:0X0?[1-9A-F]|[1-9]\d*)\s*\)', upper))

    # 3. Auto-select ACPI Patches with clear explanations
    acpi_patches: Dict[str, str] = {}
    acpi_patches["FakeEC"] = "Detected PNP0C09 Embedded Controller in DSDT" if has_ec else "Standard OS-aware FakeEC for macOS boot stability"

    if has_cpu_obj and not has_amd_gpp:
        acpi_patches["PLUG"] = "Detected Intel CPU/Processor objects (enables native XCPM power management)"
    if has_awac:
        acpi_patches["RTCAWAC"] = "Detected AWAC (ACPI000E) clock in DSDT — requires disabling AWAC / enabling RTC"
    if has_xhc:
        acpi_patches["USBX"] = "Detected xHCI USB controller — injects Apple USB power properties"
    if has_hpet:
        acpi_patches["FixHPET"] = "Detected HPET (PNP0103) — patches IRQ conflicts for audio & timer stability"
    if has_prw_method:
        acpi_patches["PRW"] = "Detected GPRW/UPRW sleep wake method — prevents instant wake from Sleep"
    if not has_sbus:
        acpi_patches["BUS0"] = "No SBUS/BUS0 device found — adds SMBus device for AppleSMBus"
    if not has_mchc and not has_amd_gpp:
        acpi_patches["MCHC"] = "No MCHC device found — adds Memory Controller Hub for AppleSMBus"
    if not has_pmcr and has_awac:
        acpi_patches["PMC"] = "AWAC/300+ series board without PMCR — enables NVRAM support"
    if has_igpu and not has_imei and not has_amd_gpp:
        acpi_patches["IMEI"] = "Intel iGPU detected without IMEI device — adds fake IMEI for graphics acceleration"
    if has_hedt_unc:
        acpi_patches["UNC"] = "Detected UNC0 uncore bridge (HEDT) — disables unused uncore bridges"
        acpi_patches["APIC"] = "HEDT DSDT detected — fixes APIC processor entry"
        acpi_patches["RTC0"] = "HEDT DSDT detected — adds compatible RTC0 clock"

    if is_laptop:
        acpi_patches["PNLF"] = "Laptop detected (Battery/Lid/Backlight) — enables macOS brightness slider"
        if has_battery:
            acpi_patches["BATP"] = "Battery device (PNP0C0A) detected — enables battery percentage reporting"
        if has_als or has_backlight:
            acpi_patches["ALS"] = "Laptop backlight/ALS detected — persists brightness level across reboots"
        if has_i2c_hid or has_gpio:
            acpi_patches["GPI0"] = "I2C/GPIO touchpad controller detected — enables GPIO pinning for VoodooI2C"
        if has_osi_win and (has_i2c_hid or is_laptop):
            acpi_patches["XOSI"] = "Detected _OSI(\"Windows\") checks in DSDT — unlocks laptop I2C/hotkey devices"
        if has_hp:
            acpi_patches["CMOS"] = "HP laptop detected (HPQ*) — fixes HP RTC Power Loss (005) POST error"
        if has_dgpu_off:
            acpi_patches["Disable Devices"] = "Dual-GPU laptop detected (iGPU + PEGP/NVDR with _OFF) — disables unsupported discrete GPU in macOS"
        if has_surface:
            acpi_patches["Surface Patch"] = "Microsoft Surface MSHW devices detected in DSDT"

    # Never auto-enable USB Reset if XHUB is active (XHUB handles RHUB -> XHUB cleanly!)
    if not xhub_active and has_xhc:
        acpi_patches["USB Reset"] = "xHCI controller detected (XHUB disabled)"

    # 4. Auto-select Kexts with clear explanations
    kexts: Dict[str, str] = {
        "Lilu": "Required core kext patcher",
        "VirtualSMC": "Required Apple SMC emulator",
    }
    if not has_amd_gpp:
        kexts["SMCProcessor"] = "Intel CPU temperature sensor plugin"
        if not is_laptop:
            kexts["SMCSuperIO"] = "Desktop fan/motherboard sensor plugin"
        if has_intel_hybrid:
            kexts["CpuTopologyRebuild"] = "Intel Gen 12–14 Hybrid (PC00 + AWAC) detected — optimizes P-core/E-core scheduling"
        if has_hedt_unc:
            kexts["AppleMCEReporterDisabler"] = "Intel HEDT (UNC0) detected — prevents MCE kernel panic"
            kexts["CpuTscSync"] = "Intel HEDT (UNC0) detected — synchronizes multi-core TSC"
    else:
        kexts["AppleMCEReporterDisabler"] = "AMD DSDT detected — prevents MCE kernel panic on macOS"
        kexts["ForgedInvariant"] = "AMD DSDT detected — TSC synchronization"
        if is_laptop:
            kexts["HibernationFixup"] = "AMD Ryzen Mobile laptop — improves sleep/wake & hibernation stability"

    if has_amd_igpu:
        kexts["NootedRed"] = "AMD Ryzen APU iGPU (GP17/VGA) detected in DSDT — enables Vega graphics acceleration"
        kexts["SMCRadeonSensors"] = "AMD Radeon iGPU temperature sensor plugin"
    elif has_igpu:
        kexts["WhateverGreen"] = "Display/GPU device (IGPU/GFX0/PEGP) detected in DSDT"
    if has_hdef:
        kexts["AppleALC"] = "HD Audio controller (HDEF/HDAS/AZAL/CAVS) detected in DSDT"
    if has_cnvw:
        kexts["itlwm"] = "Intel CNVi Wi-Fi (CNVW) detected in DSDT"
        kexts["BlueToolFixup"] = "Bluetooth stack patch for Intel CNVi Bluetooth"
        kexts["IntelBluetoothFirmware"] = "Intel Bluetooth firmware uploader (CNVW)"
        kexts["IntelBTPatcher"] = "Intel Bluetooth stability patch (CNVW)"
    if has_glan and not has_amd_gpp:
        kexts["IntelMausiEthernet"] = "Intel Gigabit Ethernet (GLAN/GIGE) detected in DSDT"
    if has_nvme:
        kexts["NVMeFix"] = "NVMe/PCIe storage device detected — improves power management"
    if has_card_reader:
        kexts["RealtekCardReader"] = "Realtek PCIe/SD Card Reader (RTSX) detected in DSDT"
        kexts["RealtekCardReaderFriend"] = "Companion kext for RealtekCardReader"
    kexts["RestrictEvents"] = "Recommended modern macOS helper (CPU naming & update stability)"

    if is_laptop:
        if has_battery:
            kexts["SMCBatteryManager"] = "Laptop battery (PNP0C0A) detected"
            kexts["ECEnabler"] = "Required for reading >8-bit battery EC fields cleanly"
        if has_als or has_backlight:
            kexts["SMCLightSensor"] = "Ambient Light Sensor support for laptop"
            kexts["BrightnessKeys"] = "Laptop brightness Fn-key handler without complex DSDT edits"
        if has_hp:
            kexts["RTCMemoryFixup"] = "HP laptop detected (HPQ*) — prevents CMOS/RTC 005 checksum reset"
        if has_ps2:
            kexts["VoodooPS2Controller"] = "PS/2 keyboard/trackpad (PNP0303) detected in DSDT"
        if has_i2c_hid_std:
            # Modern PNP0C50/ACPI0C50 HID-over-I2C touchpads (ELAN/SYNA/FTE/MSFT) require VoodooI2CHID!
            kexts["VoodooI2C"] = "I2C-HID touchpad (PNP0C50) detected in DSDT"
            kexts["VoodooI2CHID"] = "Standard HID-over-I2C satellite driver for PNP0C50 touchpads"
        elif has_i2c_hid or (has_gpio and (has_elan or has_syna or has_fte or has_alps)):
            kexts["VoodooI2C"] = "I2C touchpad controller detected in DSDT"
            if has_elan:
                kexts["VoodooI2CELAN"] = "Legacy ELAN I2C touchpad signature detected"
            elif has_fte:
                kexts["VoodooI2CFTE"] = "FocalTech (FTE) I2C touchpad signature detected"
            elif has_syna:
                kexts["VoodooI2CSynaptics"] = "Synaptics I2C touchpad signature detected"
            elif has_alps:
                kexts["AlpsHID"] = "ALPS I2C touchpad signature detected"
            else:
                kexts["VoodooI2CHID"] = "Standard HID I2C touchpad detected"
        elif has_syna or has_thinkpad_tp:
            # Non-I2C-HID Synaptics / ThinkPad TrackPoint (SMBus/PS2 RMI4)
            kexts["VoodooRMI"] = "Synaptics/TrackPoint RMI4 touchpad detected in DSDT"
            kexts["VoodooSMBus"] = "SMBus companion driver for Synaptics RMI4 touchpad"
        if has_asus:
            kexts["AsusSMC"] = "ASUS ATK/ACPI device detected"
        elif has_lenovo:
            kexts["YogaSMC"] = "Lenovo VPC/ACPI device detected"
        elif has_dell:
            kexts["SMCDellSensors"] = "Dell ACPI/SMM laptop detected (RehabMan Dell pattern)"
        elif has_surface:
            kexts["BigSurface"] = "Microsoft Surface MSHW hardware detected"

    needs_report_for = [
        "Exact Wi-Fi chipset (Intel AirportItlwm/itlwm vs Broadcom vs Realtek) — requires PCI Vendor/Device ID from Report.json",
        "Exact Ethernet LAN chipset (Realtek RTL8111/8125 vs Intel I225/Mausi) — requires PCI ID from Report.json",
        "Exact Discrete GPU model (WhateverGreen vs NootRX vs NootedRed) — requires PCI ID from Report.json",
        "Exact Audio Codec Layout ID (e.g. ALC256 / ALC897) — requires HDA Codec ID from Report.json",
    ]

    # 5. Extract human-readable hardware summary directly from DSDT/SSDT
    #    so Tab 1 (Hardware & macOS) displays real data even without Report.json!
    dsdt_text = ""
    dsdt_label = ""
    for lbl, txt in sources:
        if "DSDT" in lbl.upper() or re.search(r'DefinitionBlock\s*\([^)]*"DSDT"', txt[:4000], re.I):
            dsdt_text = txt
            dsdt_label = lbl
            break
    if not dsdt_text and sources:
        dsdt_label, dsdt_text = sources[0]

    oem_id = ""
    oem_table_id = ""
    acpi_rev = ""
    oem_rev = ""
    m_def = re.search(
        r'DefinitionBlock\s*\(\s*"[^"]*"\s*,\s*"([^"]+)"\s*,\s*(\d+)\s*,\s*"([^"]*)"\s*,\s*"([^"]*)"\s*,\s*(0x[0-9A-Fa-f]+|\d+)',
        dsdt_text[:4000],
    )
    table_sig = "DSDT"
    if m_def:
        table_sig = m_def.group(1).strip() or "DSDT"
        acpi_rev = m_def.group(2).strip()
        oem_id = m_def.group(3).strip()
        oem_table_id = " ".join(m_def.group(4).split())
        oem_rev = m_def.group(5).strip()

    mobo_name = " ".join(x for x in (oem_id, oem_table_id) if x).strip() or f"ACPI {table_sig} Board"
    if has_asus and "ASUS" not in mobo_name.upper():
        mobo_name = f"ASUS ({mobo_name})"
    elif has_lenovo and "LENOVO" not in mobo_name.upper():
        mobo_name = f"Lenovo ({mobo_name})"
    elif has_hp and "HP" not in mobo_name.upper():
        mobo_name = f"HP ({mobo_name})"
    elif has_dell and "DELL" not in mobo_name.upper():
        mobo_name = f"Dell ({mobo_name})"
    elif has_acer and "ACER" not in mobo_name.upper():
        mobo_name = f"Acer ({mobo_name})"
    elif has_huawei and "HUAWEI" not in mobo_name.upper():
        mobo_name = f"Huawei ({mobo_name})"
    elif has_surface and "SURFACE" not in mobo_name.upper():
        mobo_name = f"Microsoft Surface ({mobo_name})"

    cpu_vendor = "AMD" if has_amd_gpp else "Intel"
    chipset_hint = (
        f"{cpu_vendor} ACPI Platform"
        + (" • AWAC / Modern" if has_awac else (" • Legacy RTC" if has_rtc else ""))
    )

    # Count distinct CPU objects (Processor (...) or Device (...) with _HID "ACPI0007")
    proc_names = set(re.findall(r'\bProcessor\s*\(\s*([A-Z0-9_]+)', combined, re.I))
    acpi0007_cnt = len(re.findall(r'"ACPI0007"', upper))
    cpu_obj_count = len(proc_names) if proc_names else acpi0007_cnt
    cpu_core_str = f"{cpu_obj_count} ACPI CPU objs" if cpu_obj_count > 0 else "Detected in DSDT"

    gpu_map: Dict[str, Any] = {}
    gpu_devs = sorted(set(re.findall(r'\bDevice\s*\(\s*(IGPU|GFX0|VID_|PEGP|PEG0|PEG1|GPU0|VGA[0-9_]?|GP17)\b', no_ext, re.I)))
    for d in gpu_devs:
        du = d.upper()
        if has_amd_gpp and du in ("VGA", "VGA_", "GP17", "GFX0", "IGPU"):
            gpu_map[f"AMD Radeon Vega iGPU ({du}) — NootedRed"] = {"Source": "DSDT"}
        elif du in ("IGPU", "GFX0", "VID_", "VGA", "VGA_"):
            gpu_map[f"{du} (Integrated / Display ACPI Device)"] = {"Source": "DSDT"}
        else:
            gpu_map[f"{du} (PCIe Graphics / dGPU Slot)"] = {"Source": "DSDT"}

    net_map: Dict[str, Any] = {}
    net_devs = sorted(set(re.findall(r'\bDevice\s*\(\s*(CNVW|GLAN|GIGE|IGBE|WLAN|ARPT)\b', combined, re.I)))
    for d in net_devs:
        du = d.upper()
        if du == "CNVW":
            net_map["Intel CNVi Wi-Fi / Bluetooth (CNVW)"] = {"Source": "DSDT"}
        elif du in ("GLAN", "GIGE", "IGBE"):
            net_map[f"Intel Gigabit Ethernet ({du})"] = {"Source": "DSDT"}
        else:
            net_map[f"Wireless / Network ({du})"] = {"Source": "DSDT"}

    sound_map: Dict[str, Any] = {}
    sound_devs = sorted(set(re.findall(r'\bDevice\s*\(\s*(HDEF|HDAS|AZAL|CAVS|HDAU|B0D3)\b', combined, re.I)))
    for d in sound_devs:
        du = d.upper()
        sound_map[f"HD Audio Controller ({du})"] = {"Source": "DSDT"}

    usb_map: Dict[str, Any] = {}
    usb_devs = sorted(set(re.findall(r'\bDevice\s*\(\s*(XHC[0-9I_]?|XHCI|EHC[0-9]|UHC[0-9])\b', combined, re.I)))
    for d in usb_devs:
        du = d.upper()
        usb_map[f"USB Controller ({du})"] = {"Source": "DSDT"}

    acpi_devices: List[str] = []
    if has_ec:
        acpi_devices.append("Embedded Controller (PNP0C09)")
    if has_awac:
        acpi_devices.append("AWAC System Clock (ACPI000E)")
    if has_battery:
        acpi_devices.append("Laptop Battery (PNP0C0A)")
    if has_lid:
        acpi_devices.append("Laptop Lid Switch (PNP0C0D)")
    if has_i2c_hid or has_gpio:
        tp_vendor = "ELAN" if has_elan else ("Synaptics" if has_syna else ("ALPS" if has_alps else "HID"))
        acpi_devices.append(f"I2C Touchpad ({tp_vendor})")
    if has_ps2:
        acpi_devices.append("PS/2 Keyboard / Mouse (PNP0303)")
    if has_nvme:
        acpi_devices.append("NVMe / SATA Storage")
    if has_dgpu_off:
        acpi_devices.append("Dual-GPU Laptop (dGPU _OFF recommended)")
    if has_thunderbolt:
        acpi_devices.append("Thunderbolt Controller (TBT0/TDM0)")
    if has_card_reader:
        acpi_devices.append("Realtek Card Reader (RTSX/SDXC)")

    diagnostics: List[str] = []
    if is_laptop and has_ec_wide_fields:
        diagnostics.append("EC >8-bit battery fields detected (scoped to EmbeddedControl) — ECEnabler.kext handles 16/32-bit EC reads cleanly.")
    if is_laptop and not has_adp1:
        diagnostics.append("No AC Adapter (ACPI0003 / ADP1) detected in DSDT — verify AC power status reporting.")
    if has_nonzero_mutex:
        diagnostics.append("Non-zero Mutex sync level detected in DSDT (RehabMan system_Mutex pattern).")
    if has_thunderbolt:
        diagnostics.append("Thunderbolt controller detected — consider OC-little SSDT-TbtOnPCH if hotplug is needed.")

    hardware_summary = {
        "Motherboard": {
            "Name": mobo_name,
            "Chipset": chipset_hint,
            "Platform": platform,
        },
        "CPU": {
            "Processor Name": f"{cpu_vendor} Processor (from {table_sig})",
            "Manufacturer": cpu_vendor,
            "Codename": f"{table_sig} ACPI",
            "Core Count": cpu_core_str,
        },
        "BIOS": {
            "Firmware Type": f"UEFI / ACPI Rev {acpi_rev}" if acpi_rev else "UEFI / ACPI",
            "Secure Boot": f"OEM Rev {oem_rev}" if oem_rev else (dsdt_label or "DSDT"),
        },
        "GPU": gpu_map,
        "Network": net_map,
        "Sound": sound_map,
        "USB Controllers": usb_map,
        "ACPI Devices": acpi_devices,
    }

    if has_amd_gpp and is_laptop:
        profile = {
            "id": "amd_ryzen_mobile",
            "name": "AMD Ryzen Mobile Laptop (APU Vega — NootedRed)",
            "guide": "ChefKissInc (NootedRed) + Dortania ACPI + OC-little",
            "notes": [
                "Wajib pakai AMD Vanilla Kernel Patches (sesuaikan jumlah core fisik) & NootedRed (tanpa WhateverGreen).",
                "Cek kartu Wi-Fi via Report.json (Realtek/Qualcomm tidak didukung macOS).",
            ],
        }
    elif has_amd_gpp:
        profile = {
            "id": "amd_desktop",
            "name": "AMD Ryzen Desktop (AMD Vanilla)",
            "guide": "Dortania AMD Desktop + ChefKissInc",
            "notes": [
                "Wajib pakai AMD Vanilla Kernel Patches; jangan aktifkan SSDT-PLUG atau IMEI.",
                "Gunakan WhateverGreen (Polaris/Vega/Navi 21/23) atau NootRX (Navi 22 / RX 6700).",
            ],
        }
    elif has_hedt_unc:
        profile = {
            "id": "intel_hedt",
            "name": "Intel HEDT (X79 / X99 / X299)",
            "guide": "Dortania Intel HEDT + SSDTTime",
            "notes": [
                "Mengaktifkan UNC, APIC, RTC0, AppleMCEReporterDisabler, dan CpuTscSync.",
            ],
        }
    elif is_laptop:
        profile = {
            "id": "intel_laptop_dual" if has_dgpu_off else "intel_laptop",
            "name": "Intel Laptop (iGPU + dGPU _OFF)" if has_dgpu_off else "Intel Laptop (iGPU)",
            "guide": "Dortania Intel Laptop + OC-little + RehabMan",
            "notes": [
                "Mengaktifkan PNLF, BATP, ECEnabler, XOSI/GPI0 (jika I2C), dan Disable Devices jika dual-GPU.",
            ],
        }
    else:
        profile = {
            "id": "intel_desktop_hybrid" if has_intel_hybrid else "intel_desktop",
            "name": "Intel Desktop (Gen 12–14 Hybrid)" if has_intel_hybrid else "Intel Desktop",
            "guide": "Dortania Intel Desktop + SSDTTime",
            "notes": [
                "Gen 12–14 Hybrid memerlukan spoof CPUID (Comet Lake) & CpuTopologyRebuild."
                if has_intel_hybrid
                else "Gunakan FakeEC + PLUG + RTCAWAC (jika 300+) + USBX + SSDT-XHUB.",
            ],
        }

    return {
        "platform": platform,
        "profile": profile,
        "hardware_summary": hardware_summary,
        "signals": {
            "battery": has_battery,
            "lid": has_lid,
            "backlight": has_backlight,
            "ec": has_ec,
            "awac": has_awac,
            "rtc": has_rtc,
            "xhc": has_xhc,
            "hpet": has_hpet,
            "prw": has_prw_method,
            "osi_windows": has_osi_win,
            "sbus": has_sbus,
            "mchc": has_mchc,
            "pmcr": has_pmcr,
            "als": has_als,
            "imei": has_imei,
            "ps2": has_ps2,
            "i2c_hid": has_i2c_hid,
            "i2c_hid_std": has_i2c_hid_std,
            "amd_i2c": has_amd_i2c,
            "gpio": has_gpio,
            "elan": has_elan,
            "syna": has_syna,
            "fte": has_fte,
            "alps": has_alps,
            "thinkpad_tp": has_thinkpad_tp,
            "asus": has_asus,
            "lenovo": has_lenovo,
            "hp": has_hp,
            "dell": has_dell,
            "acer": has_acer,
            "huawei": has_huawei,
            "surface": has_surface,
            "hdef": has_hdef,
            "igpu": has_igpu,
            "amd_igpu": has_amd_igpu,
            "dgpu_off": has_dgpu_off,
            "adp1": has_adp1,
            "nonzero_mutex": has_nonzero_mutex,
            "ec_wide_fields": has_ec_wide_fields,
            "intel_hybrid": has_intel_hybrid,
            "thunderbolt": has_thunderbolt,
            "card_reader": has_card_reader,
            "nvme": has_nvme,
            "amd_platform": has_amd_gpp,
            "hedt": has_hedt_unc,
        },
        "acpi_patches": acpi_patches,
        "kexts": kexts,
        "diagnostics": diagnostics,
        "needs_report_for": needs_report_for,
    }


def check_patch_relevance(
    patch_name: str,
    dsdt_analysis: Dict[str, Any] | None,
    xhub_active: bool = True,
) -> str | None:
    """
    Return a human-readable warning string if enabling `patch_name` has no
    matching device/signal in the loaded DSDT/SSDT (or conflicts with XHUB).
    Returns None if the patch is relevant or no DSDT has been analyzed yet.
    """
    if not dsdt_analysis:
        return None
    sig = dsdt_analysis.get("signals", {})
    is_laptop = dsdt_analysis.get("platform") == "Laptop"

    rules = {
        "PNLF": (is_laptop, "Sistem terdeteksi Desktop — patch PNLF hanya untuk layar backlight Laptop."),
        "BATP": (is_laptop and sig.get("battery"), "Sistem terdeteksi Desktop atau tidak ada baterai (PNP0C0A) di DSDT."),
        "ALS": (is_laptop, "Sistem terdeteksi Desktop — patch ALS0 umumnya hanya untuk auto-brightness Laptop."),
        "GPI0": (is_laptop and (sig.get("gpio") or sig.get("i2c_hid")), "Tidak ditemukan Touchpad I2C/GPIO Laptop yang relevan di DSDT/SSDT."),
        "RTCAWAC": (sig.get("awac"), "Tidak ditemukan clock AWAC (ACPI000E) di DSDT — patch RTCAWAC tidak diperlukan."),
        "FixHPET": (sig.get("hpet"), "Tidak ditemukan device HPET (PNP0103) di DSDT."),
        "PRW": (sig.get("prw"), "Tidak ditemukan method GPRW/UPRW di DSDT."),
        "XOSI": (sig.get("osi_windows"), "Tidak ditemukan pengecekan _OSI(\"Windows\") di DSDT."),
        "PLUG": (not sig.get("amd_platform"), "DSDT terdeteksi platform AMD — patch PLUG (Intel XCPM) tidak digunakan di AMD."),
        "USBX": (sig.get("xhc"), "Tidak ditemukan controller USB xHCI di DSDT/SSDT."),
        "CMOS": (sig.get("hp"), "Patch CMOS khusus laptop HP (HPQ*) untuk memperbaiki error RTC 005."),
        "Disable Devices": (sig.get("dgpu_off") or is_laptop, "Disable Devices biasanya digunakan untuk mematikan dGPU/perangkat PCI yang tidak didukung."),
        "Surface Patch": (sig.get("surface"), "Tidak ditemukan signature Microsoft Surface (MSHW) di DSDT."),
        "APIC": (sig.get("hedt"), "DSDT bukan sistem HEDT (tidak ada UNC0) — patch APIC khusus HEDT."),
        "RTC0": (sig.get("hedt"), "DSDT bukan sistem HEDT — patch RTC0 khusus HEDT."),
        "UNC": (sig.get("hedt"), "Tidak ditemukan device UNC0 (HEDT uncore bridge) di DSDT."),
        "BUS0": (not sig.get("sbus"), "Device SMBus (SBUS/BUS0) sudah ada di DSDT."),
        "MCHC": (not sig.get("mchc"), "Device MCHC sudah ada di DSDT."),
        "PMC": (not sig.get("pmcr"), "Device PMCR sudah ada di DSDT."),
        "IMEI": (sig.get("igpu") and not sig.get("imei") and not sig.get("amd_platform"), "Tidak memerlukan IMEI palsu (IMEI sudah ada atau bukan Intel iGPU di DSDT)."),
    }

    if patch_name == "USB Reset":
        if xhub_active:
            return "XHUB USB Mapper sedang aktif — mengaktifkan 'USB Reset' dapat bentrok dengan SSDT-XHUB."
        if not sig.get("xhc"):
            return "Tidak ditemukan controller USB xHCI/RHUB di DSDT/SSDT."
        return None

    if patch_name in rules:
        ok, msg = rules[patch_name]
        if not ok:
            return msg
    return None


def check_kext_relevance(
    kext_name: str,
    dsdt_analysis: Dict[str, Any] | None,
    xhub_active: bool = True,
    hardware_report: Dict[str, Any] | None = None,
) -> str | None:
    """
    Return a human-readable warning string if enabling `kext_name` has no
    matching device/signal in the loaded DSDT/SSDT (or conflicts with XHUB).
    """
    if not dsdt_analysis:
        return None
    sig = dsdt_analysis.get("signals", {})
    is_laptop = dsdt_analysis.get("platform") == "Laptop"
    is_amd = bool(sig.get("amd_platform"))

    has_amd_gpu_in_report = False
    if isinstance(hardware_report, dict):
        gpus = hardware_report.get("GPU") or {}
        if isinstance(gpus, dict):
            for gname, gprops in gpus.items():
                if not isinstance(gprops, dict):
                    continue
                mfg = str(gprops.get("Manufacturer", "")).upper()
                dev_id = str(gprops.get("Device ID", "")).upper()
                if "AMD" in mfg or "ATI" in mfg or "RADEON" in str(gname).upper() or dev_id.startswith("1002"):
                    has_amd_gpu_in_report = True
                    break

    if kext_name in ("USBToolBox", "UTBDefault") and xhub_active:
        return f"XHUB Kext-less USB Mapping sedang aktif — '{kext_name}' tidak diperlukan dan berisiko bentrok."
    if kext_name == "XHCI-unsupported" and xhub_active:
        return "XHCI-unsupported umumnya sudah tercakup di XHUB USB Mapper — aktifkan manual hanya jika controller USB masih memerlukannya."

    rules = {
        "SMCBatteryManager": (is_laptop and sig.get("battery"), "Sistem Desktop — SMCBatteryManager hanya untuk baterai Laptop."),
        "ECEnabler": (is_laptop and sig.get("battery"), "Sistem Desktop — ECEnabler hanya untuk pembacaan baterai Laptop."),
        "SMCLightSensor": (is_laptop, "Sistem Desktop — SMCLightSensor hanya untuk Ambient Light Sensor Laptop."),
        "BrightnessKeys": (is_laptop, "Sistem Desktop — BrightnessKeys hanya untuk tombol kecerahan layar Laptop."),
        "VoodooPS2Controller": (is_laptop and sig.get("ps2"), "Sistem Desktop / tidak ada PS/2 internal Laptop — umumnya tidak perlu VoodooPS2Controller."),
        "VoodooI2C": (is_laptop and (sig.get("i2c_hid") or sig.get("gpio")), "Sistem Desktop / tidak ada Touchpad I2C Laptop."),
        "VoodooI2CHID": (is_laptop and (sig.get("i2c_hid") or sig.get("gpio")), "Sistem Desktop / tidak ada Touchpad HID I2C Laptop."),
        "VoodooI2CELAN": (sig.get("elan"), "Tidak ditemukan signature touchpad ELAN di DSDT."),
        "VoodooI2CFTE": (sig.get("fte"), "Tidak ditemukan signature touchpad FocalTech (FTE) di DSDT."),
        "VoodooI2CSynaptics": (sig.get("syna"), "Tidak ditemukan signature touchpad Synaptics (SYNA) di DSDT."),
        "AlpsHID": (sig.get("alps"), "Tidak ditemukan signature touchpad ALPS di DSDT."),
        "VoodooSMBus": (is_laptop and (sig.get("sbus") or sig.get("syna") or sig.get("thinkpad_tp")), "Tidak ditemukan indikasi touchpad SMBus laptop di DSDT."),
        "VoodooRMI": (sig.get("syna") or sig.get("i2c_hid") or sig.get("thinkpad_tp"), "Tidak ditemukan perangkat Synaptics/I2C RMI di DSDT."),
        "AsusSMC": (sig.get("asus"), "Tidak ditemukan device ASUS (ATK0100/ATK3001) di DSDT."),
        "YogaSMC": (sig.get("lenovo"), "Tidak ditemukan device Lenovo (VPC2004/LEN0) di DSDT."),
        "SMCDellSensors": (sig.get("dell"), "Tidak ditemukan signature Dell (DLL0/DELL) di DSDT."),
        "RTCMemoryFixup": (sig.get("hp") or sig.get("rtc"), "RTCMemoryFixup terutama dibutuhkan di HP/RTC dengan masalah checksum."),
        "BigSurface": (sig.get("surface"), "Tidak ditemukan device Microsoft Surface (MSHW) di DSDT."),
        "SMCProcessor": (not is_amd, "DSDT terdeteksi AMD — SMCProcessor hanya untuk CPU Intel."),
        "SMCSuperIO": (not is_laptop, "DSDT terdeteksi Laptop — SMCSuperIO umumnya hanya untuk sensor motherboard Desktop."),
        "AppleMCEReporterDisabler": (is_amd or sig.get("hedt"), "DSDT bukan AMD/HEDT — kext ini biasanya hanya dibutuhkan di AMD/dual-socket."),
        "AmdTscSync": (is_amd, "DSDT bukan platform AMD — AmdTscSync khusus CPU AMD."),
        "GenericUSBXHCI": (is_amd, "DSDT bukan platform AMD APU — GenericUSBXHCI khusus masalah USB Ryzen APU."),
        "NootedRed": (is_amd, "DSDT bukan platform AMD APU — NootedRed khusus iGPU AMD Ryzen Vega."),
        "SMCRadeonSensors": (
            is_amd or sig.get("amd_igpu") or has_amd_gpu_in_report,
            (
                "SMCRadeonSensors khusus GPU/APU AMD Radeon."
                if isinstance(hardware_report, dict) and hardware_report.get("GPU")
                else "DSDT tidak mencantumkan PCI ID dGPU (seperti RX 6600 XT) — muat Report.json untuk verifikasi GPU AMD."
            ),
        ),
        "AppleALC": (sig.get("hdef"), "Tidak ditemukan device HD Audio (HDEF/HDAS/AZAL) di DSDT."),
        "SimpleHDA": (sig.get("hdef"), "Tidak ditemukan device HD Audio (HDEF/HDAS/AZAL) di DSDT."),
        "NVMeFix": (sig.get("nvme"), "Tidak ditemukan device NVMe/PCIe storage eksplisit di DSDT."),
    }

    if kext_name in rules:
        ok, msg = rules[kext_name]
        if not ok:
            return msg
    return None
