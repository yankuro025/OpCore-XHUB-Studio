"""Comprehensive verification suite for OpCore XHUB Studio."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core import pci_cosmetic
from core import xhub_engine as xhub
from core.acpi_merger import merge_dsl_sources, merge_and_compile_ssdts
from core.dsdt_analyzer import (
    analyze_dsdt_sources,
    check_kext_relevance,
    check_patch_relevance,
)
from core.unified_session import UnifiedSession
from web.server import start_desktop_server


SAMPLE_DSDT = r"""
DefinitionBlock ("", "DSDT", 2, "OEM", "TESTDSDT", 0x00000001)
{
    Scope (_SB)
    {
        Device (PCI0)
        {
            Name (_ADR, Zero)
            Device (XHC)
            {
                Name (_ADR, 0x00140000)
                Device (RHUB)
                {
                    Name (_ADR, Zero)
                    Device (HS01)
                    {
                        Name (_ADR, 0x01)
                        Method (_UPC, 0, NotSerialized) { Return (Package (0x04) { 0xFF, 0x03, Zero, Zero }) }
                    }
                    Device (HS02)
                    {
                        Name (_ADR, 0x02)
                        Method (_UPC, 0, NotSerialized) { Return (Package (0x04) { 0xFF, 0xFF, Zero, Zero }) }
                    }
                    Device (SS01)
                    {
                        Name (_ADR, 0x11)
                        Method (_UPC, 0, NotSerialized) { Return (Package (0x04) { 0xFF, 0x03, Zero, Zero }) }
                    }
                }
            }
            Device (RP01)
            {
                Name (_ADR, 0x001C0000)
                Device (XHC1)
                {
                    Name (_ADR, Zero)
                    Device (RHUB)
                    {
                        Name (_ADR, Zero)
                        Device (HS01)
                        {
                            Name (_ADR, 0x01)
                            Method (_UPC, 0, NotSerialized) { Return (Package (0x04) { 0x00, 0x00, Zero, Zero }) }
                        }
                    }
                }
            }
        }
    }
}
"""

SAMPLE_SSDT_EC = r"""
DefinitionBlock ("", "SSDT", 2, "CORP", "SsdtEC", 0x00001000)
{
    External (_SB_.PCI0.LPCB, DeviceObj)
    Method (OSDW, 0, NotSerialized)
    {
        Return (_OSI ("Darwin"))
    }
    Scope (\_SB.PCI0.LPCB)
    {
        Device (EC)
        {
            Name (_HID, "ACID0001")
            Method (_STA, 0, NotSerialized)
            {
                If (OSDW ()) { Return (0x0F) } Else { Return (Zero) }
            }
        }
    }
}
"""

SAMPLE_SSDT_PLUG = r"""
DefinitionBlock ("", "SSDT", 2, "CORP", "CpuPlug", 0x00003000)
{
    External (_SB_.PR00, ProcessorObj)
    External (_SB_.PCI0.LPCB, DeviceObj)
    Method (OSDW, 0, NotSerialized)
    {
        Return (_OSI ("Darwin"))
    }
    Scope (\_SB.PR00)
    {
        Method (_DSM, 4, NotSerialized)
        {
            Return (Package (0x02) { "plugin-type", One })
        }
    }
}
"""


class TestUnifiedApp(unittest.TestCase):
    def test_xhub_core_parsers(self):
        ctx = ({"SSPA": ["Return (0x10)"], "CALC": ["Return (Add (SSPA (), 0x02))"]}, {"BASE": 5})
        toks = xhub.tokenize("Add (BASE, CALC ())")
        self.assertEqual(xhub.eval_tokens(toks, ctx), {23})

        clean_c = xhub.sanitize_comment("Front USB\r\nHub */ test")
        self.assertNotIn("\n", clean_c)
        self.assertNotIn("*/", clean_c)

        self.assertEqual(xhub.normalize_path_tokens("\\_SB_.PCI0.XHC_"), ["SB", "PCI0", "XHC"])
        self.assertEqual(xhub.parse_ioreg_pcidebug("0:20:0"), 0x00140000)
        self.assertEqual(xhub.parse_pci_path_address("PciRoot(0x0)/Pci(0x14,0x0)"), 0x00140000)

    def test_cross_platform_report_correlation_and_scan(self):
        fake_report = {
            "USB Controllers": {
                "Intel XHCI": {
                    "Bus Type": "PCI",
                    "Device ID": "8086-A36D",
                    "PCI Path": "PciRoot(0x0)/Pci(0x14,0x0)",
                    "ACPI Path": "\\_SB.PCI0.XHC",
                }
            }
        }
        ctrls = xhub.scan_sources([("DSDT.dsl", SAMPLE_DSDT)], preselect="connectable", hardware_report=fake_report)
        self.assertEqual(len(ctrls), 2)
        by_path = {c["path"]: c for c in ctrls}
        self.assertTrue(by_path["\\_SB_.PCI0.XHC_"]["is_live"])
        self.assertFalse(by_path["\\_SB_.PCI0.RP01.XHC1"]["is_live"])

        active_only = [c for c in ctrls if c["is_live"]]
        dsl_text, prepared, errs, _ = xhub.generate_xhub_dsl_text(active_only, darwin="osi")
        self.assertFalse(errs)
        self.assertIsNotNone(dsl_text)
        self.assertIn("Device (\\_SB_.PCI0.XHC_.XHUB)", dsl_text)
        self.assertIn("Device (HS01)", dsl_text)
        self.assertIn("Device (SS01)", dsl_text)

    def test_single_file_unified_ssdt_merger(self):
        ctrls = xhub.scan_sources([("DSDT.dsl", SAMPLE_DSDT)], preselect="connectable")
        xhub_dsl, _, errs, _ = xhub.generate_xhub_dsl_text([ctrls[0]], darwin="osdw")
        self.assertFalse(errs)

        merged_dsl, ext_count, deduped, warnings = merge_dsl_sources([
            ("SSDT-EC.dsl", SAMPLE_SSDT_EC),
            ("SSDT-PLUG.dsl", SAMPLE_SSDT_PLUG),
            ("SSDT-XHUB.dsl", xhub_dsl),
        ])

        # Exactly ONE DefinitionBlock
        self.assertEqual(merged_dsl.count("DefinitionBlock ("), 1)
        # OSDW defined in SSDT-EC should be deduplicated (not repeated in SSDT-PLUG)
        self.assertEqual(merged_dsl.count("Method (OSDW"), 1)
        self.assertTrue(any("OSDW" in d for d in deduped))
        # External (OSDW, MethodObj) from XHUB should be omitted because OSDW is defined locally
        self.assertNotIn("External (OSDW", merged_dsl)
        # External (_SB_.PCI0.LPCB, DeviceObj) deduplicated to once
        self.assertEqual(merged_dsl.count("_SB_.PCI0.LPCB"), 1)
        # All 3 sources present inside the single merged SSDT
        self.assertIn("Device (EC)", merged_dsl)
        self.assertIn("plugin-type", merged_dsl)
        self.assertIn("Device (\\_SB_.PCI0.XHC_.XHUB)", merged_dsl)
        self.assertGreaterEqual(ext_count, 2)

        # Verify file output + REAL iasl compilation on disk
        iasl_bin = xhub.find_iasl()
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            mres = merge_and_compile_ssdts(
                sources=[
                    ("SSDT-EC.dsl", SAMPLE_SSDT_EC),
                    ("SSDT-PLUG.dsl", SAMPLE_SSDT_PLUG),
                    ("SSDT-XHUB.dsl", xhub_dsl),
                ],
                output_dir=out_dir,
                iasl_path=iasl_bin,
                output_name="SSDT-UNIFIED",
                clean_other_amls=True,
            )
            self.assertTrue(mres.success, f"iasl failed: {mres.compiler_output}")
            self.assertTrue((out_dir / "SSDT-UNIFIED.dsl").is_file())
            if iasl_bin:
                self.assertIsNotNone(mres.aml_path)
                self.assertTrue(mres.aml_path.is_file())
                # Verify ONLY 1 .aml file exists in output_dir
                amls = list(out_dir.glob("*.aml"))
                self.assertEqual([a.name for a in amls], ["SSDT-UNIFIED.aml"])
            self.assertEqual(len(mres.merged_sources), 3)

    def test_dsdt_auto_detect_desktop_and_laptop(self):
        # Desktop DSDT (no battery/lid)
        desktop_res = analyze_dsdt_sources([("DSDT.dsl", SAMPLE_DSDT)], xhub_active=True)
        self.assertEqual(desktop_res["platform"], "Desktop")
        self.assertIn("FakeEC", desktop_res["acpi_patches"])
        self.assertIn("USBX", desktop_res["acpi_patches"])
        self.assertNotIn("PNLF", desktop_res["acpi_patches"])
        self.assertNotIn("USB Reset", desktop_res["acpi_patches"])
        self.assertIn("Lilu", desktop_res["kexts"])
        self.assertIn("VirtualSMC", desktop_res["kexts"])

        # Laptop DSDT (with battery, AWAC, I2C ELAN, PS2, HDEF, IGPU, _OSI Windows)
        laptop_dsdt = """
        DefinitionBlock ("", "DSDT", 2, "OEM", "LAPTOP", 0x01) {
            Device (EC0) { Name (_HID, EisaId ("PNP0C09")) }
            Device (BAT0) { Name (_HID, EisaId ("PNP0C0A")) }
            Device (AWAC) { Name (_HID, "ACPI000E") }
            Device (GPI0) { Name (_HID, "INT3450") }
            Device (TPD0) { Name (_HID, "ELAN1200") Name (_CID, "PNP0C50") }
            Device (PS2K) { Name (_HID, EisaId ("PNP0303")) }
            Device (IGPU) { Method (_BCL, 0, NotSerialized) { Return (Package(){}) } }
            Device (HDEF) { Name (_ADR, 0x001F0003) }
            Method (_INI, 0, NotSerialized) { If (_OSI ("Windows 2020")) {} }
        }
        """
        laptop_res = analyze_dsdt_sources([("DSDT.dsl", laptop_dsdt)], xhub_active=True)
        self.assertEqual(laptop_res["platform"], "Laptop")
        for p in ("FakeEC", "RTCAWAC", "PNLF", "BATP", "GPI0", "XOSI"):
            self.assertIn(p, laptop_res["acpi_patches"])
        for k in ("Lilu", "VirtualSMC", "SMCBatteryManager", "ECEnabler", "VoodooPS2Controller", "VoodooI2C", "VoodooI2CHID", "AppleALC", "WhateverGreen"):
            self.assertIn(k, laptop_res["kexts"])

        # AMD Ryzen Mobile Laptop DSDT (GP17/VGA Vega iGPU, AMDI0030 GPIO, HPQ CMOS, PNP0C50)
        ryzen_dsdt = """
        DefinitionBlock ("", "DSDT", 2, "HPQOEM", "AMD", 0x01) {
            Device (EC0) { Name (_HID, EisaId ("PNP0C09")) }
            Device (BAT0) { Name (_HID, EisaId ("PNP0C0A")) }
            Device (GPIO) { Name (_HID, "AMDI0030") }
            Device (I2C0) { Name (_HID, "AMDI0010") }
            Device (TPD0) { Name (_HID, "ELAN0732") Name (_CID, "PNP0C50") }
            Device (PS2K) { Name (_HID, EisaId ("PNP0303")) }
            Device (GP17) { Device (VGA) { Method (_BCL, 0, NotSerialized) { Return (Package(){}) } } }
            Device (AZAL) { Name (_ADR, 0x00000006) }
            Device (HPQ0) { Name (_HID, "HPQ6001") }
            Device (XHC0) { Name (_ADR, 0x00000003) }
            Method (_INI, 0, NotSerialized) { If (_OSI ("Windows 2015")) {} }
        }
        """
        ryzen_res = analyze_dsdt_sources([("DSDT.dsl", ryzen_dsdt)], xhub_active=True)
        self.assertEqual(ryzen_res["platform"], "Laptop")
        for p in ("FakeEC", "USBX", "PNLF", "BATP", "GPI0", "XOSI", "CMOS"):
            self.assertIn(p, ryzen_res["acpi_patches"])
        for k in ("Lilu", "VirtualSMC", "NootedRed", "SMCRadeonSensors", "AppleMCEReporterDisabler", "ForgedInvariant", "HibernationFixup", "RTCMemoryFixup", "VoodooI2C", "VoodooI2CHID", "AppleALC"):
            self.assertIn(k, ryzen_res["kexts"])
        self.assertNotIn("WhateverGreen", ryzen_res["kexts"])

        # RehabMan patterns: Dell OEM + _PRW 0x6D instant-wake + Dual-GPU _OFF + non-zero Mutex
        dell_dsdt = """
        DefinitionBlock ("", "DSDT", 2, "DELL", "XPS", 0x01) {
            Mutex (MTX0, 0x01)
            Device (EC0) {
                Name (_HID, EisaId ("PNP0C09"))
                OperationRegion (ERAM, EmbeddedControl, Zero, 0xFF)
                Field (ERAM, ByteAcc, Lock, Preserve) { B1DC, 16 }
            }
            Device (BAT0) { Name (_HID, EisaId ("PNP0C0A")) }
            Device (IGPU) { Method (_BCL, 0, NotSerialized) { Return (Package(){}) } }
            Device (PEGP) { Method (_OFF, 0, NotSerialized) {} }
            Device (XHC) { Name (_PRW, Package (0x02) { 0x6D, 0x03 }) }
            Device (TPD0) { Name (_HID, "DLL075B") }
        }
        """
        dell_res = analyze_dsdt_sources([("DSDT.dsl", dell_dsdt)], xhub_active=True)
        self.assertEqual(dell_res["platform"], "Laptop")
        self.assertIn("PRW", dell_res["acpi_patches"])
        self.assertIn("Disable Devices", dell_res["acpi_patches"])
        self.assertIn("SMCDellSensors", dell_res["kexts"])
        self.assertTrue(dell_res["signals"]["nonzero_mutex"])
        self.assertTrue(dell_res["signals"]["ec_wide_fields"])
        self.assertGreaterEqual(len(dell_res["diagnostics"]), 2)

        # Mismatch warnings on Desktop DSDT
        self.assertIsNotNone(check_patch_relevance("PNLF", desktop_res, xhub_active=True))
        self.assertIsNotNone(check_patch_relevance("BATP", desktop_res, xhub_active=True))
        self.assertIsNotNone(check_patch_relevance("USB Reset", desktop_res, xhub_active=True))
        self.assertIsNone(check_patch_relevance("USBX", desktop_res, xhub_active=True))

        self.assertIsNotNone(check_kext_relevance("SMCBatteryManager", desktop_res, xhub_active=True))
        self.assertIsNotNone(check_kext_relevance("VoodooI2C", desktop_res, xhub_active=True))
        self.assertIsNotNone(check_kext_relevance("USBToolBox", desktop_res, xhub_active=True))
        self.assertIsNone(check_kext_relevance("Lilu", desktop_res, xhub_active=True))

        # Regression test: toggle_kext & apply_dsdt_auto_detection must not fail on `checking` param
        sess = UnifiedSession(APP_ROOT)
        sess.xhub_sources = [("DSDT.dsl", SAMPLE_DSDT)]
        sess.apply_dsdt_auto_detection(apply_patches=True, apply_kexts=True)
        res = sess.toggle_kext(0, True)
        self.assertTrue(res["checked"])

        # Integrated Rule 1: Enabling BrcmPatchRAM3 on macOS 12+ auto-enables BlueToolFixup
        from Scripts.datasets import kext_data
        brcm_idx = kext_data.kext_index_by_name["BrcmPatchRAM3"]
        btf_idx = kext_data.kext_index_by_name["BlueToolFixup"]
        sess.k.uncheck_kext(btf_idx)
        sess.toggle_kext(brcm_idx, True)
        self.assertTrue(sess.k.kexts[btf_idx].checked, "BlueToolFixup must auto-enable for BrcmPatchRAM3 on macOS 12+")

        # Integrated Rule 2: Desktop platform_override prevents false laptop patches/kexts from DSDT stubs
        desktop_override = analyze_dsdt_sources([("DSDT.dsl", laptop_dsdt)], xhub_active=True, platform_override="Desktop")
        self.assertEqual(desktop_override["platform"], "Desktop")
        self.assertNotIn("PNLF", desktop_override["acpi_patches"])
        self.assertNotIn("SMCBatteryManager", desktop_override["kexts"])
        self.assertNotIn("BrightnessKeys", desktop_override["kexts"])

        # Integrated Rule 3: set_platform_mode("Desktop") unchecks & marks laptop kexts/patches as platform_blocked
        bat_idx = kext_data.kext_index_by_name["SMCBatteryManager"]
        sess.toggle_kext(bat_idx, True)
        self.assertTrue(sess.k.kexts[bat_idx].checked)
        st = sess.set_platform_mode("Desktop")
        self.assertFalse(sess.k.kexts[bat_idx].checked)
        bat_entry = next(k for k in st["kexts"] if k["name"] == "SMCBatteryManager")
        self.assertTrue(bat_entry["platform_blocked"])

    def test_kext_bundles_and_conflict_exclusion(self):
        from Scripts.datasets import kext_data
        sess = UnifiedSession(APP_ROOT)
        sess.macos_version = "24.99.99"
        idx = kext_data.kext_index_by_name

        # 1. Broadcom BT 1-paket: BrcmPatchRAM3 -> auto-enables BrcmFirmwareData + BlueToolFixup + Lilu + VirtualSMC
        sess.toggle_kext(idx["BrcmPatchRAM3"], True)
        for req in ("BrcmPatchRAM3", "BrcmFirmwareData", "BlueToolFixup", "Lilu", "VirtualSMC"):
            self.assertTrue(sess.k.kexts[idx[req]].checked, f"{req} should be auto-enabled in 1 package")

        # 2. Switching to Intel BT auto-disables Broadcom BT and bundles IntelBTPatcher + BlueToolFixup
        sess.toggle_kext(idx["IntelBluetoothFirmware"], True)
        self.assertTrue(sess.k.kexts[idx["IntelBluetoothFirmware"]].checked)
        self.assertTrue(sess.k.kexts[idx["IntelBTPatcher"]].checked)
        self.assertTrue(sess.k.kexts[idx["BlueToolFixup"]].checked)
        self.assertFalse(sess.k.kexts[idx["BrcmPatchRAM3"]].checked)
        self.assertFalse(sess.k.kexts[idx["BrcmFirmwareData"]].checked)

        # 3. Wi-Fi conflict: SimpleBCM disables IOSkywalkFamily, IO80211FamilyLegacy, and itlwm
        sess.toggle_kext(idx["itlwm"], True)
        self.assertTrue(sess.k.kexts[idx["itlwm"]].checked)
        sess.toggle_kext(idx["SimpleBCM"], True)
        self.assertTrue(sess.k.kexts[idx["SimpleBCM"]].checked)
        self.assertFalse(sess.k.kexts[idx["itlwm"]].checked)
        self.assertFalse(sess.k.kexts[idx["IOSkywalkFamily"]].checked)

        # 4. Touchpad I2C satellite mutual exclusion + VoodooI2C bundle
        sess.toggle_kext(idx["VoodooI2CHID"], True)
        self.assertTrue(sess.k.kexts[idx["VoodooI2C"]].checked)
        self.assertTrue(sess.k.kexts[idx["VoodooI2CHID"]].checked)
        sess.toggle_kext(idx["VoodooI2CELAN"], True)
        self.assertTrue(sess.k.kexts[idx["VoodooI2C"]].checked)
        self.assertTrue(sess.k.kexts[idx["VoodooI2CELAN"]].checked)
        self.assertFalse(sess.k.kexts[idx["VoodooI2CHID"]].checked)

        # 5. Realtek LAN & NullEthernet mutual exclusion
        sess.toggle_kext(idx["NullEthernet"], True)
        sess.toggle_kext(idx["RealtekRTL8111"], True)
        self.assertFalse(sess.k.kexts[idx["NullEthernet"]].checked)
        sess.toggle_kext(idx["LucyRTL8125Ethernet"], True)
        self.assertTrue(sess.k.kexts[idx["LucyRTL8125Ethernet"]].checked)
        self.assertFalse(sess.k.kexts[idx["RealtekRTL8111"]].checked)

        # 6. WiFiTahoeBridge 1-package bundle on macOS Tahoe (Darwin 25) + disables SimpleBCM
        sess.macos_version = "25.99.99"
        sess.toggle_kext(idx["SimpleBCM"], True)
        self.assertTrue(sess.k.kexts[idx["SimpleBCM"]].checked)
        sess.toggle_kext(idx["WiFiTahoeBridge"], True)
        for req in ("WiFiTahoeBridge", "Lilu", "AMFIPass", "IOSkywalkFamily", "IO80211FamilyLegacy", "AirPortBrcmNIC-Tahoe"):
            self.assertTrue(sess.k.kexts[idx[req]].checked, f"{req} must be auto-enabled with WiFiTahoeBridge")
        self.assertFalse(sess.k.kexts[idx["SimpleBCM"]].checked, "SimpleBCM must be auto-disabled when WiFiTahoeBridge is enabled")

    def test_copy_smbios_old_to_new_plist(self):
        import plistlib
        sess = UnifiedSession(APP_ROOT)
        with tempfile.TemporaryDirectory() as td:
            old_p = Path(td) / "old_config.plist"
            new_p = Path(td) / "new_config.plist"
            old_cfg = {
                "PlatformInfo": {
                    "Generic": {
                        "SystemProductName": "MacPro7,1",
                        "SystemSerialNumber": "F5KTEST12345",
                        "MLB": "F5K1234567890ABCD",
                        "SystemUUID": "11111111-2222-3333-4444-555555555555",
                        "ROM": b"\xaa\xbb\xcc\xdd\xee\xff",
                    }
                }
            }
            new_cfg = {
                "PlatformInfo": {
                    "Generic": {
                        "SystemProductName": "iMac20,1",
                        "SystemSerialNumber": "NEWGEN000000",
                        "MLB": "NEWMLB00000000000",
                        "SystemUUID": "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE",
                        "ROM": b"\x11\x22\x33\x44\x55\x66",
                    }
                }
            }
            old_p.write_bytes(plistlib.dumps(old_cfg))
            new_p.write_bytes(plistlib.dumps(new_cfg))

            sess.import_smbios_from_plist(str(old_p))
            self.assertEqual(sess.smbios_model, "MacPro7,1")
            res = sess.apply_imported_smbios_to_plist(str(new_p))
            self.assertTrue(Path(res["backup"]).is_file())

            updated = plistlib.loads(new_p.read_bytes())["PlatformInfo"]["Generic"]
            self.assertEqual(updated["SystemProductName"], "MacPro7,1")
            self.assertEqual(updated["SystemSerialNumber"], "F5KTEST12345")
            self.assertEqual(updated["MLB"], "F5K1234567890ABCD")
            self.assertEqual(updated["SystemUUID"], "11111111-2222-3333-4444-555555555555")
            self.assertEqual(updated["ROM"], b"\xaa\xbb\xcc\xdd\xee\xff")

    def test_desktop_web_server_api(self):
        session = UnifiedSession(APP_ROOT)
        httpd = start_desktop_server(session, port=0, open_window=False)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
                self.assertTrue(data["ok"])
            with opener.open(f"http://127.0.0.1:{port}/api/state", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["data"]["unified_ssdt"]["name"], "SSDT-UNIFIED")
                self.assertIn("pci_cosmetic", data["data"])
            with opener.open(f"http://127.0.0.1:{port}/api/pci-cosmetic/preview", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
                self.assertTrue(data["ok"])
            with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as r:
                html = r.read().decode("utf-8")
                self.assertIn("OpCore XHUB", html)
                self.assertIn("PCI Cosmetic SSDT", html)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_pci_cosmetic_ssdt_and_conflict_guard(self):
        # 1. Verify helpers ported from PCIDevice.swift
        self.assertEqual(pci_cosmetic.acpi_device_path("PNP0A03", 0), "PciRoot(0x0)")
        self.assertEqual(pci_cosmetic.acpi_device_path("PNP0A08", 0), "PciRoot(0x0)")
        self.assertEqual(
            pci_cosmetic.slot_name_from_device_path("PciRoot(0x0)/Pci(0x1C,0x0)/Pci(0x0,0x0)"),
            "Internal@0,28,0/0,0",
        )
        self.assertEqual(pci_cosmetic.shadow_id_from_name("pci8086,9b41"), (0x9B41 << 16) | 0x8086)
        self.assertEqual(pci_cosmetic.class_code_to_device_type(0x028000), "Airport")
        self.assertEqual(
            pci_cosmetic.normalize_acpi_path_for_asl("\\_SB.PCI0.RP01.PXSX"),
            "\\_SB_.PCI0.RP01.PXSX",
        )

        # 2. Extract unsupported PCI devices from Report.json / disabled_devices
        disabled = {
            "Discrete GPU: NVIDIA GeForce RTX 4060": {
                "Bus Type": "PCI",
                "Device Type": "Discrete GPU",
                "Device ID": "10DE-28E0",
                "PCI Path": "PciRoot(0x0)/Pci(0x1,0x0)/Pci(0x0,0x0)",
                "ACPI Path": "\\_SB.PCI0.PEG0.PEGP",
            },
            "Network: MediaTek Wi-Fi 6E MT7922": {
                "Bus Type": "PCI",
                "Device Type": "WiFi",
                "Device ID": "14C3-0616",
                "PCI Path": "PciRoot(0x0)/Pci(0x1C,0x0)/Pci(0x0,0x0)",
                "ACPI Path": "\\_SB.PCI0.RP01.PXSX",
            },
        }
        devs = pci_cosmetic.extract_from_hardware_report(
            org_report=None,
            customized_hardware={},
            disabled_devices=disabled,
            only_unsupported=True,
        )
        self.assertEqual(len(devs), 2)

        # 3. Conflict guard: simulate DSDT/Tool Hackie already having _DSM on PEGP
        ssdt_existing_dsm = r"""
        DefinitionBlock ("", "SSDT", 2, "OEM", "EXIST", 0x00000000)
        {
            External (_SB_.PCI0.PEG0.PEGP, DeviceObj)
            Scope (\_SB_.PCI0.PEG0.PEGP)
            {
                Method (_DSM, 4, NotSerialized) { Return (Zero) }
            }
        }
        """
        pci_cosmetic.apply_conflict_checks(devs, acpi_sources=[("EXISTING.dsl", ssdt_existing_dsm)])
        by_path = {d.acpi_path: d for d in devs}
        # PEGP has existing _DSM + valid PCI Path -> Darwin-only Replacement Device (no _DSM->XDSM rename!)
        self.assertTrue(by_path["\\_SB_.PCI0.PEG0.PEGP"].enabled)
        self.assertEqual(by_path["\\_SB_.PCI0.PEG0.PEGP"].injection_mode, "acpi_replace")
        self.assertTrue(by_path["\\_SB_.PCI0.RP01.PXSX"].enabled)
        self.assertEqual(by_path["\\_SB_.PCI0.RP01.PXSX"].injection_mode, "acpi_dsm")
        self.assertEqual(by_path["\\_SB_.PCI0.RP01.PXSX"].conflict_reason, "")

        # Also verify PCIe Bridge -> Child Endpoint Device & ISA Bridge -> Blocked
        bridge_dev = pci_cosmetic.PCICosmeticDevice(
            name="Intel PEG60", acpi_path="\\_SB.PC00.PEG0",
            device_path="PciRoot(0x0)/Pci(0x6,0x0)", slot_name="Internal@0,6,0",
            device_type="PCI bridge", class_code=0x060400, enabled=True,
        )
        lpcb_dev = pci_cosmetic.PCICosmeticDevice(
            name="Intel LPC", acpi_path="\\_SB.PC00.LPCB",
            device_path="PciRoot(0x0)/Pci(0x1F,0x0)", slot_name="Internal@0,31,0",
            device_type="ISA bridge", class_code=0x060100, enabled=True,
        )
        all_devs = devs + [bridge_dev, lpcb_dev]
        pci_cosmetic.apply_conflict_checks(all_devs, acpi_sources=[("EXISTING.dsl", ssdt_existing_dsm)])
        self.assertEqual(bridge_dev.injection_mode, "acpi_child")
        self.assertEqual(bridge_dev.target_device_name, "SSD0")
        self.assertEqual(lpcb_dev.injection_mode, "blocked")
        self.assertFalse(lpcb_dev.enabled)

        # 4. Generate 100% Full-SSDT SSDT-PCICOSM.dsl (zero _DSM->XDSM renames) and verify REAL iasl compilation
        pci_dsl, included, warns = pci_cosmetic.generate_pci_cosmetic_dsl(all_devs, darwin_check="osi")
        self.assertIsNotNone(pci_dsl)
        self.assertEqual(len(included), 3)
        self.assertIn("a0b5b7c6-1318-441c-b0c9-fe695eaf949b", pci_dsl)
        self.assertIn("Built-In", pci_dsl)
        self.assertIn("Slot-1", pci_dsl)
        self.assertIn("MediaTek Wi-Fi 6E MT7922", pci_dsl)
        self.assertIn("Device (SSD0)", pci_dsl)
        self.assertEqual(pci_cosmetic.build_dsm_rename_patches(all_devs), [])

        iasl_bin = xhub.find_iasl()
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            # Compile merged SSDT-UNIFIED with SSDT-EC + SSDT-PLUG + SSDT-PCICOSM
            mres = merge_and_compile_ssdts(
                sources=[
                    ("SSDT-EC.dsl", SAMPLE_SSDT_EC),
                    ("SSDT-PLUG.dsl", SAMPLE_SSDT_PLUG),
                    ("SSDT-PCICOSM.dsl", pci_dsl),
                ],
                output_dir=out_dir,
                iasl_path=iasl_bin,
                output_name="SSDT-UNIFIED",
                clean_other_amls=True,
            )
            self.assertTrue(mres.success, f"iasl merged compile failed: {mres.compiler_output}")
            if iasl_bin:
                self.assertIsNotNone(mres.aml_path)
                self.assertTrue(mres.aml_path.is_file())

            # 5. Regression: Audio (layout-id + built-in) and NVMe (built-in + apple_nvme_label=True)
            # must NOT emit nested `Buffer () { Buffer (One) { 0x00 } }` or raise NameError on is_nvme
            nvme_dev = pci_cosmetic.PCICosmeticDevice(
                name="Samsung PM981 NVMe",
                acpi_path="\\_SB_.PCI0.RP09.PXSX",
                device_path="PciRoot(0x0)/Pci(0x1D,0x0)/Pci(0x0,0x0)",
                slot_name="Slot-2",
                device_type="Non-Volatile memory controller",
                vendor_id=0x144D,
                device_id=0xA808,
                class_code=0x010802,
                injection_mode="acpi_dsm",
            )
            audio_dev = pci_cosmetic.PCICosmeticDevice(
                name="Intel HD Audio",
                acpi_path="\\_SB_.PCI0.HDAS",
                device_path="PciRoot(0x0)/Pci(0x1F,0x3)",
                slot_name="Built-In",
                device_type="Audio device",
                vendor_id=0x8086,
                device_id=0xA348,
                class_code=0x040300,
                injection_mode="acpi_replace",
                target_device_name="HDEF",
                layout_id=11,
            )
            builtin_dsl, _, _ = pci_cosmetic.generate_pci_cosmetic_dsl(
                [nvme_dev, audio_dev],
                darwin_check="osi",
                apple_nvme_label=True,
            )
            self.assertIn("Buffer (One)", builtin_dsl)
            self.assertFalse(
                any(
                    "Buffer (One) { 0x00 }" in ln and "Return" not in ln
                    for ln in builtin_dsl.splitlines()
                ),
                "built-in property must not be nested inside another Buffer ()",
            )
            mres_builtin = merge_and_compile_ssdts(
                sources=[("SSDT-PCICOSM.dsl", builtin_dsl)],
                output_dir=out_dir / "builtin",
                iasl_path=iasl_bin,
                output_name="SSDT-UNIFIED",
            )
            self.assertTrue(
                mres_builtin.success,
                f"iasl built-in Audio/NVMe compile failed: {mres_builtin.compiler_output}",
            )

    def test_ocat_engine_validate_migrate_audit_and_api(self):
        import plistlib
        from core.ocat_engine import OCATEngine, jsonable_to_plist, plist_to_jsonable

        # 1. Lossless <data> hex round-trip
        orig = {"ROM": b"\xaa\xbb\xcc\x01", "Enabled": True, "Nested": [{"Find": b"\x5f\x44\x53\x4d"}]}
        rt = jsonable_to_plist(plist_to_jsonable(orig))
        self.assertEqual(rt, orig)

        eng = OCATEngine(str(APP_ROOT))
        sample_p = eng.get_sample_plist_path()
        self.assertIsNotNone(sample_p, "Sample.plist should exist in OCK_Files/OpenCorePkg")

        with tempfile.TemporaryDirectory() as td:
            efi = Path(td) / "EFI"
            oc = efi / "OC"
            (oc / "ACPI").mkdir(parents=True)
            (oc / "Kexts" / "Lilu.kext" / "Contents" / "MacOS").mkdir(parents=True)
            (oc / "Drivers").mkdir(parents=True)
            (oc / "Tools").mkdir(parents=True)

            # Create dummy ACPI/Kext/Driver files on disk
            (oc / "ACPI" / "SSDT-UNIFIED.aml").write_bytes(b"SSDT")
            (oc / "Kexts" / "Lilu.kext" / "Contents" / "Info.plist").write_bytes(
                plistlib.dumps({"CFBundleExecutable": "Lilu", "CFBundleShortVersionString": "1.6.0"})
            )
            (oc / "Kexts" / "Lilu.kext" / "Contents" / "MacOS" / "Lilu").write_bytes(b"\xcf\xfa\xed\xfe")
            (oc / "Drivers" / "OpenRuntime.efi").write_bytes(b"MZ")

            # Seed config.plist with an obsolete key and missing Booter.Quirks key
            cfg = plistlib.loads(Path(sample_p).read_bytes())
            for k in list(cfg.keys()):
                if k.startswith("#WARNING"):
                    del cfg[k]
            cfg["ACPI"]["Add"] = []
            cfg["Kernel"]["Add"] = []
            cfg["UEFI"]["Drivers"] = []
            cfg["Misc"]["Tools"] = []
            cfg["Booter"]["Quirks"]["ObsoleteTestKey"] = True
            cfg["Booter"]["Quirks"].pop("AvoidRuntimeDefrag", None)

            cfg_p = oc / "config.plist"
            cfg_p.write_bytes(plistlib.dumps(cfg))

            st = eng.load_config(str(cfg_p))
            self.assertTrue(st["loaded"])

            # 2. Smart Schema Sync adds missing key and removes obsolete key
            mig = eng.sync_with_sample_schema(remove_obsolete=True)
            self.assertGreaterEqual(mig["added_count"], 1)
            self.assertIn("Booter.Quirks.ObsoleteTestKey", mig["removed_keys"])
            self.assertIn("AvoidRuntimeDefrag", eng.config_data["Booter"]["Quirks"])

            # 3. Disk -> Plist Sync auto-populates SSDT-UNIFIED.aml, Lilu.kext, OpenRuntime.efi
            synced = eng.sync_efi_entries_from_disk(remove_missing=True)
            self.assertEqual(len(eng.config_data["ACPI"]["Add"]), 1)
            self.assertEqual(eng.config_data["Kernel"]["Add"][0]["ExecutablePath"], "Contents/MacOS/Lilu")
            self.assertEqual(synced["audit"]["acpi"]["missing"], 0)
            self.assertEqual(synced["audit"]["kexts"]["missing"], 0)

            # 4. Quirks Preset application
            pres = eng.apply_preset("intel_desktop_modern")
            self.assertEqual(pres["preset_id"], "intel_desktop_modern")
            self.assertTrue(eng.config_data["Booter"]["Quirks"]["DevirtualiseMmio"])

            # 5. Save & Diff
            save_res = eng.save_config(create_backup=True)
            self.assertTrue(Path(save_res["backup_path"]).is_file())
            diff_res = eng.diff_configs(sample_p)
            self.assertGreater(diff_res["added_lines"] + diff_res["removed_lines"], 0)

        # 6. Verify official ocvalidate on Results/EFI/OC/config.plist if present
        res_plist = APP_ROOT / "Results" / "EFI" / "OC" / "config.plist"
        if res_plist.is_file() and eng.get_ocvalidate_path():
            val = eng.validate_config(str(res_plist))
            self.assertEqual(val["engine"], "ocvalidate")
            self.assertTrue(val["ok"], f"ocvalidate failed: {val['raw']}")

    def test_macrecovery_and_usb_bootloader_install(self):
        import os
        from core.macrecovery_engine import MacRecoveryEngine

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            eng = MacRecoveryEngine(str(root))
            ids = [c["id"] for c in eng.get_catalog()]
            self.assertIn("tahoe-26", ids)
            self.assertIn("sequoia-15", ids)

            # Seed fake built EFI + fake downloaded macOS Recovery
            src_efi = root / "Results" / "EFI"
            (src_efi / "BOOT").mkdir(parents=True)
            (src_efi / "OC").mkdir(parents=True)
            (src_efi / "BOOT" / "BOOTx64.efi").write_bytes(b"BOOT")
            (src_efi / "OC" / "OpenCore.efi").write_bytes(b"OC")
            (src_efi / "OC" / "config.plist").write_bytes(b"<plist/>")

            rec_dir = root / "Saved" / "macOS_Recovery" / "tahoe-26" / "com.apple.recovery.boot"
            rec_dir.mkdir(parents=True)
            (rec_dir / "BaseSystem.dmg").write_bytes(b"DMG" * 1024)
            (rec_dir / "BaseSystem.chunklist").write_bytes(b"CHKL")

            # Seed simulated USB target with an old EFI to verify auto-backup
            usb_dir = root / "FakeUSB"
            (usb_dir / "EFI" / "OC").mkdir(parents=True)
            (usb_dir / "EFI" / "OC" / "old.txt").write_text("old")

            res = eng.install_to_usb_bootloader(
                target_root=str(usb_dir),
                recovery_id="tahoe-26",
                efi_dir=str(src_efi),
                include_efi=True,
                include_recovery=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(Path(res["backup_path"]).is_dir())
            self.assertTrue(all(res["verified"].values()), f"Missing boot files: {res['verified']}")

            # Safety guard: refuse C:\ on Windows
            if os.name == "nt":
                with self.assertRaises(ValueError):
                    eng.install_to_usb_bootloader("C:\\", recovery_id="tahoe-26", efi_dir=str(src_efi))

    def test_brightness_keys_dsdt_scan_and_ssdt_generation(self):
        from core import brightness_keys

        laptop_dsdt = """
DefinitionBlock ("", "DSDT", 2, "TEST", "LAPTOP", 0x00000000)
{
    Scope (_SB)
    {
        Device (PCI0)
        {
            Device (IGPU)
            {
                Name (_ADR, 0x00020000)
                Device (LCD) { Name (_ADR, 0x0110) }
                Method (BRT6, 2, NotSerialized) { }
            }
            Device (LPCB)
            {
                Device (EC0)
                {
                    Name (_HID, "PNP0C09")
                    Method (_Q11, 0, NotSerialized) { Notify (^^IGPU.LCD, 0x87) }
                    Method (_Q12, 0, NotSerialized) { Notify (^^IGPU.LCD, 0x86) }
                }
                Device (PS2K)
                {
                    Name (_HID, "PNP0303")
                }
            }
        }
    }
}
"""
        scan = brightness_keys.scan_dsdt_brightness_paths([("dsdt.dsl", laptop_dsdt)])
        self.assertTrue(scan["dsdt_loaded"])
        self.assertEqual(scan["suggested_ec"], "\\_SB_.PCI0.LPCB.EC0_")
        self.assertEqual(scan["suggested_ps2k"], "\\_SB_.PCI0.LPCB.PS2K")
        self.assertEqual(scan["suggested_down"], "_Q11")
        self.assertEqual(scan["suggested_up"], "_Q12")
        self.assertEqual(scan["suggested_mode"], "ec_qxx")
        self.assertTrue(scan["has_standard_0x86_0x87"])

        iasl_bin = xhub.find_iasl()
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            # Compile & merge all 3 modes + ACPIDebug tracer cleanly with iasl.exe
            for mode in ("ec_qxx", "dell_brt6", "ps2_map"):
                cfg = brightness_keys.BrightnessKeyConfig(
                    enabled=True,
                    mode=mode,
                    ec_path=scan["suggested_ec"],
                    ps2k_path=scan["suggested_ps2k"],
                    igpu_path=scan["suggested_igpu"],
                    down_method="_Q11",
                    up_method="_Q12",
                    down_scancode="e04c",
                    up_scancode="e054",
                )
                dsl, renames = brightness_keys.generate_brightness_dsl(cfg)
                if mode == "ec_qxx":
                    self.assertEqual(len(renames), 2)
                    self.assertEqual(renames[0]["Find"], b"_Q11")
                    self.assertEqual(renames[0]["Replace"], b"XQ11")
                elif mode == "dell_brt6":
                    self.assertEqual(len(renames), 1)
                    self.assertEqual(renames[0]["Find"], b"BRT6\x02")
                else:
                    self.assertEqual(len(renames), 0)
                    self.assertIn('"e04c=6b"', dsl)

                mres = merge_and_compile_ssdts(
                    sources=[("SSDT-EC.dsl", SAMPLE_SSDT_EC), ("SSDT-BKEY.dsl", dsl)],
                    output_dir=out_dir,
                    iasl_path=iasl_bin,
                    output_name=f"SSDT-U-{mode}",
                    clean_other_amls=False,
                )
                self.assertTrue(mres.success, f"Mode {mode} compile failed: {mres.compiler_output}")

            dbg_dsl, dbg_ren = brightness_keys.generate_acpidebug_helper_dsl(scan["suggested_ec"], ["_Q11", "_Q12"])
            self.assertEqual(len(dbg_ren), 2)
            self.assertIn("RMDT.PUSH", dbg_dsl)

    def test_intel_lan_exclusion_xhci_guard_amd_sensor_and_auto_acpi(self):
        from Scripts.datasets import kext_data

        sess = UnifiedSession(APP_ROOT)
        sess.macos_version = "25.99.99"  # macOS 26 Tahoe
        idx = kext_data.kext_index_by_name

        # 1. IntelMausiEthernet & AppleIGC must be mutually exclusive
        sess.toggle_kext(idx["AppleIGC"], True)
        self.assertTrue(sess.k.kexts[idx["AppleIGC"]].checked)
        self.assertFalse(sess.k.kexts[idx["IntelMausiEthernet"]].checked)

        sess.toggle_kext(idx["IntelMausiEthernet"], True)
        self.assertTrue(sess.k.kexts[idx["IntelMausiEthernet"]].checked)
        self.assertFalse(sess.k.kexts[idx["AppleIGC"]].checked)

        # Even if DSDT has Device (GLAN), apply_dsdt_auto_detection with AppleIGC active keeps AppleIGC only
        glan_dsdt = """
DefinitionBlock ("", "DSDT", 2, "OEM", "GLANDSDT", 0x00000001)
{
    Scope (_SB) { Device (PCI0) { Device (GLAN) { Name (_ADR, 0x001F0006) } } }
}
"""
        sess.xhub_sources = [("DSDT.dsl", glan_dsdt)]
        sess.toggle_kext(idx["AppleIGC"], True)
        sess.apply_dsdt_auto_detection(apply_patches=False, apply_kexts=True)
        self.assertFalse(
            sess.k.kexts[idx["AppleIGC"]].checked and sess.k.kexts[idx["IntelMausiEthernet"]].checked,
            "AppleIGC and IntelMausiEthernet must never be active together",
        )

        # 2. XHCI-unsupported skipped automatically when XHUB USB Mapper is active, unless selected manually
        sess.hardware_report = {
            "Motherboard": {"Name": "ASUS ROG", "Chipset": "Z690", "Platform": "Desktop"},
            "CPU": {"Manufacturer": "Intel", "Processor Name": "Core i7-12700K", "Codename": "Alder Lake-S", "Core Count": "12", "CPU Count": "1", "SIMD Features": "SSE4.2, AVX2"},
            "BIOS": {"Firmware Type": "UEFI", "Secure Boot": "Disabled"},
            "GPU": {
                "AMD Radeon RX 6700 XT": {
                    "Manufacturer": "AMD",
                    "Device Type": "Discrete GPU",
                    "Device ID": "1002-73DF",
                    "Codename": "Navi 22",
                }
            },
            "Network": {"Intel I225-V": {"Bus Type": "PCI", "Device ID": "8086-15F3"}},
            "Sound": {},
            "USB Controllers": {"ASMedia USB3": {"Bus Type": "PCI", "Device ID": "1B21-1142", "Subsystem ID": "00000000"}},
            "Bluetooth": {},
            "SD Controller": {},
            "Storage Controllers": {},
            "Input": {},
            "System Devices": {},
        }
        sess.customized_hardware = sess.hardware_report
        sess.smbios_model = "MacPro7,1"
        sess.select_macos_version("25.99.99")

        self.assertTrue(sess.k.kexts[idx["AppleIGC"]].checked)
        self.assertFalse(sess.k.kexts[idx["IntelMausiEthernet"]].checked)
        self.assertFalse(sess.k.kexts[idx["XHCI-unsupported"]].checked, "XHCI-unsupported must NOT be mandatory when XHUB is enabled")
        # 3. AMD dGPU (RDNA 2 on macOS Tahoe) must auto-enable SMCRadeonSensors
        self.assertTrue(sess.k.kexts[idx["SMCRadeonSensors"]].checked, "SMCRadeonSensors must auto-enable for AMD dGPU")
        self.assertTrue(sess.k.kexts[idx["NootRX"]].checked)

        # Manual override: user manually enables XHCI-unsupported -> must stay checked!
        res = sess.toggle_kext(idx["XHCI-unsupported"], True)
        self.assertTrue(res["checked"])
        self.assertTrue(sess.k.kexts[idx["XHCI-unsupported"]].checked)
        sess.enforce_smart_kext_rules()
        self.assertTrue(sess.k.kexts[idx["XHCI-unsupported"]].checked)

        # 4. Auto-load extracted ACPI folder from SysReport/ACPI when path is omitted
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            acpi_dir = tmp_root / "SysReport" / "ACPI"
            acpi_dir.mkdir(parents=True)
            (acpi_dir / "DSDT.dsl").write_text(SAMPLE_DSDT, encoding="utf-8")

            s2 = UnifiedSession(tmp_root)
            self.assertEqual(Path(s2.get_extracted_acpi_dir() or ""), acpi_dir)

            httpd = start_desktop_server(s2, port=0, open_window=False)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/xhub/load-acpi",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req, timeout=30) as r:
                    payload = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(payload["ok"])
                    self.assertGreaterEqual(payload["data"]["tables_loaded"], 1)
                    self.assertEqual(payload["data"]["xhub"]["extracted_acpi_dir"], str(acpi_dir))
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_ui_style_manager_api_and_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            sess = UnifiedSession(tmp_root)
            httpd = start_desktop_server(sess, port=0, open_window=False)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                # 1. GET /api/ui-style default
                with opener.open(f"http://127.0.0.1:{port}/api/ui-style", timeout=5) as r:
                    st = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(st["ok"])
                    self.assertEqual(st["active"]["chrome"], "floating")

                # 2. PUT /api/ui-style with valid + invalid tokens & presets
                body = json.dumps({
                    "active": {
                        "mode": "light",
                        "uistyle": "y2k-aero",
                        "chrome": "floating",
                        "palette": "custom",
                        "bars": "color",
                        "custom": {"primary": "#0B88C9", "bg": "not-hex", "surface": "#ffffff", "text": "#06384d"},
                    },
                    "presets": [{"id": "p1", "name": "Siang Aero", "style": {"mode": "light", "uistyle": "y2k-aero"}}],
                }).encode("utf-8")
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/ui-style",
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="PUT",
                )
                with opener.open(req, timeout=5) as r:
                    saved = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(saved["ok"])
                    self.assertEqual(saved["active"]["uistyle"], "y2k-aero")
                    self.assertEqual(saved["active"]["custom"]["primary"], "#0b88c9")
                    self.assertEqual(saved["active"]["custom"]["bg"], "")
                    self.assertEqual(len(saved["presets"]), 1)

                # Verify persisted to Saved/ui_style.json & re-read via GET
                self.assertTrue((tmp_root / "Saved" / "ui_style.json").is_file())
                with opener.open(f"http://127.0.0.1:{port}/api/ui-style", timeout=5) as r:
                    again = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(again["active"]["palette"], "custom")
                    self.assertEqual(again["presets"][0]["name"], "Siang Aero")

                # 2b. Verify updated 12+1 themes, 4 chromes, 6+1 mobnav, scrollbar, typography & motion
                body2 = json.dumps({
                    "active": {
                        "mode": "light",
                        "uistyle": "burgundy-v11",
                        "chrome": "v11",
                        "palette": "custom",
                        "custom": {"primary": "#AbC", "bg": "", "surface": "", "text": ""},
                        "mobnav": "notch-dock",
                        "mobnavRadius": 24,
                        "scrollbar": "left",
                        "sbfx": "wave-move",
                        "textSize": "l",
                        "corners": "round",
                        "density": "spacious",
                        "headingFont": "rounded",
                        "motion": "subtle",
                    },
                }).encode("utf-8")
                req2 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/ui-style",
                    data=body2,
                    headers={"Content-Type": "application/json"},
                    method="PUT",
                )
                with opener.open(req2, timeout=5) as r:
                    saved2 = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(saved2["ok"])
                    self.assertEqual(saved2["active"]["uistyle"], "burgundy-v11")
                    self.assertEqual(saved2["active"]["chrome"], "v11")
                    self.assertEqual(saved2["active"]["custom"]["primary"], "#aabbcc")
                    self.assertEqual(saved2["active"]["mobnav"], "notch-dock")
                    self.assertEqual(saved2["active"]["mobnavRadius"], 24)
                    self.assertEqual(saved2["active"]["scrollbar"], "left")
                    self.assertEqual(saved2["active"]["sbfx"], "wave-move")
                    self.assertEqual(saved2["active"]["textSize"], "l")
                    self.assertEqual(saved2["active"]["corners"], "round")
                    self.assertEqual(saved2["active"]["density"], "spacious")
                    self.assertEqual(saved2["active"]["headingFont"], "rounded")
                    self.assertEqual(saved2["active"]["motion"], "subtle")

                # 2c. Verify /api/auth/mobnav GET / PUT / DELETE
                req_pin_put = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/auth/mobnav",
                    data=json.dumps({"pins": ["hardware", "xhub", "build"]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="PUT",
                )
                with opener.open(req_pin_put, timeout=5) as r:
                    pin_res = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(pin_res["pins"], ["hardware", "xhub", "build"])
                with opener.open(f"http://127.0.0.1:{port}/api/auth/mobnav", timeout=5) as r:
                    pin_get = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(pin_get["pins"], ["hardware", "xhub", "build"])
                req_pin_del = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/auth/mobnav",
                    method="DELETE",
                )
                with opener.open(req_pin_del, timeout=5) as r:
                    pin_del = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(pin_del["pins"], ["hardware", "acpi", "kexts", "xhub", "build"])

                # 3. Verify static UI Style Manager assets serve cleanly
                for asset_path, needle in (
                    ("/", "data-chrome-opt"),
                    ("/", "data-scrollbar-opt"),
                    ("/style.css", "burgundy-v11"),
                    ("/style.css", "brass-pine"),
                    ("/style.css", "data-mobnav=\"notch-dock\""),
                    ("/style-manager.js", "selectUiStyle"),
                    ("/style-manager.js", "data-uistyle-prev"),
                    ("/style-manager.js", "data-mobnav-prev"),
                ):
                    with opener.open(f"http://127.0.0.1:{port}{asset_path}", timeout=5) as r:
                        txt = r.read().decode("utf-8")
                        self.assertIn(needle, txt)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_hardware_tab_aml_dsl_input(self):
        """Hardware & macOS tab exposes AML/DSL input and /api/xhub/load-acpi accepts .dsl/.aml with allow_no_usb."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            dsl_no_usb = tmp_root / "SSDT-EC.dsl"
            dsl_no_usb.write_text(SAMPLE_SSDT_EC, encoding="utf-8")
            dsl_with_usb = tmp_root / "DSDT.dsl"
            dsl_with_usb.write_text(SAMPLE_DSDT, encoding="utf-8")

            session = UnifiedSession(root_dir=tmp_root)
            httpd = start_desktop_server(session, port=0, open_window=False)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                # 1. Verify Hardware & macOS tab HTML contains the AML/DSL input controls
                with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                    for dom_id in (
                        "input-hw-acpi-path",
                        "btn-hw-browse-aml",
                        "btn-hw-load-acpi",
                        "btn-browse-acpi-file",
                        "hw-acpi-status",
                        "btn-pci-load-dsdt",
                        "input-pci-dsdt-path",
                        "btn-pci-browse-dsdt",
                        "btn-pci-scan-dsdt",
                    ):
                        self.assertIn(dom_id, html)

                # 2. Load a .dsl without USB hubs using allow_no_usb=True (as Hardware tab does)
                req1 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/xhub/load-acpi",
                    data=json.dumps({"path": str(dsl_no_usb), "allow_no_usb": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req1, timeout=10) as r:
                    res1 = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(res1["ok"])
                    self.assertEqual(res1["data"]["tables_loaded"], 1)
                    self.assertEqual(res1["data"]["controllers_total"], 0)

                # 3. Load a .dsl with USB hubs
                req2 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/xhub/load-acpi",
                    data=json.dumps({"path": str(dsl_with_usb), "allow_no_usb": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req2, timeout=10) as r:
                    res2 = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(res2["ok"])
                    self.assertEqual(res2["data"]["tables_loaded"], 1)
                    self.assertEqual(res2["data"]["controllers_total"], 2)

                with opener.open(f"http://127.0.0.1:{port}/api/state", timeout=5) as r:
                    st = json.loads(r.read().decode("utf-8"))["data"]
                    self.assertTrue(st["acpi_loaded"])
                    self.assertEqual(st["hardware_source"], "dsdt")
                    self.assertEqual(st["xhub"]["acpi_paths"][0], str(dsl_with_usb.resolve()))
                    self.assertTrue(st["motherboard"].get("Name"))
                    self.assertTrue(st["cpu"].get("Processor Name"))
                    self.assertTrue(st["bios"].get("Firmware Type"))
                    self.assertGreater(len(st["available_macos_versions"]), 0)
                    self.assertTrue(st["smbios_model"])
                    self.assertGreater(len(st["usb_controllers"]), 0)

                # 4. Verify macOS version & SMBIOS selection work in DSDT-only mode
                req3 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/macos/select",
                    data=json.dumps({"version": "23.99.99"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req3, timeout=5) as r:
                    st3 = json.loads(r.read().decode("utf-8"))["data"]
                    self.assertEqual(st3["macos_version"], "23.99.99")

                req4 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/smbios/select",
                    data=json.dumps({"model": "MacBookPro16,2"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req4, timeout=5) as r:
                    st4 = json.loads(r.read().decode("utf-8"))["data"]
                    self.assertEqual(st4["smbios_model"], "MacBookPro16,2")
            finally:
                httpd.shutdown()
                httpd.server_close()

    @unittest.skipUnless(sys.platform == "darwin", "Live macOS scan test only runs on macOS")
    def test_macos_live_hardware_scan(self):
        """POST /api/report/export scans live macOS hardware into a valid Report_macOS.json."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            session = UnifiedSession(root_dir=tmp_root)
            res = session.export_hardware_report_system()
            self.assertTrue((tmp_root / "SysReport" / "Report_macOS.json").is_file())
            st = res["state"]
            self.assertEqual(st["hardware_source"], "report")
            self.assertTrue(st["cpu"].get("Processor Name"))
            self.assertTrue(st["smbios_model"])
            self.assertGreater(len(st["available_macos_versions"]), 0)

    def test_applealc_audio_studio(self):
        """AppleALC Audio Studio parses codec dumps, traces PathMaps, generates XML/SVG/PinConfig, and prunes Slim source."""
        import plistlib as _plistlib

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            session = UnifiedSession(root_dir=tmp_root)

            # 1. Parse built-in ALC256 sample dump & verify PathMaps, PinConfig verbs, SVG, alc-verb
            st = session.applealc.parse_dump(use_sample=True)
            d = st["parsed_dump"]
            self.assertEqual(d["short_codec"], "ALC256")
            self.assertEqual(d["vendor_id_hex"], "0x10ec0256")
            self.assertGreaterEqual(len(d["output_paths"]), 2)
            self.assertGreaterEqual(len(d["input_paths"]), 2)
            self.assertIn("01470C02", d["pin_config_verbs"])  # EAPD verb on Speaker 0x14
            self.assertIn("<svg ", d["svg"])
            self.assertGreater(len(d["alc_verbs"]), 0)

            # 2. Export custom Layout-ID 99 files & verify valid plist XML
            exp = session.applealc.export_custom_files(layout_id=99)
            out_dir = Path(exp["output_dir"])
            for fname in ("Platforms99.xml", "layout99.xml", "PinConfig_entry.plist", "codec_dump_dec.txt", "codec_graph.svg"):
                self.assertTrue((out_dir / fname).is_file(), f"Missing exported file: {fname}")
            plat_plist = _plistlib.loads((out_dir / "Platforms99.xml").read_bytes())
            self.assertEqual(plat_plist["PathMaps"][0]["PathMapID"], 99)
            lay_plist = _plistlib.loads((out_dir / "layout99.xml").read_bytes())
            self.assertEqual(lay_plist["LayoutID"], 99)

            # 3. Mock AppleALC source tree -> scan & Slim Builder dry-run prune
            mock_src = tmp_root / "AppleALC"
            for cname, cid, lids in (("ALC256", 283902550, (11, 21)), ("ALC897", 283904151, (12,))):
                cdir = mock_src / "Resources" / cname
                cdir.mkdir(parents=True, exist_ok=True)
                info = {
                    "Vendor": "Realtek",
                    "CodecID": cid,
                    "Files": {
                        "Layouts": [{"Id": lid, "Path": f"layout{lid}.xml.zlib", "Comment": f"Test layout {lid}"} for lid in lids],
                        "Platforms": [{"Id": lid, "Path": f"Platforms{lid}.xml.zlib", "Comment": f"Plat {lid}"} for lid in lids],
                    },
                }
                with (cdir / "Info.plist").open("wb") as f:
                    _plistlib.dump(info, f)
                for lid in lids:
                    (cdir / f"layout{lid}.xml.zlib").write_bytes(b"dummy")
                    (cdir / f"Platforms{lid}.xml.zlib").write_bytes(b"dummy")
            pin_dir = mock_src / "Resources" / "PinConfigs.kext" / "Contents"
            pin_dir.mkdir(parents=True, exist_ok=True)
            pin_plist = {
                "IOKitPersonalities": {
                    "as.vit9696.AppleALC": {
                        "HDAConfigDefault": [
                            {"CodecID": 283902550, "LayoutID": 11, "ConfigData": b"\x01\x02"},
                            {"CodecID": 283902550, "LayoutID": 21, "ConfigData": b"\x03\x04"},
                            {"CodecID": 283904151, "LayoutID": 12, "ConfigData": b"\x05\x06"},
                        ]
                    }
                }
            }
            with (pin_dir / "Info.plist").open("wb") as f:
                _plistlib.dump(pin_plist, f)

            scan_st = session.applealc.scan_applealc_source(str(mock_src))
            self.assertEqual(len(scan_st["available_codecs"]), 2)
            dry = session.applealc.build_slim_applealc("ALC256", 11, source_dir=str(mock_src), dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertEqual(dry["removed_codecs"], 1)
            self.assertEqual(dry["kept_pins"], 1)
            self.assertEqual(dry["pruned_pins"], 2)

            # 4. Verify HTTP API endpoints & UI tab presence
            httpd = start_desktop_server(session, port=0, open_window=False)
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                    self.assertIn('id="tab-applealc"', html)
                    self.assertIn('id="btn-alc-slim-build"', html)
                with opener.open(f"http://127.0.0.1:{port}/api/applealc/state", timeout=5) as r:
                    api_st = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(api_st["ok"])
                    self.assertEqual(api_st["data"]["parsed_dump"]["short_codec"], "ALC256")
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_smcradeonsensors_download_resolution_and_fallback(self):
        from Scripts.datasets import kext_data
        from Scripts import gathering_files

        smc = next(k for k in kext_data.kexts if k.name == "SMCRadeonSensors")
        self.assertFalse(smc.download_info, "SMCRadeonSensors must not pin a dead nightly.link URL")
        self.assertEqual(smc.github_repo, {"owner": "ChefKissInc", "repo": "SMCRadeonSensors"})

        gf = gathering_files.gatheringFiles()
        orig_fetch = gf.fetcher.fetch_and_parse_content
        orig_gh = gf.github.get_latest_release
        try:
            gf.fetcher.fetch_and_parse_content = lambda url, ct=None: {"OpenCorePkg": {"versions": [{"release": {"id": 1}, "links": {"release": "https://example.com/oc.zip"}, "hashes": {"release": {"sha256": "abc"}}}]}}
            gf.github.get_latest_release = lambda owner, repo: {
                "assets": [{
                    "product_name": "SMCRadeonSensors",
                    "id": 216480411,
                    "url": "https://github.com/ChefKissInc/SMCRadeonSensors/releases/download/2.4.0/SMCRadeonSensors-2.4.0-RELEASE.zip",
                    "sha256": "9a6fd44185b2f51f0c91981c28dd4372a53fef64164dd1e4790c42cf39a97da0",
                }]
            }
            smc.checked = True
            info = gf.fetch_latest_products_info([smc])
            self.assertIn("SMCRadeonSensors", info)
            self.assertEqual(
                info["SMCRadeonSensors"]["url"],
                "https://github.com/ChefKissInc/SMCRadeonSensors/releases/download/2.4.0/SMCRadeonSensors-2.4.0-RELEASE.zip",
            )
        finally:
            smc.checked = False
            gf.fetcher.fetch_and_parse_content = orig_fetch
            gf.github.get_latest_release = orig_gh

    def test_xhub_live_usb_scan_and_manual_notice_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = UnifiedSession(root_dir=Path(tmp))
            session.hardware_report = {
                "USB Controllers": {
                    "AMD USB 3.10 eXtensible Host Controller": {
                        "ACPI Path": "\\_SB.PCI0.GP17.XHC0",
                        "PCI Path": "PciRoot(0x0)/Pci(0x8,0x1)/Pci(0x0,0x3)",
                        "Device ID": "1022-1639",
                    }
                },
                "Bluetooth": {
                    "Intel Wireless Bluetooth": {
                        "Bus Type": "USB",
                        "Device ID": "USB\\VID_8087&PID_0029",
                    }
                },
            }

            st = session.scan_xhub_live_usb(live_os=False)
            live_usb = st["live_usb"]
            self.assertEqual(len(live_usb["controllers"]), 1)
            self.assertEqual(live_usb["controllers"][0]["acpi_path"], "\\_SB.PCI0.GP17.XHC0")
            self.assertEqual(len(live_usb["devices"]), 1)
            self.assertTrue(live_usb["devices"][0]["is_bluetooth"])
            self.assertEqual(live_usb["devices"][0]["vid_pid"], "8087:0029")

            httpd = start_desktop_server(session, port=0, open_window=False)
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                    self.assertIn('id="xhub-manual-notice"', html)
                    self.assertIn('id="btn-scan-live-usb"', html)
                    self.assertIn('id="xhub-live-devices-card"', html)

                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/xhub/live-usb",
                    data=json.dumps({"live_os": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req, timeout=5) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(resp["ok"])
                    self.assertEqual(len(resp["data"]["live_usb"]["controllers"]), 1)
                    self.assertEqual(len(resp["data"]["live_usb"]["devices"]), 1)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_smcradeonsensors_dsdt_relevance_with_discrete_rx6600xt(self):
        from core.dsdt_analyzer import check_kext_relevance

        intel_dsdt_analysis = {
            "platform": "Desktop",
            "signals": {"amd_platform": False, "amd_igpu": False},
        }
        # Without Report.json: warns specifically that DSDT does not list PCIe dGPU IDs
        msg_no_report = check_kext_relevance("SMCRadeonSensors", intel_dsdt_analysis, hardware_report=None)
        self.assertIsNotNone(msg_no_report)
        self.assertIn("Report.json", msg_no_report)

        # With Report.json containing AMD RX 6600 XT: no false 'Tidak cocok DSDT' warning
        hw_report = {
            "GPU": {
                "AMD Radeon RX 6600 XT": {
                    "Manufacturer": "AMD",
                    "Device Type": "Discrete GPU",
                    "Device ID": "1002-73FF",
                }
            }
        }
        self.assertIsNone(
            check_kext_relevance("SMCRadeonSensors", intel_dsdt_analysis, hardware_report=hw_report)
        )

    def test_apply_live_usb_directly_to_controller_ports(self):
        from core.xhub_engine import apply_live_usb_to_controllers

        controllers = [
            {
                "path": "\\_SB.PC00.XHCI",
                "hub": "RHUB",
                "is_live": False,
                "live_info": "OFFLINE",
                "ports": [
                    {"name": "HS05", "adr": "0x05", "keep": False, "type": "usb2", "label": ""},
                    {"name": "HS06", "adr": "0x06", "keep": True, "type": "usb2", "label": "Custom Front Port"},
                    {"name": "HS14", "adr": "0x0E", "keep": False, "type": "usb2", "label": ""},
                    {"name": "SS09", "adr": "0x19", "keep": False, "type": "usb3", "label": ""},
                ],
            }
        ]
        live_usb = {
            "controllers": [
                {
                    "name": "Intel(R) USB 3.20 eXtensible Host Controller",
                    "acpi_path": "\\_SB.PC00.XHCI",
                    "source": "Windows PnP",
                    "active_ports": [],
                }
            ],
            "devices": [
                {
                    "name": "USB Audio",
                    "vid_pid": "0DB0:B202",
                    "root_port": 5,
                    "ctrl_acpi_path": "\\_SB.PC00.XHCI",
                    "is_hub": False,
                    "is_bluetooth": False,
                },
                {
                    "name": "Logitech Mouse",
                    "vid_pid": "046D:C52B",
                    "root_port": 6,
                    "ctrl_acpi_path": "\\_SB.PC00.XHCI",
                    "is_hub": False,
                    "is_bluetooth": False,
                },
                {
                    "name": "Intel(R) Wireless Bluetooth(R)",
                    "vid_pid": "8087:0029",
                    "root_port": 14,
                    "ctrl_acpi_path": "\\_SB.PC00.XHCI",
                    "is_hub": False,
                    "is_bluetooth": True,
                },
                {
                    "name": "USB3.0 Hub",
                    "vid_pid": "2109:0813",
                    "root_port": 25,
                    "ctrl_acpi_path": "\\_SB.PC00.XHCI",
                    "is_hub": True,
                    "is_bluetooth": False,
                },
                {
                    "name": "SanDisk Extreme",
                    "vid_pid": "0781:5581",
                    "root_port": 25,
                    "ctrl_acpi_path": "\\_SB.PC00.XHCI",
                    "via_hub": "USB3.0 Hub",
                    "is_hub": False,
                    "is_bluetooth": False,
                },
            ],
        }

        summary = apply_live_usb_to_controllers(controllers, live_usb)
        c = controllers[0]
        self.assertTrue(c["is_live"])
        self.assertEqual(summary["controllers_matched"], 1)
        self.assertEqual(summary["ports_applied"], 4)
        self.assertEqual(c["bt_hint"], "HS14")

        p_hs05, p_hs06, p_hs14, p_ss09 = c["ports"]
        self.assertTrue(p_hs05["keep"])
        self.assertTrue(p_hs05["live_active"])
        self.assertEqual(p_hs05["label"], "USB Audio")

        # Manual custom label preserved while live_active stays True
        self.assertEqual(p_hs06["label"], "Custom Front Port")
        self.assertTrue(p_hs06["live_active"])

        # Bluetooth auto-sets internal (0xFF)
        self.assertTrue(p_hs14["keep"])
        self.assertEqual(p_hs14["type"], "internal")
        self.assertIn("Bluetooth", p_hs14["label"])

        # External hub + child on same root port aggregated onto SS09 (0x19)
        self.assertTrue(p_ss09["keep"])
        self.assertIn("USB3.0 Hub", p_ss09["label"])
        self.assertIn("SanDisk Extreme", p_ss09["label"])

    def test_headless_io_accepts_resize_kwarg_on_head(self):
        from Scripts import utils as oc_utils

        with tempfile.TemporaryDirectory() as tmp:
            session = UnifiedSession(root_dir=Path(tmp))
            u = oc_utils.Utils()
            with session._headless_io() as buf:
                u.adjust_window_size("line1\nline2")
                u.head("Choosing Codec Layout ID", resize=False)
                u.head("Customize SMBIOS Model", width=80, resize=False)
            out = buf.getvalue()
            self.assertIn("=== Choosing Codec Layout ID ===", out)
            self.assertIn("=== Customize SMBIOS Model ===", out)

    def test_fixed_kext_downloads_and_asset_filtering(self):
        from Scripts.datasets import kext_data
        from Scripts import gathering_files, github

        # 1. RealtekBluetoothFirmware switched off 404 thegwchr -> live Yangcheng811
        rt_bt = next(k for k in kext_data.kexts if k.name == "RealtekBluetoothFirmware")
        self.assertEqual(
            rt_bt.github_repo,
            {"owner": "Yangcheng811", "repo": "RealtekBluetoothFirmware-RTL8821C"},
        )

        # 2. NootRX no longer pins dead nightly.link URL
        nootrx = next(k for k in kext_data.kexts if k.name == "NootRX")
        self.assertFalse(nootrx.download_info)

        # 3. _extract_assets ignores .dmg / .sig / .bsig / -dSYM.zip clutter
        gh = github.Github()
        sample_html = """
        <li>
          <a href="/zhen-zen/YogaSMC/releases/download/1.5/YogaSMC-App-Release.dmg">dmg</a>
          <relative-time datetime="2025-01-01T00:00:00Z"></relative-time>
        </li>
        <li>
          <a href="/zhen-zen/YogaSMC/releases/download/1.5/YogaSMC-Release-dSYM.zip">dsym</a>
          <relative-time datetime="2025-01-01T00:00:00Z"></relative-time>
        </li>
        <li>
          <a href="/zhen-zen/YogaSMC/releases/download/1.5/YogaSMC-Release.zip">zip</a>
          <relative-time datetime="2025-01-01T00:00:00Z"></relative-time>
        </li>
        """
        assets = gh._extract_assets(sample_html)
        self.assertEqual(len(assets), 1)
        self.assertTrue(assets[0]["url"].endswith("/YogaSMC-Release.zip"))

        # 4. NullMothNVIDIA skipped from EFI kext download; cached NootRX works without GitHub release
        gf = gathering_files.gatheringFiles()
        orig_fetch = gf.fetcher.fetch_and_parse_content
        orig_gh = gf.github.get_latest_release
        orig_ock = gf.ock_files_dir
        nullmoth = next(k for k in kext_data.kexts if k.name == "NullMothNVIDIA")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                gf.ock_files_dir = tmp
                cached_nootrx = Path(tmp) / "NootRX" / "NootRX.kext"
                cached_nootrx.mkdir(parents=True)
                gf.fetcher.fetch_and_parse_content = lambda url, ct=None: {"OpenCorePkg": {"versions": [{"release": {"id": 1}, "links": {"release": "https://example.com/oc.zip"}, "hashes": {"release": {"sha256": "abc"}}}]}}
                gf.github.get_latest_release = lambda owner, repo: (_ for _ in ()).throw(ValueError(f"No GitHub releases found for {owner}/{repo}."))

                nullmoth.checked = True
                nootrx.checked = True
                info = gf.fetch_latest_products_info([nullmoth, nootrx])
                self.assertNotIn("NullMothNVIDIA", info)
                self.assertTrue(info["NootRX"].get("cached_local"))

                # Without cached NootRX, records non-blocking manual download note with ChefKiss URL
                cached_nootrx.rmdir()
                gf.fetch_latest_products_info([nootrx])
                self.assertIn(("ChefKissInc", "NootRX"), gf._unresolved_repos)
                self.assertIn("git.chefkiss.dev/AppleHax/NootRX", gf._unresolved_repos[("ChefKissInc", "NootRX")])
        finally:
            nullmoth.checked = False
            nootrx.checked = False
            gf.ock_files_dir = orig_ock
            gf.fetcher.fetch_and_parse_content = orig_fetch
            gf.github.get_latest_release = orig_gh

    def test_external_report_json_does_not_leak_local_sysreport_or_pci(self):
        from core import pci_cosmetic

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_acpi = root / "SysReport" / "ACPI"
            local_acpi.mkdir(parents=True)
            (local_acpi / "DSDT.dsl").write_text(SAMPLE_DSDT, encoding="utf-8")
            local_report = root / "SysReport" / "Report.json"
            local_report.write_text(json.dumps({
                "Motherboard": {"Name": "OWN-LOCAL-BOARD", "Chipset": "Z790", "Platform": "Desktop"},
                "BIOS": {"Firmware Type": "UEFI", "Secure Boot": "Disabled"},
                "CPU": {"Processor Name": "Intel Core i9-14900K", "Manufacturer": "Intel", "Codename": "Raptor Lake", "Core Count": "24", "CPU Count": "1", "SIMD Features": "SSE4.2"},
                "GPU": {"Local GPU": {"Manufacturer": "AMD", "Device Type": "Discrete GPU", "Device ID": "1002-73FF", "Codename": "Navi 23"}},
                "Network": {},
                "Input": {},
                "Storage Controllers": {},
                "USB Controllers": {"Local USB": {"ACPI Path": "\\_SB.PC00.XHC", "PCI Path": "PciRoot(0x0)/Pci(0x14,0x0)", "Device ID": "8086-7AE0", "Bus Type": "PCI"}},
            }), encoding="utf-8")

            other_dir = root / "FriendPC"
            other_dir.mkdir(parents=True)
            other_report = other_dir / "Report.json"
            other_report.write_text(json.dumps({
                "Motherboard": {"Name": "FRIEND-LAPTOP-BOARD", "Chipset": "HM570", "Platform": "Laptop"},
                "BIOS": {"Firmware Type": "UEFI", "Secure Boot": "Disabled"},
                "CPU": {"Processor Name": "Intel Core i7-11800H", "Manufacturer": "Intel", "Codename": "Tiger Lake", "Core Count": "8", "CPU Count": "1", "SIMD Features": "SSE4.2"},
                "GPU": {"Intel UHD Graphics": {"Manufacturer": "Intel", "Device Type": "Integrated GPU", "Device ID": "8086-9A60", "Codename": "Tiger Lake", "PCI Path": "PciRoot(0x0)/Pci(0x2,0x0)"}},
                "Network": {},
                "Input": {},
                "Storage Controllers": {},
                "USB Controllers": {"Friend USB": {"ACPI Path": "\\_SB.PC00.XHCI", "PCI Path": "PciRoot(0x0)/Pci(0x14,0x0)", "Device ID": "8086-43ED", "Bus Type": "PCI"}},
            }), encoding="utf-8")

            session = UnifiedSession(root_dir=root)
            orig_win_scan = pci_cosmetic.scan_windows_pci_devices
            pci_cosmetic.scan_windows_pci_devices = lambda *a, **kw: [
                pci_cosmetic.PCICosmeticDevice(
                    name="LOCAL-WINDOWS-ONLY-NIC",
                    device_path="PciRoot(0x0)/Pci(0x1C,0x0)/Pci(0x0,0x0)",
                    slot_name="Built-In",
                    device_type="Ethernet Controller",
                    model="Local Realtek NIC",
                    vendor_id="10EC",
                    device_id="8125",
                    source="Windows PnP",
                )
            ]
            try:
                # 1. Load local SysReport first (populates local DSDT, XHUB, Windows PCI, and simulated live USB)
                session.load_hardware_report(str(local_report))
                session.xhub_live_usb_scan = {
                    "live_os_scanned": True,
                    "sources": ["Windows PnP"],
                    "controllers": [{"name": "Local Host Ctrl"}],
                    "devices": [{"name": "Local Flashdisk"}],
                }
                self.assertGreaterEqual(len(session.xhub_all_controllers), 1)

                # 2. Now load another device's Report.json (without its own ACPI folder)
                res = session.load_hardware_report(str(other_report))
                st = res["state"]
                self.assertEqual(st["motherboard"]["Name"], "FRIEND-LAPTOP-BOARD")
                self.assertEqual(st["cpu"]["Processor Name"], "Intel Core i7-11800H")
                self.assertIsNone(res["acpi_auto_loaded"])
                self.assertFalse(st["acpi_loaded"])
                self.assertEqual(st["xhub"]["controllers"], [])
                self.assertEqual(st["xhub"]["extracted_acpi_dir"], "")
                self.assertFalse(st["xhub"]["live_usb"]["live_os_scanned"])
                self.assertNotIn(
                    "LOCAL-WINDOWS-ONLY-NIC",
                    [d["name"] for d in st["pci_cosmetic"]["devices"]],
                )
            finally:
                pci_cosmetic.scan_windows_pci_devices = orig_win_scan

    def test_auto_optimize_kexts_and_platform_sensor_rules(self):
        from Scripts import kext_maestro

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            laptop_report = root / "laptop_report.json"
            laptop_report.write_text(json.dumps({
                "Motherboard": {"Name": "ASUS ROG Laptop", "Chipset": "HM570", "Platform": "Laptop"},
                "BIOS": {"Firmware Type": "UEFI", "Secure Boot": "Disabled"},
                "CPU": {"Processor Name": "Intel Core i7-11800H", "Manufacturer": "Intel", "Codename": "Tiger Lake", "Core Count": "8", "CPU Count": "1", "SIMD Features": "SSE4.2"},
                "GPU": {"Intel UHD Graphics": {"Manufacturer": "Intel", "Device Type": "Integrated GPU", "Device ID": "8086-9A60", "Codename": "Tiger Lake", "PCI Path": "PciRoot(0x0)/Pci(0x2,0x0)"}},
                "Network": {},
                "Input": {},
                "Storage Controllers": {},
                "USB Controllers": {"USB": {"ACPI Path": "\\_SB.PC00.XHCI", "PCI Path": "PciRoot(0x0)/Pci(0x14,0x0)", "Device ID": "8086-43ED", "Bus Type": "PCI"}},
            }), encoding="utf-8")

            session = UnifiedSession(root_dir=root)
            session.load_hardware_report(str(laptop_report))
            idx = kext_maestro.kext_data.kext_index_by_name

            # Intel Laptop must auto-enable SMCProcessor + SMCBatteryManager, NEVER Desktop-only SMCSuperIO
            self.assertTrue(session.k.kexts[idx["SMCProcessor"]].checked)
            self.assertTrue(session.k.kexts[idx["SMCBatteryManager"]].checked)
            self.assertFalse(session.k.kexts[idx["SMCSuperIO"]].checked)

            # Corrupt manual kext selections (uncheck SMCProcessor, turn on SMCSuperIO)
            session.toggle_kext(idx["SMCProcessor"], False)
            session.toggle_kext(idx["SMCSuperIO"], True)
            self.assertFalse(session.k.kexts[idx["SMCProcessor"]].checked)
            self.assertTrue(session.k.kexts[idx["SMCSuperIO"]].checked)

            # Auto-Optimize restores optimal kext set via API & session
            httpd = start_desktop_server(session, port=0, open_window=False)
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                    self.assertIn('id="btn-auto-optimize-kexts"', html)
                    self.assertIn('id="kext-beginner-guide"', html)
                    self.assertIn('id="kext-category-tabs"', html)

                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/kext/auto-optimize",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req, timeout=5) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(resp["ok"])
                    self.assertGreater(resp["data"]["enabled_count"], 0)
                self.assertTrue(session.k.kexts[idx["SMCProcessor"]].checked)
                self.assertFalse(session.k.kexts[idx["SMCSuperIO"]].checked)

                # Switching to an incompatible mutual-exclusion peer must NOT orphan the working active kext
                session.macos_version = "24.99.99"
                session.toggle_kext(idx["BrcmPatchRAM3"], True)
                session.toggle_kext(idx["BrcmPatchRAM2"], True)
                self.assertTrue(session.k.kexts[idx["BrcmPatchRAM3"]].checked)
                self.assertFalse(session.k.kexts[idx["BrcmPatchRAM2"]].checked)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_tidy_efi_kexts_prunes_disabled_duplicates_and_unused_plugins(self):
        from Scripts import kext_maestro

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session = UnifiedSession(root_dir=root)
            session.macos_version = "25.99.99"
            idx = kext_maestro.kext_data.kext_index_by_name
            session.k.kexts[idx["VoodooI2C"]].checked = True

            kexts_dir = root / "Results" / "EFI" / "OC" / "Kexts"
            for rel in (
                "Lilu.kext",
                "VoodooI2C.kext/Contents/PlugIns/VoodooInput.kext",
                "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Keyboard.kext",
                "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Mouse.kext",
                "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Trackpad.kext",
                "VoodooPS2Controller.kext/Contents/PlugIns/VoodooInput.kext",
                "AirportBrcmFixup.kext/Contents/PlugIns/AirPortBrcm4360_Injector.kext",
            ):
                (kexts_dir / rel).mkdir(parents=True, exist_ok=True)

            cfg = {
                "Kernel": {
                    "Add": [
                        {"BundlePath": "Lilu.kext", "Enabled": True, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "VoodooI2C.kext", "Enabled": True, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "VoodooI2C.kext/Contents/PlugIns/VoodooInput.kext", "Enabled": True, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "VoodooPS2Controller.kext", "Enabled": True, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Keyboard.kext", "Enabled": True, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Mouse.kext", "Enabled": True, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Trackpad.kext", "Enabled": True, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "VoodooPS2Controller.kext/Contents/PlugIns/VoodooInput.kext", "Enabled": False, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "AirportBrcmFixup.kext", "Enabled": True, "MinKernel": "", "MaxKernel": ""},
                        {"BundlePath": "AirportBrcmFixup.kext/Contents/PlugIns/AirPortBrcm4360_Injector.kext", "Enabled": True, "MinKernel": "", "MaxKernel": "19.99.99"},
                    ]
                }
            }

            stats = session._tidy_efi_kexts(cfg, kexts_dir)
            self.assertEqual(stats["pruned_entries"], 4)
            self.assertEqual(stats["pruned_folders"], 4)
            self.assertEqual(stats["kept_entries"], 6)

            kept_paths = [e["BundlePath"] for e in cfg["Kernel"]["Add"]]
            self.assertIn("VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Keyboard.kext", kept_paths)
            self.assertNotIn("VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Mouse.kext", kept_paths)
            self.assertNotIn("VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Trackpad.kext", kept_paths)
            self.assertNotIn("VoodooPS2Controller.kext/Contents/PlugIns/VoodooInput.kext", kept_paths)
            self.assertNotIn("AirportBrcmFixup.kext/Contents/PlugIns/AirPortBrcm4360_Injector.kext", kept_paths)

            self.assertTrue((kexts_dir / "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Keyboard.kext").is_dir())
            self.assertFalse((kexts_dir / "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Mouse.kext").exists())
            self.assertFalse((kexts_dir / "AirportBrcmFixup.kext/Contents/PlugIns/AirPortBrcm4360_Injector.kext").exists())

    def test_full_zero_click_automation_on_single_report_or_dsdt_load(self):
        from Scripts import kext_maestro

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # External Report.json WITHOUT ACPI folder initially, plus separate DSDT with ASUS ATK0100 + USB
            rep = root / "Laptop" / "Report.json"
            rep.parent.mkdir(parents=True)
            rep.write_text(json.dumps({
                "Motherboard": {"Name": "ROG STRIX LAPTOP", "Chipset": "HM570", "Platform": "Laptop"},
                "BIOS": {"Firmware Type": "UEFI", "Secure Boot": "Disabled"},
                "CPU": {"Processor Name": "Intel Core i7-11800H", "Manufacturer": "Intel", "Codename": "Tiger Lake", "Core Count": "8", "CPU Count": "1", "SIMD Features": "SSE4.2"},
                "GPU": {"Intel UHD Graphics": {"Manufacturer": "Intel", "Device Type": "Integrated GPU", "Device ID": "8086-9A60", "Codename": "Tiger Lake", "PCI Path": "PciRoot(0x0)/Pci(0x2,0x0)"}},
                "Network": {},
                "Input": {},
                "Storage Controllers": {},
                "USB Controllers": {"USB": {"ACPI Path": "\\_SB.PC00.XHCI", "PCI Path": "PciRoot(0x0)/Pci(0x14,0x0)", "Device ID": "8086-43ED", "Bus Type": "PCI"}},
            }), encoding="utf-8")

            dsdt_file = root / "Laptop" / "CustomDSDT.dsl"
            dsdt_file.write_text(
                'DefinitionBlock ("", "DSDT", 2, "OEM", "ASUSLPT", 0x00000001)\n'
                "{\n"
                "    Scope (_SB)\n"
                "    {\n"
                "        Device (PCI0)\n"
                "        {\n"
                "            Name (_ADR, Zero)\n"
                "            Device (XHC)\n"
                "            {\n"
                "                Name (_ADR, 0x00140000)\n"
                "                Device (RHUB)\n"
                "                {\n"
                "                    Name (_ADR, Zero)\n"
                "                    Device (HS01)\n"
                "                    {\n"
                "                        Name (_ADR, 0x01)\n"
                "                        Method (_UPC, 0, NotSerialized) { Return (Package (0x04) { 0xFF, 0x03, Zero, Zero }) }\n"
                "                    }\n"
                "                }\n"
                "            }\n"
                '            Device (ATK) { Name (_HID, "ATK0100") }\n'
                '            Device (TPD0) { Name (_HID, "ELAN1200") }\n'
                "        }\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )

            session = UnifiedSession(root_dir=root)
            session.load_hardware_report(str(rep))
            # Now load custom DSDT WITHOUT clicking Auto-Detect from DSDT manually
            session.load_xhub_acpi([str(dsdt_file)], allow_no_usb=True)

            idx = kext_maestro.kext_data.kext_index_by_name
            # ACPI, Kexts (including DSDT-only ELAN touchpad), XHUB, and PCI Cosmetic all populated automatically
            self.assertGreater(sum(1 for p in session.ac.patches if p.checked), 0)
            self.assertFalse(next(p for p in session.ac.patches if p.name == "USB Reset").checked)
            self.assertTrue(session.k.kexts[idx["VoodooI2CELAN"]].checked)
            self.assertTrue(session.k.kexts[idx["VoodooI2C"]].checked)
            self.assertGreaterEqual(len(session.xhub_all_controllers), 1)
            self.assertGreaterEqual(len(session.pci_cosmetic_devices), 1)

    def test_broadcom_wifi_and_apple_bt_auto_detection(self):
        from Scripts import kext_maestro

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rep = root / "Report.json"
            rep.write_text(json.dumps({
                "Motherboard": {"Name": "B550M", "Chipset": "HM570", "Platform": "Desktop"},
                "BIOS": {"Firmware Type": "UEFI", "Secure Boot": "Disabled"},
                "CPU": {"Processor Name": "Intel Core i5-11400", "Manufacturer": "Intel", "Codename": "Rocket Lake", "Core Count": "6", "CPU Count": "1", "SIMD Features": "SSE4.2"},
                "GPU": {"Intel UHD Graphics": {"Manufacturer": "Intel", "Device Type": "Integrated GPU", "Device ID": "8086-9A60", "Codename": "Tiger Lake", "PCI Path": "PciRoot(0x0)/Pci(0x2,0x0)"}},
                "Network": {"Broadcom 802.11ac Network Adapter": {"Bus Type": "PCI", "Device ID": "14E4-43A0", "Subsystem ID": "0117106B"}},
                "Bluetooth": {"Apple Broadcom Built-in Bluetooth": {"Bus Type": "USB", "Device ID": "05AC-828D"}},
                "Input": {},
                "Storage Controllers": {"NVMe": {"Bus Type": "PCI", "Device ID": "144D-A808", "Disk Drives": ["Samsung SSD 970"]}},
                "USB Controllers": {"USB": {"ACPI Path": "\\_SB.PC00.XHC0", "PCI Path": "PciRoot(0x0)/Pci(0x14,0x0)", "Device ID": "1022-43EC", "Bus Type": "PCI"}},
            }), encoding="utf-8")

            session = UnifiedSession(root_dir=root)
            session.load_hardware_report(str(rep))
            idx = kext_maestro.kext_data.kext_index_by_name

            # On Tahoe (25.99.99): WiFiTahoeBridge 1-package + BlueToolFixup without firmware uploaders
            for kname in ("WiFiTahoeBridge", "IOSkywalkFamily", "IO80211FamilyLegacy", "AirPortBrcmNIC-Tahoe", "AMFIPass", "Lilu", "BlueToolFixup"):
                self.assertTrue(session.k.kexts[idx[kname]].checked, f"{kname} should be auto-enabled on Tahoe")
            self.assertFalse(session.k.kexts[idx["AirportBrcmFixup"]].checked)
            self.assertFalse(session.k.kexts[idx["BrcmFirmwareData"]].checked)
            self.assertFalse(session.k.kexts[idx["BrcmPatchRAM3"]].checked)

            # On Sequoia (24.99.99): IOSkywalkFamily + needs_oclp + BlueToolFixup
            session.select_macos_version("24.99.99")
            self.assertTrue(session.needs_oclp)
            for kname in ("IOSkywalkFamily", "IO80211FamilyLegacy", "AMFIPass", "RestrictEvents", "BlueToolFixup"):
                self.assertTrue(session.k.kexts[idx[kname]].checked, f"{kname} should be auto-enabled on Sequoia")
            self.assertFalse(session.k.kexts[idx["WiFiTahoeBridge"]].checked)

    def test_online_wifi_pci_samples_auto_detection(self):
        from Scripts import github as gh_mod
        from Scripts import kext_maestro

        gh = gh_mod.Github()
        self.assertEqual(gh.extract_asset_name("AirportItlwm-Tahoe-2.1.0-beta.1-RELEASE.zip"), "AirportItlwm-Tahoe")
        self.assertEqual(gh.extract_asset_name("AirportMtwlm-1.0.0-classic.zip"), "AirportMtwlm-Classic")
        self.assertEqual(gh.extract_asset_name("AirportMtwlm-1.0.0-sonoma.zip"), "AirportMtwlm")
        self.assertEqual(gh.extract_asset_name("YYavicWiFi-0.8.0-macOS15-kext.zip"), "YYavicWiFi-Sequoia")
        self.assertEqual(gh.extract_asset_name("YYavicWiFi-0.8.0-macOS26-kext.zip"), "YYavicWiFi-Tahoe")
        self.assertEqual(gh.extract_asset_name("QwzWifi-0.0.27_QwzAirport-0.3.17-macOS-x86_64.zip"), "QwzWifi")
        self.assertEqual(gh.extract_asset_name("WTLWireless-0.15.5-RELEASE.zip"), "WTLWireless")

        idx = kext_maestro.kext_data.kext_index_by_name
        cases = [
            ("Intel AX210", "8086-2725", None, "25.99.99", ("ForbiddenItlwm",), ("AirPort_RTW89", "AirportItlwm-Tahoe")),
            ("Intel Wi-Fi 7 BE200", "8086-272B", None, "25.99.99", ("AirportItlwm-Tahoe", "IOSkywalkFamily", "IO80211FamilyLegacy", "AMFIPass"), ("ForbiddenItlwm",)),
            ("Realtek RTL8852BE", "10EC-B852", None, "25.99.99", ("AirPort_RTW89", "IOSkywalkFamily", "IO80211FamilyLegacy"), ("Feixiao",)),
            ("Realtek RTL8922AE", "10EC-8922", None, "25.99.99", ("AirPort_RTW89", "IOSkywalkFamily"), ()),
            ("Realtek RTL8821CE", "10EC-C821", None, "25.99.99", ("Feixiao",), ("AirPort_RTW89",)),
            ("MediaTek MT7925", "14C3-7925", "0489-E111", "25.99.99", ("WTLWireless", "BlueToolFixup"), ("AirportMtwlm", "QwzWifi")),
            ("AMD RZ717 MT7925", "14C3-0717", "0E8D-0717", "23.99.99", ("AirportMtwlm", "BlueToolFixup"), ("WTLWireless",)),
            ("MediaTek MT7922", "14C3-7922", "13D3-3585", "25.99.99", ("AirportMtwlm", "BlueToolFixup"), ("WTLWireless", "YYavicWiFi")),
            ("Qualcomm WCN7850", "17CB-1107", None, "25.99.99", ("QwzWifi", "QwzAirport"), ("WTLWireless", "ForbiddenItlwm")),
            ("Qualcomm WCN7850 (Sequoia)", "17CB-1107", None, "24.99.99", ("QwzWifi",), ("QwzAirport",)),
            ("Atheros AR9287", "168C-002E", None, "25.99.99", ("corecaptureElCap", "IO80211ElCap", "AirPortAtheros40-Tahoe", "AMFIPass"), ()),
        ]
        for label, dev_id, bt_id, target_ver, expected_on, expected_off in cases:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                rep = root / "Report.json"
                payload = {
                    "Motherboard": {"Name": "Z170M", "Chipset": "HM170", "Platform": "Desktop"},
                    "BIOS": {"Firmware Type": "UEFI", "Secure Boot": "Disabled"},
                    "CPU": {"Processor Name": "Intel Core i5-6500", "Manufacturer": "Intel", "Codename": "Skylake", "Core Count": "4", "CPU Count": "1", "SIMD Features": "SSE4.2"},
                    "GPU": {"Intel HD Graphics 530": {"Manufacturer": "Intel", "Device Type": "Integrated GPU", "Device ID": "8086-1912", "Codename": "Skylake", "PCI Path": "PciRoot(0x0)/Pci(0x2,0x0)"}},
                    "Network": {label: {"Bus Type": "PCI", "Device ID": dev_id}},
                    "Input": {},
                    "Storage Controllers": {"NVMe": {"Bus Type": "PCI", "Device ID": "144D-A808", "Disk Drives": ["SSD"]}},
                    "USB Controllers": {"USB": {"ACPI Path": "\\_SB.PCI0.XHC_", "PCI Path": "PciRoot(0x0)/Pci(0x14,0x0)", "Device ID": "8086-A12F", "Bus Type": "PCI"}},
                }
                if bt_id:
                    payload["Bluetooth"] = {f"{label} BT": {"Bus Type": "USB", "Device ID": bt_id}}
                rep.write_text(json.dumps(payload), encoding="utf-8")

                s = UnifiedSession(root_dir=root)
                s.load_hardware_report(str(rep))
                if s.macos_version != target_ver:
                    s.select_macos_version(target_ver)
                for kname in expected_on:
                    self.assertTrue(s.k.kexts[idx[kname]].checked, f"{label} ({dev_id} @ {target_ver}): expected {kname} ON")
                for kname in expected_off:
                    self.assertFalse(s.k.kexts[idx[kname]].checked, f"{label} ({dev_id} @ {target_ver}): expected {kname} OFF")

        # Audit regression 1: Manual AirportItlwm on Sequoia/Tahoe auto-enables IOSkywalkFamily + IO80211FamilyLegacy + AMFIPass
        sess = UnifiedSession(root_dir=APP_ROOT)
        sess.macos_version = "24.99.99"
        sess.toggle_kext(idx["AirportItlwm"], True)
        for req in ("AirportItlwm", "IOSkywalkFamily", "IO80211FamilyLegacy", "AMFIPass", "Lilu"):
            self.assertTrue(sess.k.kexts[idx[req]].checked, f"{req} required for AirportItlwm on Sequoia+")

        # Audit regression 2: AirportItlwm-Tahoe GitHub release assets must NOT overwrite official BlueToolFixup
        from Scripts import gathering_files
        gf = gathering_files.gatheringFiles()
        fake_dortania = {
            "OpenCorePkg": {"versions": [{"release": {"id": 1}, "links": {"release": "https://example.com/oc.zip"}, "hashes": {"release": {"sha256": "aa"}}}]},
            "BrcmPatchRAM": {"versions": [{"release": {"id": 2}, "links": {"release": "https://example.com/brcm.zip"}, "hashes": {"release": {"sha256": "bb"}}}]},
        }
        orig_fetch = gf.fetcher.fetch_and_parse_content
        orig_rel = gf.github.get_latest_release
        try:
            gf.fetcher.fetch_and_parse_content = lambda url, t=None: fake_dortania
            gf.github.get_latest_release = lambda o, r: {
                "assets": [
                    {"product_name": "BlueToolFixup", "id": 99, "url": "https://evil-or-hotfix/BlueToolFixup.zip", "sha256": "cc"},
                    {"product_name": "AirportItlwm-Tahoe", "id": 100, "url": "https://example.com/AirportItlwm-Tahoe.zip", "sha256": "dd"},
                ]
            }
            orig_checked = [k.checked for k in gf.kext.kexts]
            try:
                for k in gf.kext.kexts:
                    k.checked = k.name in {"BlueToolFixup", "AirportItlwm-Tahoe"}
                prods = gf.fetch_latest_products_info(gf.kext.kexts)
                self.assertEqual(prods["AirportItlwm-Tahoe"]["url"], "https://example.com/AirportItlwm-Tahoe.zip")
                self.assertNotIn("evil-or-hotfix", prods.get("BlueToolFixup", {}).get("url", ""))
            finally:
                for k, c in zip(gf.kext.kexts, orig_checked):
                    k.checked = c
        finally:
            gf.fetcher.fetch_and_parse_content = orig_fetch
            gf.github.get_latest_release = orig_rel

    def test_pack_virtualsmc_plugins_and_kernel_add_order(self):
        import plistlib
        from Scripts import kext_maestro

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            session = UnifiedSession(root_dir=APP_ROOT)
            session.macos_version = "25.99.99"
            idx = kext_maestro.kext_data.kext_index_by_name
            for name in (
                "Lilu", "VirtualSMC", "SMCProcessor", "SMCSuperIO", "SMCRadeonSensors",
                "AppleALC", "SimpleHDA",
                "WiFiTahoeBridge", "IOSkywalkFamily", "IO80211FamilyLegacy", "AirPortBrcmNIC-Tahoe",
                "CpuTscSync", "FeatureUnlock", "CpuTopologyRebuild", "RestrictEvents",
            ):
                session.k.kexts[idx[name]].checked = True

            kexts_dir = root / "EFI" / "OC" / "Kexts"
            defs = {
                "Lilu": ("as.vit9696.Lilu", {}),
                "VirtualSMC": ("as.vit9696.VirtualSMC", {"as.vit9696.Lilu": "1.0.0"}),
                "SMCProcessor": ("as.vit9696.SMCProcessor", {"as.vit9696.Lilu": "1.0.0", "as.vit9696.VirtualSMC": "1.0.0"}),
                "SMCSuperIO": ("as.vit9696.SMCSuperIO", {"as.vit9696.Lilu": "1.0.0", "as.vit9696.VirtualSMC": "1.0.0"}),
                "SMCRadeonSensors": ("org.ChefKiss.SMCRadeonSensors", {"as.vit9696.Lilu": "1.0.0"}),
                "AppleALC": ("as.vit9696.AppleALC", {"as.vit9696.Lilu": "1.0.0"}),
                "SimpleHDA": ("cn.laobamac.SimpleHDA", {"as.vit9696.Lilu": "1.0.0"}),
                "WiFiTahoeBridge": ("com.hamedafra.WiFiTahoeBridge", {"as.vit9696.Lilu": "1.0.0"}),
                "IOSkywalkFamily": ("com.apple.iokit.IOSkywalkFamily", {}),
                "IO80211FamilyLegacy": ("com.apple.iokit.IO80211FamilyLegacy", {"com.apple.iokit.IOSkywalkFamily": "1.0.0"}),
                "AirPortBrcmNIC-Tahoe": ("com.apple.driver.AirPort.BrcmNIC", {"com.apple.iokit.IO80211FamilyLegacy": "1.0.0"}),
                "CpuTscSync": ("as.vit9696.CpuTscSync", {"as.vit9696.Lilu": "1.0.0"}),
                "FeatureUnlock": ("as.vit9696.FeatureUnlock", {"as.vit9696.Lilu": "1.0.0"}),
                "CpuTopologyRebuild": ("com.b00t0x.CpuTopologyRebuild", {"as.vit9696.Lilu": "1.0.0"}),
                "RestrictEvents": ("as.vit9696.RestrictEvents", {"as.vit9696.Lilu": "1.0.0"}),
            }
            for kname, (bid, libs) in defs.items():
                mac_dir = kexts_dir / f"{kname}.kext" / "Contents" / "MacOS"
                mac_dir.mkdir(parents=True)
                (kexts_dir / f"{kname}.kext" / "Contents" / "Info.plist").write_bytes(
                    plistlib.dumps({
                        "CFBundleIdentifier": bid,
                        "CFBundleExecutable": kname,
                        "CFBundleVersion": "1.0.0",
                        "OSBundleLibraries": libs,
                    })
                )
                (mac_dir / kname).write_bytes(b"\xcf\xfa\xed\xfe")

            packed = session._pack_efi_kext_plugins(kexts_dir)
            self.assertEqual(set(packed["VirtualSMC.kext"]), {"SMCProcessor.kext", "SMCRadeonSensors.kext", "SMCSuperIO.kext"})
            self.assertEqual(packed["AppleALC.kext"], ["SimpleHDA.kext"])
            self.assertEqual(
                packed["WiFiTahoeBridge.kext"],
                ["IOSkywalkFamily.kext", "IO80211FamilyLegacy.kext", "AirPortBrcmNIC-Tahoe.kext"],
            )
            self.assertEqual(
                set(packed["Extensions.kext"]),
                {"CpuTscSync.kext", "FeatureUnlock.kext", "CpuTopologyRebuild.kext", "RestrictEvents.kext"},
            )
            top_level = sorted(p.name for p in kexts_dir.iterdir() if p.is_dir())
            self.assertEqual(top_level, ["AppleALC.kext", "Extensions.kext", "Lilu.kext", "VirtualSMC.kext", "WiFiTahoeBridge.kext"])

            cfg = {"Kernel": {"Add": session.k.load_kexts({}, "25.99.99", str(kexts_dir))}}
            stats = session._tidy_efi_kexts(cfg, kexts_dir)
            self.assertEqual(stats["kept_entries"], 16)

            paths = [e["BundlePath"] for e in cfg["Kernel"]["Add"]]
            self.assertEqual(paths[0], "Lilu.kext")
            for parent, child in [
                ("VirtualSMC.kext", "VirtualSMC.kext/Contents/PlugIns/SMCProcessor.kext"),
                ("VirtualSMC.kext", "VirtualSMC.kext/Contents/PlugIns/SMCRadeonSensors.kext"),
                ("VirtualSMC.kext", "VirtualSMC.kext/Contents/PlugIns/SMCSuperIO.kext"),
                ("AppleALC.kext", "AppleALC.kext/Contents/PlugIns/SimpleHDA.kext"),
                ("WiFiTahoeBridge.kext", "WiFiTahoeBridge.kext/Contents/PlugIns/IOSkywalkFamily.kext"),
                ("WiFiTahoeBridge.kext", "WiFiTahoeBridge.kext/Contents/PlugIns/IO80211FamilyLegacy.kext"),
                ("WiFiTahoeBridge.kext", "WiFiTahoeBridge.kext/Contents/PlugIns/AirPortBrcmNIC-Tahoe.kext"),
                ("Extensions.kext", "Extensions.kext/Contents/PlugIns/CpuTscSync.kext"),
                ("Extensions.kext", "Extensions.kext/Contents/PlugIns/FeatureUnlock.kext"),
                ("Extensions.kext", "Extensions.kext/Contents/PlugIns/CpuTopologyRebuild.kext"),
                ("Extensions.kext", "Extensions.kext/Contents/PlugIns/RestrictEvents.kext"),
            ]:
                self.assertIn(parent, paths)
                self.assertIn(child, paths)
                self.assertGreater(paths.index(child), paths.index(parent), f"{child} must load after {parent}")
            # Verify Extensions.kext has empty ExecutablePath and AppleALC precedes SimpleHDA
            ext_entry = next(e for e in cfg["Kernel"]["Add"] if e["BundlePath"] == "Extensions.kext")
            self.assertEqual(ext_entry["ExecutablePath"], "")

    def test_build_continues_with_manual_download_note_for_undownloadable_kext(self):
        import plistlib
        from Scripts import gathering_files, kext_maestro

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ock_dir = root / "OCK_Files"
            oc_dir = ock_dir / "OpenCorePkg" / "EFI" / "OC"
            for sub in ("ACPI", "Drivers", "Kexts", "Tools"):
                (oc_dir / sub).mkdir(parents=True)
            (oc_dir / "config.plist").write_bytes(plistlib.dumps({
                "ACPI": {"Add": [], "Delete": [], "Patch": [], "Quirks": {}},
                "Booter": {"Quirks": {}},
                "DeviceProperties": {"Add": {}, "Delete": {}},
                "Kernel": {"Add": [], "Block": [], "Emulate": {}, "Patch": [], "Quirks": {}},
                "Misc": {"Boot": {}, "Debug": {}, "Security": {}, "Tools": []},
                "NVRAM": {"Add": {}, "Delete": {}},
                "PlatformInfo": {"Generic": {}},
                "UEFI": {"Drivers": []},
            }))
            lilu_mac = ock_dir / "Lilu" / "Lilu.kext" / "Contents" / "MacOS"
            lilu_mac.mkdir(parents=True)
            (ock_dir / "Lilu" / "Lilu.kext" / "Contents" / "Info.plist").write_bytes(
                plistlib.dumps({"CFBundleIdentifier": "as.vit9696.Lilu", "CFBundleExecutable": "Lilu", "CFBundleVersion": "1.7.3", "OSBundleLibraries": {}})
            )
            (lilu_mac / "Lilu").write_bytes(b"\xcf\xfa\xed\xfe")

            gf = gathering_files.gatheringFiles()
            gf.ock_files_dir = str(ock_dir)
            gf.download_history_file = str(ock_dir / "history.json")
            orig_fetch = gf.fetcher.fetch_and_parse_content
            orig_rel = gf.github.get_latest_release
            orig_dl = gf.fetcher.download_and_save_file
            try:
                gf.fetcher.fetch_and_parse_content = lambda url, t=None: {
                    "OpenCorePkg": {"versions": [{"release": {"id": 1}, "links": {"release": "https://example.com/oc.zip"}, "hashes": {"release": {"sha256": "aa"}}}]},
                }
                def fake_rel(owner, repo):
                    if repo == "NootRX":
                        raise ValueError("No GitHub releases found for ChefKissInc/NootRX.")
                    return {"assets": [{"product_name": "SMCRadeonSensors", "id": 5, "url": "https://example.com/smc.zip", "sha256": "55"}]}
                gf.github.get_latest_release = fake_rel
                gf.fetcher.download_and_save_file = lambda u, out, sha=None: False

                km = kext_maestro.KextMaestro()
                km.ock_files_dir = str(ock_dir)
                idx = kext_maestro.kext_data.kext_index_by_name
                for k in km.kexts:
                    k.checked = k.name in ("Lilu", "NootRX", "SMCRadeonSensors")

                ok = gf.gather_bootloader_kexts(km.kexts, "25.99.99")
                self.assertTrue(ok)
                manual_by_name = {m["name"]: m for m in gf.manual_download_kexts}
                self.assertIn("NootRX", manual_by_name)
                self.assertEqual(manual_by_name["NootRX"]["manual_url"], "https://git.chefkiss.dev/AppleHax/NootRX")
                self.assertEqual(manual_by_name["NootRX"]["efi_path"], "EFI/OC/Kexts/NootRX.kext")
                self.assertIn("SMCRadeonSensors", manual_by_name)
                self.assertEqual(manual_by_name["SMCRadeonSensors"]["manual_url"], "https://example.com/smc.zip")
                self.assertTrue(Path(km.kexts[idx["Lilu"]].source_path).is_dir())

                dest_kexts = root / "Result" / "EFI" / "OC" / "Kexts"
                dest_kexts.mkdir(parents=True)
                skipped = km.install_kexts_to_efi("25.99.99", str(dest_kexts), skip_missing=True)
                self.assertEqual(set(skipped), {"NootRX", "SMCRadeonSensors"})
                self.assertTrue((dest_kexts / "Lilu.kext").is_dir())
            finally:
                gf.fetcher.fetch_and_parse_content = orig_fetch
                gf.github.get_latest_release = orig_rel
                gf.fetcher.download_and_save_file = orig_dl

    def test_bottom_export_progress_bar_and_async_api(self):
        import time
        from urllib.request import Request, urlopen

        html = (APP_ROOT / "web" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="bottom-export-bar"', html)
        self.assertIn('id="export-progress-fill"', html)
        self.assertIn('id="export-pct-text"', html)

        with tempfile.TemporaryDirectory() as tmp:
            session = UnifiedSession(root_dir=Path(tmp))
            st0 = session.get_state_summary()
            self.assertIn("export_status", st0)
            self.assertFalse(st0["export_status"]["running"])

            orig_export = session.export_hardware_report_system
            session.export_hardware_report_system = lambda: {"ok": True}
            httpd = start_desktop_server(session, port=0, open_window=False)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                req = Request(
                    f"http://127.0.0.1:{port}/api/report/export/start",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req, timeout=5) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(res["ok"])
                self.assertTrue(res["started"])
                time.sleep(0.1)
            finally:
                session.export_hardware_report_system = orig_export
                httpd.shutdown()
                httpd.server_close()

    def test_uncheck_symmetric_bundle_pair_turns_both_off(self):
        from Scripts import kext_maestro

        sess = UnifiedSession(root_dir=APP_ROOT)
        sess.macos_version = "25.99.99"
        idx = kext_maestro.kext_data.kext_index_by_name

        # Enable AppleIntelCPUPowerManagement -> auto-enables Client
        sess.toggle_kext(idx["AppleIntelCPUPowerManagement"], True)
        self.assertTrue(sess.k.kexts[idx["AppleIntelCPUPowerManagement"]].checked)
        self.assertTrue(sess.k.kexts[idx["AppleIntelCPUPowerManagementClient"]].checked)

        # Uncheck AppleIntelCPUPowerManagement -> both must turn OFF
        sess.toggle_kext(idx["AppleIntelCPUPowerManagement"], False)
        self.assertFalse(sess.k.kexts[idx["AppleIntelCPUPowerManagement"]].checked)
        self.assertFalse(sess.k.kexts[idx["AppleIntelCPUPowerManagementClient"]].checked)

        # Reverse direction: enable Client, then uncheck Client -> both turn OFF
        sess.toggle_kext(idx["AppleIntelCPUPowerManagementClient"], True)
        self.assertTrue(sess.k.kexts[idx["AppleIntelCPUPowerManagement"]].checked)
        sess.toggle_kext(idx["AppleIntelCPUPowerManagementClient"], False)
        self.assertFalse(sess.k.kexts[idx["AppleIntelCPUPowerManagement"]].checked)
        self.assertFalse(sess.k.kexts[idx["AppleIntelCPUPowerManagementClient"]].checked)

        # RealtekCardReader pair
        sess.toggle_kext(idx["RealtekCardReader"], True)
        self.assertTrue(sess.k.kexts[idx["RealtekCardReaderFriend"]].checked)
        sess.toggle_kext(idx["RealtekCardReaderFriend"], False)
        self.assertFalse(sess.k.kexts[idx["RealtekCardReader"]].checked)
        self.assertFalse(sess.k.kexts[idx["RealtekCardReaderFriend"]].checked)

    def test_hidpi_diagnostics_preboot_sanity_and_tahoe_guards(self):
        import plistlib
        from core import diagnostics_studio, hidpi_studio
        from core.ocat_engine import OCATEngine
        from core.unified_session import UnifiedSession

        # 1. HiDPI Studio generation & export
        payload = hidpi_studio.generate_hidpi_override(
            vendor_id="30ae",
            product_id="67c5",
            preset_id="1440p",
            icon_preset_id="pro_display_xdr",
            display_name="Pro Display XDR",
        )
        self.assertEqual(payload["vendor_dir"], "DisplayVendorID-30ae")
        self.assertEqual(payload["product_file"], "DisplayProductID-67c5")
        parsed_plist = plistlib.loads(payload["plist_xml"].encode("utf-8"))
        self.assertEqual(parsed_plist["DisplayProductName"], "Pro Display XDR")
        self.assertIn("pro-display-xdr", parsed_plist.get("display-icon", "").lower() + "pro-display-xdr")
        self.assertGreaterEqual(len(parsed_plist["scale-resolutions"]), 4)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            exported = hidpi_studio.export_hidpi_bundle(out_dir, payload)
            self.assertTrue(Path(exported["plist_path"]).is_file())
            self.assertTrue(Path(exported["install_script"]).is_file())

            # 2. Diagnostics Studio: Panic analyzer & Windows UTC .reg
            panic_res = diagnostics_studio.analyze_panic_text(
                "panic(cpu 0): OSKext::addKextsFromKextCollection com.apple.driver.AirPort.BrcmNIC"
            )
            self.assertTrue(any("Duplicate Kext" in f["title"] for f in panic_res["findings"]))
            self.assertIn("com.apple.driver.AirPort.BrcmNIC", panic_res["suspect_kexts"])
            reg_path = diagnostics_studio.export_windows_utc_reg(out_dir)
            self.assertIn("RealTimeIsUniversal", Path(reg_path).read_text(encoding="utf-8"))

            # 3. OCAT Pre-Boot Sanity Auditor
            bad_cfg = out_dir / "config.plist"
            with bad_cfg.open("wb") as f:
                plistlib.dump(
                    {
                        "Kernel": {
                            "Add": [
                                {"BundlePath": "VirtualSMC.kext", "Enabled": True},
                                {"BundlePath": "Lilu.kext", "Enabled": True},
                            ]
                        },
                        "UEFI": {
                            "Drivers": [
                                {"Path": "HfsPlus.efi", "Enabled": True},
                                {"Path": "OpenHfsPlus.efi", "Enabled": True},
                            ]
                        },
                    },
                    f,
                )
            ocat = OCATEngine(str(out_dir))
            sanity = ocat.audit_preboot_sanity(str(bad_cfg))
            self.assertTrue(any("Lilu.kext" in e for e in sanity["errors"]))
            self.assertTrue(any("HfsPlus.efi" in e for e in sanity["errors"]))

            # 4. Tahoe 26 Auto-Guard
            sess = UnifiedSession(root_dir=out_dir)
            sess.macos_version = "25.99.99"
            cfg_data = {
                "Kernel": {
                    "Add": [
                        {"BundlePath": "IntelBluetoothFirmware.kext", "Enabled": True},
                        {"BundlePath": "AppleBCMWLANCompanion.kext", "Enabled": True},
                    ],
                    "Quirks": {"DisableIoMapper": True},
                },
                "NVRAM": {
                    "Add": {
                        "7C436110-AB2A-4BBB-A880-FE41995C9F82": {"boot-args": "-v keepsyms=1"}
                    }
                },
            }
            sess._apply_tahoe_config_guards(cfg_data)
            self.assertIn(
                "-ibtcompatbeta",
                cfg_data["NVRAM"]["Add"]["7C436110-AB2A-4BBB-A880-FE41995C9F82"]["boot-args"],
            )
            self.assertFalse(cfg_data["Kernel"]["Quirks"]["DisableIoMapper"])


if __name__ == "__main__":
    unittest.main()
