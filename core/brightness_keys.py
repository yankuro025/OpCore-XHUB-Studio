#!/usr/bin/env python3
"""
Fn Brightness Keys Manual SSDT Studio for OpCore-XHUB Studio.

Supports all 3 Hackintosh laptop brightness key paths + ACPIDebug helper:
  1. `ec_qxx`: ACPI Embedded Controller Query (_Qxx -> XQxx) with Notify(PS2K, 0x0405/0x0406)
  2. `dell_brt6`: Dell Video BRT6 -> BRTX hook calling Notify(PS2K, 0x0405/0x0406)
  3. `ps2_map`: VoodooPS2Keyboard RMCF -> Custom ADB Map (live-captured scan codes -> 6b/71)
  4. `acpidebug_helper`: Temporary RMDT.PUSH("_Qxx") instrumentation SSDT to trace EC queries on macOS

Also provides live Windows hardware keyboard scan-code capture via built-in ctypes
WH_KEYBOARD_LL + WMI WmiMonitorBrightness delta detection (zero third-party deps).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import ctypes
from ctypes import wintypes
import json
import os
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core import xhub_engine as xhub


@dataclass
class BrightnessCandidate:
    method: str  # e.g. "_Q11", "_Q12", "BRT6"
    parent_path: str  # e.g. "\_SB_.PCI0.LPCB.EC0"
    full_path: str
    direction: str  # "down" | "up" | "both" | "unknown"
    score: int
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BrightnessKeyConfig:
    enabled: bool = False  # Opt-in for laptop manual SSDT builds
    mode: str = "ec_qxx"  # "ec_qxx" | "dell_brt6" | "ps2_map"
    ec_path: str = r"\_SB_.PCI0.LPCB.EC0"
    ps2k_path: str = r"\_SB_.PCI0.LPCB.PS2K"
    igpu_path: str = r"\_SB_.PCI0.IGPU"
    down_method: str = "_Q11"  # 4-char _Qxx name
    up_method: str = "_Q12"  # 4-char _Qxx name
    notify_scheme: str = "0405_0406"  # "0405_0406" | "0205_0206" | "0366_0365"
    down_scancode: str = "e04c"  # PS/2 Set-1 make code (e.g. e04c, e005)
    up_scancode: str = "e054"  # PS/2 Set-1 make code (e.g. e054, e006)
    adb_scheme: str = "6b_71"  # "6b_71" (F14/F15) | "91_90" (legacy NX)
    darwin_check: str = "osi"  # "osi" | "osdw"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _norm_asl_path(raw: str) -> str:
    if not raw or not raw.strip():
        return ""
    s = raw.strip().replace("/", ".")
    parts = [xhub.norm_seg(re.sub(r"[^A-Za-z0-9_]", "", p).upper()) for p in s.lstrip("\\").split(".") if p.strip()]
    parts = [p for p in parts if p]
    return ("\\" + ".".join(parts)) if parts else ""


def _base_patch_path(asl_path: str) -> str:
    segs = [s.rstrip("_") for s in asl_path.lstrip("\\").split(".") if s]
    return ("\\" + ".".join(segs)) if segs else ""


def _valid_4char_method(name: str, default: str = "_Q11") -> str:
    clean = re.sub(r"[^A-Za-z0-9_]", "", (name or "").strip()).upper()
    if not clean:
        return default
    if re.match(r"^[0-9A-F]{2}$", clean):
        clean = "_Q" + clean
    elif re.match(r"^Q[0-9A-F]{2}$", clean):
        clean = "_" + clean
    return clean[:4].ljust(4, "_")


def _norm_scancode(raw: str, fallback: str) -> str:
    clean = re.sub(r"[^0-9a-fA-F]", "", (raw or "").strip()).lower()
    if not clean:
        return fallback
    return clean[:4]


# ---------------------------------------------------------------------------
# 1. DSDT / SSDT Scanner for EC, PS2K, IGPU, _Qxx, and BRT6
# ---------------------------------------------------------------------------

def scan_dsdt_brightness_paths(
    acpi_sources: Sequence[Tuple[str, str]],
) -> Dict[str, Any]:
    """
    Scan decompiled DSDT/SSDT sources to discover:
      - ec_paths (PNP0C09 or EC/EC0/H_EC/ECDV)
      - ps2k_paths (PNP0303 or PS2K/KBC0/KBD0)
      - igpu_paths (IGPU/GFX0/VID)
      - candidates: scored list of _Qxx / BRT6 methods with Down/Up hints
      - has_brightnesskeys_support: whether standard 0x86/0x87 ACPI Video notifications exist
    """
    ec_paths: List[str] = []
    ps2k_paths: List[str] = []
    igpu_paths: List[str] = []
    candidates: List[BrightnessCandidate] = []
    ec_all_qxx: List[Dict[str, str]] = []
    seen_methods: set = set()

    for _, raw_src in acpi_sources:
        if not raw_src or not raw_src.strip():
            continue
        # Length-preserving mask keeps string/comment offsets 1:1 aligned with raw_src
        masked = xhub._MASK_RE.sub(lambda m: " " * len(m.group(0)), raw_src)
        tree = xhub.parse_tree(masked)
        xhub.resolve(tree, "\\")

        for node in xhub.walk(tree):
            if node.kind == "Device" and node.path:
                _, _, leaf = node.path.rpartition(".")
                leaf_u = leaf.rstrip("_").upper()
                body_head = xhub.own_text(node, raw_src)[:600]

                if '"PNP0C09"' in body_head or leaf_u in ("EC0", "EC", "H_EC", "ECDV"):
                    node_body = masked[node.open : node.close]
                    sta_m = re.search(r"\bMethod\s*\(\s*_STA\b[^{]*\{([^}]{0,400})\}", node_body, re.I | re.S)
                    is_disabled_ec = False
                    if sta_m and not re.search(r"\b(If|Else|Switch)\b", sta_m.group(1), re.I):
                        rets = re.findall(r"\bReturn\s*\(\s*([^)]+)\s*\)", sta_m.group(1), re.I)
                        if rets and all(r.strip().upper() in ("ZERO", "0", "0X0", "0X00") for r in rets):
                            is_disabled_ec = True
                    if not is_disabled_ec and node.path not in ec_paths:
                        ec_paths.append(node.path)

                if '"PNP0303"' in body_head or leaf_u in ("PS2K", "KBC0", "KBD0"):
                    if node.path not in ps2k_paths:
                        ps2k_paths.append(node.path)

                if leaf_u in ("IGPU", "GFX0", "VID", "VGA") and node.path.count(".") >= 2:
                    if node.path not in igpu_paths:
                        igpu_paths.append(node.path)

            # Inspect Method (_Qxx) and Method (BRT6)
            m_q = re.match(r"^\s*Method\s*\(\s*(_Q[0-9A-F]{2}|BRT6)\b", node.header, re.I)
            if not m_q:
                continue
            mname = m_q.group(1).upper()
            parent_p = node.parent.path if (node.parent and node.parent.path) else ""
            if not parent_p:
                continue
            full_p = f"{parent_p}.{mname}"
            if full_p in seen_methods:
                continue
            seen_methods.add(full_p)

            mbody = masked[node.open : node.close]
            mbody_u = mbody.upper()

            if mname.startswith("_Q"):
                ec_all_qxx.append({"method": mname, "parent_path": parent_p, "full_path": full_p})

            score = 0
            direction = "unknown"
            reasons: List[str] = []

            if mname == "BRT6":
                score += 95
                direction = "both"
                reasons.append("Dell BRT6 brightness handler")

            # Standard ACPI Video Notifications: 0x86 (Up), 0x87 (Down), 0x88 (Cycle)
            has_86 = bool(re.search(r"Notify\s*\([^)]*,\s*0x86\b", mbody, re.I))
            has_87 = bool(re.search(r"Notify\s*\([^)]*,\s*0x87\b", mbody, re.I))
            if has_86 and not has_87:
                score += 90
                direction = "up"
                reasons.append("Notify(..., 0x86) = Brightness Up")
            elif has_87 and not has_86:
                score += 90
                direction = "down"
                reasons.append("Notify(..., 0x87) = Brightness Down")
            elif has_86 and has_87:
                score += 80
                direction = "both"
                reasons.append("Notify 0x86 & 0x87")

            # VoodooPS2 pre-patched or OEM brightness tokens
            if re.search(r"0x0405|0x0205|0x0366", mbody_u):
                score += 75
                direction = "down"
                reasons.append("PS2K Brightness Down code")
            if re.search(r"0x0406|0x0206|0x0365", mbody_u):
                score += 75
                direction = "up"
                reasons.append("PS2K Brightness Up code")

            if any(tok in mbody_u for tok in ("BRT6", "BRTN", "VBRI", "SBRI", "BCLP", "_BCM", "_BQC")):
                score += 45
                reasons.append("References brightness/backlight register")
            if any(tok in mbody_u for tok in ("EV4", "WMID", "NEVT", "QMOD", "ATKD", "VPC0")):
                score += 20
                reasons.append("OEM WMI/Hotkey dispatcher")

            if score > 0:
                candidates.append(
                    BrightnessCandidate(
                        method=mname,
                        parent_path=parent_p,
                        full_path=full_p,
                        direction=direction,
                        score=score,
                        reason="; ".join(reasons),
                    )
                )

    candidates.sort(key=lambda c: (-c.score, c.method))

    # Pick defaults cleanly
    suggested_ec = ec_paths[0] if ec_paths else r"\_SB_.PCI0.LPCB.EC0"
    suggested_ps2k = ps2k_paths[0] if ps2k_paths else r"\_SB_.PCI0.LPCB.PS2K"
    suggested_igpu = igpu_paths[0] if igpu_paths else r"\_SB_.PCI0.IGPU"

    has_brt6 = any(c.method == "BRT6" for c in candidates)
    down_cand = next((c for c in candidates if c.direction == "down" and c.method.startswith("_Q")), None)
    up_cand = next((c for c in candidates if c.direction == "up" and c.method.startswith("_Q")), None)

    suggested_mode = "dell_brt6" if has_brt6 and not (down_cand and up_cand) else "ec_qxx"
    return {
        "dsdt_loaded": bool(acpi_sources),
        "ec_paths": ec_paths,
        "ps2k_paths": ps2k_paths,
        "igpu_paths": igpu_paths,
        "suggested_ec": (down_cand.parent_path if down_cand else None) or suggested_ec,
        "suggested_ps2k": suggested_ps2k,
        "suggested_igpu": suggested_igpu,
        "suggested_mode": suggested_mode,
        "suggested_down": down_cand.method if down_cand else "_Q11",
        "suggested_up": up_cand.method if up_cand else "_Q12",
        "candidates": [c.to_dict() for c in candidates],
        "all_ec_qxx": sorted(ec_all_qxx, key=lambda x: x["method"]),
        "has_standard_0x86_0x87": any("0x86" in c.reason or "0x87" in c.reason for c in candidates),
    }


# ---------------------------------------------------------------------------
# 2. Live Keyboard Scan-Code Capture (Windows WH_KEYBOARD_LL + WMI Brightness)
# ---------------------------------------------------------------------------

def _read_wmi_brightness_windows() -> Optional[int]:
    """Read current panel brightness (0-100) via Windows WmiMonitorBrightness."""
    if os.name != "nt":
        return None
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue | Select-Object -First 1).CurrentBrightness",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        txt = (proc.stdout or "").strip()
        if txt.isdigit():
            return int(txt)
    except Exception:
        pass
    return None


def capture_live_key_windows(timeout_sec: float = 8.0) -> Dict[str, Any]:
    """
    Listen directly for the next hardware keypress on Windows via WH_KEYBOARD_LL,
    returning exact PS/2 Set-1 Scan Code (including e0XX extended prefix) and VK code.
    Also compares WMI WmiMonitorBrightness before/after to detect firmware-intercepted EC queries!
    """
    if os.name != "nt":
        return {
            "ok": False,
            "path_detected": "unsupported_os",
            "message": "Live Win32 hardware scan-code hook hanya tersedia di Windows; gunakan Browser Key Capture atau DSDT Scan.",
        }

    wmi_before = _read_wmi_brightness_windows()
    captured: Dict[str, Any] = {}

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    WH_KEYBOARD_LL = 13
    WM_KEYDOWN = 0x0100
    WM_SYSKEYDOWN = 0x0104
    LLKHF_EXTENDED = 0x01

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

    def _low_level_handler(nCode: int, wParam: int, lParam: int) -> int:
        if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN) and not captured:
            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            vk = int(kb.vkCode)
            sc = int(kb.scanCode) & 0xFF
            is_ext = bool(kb.flags & LLKHF_EXTENDED)
            # Ignore standalone modifier keys (Shift, Ctrl, Alt, Win) while waiting for actual key
            if vk not in (0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C):
                ps2_hex = f"e0{sc:02x}" if is_ext else f"{sc:02x}"
                captured.update({
                    "vk_code": vk,
                    "vk_hex": f"0x{vk:02X}",
                    "scan_code": sc,
                    "extended": is_ext,
                    "ps2_scancode": ps2_hex,
                })
                user32.PostQuitMessage(0)
        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    cb = HOOKPROC(_low_level_handler)
    hmod = kernel32.GetModuleHandleW(None)
    hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, cb, hmod, 0)
    if not hook:
        return {
            "ok": False,
            "path_detected": "hook_error",
            "message": "Gagal memasang Win32 WH_KEYBOARD_LL hook.",
        }

    try:
        msg = wintypes.MSG()
        deadline = time.monotonic() + max(1.0, min(timeout_sec, 15.0))
        while time.monotonic() < deadline and not captured:
            # Pump Win32 message queue non-blockingly so hook callbacks fire promptly
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0012:  # WM_QUIT
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if captured:
                break
            # Check early if WMI brightness changed without any PS/2 scan code!
            time.sleep(0.08)
            wmi_now = _read_wmi_brightness_windows()
            if wmi_before is not None and wmi_now is not None and wmi_now != wmi_before:
                delta = wmi_now - wmi_before
                direction = "up" if delta > 0 else "down"
                return {
                    "ok": True,
                    "path_detected": "acpi_ec",
                    "direction": direction,
                    "wmi_before": wmi_before,
                    "wmi_after": wmi_now,
                    "ps2_scancode": "",
                    "message": (
                        f"Jalur ACPI EC Firmware terdeteksi! Brightness berubah {wmi_before}% -> {wmi_now}% "
                        f"({direction.upper()}) tanpa mengirim PS/2 scan code. Gunakan mode EC Query (_Qxx -> XQxx)."
                    ),
                }
    finally:
        user32.UnhookWindowsHookEx(hook)

    wmi_after = _read_wmi_brightness_windows()
    if captured:
        direction = "unknown"
        if wmi_before is not None and wmi_after is not None and wmi_after != wmi_before:
            direction = "up" if wmi_after > wmi_before else "down"
        return {
            "ok": True,
            "path_detected": "ps2_scancode",
            "direction": direction,
            "wmi_before": wmi_before,
            "wmi_after": wmi_after,
            "message": (
                f"PS/2 Scan Code tertangkap: {captured['ps2_scancode']} (VK {captured['vk_hex']}). "
                f"Cocok untuk mode PS/2 Custom ADB Map (VoodooPS2Keyboard)."
            ),
            **captured,
        }

    return {
        "ok": False,
        "path_detected": "timeout",
        "wmi_before": wmi_before,
        "wmi_after": wmi_after,
        "message": (
            "Timeout: tidak ada scan code PS/2 maupun perubahan WMI brightness terdeteksi "
            "(pada Desktop atau PC tanpa panel internal, gunakan mode EC / DSDT Scan manual)."
        ),
    }


# ---------------------------------------------------------------------------
# 3. SSDT DSL & OpenCore ACPI->Patch Generators
# ---------------------------------------------------------------------------

def _cond(darwin_check: str) -> str:
    return "OSDW ()" if darwin_check == "osdw" else '_OSI ("Darwin")'


def _notify_codes(scheme: str) -> Tuple[str, str]:
    if scheme == "0205_0206":
        return "0x0205", "0x0206"
    if scheme == "0366_0365":
        return "0x0366", "0x0365"
    return "0x0405", "0x0406"


def generate_brightness_dsl(
    cfg: BrightnessKeyConfig,
    oem_id: str = "OCXH",
    table_id: str = "BKEY",
) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Generate compilable ASL SSDT source + matching OpenCore ACPI->Patch binary renames.
    Returns (dsl_text, rename_patches).
    """
    safe_oem = re.sub(r"[^A-Za-z0-9]", "", oem_id)[:6] or "OCXH"
    safe_tbl = re.sub(r"[^A-Za-z0-9]", "", table_id)[:8] or "BKEY"
    cond = _cond(cfg.darwin_check)
    use_osdw = cfg.darwin_check == "osdw"

    ec_path = _norm_asl_path(cfg.ec_path) or r"\_SB_.PCI0.LPCB.EC0"
    ps2k_path = _norm_asl_path(cfg.ps2k_path) or r"\_SB_.PCI0.LPCB.PS2K"
    igpu_path = _norm_asl_path(cfg.igpu_path) or r"\_SB_.PCI0.IGPU"
    down_code, up_code = _notify_codes(cfg.notify_scheme)

    renames: List[Dict[str, Any]] = []
    lines: List[str] = [
        "/*",
        f" * SSDT-BKEY - Manual Fn Brightness Keys SSDT ({cfg.mode})",
        " * Generated by OpCore XHUB Studio (OS-aware: Windows/Linux untouched)",
        " */",
        f'DefinitionBlock ("", "SSDT", 2, "{safe_oem}", "{safe_tbl}", 0x00000000)',
        "{",
    ]
    if use_osdw:
        lines.append("    External (OSDW, MethodObj)")

    if cfg.mode == "ec_qxx":
        m_down = _valid_4char_method(cfg.down_method, "_Q11")
        m_up = _valid_4char_method(cfg.up_method, "_Q12")
        x_down = "X" + m_down[1:] if m_down.startswith("_") else ("X" + m_down[:3])
        x_up = "X" + m_up[1:] if m_up.startswith("_") else ("X" + m_up[:3])

        lines.extend([
            f"    External ({ec_path.lstrip(chr(92))}, DeviceObj)",
            f"    External ({ps2k_path.lstrip(chr(92))}, DeviceObj)",
            f"    External ({ec_path.lstrip(chr(92))}.{x_down}, MethodObj)",
            f"    External ({ec_path.lstrip(chr(92))}.{x_up}, MethodObj)",
            "",
            f"    Scope ({ec_path})",
            "    {",
            f"        Method ({m_down}, 0, NotSerialized) // Brightness Down -> {down_code}",
            "        {",
            f"            If ({cond})",
            "            {",
            f"                Notify ({ps2k_path}, {down_code})",
            "            }",
            "            Else",
            "            {",
            f"                {x_down} ()",
            "            }",
            "        }",
            "",
            f"        Method ({m_up}, 0, NotSerialized) // Brightness Up -> {up_code}",
            "        {",
            f"            If ({cond})",
            "            {",
            f"                Notify ({ps2k_path}, {up_code})",
            "            }",
            "            Else",
            "            {",
            f"                {x_up} ()",
            "            }",
            "        }",
            "    }",
        ])

        ec_base = _base_patch_path(ec_path)
        for label, orig_m, ren_m in (("Brightness Down", m_down, x_down), ("Brightness Up", m_up, x_up)):
            renames.append({
                "Base": ec_base,
                "BaseSkip": 0,
                "Comment": f"Fn {label}: {orig_m} to {ren_m}",
                "Count": 1,
                "Enabled": True,
                "Find": orig_m.encode("ascii"),
                "Limit": 0,
                "Mask": b"",
                "OemTableId": b"",
                "Replace": ren_m.encode("ascii"),
                "ReplaceMask": b"",
                "Skip": 0,
                "TableLength": 0,
                "TableSignature": b"DSDT",
            })

    elif cfg.mode == "dell_brt6":
        lines.extend([
            f"    External ({igpu_path.lstrip(chr(92))}, DeviceObj)",
            f"    External ({ps2k_path.lstrip(chr(92))}, DeviceObj)",
            f"    External ({igpu_path.lstrip(chr(92))}.BRTX, MethodObj)",
            "",
            f"    Scope ({igpu_path})",
            "    {",
            "        Method (BRT6, 2, NotSerialized)",
            "        {",
            f"            If ({cond})",
            "            {",
            "                If (LEqual (Arg0, One))",
            "                {",
            f"                    Notify ({ps2k_path}, {up_code})",
            "                }",
            "                If (LAnd (Arg0, 0x02))",
            "                {",
            f"                    Notify ({ps2k_path}, {down_code})",
            "                }",
            "            }",
            "            Else",
            "            {",
            "                BRTX (Arg0, Arg1)",
            "            }",
            "        }",
            "    }",
        ])
        renames.append({
            "Base": "",
            "BaseSkip": 0,
            "Comment": "Dell Fn Brightness: BRT6 to BRTX",
            "Count": 0,
            "Enabled": True,
            "Find": b"\x14\x00\x42\x52\x54\x36\x02",  # Method (BRT6, 2) exact header pattern fallback? Use BRT6\x02:
            "Limit": 0,
            "Mask": b"",
            "OemTableId": b"",
            "Replace": b"\x14\x00\x42\x52\x54\x58\x02",
            "ReplaceMask": b"",
            "Skip": 0,
            "TableLength": 0,
            "TableSignature": b"DSDT",
        })
        # Safer universal 5-byte pattern: "BRT6" + 0x02 (2-arg method)
        renames[-1]["Find"] = b"BRT6\x02"
        renames[-1]["Replace"] = b"BRTX\x02"

    elif cfg.mode == "ps2_map":
        sc_down = _norm_scancode(cfg.down_scancode, "e04c")
        sc_up = _norm_scancode(cfg.up_scancode, "e054")
        adb_down, adb_up = ("91", "90") if cfg.adb_scheme == "91_90" else ("6b", "71")
        lines.extend([
            f"    External ({ps2k_path.lstrip(chr(92))}, DeviceObj)",
            "",
            f"    Scope ({ps2k_path})",
            "    {",
            "        Name (RMCF, Package ()",
            "        {",
            '            "Keyboard", Package ()',
            "            {",
            '                "Custom ADB Map", Package ()',
            "                {",
            f'                    "{sc_down}={adb_down}", // Brightness Down',
            f'                    "{sc_up}={adb_up}", // Brightness Up',
            "                }",
            "            }",
            "        })",
            "    }",
        ])
        # Zero ACPI binary renames needed in ps2_map mode!

    lines.extend(["}", ""])
    return "\n".join(lines), renames


def generate_acpidebug_helper_dsl(
    ec_path: str,
    qxx_methods: Sequence[str],
) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Generate a temporary ACPIDebug instrumentation SSDT (`SSDT-EC-DBG`) that logs
    every listed _Qxx method via RMDT.PUSH("_Qxx") and calls the renamed XQxx().
    """
    ec_norm = _norm_asl_path(ec_path) or r"\_SB_.PCI0.LPCB.EC0"
    ec_base = _base_patch_path(ec_norm)
    cleaned = []
    for m in qxx_methods:
        cm = _valid_4char_method(m, "")
        if cm.startswith("_Q") and cm not in cleaned:
            cleaned.append(cm)
    cleaned = cleaned[:24]  # Keep clean & practical

    lines = [
        "/*",
        " * SSDT-EC-DBG - Temporary ACPIDebug Tracer for Fn Brightness _Qxx Discovery",
        " * Load with ACPIDebug.kext in macOS, press Fn+Brightness, check `log show` for EC _Qxx!",
        " */",
        'DefinitionBlock ("", "SSDT", 2, "OCXH", "ECDBG", 0x00000000)',
        "{",
        f"    External ({ec_norm.lstrip(chr(92))}, DeviceObj)",
        "    External (RMDT.PUSH, MethodObj)",
    ]
    renames: List[Dict[str, Any]] = []
    for m in cleaned:
        xm = "X" + m[1:]
        lines.append(f"    External ({ec_norm.lstrip(chr(92))}.{xm}, MethodObj)")

    lines.extend(["", f"    Scope ({ec_norm})", "    {"])
    for m in cleaned:
        xm = "X" + m[1:]
        lines.extend([
            f"        Method ({m}, 0, NotSerialized)",
            "        {",
            "            If (CondRefOf (\\RMDT.PUSH))",
            "            {",
            f'                \\RMDT.PUSH ("EC {m} fired")',
            "            }",
            f"            {xm} ()",
            "        }",
        ])
        renames.append({
            "Base": ec_base,
            "BaseSkip": 0,
            "Comment": f"ACPIDebug trace {m} -> {xm}",
            "Count": 1,
            "Enabled": True,
            "Find": m.encode("ascii"),
            "Limit": 0,
            "Mask": b"",
            "OemTableId": b"",
            "Replace": xm.encode("ascii"),
            "ReplaceMask": b"",
            "Skip": 0,
            "TableLength": 0,
            "TableSignature": b"DSDT",
        })

    lines.extend(["    }", "}", ""])
    return "\n".join(lines), renames
