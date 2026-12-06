#!/usr/bin/env python3
"""
OpCore XHUB Studio — Unified Standalone Hackintosh EFI & Kext-less ACPI USB Mapper.
Combines:
  - lzhoang2801/OpCore-Simplify (OpenCore EFI automation & hardware compatibility)
  - 5T33Z0/XHUB-Mapper v3.2.0 (Kext-less ACPI XHUB/HUBX USB port mapping)
  - Single-File Unified SSDT Merger (merges all generated SSDTs into ONE .aml)
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Ensure app root is on sys.path
APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core import __app_name__, __version__
from core import xhub_engine as xhub
from core.unified_session import UnifiedSession


def _cmd_xhub_scan(args: argparse.Namespace) -> None:
    sess = UnifiedSession(APP_ROOT)
    if args.report:
        sess.load_hardware_report(args.report)
    res = sess.load_xhub_acpi(args.paths, preselect=args.preselect)
    ctrls = sess.xhub_all_controllers if args.include_ghosts else sess.xhub_controllers
    out = Path(args.output)
    xhub.write_ports_json(out, ctrls)
    print(f"Scanned {res['controllers_total']} hub(s) ({res['controllers_live']} active) -> {out}")


def _cmd_xhub_generate(args: argparse.Namespace) -> None:
    sess = UnifiedSession(APP_ROOT)
    sess.xhub_darwin_check = args.darwin_check
    sess.xhub_emit_disabled = args.emit_disabled
    sess.import_xhub_port_file(args.config)
    res = sess.generate_and_install_xhub_standalone(
        efi_dir=args.efi,
        merge_into_single_ssdt=not args.no_merge,
    )
    print(f"Generated DSL: {res['dsl_path']}")
    print(f"Compiled AML:  {res['aml_path']}")
    if res.get("install"):
        print(f"Installed to:  {res['install']['installed_aml']}")


def _cmd_merge(args: argparse.Namespace) -> None:
    sess = UnifiedSession(APP_ROOT)
    res = sess.merge_acpi_files_standalone(
        input_paths=args.paths,
        output_dir=args.out_dir,
        output_name=args.name,
    )
    print(f"Merged {len(res['merged_sources'])} file(s): {', '.join(res['merged_sources'])}")
    print(f"Unified DSL: {res['dsl_path']}")
    if res["aml_path"]:
        print(f"Unified AML: {res['aml_path']}")
    else:
        print("Warning: iasl not available or compilation failed; DSL saved.")


def _cmd_test(_args: argparse.Namespace) -> None:
    import unittest
    suite = unittest.defaultTestLoader.discover(str(APP_ROOT / "tests"))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="OpCore-XHUB",
        description=f"{__app_name__} v{__version__} — Unified OpenCore EFI Builder & XHUB USB Mapper",
    )
    ap.add_argument("--cli", action="store_true", help="Launch unified interactive terminal CLI/TUI")
    ap.add_argument("--web", action="store_true", help="Open UI in default web browser instead of app window")
    ap.add_argument("--no-open", action="store_true", help="Start local web server without auto-opening a window")
    ap.add_argument("--port", type=int, default=8765, help="Localhost port for Desktop Web UI (default: 8765)")

    sub = ap.add_subparsers(dest="cmd")

    s_scan = sub.add_parser("scan", help="Scan ACPI tables for USB hubs and write ports.json")
    s_scan.add_argument("paths", nargs="+", help="ACPI folder or DSDT/SSDT files")
    s_scan.add_argument("-o", "--output", default="Results/ports.json")
    s_scan.add_argument("--report", help="Optional Report.json for Windows/Linux active controller correlation")
    s_scan.add_argument("--preselect", choices=["connectable", "all", "none"], default="connectable")
    s_scan.add_argument("--include-ghosts", action="store_true")
    s_scan.set_defaults(func=_cmd_xhub_scan)

    s_gen = sub.add_parser("generate", help="Generate & compile SSDT-XHUB from ports.json / usb.json / USB.plist")
    s_gen.add_argument("config", help="Path to ports.json, usb.json, or USB.plist")
    s_gen.add_argument("--efi", help="Optional OpenCore EFI folder to install into")
    s_gen.add_argument("--no-merge", action="store_true", help="Do not merge with existing EFI SSDTs into 1 file")
    s_gen.add_argument("--emit-disabled", action="store_true")
    s_gen.add_argument("--darwin-check", choices=["osi", "osdw"], default="osi")
    s_gen.set_defaults(func=_cmd_xhub_generate)

    s_merge = sub.add_parser("merge", help="Merge multiple .dsl/.aml SSDT/DSDT files into ONE single unified SSDT")
    s_merge.add_argument("paths", nargs="+", help="Folder(s) or .dsl/.aml file(s) to merge")
    s_merge.add_argument("-n", "--name", default="SSDT-UNIFIED", help="Output filename stem (default: SSDT-UNIFIED)")
    s_merge.add_argument("-o", "--out-dir", default=None, help="Output directory")
    s_merge.set_defaults(func=_cmd_merge)

    s_test = sub.add_parser("test", help="Run unified verification test suite")
    s_test.set_defaults(func=_cmd_test)

    args = ap.parse_args()

    if args.cmd:
        args.func(args)
        return

    session = UnifiedSession(APP_ROOT)

    if args.cli:
        from core.cli_app import run_cli
        run_cli(session)
        return

    from web.server import start_desktop_server
    httpd = start_desktop_server(
        session,
        port=args.port,
        open_window=not args.no_open,
        force_browser=args.web,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down OpCore XHUB Studio...")
        httpd.shutdown()


if __name__ == "__main__":
    main()
