#!/usr/bin/env python3
"""
macOS Recovery Downloader & USB Bootloader Installer Engine for OpCore-XHUB Studio.

Zero-dependency Python implementation of Apple's osrecovery.apple.com protocol
(compatible with Acidanthera OpenCore 1.0.9 macrecovery) plus safe USB Bootable
Installer deployment (EFI + com.apple.recovery.boot).
"""

from __future__ import annotations

import datetime
import json
import os
import platform
import random
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# Curated Apple Board IDs verified from OpenCore 1.0.9 Utilities/macrecovery/boards.json
MACOS_CATALOG: List[Dict[str, str]] = [
    {
        "id": "tahoe-26",
        "name": "macOS 26 Tahoe",
        "version": "26.x",
        "board_id": "Mac-27AD2F918AE68F61",
        "mlb": "00000000000000000",
        "os_type": "latest",
        "notes": "MacPro7,1 board ID — latest macOS 26 Tahoe Recovery",
    },
    {
        "id": "sequoia-15",
        "name": "macOS 15 Sequoia",
        "version": "15.x",
        "board_id": "Mac-937A206F2EE63C01",
        "mlb": "00000000000000000",
        "os_type": "latest",
        "notes": "MacBookPro15,1 board ID — macOS 15 Sequoia Recovery",
    },
    {
        "id": "sonoma-14",
        "name": "macOS 14 Sonoma",
        "version": "14.x",
        "board_id": "Mac-827FAC58A8FDFA22",
        "mlb": "00000000000000000",
        "os_type": "latest",
        "notes": "MacBookAir8,1 board ID — macOS 14 Sonoma Recovery",
    },
    {
        "id": "ventura-13",
        "name": "macOS 13 Ventura",
        "version": "13.x",
        "board_id": "Mac-4B682C642B45593E",
        "mlb": "00000000000000000",
        "os_type": "latest",
        "notes": "iMac18,1 board ID — macOS 13 Ventura Recovery",
    },
    {
        "id": "monterey-12",
        "name": "macOS 12 Monterey",
        "version": "12.x",
        "board_id": "Mac-FFE5EF870D7BA81A",
        "mlb": "00000000000000000",
        "os_type": "latest",
        "notes": "iMac16,2 board ID — macOS 12 Monterey Recovery",
    },
    {
        "id": "bigsur-11",
        "name": "macOS 11 Big Sur",
        "version": "11.x",
        "board_id": "Mac-42FD25EABCABB274",
        "mlb": "00000000000000000",
        "os_type": "latest",
        "notes": "iMac15,1 board ID — macOS 11 Big Sur Recovery",
    },
    {
        "id": "catalina-10.15",
        "name": "macOS 10.15 Catalina",
        "version": "10.15",
        "board_id": "Mac-00BE6ED71E35EB86",
        "mlb": "00000000000000000",
        "os_type": "default",
        "notes": "iMac13,1 board ID — macOS 10.15 Catalina Recovery",
    },
    {
        "id": "highsierra-10.13",
        "name": "macOS 10.13 High Sierra",
        "version": "10.13",
        "board_id": "Mac-BE088AF8C5EB4FA2",
        "mlb": "00000000000000000",
        "os_type": "default",
        "notes": "iMac18,3 board ID — macOS 10.13 High Sierra Recovery",
    },
]

_RECOVERY_SESSION_URL = "http://osrecovery.apple.com/"
_RECOVERY_IMAGE_URL = "http://osrecovery.apple.com/InstallationPayload/RecoveryImage"
_UA_APPLE = "InternetRecovery/1.0"


def _generate_id(length: int, alphabet: str = "0123456789ABCDEF") -> str:
    return "".join(random.choice(alphabet) for _ in range(length))


def query_apple_recovery_image(
    board_id: str,
    mlb: str = "00000000000000000",
    os_type: str = "latest",
    timeout: int = 20,
) -> Dict[str, str]:
    """
    Perform the official Apple osrecovery.apple.com handshake and return
    image URL (`AU`), chunklist URL (`CU`), and asset hash/session tokens.
    """
    # Step 1: Request session cookie
    req1 = urllib.request.Request(
        _RECOVERY_SESSION_URL,
        headers={
            "Host": "osrecovery.apple.com",
            "Connection": "close",
            "User-Agent": _UA_APPLE,
        },
    )
    with urllib.request.urlopen(req1, timeout=timeout) as resp1:
        cookie_hdr = resp1.headers.get("Set-Cookie") or ""
        session_cookie = cookie_hdr.split(";", 1)[0].strip()

    # Step 2: POST board_id + mlb + os_type to fetch RecoveryImage metadata
    cid = _generate_id(16)
    k_val = _generate_id(64)
    fg_val = _generate_id(64)
    post_lines = [
        f"cid={cid}",
        f"sn={mlb}",
        f"bid={board_id}",
        f"k={k_val}",
        f"fg={fg_val}",
        f"os={os_type}",
    ]
    post_body = "\n".join(post_lines).encode("utf-8")

    headers2 = {
        "Host": "osrecovery.apple.com",
        "Connection": "close",
        "User-Agent": _UA_APPLE,
        "Content-Type": "text/plain",
        "Content-Length": str(len(post_body)),
    }
    if session_cookie:
        headers2["Cookie"] = session_cookie

    req2 = urllib.request.Request(_RECOVERY_IMAGE_URL, data=post_body, headers=headers2, method="POST")
    with urllib.request.urlopen(req2, timeout=timeout) as resp2:
        raw_text = resp2.read().decode("utf-8", errors="replace")

    info: Dict[str, str] = {}
    for line in raw_text.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            info[k.strip()] = v.strip()

    if "AU" not in info or "CU" not in info:
        raise RuntimeError(f"Apple osrecovery did not return valid image URLs for {board_id}: {raw_text[:200]}")

    return {
        "image_url": info["AU"],
        "image_session": info.get("AT", ""),
        "chunklist_url": info["CU"],
        "chunklist_session": info.get("CT", ""),
        "board_id": board_id,
        "os_type": os_type,
    }


class MacRecoveryEngine:
    def __init__(self, root_dir: str):
        self.root_dir = os.path.abspath(root_dir)
        self.saved_dir = os.path.join(self.root_dir, "Saved")
        self.recovery_root = os.path.join(self.saved_dir, "macOS_Recovery")
        self.backups_dir = os.path.join(self.saved_dir, "EFI_Backups")
        self._cancel_flag = threading.Event()
        self._lock = threading.Lock()
        self.status: Dict[str, Any] = {
            "running": False,
            "macos_id": "",
            "macos_name": "",
            "stage": "Idle",
            "current_file": "",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0.0,
            "speed_mbps": 0.0,
            "output_dir": "",
            "error": "",
            "last_completed": "",
        }

    def get_catalog(self) -> List[Dict[str, str]]:
        return list(MACOS_CATALOG)

    def _find_entry(self, macos_id: str) -> Dict[str, str]:
        for item in MACOS_CATALOG:
            if item["id"] == macos_id:
                return item
        raise ValueError(f"Unknown macOS catalog id: {macos_id}")

    def list_downloaded_recoveries(self) -> List[Dict[str, Any]]:
        """List all previously downloaded macOS Recovery folders under Saved/macOS_Recovery."""
        items: List[Dict[str, Any]] = []
        if not os.path.isdir(self.recovery_root):
            return items
        cat_by_id = {c["id"]: c for c in MACOS_CATALOG}
        for name in sorted(os.listdir(self.recovery_root)):
            boot_dir = os.path.join(self.recovery_root, name, "com.apple.recovery.boot")
            if not os.path.isdir(boot_dir):
                continue
            dmg_files = [f for f in os.listdir(boot_dir) if f.lower().endswith(".dmg")]
            cl_files = [f for f in os.listdir(boot_dir) if f.lower().endswith(".chunklist")]
            if not dmg_files:
                continue
            dmg_path = os.path.join(boot_dir, dmg_files[0])
            size_mb = round(os.path.getsize(dmg_path) / (1024 * 1024), 1)
            meta = cat_by_id.get(name, {})
            items.append({
                "id": name,
                "name": meta.get("name", name),
                "boot_dir": boot_dir,
                "dmg_file": dmg_files[0],
                "chunklist_file": cl_files[0] if cl_files else "",
                "size_mb": size_mb,
                "complete": bool(dmg_files and cl_files and size_mb > 10),
            })
        return items

    def cancel_download(self) -> None:
        self._cancel_flag.set()

    def start_download_async(self, macos_id: str) -> Dict[str, Any]:
        with self._lock:
            if self.status["running"]:
                raise RuntimeError("A macOS Recovery download is already in progress.")
            entry = self._find_entry(macos_id)
            self._cancel_flag.clear()
            self.status.update({
                "running": True,
                "macos_id": entry["id"],
                "macos_name": entry["name"],
                "stage": "Contacting osrecovery.apple.com...",
                "current_file": "",
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "percent": 0.0,
                "speed_mbps": 0.0,
                "output_dir": os.path.join(self.recovery_root, entry["id"], "com.apple.recovery.boot"),
                "error": "",
            })

        t = threading.Thread(target=self._download_worker, args=(entry,), daemon=True)
        t.start()
        return dict(self.status)

    def _download_stream(self, url: str, asset_token: str, dest_path: str, label: str) -> None:
        headers = {"User-Agent": _UA_APPLE}
        if asset_token:
            headers["Cookie"] = f"AssetToken={asset_token}"
        req = urllib.request.Request(url, headers=headers)
        tmp_path = dest_path + ".part"

        with urllib.request.urlopen(req, timeout=60) as resp:
            total = int(resp.headers.get("Content-Length") or "0")
            downloaded = 0
            t0 = time.monotonic()
            with self._lock:
                self.status["current_file"] = label
                self.status["total_bytes"] = total
                self.status["downloaded_bytes"] = 0
                self.status["percent"] = 0.0

            with open(tmp_path, "wb") as out_f:
                while True:
                    if self._cancel_flag.is_set():
                        raise InterruptedError("Download cancelled by user.")
                    chunk = resp.read(262144)  # 256 KB
                    if not chunk:
                        break
                    out_f.write(chunk)
                    downloaded += len(chunk)
                    elapsed = max(time.monotonic() - t0, 0.05)
                    speed = (downloaded / (1024 * 1024)) / elapsed
                    pct = (downloaded * 100.0 / total) if total > 0 else 0.0
                    with self._lock:
                        self.status["downloaded_bytes"] = downloaded
                        self.status["percent"] = round(pct, 1)
                        self.status["speed_mbps"] = round(speed, 2)

        os.replace(tmp_path, dest_path)

    def _download_worker(self, entry: Dict[str, str]) -> None:
        try:
            meta = query_apple_recovery_image(
                board_id=entry["board_id"],
                mlb=entry["mlb"],
                os_type=entry["os_type"],
            )
            out_dir = os.path.join(self.recovery_root, entry["id"], "com.apple.recovery.boot")
            os.makedirs(out_dir, exist_ok=True)

            # 1. Chunklist first (tiny ~2 KB)
            with self._lock:
                self.status["stage"] = f"Downloading {entry['name']} BaseSystem.chunklist..."
            cl_dest = os.path.join(out_dir, "BaseSystem.chunklist")
            self._download_stream(meta["chunklist_url"], meta["chunklist_session"], cl_dest, "BaseSystem.chunklist")

            # 2. BaseSystem.dmg (~650-850 MB)
            with self._lock:
                self.status["stage"] = f"Downloading {entry['name']} BaseSystem.dmg..."
            dmg_dest = os.path.join(out_dir, "BaseSystem.dmg")
            self._download_stream(meta["image_url"], meta["image_session"], dmg_dest, "BaseSystem.dmg")

            with self._lock:
                self.status["running"] = False
                self.status["stage"] = f"Completed: {entry['name']} ready in com.apple.recovery.boot"
                self.status["percent"] = 100.0
                self.status["last_completed"] = out_dir
        except Exception as exc:
            with self._lock:
                self.status["running"] = False
                self.status["stage"] = "Failed" if not isinstance(exc, InterruptedError) else "Cancelled"
                self.status["error"] = str(exc)

    # ----- USB Drive Detection & Bootloader Deployment -----

    def list_usb_drives(self) -> List[Dict[str, Any]]:
        """List removable / USB drives safely (excludes OS system drive C:\\)."""
        if os.name == "nt":
            ps = (
                "Get-Disk | Where-Object { $_.BusType -eq 'USB' -or $_.IsSystem -eq $false } "
                "| ForEach-Object { "
                "$disk = $_; "
                "Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | ForEach-Object { "
                "$vol = Get-Volume -DriveLetter $_.DriveLetter -ErrorAction SilentlyContinue; "
                "if ($vol -and ($disk.BusType -eq 'USB' -or $vol.DriveType -eq 'Removable')) { "
                "[PSCustomObject]@{ "
                "DriveLetter=[string]$_.DriveLetter; "
                "Label=if($vol.FileSystemLabel){$vol.FileSystemLabel}else{'USB Drive'}; "
                "FileSystem=if($vol.FileSystem){$vol.FileSystem}else{'Unknown'}; "
                "DiskName=$disk.FriendlyName; "
                "SizeGB=[math]::Round($vol.Size/1GB,2); "
                "FreeGB=[math]::Round($vol.SizeRemaining/1GB,2); "
                "PartitionStyle=[string]$disk.PartitionStyle "
                "} } } } | ConvertTo-Json -Compress"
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
                sys_drive = (os.environ.get("SystemDrive") or "C:")[0].upper()
                drives = []
                for d in raw:
                    letter = str(d.get("DriveLetter") or "").strip().upper()
                    if not letter or letter == sys_drive:
                        continue
                    root_p = f"{letter}:\\"
                    fs = str(d.get("FileSystem") or "Unknown").upper()
                    drives.append({
                        "mount_point": root_p,
                        "label": str(d.get("Label") or "USB Drive"),
                        "disk_name": str(d.get("DiskName") or "USB Disk"),
                        "file_system": fs,
                        "size_gb": d.get("SizeGB", 0),
                        "free_gb": d.get("FreeGB", 0),
                        "partition_style": str(d.get("PartitionStyle") or ""),
                        "uefi_ready": fs in ("FAT32", "FAT"),
                        "has_efi": os.path.isdir(os.path.join(root_p, "EFI")),
                        "has_recovery": os.path.isdir(os.path.join(root_p, "com.apple.recovery.boot")),
                    })
                return drives
            except Exception:
                return []
        return []

    def install_to_usb_bootloader(
        self,
        target_root: str,
        recovery_id: Optional[str] = None,
        efi_dir: Optional[str] = None,
        include_efi: bool = True,
        include_recovery: bool = True,
    ) -> Dict[str, Any]:
        """
        Install OpenCore EFI bootloader + downloaded macOS Recovery (com.apple.recovery.boot)
        onto a target USB drive or folder. Automatically backs up any existing EFI on target.
        """
        if not target_root or not os.path.isdir(target_root):
            raise FileNotFoundError(f"Target USB drive/folder not found: {target_root}")

        # Safety guard: NEVER allow writing directly to Windows OS drive root (e.g. C:\)
        norm_target = os.path.abspath(target_root)
        if os.name == "nt":
            sys_drive = os.path.abspath((os.environ.get("SystemDrive") or "C:") + "\\")
            if norm_target.upper() == sys_drive.upper():
                raise ValueError("Refused: cannot install bootloader directly to Windows system drive root (C:\\).")

        copied: List[str] = []
        backup_path = ""

        # 1. Copy OpenCore EFI Bootloader
        if include_efi:
            src_efi = os.path.abspath(efi_dir or os.path.join(self.root_dir, "Results", "EFI"))
            if not os.path.isdir(src_efi) or not os.path.isfile(os.path.join(src_efi, "OC", "OpenCore.efi")):
                raise FileNotFoundError(f"Valid OpenCore EFI not found at {src_efi}. Build Unified EFI in Tab 6 first!")
            dst_efi = os.path.join(norm_target, "EFI")
            if os.path.isdir(dst_efi):
                os.makedirs(self.backups_dir, exist_ok=True)
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                backup_path = os.path.join(self.backups_dir, f"USB_EFI_Backup_{ts}")
                shutil.copytree(dst_efi, backup_path)
                shutil.rmtree(dst_efi)
            shutil.copytree(src_efi, dst_efi)
            copied.append(f"EFI -> {dst_efi}")

        # 2. Copy com.apple.recovery.boot
        if include_recovery:
            if not recovery_id:
                avail = self.list_downloaded_recoveries()
                if not avail:
                    raise FileNotFoundError("No downloaded macOS Recovery image found. Download one first!")
                recovery_id = avail[0]["id"]
            src_boot = os.path.join(self.recovery_root, recovery_id, "com.apple.recovery.boot")
            if not os.path.isdir(src_boot) or not os.path.isfile(os.path.join(src_boot, "BaseSystem.dmg")):
                raise FileNotFoundError(f"macOS Recovery BaseSystem.dmg not found at {src_boot}")
            dst_boot = os.path.join(norm_target, "com.apple.recovery.boot")
            if os.path.isdir(dst_boot):
                shutil.rmtree(dst_boot)
            shutil.copytree(src_boot, dst_boot)
            copied.append(f"com.apple.recovery.boot ({recovery_id}) -> {dst_boot}")

        # Verify bootable structure
        verified = {
            "bootx64": os.path.isfile(os.path.join(norm_target, "EFI", "BOOT", "BOOTx64.efi")),
            "opencore": os.path.isfile(os.path.join(norm_target, "EFI", "OC", "OpenCore.efi")),
            "config_plist": os.path.isfile(os.path.join(norm_target, "EFI", "OC", "config.plist")),
            "basesystem_dmg": os.path.isfile(os.path.join(norm_target, "com.apple.recovery.boot", "BaseSystem.dmg")),
            "basesystem_chunklist": os.path.isfile(os.path.join(norm_target, "com.apple.recovery.boot", "BaseSystem.chunklist")),
        }

        return {
            "ok": True,
            "target_root": norm_target,
            "copied": copied,
            "backup_path": backup_path,
            "verified": verified,
        }

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            st = dict(self.status)
        return {
            "catalog": self.get_catalog(),
            "downloaded": self.list_downloaded_recoveries(),
            "status": st,
            "recovery_root": self.recovery_root,
        }
