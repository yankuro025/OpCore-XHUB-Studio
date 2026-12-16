"""
unified_session.py - Core orchestrator merging OpCore-Simplify, XHUB-Mapper,
and the Single-File Unified SSDT Merger into one stateful engine.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import plistlib
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from Scripts import (
    acpi_guru,
    compatibility_checker,
    config_prodigy,
    gathering_files,
    hardware_customizer,
    kext_maestro,
    report_validator,
    run as oc_run,
    smbios,
    utils as oc_utils,
)
from Scripts.datasets import chipset_data, mac_model_data, os_data

from core import applealc_studio
from core import brightness_keys
from core import diagnostics_studio
from core import hidpi_studio
from core import macos_scanner
from core import pci_cosmetic
from core import xhub_engine as xhub
from core.acpi_merger import merge_and_compile_ssdts, merge_files_in_directory
from core.dsdt_analyzer import (
    analyze_dsdt_sources,
    check_kext_relevance,
    check_patch_relevance,
)
from core.kext_rules import enforce_kext_integrity, get_post_install_guides
from core.ocat_engine import OCATEngine
from core.macrecovery_engine import MacRecoveryEngine


class UnifiedSession:
    """
    Holds all state for both OpCore-Simplify EFI generation and XHUB-Mapper
    USB port mapping, sharing ACPI tables, Hardware Report, and iasl.
    """

    def __init__(self, root_dir: Optional[Path] = None):
        self.root_dir = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent
        self.result_dir = self.root_dir / "Results"
        self.saved_dir = self.root_dir / "Saved"
        self.sysreport_dir = self.root_dir / "SysReport"
        self.ui_style_file = self.saved_dir / "ui_style.json"

        # OpCore-Simplify engines
        self.u = oc_utils.Utils("OpCore XHUB Studio")
        self.u.clean_temporary_dir()
        self.ac = acpi_guru.ACPIGuru()
        self.c = compatibility_checker.CompatibilityChecker()
        self.co = config_prodigy.ConfigProdigy()
        self.o = gathering_files.gatheringFiles()
        self.h = hardware_customizer.HardwareCustomizer()
        self.k = kext_maestro.KextMaestro()
        self.s = smbios.SMBIOS()
        self.v = report_validator.ReportValidator()
        self.r = oc_run.Run()

        # OpCore workflow state
        self.hardware_report_path: Optional[str] = None
        self.org_hardware_report: Optional[dict] = None
        self.hardware_report: Optional[dict] = None
        self.customized_hardware: Optional[dict] = None
        self.disabled_devices: Dict[str, Any] = {}
        self.native_macos_version: Optional[List[str]] = None
        self.ocl_patched_macos_version: Optional[List[str]] = None
        self.suggested_macos_version: Optional[str] = None
        self.macos_version: Optional[str] = None
        self.needs_oclp: bool = False
        self.smbios_model: Optional[str] = None
        self.imported_smbios: Optional[Dict[str, Any]] = None
        self.compatibility_log: str = ""
        self.platform_mode: str = "Auto"  # "Auto" | "Desktop" | "Laptop"

        # XHUB-Mapper state
        self.iasl = xhub.Iasl(auto_download=True)
        self.xhub_acpi_label: str = ""
        self.xhub_acpi_paths: List[str] = []
        self.xhub_sources: List[Tuple[str, str]] = []
        self.dsdt_analysis: Optional[Dict[str, Any]] = None
        self.dsdt_hardware_summary: Optional[Dict[str, Any]] = None
        self.xhub_all_controllers: List[dict] = []
        self.xhub_show_ghosts: bool = False
        self.xhub_darwin_check: str = "osi"  # "osi" or "osdw"
        self.xhub_emit_disabled: bool = False
        self.xhub_include_in_build: bool = True
        self.xhub_live_usb_scan: Dict[str, Any] = {}

        # Single-SSDT unified output settings (ENFORCED by default per user requirement)
        self.unified_ssdt_name: str = "SSDT-UNIFIED"
        self.unified_oem_id: str = "OCXH"
        self.unified_table_id: str = "UNIFIED"
        self.clean_usb_kexts_with_xhub: bool = True
        self.tidy_efi_kexts: bool = True
        self.manual_xhci_unsupported: bool = False

        # PCI Cosmetic SSDT state (ported from PCIDevice.swift, zero-conflict ACPI _DSM)
        self.pci_cosmetic_devices: List[pci_cosmetic.PCICosmeticDevice] = []
        self.pci_cosmetic_include_in_build: bool = True
        self.pci_cosmetic_separate_ssdt: bool = False
        self.pci_cosmetic_only_unsupported: bool = False
        self.pci_cosmetic_brand_prefix: str = ""
        self.pci_cosmetic_apple_nvme: bool = True
        self._loaded_acpi_dsl_cache: List[Tuple[str, str]] = []

        # Fn Brightness Keys Manual SSDT Studio state
        self.bkey_config: brightness_keys.BrightnessKeyConfig = brightness_keys.BrightnessKeyConfig()
        self.bkey_scan_info: Dict[str, Any] = brightness_keys.scan_dsdt_brightness_paths(())

        # OCAuxiliaryTools (OCAT), MacRecovery, AppleALC Audio & HiDPI Studios
        self.ocat = OCATEngine(str(self.root_dir))
        self.macrecovery = MacRecoveryEngine(str(self.root_dir))
        self.applealc = applealc_studio.AppleALCStudio(self.root_dir)
        self.hidpi = hidpi_studio.HiDPIStudioState(self.result_dir)
        default_plist = self.result_dir / "EFI" / "OC" / "config.plist"
        if default_plist.is_file():
            try:
                self.ocat.load_config(str(default_plist))
            except Exception:
                pass

        # Build / live log state
        self.logs: List[str] = []
        self.build_status: Dict[str, Any] = {
            "running": False,
            "step": "",
            "progress": 0,
            "last_result": None,
            "error": None,
        }
        self.export_status: Dict[str, Any] = {
            "running": False,
            "step": "",
            "progress": 0,
            "last_result": None,
            "error": None,
        }
        self._lock = threading.RLock()

    def _emit_export(self, step: str, progress: int, running: bool = True, error: Optional[str] = None, last_result: Any = None) -> None:
        self.export_status["running"] = running
        self.export_status["step"] = step
        self.export_status["progress"] = int(max(0, min(100, progress)))
        self.export_status["error"] = error
        if last_result is not None:
            self.export_status["last_result"] = last_result

    # ------------------------------------------------------------------
    # Logging & Non-Interactive Guard
    # ------------------------------------------------------------------

    def log(self, message: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {message}"
        with self._lock:
            self.logs.append(line)
            if len(self.logs) > 500:
                self.logs = self.logs[-500:]

    @contextlib.contextmanager
    def _headless_io(self, auto_yes: bool = True):
        """
        Temporarily replaces Utils.request_input across OpCore-Simplify modules
        and captures stdout so GUI/API calls never block on stdin.
        """
        orig_req = oc_utils.Utils.request_input
        orig_head = oc_utils.Utils.head
        orig_resize = oc_utils.Utils.adjust_window_size

        prompt_calls = [0]

        def _fake_input(utils_self, prompt="Press Enter to continue..."):
            prompt_calls[0] += 1
            if prompt_calls[0] > 200:
                raise RuntimeError(f"Headless prompt loop detected on: {prompt}")
            p_low = str(prompt).lower()
            if "wifi profile" in p_low or "scan for wifi" in p_low:
                return "no"
            if "uefi" in p_low or "force load" in p_low or "continue" in p_low or "(yes/no)" in p_low or "(y/n)" in p_low:
                return "yes" if auto_yes else "no"
            if "combination" in p_low or "device (" in p_low:
                return "1"
            return ""

        def _fake_head(utils_self, text=None, width=68, resize=True, *args, **kwargs):
            if text:
                print(f"=== {text} ===")

        def _fake_resize(utils_self, content="", *args, **kwargs):
            return None

        buf = io.StringIO()
        oc_utils.Utils.request_input = _fake_input
        oc_utils.Utils.head = _fake_head
        oc_utils.Utils.adjust_window_size = _fake_resize
        try:
            with contextlib.redirect_stdout(buf):
                yield buf
        finally:
            oc_utils.Utils.request_input = orig_req
            oc_utils.Utils.head = orig_head
            oc_utils.Utils.adjust_window_size = orig_resize

    # ------------------------------------------------------------------
    # XHUB Visible Controllers Helper
    # ------------------------------------------------------------------

    @property
    def xhub_controllers(self) -> List[dict]:
        if self.xhub_show_ghosts:
            return self.xhub_all_controllers
        active = [c for c in self.xhub_all_controllers if c.get("is_live")]
        return active if active else self.xhub_all_controllers

    def set_xhub_controllers(self, ctrls: List[dict]) -> None:
        self.xhub_all_controllers = ctrls
        has_live = any(c.get("is_live") for c in ctrls)
        self.xhub_show_ghosts = not has_live

    # ------------------------------------------------------------------
    # Step 1: Hardware Report & Shared ACPI Ingestion
    # ------------------------------------------------------------------

    def export_hardware_report_windows(self) -> Dict[str, Any]:
        if os.name != "nt":
            raise xhub.UserError("Auto-export via Hardware Sniffer is only supported on Windows.")
        self._emit_export("Menyiapkan Hardware Sniffer...", 15, running=True, error=None)
        try:
            self.log("Fetching Hardware Sniffer...")
            with self._headless_io() as buf:
                hw_sniffer = self.o.gather_hardware_sniffer()
            if not hw_sniffer:
                raise xhub.UserError("Failed to download or locate Hardware Sniffer.")

            self._emit_export("Menjalankan Hardware Sniffer & dump tabel ACPI/DSDT...", 40, running=True)
            self.log(f"Running Hardware Sniffer -> {self.sysreport_dir}")
            output = self.r.run({"args": [hw_sniffer, "-e", "-o", str(self.sysreport_dir)]})
            if output[-1] != 0:
                code_map = {
                    3: "Error collecting hardware.",
                    4: "Error generating hardware report.",
                    5: "Error dumping ACPI tables.",
                }
                raise xhub.UserError(code_map.get(output[-1], f"Hardware Sniffer exited with code {output[-1]}."))

            report_path = self.sysreport_dir / "Report.json"
            acpi_dir = self.sysreport_dir / "ACPI"
            self._emit_export("Memvalidasi Report.json & menganalisis DSDT / Kexts / PCI...", 70, running=True)
            res = self.load_hardware_report(str(report_path), acpi_dir=str(acpi_dir) if acpi_dir.is_dir() else None)
            if self.xhub_all_controllers:
                self._emit_export("Memindai perangkat USB aktif & memetakan port XHUB...", 90, running=True)
                try:
                    self.scan_xhub_live_usb(live_os=True)
                    res["state"] = self.get_state_summary()
                except Exception as exc:
                    self.log(f"Auto Live USB scan warning: {exc}")
            self._emit_export(
                "Export Hardware Report selesai!",
                100,
                running=False,
                error=None,
                last_result={"report_path": str(report_path), "platform": "windows"},
            )
            return res
        except Exception as exc:
            self._emit_export(f"Export gagal: {exc}", 0, running=False, error=str(exc))
            raise

    def export_hardware_report_macos(self) -> Dict[str, Any]:
        if sys.platform != "darwin":
            raise xhub.UserError("Live macOS hardware scan is only supported on macOS.")
        out_path = self.sysreport_dir / "Report_macOS.json"
        self._emit_export("Memulai scan hardware live macOS (ioreg / system_profiler)...", 20, running=True, error=None)
        try:
            self.log(f"Scanning live macOS hardware -> {out_path}")
            macos_scanner.scan_macos_hardware_report(output_path=out_path)
            acpi_dir = self.sysreport_dir / "ACPI"
            self._emit_export("Memvalidasi Report_macOS.json & menganalisis ACPI / Kexts / PCI...", 60, running=True)
            res = self.load_hardware_report(str(out_path), acpi_dir=str(acpi_dir) if acpi_dir.is_dir() else None)
            if self.xhub_all_controllers:
                self._emit_export("Memindai perangkat USB aktif & memetakan port XHUB...", 88, running=True)
                try:
                    self.scan_xhub_live_usb(live_os=True)
                    res["state"] = self.get_state_summary()
                except Exception as exc:
                    self.log(f"Auto Live USB scan warning: {exc}")
            self._emit_export(
                "Scan hardware Mac selesai!",
                100,
                running=False,
                error=None,
                last_result={"report_path": str(out_path), "platform": "darwin"},
            )
            return res
        except Exception as exc:
            self._emit_export(f"Scan gagal: {exc}", 0, running=False, error=str(exc))
            raise

    def export_hardware_report_system(self) -> Dict[str, Any]:
        if os.name == "nt":
            return self.export_hardware_report_windows()
        if sys.platform == "darwin":
            return self.export_hardware_report_macos()
        raise xhub.UserError("Auto-scan from live system is currently supported on Windows and macOS.")

    def _is_local_sysreport(self) -> bool:
        """True only when active Report.json lives inside local SysReport/ (or no external report is loaded)."""
        if not self.hardware_report_path:
            return True
        try:
            return Path(self.hardware_report_path).resolve().parent == self.sysreport_dir.resolve()
        except OSError:
            return False

    def get_extracted_acpi_dir(self) -> Optional[str]:
        """Return extracted hardware ACPI folder (next to active Report.json; fallback to SysReport/ACPI only for local reports)."""
        candidates: List[Path] = []
        if self.hardware_report_path:
            candidates.append(Path(self.hardware_report_path).parent / "ACPI")
        if self._is_local_sysreport():
            candidates.append(self.sysreport_dir / "ACPI")
            if sys.platform == "darwin":
                volumes_root = Path("/Volumes")
                if volumes_root.is_dir():
                    try:
                        for vol in sorted(volumes_root.iterdir()):
                            if vol.name.upper().startswith("EFI"):
                                candidates.append(vol / "SysReport" / "ACPI")
                    except OSError:
                        pass
        seen: Set[str] = set()
        for cand in candidates:
            key = str(cand).lower()
            if key in seen or not cand.is_dir():
                continue
            seen.add(key)
            if any(p.is_file() and p.suffix.lower() in (".aml", ".dsl") for p in cand.iterdir()):
                return str(cand)
        return None

    def load_hardware_report(self, report_path: str, acpi_dir: Optional[str] = None) -> Dict[str, Any]:
        norm_path = self.u.normalize_path(report_path)
        is_valid, errors, warnings, data = self.v.validate_report(norm_path)
        if not is_valid or errors:
            raise xhub.UserError("Invalid Hardware Report:\n" + "\n".join(str(e) for e in errors))

        self.hardware_report_path = norm_path
        self.org_hardware_report = data
        self.hardware_report = None
        self.customized_hardware = None
        self.disabled_devices = {}
        self.manual_xhci_unsupported = False

        # Reset previous machine's OpCore / ACPI / XHUB / PCI / Brightness state cleanly
        self.ac = acpi_guru.ACPIGuru()
        self.c = compatibility_checker.CompatibilityChecker()
        self.h = hardware_customizer.HardwareCustomizer()
        self.s = smbios.SMBIOS()
        self.xhub_acpi_label = ""
        self.xhub_acpi_paths = []
        self.xhub_sources = []
        self._loaded_acpi_dsl_cache = []
        self.xhub_all_controllers = []
        self.dsdt_analysis = None
        self.dsdt_hardware_summary = None
        self.pci_cosmetic_devices = []
        self.xhub_live_usb_scan = {}
        self.bkey_scan_info = brightness_keys.scan_dsdt_brightness_paths(())

        # Auto-detect companion ACPI folder next to Report.json; only fall back to local SysReport/ACPI for local reports
        candidate_acpi = None
        if acpi_dir and Path(acpi_dir).exists():
            candidate_acpi = Path(acpi_dir)
        else:
            sibling = Path(norm_path).parent / "ACPI"
            if sibling.is_dir():
                candidate_acpi = sibling
            elif self._is_local_sysreport() and (self.sysreport_dir / "ACPI").is_dir():
                candidate_acpi = self.sysreport_dir / "ACPI"

        if candidate_acpi:
            self.log(f"Loading ACPI tables from {candidate_acpi} for OpCore + XHUB...")
            with self._headless_io():
                self.ac.read_acpi_tables(str(candidate_acpi))
            try:
                self.load_xhub_acpi([str(candidate_acpi)])
            except Exception as exc:
                self.log(f"XHUB ACPI scan warning: {exc}")

        # Run compatibility check
        self.log("Running OpCore compatibility check...")
        with self._headless_io() as buf:
            (
                self.hardware_report,
                self.native_macos_version,
                self.ocl_patched_macos_version,
                self.suggested_macos_version,
            ) = self.c.check_compatibility(data)
        self.compatibility_log = buf.getvalue()

        # Auto-select suggested macOS version and initialize downstream selections
        self.select_macos_version(self.suggested_macos_version)

        # Re-correlate XHUB controllers & refresh DSDT analysis with Report.json Platform (Desktop/Laptop)
        if self.xhub_all_controllers:
            xhub.correlate_controllers(self.xhub_all_controllers, hardware_report=self.hardware_report)
            self.set_xhub_controllers(self.xhub_all_controllers)
        if self.xhub_sources:
            self.dsdt_analysis = analyze_dsdt_sources(
                self.xhub_sources,
                xhub_active=self.xhub_include_in_build,
                platform_override=self._platform_override(),
            )
            self._apply_dsdt_signals(apply_patches=True, apply_kexts=True, merge_mode=True)
            self.scan_brightness_from_dsdt()
        self.enforce_smart_kext_rules()
        self._prune_platform_mismatched_kexts()

        self.log(f"Loaded hardware report: {norm_path}")
        return {
            "report_path": norm_path,
            "warnings": warnings,
            "acpi_auto_loaded": str(candidate_acpi) if candidate_acpi else None,
            "state": self.get_state_summary(),
        }

    def select_macos_version(self, target_version: str) -> Dict[str, Any]:
        if not self.hardware_report and not self.dsdt_analysis:
            raise xhub.UserError("Please load a Hardware Report or DSDT (.aml/.dsl) first.")

        # Normalize major version (e.g. "24" -> "24.99.99")
        parts = str(target_version).strip().split(".")
        if len(parts) == 1:
            target_version = f"{parts[0]}.99.99"
        elif len(parts) == 2:
            target_version = f"{parts[0]}.{parts[1]}.99"

        self.macos_version = target_version
        self.log(f"Configuring target macOS {os_data.get_macos_name_by_darwin(target_version)} ({target_version})...")

        if not self.hardware_report:
            # DSDT-only mode: update target macOS version and re-enforce kext rules
            self.enforce_smart_kext_rules()
            return self.get_state_summary()

        with self._headless_io():
            self.customized_hardware, self.disabled_devices, self.needs_oclp = self.h.hardware_customization(
                self.hardware_report, self.macos_version
            )
            self.smbios_model = self.s.select_smbios_model(self.customized_hardware, self.macos_version)
            self.ac.select_acpi_patches(self.customized_hardware, self.disabled_devices)
            self.needs_oclp = self.k.select_required_kexts(
                self.customized_hardware, self.macos_version, self.needs_oclp, self.ac.patches
            )
            self.s.smbios_specific_options(
                self.customized_hardware, self.smbios_model, self.macos_version, self.ac.patches, self.k
            )

        self.enforce_smart_kext_rules()
        self._prune_platform_mismatched_kexts()
        self.refresh_pci_cosmetic_from_report()
        return self.get_state_summary()

    def set_smbios_model(self, model_name: str) -> Dict[str, Any]:
        if not self.customized_hardware and not self.dsdt_analysis:
            raise xhub.UserError("Load a Hardware Report or DSDT (.aml/.dsl) first.")
        self.smbios_model = model_name
        if self.customized_hardware and self.macos_version:
            with self._headless_io():
                self.s.smbios_specific_options(
                    self.customized_hardware, self.smbios_model, self.macos_version, self.ac.patches, self.k
                )
        self.log(f"SMBIOS updated to {model_name}")
        return self.get_state_summary()

    def _resolve_plist_path(self, raw_path: str) -> Path:
        p = xhub.check_path(raw_path)
        if not p:
            raise xhub.UserError(f"Path not found: {raw_path}")
        if p.is_dir():
            oc = xhub.resolve_oc_dir(p)
            cand = oc / "config.plist"
            if cand.is_file():
                return cand
            raise xhub.UserError(f"config.plist not found in {p}")
        return p

    def import_smbios_from_plist(self, path: str) -> Dict[str, Any]:
        """Extract PlatformInfo -> Generic SMBIOS identity from an old OpenCore config.plist."""
        cfg_path = self._resolve_plist_path(path)
        try:
            with cfg_path.open("rb") as f:
                cfg = plistlib.load(f)
        except Exception as exc:
            raise xhub.UserError(f"Failed to parse {cfg_path.name}: {exc}")

        generic = cfg.get("PlatformInfo", {}).get("Generic", {})
        if not isinstance(generic, dict) or not generic.get("SystemProductName"):
            raise xhub.UserError("PlatformInfo -> Generic -> SystemProductName not found in config.plist.")

        rom_raw = generic.get("ROM", b"")
        if isinstance(rom_raw, bytes):
            rom_bytes = rom_raw
            rom_hex = ":".join(f"{b:02X}" for b in rom_raw)
        else:
            rom_str = re.sub(r"[^0-9A-Fa-f]", "", str(rom_raw))
            rom_bytes = bytes.fromhex(rom_str) if len(rom_str) % 2 == 0 and rom_str else b""
            rom_hex = ":".join(f"{b:02X}" for b in rom_bytes)

        self.imported_smbios = {
            "source_path": str(cfg_path),
            "SystemProductName": str(generic.get("SystemProductName", "")),
            "SystemSerialNumber": str(generic.get("SystemSerialNumber", "")),
            "MLB": str(generic.get("MLB", "")),
            "SystemUUID": str(generic.get("SystemUUID", "")),
            "ROM_hex": rom_hex,
            "ROM_bytes": rom_bytes,
        }
        self.smbios_model = self.imported_smbios["SystemProductName"]
        if self.customized_hardware and self.macos_version:
            with self._headless_io():
                self.s.smbios_specific_options(
                    self.customized_hardware, self.smbios_model, self.macos_version, self.ac.patches, self.k
                )
        self.log(
            f"Imported SMBIOS from {cfg_path.name}: {self.imported_smbios['SystemProductName']} "
            f"(SN: {self.imported_smbios['SystemSerialNumber']})"
        )
        return self.get_state_summary()

    def clear_imported_smbios(self) -> Dict[str, Any]:
        self.imported_smbios = None
        self.log("Cleared imported SMBIOS — build will generate a new SMBIOS.")
        return self.get_state_summary()

    def apply_imported_smbios_to_plist(self, target_path: Optional[str] = None) -> Dict[str, Any]:
        """Copy the imported old SMBIOS directly into a target config.plist (defaults to Results/EFI/OC/config.plist)."""
        if not self.imported_smbios:
            raise xhub.UserError("Import an old SMBIOS config.plist first.")
        dst = (
            self._resolve_plist_path(target_path)
            if target_path
            else (self.result_dir / "EFI" / "OC" / "config.plist")
        )
        if not dst.is_file():
            raise xhub.UserError(f"Target config.plist not found: {dst}")

        backup = dst.with_name(f"config.plist.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(dst, backup)
        with dst.open("rb") as f:
            cfg = plistlib.load(f)

        gen = cfg.setdefault("PlatformInfo", {}).setdefault("Generic", {})
        for key in ("SystemProductName", "SystemSerialNumber", "MLB", "SystemUUID"):
            if self.imported_smbios.get(key):
                gen[key] = self.imported_smbios[key]
        if self.imported_smbios.get("ROM_bytes"):
            gen["ROM"] = self.imported_smbios["ROM_bytes"]

        with dst.open("wb") as f:
            plistlib.dump(cfg, f, sort_keys=False)

        self.log(f"Copied SMBIOS ({self.imported_smbios['SystemProductName']}) -> {dst} (Backup: {backup.name})")
        return {
            "target_plist": str(dst),
            "backup": str(backup),
            "smbios": {k: v for k, v in self.imported_smbios.items() if k != "ROM_bytes"},
        }

    def toggle_acpi_patch(self, index: int, checked: Optional[bool] = None) -> Dict[str, Any]:
        if not (0 <= index < len(self.ac.patches)):
            raise xhub.UserError("Invalid ACPI patch index.")
        patch = self.ac.patches[index]
        patch.checked = (not patch.checked) if checked is None else bool(checked)
        warning = None
        if patch.checked:
            warning = check_patch_relevance(patch.name, self.dsdt_analysis, xhub_active=self.xhub_include_in_build)
            if warning:
                self.log(f"WARNING [ACPI {patch.name}]: {warning}")
        return {"index": index, "name": patch.name, "checked": patch.checked, "warning": warning}

    LAPTOP_ONLY_KEXTS = {
        "SMCBatteryManager",
        "SMCLightSensor",
        "BrightnessKeys",
        "ECEnabler",
        "VoodooPS2Controller",
        "VoodooI2C",
        "VoodooI2CHID",
        "VoodooI2CELAN",
        "VoodooI2CSynaptics",
        "VoodooI2CFTE",
        "VoodooI2CAtmelMXT",
        "AlpsHID",
        "VoodooSMBus",
        "VoodooRMI",
        "AsusSMC",
        "YogaSMC",
        "BigSurface",
    }
    DESKTOP_ONLY_KEXTS = {"SMCSuperIO"}
    LAPTOP_ONLY_PATCHES = {"PNLF", "BATP", "ALS", "GPI0", "Surface Patch"}

    def _platform_override(self) -> Optional[str]:
        if self.platform_mode in ("Desktop", "Laptop"):
            return self.platform_mode
        hw = self.customized_hardware or self.hardware_report
        if isinstance(hw, dict):
            plat = hw.get("Motherboard", {}).get("Platform")
            if plat in ("Desktop", "Laptop"):
                return plat
        return None

    def effective_platform(self) -> str:
        ov = self._platform_override()
        if ov:
            return ov
        if self.dsdt_analysis and self.dsdt_analysis.get("platform") in ("Desktop", "Laptop"):
            return self.dsdt_analysis["platform"]
        return "Auto"

    def set_platform_mode(self, mode: str) -> Dict[str, Any]:
        if mode not in ("Auto", "Desktop", "Laptop"):
            raise xhub.UserError("Platform mode must be Auto, Desktop, or Laptop.")
        self.platform_mode = mode
        eff = self.effective_platform()

        # Sync DSDT analysis with new platform
        if self.xhub_sources:
            self.dsdt_analysis = analyze_dsdt_sources(
                self.xhub_sources,
                xhub_active=self.xhub_include_in_build,
                platform_override=self._platform_override(),
            )
            self.scan_brightness_from_dsdt()

        # Clean up incompatible patches/kexts immediately when Desktop/Laptop is chosen
        if eff == "Desktop":
            for p in self.ac.patches:
                if p.name in self.LAPTOP_ONLY_PATCHES and p.checked:
                    p.checked = False
            for idx, k in enumerate(self.k.kexts):
                if k.name in self.LAPTOP_ONLY_KEXTS and k.checked:
                    self.k.uncheck_kext(idx)
        elif eff == "Laptop":
            for idx, k in enumerate(self.k.kexts):
                if k.name in self.DESKTOP_ONLY_KEXTS and k.checked:
                    self.k.uncheck_kext(idx)

        self.log(f"Platform mode set to: {mode} (effective: {eff})")
        return self.get_state_summary()

    def enforce_smart_kext_rules(
        self,
        recently_enabled: Optional[str] = None,
        recently_disabled: Optional[str] = None,
    ) -> Dict[str, List[str]]:
        """
        Enforce 1-package kext bundles and remove all conflicting / same-type kexts.
        Returns {"auto_enabled": [...], "auto_disabled": [...]}.
        """
        target_ver = self.macos_version or "24.99.99"
        try:
            is_monterey_plus = self.u.parse_darwin_version(target_ver) >= self.u.parse_darwin_version("21.0.0")
        except Exception:
            is_monterey_plus = True

        res = enforce_kext_integrity(
            kext_maestro_obj=self.k,
            index_by_name=kext_maestro.kext_data.kext_index_by_name,
            target_version=target_ver,
            is_monterey_plus=is_monterey_plus,
            xhub_active=bool(self.xhub_include_in_build and self.xhub_all_controllers),
            clean_usb_kexts=self.clean_usb_kexts_with_xhub,
            recently_enabled=recently_enabled,
            xhub_mapper_enabled=bool(self.xhub_include_in_build and self.clean_usb_kexts_with_xhub),
            allow_manual_xhci=self.manual_xhci_unsupported,
            recently_disabled=recently_disabled,
        )
        if res["auto_enabled"]:
            self.log(f"Kext 1-Paket Wajib aktif otomatis: {', '.join(res['auto_enabled'])}")
        if res["auto_disabled"]:
            self.log(f"Kext konflik/tipe sama dimatikan otomatis: {', '.join(res['auto_disabled'])}")
        return res

    def _prune_platform_mismatched_kexts(self) -> List[str]:
        eff = self.effective_platform()
        removed: List[str] = []
        if eff == "Desktop":
            for idx, k in enumerate(self.k.kexts):
                if k.name in self.LAPTOP_ONLY_KEXTS and k.checked:
                    self.k.uncheck_kext(idx)
                    removed.append(k.name)
        elif eff == "Laptop":
            for idx, k in enumerate(self.k.kexts):
                if k.name in self.DESKTOP_ONLY_KEXTS and k.checked:
                    self.k.uncheck_kext(idx)
                    removed.append(k.name)
        return removed

    def auto_optimize_kexts(self) -> Dict[str, Any]:
        """Reset and auto-select the optimal kext set for loaded hardware/DSDT & target macOS."""
        if not self.hardware_report and not self.dsdt_analysis:
            raise xhub.UserError("Load a Hardware Report or DSDT (.aml/.dsl) first.")
        target_ver = self.macos_version or self.suggested_macos_version or "24.99.99"
        if self.hardware_report:
            with self._headless_io():
                if not self.customized_hardware:
                    self.customized_hardware, self.disabled_devices, self.needs_oclp = self.h.hardware_customization(
                        self.hardware_report, target_ver
                    )
                if not self.smbios_model:
                    self.smbios_model = self.s.select_smbios_model(self.customized_hardware, target_ver)
                self.needs_oclp = self.k.select_required_kexts(
                    self.customized_hardware, target_ver, self.needs_oclp, self.ac.patches
                )
                self.s.smbios_specific_options(
                    self.customized_hardware, self.smbios_model, target_ver, self.ac.patches, self.k
                )
            self.enforce_smart_kext_rules()
            self._prune_platform_mismatched_kexts()
        else:
            self.apply_dsdt_auto_detection(apply_patches=False, apply_kexts=True)
            self._prune_platform_mismatched_kexts()
        enabled_names = [k.name for k in self.k.kexts if k.checked]
        self.log(f"Auto-Optimize Kexts: {len(enabled_names)} kext optimal aktif.")
        return {"enabled_count": len(enabled_names), "enabled_kexts": enabled_names, "state": self.get_state_summary()}

    def toggle_kext(self, index: int, checked: Optional[bool] = None, force_load: bool = False) -> Dict[str, Any]:
        if not (0 <= index < len(self.k.kexts)):
            raise xhub.UserError("Invalid Kext index.")
        kext = self.k.kexts[index]
        want = (not kext.checked) if checked is None else bool(checked)
        if kext.name == "XHCI-unsupported":
            self.manual_xhci_unsupported = want
        warning = None
        rule_changes = {"auto_enabled": [], "auto_disabled": []}
        if want:
            self.k.check_kext(index, self.macos_version or "24.99.99", force_load=force_load)
            rule_changes = self.enforce_smart_kext_rules(recently_enabled=kext.name if kext.checked else None)
            warning = check_kext_relevance(
                kext.name,
                self.dsdt_analysis,
                xhub_active=self.xhub_include_in_build,
                hardware_report=self.customized_hardware or self.hardware_report,
            )
            if warning:
                self.log(f"WARNING [Kext {kext.name}]: {warning}")
        else:
            self.k.uncheck_kext(index)
            rule_changes = self.enforce_smart_kext_rules(
                recently_disabled=kext.name if not kext.checked else None
            )
        return {
            "index": index,
            "name": kext.name,
            "checked": kext.checked,
            "warning": warning,
            "auto_enabled": rule_changes["auto_enabled"],
            "auto_disabled": rule_changes["auto_disabled"],
        }

    def _apply_dsdt_signals(
        self,
        apply_patches: bool = True,
        apply_kexts: bool = True,
        merge_mode: bool = False,
    ) -> Dict[str, Any]:
        """Apply or merge DSDT/SSDT signals into ACPI Patches & Kexts automatically."""
        analysis = analyze_dsdt_sources(
            self.xhub_sources,
            xhub_active=self.xhub_include_in_build,
            platform_override=self._platform_override(),
        )
        self.dsdt_analysis = analysis
        eff_plat = self.effective_platform()

        if apply_patches:
            wanted_patches = set(analysis["acpi_patches"].keys())
            if self.smbios_model and "MacPro" in self.smbios_model:
                wanted_patches.discard("MCHC")
            if self.xhub_include_in_build and self.xhub_all_controllers:
                wanted_patches.discard("USB Reset")
            if eff_plat == "Desktop":
                wanted_patches -= self.LAPTOP_ONLY_PATCHES
            for p in self.ac.patches:
                if merge_mode:
                    if p.name in wanted_patches:
                        p.checked = True
                else:
                    p.checked = p.name in wanted_patches
            if self.xhub_include_in_build and self.xhub_all_controllers:
                for p in self.ac.patches:
                    if p.name == "USB Reset":
                        p.checked = False

        if apply_kexts:
            target_ver = self.macos_version or "24.99.99"
            if not merge_mode and self.customized_hardware and self.macos_version:
                with self._headless_io():
                    self.needs_oclp = self.k.select_required_kexts(
                        self.customized_hardware, self.macos_version, self.needs_oclp, self.ac.patches
                    )
                    if self.smbios_model:
                        self.s.smbios_specific_options(
                            self.customized_hardware, self.smbios_model, self.macos_version, self.ac.patches, self.k
                        )

            if not self.hardware_report and not merge_mode:
                for idx in range(len(self.k.kexts)):
                    self.k.uncheck_kext(idx)

            active_groups = {
                k.conflict_group_id for k in self.k.kexts if k.checked and k.conflict_group_id
            }
            wanted_kexts = set(analysis["kexts"].keys())
            if self.hardware_report:
                wanted_kexts -= {
                    "itlwm",
                    "IntelBluetoothFirmware",
                    "IntelBTPatcher",
                    "BlueToolFixup",
                    "IntelMausiEthernet",
                    "WhateverGreen",
                    "NootedRed",
                }
            hw_gpus = (self.customized_hardware or self.hardware_report or {}).get("GPU", {})
            if any("AMD" in g.get("Manufacturer", "") and "Discrete GPU" in g.get("Device Type", "") for g in hw_gpus.values()):
                wanted_kexts.add("SMCRadeonSensors")
            for idx, k in enumerate(self.k.kexts):
                if k.name in wanted_kexts:
                    if eff_plat == "Desktop" and k.name in self.LAPTOP_ONLY_KEXTS:
                        continue
                    if eff_plat == "Laptop" and k.name in self.DESKTOP_ONLY_KEXTS:
                        continue
                    if k.conflict_group_id and k.conflict_group_id in active_groups and not k.checked:
                        continue
                    ok = self.k.check_kext(idx, target_ver, force_load=False)
                    if not ok and getattr(k, "allow_force_load", False):
                        self.k.check_kext(idx, target_ver, force_load=True)
                    if k.checked and k.conflict_group_id:
                        active_groups.add(k.conflict_group_id)

            self.enforce_smart_kext_rules()
            self._prune_platform_mismatched_kexts()
        return analysis

    def apply_dsdt_auto_detection(
        self,
        apply_patches: bool = True,
        apply_kexts: bool = True,
    ) -> Dict[str, Any]:
        """Auto-select ACPI Patches and/or Kexts directly from loaded DSDT/SSDT tables."""
        if not self.xhub_sources:
            auto_dir = self.get_extracted_acpi_dir()
            if auto_dir:
                self.load_xhub_acpi([auto_dir], allow_no_usb=True)
        if not self.xhub_sources:
            raise xhub.UserError(
                "Belum ada file DSDT/SSDT (.aml / .dsl) atau folder ACPI yang dimuat. "
                "Muat terlebih dahulu di Tab 1 (Hardware & macOS) atau Tab 4 (XHUB USB Mapper)."
            )

        analysis = self._apply_dsdt_signals(
            apply_patches=apply_patches,
            apply_kexts=apply_kexts,
            merge_mode=False,
        )

        self.log(
            f"DSDT Auto-Detect ({analysis['platform']}): selected "
            f"{len(analysis['acpi_patches'])} ACPI patch(es) & {len(analysis['kexts'])} kext(s)."
        )
        return analysis

    def resync_from_hardware(
        self,
        apply_patches: bool = True,
        apply_kexts: bool = True,
        refresh_live: bool = False,
    ) -> Dict[str, Any]:
        """Auto re-sync ACPI patches and/or Kexts from loaded (or live-scanned) hardware + optional DSDT."""
        if refresh_live or (not self.hardware_report and not self.xhub_sources):
            if sys.platform == "darwin" or os.name == "nt":
                self.export_hardware_report_system()
            elif not self.hardware_report and not self.xhub_sources:
                raise xhub.UserError(
                    "Belum ada Hardware Report atau DSDT yang dimuat. "
                    "Muat Report.json atau DSDT di Tab 1 terlebih dahulu."
                )

        if self.hardware_report:
            if not self.xhub_sources:
                auto_dir = self.get_extracted_acpi_dir()
                if auto_dir:
                    try:
                        self.load_xhub_acpi([auto_dir], allow_no_usb=True)
                    except Exception as exc:
                        self.log(f"Auto ACPI load during hardware re-sync warning: {exc}")

            target_ver = self.macos_version or self.suggested_macos_version or "24.99.99"
            prev_patches = [p.checked for p in self.ac.patches]
            prev_kexts = [k.checked for k in self.k.kexts]

            with self._headless_io():
                self.customized_hardware, self.disabled_devices, self.needs_oclp = self.h.hardware_customization(
                    self.hardware_report, target_ver
                )
                if not self.smbios_model:
                    self.smbios_model = self.s.select_smbios_model(self.customized_hardware, target_ver)
                if apply_patches:
                    self.ac.select_acpi_patches(self.customized_hardware, self.disabled_devices)
                if apply_kexts:
                    self.needs_oclp = self.k.select_required_kexts(
                        self.customized_hardware, target_ver, self.needs_oclp, self.ac.patches
                    )
                self.s.smbios_specific_options(
                    self.customized_hardware, self.smbios_model, target_ver, self.ac.patches, self.k
                )

            if not apply_patches and len(prev_patches) == len(self.ac.patches):
                for p, was_checked in zip(self.ac.patches, prev_patches):
                    p.checked = was_checked
            if not apply_kexts and len(prev_kexts) == len(self.k.kexts):
                for k, was_checked in zip(self.k.kexts, prev_kexts):
                    k.checked = was_checked

            dsdt_used = False
            if self.xhub_sources:
                self._apply_dsdt_signals(
                    apply_patches=apply_patches,
                    apply_kexts=apply_kexts,
                    merge_mode=True,
                )
                dsdt_used = True

            if apply_kexts:
                self.enforce_smart_kext_rules()
                self._prune_platform_mismatched_kexts()
            self.refresh_pci_cosmetic_from_report()

            acpi_enabled = sum(1 for p in self.ac.patches if p.checked)
            kext_enabled = sum(1 for k in self.k.kexts if k.checked)
            mode_label = "Hardware + DSDT" if dsdt_used else "Hardware"
            self.log(
                f"Auto Re-Sync ({mode_label} / {self.effective_platform()}): "
                f"{acpi_enabled} ACPI patch(es), {kext_enabled} kext(s) aktif."
            )
            return {
                "mode": mode_label,
                "platform": self.effective_platform(),
                "dsdt_used": dsdt_used,
                "acpi_enabled": acpi_enabled,
                "kext_enabled": kext_enabled,
                "state": self.get_state_summary(),
            }

        # Fallback: DSDT-only session
        analysis = self.apply_dsdt_auto_detection(apply_patches=apply_patches, apply_kexts=apply_kexts)
        return {
            "mode": "DSDT",
            "platform": analysis.get("platform", self.effective_platform()),
            "dsdt_used": True,
            "acpi_enabled": sum(1 for p in self.ac.patches if p.checked),
            "kext_enabled": sum(1 for k in self.k.kexts if k.checked),
            "state": self.get_state_summary(),
        }

    # ------------------------------------------------------------------
    # XHUB-Mapper Operations (Standalone OR Shared with OpCore-Simplify)
    # ------------------------------------------------------------------

    def load_xhub_acpi(
        self,
        paths: List[str],
        preselect: str = "connectable",
        allow_no_usb: bool = False,
    ) -> Dict[str, Any]:
        resolved: List[Path] = []
        expanded_raw: List[str] = []
        for raw in paths:
            if ";" in str(raw):
                expanded_raw.extend(part.strip() for part in str(raw).split(";") if part.strip())
            else:
                expanded_raw.append(str(raw))
        for raw in expanded_raw:
            p = xhub.check_path(raw)
            if p:
                resolved.append(p)
            else:
                resolved.extend(xhub.parse_dropped(raw))
        if not resolved:
            raise xhub.UserError("No valid ACPI folder or DSDT/SSDT (.aml / .dsl) files provided.")

        sources, failed = xhub.load_acpi(resolved, self.iasl)
        self._loaded_acpi_dsl_cache = list(sources)
        scanned = xhub.scan_sources(
            sources,
            preselect=preselect,
            hardware_report=self.hardware_report,
        )
        if not scanned and not allow_no_usb:
            raise xhub.UserError("No RHUB/HUBN USB root hubs found in the loaded ACPI tables.")

        self.set_xhub_controllers(scanned)
        if self.xhub_live_usb_scan:
            xhub.apply_live_usb_to_controllers(self.xhub_all_controllers, self.xhub_live_usb_scan)
            self.set_xhub_controllers(self.xhub_all_controllers)
        self.xhub_sources = sources
        self.xhub_acpi_label = f"{len(sources)} ACPI table(s) loaded"
        self.xhub_acpi_paths = [str(p) for p in resolved]

        # Automatically analyze DSDT/SSDT signals (honoring Report.json Desktop/Laptop platform if loaded)
        self.dsdt_analysis = analyze_dsdt_sources(
            sources,
            xhub_active=self.xhub_include_in_build,
            platform_override=self._platform_override(),
        )
        # Build DSDT-derived hardware summary for Tab 1 (Hardware & macOS) when Report.json isn't loaded
        hw_sum = dict(self.dsdt_analysis.get("hardware_summary") or {})
        if scanned:
            usb_map = dict(hw_sum.get("USB Controllers") or {})
            for c in scanned:
                cnt = len(c.get("ports", []))
                usb_map[f"{c['path']}.{c['hub']} ({cnt} ports)"] = {"Source": "DSDT"}
            hw_sum["USB Controllers"] = usb_map
        self.dsdt_hardware_summary = hw_sum

        # Auto-scan EC/PS2K/IGPU/_Qxx/BRT6 for Fn Brightness SSDT Studio
        self.scan_brightness_from_dsdt()
        # If no Report.json is loaded yet, auto-apply DSDT-detected patches, kexts & default macOS/SMBIOS!
        if not self.hardware_report:
            if not self.suggested_macos_version:
                self.suggested_macos_version = "24.99.99"
            if not self.macos_version:
                self.macos_version = self.suggested_macos_version
            if not self.smbios_model:
                is_amd = bool((self.dsdt_analysis.get("signals") or {}).get("amd_platform"))
                is_lap = self.dsdt_analysis.get("platform") == "Laptop"
                if is_amd:
                    self.smbios_model = "MacBookPro16,3" if is_lap else "MacPro7,1"
                else:
                    self.smbios_model = "MacBookPro16,1" if is_lap else "iMac20,1"
            self.apply_dsdt_auto_detection(apply_patches=True, apply_kexts=True)
        else:
            self._apply_dsdt_signals(apply_patches=True, apply_kexts=True, merge_mode=True)

        # Also feed OpCore's ACPIGuru with the newly loaded ACPI table/folder
        if resolved[0].exists():
            try:
                with self._headless_io():
                    self.ac.read_acpi_tables(str(resolved[0]))
            except Exception:
                pass

        # Automatically populate PCI Cosmetic from Report.json, local SysReport Windows PnP, or DSDT itself
        is_local_acpi = False
        try:
            sysrep_resolved = self.sysreport_dir.resolve()
            is_local_acpi = any(
                p.resolve() == sysrep_resolved or sysrep_resolved in p.resolve().parents
                for p in resolved
            )
        except OSError:
            is_local_acpi = False

        if self.org_hardware_report:
            self.refresh_pci_cosmetic_from_report()
        elif os.name == "nt" and is_local_acpi and not self.pci_cosmetic_devices:
            try:
                self.scan_windows_pci_cosmetic()
            except Exception as exc:
                self.log(f"PCI Cosmetic auto-scan warning: {exc}")
        else:
            dsdt_devs = pci_cosmetic.extract_from_acpi_sources(sources)
            pci_cosmetic.apply_conflict_checks(dsdt_devs, acpi_sources=sources)
            self.pci_cosmetic_devices = dsdt_devs

        live_cnt = sum(1 for c in scanned if c.get("is_live"))
        self.log(f"1x DSDT Load complete -> OpCore + XHUB ({len(scanned)} hub, {live_cnt} active) + PCI Cosmetic ({len(self.pci_cosmetic_devices)} device).")
        return {
            "tables_loaded": len(sources),
            "failed_decompile": failed,
            "controllers_total": len(scanned),
            "controllers_live": live_cnt,
            "xhub": self.get_xhub_state(),
        }

    def import_xhub_port_file(self, file_path: Optional[str] = None) -> Dict[str, Any]:
        if not file_path:
            # Default to persistent Saved/ports.json (fallback to Results/ports.json)
            cand = self.saved_dir / "ports.json"
            if not cand.is_file():
                cand = self.result_dir / "ports.json"
            if not cand.is_file():
                raise xhub.UserError("Belum ada Saved/ports.json. Klik 'Save ports.json' terlebih dahulu atau pilih file via Browse.")
            p = cand
        else:
            p = xhub.check_path(file_path)
        if not p or not p.is_file():
            raise xhub.UserError(f"Port map file not found: {file_path}")

        raw_bytes = p.read_bytes()
        try:
            doc = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except Exception:
            doc = plistlib.loads(raw_bytes)

        # Case 1: Native XHUB ports.json merged cleanly onto currently loaded ACPI controllers
        if (
            isinstance(doc, dict)
            and isinstance(doc.get("controllers"), list)
            and doc["controllers"]
            and "identifiers" not in doc["controllers"][0]
            and self.xhub_all_controllers
        ):
            imported_ctrls = xhub.normalize_imported_data(doc)["controllers"]
            matched = 0
            total = sum(len(c.get("ports", [])) for c in self.xhub_all_controllers)
            for acpi_ctrl in self.xhub_all_controllers:
                acpi_toks = xhub.normalize_path_tokens(acpi_ctrl["path"])
                match_ic = next(
                    (ic for ic in imported_ctrls if xhub.normalize_path_tokens(ic["path"]) == acpi_toks),
                    None,
                )
                if not match_ic:
                    continue
                by_name = {str(ip.get("name", "")).upper(): ip for ip in match_ic.get("ports", [])}
                by_adr = {
                    xhub.to_int(ip["adr"]): ip
                    for ip in match_ic.get("ports", [])
                    if ip.get("adr") not in (None, "")
                }
                for ap in acpi_ctrl.get("ports", []):
                    ap_name = str(ap.get("name", "")).upper()
                    ap_adr = xhub.to_int(ap["adr"]) if ap.get("adr") not in (None, "") else None
                    ip = by_name.get(ap_name) or (by_adr.get(ap_adr) if ap_adr is not None else None)
                    if ip:
                        ap["keep"] = bool(ip.get("keep", False))
                        if ip.get("type"):
                            ap["type"] = ip["type"]
                        if ip.get("label"):
                            ap["label"] = ip["label"]
                        if ip.get("adr") and not ap.get("adr"):
                            ap["adr"] = ip["adr"]
                        if ap["keep"]:
                            matched += 1
                    else:
                        ap["keep"] = False
            self.xhub_acpi_label = f"{self.xhub_acpi_label} + {p.name}"
            self.log(f"Imported {p.name}: restored {matched} enabled port(s) across {total} ACPI port(s).")
            return {"mode": "matched_ports_json", "matched": matched, "total": total, "path": str(p), "xhub": self.get_xhub_state()}

        # Case 2: USBMap / USBToolBox matched onto loaded ACPI controllers
        usbmap_ctrls = xhub.parse_usbmap_controllers(doc) if isinstance(doc, dict) else []
        if usbmap_ctrls and self.xhub_all_controllers:
            matched, total = xhub.apply_usbmap_to_acpi_controllers(self.xhub_all_controllers, usbmap_ctrls)
            self.xhub_acpi_label = f"{self.xhub_acpi_label} + {p.name}"
            self.log(f"Imported {p.name}: matched {matched} enabled ports across {total} ACPI ports.")
            return {"mode": "matched_acpi", "matched": matched, "total": total, "path": str(p), "xhub": self.get_xhub_state()}

        # Case 3: Standalone import (no ACPI loaded yet)
        loaded = xhub.normalize_imported_data(doc)["controllers"]
        xhub.correlate_controllers(loaded, hardware_report=self.hardware_report)
        self.set_xhub_controllers(loaded)
        self.xhub_acpi_label = f"{p.name} (imported)"
        self.log(f"Imported {p.name}: loaded {len(loaded)} controller(s).")
        return {"mode": "standalone_import", "controllers": len(loaded), "path": str(p), "xhub": self.get_xhub_state()}

    def update_xhub_port(self, ctrl_index: int, port_index: int, updates: Dict[str, Any]) -> Dict[str, Any]:
        ctrls = self.xhub_controllers
        if not (0 <= ctrl_index < len(ctrls)):
            raise xhub.UserError("Invalid controller index.")
        ports = ctrls[ctrl_index]["ports"]
        if not (0 <= port_index < len(ports)):
            raise xhub.UserError("Invalid port index.")
        port = ports[port_index]

        if "keep" in updates:
            port["keep"] = bool(updates["keep"])
        if "type" in updates:
            tv = xhub.parse_type(updates["type"])
            port["type"] = xhub.TYPE_NAMES.get(tv, tv)
        if "label" in updates:
            port["label"] = xhub.sanitize_comment(updates["label"])
            port["label_auto"] = False
        if "adr" in updates and updates["adr"] is not None:
            raw_adr = str(updates["adr"]).strip()
            if raw_adr:
                port["adr"] = xhub.hx(xhub.to_int(raw_adr))
        return self.get_xhub_state()

    def infer_xhub_adrs(self, ctrl_index: int) -> Dict[str, Any]:
        ctrls = self.xhub_controllers
        if not (0 <= ctrl_index < len(ctrls)):
            raise xhub.UserError("Invalid controller index.")
        filled = xhub.infer_adrs(ctrls[ctrl_index]["ports"])
        self.log(f"Inferred _ADR for {len(filled)} port(s): {', '.join(filled) if filled else 'none'}")
        return {"filled": filled, "xhub": self.get_xhub_state()}

    def preview_xhub_dsl(self) -> Dict[str, Any]:
        dsl_text, prepared, errors, warnings = xhub.generate_xhub_dsl_text(
            self.xhub_controllers,
            oem_id="OCLT",
            table_id="XHUB",
            emit_disabled=self.xhub_emit_disabled,
            darwin=self.xhub_darwin_check,
        )
        return {
            "dsl": dsl_text or "",
            "errors": errors,
            "warnings": warnings,
            "controllers": len(prepared),
            "renames": [c["rename"] for c in prepared if c.get("rename")],
        }

    def save_xhub_ports_json(self, out_path: Optional[str] = None) -> str:
        target = Path(out_path) if out_path else (self.saved_dir / "ports.json")
        xhub.write_ports_json(target, self.xhub_controllers)
        self.log(f"Saved ports.json -> {target} (aman tidak terhapus saat Build EFI)")
        return str(target)

    def scan_xhub_live_usb(self, live_os: bool = True) -> Dict[str, Any]:
        scan = xhub.scan_live_usb_devices(
            hardware_report=self.hardware_report,
            live_os=live_os,
        )
        applied = {"controllers_matched": 0, "ports_applied": 0, "bt_ports": []}
        if self.xhub_all_controllers:
            xhub.correlate_controllers(self.xhub_all_controllers, hardware_report=self.hardware_report)
            applied = xhub.apply_live_usb_to_controllers(self.xhub_all_controllers, scan)
            self.set_xhub_controllers(self.xhub_all_controllers)
        scan["applied"] = applied
        self.xhub_live_usb_scan = scan
        self.log(
            f"XHUB Active USB scan: {len(scan.get('controllers') or [])} controller(s), "
            f"{len(scan.get('devices') or [])} USB device(s) detected; "
            f"auto-applied to {applied.get('ports_applied', 0)} controller port(s)."
        )
        return self.get_xhub_state()

    def generate_and_install_xhub_standalone(
        self,
        efi_dir: Optional[str] = None,
        merge_into_single_ssdt: bool = True,
    ) -> Dict[str, Any]:
        dsl_text, prepared, errors, warnings = xhub.generate_xhub_dsl_text(
            self.xhub_controllers,
            oem_id=self.unified_oem_id,
            table_id="XHUB",
            emit_disabled=self.xhub_emit_disabled,
            darwin=self.xhub_darwin_check,
        )
        if errors or not dsl_text:
            raise xhub.UserError("\n".join(errors or ["Could not generate SSDT-XHUB."]))

        self.result_dir.mkdir(parents=True, exist_ok=True)
        dsl_path = self.result_dir / "SSDT-XHUB.dsl"
        dsl_path.write_text(dsl_text, encoding="utf-8")
        self.log(f"Generated {dsl_path}")

        aml_path, comp_log = xhub.compile_dsl(dsl_path, self.iasl)
        if not aml_path:
            raise xhub.UserError(f"iasl compilation failed:\n{comp_log}")
        self.log(f"Compiled {aml_path}")

        install_info = None
        if efi_dir:
            tgt = xhub.check_path(efi_dir)
            if not tgt or not tgt.is_dir():
                raise xhub.UserError(f"EFI directory does not exist: {efi_dir}")
            renames = [c["rename"] for c in prepared if c.get("rename")]
            install_info = xhub.install_to_efi(
                dsl_path if merge_into_single_ssdt else aml_path,
                tgt,
                renames=renames,
                clean_usb_kexts=self.clean_usb_kexts_with_xhub,
                merge_into_single_ssdt=merge_into_single_ssdt,
                unified_name=self.unified_ssdt_name,
                iasl=self.iasl,
            )
            self.log(f"Installed to EFI: {install_info['installed_aml']}")

        return {
            "dsl_path": str(dsl_path),
            "aml_path": str(aml_path),
            "compiler_log": comp_log,
            "warnings": warnings,
            "install": install_info,
        }

    # ------------------------------------------------------------------
    # PCI Cosmetic SSDT (Ported from PCIDevice.swift, Zero-Conflict ACPI)
    # ------------------------------------------------------------------

    def _get_loaded_acpi_sources(self) -> List[Tuple[str, str]]:
        """Return loaded OEM ACPI DSL sources for _DSM/_OFF conflict detection."""
        sources: List[Tuple[str, str]] = list(self._loaded_acpi_dsl_cache)
        if not sources and getattr(self.ac, "acpi", None) and getattr(self.ac.acpi, "acpi_tables", None):
            for name, tbl in self.ac.acpi.acpi_tables.items():
                raw = tbl.get("table") if isinstance(tbl, dict) else None
                if isinstance(raw, str) and raw.strip():
                    sources.append((str(name), raw))
        return sources

    def _merge_pci_devices(
        self,
        primary: List[pci_cosmetic.PCICosmeticDevice],
        secondary: List[pci_cosmetic.PCICosmeticDevice],
        skip_secondary_bridges: bool = True,
    ) -> List[pci_cosmetic.PCICosmeticDevice]:
        """Merge Report.json endpoints + Windows PnP chipset endpoints without losing either or adding redundant bridges."""
        merged: List[pci_cosmetic.PCICosmeticDevice] = []
        seen: set = set()
        for dev in primary:
            norm = pci_cosmetic.normalize_acpi_path_for_asl(dev.acpi_path)
            if norm and norm not in seen:
                seen.add(norm)
                merged.append(dev)
        for dev in secondary:
            norm = pci_cosmetic.normalize_acpi_path_for_asl(dev.acpi_path)
            if not norm or norm in seen:
                continue
            if skip_secondary_bridges:
                base_cls = (dev.class_code >> 16) & 0xFF
                sub_cls = (dev.class_code >> 8) & 0xFF
                # Skip Host/ISA/PCI-to-PCI bridges (0x0600, 0x0601, 0x0604) — macOS System Info displays real endpoints
                if base_cls == 0x06 and sub_cls in (0x00, 0x01, 0x04):
                    continue
            seen.add(norm)
            merged.append(dev)
        return merged

    def refresh_pci_cosmetic_from_report(self, only_unsupported: Optional[bool] = None) -> Dict[str, Any]:
        if only_unsupported is not None:
            self.pci_cosmetic_only_unsupported = bool(only_unsupported)
        report_devs = pci_cosmetic.extract_from_hardware_report(
            self.org_hardware_report or self.hardware_report,
            customized_hardware=self.customized_hardware,
            disabled_devices=self.disabled_devices,
            only_unsupported=self.pci_cosmetic_only_unsupported,
        )
        win_devs: List[pci_cosmetic.PCICosmeticDevice] = []
        if os.name == "nt" and self._is_local_sysreport():
            try:
                supported_acpi: set = set()
                if isinstance(self.customized_hardware, dict):
                    for cat in ("GPU", "Network", "Sound", "Storage Controllers", "SD Controller", "Biometric", "USB Controllers"):
                        for _, props in (self.customized_hardware.get(cat) or {}).items():
                            if isinstance(props, dict) and props.get("ACPI Path"):
                                supported_acpi.add(props["ACPI Path"])
                win_devs = pci_cosmetic.scan_windows_pci_devices(
                    supported_acpi_paths=supported_acpi or None,
                    only_unsupported=self.pci_cosmetic_only_unsupported,
                )
            except Exception as exc:
                self.log(f"PCI Cosmetic Windows merge warning: {exc}")

        devs = self._merge_pci_devices(report_devs, win_devs, skip_secondary_bridges=True)
        pci_cosmetic.apply_conflict_checks(devs, acpi_sources=self._get_loaded_acpi_sources())
        self._auto_fill_pci_audio_layout(devs)
        self.pci_cosmetic_devices = devs
        active_cnt = sum(1 for d in devs if d.enabled and d.can_enable)
        self.log(f"PCI Cosmetic (Report + Windows merged): {len(devs)} endpoint(s), {active_cnt} ready for Full SSDT.")
        return self.get_pci_cosmetic_state()

    def _auto_fill_pci_audio_layout(self, devs: List[pci_cosmetic.PCICosmeticDevice]) -> None:
        """Auto-fill SSDT layout-id on onboard HDA audio device (HDEF/HDAS) when a known codec is detected."""
        codecs = self.get_detected_audio_codecs()
        if not codecs:
            return
        matches = applealc_studio.lookup_codec_layouts(codecs[0]["query"])
        if not matches or not matches[0].get("layouts"):
            return
        first_layout = matches[0]["layouts"][0]
        if not isinstance(first_layout, int) or first_layout <= 0:
            return
        for d in devs:
            if d.layout_id is not None:
                continue
            name_l = (d.name or "").lower()
            leaf_u = d.acpi_path.rpartition(".")[2].upper().rstrip("_")
            is_hdmi = any(k in name_l for k in ("hdmi", "displayport", "navi", "radeon", "nvidia"))
            is_hda = (not is_hdmi) and (
                leaf_u in ("HDEF", "HDAS", "AZAL")
                or d.target_device_name in ("HDEF",)
                or (d.class_code >> 8) == 0x0403
            )
            if is_hda:
                d.layout_id = first_layout
                break

    def load_pci_cosmetic_from_dsdt(
        self,
        path: Optional[str] = None,
        paths: Optional[List[str]] = None,
        only_unsupported: Optional[bool] = None,
    ) -> Dict[str, Any]:
        if only_unsupported is not None:
            self.pci_cosmetic_only_unsupported = bool(only_unsupported)

        load_list: List[str] = []
        if paths:
            load_list.extend(str(p).strip() for p in paths if str(p).strip())
        elif path and str(path).strip():
            load_list.append(str(path).strip())

        if load_list:
            self.load_xhub_acpi(load_list, allow_no_usb=True)
            return self.get_pci_cosmetic_state()

        sources = self._get_loaded_acpi_sources()
        if not sources:
            raise xhub.UserError("Belum ada file DSDT/SSDT (.aml / .dsl) yang dimuat. Pilih file terlebih dahulu.")

        if self.org_hardware_report or self.hardware_report:
            return self.refresh_pci_cosmetic_from_report(only_unsupported=self.pci_cosmetic_only_unsupported)

        dsdt_devs = pci_cosmetic.extract_from_acpi_sources(sources)
        pci_cosmetic.apply_conflict_checks(dsdt_devs, acpi_sources=sources)
        self.pci_cosmetic_devices = dsdt_devs
        active_cnt = sum(1 for d in dsdt_devs if d.enabled and d.can_enable)
        self.log(f"PCI Cosmetic (from DSDT): {len(dsdt_devs)} endpoint(s), {active_cnt} ready for Full SSDT.")
        return self.get_pci_cosmetic_state()

    def scan_macos_pci_cosmetic(self, only_unsupported: Optional[bool] = None) -> Dict[str, Any]:
        if sys.platform != "darwin":
            raise xhub.UserError("Live Mac PCI scan is only available on macOS.")
        if only_unsupported is not None:
            self.pci_cosmetic_only_unsupported = bool(only_unsupported)

        mac_report = macos_scanner.scan_macos_hardware_report(output_path=None)
        mac_devs = pci_cosmetic.extract_from_hardware_report(
            mac_report,
            customized_hardware=self.customized_hardware,
            disabled_devices=self.disabled_devices,
            only_unsupported=self.pci_cosmetic_only_unsupported,
        )
        report_devs: List[pci_cosmetic.PCICosmeticDevice] = []
        if self.org_hardware_report or self.hardware_report:
            report_devs = pci_cosmetic.extract_from_hardware_report(
                self.org_hardware_report or self.hardware_report,
                customized_hardware=self.customized_hardware,
                disabled_devices=self.disabled_devices,
                only_unsupported=self.pci_cosmetic_only_unsupported,
            )
        devs = self._merge_pci_devices(mac_devs, report_devs, skip_secondary_bridges=True)
        pci_cosmetic.apply_conflict_checks(devs, acpi_sources=self._get_loaded_acpi_sources())
        self.pci_cosmetic_devices = devs
        active_cnt = sum(1 for d in devs if d.enabled and d.can_enable)
        self.log(f"PCI Cosmetic (Live macOS scan): {len(devs)} endpoint(s), {active_cnt} ready for Full SSDT.")
        return self.get_pci_cosmetic_state()

    def scan_live_pci_cosmetic(self, only_unsupported: Optional[bool] = None) -> Dict[str, Any]:
        if os.name == "nt":
            return self.scan_windows_pci_cosmetic(only_unsupported=only_unsupported)
        if sys.platform == "darwin":
            return self.scan_macos_pci_cosmetic(only_unsupported=only_unsupported)
        raise xhub.UserError("Live PCI scan is supported on Windows and macOS.")

    def scan_windows_pci_cosmetic(self, only_unsupported: Optional[bool] = None) -> Dict[str, Any]:
        if os.name != "nt":
            raise xhub.UserError("Live Windows PCI scan is only available on Windows.")
        if only_unsupported is not None:
            self.pci_cosmetic_only_unsupported = bool(only_unsupported)

        report_devs: List[pci_cosmetic.PCICosmeticDevice] = []
        if self.org_hardware_report or self.hardware_report:
            report_devs = pci_cosmetic.extract_from_hardware_report(
                self.org_hardware_report or self.hardware_report,
                customized_hardware=self.customized_hardware,
                disabled_devices=self.disabled_devices,
                only_unsupported=self.pci_cosmetic_only_unsupported,
            )

        supported_acpi: set = set()
        if isinstance(self.customized_hardware, dict):
            for cat in ("GPU", "Network", "Sound", "Storage Controllers", "SD Controller", "Biometric", "USB Controllers"):
                for _, props in (self.customized_hardware.get(cat) or {}).items():
                    if isinstance(props, dict) and props.get("ACPI Path"):
                        supported_acpi.add(props["ACPI Path"])

        win_devs = pci_cosmetic.scan_windows_pci_devices(
            supported_acpi_paths=supported_acpi or None,
            only_unsupported=self.pci_cosmetic_only_unsupported,
        )
        devs = self._merge_pci_devices(report_devs, win_devs, skip_secondary_bridges=True)
        pci_cosmetic.apply_conflict_checks(devs, acpi_sources=self._get_loaded_acpi_sources())
        self.pci_cosmetic_devices = devs
        active_cnt = sum(1 for d in devs if d.enabled and d.can_enable)
        self.log(f"PCI Cosmetic (Windows + Report merged): {len(devs)} endpoint(s), {active_cnt} ready for Full SSDT.")
        return self.get_pci_cosmetic_state()

    def update_pci_cosmetic_device(self, index: int, updates: Dict[str, Any]) -> Dict[str, Any]:
        if not (0 <= index < len(self.pci_cosmetic_devices)):
            raise xhub.UserError("Invalid PCI cosmetic device index.")
        dev = self.pci_cosmetic_devices[index]
        if "enabled" in updates:
            dev.enabled = bool(updates["enabled"]) if dev.can_enable else False
        if "name" in updates and str(updates["name"]).strip():
            dev.name = str(updates["name"]).strip()
        if "device_type" in updates and str(updates["device_type"]).strip():
            dev.device_type = str(updates["device_type"]).strip()
        if "slot_name" in updates and str(updates["slot_name"]).strip():
            dev.slot_name = str(updates["slot_name"]).strip()
        if "layout_id" in updates:
            raw_lid = str(updates["layout_id"] if updates["layout_id"] is not None else "").strip()
            dev.layout_id = int(raw_lid) if raw_lid.isdigit() and int(raw_lid) > 0 else None
        if "spoof_device_id" in updates:
            dev.spoof_device_id = str(updates["spoof_device_id"] or "").strip().upper()
        return self.get_pci_cosmetic_state()

    def enable_all_pci_cosmetic(self, enabled: bool = True) -> Dict[str, Any]:
        """Enable (or disable) ALL usable PCI cosmetic devices in 100% Full-SSDT mode."""
        for dev in self.pci_cosmetic_devices:
            if dev.can_enable:
                dev.enabled = bool(enabled)
        st = self.get_pci_cosmetic_state()
        self.log(
            f"PCI Cosmetic (Full SSDT): {'enabled' if enabled else 'disabled'} all devices "
            f"({st['ssdt_count']} direct _DSM + {st['rename_count']} _DSM->XDSM)."
        )
        return st

    def preview_pci_cosmetic_dsl(self) -> Dict[str, Any]:
        dsl_text, included, warnings = pci_cosmetic.generate_pci_cosmetic_dsl(
            self.pci_cosmetic_devices,
            oem_id=self.unified_oem_id,
            table_id="PCICOSM",
            darwin_check=self.xhub_darwin_check,
            brand_prefix=self.pci_cosmetic_brand_prefix,
            apple_nvme_label=self.pci_cosmetic_apple_nvme,
        )
        return {
            "dsl": dsl_text or "",
            "included_count": len(included),
            "warnings": warnings,
        }

    def generate_pci_cosmetic_standalone(self, output_dir: Optional[str] = None) -> Dict[str, Any]:
        dsl_text, included, warnings = pci_cosmetic.generate_pci_cosmetic_dsl(
            self.pci_cosmetic_devices,
            oem_id=self.unified_oem_id,
            table_id="PCICOSM",
            darwin_check=self.xhub_darwin_check,
            brand_prefix=self.pci_cosmetic_brand_prefix,
            apple_nvme_label=self.pci_cosmetic_apple_nvme,
        )
        if not dsl_text:
            raise xhub.UserError("No enabled conflict-free PCI cosmetic devices to emit.")

        out_dir = Path(output_dir) if output_dir else (self.result_dir / "PCI_Cosmetic")
        out_dir.mkdir(parents=True, exist_ok=True)
        dsl_path = out_dir / "SSDT-PCICOSM.dsl"
        dsl_path.write_text(dsl_text, encoding="utf-8")
        self.log(f"Generated standalone {dsl_path} ({len(included)} device(s))")

        aml_path, comp_log = xhub.compile_dsl(dsl_path, self.iasl)
        if not aml_path:
            raise xhub.UserError(f"iasl compilation failed for SSDT-PCICOSM:\n{comp_log}")
        self.log(f"Compiled standalone {aml_path}")
        return {
            "dsl_path": str(dsl_path),
            "aml_path": str(aml_path),
            "included_count": len(included),
            "warnings": warnings,
            "compiler_log": comp_log,
        }

    def get_pci_cosmetic_state(self) -> Dict[str, Any]:
        ssdt_cnt = sum(1 for d in self.pci_cosmetic_devices if d.enabled and d.injection_mode in ("acpi_dsm", "acpi_new"))
        child_cnt = sum(1 for d in self.pci_cosmetic_devices if d.enabled and d.injection_mode == "acpi_child")
        replace_cnt = sum(1 for d in self.pci_cosmetic_devices if d.enabled and d.injection_mode == "acpi_replace")
        blocked_cnt = sum(1 for d in self.pci_cosmetic_devices if not d.can_enable)
        return {
            "include_in_build": self.pci_cosmetic_include_in_build,
            "separate_ssdt": self.pci_cosmetic_separate_ssdt,
            "only_unsupported": self.pci_cosmetic_only_unsupported,
            "brand_prefix": self.pci_cosmetic_brand_prefix,
            "apple_nvme": self.pci_cosmetic_apple_nvme,
            "total_count": len(self.pci_cosmetic_devices),
            "enabled_count": ssdt_cnt + child_cnt + replace_cnt,
            "ssdt_count": ssdt_cnt,
            "child_count": child_cnt,
            "replace_count": replace_cnt,
            "rename_count": child_cnt + replace_cnt,
            "conflict_count": blocked_cnt,
            "devices": [d.to_dict() for d in self.pci_cosmetic_devices],
        }

    # ------------------------------------------------------------------
    # Standalone Unified ACPI Merger (Merge ANY folder/files into 1 SSDT)
    # ------------------------------------------------------------------

    def merge_acpi_files_standalone(
        self,
        input_paths: List[str],
        output_dir: Optional[str] = None,
        output_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        resolved = [p for p in (xhub.check_path(r) for r in input_paths) if p]
        if not resolved:
            raise xhub.UserError("No valid .dsl/.aml files or folders provided.")

        out_dir = Path(output_dir) if output_dir else (self.result_dir / "Merged_ACPI")
        iasl_bin = self.iasl.get()
        res = merge_files_in_directory(
            input_paths=resolved,
            output_dir=out_dir,
            iasl_path=iasl_bin,
            output_name=output_name or self.unified_ssdt_name,
            oem_id=self.unified_oem_id,
            table_id=self.unified_table_id,
        )
        self.log(
            f"Merged {len(res.merged_sources)} ACPI file(s) -> {res.aml_path or res.dsl_path}"
        )
        return {
            "success": res.success,
            "dsl_path": str(res.dsl_path),
            "aml_path": str(res.aml_path) if res.aml_path else None,
            "merged_sources": res.merged_sources,
            "external_count": res.external_count,
            "deduped_symbols": res.deduped_symbols,
            "warnings": res.warnings,
            "compiler_output": res.compiler_output,
        }

    # ------------------------------------------------------------------
    # Fn Brightness Keys Manual SSDT Studio
    # ------------------------------------------------------------------

    def scan_brightness_from_dsdt(self) -> Dict[str, Any]:
        """Scan loaded DSDT/SSDTs for EC, PS2K, IGPU, _Qxx & BRT6 brightness candidates."""
        sources = self._get_loaded_acpi_sources()
        info = brightness_keys.scan_dsdt_brightness_paths(sources)
        self.bkey_scan_info = info
        if sources:
            self.bkey_config.ec_path = info["suggested_ec"]
            self.bkey_config.ps2k_path = info["suggested_ps2k"]
            self.bkey_config.igpu_path = info["suggested_igpu"]
            self.bkey_config.mode = info["suggested_mode"]
            self.bkey_config.down_method = info["suggested_down"]
            self.bkey_config.up_method = info["suggested_up"]
            self.log(
                f"Fn Brightness DSDT Scan: EC={info['suggested_ec']}, PS2K={info['suggested_ps2k']}, "
                f"kandidat={len(info['candidates'])}, saran={info['suggested_down']}/{info['suggested_up']}"
            )
        return self.get_brightness_state()

    def update_brightness_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        c = self.bkey_config
        if "enabled" in updates:
            c.enabled = bool(updates["enabled"])
        if updates.get("mode") in ("ec_qxx", "dell_brt6", "ps2_map"):
            c.mode = updates["mode"]
        for fld in (
            "ec_path",
            "ps2k_path",
            "igpu_path",
            "down_method",
            "up_method",
            "notify_scheme",
            "down_scancode",
            "up_scancode",
            "adb_scheme",
            "darwin_check",
        ):
            if fld in updates and updates[fld] is not None:
                setattr(c, fld, str(updates[fld]).strip())
        return self.get_brightness_state()

    def capture_brightness_key_live(self, timeout_sec: float = 8.0) -> Dict[str, Any]:
        return brightness_keys.capture_live_key_windows(timeout_sec=timeout_sec)

    def preview_brightness_ssdt(self) -> Dict[str, Any]:
        dsl, renames = brightness_keys.generate_brightness_dsl(
            self.bkey_config,
            oem_id=self.unified_oem_id,
            table_id="BKEY",
        )
        return {
            "dsl": dsl,
            "renames": [
                {
                    "Comment": p["Comment"],
                    "Base": p["Base"],
                    "FindHex": p["Find"].hex().upper(),
                    "ReplaceHex": p["Replace"].hex().upper(),
                    "FindText": p["Find"].decode("ascii", errors="replace"),
                    "ReplaceText": p["Replace"].decode("ascii", errors="replace"),
                    "Count": p["Count"],
                    "TableSignature": p["TableSignature"].decode("ascii", errors="replace"),
                }
                for p in renames
            ],
        }

    def export_brightness_standalone(self, output_dir: Optional[str] = None) -> Dict[str, Any]:
        dsl, renames = brightness_keys.generate_brightness_dsl(
            self.bkey_config,
            oem_id=self.unified_oem_id,
            table_id="BKEY",
        )
        out_dir = Path(output_dir) if output_dir else (self.result_dir / "Brightness_Keys")
        out_dir.mkdir(parents=True, exist_ok=True)
        dsl_path = out_dir / "SSDT-BKEY.dsl"
        dsl_path.write_text(dsl, encoding="utf-8")
        aml_path, comp_log = xhub.compile_dsl(dsl_path, self.iasl)
        if not aml_path:
            raise xhub.UserError(f"iasl compilation failed for SSDT-BKEY:\n{comp_log}")
        plist_path = out_dir / "ACPI_Patch_Renames.plist"
        with plist_path.open("wb") as f:
            plistlib.dump({"ACPI": {"Patch": renames}}, f, sort_keys=True)
        self.log(f"Exported Fn Brightness SSDT -> {aml_path} ({len(renames)} rename patch)")
        return {
            "dsl_path": str(dsl_path),
            "aml_path": str(aml_path),
            "plist_path": str(plist_path),
            "renames_count": len(renames),
            "compiler_log": comp_log,
        }

    def export_acpidebug_helper(self, methods: Optional[List[str]] = None, output_dir: Optional[str] = None) -> Dict[str, Any]:
        qxx_list = methods or [x["method"] for x in (self.bkey_scan_info.get("all_ec_qxx") or [])[:20]]
        if not qxx_list:
            qxx_list = ["_Q0E", "_Q0F", "_Q10", "_Q11", "_Q12", "_Q14", "_Q15", "_Q1C", "_Q1D", "_Q66"]
        dsl, renames = brightness_keys.generate_acpidebug_helper_dsl(self.bkey_config.ec_path, qxx_list)
        out_dir = Path(output_dir) if output_dir else (self.result_dir / "Brightness_Keys")
        out_dir.mkdir(parents=True, exist_ok=True)
        dsl_path = out_dir / "SSDT-EC-DBG.dsl"
        dsl_path.write_text(dsl, encoding="utf-8")
        aml_path, comp_log = xhub.compile_dsl(dsl_path, self.iasl)
        if not aml_path:
            raise xhub.UserError(f"iasl compilation failed for SSDT-EC-DBG:\n{comp_log}")
        plist_path = out_dir / "ACPI_Patch_Debug_Renames.plist"
        with plist_path.open("wb") as f:
            plistlib.dump({"ACPI": {"Patch": renames}}, f, sort_keys=True)
        self.log(f"Exported ACPIDebug tracer SSDT -> {aml_path} ({len(qxx_list)} _Qxx)")
        return {
            "dsl_path": str(dsl_path),
            "aml_path": str(aml_path),
            "plist_path": str(plist_path),
            "dsl": dsl,
            "methods_count": len(qxx_list),
        }

    def get_brightness_state(self) -> Dict[str, Any]:
        return {
            "config": self.bkey_config.to_dict(),
            "scan": self.bkey_scan_info,
        }

    # ------------------------------------------------------------------
    # Unified OpenCore EFI Build (OpCore-Simplify + XHUB + SINGLE SSDT!)
    # ------------------------------------------------------------------

    def check_bios_requirements(self) -> List[str]:
        if not self.org_hardware_report or not self.customized_hardware:
            return []
        reqs = []
        org_fw = self.org_hardware_report.get("BIOS", {}).get("Firmware Type", "Unknown")
        fw = self.customized_hardware.get("BIOS", {}).get("Firmware Type", "Unknown")
        if org_fw == "Legacy" and fw == "UEFI":
            reqs.append("Enable UEFI mode (disable Legacy/CSM)")
        if self.customized_hardware.get("BIOS", {}).get("Secure Boot", "Unknown") != "Disabled":
            reqs.append("Disable Secure Boot")
        if (
            self.customized_hardware.get("Motherboard", {}).get("Platform") == "Desktop"
            and self.customized_hardware.get("Motherboard", {}).get("Chipset") in chipset_data.IntelChipsets[112:]
        ):
            rebar = any(
                g.get("Resizable BAR", "Disabled") == "Enabled"
                for g in self.customized_hardware.get("GPU", {}).values()
            )
            if not rebar:
                reqs.append("Enable Above 4G Decoding")
                reqs.append("Disable Resizable BAR / Smart Access Memory")
        return reqs

    def _build_dsdt_fallback_hardware(self) -> Dict[str, Any]:
        """Synthesize a ConfigProdigy/ACPIGuru-compatible hardware dict for DSDT-only EFI builds."""
        da = self.dsdt_analysis or {}
        sig = da.get("signals") or {}
        hw_sum = self.dsdt_hardware_summary or da.get("hardware_summary") or {}
        is_amd = bool(sig.get("amd_platform"))
        is_lap = self.effective_platform() == "Laptop"
        raw_cores = str((hw_sum.get("CPU") or {}).get("Core Count", "4"))
        m_num = re.search(r"(\d+)", raw_cores)
        threads = int(m_num.group(1)) if m_num else 8
        phys_cores = max(2, min(16, threads // 2 if threads >= 8 else threads))
        codename = (
            ("Raven Ridge" if is_lap else "Vermeer")
            if is_amd
            else ("Alder Lake-S" if sig.get("intel_hybrid") else ("Comet Lake-H" if is_lap else "Comet Lake-S"))
        )
        chipset = (
            ("AMD Mobile" if is_lap else "B550")
            if is_amd
            else ("Z690" if sig.get("intel_hybrid") else ("HM470" if is_lap else "Z490"))
        )
        return {
            "Motherboard": {
                "Name": (hw_sum.get("Motherboard") or {}).get("Name") or "ACPI System Board",
                "Chipset": chipset,
                "Platform": "Laptop" if is_lap else "Desktop",
            },
            "BIOS": {
                "Version": "DSDT",
                "Release Date": "DSDT",
                "System Type": "x64-based",
                "Firmware Type": "UEFI",
                "Secure Boot": "Disabled",
            },
            "CPU": {
                "Manufacturer": "AMD" if is_amd else "Intel",
                "Processor Name": (hw_sum.get("CPU") or {}).get("Processor Name")
                or ("AMD Processor" if is_amd else "Intel Processor"),
                "Codename": codename,
                "Core Count": str(phys_cores),
                "CPU Count": "01",
                "SIMD Features": "SSE, SSE2, SSE3, SSSE3, SSE4.1, SSE4.2, AVX, AVX2",
            },
            "GPU": {},
            "Network": {},
            "Sound": {},
            "USB Controllers": {},
            "Input": {},
            "Storage Controllers": {},
            "System Devices": {},
        }

    def build_unified_efi(self, progress_cb: Optional[Callable[[str, int], None]] = None) -> Dict[str, Any]:
        """
        Full unified build pipeline:
        1. Downloads OpenCorePkg & required kexts via OpCore-Simplify
        2. Captures EVERY OpCore-Simplify SSDT as DSL source (no scattered .aml files!)
        3. Generates XHUB SSDT (if configured & enabled) + controller rename patches
        4. Merges ALL SSDTs into ONE SINGLE unified SSDT (SSDT-UNIFIED.aml)
        5. Cleans conflicting USB kexts when XHUB is active (100% kext-less USB mapping!)
        6. Generates config.plist & cleans unused drivers/resources/tools
        """
        if not self.customized_hardware and self.dsdt_analysis:
            self.customized_hardware = self._build_dsdt_fallback_hardware()
            self.log("DSDT-only build mode: synthesized hardware profile from loaded DSDT/SSDT.")
        if not self.customized_hardware or not self.macos_version or not self.smbios_model:
            raise xhub.UserError("Please load a Hardware Report or DSDT (.aml/.dsl) before building.")

        def emit(step: str, pct: int):
            self.build_status["step"] = step
            self.build_status["progress"] = pct
            self.log(f"[{pct}%] {step}")
            if progress_cb:
                progress_cb(step, pct)

        self.build_status.update({"running": True, "error": None, "last_result": None})
        try:
            # Step 1: Check if XHUB is ready & disable conflicting USB kexts BEFORE downloading
            xhub_dsl_text: Optional[str] = None
            xhub_renames: List[Tuple[str, str]] = []
            xhub_active_in_build = False

            if self.xhub_include_in_build and self.xhub_controllers:
                dsl_text, prepared, x_errs, _ = xhub.generate_xhub_dsl_text(
                    self.xhub_controllers,
                    oem_id=self.unified_oem_id,
                    table_id="XHUB",
                    emit_disabled=self.xhub_emit_disabled,
                    darwin=self.xhub_darwin_check,
                )
                if dsl_text and not x_errs:
                    xhub_dsl_text = dsl_text
                    xhub_renames = [c["rename"] for c in prepared if c.get("rename")]
                    xhub_active_in_build = True
                    self.log(f"XHUB USB Mapping ready ({len(prepared)} controller(s)) — will merge into single SSDT.")
                elif x_errs:
                    raise xhub.UserError("XHUB USB Mapping validation error:\n" + "\n".join(x_errs))

            if xhub_active_in_build and self.clean_usb_kexts_with_xhub:
                for idx, k in enumerate(self.k.kexts):
                    if f"{k.name.lower()}.kext" in xhub.CONFLICTING_USB_KEXTS and k.checked:
                        self.k.uncheck_kext(idx)
                        self.log(f"Auto-disabled conflicting USB kext: {k.name} (replaced by kext-less XHUB)")

            # Enforce smart kext rules (auto BlueToolFixup for BT on macOS 12+, clean conflicting USB kexts)
            self.enforce_smart_kext_rules()

            # Step 2: Gather OpenCorePkg & Kexts
            emit("Downloading OpenCorePkg and required Kexts...", 15)
            with self._headless_io():
                self.o.gather_bootloader_kexts(self.k.kexts, self.macos_version)

            manual_kexts = list(getattr(self.o, "manual_download_kexts", []) or [])
            for mk in manual_kexts:
                self.log(
                    f"WARNING [Download Manual Wajib]: {mk['name']} ({mk['bundle_name']}) tidak dapat diunduh otomatis "
                    f"({mk['reason']}). Download manual di: {mk['manual_url']} -> letakkan di {mk['efi_path']}"
                )

            # Step 3: Copy EFI Base
            emit("Preparing EFI base directory...", 35)
            self.u.create_folder(str(self.result_dir), remove_content=True)
            source_efi_dir = os.path.join(self.k.ock_files_dir, "OpenCorePkg")
            if not os.path.exists(source_efi_dir):
                raise xhub.UserError(f"OpenCorePkg base not found at {source_efi_dir}")
            shutil.copytree(source_efi_dir, str(self.result_dir), dirs_exist_ok=True)

            config_file = self.result_dir / "EFI" / "OC" / "config.plist"
            config_data = self.u.read_file(str(config_file))
            if not config_data:
                raise xhub.UserError(f"config.plist missing at {config_file}")

            # Step 4: Collect ALL OpCore-Simplify ACPI SSDTs (intercept write_ssdt!)
            emit("Generating & capturing OpCore ACPI patches...", 50)
            config_data["ACPI"]["Add"] = []
            config_data["ACPI"]["Delete"] = []
            config_data["ACPI"]["Patch"] = []

            captured_ssdts: List[Tuple[str, str]] = []
            orig_write_ssdt = self.ac.write_ssdt

            def _capture_write_ssdt(ssdt_name, ssdt_content, compile=True):
                captured_ssdts.append((f"{ssdt_name}.dsl", ssdt_content))
                return True

            self.ac.write_ssdt = _capture_write_ssdt
            try:
                if self.ac.dsdt:
                    self.ac.hardware_report = self.customized_hardware
                    self.ac.disabled_devices = self.disabled_devices
                    self.ac.acpi_directory = str(self.result_dir / "EFI" / "OC" / "ACPI")
                    self.ac.smbios_model = self.smbios_model
                    self.ac.lpc_bus_device = self.ac.get_lpc_name()

                    with self._headless_io():
                        for patch in self.ac.patches:
                            if patch.checked:
                                if patch.name == "BATP":
                                    patch.checked = getattr(self.ac, patch.function_name)()
                                    ec_idx = kext_maestro.kext_data.kext_index_by_name.get("ECEnabler")
                                    if ec_idx is not None:
                                        self.k.kexts[ec_idx].checked = patch.checked
                                    continue
                                acpi_load = getattr(self.ac, patch.function_name)()
                                if not isinstance(acpi_load, dict):
                                    continue
                                config_data["ACPI"]["Delete"].extend(acpi_load.get("Delete", []))
                                config_data["ACPI"]["Patch"].extend(acpi_load.get("Patch", []))
            finally:
                self.ac.write_ssdt = orig_write_ssdt

            # Append XHUB SSDT to the SAME single unified SSDT!
            if xhub_dsl_text:
                captured_ssdts.append(("SSDT-XHUB.dsl", xhub_dsl_text))

            # Append Manual Fn Brightness SSDT if enabled
            bkey_renames: List[Dict[str, Any]] = []
            if self.bkey_config.enabled:
                bkey_dsl, bkey_renames = brightness_keys.generate_brightness_dsl(
                    self.bkey_config,
                    oem_id=self.unified_oem_id,
                    table_id="BKEY",
                )
                captured_ssdts.append(("SSDT-BKEY.dsl", bkey_dsl))
                self.log(f"Fn Brightness Manual SSDT ({self.bkey_config.mode}) included in unified SSDT.")

            # Generate PCI Cosmetic SSDT (conflict-checked against OEM ACPI + captured Tool Hackie SSDTs!)
            pci_cosmetic_dsl_text: Optional[str] = None
            pci_cosmetic_included_count = 0
            if self.pci_cosmetic_include_in_build and self.pci_cosmetic_devices:
                all_conflict_sources = self._get_loaded_acpi_sources() + list(captured_ssdts)
                pci_cosmetic.apply_conflict_checks(self.pci_cosmetic_devices, acpi_sources=all_conflict_sources)
                pci_dsl, pci_inc, pci_warns = pci_cosmetic.generate_pci_cosmetic_dsl(
                    self.pci_cosmetic_devices,
                    oem_id=self.unified_oem_id,
                    table_id="PCICOSM",
                    darwin_check=self.xhub_darwin_check,
                )
                for w in pci_warns:
                    self.log(f"PCI Cosmetic: {w}")
                if pci_dsl and pci_inc:
                    pci_cosmetic_dsl_text = pci_dsl
                    pci_cosmetic_included_count = len(pci_inc)
                    if not self.pci_cosmetic_separate_ssdt:
                        captured_ssdts.append(("SSDT-PCICOSM.dsl", pci_dsl))
                        self.log(f"PCI Cosmetic SSDT ready ({pci_cosmetic_included_count} device(s)) — merging into unified SSDT.")

            # Step 5: Merge ALL SSDTs into ONE SINGLE SSDT-UNIFIED.aml
            emit(f"Merging {len(captured_ssdts)} SSDT(s) into ONE single {self.unified_ssdt_name}.aml...", 65)
            acpi_out_dir = self.result_dir / "EFI" / "OC" / "ACPI"
            acpi_sources_dir = self.result_dir / "ACPI_Sources"
            iasl_bin = getattr(self.ac.acpi, "iasl", None) or self.iasl.get()
            merged_sources: List[str] = []
            unified_aml_name = f"{self.unified_ssdt_name}.aml"

            if captured_ssdts:
                merge_res = merge_and_compile_ssdts(
                    sources=captured_ssdts,
                    output_dir=acpi_out_dir,
                    iasl_path=iasl_bin,
                    output_name=self.unified_ssdt_name,
                    oem_id=self.unified_oem_id,
                    table_id=self.unified_table_id,
                    clean_other_amls=True,
                    archive_sources_dir=acpi_sources_dir,
                )
                if not merge_res.success or not merge_res.aml_path:
                    raise xhub.UserError(
                        f"Unified SSDT compilation failed:\n{merge_res.compiler_output}\n"
                        f"Check merged DSL at: {merge_res.dsl_path}"
                    )
                # Copy merged .dsl to ACPI_Sources for reference and keep ONLY 1 .aml inside EFI/OC/ACPI
                shutil.copy2(merge_res.dsl_path, acpi_sources_dir / merge_res.dsl_path.name)
                try:
                    merge_res.dsl_path.unlink()
                except OSError:
                    pass
                unified_aml_name = merge_res.aml_path.name
                merged_sources = merge_res.merged_sources
                config_data["ACPI"]["Add"] = [{
                    "Comment": f"Unified SSDT ({len(merged_sources)} merged: {', '.join(merged_sources)})",
                    "Enabled": True,
                    "Path": unified_aml_name,
                }]
                self.log(f"Single unified ACPI output created: EFI/OC/ACPI/{unified_aml_name} ({len(merged_sources)} merged)")

            # Optional separate SSDT-PCICOSM.aml mode (zero-conflict standalone ACPI table)
            if pci_cosmetic_dsl_text and self.pci_cosmetic_separate_ssdt:
                acpi_out_dir.mkdir(parents=True, exist_ok=True)
                acpi_sources_dir.mkdir(parents=True, exist_ok=True)
                pci_dsl_path = acpi_out_dir / "SSDT-PCICOSM.dsl"
                pci_dsl_path.write_text(pci_cosmetic_dsl_text, encoding="utf-8")
                shutil.copy2(pci_dsl_path, acpi_sources_dir / pci_dsl_path.name)
                pci_aml_path, pci_comp_log = xhub.compile_dsl(pci_dsl_path, self.iasl)
                try:
                    pci_dsl_path.unlink()
                except OSError:
                    pass
                if not pci_aml_path:
                    raise xhub.UserError(f"SSDT-PCICOSM compilation failed:\n{pci_comp_log}")
                config_data["ACPI"]["Add"].append({
                    "Comment": f"PCI Cosmetic SSDT ({pci_cosmetic_included_count} unsupported macOS PCI device(s))",
                    "Enabled": True,
                    "Path": pci_aml_path.name,
                })
                self.log(f"Separate PCI Cosmetic SSDT created: EFI/OC/ACPI/{pci_aml_path.name}")

            # Apply ACPI binary rename patches (OpCore + XHUB controller renames)
            config_data["ACPI"]["Patch"].extend(self.ac.dsdt_patches)
            config_data["ACPI"]["Patch"] = self.ac.apply_acpi_patches(config_data["ACPI"]["Patch"])
            for old_name, new_name in xhub_renames:
                want = (old_name.encode("ascii"), new_name.encode("ascii"))
                if not any((p.get("Find"), p.get("Replace")) == want for p in config_data["ACPI"]["Patch"]):
                    config_data["ACPI"]["Patch"].append({
                        "Base": "", "BaseSkip": 0, "Comment": f"{old_name} to {new_name} (XHUB)",
                        "Count": 0, "Enabled": True, "Find": want[0], "Limit": 0, "Mask": b"",
                        "OemTableId": b"", "Replace": want[1], "ReplaceMask": b"", "Skip": 0,
                        "TableLength": 0, "TableSignature": b"",
                    })

            # Step 6: Install Kexts & Snapshot
            emit("Installing Kexts and updating config.plist...", 80)
            kexts_directory = str(self.result_dir / "EFI" / "OC" / "Kexts")
            with self._headless_io():
                skipped_copy = self.k.install_kexts_to_efi(self.macos_version, kexts_directory, skip_missing=True) or []
                for sname in skipped_copy:
                    if not any(m.get("name") == sname for m in manual_kexts):
                        kidx = kext_maestro.kext_data.kext_index_by_name.get(sname)
                        kobj = self.k.kexts[kidx] if kidx is not None else None
                        if kobj is not None:
                            manual_kexts.append(
                                self.o._build_manual_download_note(
                                    kobj, sname, sname, "File kext tidak tersedia di OCK_Files"
                                )
                            )
                if self.tidy_efi_kexts:
                    packed_map = self._pack_efi_kext_plugins(Path(kexts_directory))
                    for parent_name, children in packed_map.items():
                        self.log(
                            f"Tidy EFI Kexts: packed {len(children)} plugin(s) into "
                            f"{parent_name}/Contents/PlugIns ({', '.join(children)})."
                        )
                config_data["Kernel"]["Add"] = self.k.load_kexts(
                    self.customized_hardware, self.macos_version, kexts_directory
                )

            # Step 7: Generate config.plist via ConfigProdigy
            emit("Generating final OpenCore config.plist...", 90)
            with self._headless_io():
                self.co.genarate(
                    self.customized_hardware,
                    self.disabled_devices,
                    self.smbios_model,
                    self.macos_version,
                    self.needs_oclp,
                    self.k.kexts,
                    config_data,
                )

            # Add scoped _DSM -> XDSM binary rename patches & safe DeviceProperties (e.g. GPU HDMI Audio)
            if self.pci_cosmetic_include_in_build and self.pci_cosmetic_devices:
                dp_injected = pci_cosmetic.inject_cosmetic_device_properties(config_data, self.pci_cosmetic_devices)
                if dp_injected:
                    self.log(f"Injected {len(dp_injected)} safe DeviceProperties cosmetic entry(ies): {', '.join(dp_injected)}")
                dsm_renames = pci_cosmetic.build_dsm_rename_patches(self.pci_cosmetic_devices)
                if dsm_renames:
                    existing_bases = {
                        (p.get("Base", ""), p.get("Find", b""), p.get("Replace", b""))
                        for p in config_data["ACPI"]["Patch"]
                    }
                    added_rn = 0
                    for rp in dsm_renames:
                        key = (rp["Base"], rp["Find"], rp["Replace"])
                        if key not in existing_bases:
                            config_data["ACPI"]["Patch"].append(rp)
                            existing_bases.add(key)
                            added_rn += 1
                    if added_rn:
                        self.log(f"PCI Cosmetic (Full SSDT): added {added_rn} scoped _DSM->XDSM rename patch(es) to ACPI->Patch.")

            if bkey_renames:
                existing_bases = {
                    (p.get("Base", ""), p.get("Find", b""), p.get("Replace", b""))
                    for p in config_data["ACPI"]["Patch"]
                }
                for bp in bkey_renames:
                    key = (bp["Base"], bp["Find"], bp["Replace"])
                    if key not in existing_bases:
                        config_data["ACPI"]["Patch"].append(bp)
                        existing_bases.add(key)

            # Preserve imported old SMBIOS identity (SN, MLB, UUID, ROM) if user imported one
            if self.imported_smbios:
                gen = config_data.setdefault("PlatformInfo", {}).setdefault("Generic", {})
                for key in ("SystemProductName", "SystemSerialNumber", "MLB", "SystemUUID"):
                    if self.imported_smbios.get(key):
                        gen[key] = self.imported_smbios[key]
                if self.imported_smbios.get("ROM_bytes"):
                    gen["ROM"] = self.imported_smbios["ROM_bytes"]
                self.log(
                    f"Preserved old SMBIOS in new config.plist: {self.imported_smbios['SystemProductName']} "
                    f"(SN: {self.imported_smbios['SystemSerialNumber']})"
                )

            # Enforce XhciPortLimit = False when XHUB is active
            if xhub_active_in_build:
                config_data.setdefault("Kernel", {}).setdefault("Quirks", {})["XhciPortLimit"] = False

            # Tidy EFI/OC/Kexts & config.plist -> Kernel -> Add (remove disabled/duplicate/out-of-range PlugIns)
            tidy_stats = {"pruned_entries": 0, "pruned_folders": 0, "kept_entries": len(config_data.get("Kernel", {}).get("Add", []))}
            if self.tidy_efi_kexts:
                tidy_stats = self._tidy_efi_kexts(config_data, Path(kexts_directory))
                if tidy_stats["pruned_entries"] or tidy_stats["pruned_folders"]:
                    self.log(
                        f"Tidy EFI Kexts: pruned {tidy_stats['pruned_entries']} unused/duplicate Kernel->Add entry(ies) "
                        f"and {tidy_stats['pruned_folders']} unused PlugIn folder(s); {tidy_stats['kept_entries']} active."
                    )

            self._apply_tahoe_config_guards(config_data)
            self.u.write_file(str(config_file), config_data)

            # Step 8: Clean up unused drivers/resources/tools
            emit("Cleaning up unused drivers, resources, and tools...", 95)
            self._cleanup_unused_efi_files(config_data)

            result = {
                "result_dir": str(self.result_dir),
                "efi_dir": str(self.result_dir / "EFI"),
                "unified_aml": str(acpi_out_dir / unified_aml_name) if captured_ssdts else None,
                "merged_ssdts": merged_sources,
                "xhub_included": xhub_active_in_build,
                "xhub_renames": xhub_renames,
                "tidy_kexts": tidy_stats,
                "manual_download_kexts": manual_kexts,
                "bios_requirements": self.check_bios_requirements(),
                "motherboard": self.customized_hardware.get("Motherboard", {}).get("Name", "Unknown"),
                "smbios": self.smbios_model,
                "macos": os_data.get_macos_name_by_darwin(self.macos_version),
            }
            self.build_status["last_result"] = result
            emit("Unified OpenCore EFI build complete!", 100)
            return result
        except Exception as exc:
            self.build_status["error"] = str(exc)
            self.log(f"ERROR: {exc}")
            raise
        finally:
            self.build_status["running"] = False

    def _apply_tahoe_config_guards(self, config_data: dict) -> None:
        """Apply macOS 26 Tahoe Auto-Guards (Intel BT -ibtcompatbeta & Broadcom VT-d DisableIoMapper)."""
        try:
            major = int(str(self.macos_version or "0").split(".", 1)[0])
        except ValueError:
            major = 0
        enabled_kexts = {
            Path(str(k.get("BundlePath", ""))).name.lower()
            for k in (config_data.get("Kernel", {}).get("Add") or [])
            if isinstance(k, dict) and k.get("Enabled")
        }
        if major >= 25 and "intelbluetoothfirmware.kext" in enabled_kexts:
            nv = config_data.setdefault("NVRAM", {}).setdefault("Add", {}).setdefault(
                "7C436110-AB2A-4BBB-A880-FE41995C9F82", {}
            )
            ba = str(nv.get("boot-args") or "").strip()
            if "-ibtcompatbeta" not in ba.split():
                nv["boot-args"] = (ba + " -ibtcompatbeta").strip()
                self.log("Tahoe 26 Auto-Guard: added -ibtcompatbeta for IntelBluetoothFirmware.kext.")
        if "applebcmwlancompanion.kext" in enabled_kexts:
            quirks = config_data.setdefault("Kernel", {}).setdefault("Quirks", {})
            if quirks.get("DisableIoMapper") is not False:
                quirks["DisableIoMapper"] = False
                self.log("Tahoe 26 Auto-Guard: set Kernel->Quirks->DisableIoMapper=False (VT-d required by AppleBCMWLANCompanion).")

    def _cleanup_unused_efi_files(self, config_data: dict) -> None:
        files_to_remove = []
        drivers_dir = str(self.result_dir / "EFI" / "OC" / "Drivers")
        if os.path.isdir(drivers_dir):
            driver_list = self.u.find_matching_paths(drivers_dir, extension_filter=".efi")
            driver_loaded = [d.get("Path") for d in config_data.get("UEFI", {}).get("Drivers", [])]
            for dp, _ in driver_list:
                if dp not in driver_loaded:
                    files_to_remove.append(os.path.join(drivers_dir, dp))

        res_audio = self.result_dir / "EFI" / "OC" / "Resources" / "Audio"
        if res_audio.exists():
            files_to_remove.append(str(res_audio))

        picker_variant = config_data.get("Misc", {}).get("Boot", {}).get("PickerVariant")
        if picker_variant in (None, "Auto"):
            picker_variant = "Acidanthera/GoldenGate"
        if os.name == "nt":
            picker_variant = picker_variant.replace("/", "\\")

        res_img_dir = str(self.result_dir / "EFI" / "OC" / "Resources" / "Image")
        if os.path.isdir(res_img_dir):
            for vname, _ in self.u.find_matching_paths(res_img_dir, type_filter="dir"):
                vpath = os.path.join(res_img_dir, vname)
                if ".icns" in ", ".join(os.listdir(vpath)) and picker_variant not in vname:
                    files_to_remove.append(vpath)

        tools_dir = str(self.result_dir / "EFI" / "OC" / "Tools")
        if os.path.isdir(tools_dir):
            tool_loaded = [t.get("Path") for t in config_data.get("Misc", {}).get("Tools", [])]
            for tp, _ in self.u.find_matching_paths(tools_dir, extension_filter=".efi"):
                if tp not in tool_loaded:
                    files_to_remove.append(os.path.join(tools_dir, tp))

        manifest = self.result_dir / "manifest.json"
        if manifest.exists():
            files_to_remove.append(str(manifest))

        for fp in files_to_remove:
            try:
                if os.path.isdir(fp):
                    shutil.rmtree(fp)
                elif os.path.exists(fp):
                    os.remove(fp)
            except OSError:
                pass

    EXTENSIONS_CONTAINER_KEXTS: Tuple[str, ...] = (
        "CpuTscSync.kext",
        "FeatureUnlock.kext",
        "CpuTopologyRebuild.kext",
        "RestrictEvents.kext",
    )

    def _move_kexts_into_plugins(
        self,
        kexts_dir: Path,
        parent_name: str,
        child_names: Iterable[str],
        container_plist: Optional[dict] = None,
    ) -> List[str]:
        """Move present top-level child kexts into <parent_name>/Contents/PlugIns/."""
        existing_children = [
            kexts_dir / cname
            for cname in child_names
            if (kexts_dir / cname).is_dir() and cname != parent_name
        ]
        if not existing_children:
            return []

        parent_dir = kexts_dir / parent_name
        if not parent_dir.is_dir():
            if container_plist is None:
                return []
            contents_dir = parent_dir / "Contents"
            contents_dir.mkdir(parents=True, exist_ok=True)
            (contents_dir / "Info.plist").write_bytes(plistlib.dumps(container_plist))

        plugins_dir = parent_dir / "Contents" / "PlugIns"
        moved: List[str] = []
        for src in existing_children:
            plugins_dir.mkdir(parents=True, exist_ok=True)
            dst = plugins_dir / src.name
            if dst.exists():
                shutil.rmtree(dst)
            shutil.move(str(src), str(dst))
            moved.append(src.name)
        return moved

    def _pack_efi_kext_plugins(self, kexts_dir: Path) -> Dict[str, List[str]]:
        """Bundle companion kexts into parent PlugIns folders (VirtualSMC, AppleALC, WiFiTahoeBridge, Extensions)."""
        smc_plugins = sorted(
            f"{k.name}.kext" for k in kext_maestro.kext_data.kexts if k.category == "VirtualSMC Plugins"
        )
        groups: List[Tuple[str, Iterable[str], Optional[dict]]] = [
            ("VirtualSMC.kext", smc_plugins, None),
            ("AppleALC.kext", ("SimpleHDA.kext",), None),
            (
                "WiFiTahoeBridge.kext",
                ("IOSkywalkFamily.kext", "IO80211FamilyLegacy.kext", "AirPortBrcmNIC-Tahoe.kext"),
                None,
            ),
            (
                "Extensions.kext",
                self.EXTENSIONS_CONTAINER_KEXTS,
                {
                    "CFBundleDevelopmentRegion": "English",
                    "CFBundleIdentifier": "org.opcore.Extensions",
                    "CFBundleInfoDictionaryVersion": "6.0",
                    "CFBundleName": "Extensions",
                    "CFBundlePackageType": "KEXT",
                    "CFBundleShortVersionString": "1.0.0",
                    "CFBundleVersion": "1.0.0",
                },
            ),
        ]
        packed: Dict[str, List[str]] = {}
        for parent_name, children, container_plist in groups:
            moved = self._move_kexts_into_plugins(kexts_dir, parent_name, children, container_plist)
            if moved:
                packed[parent_name] = moved
        return packed

    def _pack_virtualsmc_plugins(self, kexts_dir: Path) -> List[str]:
        """Backward-compatible wrapper returning moved VirtualSMC plugin names."""
        return self._pack_efi_kext_plugins(kexts_dir).get("VirtualSMC.kext", [])

    def _tidy_efi_kexts(self, config_data: dict, kexts_dir: Path) -> Dict[str, int]:
        """
        Keep EFI/OC/Kexts and config.plist -> Kernel -> Add compact and clean:
          - Remove Enabled=False entries (e.g. duplicate VoodooInput.kext or disabled injectors)
          - Remove nested PlugIns outside target macOS MinKernel/MaxKernel (e.g. Brcm4360 <= 19.99.99)
          - Prune redundant VoodooPS2Mouse/VoodooPS2Trackpad plugins when I2C/SMBus/RMI is active
          - Delete pruned PlugIns folders (and orphaned root .kext folders) from disk
        """
        kernel_add = list((config_data.get("Kernel") or {}).get("Add") or [])
        if not kernel_add:
            return {"pruned_entries": 0, "pruned_folders": 0, "kept_entries": 0}

        target_ver = self.macos_version or "24.99.99"
        try:
            target_tuple = self.u.parse_darwin_version(target_ver)
        except Exception:
            target_tuple = None

        active_kext_names = {k.name for k in self.k.kexts if k.checked}
        has_dedicated_touchpad = bool(active_kext_names & {"VoodooI2C", "VoodooSMBus", "VoodooRMI"})

        kept_entries: List[dict] = []
        pruned_paths: List[str] = []

        for entry in kernel_add:
            if not isinstance(entry, dict):
                continue
            bpath = str(entry.get("BundlePath") or "").replace("\\", "/").strip("/")
            enabled = bool(entry.get("Enabled", True))
            is_plugin = "/Contents/PlugIns/" in bpath

            drop = not enabled
            if not drop and is_plugin and target_tuple is not None:
                min_k = str(entry.get("MinKernel") or "").strip()
                max_k = str(entry.get("MaxKernel") or "").strip()
                try:
                    if min_k and target_tuple < self.u.parse_darwin_version(min_k):
                        drop = True
                    if max_k and target_tuple > self.u.parse_darwin_version(max_k):
                        drop = True
                except Exception:
                    pass

            if not drop and is_plugin and has_dedicated_touchpad:
                if bpath.startswith("VoodooPS2Controller.kext/Contents/PlugIns/"):
                    plugin_leaf = bpath.rsplit("/", 1)[-1]
                    if plugin_leaf in ("VoodooPS2Mouse.kext", "VoodooPS2Trackpad.kext"):
                        drop = True

            if drop:
                if bpath:
                    pruned_paths.append(bpath)
            else:
                kept_entries.append(entry)

        config_data.setdefault("Kernel", {})["Add"] = kept_entries

        kept_norm = {str(e.get("BundlePath") or "").replace("\\", "/").strip("/") for e in kept_entries}
        pruned_folders = 0
        if kexts_dir.is_dir():
            # Prune deeper plugin paths first, then orphaned top-level bundles
            for bpath in sorted(set(pruned_paths), key=lambda s: s.count("/"), reverse=True):
                if any(k == bpath or k.startswith(bpath + "/") for k in kept_norm):
                    continue
                target = kexts_dir / Path(*bpath.split("/"))
                if target.is_dir():
                    try:
                        shutil.rmtree(target)
                        pruned_folders += 1
                        parent_plugins = target.parent
                        if parent_plugins.name == "PlugIns" and not any(parent_plugins.iterdir()):
                            parent_plugins.rmdir()
                    except OSError:
                        pass

        return {
            "pruned_entries": len(kernel_add) - len(kept_entries),
            "pruned_folders": pruned_folders,
            "kept_entries": len(kept_entries),
        }

    # ------------------------------------------------------------------
    # State Serialization for GUI & CLI
    # ------------------------------------------------------------------

    def get_xhub_state(self) -> Dict[str, Any]:
        live_cnt = sum(1 for c in self.xhub_all_controllers if c.get("is_live"))
        ghost_cnt = len(self.xhub_all_controllers) - live_cnt
        live_usb = self.xhub_live_usb_scan
        if not live_usb and self.hardware_report:
            live_usb = xhub.scan_live_usb_devices(hardware_report=self.hardware_report, live_os=False)
        return {
            "acpi_label": self.xhub_acpi_label,
            "acpi_paths": list(self.xhub_acpi_paths),
            "extracted_acpi_dir": self.get_extracted_acpi_dir() or "",
            "show_ghosts": self.xhub_show_ghosts,
            "live_count": live_cnt,
            "ghost_count": ghost_cnt,
            "darwin_check": self.xhub_darwin_check,
            "emit_disabled": self.xhub_emit_disabled,
            "include_in_build": self.xhub_include_in_build,
            "iasl_path": self.iasl.get() or "",
            "port_types": list(xhub.PORT_TYPES.keys()),
            "controllers": self.xhub_controllers,
            "live_usb": live_usb or {
                "platform": sys.platform,
                "live_os_scanned": False,
                "sources": [],
                "scanned_at": "",
                "controllers": [],
                "devices": [],
            },
        }

    def get_available_macos_versions(self) -> List[Dict[str, Any]]:
        if not self.native_macos_version:
            if not self.dsdt_analysis:
                return []
            out = []
            for dv in range(19, 26):
                name = os_data.get_macos_name_by_darwin(str(dv))
                if not name:
                    continue
                out.append({
                    "darwin": f"{dv}.99.99",
                    "major": dv,
                    "name": name,
                    "requires_oclp": False,
                    "suggested": bool(self.suggested_macos_version and self.suggested_macos_version.startswith(f"{dv}.")),
                })
            return out
        oclp_min = int(self.ocl_patched_macos_version[-1][:2]) if self.ocl_patched_macos_version else 99
        oclp_max = int(self.ocl_patched_macos_version[0][:2]) if self.ocl_patched_macos_version else 0
        min_v = min(int(self.native_macos_version[0][:2]), oclp_min)
        max_v = max(int(self.native_macos_version[-1][:2]), oclp_max)
        out = []
        for dv in range(min_v, max_v + 1):
            out.append({
                "darwin": f"{dv}.99.99",
                "major": dv,
                "name": os_data.get_macos_name_by_darwin(str(dv)),
                "requires_oclp": oclp_min <= dv <= oclp_max,
                "suggested": bool(self.suggested_macos_version and self.suggested_macos_version.startswith(f"{dv}.")),
            })
        return out

    def get_detected_audio_codecs(self) -> List[Dict[str, str]]:
        """Extract verified audio codec query/name from Hardware Report, Codec Dump, or DSDT for AppleALC Quick Lookup."""
        found: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        codec_re = re.compile(r"\b(ALC\d{3,4}[A-Z0-9]*|CX\d{4,5}|IDT\d{4}|VT\d{4}[A-Z]?|CS\d{4}|AD\d{4}[A-Z]?)\b", re.IGNORECASE)

        def _add(query: str, name: str, source: str, priority: int = 1) -> None:
            q = (query or "").strip()
            if not q or not applealc_studio.lookup_codec_layouts(q):
                return
            key = q.lower()
            if key in seen:
                return
            seen.add(key)
            found.append({"query": q, "name": name or q, "source": source, "_prio": priority})

        # 1. Parsed codec dump in AppleALC Studio (most accurate)
        if self.applealc.parsed_dump:
            pd = self.applealc.parsed_dump
            vid_hex = str(pd.get("vendor_id_hex") or "")
            if vid_hex.startswith("0x") and len(vid_hex) == 10:
                cid = f"{vid_hex[2:6].upper()}-{vid_hex[6:10].upper()}"
                _add(cid, str(pd.get("codec_name") or cid), "Codec Dump", -1)

        # 2. Hardware Report Sound section
        hw = self.customized_hardware or self.hardware_report or {}
        sound = hw.get("Sound") if isinstance(hw, dict) else None
        if isinstance(sound, dict):
            for sname, sinfo in sound.items():
                sname_str = str(sname or "").strip()
                dev_id = str((sinfo or {}).get("Device ID") or "").strip() if isinstance(sinfo, dict) else ""
                m = codec_re.search(sname_str)
                is_hdmi = any(k in sname_str.lower() for k in ("hdmi", "displayport", "radeon", "nvidia", "intel display", "amd high definition"))
                prio = 2 if is_hdmi else 0
                if dev_id and applealc_studio.lookup_codec_layouts(dev_id):
                    _add(dev_id, sname_str or dev_id, "Hardware Report", prio)
                elif m:
                    _add(m.group(1).upper(), sname_str, "Hardware Report", prio)

        # 3. DSDT hardware summary (only if it contains an actual codec name, never generic 'HD Audio Controller (HDAS)')
        if not found and isinstance(self.dsdt_hardware_summary, dict):
            dsdt_sound = self.dsdt_hardware_summary.get("Sound")
            if isinstance(dsdt_sound, dict):
                for sname in dsdt_sound.keys():
                    m = codec_re.search(str(sname or ""))
                    if m:
                        _add(m.group(1).upper(), str(sname), "DSDT", 0)

        found.sort(key=lambda x: x["_prio"])
        return [{"query": x["query"], "name": x["name"], "source": x["source"]} for x in found]

    def get_state_summary(self) -> Dict[str, Any]:
        hw = self.customized_hardware or self.hardware_report or self.dsdt_hardware_summary or {}
        eff_plat = self.effective_platform()
        patches_list = [
            {
                "index": i,
                "name": p.name,
                "description": getattr(p, "description", ""),
                "checked": bool(p.checked),
                "platform_blocked": (eff_plat == "Desktop" and p.name in self.LAPTOP_ONLY_PATCHES),
                "dsdt_warning": (
                    check_patch_relevance(p.name, self.dsdt_analysis, xhub_active=self.xhub_include_in_build)
                    if p.checked else None
                ),
            }
            for i, p in enumerate(self.ac.patches)
        ]
        kexts_list = [
            {
                "index": i,
                "name": k.name,
                "description": getattr(k, "description", ""),
                "category": getattr(k, "category", ""),
                "checked": bool(k.checked),
                "required": bool(getattr(k, "required", False)),
                "compatible": bool(self.k.is_kext_compatible(k, self.macos_version)) if self.macos_version else True,
                "platform_blocked": (
                    (eff_plat == "Desktop" and k.name in self.LAPTOP_ONLY_KEXTS)
                    or (eff_plat == "Laptop" and k.name in self.DESKTOP_ONLY_KEXTS)
                ),
                "dsdt_warning": (
                    check_kext_relevance(
                        k.name,
                        self.dsdt_analysis,
                        xhub_active=self.xhub_include_in_build,
                        hardware_report=self.customized_hardware or self.hardware_report,
                    )
                    if k.checked else None
                ),
            }
            for i, k in enumerate(self.k.kexts)
        ]
        smbios_list = [
            {
                "name": m.name,
                "cpu": getattr(m, "cpu", ""),
                "cpu_generation": getattr(m, "cpu_generation", ""),
            }
            for m in mac_model_data.mac_devices
        ]
        return {
            "platform": sys.platform,
            "is_windows": os.name == "nt",
            "platform_mode": self.platform_mode,
            "effective_platform": eff_plat,
            "hardware_report_path": self.hardware_report_path,
            "hardware_source": "report" if self.hardware_report_path else ("dsdt" if self.dsdt_analysis else None),
            "motherboard": hw.get("Motherboard", {}),
            "cpu": hw.get("CPU", {}),
            "bios": hw.get("BIOS", {}),
            "gpu": hw.get("GPU", {}),
            "network": hw.get("Network", {}),
            "sound": hw.get("Sound", {}),
            "usb_controllers": hw.get("USB Controllers", {}),
            "acpi_devices": hw.get("ACPI Devices", []),
            "disabled_devices": list(self.disabled_devices.keys()) if self.disabled_devices else [],
            "macos_version": self.macos_version,
            "macos_name": os_data.get_macos_name_by_darwin(self.macos_version) if self.macos_version else "",
            "suggested_macos_version": self.suggested_macos_version,
            "available_macos_versions": self.get_available_macos_versions(),
            "needs_oclp": self.needs_oclp,
            "smbios_model": self.smbios_model,
            "smbios_models": smbios_list,
            "imported_smbios": (
                {k: v for k, v in self.imported_smbios.items() if k != "ROM_bytes"}
                if self.imported_smbios else None
            ),
            "acpi_loaded": bool(self.ac.dsdt or self.ac.acpi.acpi_tables or self.xhub_sources),
            "acpi_patches": patches_list,
            "kexts": kexts_list,
            "dsdt_analysis": self.dsdt_analysis,
            "xhub": self.get_xhub_state(),
            "pci_cosmetic": self.get_pci_cosmetic_state(),
            "brightness_keys": self.get_brightness_state(),
            "detected_audio_codecs": self.get_detected_audio_codecs(),
            "unified_ssdt": {
                "name": self.unified_ssdt_name,
                "oem_id": self.unified_oem_id,
                "table_id": self.unified_table_id,
                "clean_usb_kexts": self.clean_usb_kexts_with_xhub,
                "tidy_efi_kexts": self.tidy_efi_kexts,
            },
            "bios_requirements": self.check_bios_requirements(),
            "post_install_guides": get_post_install_guides({k.name for k in self.k.kexts if k.checked}),
            "ocat_summary": {
                "loaded": bool(self.ocat.config_data),
                "config_path": self.ocat.config_path,
                "ocvalidate_available": bool(self.ocat.get_ocvalidate_path()),
                "cached_oc_version": self.ocat.get_cached_opencore_version(),
                "validation_ok": bool((self.ocat.last_validation or {}).get("ok", False)),
                "issue_count": int((self.ocat.last_validation or {}).get("issue_count", 0)),
            },
            "build_status": self.build_status,
            "export_status": dict(self.export_status),
            "logs": self.logs[-100:],
        }

    # ------------------------------------------------------------------
    # UI Style Manager Persistence & Cross-Device Sync (/api/ui-style)
    # ------------------------------------------------------------------

    _UI_MODES = {"light", "dark", "system"}
    _UI_STYLES = {
        "", "glass", "liquid-glass", "aurora", "y2k-aero", "ios-hig",
        "cyberpunk", "terminal", "spatial", "emerald-notch", "cyan-wave",
        "brass-pine", "burgundy-v11",
    }
    _UI_CHROMES = {"floating", "mediline", "v11", "classic"}
    _UI_MOBNAVS = {"liquid-glass", "glow-line", "expand-pill", "notch-dock", "bounce-dot", "magnifier", "classic"}
    _UI_SCROLLBARS = {"hidden", "left", "right"}
    _UI_SBFX = {"", "wave", "wave-move", "gradient", "dots", "diagonal", "arc"}
    _UI_TEXT_SIZES = {"s", "m", "l", "xl"}
    _UI_CORNERS = {"sharp", "medium", "round", "pill"}
    _UI_DENSITIES = {"compact", "normal", "spacious"}
    _UI_HFONTS = {"system", "rounded", "serif", "mono"}
    _UI_MOTIONS = {"smooth", "subtle", "off"}
    _UI_BARS = {"plain", "color"}
    _UI_PALETTES = {"blue", "emerald", "indigo", "rose", "amber", "teal", "slate", "custom"}
    _HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
    _DEFAULT_MOBNAV_PINS = ["hardware", "acpi", "kexts", "xhub", "build"]

    @classmethod
    def _clean_mobnav_radius(cls, raw: Any) -> int:
        if raw in (None, ""):
            return 999
        try:
            n = int(round(float(raw)))
            return max(0, min(999, n))
        except (TypeError, ValueError):
            return 999

    @classmethod
    def _clean_mobnav_pins(cls, raw: Any) -> List[str]:
        if not isinstance(raw, list):
            return []
        out: List[str] = []
        seen = set()
        for item in raw[:30]:
            s = re.sub(r"[^a-zA-Z0-9_-]", "", str(item or "").strip())[:32]
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    @classmethod
    def _clean_ui_style_obj(cls, raw: Any) -> Dict[str, Any]:
        d = raw if isinstance(raw, dict) else {}
        c = d.get("custom") if isinstance(d.get("custom"), dict) else {}

        def _hex(key: str, default: str = "") -> str:
            val = str(c.get(key) or "").strip()
            if not cls._HEX_COLOR_RE.match(val):
                return default
            if len(val) == 4:
                val = "#" + "".join(ch * 2 for ch in val[1:])
            return val.lower()

        def _pick(field: str, allowed: set, default: str) -> str:
            val = str(d.get(field) if d.get(field) is not None else default).strip().lower()
            return val if val in allowed else default

        return {
            "mode": _pick("mode", cls._UI_MODES, "dark"),
            "palette": _pick("palette", cls._UI_PALETTES, "blue"),
            "custom": {
                "primary": _hex("primary", "#3b82f6"),
                "bg": _hex("bg", ""),
                "surface": _hex("surface", ""),
                "text": _hex("text", ""),
            },
            "bars": _pick("bars", cls._UI_BARS, "plain"),
            "sbfx": _pick("sbfx", cls._UI_SBFX, ""),
            "uistyle": _pick("uistyle", cls._UI_STYLES, ""),
            "chrome": _pick("chrome", cls._UI_CHROMES, "floating"),
            "mobnav": _pick("mobnav", cls._UI_MOBNAVS, "liquid-glass"),
            "mobnavRadius": cls._clean_mobnav_radius(d.get("mobnavRadius")),
            "scrollbar": _pick("scrollbar", cls._UI_SCROLLBARS, "hidden"),
            "textSize": _pick("textSize", cls._UI_TEXT_SIZES, "m"),
            "corners": _pick("corners", cls._UI_CORNERS, "medium"),
            "density": _pick("density", cls._UI_DENSITIES, "normal"),
            "headingFont": _pick("headingFont", cls._UI_HFONTS, "system"),
            "motion": _pick("motion", cls._UI_MOTIONS, "smooth"),
        }

    def get_ui_style(self) -> Dict[str, Any]:
        default_active = self._clean_ui_style_obj({"mode": "dark", "chrome": "floating", "uistyle": ""})
        if self.ui_style_file.is_file():
            try:
                doc = json.loads(self.ui_style_file.read_text(encoding="utf-8"))
                active = self._clean_ui_style_obj(doc.get("active"))
                presets = []
                for p in (doc.get("presets") or [])[:20]:
                    if isinstance(p, dict) and p.get("name"):
                        presets.append({
                            "id": str(p.get("id") or f"preset-{len(presets)+1}")[:48],
                            "name": str(p["name"]).strip()[:60],
                            "style": self._clean_ui_style_obj(p.get("style")),
                        })
                pins = self._clean_mobnav_pins(doc.get("mobnav_pins")) or list(self._DEFAULT_MOBNAV_PINS)
                return {
                    "ok": True,
                    "active": active,
                    "presets": presets,
                    "mobnav_pins": pins,
                    "updated_at": str(doc.get("updated_at") or ""),
                }
            except Exception:
                pass
        return {
            "ok": True,
            "active": default_active,
            "presets": [],
            "mobnav_pins": list(self._DEFAULT_MOBNAV_PINS),
            "updated_at": "",
        }

    def save_ui_style(self, payload: Any) -> Dict[str, Any]:
        doc = payload if isinstance(payload, dict) else {}
        cur = self.get_ui_style()
        active = self._clean_ui_style_obj(doc.get("active") if "active" in doc else cur["active"])

        if "presets" in doc and isinstance(doc["presets"], list):
            presets = []
            for p in doc["presets"][:20]:
                if isinstance(p, dict) and str(p.get("name") or "").strip():
                    presets.append({
                        "id": str(p.get("id") or f"preset-{len(presets)+1}")[:48],
                        "name": str(p["name"]).strip()[:60],
                        "style": self._clean_ui_style_obj(p.get("style")),
                    })
        else:
            presets = cur["presets"]

        if "mobnav_pins" in doc:
            pins = self._clean_mobnav_pins(doc.get("mobnav_pins")) or list(self._DEFAULT_MOBNAV_PINS)
        else:
            pins = cur.get("mobnav_pins") or list(self._DEFAULT_MOBNAV_PINS)

        out = {
            "active": active,
            "presets": presets,
            "mobnav_pins": pins,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self.saved_dir.mkdir(parents=True, exist_ok=True)
        self.ui_style_file.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        self.log(
            f"UI Style saved: mode={active['mode']}, style={active['uistyle'] or 'klasik'}, "
            f"chrome={active['chrome']}, mobnav={active['mobnav']}({active['mobnavRadius']}px), "
            f"palette={active['palette']} ({len(presets)} preset)"
        )
        return {"ok": True, **out}

    def save_mobnav_pins(self, pins: Any) -> Dict[str, Any]:
        cleaned = self._clean_mobnav_pins(pins)
        if not cleaned:
            cleaned = list(self._DEFAULT_MOBNAV_PINS)
        res = self.save_ui_style({"mobnav_pins": cleaned})
        return {"ok": True, "pins": res["mobnav_pins"], "updated_at": res["updated_at"]}

    def reset_mobnav_pins(self) -> Dict[str, Any]:
        res = self.save_ui_style({"mobnav_pins": list(self._DEFAULT_MOBNAV_PINS)})
        return {"ok": True, "pins": res["mobnav_pins"], "updated_at": res["updated_at"]}
