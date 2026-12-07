"""
kext_rules.py - Strict 1-package bundle enforcement and mutual-exclusion
conflict resolution for OpenCore Kexts.

Guarantees:
1. Required 1-package companions are ALWAYS enabled together (e.g. Lilu+VirtualSMC,
   BrcmPatchRAM3+BrcmFirmwareData+BlueToolFixup, IntelBluetoothFirmware+BlueToolFixup+IntelBTPatcher,
   AppleIntelCPUPowerManagement+Client, RealtekCardReader+Friend, VoodooI2C+satellite).
2. Conflicting kexts and same-type duplicate drivers can NEVER be active simultaneously
   (e.g. GPU kexts, Wi-Fi vendor/stack, Bluetooth vendor/PatchRAM2-vs-3/Injector-vs-BlueToolFixup,
   I2C touchpad satellites, Brand-specific SMC, Realtek LAN, SATA, CardReader, TSC).
3. Core required kexts (Lilu, VirtualSMC) cannot be orphaned when dependent kexts are active.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# 1. Required 1-Package Bundles (selecting key auto-enables all companions)
# ---------------------------------------------------------------------------
KEXT_BUNDLES: Dict[str, List[str]] = {
    "VirtualSMC": ["Lilu"],
    "NootedRed": ["Lilu"],
    "SMCRadeonSensors": ["Lilu", "VirtualSMC"],
    "SimpleHDA": ["Lilu", "AppleALC"],
    "WiFiTahoeBridge": ["Lilu", "AMFIPass", "IOSkywalkFamily", "IO80211FamilyLegacy", "AirPortBrcmNIC-Tahoe"],
    "AirportItlwm-Tahoe": ["Lilu", "AMFIPass", "IOSkywalkFamily", "IO80211FamilyLegacy"],
    "QwzAirport": ["QwzWifi"],
    "WhateverXe": ["Lilu", "AMFIPass"],
    "AMDRadeonRDNA4": ["Lilu"],
    "NullArc": ["Lilu", "AMFIPass"],
    "NullMothNVIDIA": ["Lilu", "AMFIPass"],
    "BrcmPatchRAM3": ["BrcmFirmwareData"],
    "BrcmPatchRAM2": ["BrcmFirmwareData"],
    "BrcmFirmwareData": ["BrcmPatchRAM3"],
    "IntelBluetoothFirmware": ["Lilu", "IntelBTPatcher"],
    "IntelBTPatcher": ["Lilu", "IntelBluetoothFirmware"],
    "BTLEAdvFixup": ["Lilu", "IntelBluetoothFirmware", "ForbiddenItlwm"],
    "Ath3kBT": ["Ath3kBTInjector"],
    "Ath3kBTInjector": ["Ath3kBT"],
    "IO80211FamilyLegacy": ["Lilu", "AMFIPass", "IOSkywalkFamily"],
    "IOSkywalkFamily": ["Lilu", "AMFIPass", "IO80211FamilyLegacy"],
    "AirPortBrcmNIC-Tahoe": ["Lilu", "AMFIPass", "IOSkywalkFamily", "IO80211FamilyLegacy"],
    "corecaptureElCap": ["IO80211ElCap"],
    "IO80211ElCap": ["corecaptureElCap"],
    "AirPortAtheros40-Tahoe": ["corecaptureElCap", "IO80211ElCap"],
    "RealtekCardReader": ["Lilu", "RealtekCardReaderFriend"],
    "RealtekCardReaderFriend": ["Lilu", "RealtekCardReader"],
    "AppleIntelCPUPowerManagement": ["AppleIntelCPUPowerManagementClient"],
    "AppleIntelCPUPowerManagementClient": ["AppleIntelCPUPowerManagement"],
    "AlpsHID": ["VoodooI2C"],
    "VoodooI2CAtmelMXT": ["VoodooI2C"],
    "VoodooI2CELAN": ["VoodooI2C"],
    "VoodooI2CFTE": ["VoodooI2C"],
    "VoodooI2CHID": ["VoodooI2C"],
    "VoodooI2CSynaptics": ["VoodooI2C"],
    "UTBDefault": ["USBToolBox"],
}

# Bluetooth kexts that require BlueToolFixup on macOS 12+ (Darwin >= 21.0.0)
BT_MONTEREY_PLUS_TRIGGERS: Set[str] = {
    "BrcmPatchRAM3",
    "BrcmFirmwareData",
    "IntelBluetoothFirmware",
    "IntelBTPatcher",
    "BTLEAdvFixup",
    "RealtekBluetoothFirmware",
    "Ath3kBT",
    "Ath3kBTInjector",
}

# Bluetooth injectors are ONLY for macOS <= 11 and conflict with BlueToolFixup on macOS 12+
BT_LEGACY_INJECTORS: Set[str] = {
    "BrcmBluetoothInjector",
    "IntelBluetoothInjector",
}

# ---------------------------------------------------------------------------
# 2. Mutual-Exclusion Groups (ONLY 1 kext per group may be enabled at once)
# ---------------------------------------------------------------------------
EXCLUSIVE_GROUPS: Dict[str, Set[str]] = {
    "GPU": {"WhateverGreen", "NootRX", "NootedRed", "WhateverXe", "AMDRadeonRDNA4", "NullArc", "NullMothNVIDIA"},
    "IntelWiFi": {"AirportItlwm", "AirportItlwm-Tahoe", "ForbiddenItlwm", "itlwm"},
    "MediaTekWiFi": {"WTLWireless", "AirportMtwlm", "YYavicWiFi"},
    "RealtekWiFi": {"AirPort_RTW89", "Feixiao"},
    "BroadcomPatchRAM": {"BrcmPatchRAM2", "BrcmPatchRAM3"},
    "IntelBTPatcher": {"IntelBTPatcher", "BTLEAdvFixup"},
    "IntelLAN": {"AppleIGC", "IntelMausiEthernet"},
    "RealtekLAN": {"RealtekRTL8100", "RealtekRTL8111", "LucyRTL8125Ethernet", "RTL812xLucy"},
    "I2CSatellite": {
        "VoodooI2CHID",
        "VoodooI2CELAN",
        "VoodooI2CSynaptics",
        "VoodooI2CFTE",
        "VoodooI2CAtmelMXT",
        "AlpsHID",
    },
    "BrandSMC": {"AsusSMC", "YogaSMC", "BigSurface", "SMCDellSensors"},
    "SATA": {"CtlnaAHCIPort", "SATA-unsupported"},
    "NVMeProbe": {"PC711Probe", "PC711ProbeForce"},
    "CardReader": {"RealtekCardReader", "Sinetek-rtsx"},
    "TSC": {"CpuTscSync", "VoodooTSCSync", "AmdTscSync", "ForgedInvariant"},
}

# ---------------------------------------------------------------------------
# 3. Exclusive Vendor Families (enabling 1 family disables competing families)
# ---------------------------------------------------------------------------
WIFI_FAMILIES: Dict[str, Set[str]] = {
    "Intel": {"AirportItlwm", "AirportItlwm-Tahoe", "ForbiddenItlwm", "itlwm"},
    "Broadcom_Simple": {"SimpleBCM", "AirportBrcmFixup"},
    "Broadcom_Skywalk": {"AirPortBrcmNIC-Tahoe", "WiFiTahoeBridge", "AirportBrcmFixup"},
    "Realtek": {"AirPort_RTW89", "Feixiao"},
    "MediaTek": {"WTLWireless", "AirportMtwlm", "YYavicWiFi"},
    "Qualcomm": {"QwzWifi", "QwzAirport"},
    "Atheros": {"AirPortAtheros40-Tahoe", "corecaptureElCap", "IO80211ElCap"},
}

BT_FAMILIES: Dict[str, Set[str]] = {
    "Broadcom": {"BrcmPatchRAM2", "BrcmPatchRAM3", "BrcmFirmwareData", "BrcmBluetoothInjector"},
    "Intel": {"IntelBluetoothFirmware", "IntelBTPatcher", "BTLEAdvFixup", "IntelBluetoothInjector"},
    "Realtek": {"RealtekBluetoothFirmware"},
    "Atheros": {"Ath3kBT", "Ath3kBTInjector"},
}

PHYSICAL_LAN_KEXTS: Set[str] = {
    "AppleIGB",
    "AppleIGC",
    "AtherosE2200Ethernet",
    "CatalinaBCM5701Ethernet",
    "IntelLucy",
    "IntelMausiEthernet",
    "LucyRTL8125Ethernet",
    "RealtekRTL8100",
    "RealtekRTL8111",
    "RTL812xLucy",
}


def enforce_kext_integrity(
    kext_maestro_obj,
    index_by_name: Dict[str, int],
    target_version: str,
    is_monterey_plus: bool,
    xhub_active: bool,
    clean_usb_kexts: bool,
    recently_enabled: Optional[str] = None,
    xhub_mapper_enabled: bool = False,
    allow_manual_xhci: bool = False,
    recently_disabled: Optional[str] = None,
) -> Dict[str, List[str]]:
    """
    Enforce 1-package kext bundles AND remove all conflicting / same-type kexts.
    Returns {"auto_enabled": [...], "auto_disabled": [...]}.
    """
    kexts = kext_maestro_obj.kexts
    auto_enabled: List[str] = []
    auto_disabled: List[str] = []

    def _enable(name: str) -> None:
        idx = index_by_name.get(name)
        if idx is None or kexts[idx].checked:
            return
        ok = kext_maestro_obj.check_kext(idx, target_version, force_load=False)
        if not ok and getattr(kexts[idx], "allow_force_load", False):
            ok = kext_maestro_obj.check_kext(idx, target_version, force_load=True)
        if kexts[idx].checked:
            auto_enabled.append(name)

    def _disable(name: str) -> None:
        idx = index_by_name.get(name)
        if idx is None or not kexts[idx].checked:
            return
        kext_maestro_obj.uncheck_kext(idx)
        if not kexts[idx].checked:
            auto_disabled.append(name)

    # --- Step 0b: Cascade uncheck when user explicitly disabled a bundled/required kext ---
    if recently_disabled:
        disabled_frontier: Set[str] = {recently_disabled}
        for _ in range(4):
            newly_disabled: Set[str] = set()
            for k in kexts:
                if not k.checked or k.required:
                    continue
                deps = set(KEXT_BUNDLES.get(k.name, [])) | set(getattr(k, "requires_kexts", []) or [])
                if deps & disabled_frontier:
                    _disable(k.name)
                    if not k.checked:
                        newly_disabled.add(k.name)
            if not newly_disabled:
                break
            disabled_frontier |= newly_disabled

    # --- Step 1: Resolve conflicts prioritizing `recently_enabled` ---
    if recently_enabled:
        # A. Simple mutual-exclusion groups
        for grp_members in EXCLUSIVE_GROUPS.values():
            if recently_enabled in grp_members:
                for other in grp_members:
                    if other != recently_enabled:
                        _disable(other)

        # B. Special SimpleBCM vs Skywalk/Legacy/WiFiTahoeBridge Broadcom conflict
        if recently_enabled == "SimpleBCM":
            for bad in ("WiFiTahoeBridge", "IOSkywalkFamily", "IO80211FamilyLegacy", "AirPortBrcmNIC-Tahoe"):
                _disable(bad)
        elif recently_enabled in ("IOSkywalkFamily", "IO80211FamilyLegacy", "AirPortBrcmNIC-Tahoe", "WiFiTahoeBridge"):
            _disable("SimpleBCM")

        # C. Competing Wi-Fi vendor families (do not mix Intel + Broadcom + Realtek + Atheros Wi-Fi)
        for fam_name, fam_set in WIFI_FAMILIES.items():
            if recently_enabled in fam_set and recently_enabled != "AirportBrcmFixup":
                for other_fam, other_set in WIFI_FAMILIES.items():
                    if other_fam == fam_name:
                        continue
                    # Broadcom_Simple and Broadcom_Skywalk share AirportBrcmFixup
                    for kname in other_set:
                        if kname not in fam_set:
                            _disable(kname)
                if recently_enabled not in {"AirportItlwm", "AirportItlwm-Tahoe", "AirPort_RTW89", "WiFiTahoeBridge", "AirPortBrcmNIC-Tahoe"}:
                    for sky_k in ("IOSkywalkFamily", "IO80211FamilyLegacy"):
                        _disable(sky_k)
                break

        # D. Competing Bluetooth vendor families (only 1 BT vendor stack at a time)
        for fam_name, fam_set in BT_FAMILIES.items():
            if recently_enabled in fam_set:
                for other_fam, other_set in BT_FAMILIES.items():
                    if other_fam != fam_name:
                        for kname in other_set:
                            _disable(kname)
                break

        # E. NullEthernet vs Physical Ethernet LAN
        if recently_enabled in PHYSICAL_LAN_KEXTS:
            _disable("NullEthernet")
        elif recently_enabled == "NullEthernet":
            for lan in PHYSICAL_LAN_KEXTS:
                _disable(lan)

        # F. RealtekCardReaderFriend must be disabled if Sinetek-rtsx is chosen
        if recently_enabled == "Sinetek-rtsx":
            _disable("RealtekCardReaderFriend")

    # --- Step 2: Enforce 1-package bundles (iteratively for transitive companions) ---
    for _ in range(3):
        checked_now = [k.name for k in kexts if k.checked]
        changed = False
        for name in checked_now:
            for comp in KEXT_BUNDLES.get(name, []):
                # Avoid pulling IntelBTPatcher if BTLEAdvFixup is already chosen
                if name == "IntelBluetoothFirmware" and comp == "IntelBTPatcher":
                    btle_idx = index_by_name.get("BTLEAdvFixup")
                    if btle_idx is not None and kexts[btle_idx].checked:
                        continue
                # Avoid pulling BrcmPatchRAM3 if BrcmPatchRAM2 is explicitly chosen
                if name == "BrcmFirmwareData" and comp == "BrcmPatchRAM3":
                    p2_idx = index_by_name.get("BrcmPatchRAM2")
                    if p2_idx is not None and kexts[p2_idx].checked:
                        continue
                c_idx = index_by_name.get(comp)
                if c_idx is not None and not kexts[c_idx].checked:
                    _enable(comp)
                    changed = True
        if not changed:
            break

    # --- Step 3: macOS 12+ Bluetooth Rule (BlueToolFixup vs Legacy Injectors) ---
    checked_set = {k.name for k in kexts if k.checked}
    if is_monterey_plus and (checked_set & BT_MONTEREY_PLUS_TRIGGERS):
        _enable("BlueToolFixup")
        for inj in BT_LEGACY_INJECTORS:
            _disable(inj)
    elif not is_monterey_plus and "BlueToolFixup" in checked_set:
        # On macOS <= 11, BlueToolFixup is not used
        _disable("BlueToolFixup")

    # --- Step 3b: macOS 26 Tahoe (Darwin 25+) Audio Rule ---
    # Apple removed AppleHDA in macOS 26 Tahoe; auto-enable SimpleHDA when AppleALC is active.
    try:
        major_darwin = int(str(target_version or "0").split(".")[0])
    except ValueError:
        major_darwin = 0
    if major_darwin >= 25 and "AppleALC" in checked_set:
        _enable("SimpleHDA")

    # --- Step 3c: macOS 15+ AirportItlwm Rule ---
    # AirportItlwm on Sequoia/Tahoe (Darwin >= 24) uses the Ventura bundle with IOSkywalkFamily/IO80211FamilyLegacy/AMFIPass
    checked_set = {k.name for k in kexts if k.checked}
    if major_darwin >= 24 and "AirportItlwm" in checked_set:
        for dep in ("Lilu", "AMFIPass", "IOSkywalkFamily", "IO80211FamilyLegacy"):
            _enable(dep)

    # --- Step 4: Global Sweep for Remaining Same-Type Conflicts (e.g. after auto-detect) ---
    for grp_members in EXCLUSIVE_GROUPS.values():
        active = [k.name for k in kexts if k.checked and k.name in grp_members]
        if len(active) > 1:
            keep = recently_enabled if recently_enabled in active else active[0]
            for extra in active:
                if extra != keep:
                    _disable(extra)

    # Global sweep for competing Wi-Fi vendor families (when recently_enabled is None)
    checked_now_set = {k.name for k in kexts if k.checked}
    active_wifi_fams = [
        fam for fam, members in WIFI_FAMILIES.items()
        if (checked_now_set & (members - {"AirportBrcmFixup"}))
    ]
    if len(active_wifi_fams) > 1:
        keep_fam = next(
            (fam for fam in active_wifi_fams if recently_enabled and recently_enabled in WIFI_FAMILIES[fam]),
            active_wifi_fams[0],
        )
        keep_members = WIFI_FAMILIES[keep_fam]
        for fam in active_wifi_fams:
            if fam == keep_fam:
                continue
            for kname in WIFI_FAMILIES[fam]:
                if kname not in keep_members:
                    _disable(kname)

    # Global sweep for competing Bluetooth vendor families
    checked_now_set = {k.name for k in kexts if k.checked}
    active_bt_fams = [
        fam for fam, members in BT_FAMILIES.items()
        if (checked_now_set & members)
    ]
    if len(active_bt_fams) > 1:
        keep_bt = next(
            (fam for fam in active_bt_fams if recently_enabled and recently_enabled in BT_FAMILIES[fam]),
            active_bt_fams[0],
        )
        for fam in active_bt_fams:
            if fam == keep_bt:
                continue
            for kname in BT_FAMILIES[fam]:
                _disable(kname)

    # --- Step 5: XHUB Kext-less USB Guard ---
    if xhub_active and clean_usb_kexts:
        for usb_k in ("USBToolBox", "UTBDefault"):
            _disable(usb_k)
    if (xhub_active or xhub_mapper_enabled) and clean_usb_kexts:
        if not allow_manual_xhci and recently_enabled != "XHCI-unsupported":
            _disable("XHCI-unsupported")

    # --- Step 6: Always keep Lilu + VirtualSMC if any kext is active ---
    if any(k.checked for k in kexts):
        _enable("Lilu")
        _enable("VirtualSMC")

    return {
        "auto_enabled": list(dict.fromkeys(auto_enabled)),
        "auto_disabled": list(dict.fromkeys(auto_disabled)),
    }


# ---------------------------------------------------------------------------
# 5. Post-Install Guides for Experimental / Special Drivers
# ---------------------------------------------------------------------------
ALL_POST_INSTALL_GUIDES: List[Dict[str, object]] = [
    {
        "id": "WhateverXe",
        "title": "WhateverXe — Intel Gen 11–13 Xe iGPU (Tiger/Alder/Raptor Lake)",
        "repo": "https://github.com/b00t0x/WhateverXe-Graphics",
        "steps": [
            "BIOS wajib: DVMT Pre-Allocated minimal 64MB (atau 96MB). Pada laptop dual-GPU, aktifkan Hybrid/Optimus Mode.",
            "Boot pertama ke macOS memakai EFI hasil build (otomatis membawa WhateverXe.kext + AMFIPass-Mod + boot-args -allow3d -disablegfxfirmware -igfxdvmt).",
            "Di dalam macOS, download & install paket WhateverXe-Graphics (.pkg) terbaru dari https://github.com/b00t0x/WhateverXe-Graphics.",
            "Installer akan memasang komponen driver di /Library dan rebuild Auxiliary Kernel Collection (AuxKC) tanpa membuka seal SSV.",
            "Reboot — cek About This Mac & System Information -> Graphics/Displays untuk memastikan akselerasi Metal aktif (bukan 7MB).",
        ],
    },
    {
        "id": "AMDRadeonRDNA4",
        "title": "AMDRadeonRDNA4.kext — AMD RDNA 4 dGPU (RX 9070 XT / 9070 / 9060 XT)",
        "repo": "https://github.com/RX4Darwin/AMDRadeonRDNA4.kext",
        "steps": [
            "BIOS wajib: Above 4G Decoding = Enabled dan Resizable BAR sesuai catatan rilis terbaru RX4Darwin.",
            "Pastikan WhateverGreen.kext & NootRX.kext TIDAK aktif bersamaan (otomatis dimatikan oleh OpCore-XHUB Studio).",
            "Boot ke macOS Sequoia / Tahoe — cek rilis GitHub RX4Darwin/AMDRadeonRDNA4.kext bila ada companion user-space Metal/RADV bundle untuk dipasang ke /Library.",
            "Cek System Information -> Graphics/Displays dan jalankan aplikasi Metal/OpenGL untuk verifikasi akselerasi WindowServer.",
        ],
    },
    {
        "id": "NullArc",
        "title": "NullArc — AMD Radeon 780M / 760M RDNA 3 APU (macOS Tahoe)",
        "repo": "https://github.com/luuumi-dev/nullarc",
        "steps": [
            "Target macOS wajib macOS 26 Tahoe (Darwin 25+) dan di BIOS set UMA Frame Buffer Size minimal 2GB–4GB (jika tersedia).",
            "Pastikan WhateverGreen.kext & NootedRed.kext TIDAK aktif (otomatis dimatikan).",
            "Boot pertama ke macOS Tahoe dengan AMFIPass aktif (sudah otomatis disertakan).",
            "Di dalam macOS, ikuti skrip instalasi user-space Metal-over-Vulkan (Mesa RADV) dari https://github.com/luuumi-dev/nullarc agar akselerasi 3D/Metal aktif.",
            "Reboot dan verifikasi Metal & akselerasi tampilan.",
        ],
    },
    {
        "id": "NullMothNVIDIA",
        "title": "NullMoth NVIDIA — GTX 16 / RTX 20–50 Series (Metal 3 — Sequoia & Tahoe)",
        "repo": "https://nullmothsystems.com/it-boots",
        "steps": [
            "Cek daftar GPU/mesin yang sudah terverifikasi berhasil boot di https://nullmothsystems.com/it-boots (arsitektur GSP: Turing GTX 16/RTX 20, Ampere RTX 30, Ada RTX 40, Blackwell RTX 50).",
            "BIOS wajib: Above 4G Decoding = Enabled, CSM = Disabled, Secure Boot = Disabled.",
            "OpenCore config.plist wajib: Misc -> Security -> SecureBootModel = Disabled, Booter -> Quirks -> ResizeAppleGpuBars = 0, hapus flag lama (nv_disable=1 / agdpmod=pikera). Jika tetap memakai WhateverGreen untuk iGPU, tambahkan gfxrst=4 di boot-args.",
            "Boot pertama ke macOS 15 Sequoia atau macOS 26 Tahoe (tampilan awal masih VESA; AMFIPass & csr-active-config sudah otomatis diatur).",
            "Download rilis & aplikasi pendamping 1401 dari https://github.com/nullmoth/nvidia-macos-driver lalu jalankan di macOS untuk memasang NVRM, NVAccel, NVRMFB, NVRMAGDC + NVMTLDriver.bundle.",
            "Reboot — cek About This Mac & Graphics/Displays untuk memastikan akselerasi Metal 3 aktif penuh di GPU NVIDIA Anda.",
        ],
    },
    {
        "id": "WiFiTahoeBridge",
        "title": "WiFiTahoeBridge — Broadcom Wi-Fi & AirDrop di macOS 26 Tahoe",
        "repo": "https://github.com/hamedafra/WiFiTahoeBridge",
        "steps": [
            "Pastikan 1-paket WiFiTahoeBridge aktif (Lilu + AMFIPass + IOSkywalkFamily + IO80211FamilyLegacy + AirPortBrcmNIC-Tahoe + WiFiTahoeBridge otomatis dipilih bersama).",
            "Boot ke macOS Tahoe — tidak perlu OCLP root patch; cek Wi-Fi & AirDrop langsung aktif di Control Center.",
        ],
    },
    {
        "id": "WTLWireless",
        "title": "WTLWireless — MediaTek MT7925 / AMD RZ717 Wi-Fi & BT (Sequoia & Tahoe)",
        "repo": "https://github.com/watchthelight-labs/WTLWireless",
        "steps": [
            "Kext eksperimental untuk MediaTek MT7925 (14C3-7925) & AMD RZ717 (14C3-0717). Backup EFI cadangan di USB sebelum memakai di mesin utama.",
            "Di macOS Tahoe 26 (26.7.1–26.7.3), WTLWirelessNative.kext menampilkan Wi-Fi bawaan di System Settings; pada versi lain berjalan lewat antarmuka Ethernet.",
            "Bluetooth dari modul yang sama ditangani oleh PlugIn WTLWirelessBt.kext + BlueToolFixup.kext (pastikan port USB BT internal sudah ter-map Internal 0xFF di XHUB).",
        ],
    },
    {
        "id": "AirportMtwlm",
        "title": "AirportMtwlm / YYavicWiFi — MediaTek MT7921 & MT7922 / RZ616 (Eksperimental)",
        "repo": "https://github.com/HackSucks/mtwlm",
        "steps": [
            "AirportMtwlm mendukung MediaTek MT7921/MT7921K/MT7922/RZ616/MT7925 via IO80211Controller (2.4/5 GHz).",
            "Untuk MT7922/RZ616 khusus macOS Sequoia 15.8.1 atau Tahoe 26.7.2, tersedia alternatif YYavicWiFi (https://github.com/yusufcanyavic/YYavicWiFi).",
            "Kext berstatus eksperimental — selalu simpan backup EFI kerja di USB.",
        ],
    },
    {
        "id": "QwzWifi",
        "title": "QwzWifi + QwzAirport — Qualcomm WCN7850 / FastConnect 7800 / NCM865 (Eksperimental)",
        "repo": "https://github.com/f0xeri/qwz-macos",
        "steps": [
            "QwzWifi.kext mendukung Qualcomm WCN7850 (17CB-1107 / NCM865). Pada macOS Tahoe 26.x, QwzAirport.kext otomatis mendampingi agar tampil di menu Wi-Fi bawaan.",
            "Pada macOS Sequoia atau versi < Tahoe, matikan QwzAirport dan hubungkan Wi-Fi melalui aplikasi HeliPort.",
            "Port USB Bluetooth WCN7850 tetap perlu dipetakan di XHUB USB Mapping dan selalu simpan EFI cadangan karena driver ini bersifat eksperimental.",
        ],
    },
    {
        "id": "AirportItlwm-Tahoe",
        "title": "AirportItlwm-Tahoe — Intel Wi-Fi 7 BE200 / AX210 / AX201 / AX211 (Tahoe + OCLP-CustoMac)",
        "repo": "https://github.com/kgp-macPro/AirportItlwm-Tahoe",
        "steps": [
            "Digunakan otomatis untuk Intel Wi-Fi 7 BE200 (8086-272B) atau mode AppleVTD DMA di macOS Tahoe 26 (DisableIoMapper = false).",
            "Pasang root patch Ventura Legacy Wireless menggunakan OCLP-CustoMac 3.0.0+ di dalam macOS setelah boot.",
            "Jika memakai BE200 di macOS 15 Sequoia, alternatif rilis tersedia di https://github.com/Ersiter/Eric-AirportItlwm.",
        ],
    },
]


def get_post_install_guides(checked_kext_names: Set[str], include_all: bool = True) -> List[Dict[str, object]]:
    """Return structured post-install guides, sorting active build guides to the top."""
    out: List[Dict[str, object]] = []
    for g in ALL_POST_INSTALL_GUIDES:
        is_active = g["id"] in checked_kext_names
        if include_all or is_active:
            item = dict(g)
            item["active"] = is_active
            out.append(item)
    out.sort(key=lambda x: (0 if x["active"] else 1))
    return out
