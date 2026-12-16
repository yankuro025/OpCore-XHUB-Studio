"""
server.py - Zero-dependency standalone Desktop Web App server for OpCore XHUB Studio.
Uses Python stdlib ThreadingHTTPServer + native OS file dialogs (tkinter) +
auto-launches Microsoft Edge / Google Chrome in frameless --app desktop window mode.
"""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from core.unified_session import UnifiedSession


STATIC_DIR = Path(__file__).resolve().parent / "static"


def _pick_free_port(preferred: int = 8765) -> int:
    for port in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
        except OSError:
            continue
    return 8765


def _native_browse(
    mode: str = "file",
    title: str = "Select",
    filetypes=None,
    initialdir: Optional[str] = None,
    multiple: bool = False,
) -> Any:
    """Open native OS file/folder dialog (osascript on macOS to avoid Tk non-main-thread freeze/crash)."""
    if sys.platform == "darwin":
        try:
            safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
            loc_clause = ""
            if initialdir and os.path.isdir(initialdir):
                safe_dir = initialdir.replace("\\", "\\\\").replace('"', '\\"')
                loc_clause = f' default location POSIX file "{safe_dir}"'
            if mode == "folder":
                script = f'POSIX path of (choose folder with prompt "{safe_title}"{loc_clause})'
            elif multiple:
                script = (
                    f'set picked to (choose file with prompt "{safe_title}"{loc_clause} with multiple selections allowed)\n'
                    'set outList to {}\n'
                    'repeat with f in picked\n'
                    '  set end of outList to POSIX path of f\n'
                    'end repeat\n'
                    'set AppleScript\'s text item delimiters to linefeed\n'
                    'return outList as text'
                )
            else:
                script = f'POSIX path of (choose file with prompt "{safe_title}"{loc_clause})'
            proc = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode != 0:
                return [] if multiple else ""
            if multiple:
                return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
            return proc.stdout.strip()
        except Exception:
            return [] if multiple else ""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        kw: Dict[str, Any] = {"title": title}
        if initialdir and os.path.isdir(initialdir):
            kw["initialdir"] = initialdir
        if mode == "folder":
            path = filedialog.askdirectory(**kw)
            root.destroy()
            return path or ""
        kw["filetypes"] = filetypes or [("All files", "*.*")]
        if multiple:
            paths = filedialog.askopenfilenames(**kw)
            root.destroy()
            return list(paths) if paths else []
        path = filedialog.askopenfilename(**kw)
        root.destroy()
        return path or ""
    except Exception:
        return [] if multiple else ""


def _open_folder_in_os(path: str) -> None:
    p = Path(path)
    if not p.exists():
        return
    if os.name == "nt":
        os.startfile(str(p))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


def launch_desktop_window(url: str, force_browser: bool = False) -> None:
    """
    Launch the local app in native desktop app window mode (--app=URL) using
    Edge/Chrome when available, falling back cleanly to the default browser.
    """
    if force_browser or sys.platform == "darwin":
        webbrowser.open(url)
        return

    candidates = []
    if os.name == "nt":
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
        ]
    else:
        for b in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(b)
            if found:
                candidates.append(found)

    for exe in candidates:
        if exe and os.path.isfile(exe):
            try:
                subprocess.Popen(
                    [exe, f"--app={url}", "--window-size=1320,860"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass

    webbrowser.open(url)


def make_handler(session: UnifiedSession):
    class AppHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep console clean
            return

        def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _serve_static(self, rel_path: str) -> None:
            if rel_path in ("", "/"):
                rel_path = "index.html"
            rel_path = rel_path.lstrip("/")
            target = (STATIC_DIR / rel_path).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ctype, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                if path == "/api/state":
                    self._send_json({"ok": True, "data": session.get_state_summary()})
                elif path == "/api/xhub/preview":
                    self._send_json({"ok": True, "data": session.preview_xhub_dsl()})
                elif path == "/api/pci-cosmetic/preview":
                    self._send_json({"ok": True, "data": session.preview_pci_cosmetic_dsl()})
                elif path == "/api/ocat/state":
                    self._send_json({"ok": True, "data": session.ocat.get_state()})
                elif path == "/api/ocat/themes":
                    self._send_json({"ok": True, "data": session.ocat.list_oc_themes()})
                elif path == "/api/ocat/updates":
                    self._send_json({"ok": True, "data": session.ocat.check_efi_updates()})
                elif path == "/api/ocat/esp":
                    self._send_json({"ok": True, "data": session.ocat.list_esp_partitions()})
                elif path == "/api/macrecovery/state":
                    self._send_json({"ok": True, "data": session.macrecovery.get_state()})
                elif path == "/api/macrecovery/usb":
                    self._send_json({"ok": True, "data": session.macrecovery.list_usb_drives()})
                elif path == "/api/brightness/state":
                    self._send_json({"ok": True, "data": session.get_brightness_state()})
                elif path == "/api/brightness/preview":
                    self._send_json({"ok": True, "data": session.preview_brightness_ssdt()})
                elif path == "/api/applealc/state":
                    alc_state = session.applealc.get_state()
                    alc_state["detected_audio_codecs"] = session.get_detected_audio_codecs()
                    self._send_json({"ok": True, "data": alc_state})
                elif path == "/api/hidpi/state":
                    self._send_json({"ok": True, "data": session.hidpi.get_state()})
                elif path == "/api/diagnostics/state":
                    from core import diagnostics_studio
                    self._send_json({
                        "ok": True,
                        "data": {
                            "panic_logs": diagnostics_studio.list_macos_panic_logs(),
                            "sleep_wake": diagnostics_studio.analyze_sleep_wake(),
                            "iservices": diagnostics_studio.check_iservices_and_drm(),
                            "igpu_presets": diagnostics_studio.IGPU_FRAMEBUFFER_PRESETS,
                        },
                    })
                elif path == "/api/ui-style":
                    self._send_json(session.get_ui_style())
                elif path == "/api/auth/mobnav":
                    self._send_json({"ok": True, "pins": session.get_ui_style().get("mobnav_pins", [])})
                elif path == "/api/health":
                    self._send_json({"ok": True, "status": "ready"})
                else:
                    self._serve_static(path)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=500)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()

                if path == "/api/browse":
                    mode = body.get("mode", "file")
                    title = body.get("title", "Select")
                    ft = body.get("filetypes")
                    multiple = bool(body.get("multiple", False))
                    init_dir = body.get("initialdir") or session.get_extracted_acpi_dir() or str(session.root_dir)
                    picked = _native_browse(mode=mode, title=title, filetypes=ft, initialdir=init_dir, multiple=multiple)
                    if multiple and isinstance(picked, list):
                        self._send_json({"ok": True, "path": picked[0] if picked else "", "paths": picked})
                    else:
                        self._send_json({"ok": True, "path": picked or "", "paths": [picked] if picked else []})

                elif path == "/api/open-folder":
                    target = body.get("path") or str(session.result_dir)
                    _open_folder_in_os(target)
                    self._send_json({"ok": True})

                elif path == "/api/report/export":
                    res = session.export_hardware_report_system()
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/report/export/start":
                    if session.export_status.get("running"):
                        self._send_json({"ok": False, "error": "Hardware export is already running."}, status=409)
                        return
                    session._emit_export("Memulai export Hardware Report...", 5, running=True, error=None)

                    def _export_worker():
                        try:
                            session.export_hardware_report_system()
                        except Exception as exc:
                            session._emit_export(f"Export gagal: {exc}", 0, running=False, error=str(exc))

                    threading.Thread(target=_export_worker, daemon=True).start()
                    self._send_json({"ok": True, "started": True})

                elif path == "/api/report/load":
                    res = session.load_hardware_report(body["path"], acpi_dir=body.get("acpi_dir"))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/macos/select":
                    res = session.select_macos_version(body["version"])
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/smbios/select":
                    res = session.set_smbios_model(body["model"])
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/smbios/import":
                    res = session.import_smbios_from_plist(body["path"])
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/smbios/clear":
                    res = session.clear_imported_smbios()
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/smbios/apply-to-plist":
                    res = session.apply_imported_smbios_to_plist(body.get("target_path") or None)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/platform/select":
                    res = session.set_platform_mode(body["mode"])
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/acpi/toggle":
                    res = session.toggle_acpi_patch(int(body["index"]), body.get("checked"))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/kext/toggle":
                    res = session.toggle_kext(
                        int(body["index"]),
                        body.get("checked"),
                        force_load=bool(body.get("force_load", False)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/dsdt/auto-detect":
                    res = session.apply_dsdt_auto_detection(
                        apply_patches=bool(body.get("apply_patches", True)),
                        apply_kexts=bool(body.get("apply_kexts", True)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/hardware/resync":
                    res = session.resync_from_hardware(
                        apply_patches=bool(body.get("apply_patches", True)),
                        apply_kexts=bool(body.get("apply_kexts", True)),
                        refresh_live=bool(body.get("refresh_live", False)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/kext/auto-optimize":
                    res = session.auto_optimize_kexts()
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/settings/unified":
                    if "name" in body and body["name"].strip():
                        session.unified_ssdt_name = body["name"].strip()
                    if "oem_id" in body and body["oem_id"].strip():
                        session.unified_oem_id = body["oem_id"].strip()[:6]
                    if "table_id" in body and body["table_id"].strip():
                        session.unified_table_id = body["table_id"].strip()[:8]
                    if "clean_usb_kexts" in body:
                        session.clean_usb_kexts_with_xhub = bool(body["clean_usb_kexts"])
                    if "tidy_efi_kexts" in body:
                        session.tidy_efi_kexts = bool(body["tidy_efi_kexts"])
                    if "include_xhub" in body:
                        session.xhub_include_in_build = bool(body["include_xhub"])
                    session.enforce_smart_kext_rules()
                    self._send_json({"ok": True, "data": session.get_state_summary()})

                elif path == "/api/xhub/load-acpi":
                    paths = body.get("paths") or ([body["path"]] if body.get("path") else [])
                    if not paths:
                        auto_dir = session.get_extracted_acpi_dir()
                        if auto_dir:
                            paths = [auto_dir]
                    res = session.load_xhub_acpi(
                        paths,
                        preselect=body.get("preselect", "connectable"),
                        allow_no_usb=bool(body.get("allow_no_usb", False)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/xhub/import":
                    res = session.import_xhub_port_file(body.get("path") or None)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/xhub/port":
                    res = session.update_xhub_port(int(body["controller"]), int(body["port"]), body.get("updates", {}))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/xhub/infer-adr":
                    res = session.infer_xhub_adrs(int(body["controller"]))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/xhub/options":
                    if "show_ghosts" in body:
                        session.xhub_show_ghosts = bool(body["show_ghosts"])
                    if "darwin_check" in body and body["darwin_check"] in ("osi", "osdw"):
                        session.xhub_darwin_check = body["darwin_check"]
                    if "emit_disabled" in body:
                        session.xhub_emit_disabled = bool(body["emit_disabled"])
                    if "include_in_build" in body:
                        session.xhub_include_in_build = bool(body["include_in_build"])
                    self._send_json({"ok": True, "data": session.get_xhub_state()})

                elif path == "/api/xhub/save-json":
                    out = session.save_xhub_ports_json(body.get("path"))
                    self._send_json({"ok": True, "path": out})

                elif path == "/api/xhub/live-usb":
                    res = session.scan_xhub_live_usb(live_os=bool(body.get("live_os", True)))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/xhub/generate":
                    res = session.generate_and_install_xhub_standalone(
                        efi_dir=body.get("efi_dir") or None,
                        merge_into_single_ssdt=bool(body.get("merge_single", True)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/merger/merge":
                    paths = body.get("paths") or ([body["path"]] if body.get("path") else [])
                    res = session.merge_acpi_files_standalone(
                        input_paths=paths,
                        output_dir=body.get("output_dir") or None,
                        output_name=body.get("output_name") or None,
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/pci-cosmetic/scan-report":
                    res = session.refresh_pci_cosmetic_from_report(
                        only_unsupported=body.get("only_unsupported")
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/pci-cosmetic/load-dsdt":
                    res = session.load_pci_cosmetic_from_dsdt(
                        path=body.get("path") or None,
                        paths=body.get("paths") or None,
                        only_unsupported=body.get("only_unsupported"),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/pci-cosmetic/scan-windows":
                    res = session.scan_live_pci_cosmetic(
                        only_unsupported=body.get("only_unsupported")
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/pci-cosmetic/device":
                    res = session.update_pci_cosmetic_device(
                        int(body["index"]), body.get("updates", {})
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/pci-cosmetic/enable-all":
                    res = session.enable_all_pci_cosmetic(enabled=bool(body.get("enabled", True)))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/pci-cosmetic/options":
                    if "include_in_build" in body:
                        session.pci_cosmetic_include_in_build = bool(body["include_in_build"])
                    if "separate_ssdt" in body:
                        session.pci_cosmetic_separate_ssdt = bool(body["separate_ssdt"])
                    if "only_unsupported" in body:
                        session.pci_cosmetic_only_unsupported = bool(body["only_unsupported"])
                    if "brand_prefix" in body:
                        session.pci_cosmetic_brand_prefix = str(body["brand_prefix"] or "").strip()[:40]
                    if "apple_nvme" in body:
                        session.pci_cosmetic_apple_nvme = bool(body["apple_nvme"])
                    self._send_json({"ok": True, "data": session.get_pci_cosmetic_state()})

                elif path == "/api/pci-cosmetic/generate":
                    res = session.generate_pci_cosmetic_standalone(
                        output_dir=body.get("output_dir") or None
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/load":
                    target_p = body.get("path") or str(session.result_dir / "EFI" / "OC" / "config.plist")
                    res = session.ocat.load_config(target_p)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/save":
                    res = session.ocat.save_config(
                        new_config_json=body.get("config"),
                        target_path=body.get("target_path") or None,
                        create_backup=bool(body.get("create_backup", True)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/validate":
                    res = session.ocat.validate_config(body.get("path") or None)
                    session.ocat.last_validation = res
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/migrate":
                    res = session.ocat.sync_with_sample_schema(
                        remove_obsolete=bool(body.get("remove_obsolete", True))
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/sync-disk":
                    res = session.ocat.sync_efi_entries_from_disk(
                        remove_missing=bool(body.get("remove_missing", False))
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/upgrade-efi":
                    res = session.ocat.upgrade_opencore_and_kexts(
                        upgrade_oc=bool(body.get("upgrade_oc", True)),
                        upgrade_kexts=bool(body.get("upgrade_kexts", True)),
                        migrate_schema=bool(body.get("migrate_schema", True)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/preset":
                    res = session.ocat.apply_preset(body["preset_id"])
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/diff":
                    other = body.get("other_path") or session.ocat.get_sample_plist_path() or ""
                    res = session.ocat.diff_configs(other)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/esp/mount":
                    res = session.ocat.mount_esp(
                        body.get("disk_number"),
                        body.get("partition_number"),
                        str(body.get("drive_letter") or "S"),
                        device_id=str(body.get("device_id") or ""),
                    )
                    self._send_json({"ok": bool(res.get("ok")), "data": res, "error": res.get("error", "")})

                elif path == "/api/ocat/esp/backup":
                    src = body.get("source_efi_dir") or session.ocat.efi_dir or str(session.result_dir / "EFI")
                    dest = session.ocat.backup_efi(src, tag=str(body.get("tag") or "manual"))
                    self._send_json({"ok": True, "backup_path": dest})

                elif path == "/api/ocat/esp/deploy":
                    src = body.get("source_efi_dir") or str(session.result_dir / "EFI")
                    res = session.ocat.deploy_efi_to_target(src, body["target_path"])
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/macrecovery/download":
                    res = session.macrecovery.start_download_async(body["macos_id"])
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/macrecovery/cancel":
                    session.macrecovery.cancel_download()
                    self._send_json({"ok": True, "data": session.macrecovery.get_state()})

                elif path == "/api/macrecovery/install-usb":
                    res = session.macrecovery.install_to_usb_bootloader(
                        target_root=body["target_root"],
                        recovery_id=body.get("recovery_id") or None,
                        efi_dir=body.get("efi_dir") or None,
                        include_efi=bool(body.get("include_efi", True)),
                        include_recovery=bool(body.get("include_recovery", True)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/brightness/scan-dsdt":
                    res = session.scan_brightness_from_dsdt()
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/brightness/config":
                    res = session.update_brightness_config(body)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/brightness/capture-key":
                    res = session.capture_brightness_key_live(float(body.get("timeout_sec", 8.0)))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/brightness/export":
                    res = session.export_brightness_standalone(body.get("output_dir") or None)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/brightness/export-debug":
                    res = session.export_acpidebug_helper(
                        methods=body.get("methods") or None,
                        output_dir=body.get("output_dir") or None,
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/applealc/parse-dump":
                    res = session.applealc.parse_dump(
                        raw_text=body.get("raw_text") or None,
                        file_path=body.get("file_path") or None,
                        use_sample=bool(body.get("use_sample", False)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/applealc/export-custom":
                    res = session.applealc.export_custom_files(
                        layout_id=int(body.get("layout_id", 99)),
                        output_dir=body.get("output_dir") or None,
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/applealc/lookup-codec":
                    from core.applealc_studio import lookup_codec_layouts
                    res = lookup_codec_layouts(str(body.get("query") or ""))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/hidpi/scan":
                    self._send_json({"ok": True, "data": session.hidpi.scan_displays()})

                elif path == "/api/hidpi/generate":
                    from core import hidpi_studio
                    payload = hidpi_studio.generate_hidpi_override(
                        vendor_id=body.get("vendor_id"),
                        product_id=body.get("product_id"),
                        preset_id=str(body.get("preset_id") or "1440p"),
                        custom_resolutions=str(body.get("custom_resolutions") or ""),
                        icon_preset_id=str(body.get("icon_preset_id") or "pro_display_xdr"),
                        display_name=str(body.get("display_name") or ""),
                    )
                    session.hidpi.last_generated = payload
                    self._send_json({"ok": True, "data": payload})

                elif path == "/api/hidpi/export":
                    from core import hidpi_studio
                    payload = session.hidpi.last_generated
                    if body.get("vendor_id") and body.get("product_id"):
                        payload = hidpi_studio.generate_hidpi_override(
                            vendor_id=body.get("vendor_id"),
                            product_id=body.get("product_id"),
                            preset_id=str(body.get("preset_id") or "1440p"),
                            custom_resolutions=str(body.get("custom_resolutions") or ""),
                            icon_preset_id=str(body.get("icon_preset_id") or "pro_display_xdr"),
                            display_name=str(body.get("display_name") or ""),
                        )
                        session.hidpi.last_generated = payload
                    if not payload:
                        raise ValueError("Generate profil HiDPI terlebih dahulu sebelum export.")
                    res = hidpi_studio.export_hidpi_bundle(session.hidpi.results_dir, payload)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/diagnostics/analyze-panic":
                    from core import diagnostics_studio
                    p_path = str(body.get("path") or "").strip()
                    raw_text = str(body.get("text") or "")
                    label = "Pasted Log"
                    if p_path:
                        fp = Path(p_path)
                        if not fp.is_file():
                            raise ValueError(f"File log tidak ditemukan: {p_path}")
                        raw_text = fp.read_text(encoding="utf-8", errors="ignore")
                        label = fp.name
                    res = diagnostics_studio.analyze_panic_text(raw_text, source_label=label)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/diagnostics/export-utc-reg":
                    from core import diagnostics_studio
                    reg_path = diagnostics_studio.export_windows_utc_reg(session.result_dir)
                    self._send_json({"ok": True, "data": {"reg_path": reg_path}})

                elif path == "/api/diagnostics/export-ptswak":
                    from core import diagnostics_studio
                    res = diagnostics_studio.export_ssdt_ptswak(session.result_dir)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/diagnostics/igpu-framebuffer":
                    from core import diagnostics_studio
                    preset_id = str(body.get("preset_id") or "kbl_laptop")
                    if body.get("export"):
                        res = diagnostics_studio.export_igpu_framebuffer_patch(session.result_dir, preset_id)
                    else:
                        res = diagnostics_studio.generate_igpu_framebuffer_patch(preset_id)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/daily-driver":
                    res = session.ocat.apply_daily_driver_mode()
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/themes/apply":
                    res = session.ocat.apply_oc_theme(
                        str(body.get("picker_variant") or ""),
                        picker_attributes=int(body.get("picker_attributes") or 145),
                        auto_save=bool(body.get("auto_save", True)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/ocat/themes/install":
                    res = session.ocat.install_chris1111_theme_pack(body.get("zip_path"))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/applealc/slim/scan-source":
                    res = session.applealc.scan_applealc_source(str(body.get("source_dir") or ""))
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/applealc/slim/clone-source":
                    res = session.applealc.clone_applealc_source(body.get("target_dir") or None)
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/applealc/slim/build":
                    res = session.applealc.build_slim_applealc(
                        codec_name=str(body["codec_name"]),
                        layout_id=int(body["layout_id"]),
                        source_dir=body.get("source_dir") or None,
                        dry_run=bool(body.get("dry_run", False)),
                    )
                    self._send_json({"ok": True, "data": res})

                elif path == "/api/build/start":
                    if session.build_status["running"]:
                        self._send_json({"ok": False, "error": "A build is already running."}, status=409)
                        return

                    def _worker():
                        try:
                            session.build_unified_efi()
                        except Exception:
                            traceback.print_exc()

                    threading.Thread(target=_worker, daemon=True).start()
                    self._send_json({"ok": True, "started": True})

                else:
                    self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)

            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
                if path == "/api/ui-style":
                    self._send_json(session.save_ui_style(body))
                elif path == "/api/auth/mobnav":
                    self._send_json(session.save_mobnav_pins(body.get("pins")))
                else:
                    self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                if path == "/api/auth/mobnav":
                    self._send_json(session.reset_mobnav_pins())
                else:
                    self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)

    return AppHandler


def start_desktop_server(
    session: UnifiedSession,
    port: int = 8765,
    open_window: bool = True,
    force_browser: bool = False,
) -> ThreadingHTTPServer:
    chosen_port = _pick_free_port(port)
    httpd = ThreadingHTTPServer(("127.0.0.1", chosen_port), make_handler(session))
    url = f"http://127.0.0.1:{chosen_port}"
    print(f"OpCore XHUB Studio running at {url}")
    if open_window:
        threading.Timer(0.4, lambda: launch_desktop_window(url, force_browser=force_browser)).start()
    return httpd
