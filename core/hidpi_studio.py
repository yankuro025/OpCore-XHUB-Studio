"""
HiDPI Display Studio (one-key-hidpi native generator).

Detects connected displays on macOS via IORegistry (`DisplayVendorID` / `DisplayProductID`),
computes scaled HiDPI `scale-resolutions` (1x + 2x pairs), embeds native Apple Display Icon
metadata (Pro Display XDR, Studio Display, iMac, MacBook Pro, MacBook Air), and exports
ready-to-install `/Library/Displays/Contents/Resources/Overrides/` plist + install/uninstall
helper scripts. Zero external dependencies (Python stdlib only).
"""

from __future__ import annotations

import base64
import plistlib
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DISPLAY_ICON_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "pro_display_xdr",
        "label": "Apple Pro Display XDR",
        "display_product_name": "Pro Display XDR",
        "icon_path": "/System/Library/Displays/Contents/Resources/Overrides/DisplayVendorID-610/DisplayProductID-ae2f.icns",
        "fallback_icon": "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/com.apple.pro-display-xdr.icns",
        "resolution_icon": "/System/Library/Displays/Contents/Resources/Overrides/DisplayVendorID-610/DisplayProductID-ae2f.tiff",
        "default_res_coords": {"x": 20, "y": 14, "w": 216, "h": 122},
    },
    {
        "id": "studio_display",
        "label": "Apple Studio Display",
        "display_product_name": "Studio Display",
        "icon_path": "/System/Library/Displays/Contents/Resources/Overrides/DisplayVendorID-610/DisplayProductID-ae36.icns",
        "fallback_icon": "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/com.apple.studio-display.icns",
        "resolution_icon": "/System/Library/Displays/Contents/Resources/Overrides/DisplayVendorID-610/DisplayProductID-ae36.tiff",
        "default_res_coords": {"x": 20, "y": 14, "w": 216, "h": 122},
    },
    {
        "id": "imac",
        "label": "Apple iMac Display",
        "display_product_name": "iMac",
        "icon_path": "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/com.apple.imac-2021-silver.icns",
        "fallback_icon": "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/com.apple.imac-unibody-27.icns",
        "resolution_icon": "",
        "default_res_coords": {"x": 22, "y": 18, "w": 212, "h": 120},
    },
    {
        "id": "macbook_pro",
        "label": "MacBook Pro Built-in Retina",
        "display_product_name": "Color LCD",
        "icon_path": "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/com.apple.macbookpro-16-2021-space-gray.icns",
        "fallback_icon": "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/com.apple.macbookpro-15-retina-display.icns",
        "resolution_icon": "",
        "default_res_coords": {"x": 38, "y": 30, "w": 180, "h": 112},
    },
    {
        "id": "none",
        "label": "Default (No Custom Icon)",
        "display_product_name": "",
        "icon_path": "",
        "fallback_icon": "",
        "resolution_icon": "",
        "default_res_coords": {},
    },
]

RESOLUTION_PRESETS: Dict[str, Dict[str, Any]] = {
    "1080p": {
        "label": "1080p (1920x1080) — 16:9",
        "resolutions": [(1920, 1080), (1600, 900), (1440, 810), (1280, 720)],
    },
    "1440p": {
        "label": "2K / QHD (2560x1440) — 16:9 (Recommended for 27\" 1440p)",
        "resolutions": [(2560, 1440), (2048, 1152), (1920, 1080), (1600, 900), (1280, 720)],
    },
    "4k": {
        "label": "4K / UHD (3840x2160) — 16:9",
        "resolutions": [(3840, 2160), (3008, 1692), (2560, 1440), (1920, 1080)],
    },
    "ultrawide_1440": {
        "label": "Ultrawide QHD (3440x1440) — 21:9",
        "resolutions": [(3440, 1440), (2560, 1080), (2293, 960), (1720, 720)],
    },
    "16_10_laptop": {
        "label": "16:10 Laptop (1920x1200 / 2560x1600)",
        "resolutions": [(2560, 1600), (1920, 1200), (1680, 1050), (1440, 900), (1280, 800)],
    },
}


def _parse_hex_id(raw: Any) -> int:
    if isinstance(raw, int):
        return raw & 0xFFFF
    s = str(raw or "").strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    return int(s, 16) & 0xFFFF


def detect_macos_displays() -> List[Dict[str, Any]]:
    """Detect connected displays on macOS via `ioreg -lw0 -r -c IODisplayConnect -a`."""
    if sys.platform != "darwin":
        return []
    displays: List[Dict[str, Any]] = []
    try:
        proc = subprocess.run(
            ["ioreg", "-r", "-c", "IODisplayConnect", "-d", "2", "-a"],
            capture_output=True,
            timeout=8,
        )
        if proc.returncode != 0 or not proc.stdout:
            return []
        entries = plistlib.loads(proc.stdout)
    except Exception:
        return []

    def _walk(node: Dict[str, Any]) -> None:
        vid = node.get("DisplayVendorID")
        pid = node.get("DisplayProductID")
        if isinstance(vid, int) and isinstance(pid, int) and vid > 0:
            names = node.get("DisplayProductName") or {}
            name = ""
            if isinstance(names, dict):
                name = str(names.get("en_US") or next(iter(names.values()), "") or "").strip()
            elif isinstance(names, str):
                name = names.strip()
            edid = node.get("IODisplayEDID")
            edid_hex = edid.hex() if isinstance(edid, (bytes, bytearray)) else ""
            displays.append({
                "name": name or f"Display {vid:04x}:{pid:04x}",
                "vendor_id": vid,
                "product_id": pid,
                "vendor_hex": f"{vid:x}",
                "product_hex": f"{pid:x}",
                "edid_present": bool(edid_hex),
                "edid_len": len(edid) if isinstance(edid, (bytes, bytearray)) else 0,
            })
        for child in node.get("IORegistryEntryChildren") or []:
            if isinstance(child, dict):
                _walk(child)

    for item in entries if isinstance(entries, list) else []:
        if isinstance(item, dict):
            _walk(item)

    # Deduplicate by (vendor_id, product_id)
    seen = set()
    unique: List[Dict[str, Any]] = []
    for d in displays:
        key = (d["vendor_id"], d["product_id"])
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def encode_scale_resolution(width: int, height: int, hidpi: bool = True) -> bytes:
    """Encode a macOS `scale-resolutions` entry (16-byte struct for HiDPI, 8-byte for 1x)."""
    if hidpi:
        # 2x scaled framebuffer + HiDPI flags (0x00000001, 0x00200000)
        return struct.pack(">IIII", int(width * 2), int(height * 2), 0x00000001, 0x00200000)
    return struct.pack(">II", int(width), int(height))


def parse_custom_resolutions(raw_text: str) -> List[Tuple[int, int]]:
    out: List[Tuple[int, int]] = []
    for tok in str(raw_text or "").replace(";", ",").replace("\n", ",").split(","):
        t = tok.strip().lower().replace("×", "x")
        if "x" not in t:
            continue
        parts = t.split("x", 1)
        try:
            w, h = int(parts[0].strip()), int(parts[1].strip())
            if 640 <= w <= 7680 and 480 <= h <= 4320:
                out.append((w, h))
        except ValueError:
            continue
    return out


def generate_hidpi_override(
    vendor_id: Any,
    product_id: Any,
    preset_id: str = "1440p",
    custom_resolutions: str = "",
    icon_preset_id: str = "pro_display_xdr",
    display_name: str = "",
) -> Dict[str, Any]:
    """Generate DisplayProductID-xxxx override plist + install/uninstall commands."""
    vid = _parse_hex_id(vendor_id)
    pid = _parse_hex_id(product_id)
    if vid <= 0 or pid <= 0:
        raise ValueError("Vendor ID dan Product ID harus berupa angka hex valid (contoh: 30ae dan 67c5).")

    res_list = parse_custom_resolutions(custom_resolutions)
    if not res_list:
        preset = RESOLUTION_PRESETS.get(preset_id) or RESOLUTION_PRESETS["1440p"]
        res_list = list(preset["resolutions"])

    scale_entries: List[bytes] = []
    seen_res = set()
    for w, h in res_list:
        if (w, h) in seen_res:
            continue
        seen_res.add((w, h))
        scale_entries.append(encode_scale_resolution(w, h, hidpi=True))
        scale_entries.append(encode_scale_resolution(w, h, hidpi=False))

    icon_preset = next((p for p in DISPLAY_ICON_PRESETS if p["id"] == icon_preset_id), DISPLAY_ICON_PRESETS[0])
    final_name = (display_name or "").strip() or icon_preset.get("display_product_name") or f"HiDPI Display {vid:x}:{pid:x}"

    plist_obj: Dict[str, Any] = {
        "DisplayProductID": pid,
        "DisplayVendorID": vid,
        "DisplayProductName": final_name,
        "scale-resolutions": scale_entries,
    }
    if icon_preset.get("icon_path"):
        plist_obj["display-icon"] = icon_preset["icon_path"]
        coords = icon_preset.get("default_res_coords") or {}
        if coords:
            plist_obj["display-resolution-preview-icon"] = icon_preset.get("resolution_icon") or icon_preset["icon_path"]
            plist_obj["resolution-preview-x"] = int(coords["x"])
            plist_obj["resolution-preview-y"] = int(coords["y"])
            plist_obj["resolution-preview-width"] = int(coords["w"])
            plist_obj["resolution-preview-height"] = int(coords["h"])

    plist_xml = plistlib.dumps(plist_obj, fmt=plistlib.FMT_XML, sort_keys=False).decode("utf-8")
    vendor_dir = f"DisplayVendorID-{vid:x}"
    product_file = f"DisplayProductID-{pid:x}"
    target_dir = f"/Library/Displays/Contents/Resources/Overrides/{vendor_dir}"
    target_path = f"{target_dir}/{product_file}"

    install_sh = (
        "#!/bin/bash\n"
        "set -e\n"
        f'TARGET_DIR="{target_dir}"\n'
        f'TARGET_FILE="{target_path}"\n'
        'sudo mkdir -p "$TARGET_DIR"\n'
        'if [ -f "$TARGET_FILE" ]; then\n'
        '  sudo cp "$TARGET_FILE" "${TARGET_FILE}.bak"\n'
        'fi\n'
        f'sudo cp "$(dirname "$0")/{product_file}" "$TARGET_FILE"\n'
        'sudo chmod 644 "$TARGET_FILE"\n'
        'sudo defaults write /Library/Preferences/com.apple.windowserver DisplayResolutionEnabled -bool true\n'
        'echo "Installed HiDPI override -> $TARGET_FILE. Reboot macOS to apply!"\n'
    )
    uninstall_sh = (
        "#!/bin/bash\n"
        "set -e\n"
        f'TARGET_FILE="{target_path}"\n'
        'if [ -f "${TARGET_FILE}.bak" ]; then\n'
        '  sudo mv "${TARGET_FILE}.bak" "$TARGET_FILE"\n'
        'else\n'
        '  sudo rm -f "$TARGET_FILE"\n'
        'fi\n'
        'echo "Removed HiDPI override -> $TARGET_FILE. Reboot macOS to restore default."\n'
    )

    return {
        "vendor_id": vid,
        "product_id": pid,
        "vendor_hex": f"{vid:x}",
        "product_hex": f"{pid:x}",
        "vendor_dir": vendor_dir,
        "product_file": product_file,
        "target_path": target_path,
        "display_name": final_name,
        "icon_preset": icon_preset["id"],
        "resolutions": [f"{w}x{h}" for w, h in res_list],
        "plist_xml": plist_xml,
        "install_sh": install_sh,
        "uninstall_sh": uninstall_sh,
    }


def export_hidpi_bundle(output_dir: Path, payload: Dict[str, Any]) -> Dict[str, str]:
    out_dir = Path(output_dir) / payload["vendor_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    plist_path = out_dir / payload["product_file"]
    install_path = out_dir / "install_hidpi.command"
    uninstall_path = out_dir / "uninstall_hidpi.command"

    plist_path.write_text(payload["plist_xml"], encoding="utf-8")
    install_path.write_text(payload["install_sh"], encoding="utf-8")
    uninstall_path.write_text(payload["uninstall_sh"], encoding="utf-8")
    try:
        install_path.chmod(0o755)
        uninstall_path.chmod(0o755)
    except OSError:
        pass

    return {
        "output_dir": str(out_dir),
        "plist_path": str(plist_path),
        "install_script": str(install_path),
        "uninstall_script": str(uninstall_path),
    }


class HiDPIStudioState:
    def __init__(self, results_dir: Path) -> None:
        self.results_dir = Path(results_dir) / "HiDPI"
        self.detected_displays: List[Dict[str, Any]] = []
        self.last_generated: Optional[Dict[str, Any]] = None

    def scan_displays(self) -> List[Dict[str, Any]]:
        self.detected_displays = detect_macos_displays()
        return self.detected_displays

    def get_state(self) -> Dict[str, Any]:
        if sys.platform == "darwin" and not self.detected_displays:
            self.detected_displays = detect_macos_displays()
        return {
            "platform": sys.platform,
            "displays": self.detected_displays,
            "icon_presets": [{"id": p["id"], "label": p["label"], "display_product_name": p["display_product_name"]} for p in DISPLAY_ICON_PRESETS],
            "resolution_presets": [{"id": k, "label": v["label"], "resolutions": [f"{w}x{h}" for w, h in v["resolutions"]]} for k, v in RESOLUTION_PRESETS.items()],
            "last_generated": self.last_generated,
        }
