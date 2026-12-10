#!/usr/bin/env python3
"""
OCAuxiliaryTools (OCAT) Native Engine for OpCore-XHUB Studio.

Zero-dependency Python implementation of OCAuxiliaryTools core features:
  1. Full 8-Section OpenCore config.plist Load / Edit / Save (with lossless <data> hex encoding)
  2. Official Acidanthera `ocvalidate` integration + Python schema fallback
  3. Smart Schema Sync / Migration against OpenCore Sample.plist (adds new keys, removes obsolete)
  4. EFI File Existence Audit (green/red status for ACPI/Kexts/Drivers/Tools) + 1-click Disk->Plist Sync
  5. OpenCore Binary & Kext Upgrade/Sync from OCK_Files cache (SHA-256 diff + auto backup)
  6. Dortania/OCAT Quirks Presets (Intel Modern/Legacy Desktop, Intel Laptop, AMD Ryzen)
  7. Unified Config Diff viewer (compare two config.plist files)
  8. Cross-platform ESP (EFI System Partition) Detector, Mounter, Auto-Backup & Deploy
"""

from __future__ import annotations

import copy
import datetime
import difflib
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


OPENCORE_SECTIONS = [
    "ACPI",
    "Booter",
    "DeviceProperties",
    "Kernel",
    "Misc",
    "NVRAM",
    "PlatformInfo",
    "UEFI",
]

# Well-known Dortania / OCAT Quirks Presets
QUIRKS_PRESETS: Dict[str, Dict[str, Any]] = {
    "intel_desktop_modern": {
        "label": "Intel Desktop 10th–14th Gen (Comet/Rocket/Alder/Raptor Lake)",
        "description": "Standard Z490/Z590/Z690/Z790 Desktop quirks (AvoidRuntimeDefrag, DevirtualiseMmio, RebuildAppleMemoryMap, SyncRuntimePermissions).",
        "Booter.Quirks": {
            "AvoidRuntimeDefrag": True,
            "DevirtualiseMmio": True,
            "EnableSafeModeSlide": True,
            "EnableWriteUnprotector": False,
            "ProtectUefiServices": True,
            "ProvideCustomSlide": True,
            "RebuildAppleMemoryMap": True,
            "SetupVirtualMap": True,
            "SyncRuntimePermissions": True,
        },
        "Kernel.Quirks": {
            "AppleCpuPmCfgLock": False,
            "AppleXcpmCfgLock": True,
            "DisableIoMapper": True,
            "DisableLinkeditJettison": True,
            "PanicNoKextDump": True,
            "PowerTimeoutKernelPanic": True,
            "ProvideCurrentCpuInfo": True,
            "XhciPortLimit": False,
        },
        "UEFI.Quirks": {
            "IgnoreInvalidFlexRatio": False,
            "ReleaseUsbOwnership": True,
            "UnblockFsConnect": False,
        },
    },
    "intel_desktop_legacy": {
        "label": "Intel Desktop 6th–9th Gen (Skylake/Kaby/Coffee Lake)",
        "description": "Classic 100/200/300-series Desktop quirks (EnableWriteUnprotector=True, SetupVirtualMap=True).",
        "Booter.Quirks": {
            "AvoidRuntimeDefrag": True,
            "DevirtualiseMmio": False,
            "EnableSafeModeSlide": True,
            "EnableWriteUnprotector": True,
            "ProtectUefiServices": False,
            "ProvideCustomSlide": True,
            "RebuildAppleMemoryMap": False,
            "SetupVirtualMap": True,
            "SyncRuntimePermissions": False,
        },
        "Kernel.Quirks": {
            "AppleCpuPmCfgLock": False,
            "AppleXcpmCfgLock": True,
            "DisableIoMapper": True,
            "DisableLinkeditJettison": True,
            "PanicNoKextDump": True,
            "PowerTimeoutKernelPanic": True,
            "ProvideCurrentCpuInfo": False,
            "XhciPortLimit": False,
        },
        "UEFI.Quirks": {
            "IgnoreInvalidFlexRatio": False,
            "ReleaseUsbOwnership": True,
            "UnblockFsConnect": False,
        },
    },
    "intel_laptop_modern": {
        "label": "Intel Laptop 8th–10th Gen (Whiskey/Coffee/Ice/Comet Lake)",
        "description": "Modern Intel laptop quirks with LapicKernelPanic / ReleaseUsbOwnership / AppleXcpmCfgLock.",
        "Booter.Quirks": {
            "AvoidRuntimeDefrag": True,
            "DevirtualiseMmio": True,
            "EnableSafeModeSlide": True,
            "EnableWriteUnprotector": False,
            "ProtectUefiServices": True,
            "ProvideCustomSlide": True,
            "RebuildAppleMemoryMap": True,
            "SetupVirtualMap": True,
            "SyncRuntimePermissions": True,
        },
        "Kernel.Quirks": {
            "AppleCpuPmCfgLock": False,
            "AppleXcpmCfgLock": True,
            "DisableIoMapper": True,
            "DisableLinkeditJettison": True,
            "PanicNoKextDump": True,
            "PowerTimeoutKernelPanic": True,
            "XhciPortLimit": False,
        },
        "UEFI.Quirks": {
            "ReleaseUsbOwnership": True,
            "UnblockFsConnect": False,
        },
    },
    "amd_desktop_ryzen": {
        "label": "AMD Ryzen Desktop (Zen 1–5 / AM4 & AM5)",
        "description": "AMD Desktop quirks (RebuildAppleMemoryMap=True, SetupVirtualMap=False on TRX40/500+, ProvideCurrentCpuInfo=True).",
        "Booter.Quirks": {
            "AvoidRuntimeDefrag": True,
            "DevirtualiseMmio": False,
            "EnableSafeModeSlide": True,
            "EnableWriteUnprotector": False,
            "ProtectUefiServices": False,
            "ProvideCustomSlide": True,
            "RebuildAppleMemoryMap": True,
            "SetupVirtualMap": True,
            "SyncRuntimePermissions": True,
        },
        "Kernel.Quirks": {
            "AppleCpuPmCfgLock": False,
            "AppleXcpmCfgLock": False,
            "DisableIoMapper": False,
            "DisableLinkeditJettison": True,
            "DummyPowerManagement": True,
            "PanicNoKextDump": True,
            "PowerTimeoutKernelPanic": True,
            "ProvideCurrentCpuInfo": True,
            "XhciPortLimit": False,
        },
        "UEFI.Quirks": {
            "ReleaseUsbOwnership": True,
            "UnblockFsConnect": False,
        },
    },
}


# ---------------------------------------------------------------------------
# JSON <-> Plist lossless conversion (handles <data> bytes cleanly)
# ---------------------------------------------------------------------------

def plist_to_jsonable(obj: Any) -> Any:
    """Convert plist Python objects to JSON-serializable dicts, encoding bytes as hex."""
    if isinstance(obj, bytes):
        return {"__plist_data__": obj.hex().upper()}
    if isinstance(obj, datetime.datetime):
        return {"__plist_date__": obj.isoformat()}
    if isinstance(obj, dict):
        return {str(k): plist_to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [plist_to_jsonable(v) for v in obj]
    return obj


def jsonable_to_plist(obj: Any) -> Any:
    """Restore JSON-encoded plist objects back to native plistlib types (bytes, datetime)."""
    if isinstance(obj, dict):
        if len(obj) == 1 and "__plist_data__" in obj:
            raw_hex = re.sub(r"[^0-9A-Fa-f]", "", str(obj["__plist_data__"] or ""))
            if len(raw_hex) % 2 == 1:
                raw_hex = "0" + raw_hex
            return bytes.fromhex(raw_hex) if raw_hex else b""
        if len(obj) == 1 and "__plist_date__" in obj:
            try:
                return datetime.datetime.fromisoformat(str(obj["__plist_date__"]))
            except ValueError:
                return datetime.datetime.now(datetime.timezone.utc)
        return {str(k): jsonable_to_plist(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [jsonable_to_plist(v) for v in obj]
    return obj


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _strip_sample_warnings(data: Any) -> Any:
    """Remove #WARNING-* keys from OpenCore Sample.plist."""
    if isinstance(data, dict):
        return {
            k: _strip_sample_warnings(v)
            for k, v in data.items()
            if not str(k).startswith("#WARNING")
        }
    if isinstance(data, list):
        return [_strip_sample_warnings(v) for v in data]
    return data


# ---------------------------------------------------------------------------
# Main OCATEngine Class
# ---------------------------------------------------------------------------

class OCATEngine:
    def __init__(self, root_dir: str):
        self.root_dir = os.path.abspath(root_dir)
        self.scripts_dir = os.path.join(self.root_dir, "Scripts")
        self.ock_dir = os.path.join(self.root_dir, "OCK_Files")
        self.saved_dir = os.path.join(self.root_dir, "Saved")
        self.backups_dir = os.path.join(self.saved_dir, "EFI_Backups")

        self.config_path: str = ""
        self.efi_dir: str = ""
        self.config_data: Dict[str, Any] = {}
        self.last_validation: Dict[str, Any] = {}
        self.last_audit: Dict[str, Any] = {}

    # ----- Asset Discovery -----

    def get_ocvalidate_path(self) -> Optional[str]:
        candidates = []
        if os.name == "nt":
            candidates.extend([
                os.path.join(self.scripts_dir, "ocvalidate.exe"),
                os.path.join(self.ock_dir, "OpenCorePkg", "ocvalidate.exe"),
            ])
        else:
            candidates.extend([
                os.path.join(self.scripts_dir, "ocvalidate"),
                os.path.join(self.ock_dir, "OpenCorePkg", "ocvalidate"),
            ])
        for c in candidates:
            if os.path.isfile(c):
                return c
        return shutil.which("ocvalidate.exe" if os.name == "nt" else "ocvalidate")

    def get_sample_plist_path(self) -> Optional[str]:
        candidates = [
            os.path.join(self.ock_dir, "OpenCorePkg", "Sample.plist"),
            os.path.join(self.ock_dir, "OpenCorePkg", "EFI", "OC", "config.plist"),
        ]
        for c in candidates:
            if os.path.isfile(c):
                return c
        return None

    def get_cached_opencore_version(self) -> str:
        hist_path = os.path.join(self.ock_dir, "history.json")
        if os.path.isfile(hist_path):
            try:
                with open(hist_path, "r", encoding="utf-8") as hf:
                    hist = json.load(hf)
                for item in hist:
                    if item.get("product_name") == "OpenCorePkg":
                        url = str(item.get("url") or "")
                        m = re.search(r"OpenCore-([0-9]+\.[0-9]+\.[0-9]+)", url)
                        if m:
                            return m.group(1)
            except Exception:
                pass
        return "1.0.9"

    def _infer_efi_dir(self, plist_path: str) -> str:
        p = Path(plist_path).resolve()
        # Typical: .../EFI/OC/config.plist -> .../EFI
        if p.parent.name.upper() == "OC" and p.parent.parent.name.upper() == "EFI":
            return str(p.parent.parent)
        if p.parent.name.upper() == "OC":
            return str(p.parent.parent)
        return str(p.parent)

    # ----- 1. Load & Save config.plist -----

    def load_config(self, plist_path: str) -> Dict[str, Any]:
        if not plist_path or not os.path.isfile(plist_path):
            raise FileNotFoundError(f"config.plist not found: {plist_path}")
        with open(plist_path, "rb") as f:
            data = plistlib.load(f)
        if not isinstance(data, dict):
            raise ValueError("Invalid plist: root element must be a dictionary.")
        self.config_path = os.path.abspath(plist_path)
        self.efi_dir = self._infer_efi_dir(self.config_path)
        self.config_data = data
        self.last_validation = self.validate_config(self.config_path)
        self.last_audit = self.audit_efi_files()
        return self.get_state()

    def save_config(
        self,
        new_config_json: Optional[Dict[str, Any]] = None,
        target_path: Optional[str] = None,
        create_backup: bool = True,
    ) -> Dict[str, Any]:
        if new_config_json is not None:
            converted = jsonable_to_plist(new_config_json)
            if not isinstance(converted, dict):
                raise ValueError("Config payload must be a dictionary.")
            self.config_data = converted

        out_path = os.path.abspath(target_path or self.config_path)
        if not out_path:
            raise ValueError("No target config.plist path loaded.")

        backup_path = ""
        if create_backup and os.path.isfile(out_path):
            os.makedirs(self.backups_dir, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = os.path.join(self.backups_dir, f"config_{ts}.plist")
            shutil.copy2(out_path, backup_path)

        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "wb") as f:
            plistlib.dump(self.config_data, f, sort_keys=True)

        self.config_path = out_path
        self.efi_dir = self._infer_efi_dir(out_path)
        self.last_validation = self.validate_config(out_path)
        self.last_audit = self.audit_efi_files()
        return {
            "saved_path": out_path,
            "backup_path": backup_path,
            "validation": self.last_validation,
            "audit": self.last_audit,
        }

    # ----- 2. Official ocvalidate Integration -----

    def validate_config(self, plist_path: Optional[str] = None) -> Dict[str, Any]:
        target = plist_path or self.config_path
        if not target or not os.path.isfile(target):
            return {"ok": False, "engine": "none", "issues": ["No config.plist loaded."], "raw": ""}

        ocval = self.get_ocvalidate_path()
        if ocval:
            try:
                proc = subprocess.run(
                    [ocval, target],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=20,
                )
                raw = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
                oc_ver = ""
                issues: List[str] = []
                for ln in lines:
                    m = re.search(r"OpenCore version ([0-9.]+)", ln, re.I)
                    if m:
                        oc_ver = m.group(1)
                        continue
                    if ln.startswith("NOTE:") or ln.startswith("Completed validating"):
                        continue
                    if ln.startswith("Serialisation returns"):
                        continue
                    issues.append(ln)
                ok = (proc.returncode == 0) and (len(issues) == 0 or "No issues found" in raw)
                sanity = self.audit_preboot_sanity(target)
                all_issues = ([] if ok else issues) + sanity["errors"]
                return {
                    "ok": ok and len(sanity["errors"]) == 0,
                    "engine": "ocvalidate+sanity",
                    "ocvalidate_path": ocval,
                    "opencore_version": oc_ver or self.get_cached_opencore_version(),
                    "issue_count": len(all_issues),
                    "issues": all_issues,
                    "warnings": sanity["warnings"],
                    "raw": raw,
                }
            except Exception as e:
                return {
                    "ok": False,
                    "engine": "ocvalidate-error",
                    "issue_count": 1,
                    "issues": [f"ocvalidate execution failed: {e}"],
                    "raw": str(e),
                }

        # Fallback: Python schema check against Sample.plist + Pre-Boot Sanity Auditor
        res = self._validate_python_fallback(target)
        sanity = self.audit_preboot_sanity(target)
        if sanity["errors"]:
            res["issues"] = list(res.get("issues") or []) + sanity["errors"]
            res["issue_count"] = len(res["issues"])
            res["ok"] = False
        res["warnings"] = sanity["warnings"]
        return res

    def audit_preboot_sanity(self, plist_path: str) -> Dict[str, List[str]]:
        """EFI Pre-Boot Sanity & Conflict Auditor (kext order, duplicate BundleID, conflicting drivers/kexts)."""
        errors: List[str] = []
        warnings: List[str] = []
        try:
            with open(plist_path, "rb") as f:
                cfg = plistlib.load(f)
        except Exception:
            return {"errors": errors, "warnings": warnings}

        oc_dir = Path(plist_path).parent
        kexts_en = [k for k in (cfg.get("Kernel", {}).get("Add") or []) if isinstance(k, dict) and k.get("Enabled")]
        names = [Path(str(k.get("BundlePath", ""))).name for k in kexts_en]
        names_low = [n.lower() for n in names]

        # 1. Lilu must be first
        if "lilu.kext" in names_low and names_low[0] != "lilu.kext":
            errors.append("[Pre-Boot Sanity] Lilu.kext harus berada di urutan #1 pada Kernel -> Add.")

        # 2. VirtualSMC must precede SMC* plugins
        if "virtualsmc.kext" in names_low:
            vsmc_idx = names_low.index("virtualsmc.kext")
            for idx, nm in enumerate(names_low):
                if nm.startswith("smc") and nm.endswith(".kext") and idx < vsmc_idx:
                    errors.append(f"[Pre-Boot Sanity] {names[idx]} dimuat sebelum VirtualSMC.kext.")

        # 3. AppleALC must precede SimpleHDA
        if "applealc.kext" in names_low and "simplehda.kext" in names_low:
            if names_low.index("simplehda.kext") < names_low.index("applealc.kext"):
                errors.append("[Pre-Boot Sanity] SimpleHDA.kext harus dimuat SETELAH AppleALC.kext.")

        # 4. Duplicate CFBundleIdentifier on disk among enabled kexts (overlapping kernel ranges)
        seen_bids: Dict[str, Tuple[str, str, str]] = {}
        for k in kexts_en:
            bp = str(k.get("BundlePath", ""))
            pp = str(k.get("PlistPath", "Contents/Info.plist"))
            info_p = oc_dir / "Kexts" / bp / pp
            if info_p.is_file():
                try:
                    with info_p.open("rb") as pf:
                        bid = str(plistlib.load(pf).get("CFBundleIdentifier") or "").strip()
                    if bid:
                        min_k = str(k.get("MinKernel") or "")
                        max_k = str(k.get("MaxKernel") or "")
                        if bid in seen_bids:
                            prev_bp, prev_min, prev_max = seen_bids[bid]
                            # Only flag if kernel ranges aren't cleanly separated
                            if not ((prev_max and min_k and prev_max < min_k) or (max_k and prev_min and max_k < prev_min)):
                                errors.append(f"[Pre-Boot Sanity] Duplikat CFBundleIdentifier '{bid}': {prev_bp} & {bp}.")
                        else:
                            seen_bids[bid] = (bp, min_k, max_k)
                except Exception:
                    pass

        # 5. Conflicting GPU kexts (WEG vs NootRX / NootedRed without kernel separation)
        if "whatevergreen.kext" in names_low and ("nootrx.kext" in names_low or "nootedred.kext" in names_low):
            warnings.append("[Pre-Boot Sanity] WhateverGreen.kext aktif bersamaan dengan NootRX/NootedRed — pastikan MinKernel/MaxKernel tidak tumpang tindih.")

        # 6. Duplicate HFS drivers
        drv_en = [str(d.get("Path", "")).lower() for d in (cfg.get("UEFI", {}).get("Drivers") or []) if isinstance(d, dict) and d.get("Enabled")]
        if "hfsplus.efi" in drv_en and "openhfsplus.efi" in drv_en:
            errors.append("[Pre-Boot Sanity] HfsPlus.efi dan OpenHfsPlus.efi aktif bersamaan di UEFI -> Drivers (pilih salah satu).")

        return {"errors": errors, "warnings": warnings}

    def apply_daily_driver_mode(self) -> Dict[str, Any]:
        """One-click Clean Boot / Daily-Driver polish: remove -v/debug=0x100, Debug Target=0, enable OpenCanopy GUI."""
        if not self.config_data:
            raise ValueError("Load a config.plist first.")
        changes: List[str] = []

        nv = self.config_data.setdefault("NVRAM", {}).setdefault("Add", {}).setdefault(
            "7C436110-AB2A-4BBB-A880-FE41995C9F82", {}
        )
        ba = str(nv.get("boot-args") or "")
        tokens = [t for t in ba.split() if t.lower() not in ("-v", "debug=0x100")]
        new_ba = " ".join(tokens)
        if new_ba != ba.strip():
            nv["boot-args"] = new_ba
            changes.append("Removed -v / debug=0x100 from boot-args")

        dbg = self.config_data.setdefault("Misc", {}).setdefault("Debug", {})
        if dbg.get("Target") != 0:
            dbg["Target"] = 0
            changes.append("Set Misc -> Debug -> Target = 0")

        boot = self.config_data.setdefault("Misc", {}).setdefault("Boot", {})
        drv_en = [str(d.get("Path", "")).lower() for d in (self.config_data.get("UEFI", {}).get("Drivers") or []) if isinstance(d, dict) and d.get("Enabled")]
        if "opencanopy.efi" in drv_en and boot.get("PickerMode") != "External":
            boot["PickerMode"] = "External"
            boot["ShowPicker"] = True
            changes.append("Enabled OpenCanopy GUI (PickerMode=External)")

        self.dirty = True
        return {"changes": changes, "boot_args": new_ba}

    # ----- OpenCore Themes (chris1111/My-Simple-OC-Themes) -----

    CHRIS1111_THEMES_URL = "https://chris1111.github.io/My-Simple-OC-Themes/"
    CHRIS1111_THEMES_ZIP = "https://github.com/chris1111/My-Simple-OC-Themes/raw/master/OC%20Themes%20Install.zip"
    CHRIS1111_PREVIEWS_API = "https://api.github.com/repos/chris1111/My-Simple-OC-Themes/contents/View%20Boot%200.7"
    _themes_gallery_cache: Optional[List[Dict[str, str]]] = None

    def _fetch_chris1111_gallery(self) -> List[Dict[str, str]]:
        if self._themes_gallery_cache is not None:
            return self._themes_gallery_cache
        gallery: List[Dict[str, str]] = []
        try:
            req = urllib.request.Request(
                self.CHRIS1111_PREVIEWS_API,
                headers={"User-Agent": "OpCore-XHUB-Studio"},
            )
            with urllib.request.urlopen(req, timeout=8) as r:
                items = json.loads(r.read().decode("utf-8"))
            for x in items if isinstance(items, list) else []:
                nm = str(x.get("name") or "")
                url = str(x.get("download_url") or "")
                if nm.lower().endswith((".png", ".jpg", ".jpeg")) and url:
                    stem = Path(nm).stem
                    gallery.append({
                        "name": stem,
                        "variant": f"chris1111\\{stem}",
                        "preview_url": url,
                    })
        except Exception:
            pass
        self._themes_gallery_cache = gallery
        return gallery

    def list_oc_themes(self) -> Dict[str, Any]:
        """List installed OpenCore PickerVariant themes in loaded EFI/OC/Resources/Image + chris1111 visual gallery."""
        installed: List[str] = []
        if self.config_path:
            img_dir = Path(self.config_path).parent / "Resources" / "Image"
            if img_dir.is_dir():
                for vendor_dir in sorted(img_dir.iterdir()):
                    if not vendor_dir.is_dir() or vendor_dir.name.startswith("."):
                        continue
                    for theme_dir in sorted(vendor_dir.iterdir()):
                        if theme_dir.is_dir() and not theme_dir.name.startswith("."):
                            installed.append(f"{vendor_dir.name}\\{theme_dir.name}")
        installed_low = {x.lower() for x in installed}
        gallery = self._fetch_chris1111_gallery()
        cards: List[Dict[str, Any]] = []
        for g in gallery:
            cards.append({
                "name": g["name"],
                "variant": g["variant"],
                "preview_url": g["preview_url"],
                "installed": g["variant"].lower() in installed_low,
            })
        current_variant = ""
        if self.config_data:
            current_variant = str(self.config_data.get("Misc", {}).get("Boot", {}).get("PickerVariant") or "")
        return {
            "gallery_url": self.CHRIS1111_THEMES_URL,
            "current_variant": current_variant,
            "installed": installed,
            "cards": cards,
            "config_loaded": bool(self.config_path),
        }

    def apply_oc_theme(self, picker_variant: str, picker_attributes: int = 145, auto_save: bool = True) -> Dict[str, Any]:
        """Set Misc->Boot PickerVariant, PickerMode=External, PickerAttributes=145, ShowPicker=True (+ optional auto-save)."""
        if not self.config_data:
            raise ValueError("Load a config.plist first.")
        variant = (picker_variant or "").strip()
        if not variant:
            raise ValueError("Pilih atau ketik PickerVariant tema terlebih dahulu (contoh: chris1111\\Flavours-Wonderfull).")
        boot = self.config_data.setdefault("Misc", {}).setdefault("Boot", {})
        boot["PickerMode"] = "External"
        boot["ShowPicker"] = True
        boot["PickerVariant"] = variant
        boot["PickerAttributes"] = int(picker_attributes)
        for drv in self.config_data.get("UEFI", {}).get("Drivers") or []:
            if isinstance(drv, dict) and str(drv.get("Path", "")).lower() == "opencanopy.efi":
                drv["Enabled"] = True
        self.dirty = True
        saved = False
        if auto_save and self.config_path:
            self.save_config(self.config_data, target_path=self.config_path)
            saved = True
        return {"picker_variant": variant, "picker_mode": "External", "picker_attributes": int(picker_attributes), "saved": saved}

    def install_chris1111_theme_pack(self, zip_path: Optional[str] = None) -> Dict[str, Any]:
        """Download (or import local) chris1111/My-Simple-OC-Themes zip into EFI/OC/Resources/Image/."""
        if not self.config_path:
            raise ValueError("Load a config.plist first so we know the target EFI/OC/Resources folder.")
        oc_dir = Path(self.config_path).parent
        img_root = oc_dir / "Resources" / "Image"
        img_root.mkdir(parents=True, exist_ok=True)

        tmp_zip: Optional[Path] = None
        try:
            if zip_path and Path(zip_path).is_file():
                src_zip = Path(zip_path)
            else:
                tmp_zip = Path(tempfile.mkstemp(suffix=".zip")[1])
                req = urllib.request.Request(
                    self.CHRIS1111_THEMES_ZIP,
                    headers={"User-Agent": "OpCore-XHUB-Studio"},
                )
                with urllib.request.urlopen(req, timeout=30) as resp, tmp_zip.open("wb") as out:
                    shutil.copyfileobj(resp, out)
                src_zip = tmp_zip

            extracted = 0
            with zipfile.ZipFile(src_zip, "r") as zf:
                for member in zf.infolist():
                    if member.is_dir() or "__MACOSX" in member.filename:
                        continue
                    parts = Path(member.filename).parts
                    # Look for Resources/Image/<vendor>/<theme>/... or Image/<vendor>/<theme>/...
                    idx = None
                    for i, part in enumerate(parts):
                        if part == "Image" and i + 2 < len(parts):
                            idx = i + 1
                            break
                    if idx is None:
                        continue
                    rel = Path(*parts[idx:])
                    dst = img_root / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member, "r") as src_f, dst.open("wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)
                    extracted += 1
        finally:
            if tmp_zip and tmp_zip.exists():
                try:
                    tmp_zip.unlink()
                except OSError:
                    pass

        themes = self.list_oc_themes()
        return {"extracted_files": extracted, "installed": themes["installed"], "gallery_url": self.CHRIS1111_THEMES_URL}

    def _validate_python_fallback(self, plist_path: str) -> Dict[str, Any]:
        issues: List[str] = []
        try:
            with open(plist_path, "rb") as f:
                cfg = plistlib.load(f)
        except Exception as e:
            return {"ok": False, "engine": "python-fallback", "issue_count": 1, "issues": [str(e)], "raw": str(e)}

        for sec in OPENCORE_SECTIONS:
            if sec not in cfg:
                issues.append(f"Missing top-level section: {sec}")
        sample_p = self.get_sample_plist_path()
        if sample_p:
            try:
                with open(sample_p, "rb") as sf:
                    sample = _strip_sample_warnings(plistlib.load(sf))
                for sec in OPENCORE_SECTIONS:
                    if isinstance(sample.get(sec), dict) and isinstance(cfg.get(sec), dict):
                        for sub in sample[sec]:
                            if sub not in cfg[sec]:
                                issues.append(f"Missing key: {sec} -> {sub}")
            except Exception:
                pass
        return {
            "ok": len(issues) == 0,
            "engine": "python-fallback",
            "opencore_version": self.get_cached_opencore_version(),
            "issue_count": len(issues),
            "issues": issues,
            "raw": "\n".join(issues) if issues else "No issues found (Python schema check).",
        }

    # ----- 3. Smart Schema Sync / Upgrade (OCAT Auto-Migration) -----

    def sync_with_sample_schema(self, remove_obsolete: bool = True) -> Dict[str, Any]:
        """
        Upgrade loaded config.plist schema to match cached OpenCore Sample.plist:
          - Adds any new keys introduced in newer OpenCore versions
          - Optionally removes deprecated/obsolete keys
          - Fills missing keys in array items (ACPI.Add, Kernel.Add, UEFI.Drivers, Misc.Tools, etc.)
          - Preserves 100% of existing user values
        """
        if not self.config_data:
            raise ValueError("Load a config.plist first.")
        sample_path = self.get_sample_plist_path()
        if not sample_path:
            raise FileNotFoundError("OpenCore Sample.plist not found in OCK_Files/OpenCorePkg.")

        with open(sample_path, "rb") as f:
            sample = _strip_sample_warnings(plistlib.load(f))

        added: List[str] = []
        removed: List[str] = []
        updated_items: List[str] = []

        # Free-form user-keyed dictionaries where keys must NEVER be treated as obsolete
        FREEFORM_DICTS = {
            "DeviceProperties.Add",
            "DeviceProperties.Delete",
            "NVRAM.Add",
            "NVRAM.Delete",
            "NVRAM.LegacySchema",
            "UEFI.ProtocolOverrides",
        }

        def _sync_dict(target: Dict[str, Any], template: Dict[str, Any], prefix: str = "") -> None:
            # Add missing keys from template
            for k, tmpl_val in template.items():
                key_path = f"{prefix}.{k}" if prefix else k
                if k not in target:
                    target[k] = copy.deepcopy(tmpl_val)
                    added.append(key_path)
                else:
                    if isinstance(tmpl_val, dict) and isinstance(target[k], dict):
                        if key_path not in FREEFORM_DICTS and not any(
                            key_path.startswith(ff + ".") for ff in FREEFORM_DICTS
                        ):
                            _sync_dict(target[k], tmpl_val, key_path)
                    elif (
                        isinstance(tmpl_val, list)
                        and tmpl_val
                        and isinstance(tmpl_val[0], dict)
                        and isinstance(target[k], list)
                    ):
                        item_tmpl = tmpl_val[0]
                        for idx, item in enumerate(target[k]):
                            if not isinstance(item, dict):
                                continue
                            for ik, iv in item_tmpl.items():
                                if ik not in item:
                                    item[ik] = copy.deepcopy(iv)
                                    updated_items.append(f"{key_path}[{idx}].{ik}")
                            if remove_obsolete:
                                for ek in list(item.keys()):
                                    if ek not in item_tmpl:
                                        del item[ek]
                                        removed.append(f"{key_path}[{idx}].{ek}")

            # Remove obsolete keys not in template
            if remove_obsolete and prefix not in FREEFORM_DICTS and not any(
                prefix.startswith(ff + ".") for ff in FREEFORM_DICTS
            ):
                for ek in list(target.keys()):
                    if ek not in template:
                        del target[ek]
                        removed.append(f"{prefix}.{ek}" if prefix else ek)

        _sync_dict(self.config_data, sample, "")

        # Re-validate after in-memory migration by saving to temp or direct save
        return {
            "opencore_version": self.get_cached_opencore_version(),
            "added_count": len(added),
            "removed_count": len(removed),
            "updated_items_count": len(updated_items),
            "added_keys": added[:100],
            "removed_keys": removed[:100],
            "updated_items": updated_items[:100],
            "config": plist_to_jsonable(self.config_data),
        }

    # ----- 4. EFI File Existence Audit & Disk -> Plist Sync -----

    def audit_efi_files(self) -> Dict[str, Any]:
        """
        Check every ACPI/Kext/Driver/Tool entry in config.plist against EFI/OC/ on disk,
        AND find untracked files on disk not yet added to config.plist.
        """
        oc_dir = os.path.join(self.efi_dir, "OC") if self.efi_dir else ""
        has_oc_dir = bool(oc_dir and os.path.isdir(oc_dir))

        def _check_entries(section: str, key: str, subdir: str, path_field: str) -> Dict[str, Any]:
            entries = (self.config_data.get(section) or {}).get(key) or []
            results = []
            listed_paths = set()
            missing_count = 0
            for idx, item in enumerate(entries):
                if not isinstance(item, dict):
                    continue
                rel = str(item.get(path_field) or "")
                enabled = bool(item.get("Enabled", False))
                listed_paths.add(rel.replace("\\", "/").lower())
                full = os.path.join(oc_dir, subdir, rel) if has_oc_dir and rel else ""
                exists = bool(full and os.path.exists(full))
                if not exists:
                    missing_count += 1
                results.append({
                    "index": idx,
                    "path": rel,
                    "enabled": enabled,
                    "exists": exists,
                    "comment": str(item.get("Comment") or ""),
                })

            # Find untracked files on disk
            untracked = []
            folder = os.path.join(oc_dir, subdir) if has_oc_dir else ""
            if folder and os.path.isdir(folder):
                for name in sorted(os.listdir(folder)):
                    if name.startswith("."):
                        continue
                    low = name.lower()
                    if subdir == "ACPI" and not low.endswith(".aml"):
                        continue
                    if subdir == "Kexts" and not low.endswith(".kext"):
                        continue
                    if subdir in ("Drivers", "Tools") and not low.endswith(".efi"):
                        continue
                    if low not in listed_paths:
                        untracked.append(name)

            return {
                "total": len(results),
                "missing": missing_count,
                "untracked": untracked,
                "items": results,
            }

        return {
            "efi_dir": self.efi_dir,
            "has_oc_dir": has_oc_dir,
            "acpi": _check_entries("ACPI", "Add", "ACPI", "Path"),
            "kexts": _check_entries("Kernel", "Add", "Kexts", "BundlePath"),
            "drivers": _check_entries("UEFI", "Drivers", "Drivers", "Path"),
            "tools": _check_entries("Misc", "Tools", "Tools", "Path"),
        }

    def sync_efi_entries_from_disk(self, remove_missing: bool = False) -> Dict[str, Any]:
        """
        OCAT-style auto-populate: scan EFI/OC/{ACPI,Kexts,Drivers,Tools} and add
        any untracked files into config.plist (inspecting kext Info.plist for ExecutablePath).
        Optionally prune missing entries.
        """
        oc_dir = os.path.join(self.efi_dir, "OC") if self.efi_dir else ""
        if not oc_dir or not os.path.isdir(oc_dir):
            raise FileNotFoundError(f"EFI/OC folder not found at {oc_dir}")

        added: List[str] = []
        removed: List[str] = []

        # 1. ACPI
        acpi_list = self.config_data.setdefault("ACPI", {}).setdefault("Add", [])
        acpi_seen = {str(x.get("Path") or "").lower() for x in acpi_list if isinstance(x, dict)}
        acpi_dir = os.path.join(oc_dir, "ACPI")
        if os.path.isdir(acpi_dir):
            for fn in sorted(os.listdir(acpi_dir)):
                if fn.lower().endswith(".aml") and not fn.startswith(".") and fn.lower() not in acpi_seen:
                    acpi_list.append({"Comment": fn, "Enabled": True, "Path": fn})
                    added.append(f"ACPI: {fn}")
        if remove_missing:
            before = len(acpi_list)
            acpi_list[:] = [
                x for x in acpi_list
                if os.path.exists(os.path.join(acpi_dir, str(x.get("Path") or "")))
            ]
            if len(acpi_list) < before:
                removed.append(f"ACPI pruned: {before - len(acpi_list)}")

        # 2. Kexts (including nested PlugIns/*.kext!)
        kext_list = self.config_data.setdefault("Kernel", {}).setdefault("Add", [])
        kext_seen = {str(x.get("BundlePath") or "").replace("\\", "/").lower() for x in kext_list if isinstance(x, dict)}
        kext_dir = os.path.join(oc_dir, "Kexts")
        if os.path.isdir(kext_dir):
            for fn in sorted(os.listdir(kext_dir)):
                if not fn.lower().endswith(".kext") or fn.startswith("."):
                    continue
                self._append_kext_bundle(kext_dir, fn, kext_list, kext_seen, added)
        if remove_missing:
            before = len(kext_list)
            kext_list[:] = [
                x for x in kext_list
                if os.path.exists(os.path.join(kext_dir, str(x.get("BundlePath") or "")))
            ]
            if len(kext_list) < before:
                removed.append(f"Kexts pruned: {before - len(kext_list)}")

        # 3. Drivers
        drv_list = self.config_data.setdefault("UEFI", {}).setdefault("Drivers", [])
        drv_seen = {str(x.get("Path") or "").lower() for x in drv_list if isinstance(x, dict)}
        drv_dir = os.path.join(oc_dir, "Drivers")
        if os.path.isdir(drv_dir):
            for fn in sorted(os.listdir(drv_dir)):
                if fn.lower().endswith(".efi") and not fn.startswith(".") and fn.lower() not in drv_seen:
                    drv_list.append({
                        "Arguments": "",
                        "Comment": fn,
                        "Enabled": True,
                        "LoadEarly": False,
                        "Path": fn,
                    })
                    added.append(f"Driver: {fn}")
        if remove_missing:
            before = len(drv_list)
            drv_list[:] = [
                x for x in drv_list
                if os.path.exists(os.path.join(drv_dir, str(x.get("Path") or "")))
            ]
            if len(drv_list) < before:
                removed.append(f"Drivers pruned: {before - len(drv_list)}")

        # 4. Tools
        tool_list = self.config_data.setdefault("Misc", {}).setdefault("Tools", [])
        tool_seen = {str(x.get("Path") or "").lower() for x in tool_list if isinstance(x, dict)}
        tool_dir = os.path.join(oc_dir, "Tools")
        if os.path.isdir(tool_dir):
            for fn in sorted(os.listdir(tool_dir)):
                if fn.lower().endswith(".efi") and not fn.startswith(".") and fn.lower() not in tool_seen:
                    tool_list.append({
                        "Arguments": "",
                        "Auxiliary": True,
                        "Comment": fn,
                        "Enabled": True,
                        "Flavour": "Auto",
                        "FullNvramAccess": False,
                        "Name": fn,
                        "Path": fn,
                        "RealPath": False,
                        "TextMode": False,
                    })
                    added.append(f"Tool: {fn}")
        if remove_missing:
            before = len(tool_list)
            tool_list[:] = [
                x for x in tool_list
                if os.path.exists(os.path.join(tool_dir, str(x.get("Path") or "")))
            ]
            if len(tool_list) < before:
                removed.append(f"Tools pruned: {before - len(tool_list)}")

        self.last_audit = self.audit_efi_files()
        return {
            "added": added,
            "removed": removed,
            "audit": self.last_audit,
            "config": plist_to_jsonable(self.config_data),
        }

    def _append_kext_bundle(
        self,
        kexts_root: str,
        rel_bundle: str,
        kext_list: List[Dict[str, Any]],
        seen: set,
        added: List[str],
    ) -> None:
        rel_norm = rel_bundle.replace("\\", "/")
        full_bundle = os.path.join(kexts_root, rel_norm)
        if rel_norm.lower() not in seen:
            info_rel = "Contents/Info.plist"
            info_full = os.path.join(full_bundle, "Contents", "Info.plist")
            exec_rel = ""
            if os.path.isfile(info_full):
                try:
                    with open(info_full, "rb") as inf:
                        info = plistlib.load(inf)
                    exe_name = info.get("CFBundleExecutable")
                    if exe_name and os.path.isfile(os.path.join(full_bundle, "Contents", "MacOS", exe_name)):
                        exec_rel = f"Contents/MacOS/{exe_name}"
                except Exception:
                    pass
            else:
                info_rel = ""
            kext_list.append({
                "Arch": "Any",
                "BundlePath": rel_norm,
                "Comment": os.path.basename(rel_norm),
                "Enabled": True,
                "ExecutablePath": exec_rel,
                "MaxKernel": "",
                "MinKernel": "",
                "PlistPath": info_rel,
            })
            seen.add(rel_norm.lower())
            added.append(f"Kext: {rel_norm}")

        # Recurse into Contents/PlugIns/*.kext
        plugins_dir = os.path.join(full_bundle, "Contents", "PlugIns")
        if os.path.isdir(plugins_dir):
            for pfn in sorted(os.listdir(plugins_dir)):
                if pfn.lower().endswith(".kext") and not pfn.startswith("."):
                    self._append_kext_bundle(
                        kexts_root,
                        f"{rel_norm}/Contents/PlugIns/{pfn}",
                        kext_list,
                        seen,
                        added,
                    )

    # ----- 5. OpenCore Binary & Kext Sync / Upgrade -----

    def check_efi_updates(self) -> Dict[str, Any]:
        """Compare loaded EFI binaries & kexts against cached OCK_Files/OpenCorePkg & OCK_Files/*."""
        if not self.efi_dir or not os.path.isdir(self.efi_dir):
            return {"efi_dir": self.efi_dir, "opencore_updates": [], "kext_updates": [], "cached_oc_version": self.get_cached_opencore_version()}

        src_oc_efi = os.path.join(self.ock_dir, "OpenCorePkg", "EFI")
        oc_updates: List[Dict[str, Any]] = []
        if os.path.isdir(src_oc_efi):
            # Check BOOTx64.efi, OpenCore.efi, and all installed Drivers/*.efi & Tools/*.efi
            check_rels = ["BOOT/BOOTx64.efi", "OC/OpenCore.efi"]
            for sub in ("OC/Drivers", "OC/Tools"):
                dst_sub = os.path.join(self.efi_dir, sub)
                if os.path.isdir(dst_sub):
                    for fn in sorted(os.listdir(dst_sub)):
                        if fn.lower().endswith(".efi"):
                            check_rels.append(f"{sub}/{fn}")

            for rel in check_rels:
                dst_f = os.path.join(self.efi_dir, rel)
                src_f = os.path.join(src_oc_efi, rel)
                if os.path.isfile(dst_f) and os.path.isfile(src_f):
                    dst_h = _sha256_file(dst_f)
                    src_h = _sha256_file(src_f)
                    oc_updates.append({
                        "file": rel,
                        "status": "up-to-date" if dst_h == src_h else "update-available",
                        "dst_hash": dst_h[:12],
                        "src_hash": src_h[:12],
                    })

        # Check installed kexts vs OCK_Files cache
        kext_updates: List[Dict[str, Any]] = []
        dst_kexts = os.path.join(self.efi_dir, "OC", "Kexts")
        cached_kexts: Dict[str, str] = {}
        if os.path.isdir(self.ock_dir):
            for prod in os.listdir(self.ock_dir):
                pdir = os.path.join(self.ock_dir, prod)
                if not os.path.isdir(pdir) or prod == "OpenCorePkg":
                    continue
                for item in os.listdir(pdir):
                    if item.lower().endswith(".kext"):
                        cached_kexts[item.lower()] = os.path.join(pdir, item)

        if os.path.isdir(dst_kexts):
            for kname in sorted(os.listdir(dst_kexts)):
                if not kname.lower().endswith(".kext"):
                    continue
                dst_k = os.path.join(dst_kexts, kname)
                src_k = cached_kexts.get(kname.lower())
                dst_ver = self._read_kext_version(dst_k)
                src_ver = self._read_kext_version(src_k) if src_k else ""
                status = "not-in-cache"
                if src_k:
                    status = "up-to-date" if (dst_ver and dst_ver == src_ver) else "update-available"
                kext_updates.append({
                    "kext": kname,
                    "installed_version": dst_ver or "?",
                    "cached_version": src_ver or "-",
                    "status": status,
                    "source_path": src_k or "",
                })

        return {
            "efi_dir": self.efi_dir,
            "cached_oc_version": self.get_cached_opencore_version(),
            "opencore_updates": oc_updates,
            "kext_updates": kext_updates,
            "pending_oc_count": sum(1 for x in oc_updates if x["status"] == "update-available"),
            "pending_kext_count": sum(1 for x in kext_updates if x["status"] == "update-available"),
        }

    def _read_kext_version(self, kext_path: Optional[str]) -> str:
        if not kext_path:
            return ""
        info_p = os.path.join(kext_path, "Contents", "Info.plist")
        if not os.path.isfile(info_p):
            return ""
        try:
            info = plistlib.load(open(info_p, "rb"))
            return str(info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "")
        except Exception:
            return ""

    def upgrade_opencore_and_kexts(
        self,
        upgrade_oc: bool = True,
        upgrade_kexts: bool = True,
        migrate_schema: bool = True,
    ) -> Dict[str, Any]:
        """Backup EFI, upgrade OpenCore binaries and/or cached kexts, and migrate config.plist."""
        if not self.efi_dir or not os.path.isdir(self.efi_dir):
            raise FileNotFoundError("No valid EFI folder loaded.")

        backup_dir = self.backup_efi(self.efi_dir, tag="pre_upgrade")
        check = self.check_efi_updates()
        upgraded_files: List[str] = []

        if upgrade_oc:
            src_oc_efi = os.path.join(self.ock_dir, "OpenCorePkg", "EFI")
            for item in check["opencore_updates"]:
                if item["status"] == "update-available":
                    src_f = os.path.join(src_oc_efi, item["file"])
                    dst_f = os.path.join(self.efi_dir, item["file"])
                    shutil.copy2(src_f, dst_f)
                    upgraded_files.append(item["file"])

        if upgrade_kexts:
            dst_kexts = os.path.join(self.efi_dir, "OC", "Kexts")
            for item in check["kext_updates"]:
                if item["status"] == "update-available" and item.get("source_path"):
                    dst_k = os.path.join(dst_kexts, item["kext"])
                    if os.path.isdir(dst_k):
                        shutil.rmtree(dst_k)
                    shutil.copytree(item["source_path"], dst_k)
                    upgraded_files.append(f"Kexts/{item['kext']} ({item['installed_version']} -> {item['cached_version']})")

        migration = None
        if migrate_schema and self.config_data:
            migration = self.sync_with_sample_schema(remove_obsolete=True)
            self.save_config(create_backup=False)

        return {
            "backup_dir": backup_dir,
            "upgraded_files": upgraded_files,
            "migration": migration,
            "validation": self.validate_config(self.config_path),
            "post_check": self.check_efi_updates(),
        }

    # ----- 6. Quirks Presets -----

    def apply_preset(self, preset_id: str) -> Dict[str, Any]:
        if preset_id not in QUIRKS_PRESETS:
            raise ValueError(f"Unknown preset: {preset_id}")
        if not self.config_data:
            raise ValueError("Load a config.plist first.")

        preset = QUIRKS_PRESETS[preset_id]
        changes: List[str] = []
        for path_key, values in preset.items():
            if "." not in path_key or not isinstance(values, dict):
                continue
            sec, sub = path_key.split(".", 1)
            target = self.config_data.setdefault(sec, {}).setdefault(sub, {})
            for k, v in values.items():
                old_v = target.get(k)
                if old_v != v:
                    target[k] = v
                    changes.append(f"{sec}.{sub}.{k}: {old_v} -> {v}")
        return {
            "preset_id": preset_id,
            "label": preset["label"],
            "changes": changes,
            "config": plist_to_jsonable(self.config_data),
        }

    # ----- 7. Config Diff Viewer -----

    def diff_configs(self, other_plist_path: str) -> Dict[str, Any]:
        if not self.config_data:
            raise ValueError("Load a primary config.plist first.")
        if not other_plist_path or not os.path.isfile(other_plist_path):
            raise FileNotFoundError(f"Comparison plist not found: {other_plist_path}")

        with open(other_plist_path, "rb") as f:
            other_data = plistlib.load(f)

        cur_xml = plistlib.dumps(self.config_data, sort_keys=True).decode("utf-8", errors="replace").splitlines()
        oth_xml = plistlib.dumps(other_data, sort_keys=True).decode("utf-8", errors="replace").splitlines()
        diff_lines = list(
            difflib.unified_diff(
                oth_xml,
                cur_xml,
                fromfile=os.path.basename(other_plist_path),
                tofile=os.path.basename(self.config_path or "current.plist"),
                lineterm="",
                n=2,
            )
        )
        added_lines = sum(1 for l in diff_lines if l.startswith("+") and not l.startswith("+++"))
        removed_lines = sum(1 for l in diff_lines if l.startswith("-") and not l.startswith("---"))
        return {
            "other_path": other_plist_path,
            "added_lines": added_lines,
            "removed_lines": removed_lines,
            "diff": "\n".join(diff_lines[:1500]),
            "truncated": len(diff_lines) > 1500,
        }

    # ----- 8. ESP (EFI System Partition) Manager & Backup/Deploy -----

    def list_esp_partitions(self) -> List[Dict[str, Any]]:
        """Detect GPT EFI System Partitions on Windows or macOS."""
        if os.name == "nt":
            ps = (
                "Get-Partition | Where-Object { $_.GptType -eq '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}' } "
                "| ForEach-Object { "
                "$d = Get-Disk -Number $_.DiskNumber -ErrorAction SilentlyContinue; "
                "[PSCustomObject]@{ "
                "DiskNumber=$_.DiskNumber; PartitionNumber=$_.PartitionNumber; "
                "DiskName=if($d){$d.FriendlyName}else{'Disk'}; "
                "SizeMB=[math]::Round($_.Size/1MB,1); "
                "DriveLetter=if($_.DriveLetter){[string]$_.DriveLetter}else{''} "
                "} } | ConvertTo-Json -Compress"
            )
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=15,
                )
                out = (proc.stdout or "").strip()
                if not out:
                    return []
                raw = json.loads(out)
                if isinstance(raw, dict):
                    raw = [raw]
                result = []
                for p in raw:
                    letter = str(p.get("DriveLetter") or "").strip()
                    mount_path = f"{letter}:\\" if letter else ""
                    has_oc = bool(mount_path and os.path.isfile(os.path.join(mount_path, "EFI", "OC", "config.plist")))
                    result.append({
                        "id": f"disk{p.get('DiskNumber')}p{p.get('PartitionNumber')}",
                        "disk_number": p.get("DiskNumber"),
                        "partition_number": p.get("PartitionNumber"),
                        "disk_name": str(p.get("DiskName") or "Disk"),
                        "size_mb": p.get("SizeMB", 0),
                        "mount_point": mount_path,
                        "mounted": bool(mount_path),
                        "has_opencore": has_oc,
                    })
                return result
            except Exception:
                return []
        elif platform.system() == "Darwin":
            try:
                proc = subprocess.run(["diskutil", "list", "-plist"], capture_output=True, timeout=10)
                data = plistlib.loads(proc.stdout)
                result = []
                for disk in data.get("AllDisksAndPartitions", []):
                    for part in disk.get("Partitions", []):
                        if part.get("Content") == "EFI":
                            mp = str(part.get("MountPoint") or "")
                            result.append({
                                "id": part.get("DeviceIdentifier", ""),
                                "disk_number": disk.get("DeviceIdentifier", ""),
                                "partition_number": part.get("DeviceIdentifier", ""),
                                "disk_name": part.get("VolumeName") or "EFI",
                                "size_mb": round((part.get("Size") or 0) / (1024 * 1024), 1),
                                "mount_point": mp,
                                "mounted": bool(mp),
                                "has_opencore": bool(mp and os.path.isfile(os.path.join(mp, "EFI", "OC", "config.plist"))),
                            })
                return result
            except Exception:
                return []
        return []

    def mount_esp(
        self,
        disk_number: Any,
        partition_number: Any,
        drive_letter: str = "S",
        device_id: str = "",
    ) -> Dict[str, Any]:
        """Mount a GPT EFI System Partition on Windows (Administrator) or macOS (diskutil + native auth prompt)."""
        if os.name == "nt":
            if disk_number is None or partition_number is None:
                return {"ok": False, "error": "Invalid disk_number or partition_number for Windows ESP mount."}
            letter = re.sub(r"[^A-Za-z]", "", drive_letter or "S").upper()[:1] or "S"
            ps = (
                f"Add-PartitionAccessPath -DiskNumber {int(disk_number)} "
                f"-PartitionNumber {int(partition_number)} -AccessPath '{letter}:\\'"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()
                hint = " (Jalankan OpCore-XHUB sebagai Administrator untuk mount ESP di Windows.)" if "Access" in err or "denied" in err.lower() else ""
                return {"ok": False, "error": err + hint}
            return {"ok": True, "mount_point": f"{letter}:\\"}

        if platform.system() == "Darwin":
            dev = str(device_id or partition_number or "").strip()
            if not re.fullmatch(r"disk\d+s\d+", dev):
                return {"ok": False, "error": f"Invalid macOS EFI device identifier: '{dev}' (expected e.g. disk0s1)."}

            # 1. Try direct diskutil mount (works without prompt on removable/USB drives)
            proc = subprocess.run(
                ["diskutil", "mount", dev],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=20,
            )
            if proc.returncode != 0:
                # 2. Fall back to native macOS administrator authorization dialog (Touch ID / Password)
                osa = subprocess.run(
                    ["osascript", "-e", f'do shell script "diskutil mount {dev}" with administrator privileges'],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=120,
                )
                if osa.returncode != 0:
                    err = (osa.stderr or osa.stdout or proc.stderr or proc.stdout or "").strip()
                    return {"ok": False, "error": err or f"Failed to mount {dev}."}

            # Read actual mount point via diskutil info -plist
            mp = ""
            try:
                info_p = subprocess.run(["diskutil", "info", "-plist", dev], capture_output=True, timeout=10)
                if info_p.returncode == 0 and info_p.stdout:
                    info = plistlib.loads(info_p.stdout)
                    mp = str(info.get("MountPoint") or "")
            except Exception:
                pass
            return {"ok": True, "mount_point": mp or f"/Volumes/EFI ({dev})", "device_id": dev}

        return {"ok": False, "error": "Unsupported OS for automated mount."}

    def backup_efi(self, source_efi_dir: str, tag: str = "manual") -> str:
        """Create a timestamped backup copy of an EFI folder under Saved/EFI_Backups/."""
        if not source_efi_dir or not os.path.isdir(source_efi_dir):
            raise FileNotFoundError(f"EFI directory not found: {source_efi_dir}")
        os.makedirs(self.backups_dir, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = os.path.join(self.backups_dir, f"EFI_{tag}_{ts}")
        shutil.copytree(source_efi_dir, dest)
        return dest

    def deploy_efi_to_target(self, source_efi_dir: str, target_mount_or_dir: str) -> Dict[str, Any]:
        """Backup target EFI (if exists) and deploy source EFI safely."""
        if not os.path.isdir(source_efi_dir):
            raise FileNotFoundError(f"Source EFI not found: {source_efi_dir}")
        target_efi = (
            target_mount_or_dir
            if os.path.basename(target_mount_or_dir.rstrip("\\/")).upper() == "EFI"
            else os.path.join(target_mount_or_dir, "EFI")
        )
        backup_path = ""
        if os.path.isdir(target_efi):
            backup_path = self.backup_efi(target_efi, tag="target_before_deploy")
            shutil.rmtree(target_efi)
        shutil.copytree(source_efi_dir, target_efi)
        return {
            "ok": True,
            "deployed_to": target_efi,
            "backup_path": backup_path,
        }

    # ----- State Snapshot for Web UI -----

    def get_state(self) -> Dict[str, Any]:
        return {
            "config_path": self.config_path,
            "efi_dir": self.efi_dir,
            "loaded": bool(self.config_data),
            "ocvalidate_available": bool(self.get_ocvalidate_path()),
            "sample_plist_available": bool(self.get_sample_plist_path()),
            "cached_oc_version": self.get_cached_opencore_version(),
            "config": plist_to_jsonable(self.config_data) if self.config_data else {},
            "validation": self.last_validation,
            "audit": self.last_audit,
            "presets": [
                {"id": k, "label": v["label"], "description": v["description"]}
                for k, v in QUIRKS_PRESETS.items()
            ],
        }
