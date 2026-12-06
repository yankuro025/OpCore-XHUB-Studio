"""
cli_app.py - Unified Interactive CLI/TUI combining OpCore-Simplify,
XHUB-Mapper, and the Single-File Unified SSDT Merger.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from core import __app_name__, __version__
from core import xhub_engine as xhub
from core.unified_session import UnifiedSession


def _clear() -> None:
    if sys.stdout.isatty():
        os.system("cls" if os.name == "nt" else "clear")


def _ask(prompt: str) -> str:
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(0)


def _header(title: str) -> None:
    _clear()
    line = "=" * 68
    print(f"\n{line}")
    print(f"  {title}")
    print(f"{line}\n")


def _edit_xhub_controller(c: dict) -> None:
    ports = c["ports"]
    while True:
        sel = sum(bool(p["keep"]) for p in ports)
        _header(f"XHUB Port Editor: {c['path']} ({sel}/{xhub.MAX_PORTS})")
        print(f"  Status: {c.get('live_info', 'Unknown')}")
        if c.get("bt_hint"):
            print(f"  Bluetooth Hint (DBPN): {c['bt_hint']} -> set type 'internal'")
        if sel > xhub.MAX_PORTS:
            print(f"  !! OVER 15-PORT LIMIT ({sel}/{xhub.MAX_PORTS}) !!")
        print(f"\n  {'#':>3}  {'Port':<5} {'_ADR':<6} {'Use':<4} {'Type':<15} {'OEM':<4} Label")
        for n, p in enumerate(ports, 1):
            box = "[x]" if p["keep"] else "[ ]"
            print(
                f"  {n:>3}  {p['name']:<5} {str(p.get('adr') or '?'):<6} {box:<4} "
                f"{str(p['type']):<15} {xhub.oem_state(p):<4} {p.get('label', '')}"
            )
        print("\n  Commands:")
        print("    k <ports>         Toggle ports (e.g. k 1,2,5-8 or k HS01)")
        print("    on/off <ports>    Select / deselect ports")
        print("    t <ports> <type>  Set connector type (typea, usb3-a, internal, typec-switch...)")
        print("    l <port> <label>  Assign label")
        print("    a auto            Infer missing _ADR values")
        print("    d                 Done")
        cmd = _ask("\n  Command: ").strip()
        if not cmd:
            continue
        parts = cmd.split(None, 1)
        verb = parts[0].lower()
        rest = parts[1] if len(parts) > 1 else ""
        if verb in ("d", "done"):
            return
        if verb in ("k", "on", "off"):
            for i in xhub.parse_selection(rest, ports):
                ports[i]["keep"] = (not ports[i]["keep"]) if verb == "k" else (verb == "on")
        elif verb == "t":
            spec, _, tname = rest.rpartition(" ")
            try:
                tv = xhub.parse_type(tname)
                for i in xhub.parse_selection(spec, ports):
                    ports[i]["type"] = xhub.TYPE_NAMES.get(tv, tv)
            except ValueError as e:
                print(f"  Error: {e}")
                _ask("  Press Enter...")
        elif verb == "l":
            spec, _, text = rest.partition(" ")
            clean = xhub.sanitize_comment(text)
            for i in xhub.parse_selection(spec, ports):
                ports[i]["label"] = clean
        elif verb == "a" and rest.strip() == "auto":
            done = xhub.infer_adrs(ports)
            print("  Inferred:", ", ".join(done) if done else "none")
            _ask("  Press Enter...")


def _xhub_submenu(sess: UnifiedSession) -> None:
    while True:
        _header("XHUB-Mapper (Kext-less ACPI USB Port Mapping)")
        xs = sess.get_xhub_state()
        print(f"  ACPI Source:   {xs['acpi_label'] or 'Not loaded'}")
        print(f"  Controllers:   {len(xs['controllers'])} visible ({xs['live_count']} active, {xs['ghost_count']} ghosts)")
        print(f"  Darwin Check:  {'OSDW ()' if xs['darwin_check'] == 'osdw' else '_OSI (\"Darwin\")'}")
        print(f"  Include in EFI Build: {'YES' if xs['include_in_build'] else 'NO'}")
        print(f"  iasl:          {xs['iasl_path'] or 'Not found'}\n")

        print("  1. Load ACPI folder / DSDT / SSDT")
        print("  2. Edit USB Controllers & Ports")
        print("  3. Import USBMap (.plist) / USBToolBox (usb.json) / ports.json")
        print("  4. Save ports.json")
        print("  5. Toggle Darwin Check (_OSI <-> OSDW)")
        print("  6. Toggle Show Ghost Controllers")
        print("  7. Standalone Compile & Install to Existing EFI (Single Merged SSDT)")
        print("  B. Back to Main Menu\n")

        ch = _ask("  Select: ").strip().lower()
        if ch in ("b", "back"):
            return
        try:
            if ch == "1":
                raw = _ask("  Path to ACPI folder or DSDT/SSDT: ").strip()
                if raw:
                    res = sess.load_xhub_acpi([raw])
                    print(f"  Loaded {res['tables_loaded']} table(s), found {res['controllers_total']} hub(s).")
                    _ask("  Press Enter...")
            elif ch == "2":
                ctrls = sess.xhub_controllers
                if not ctrls:
                    print("  Load ACPI tables first.")
                    _ask("  Press Enter...")
                    continue
                for idx, c in enumerate(ctrls, 1):
                    sel = sum(bool(p["keep"]) for p in c["ports"])
                    print(f"  {idx}. {c['path']}.{c['hub']} [{sel}/{xhub.MAX_PORTS}] - {c.get('live_info', '')}")
                pick = _ask("  Controller number: ").strip()
                if pick.isdigit() and 1 <= int(pick) <= len(ctrls):
                    _edit_xhub_controller(ctrls[int(pick) - 1])
            elif ch == "3":
                raw = _ask("  Path to ports.json / usb.json / USB.plist: ").strip()
                if raw:
                    res = sess.import_xhub_port_file(raw)
                    print(f"  Import complete: {res['mode']}")
                    _ask("  Press Enter...")
            elif ch == "4":
                out = sess.save_xhub_ports_json()
                print(f"  Saved to {out}")
                _ask("  Press Enter...")
            elif ch == "5":
                sess.xhub_darwin_check = "osdw" if sess.xhub_darwin_check == "osi" else "osi"
            elif ch == "6":
                sess.xhub_show_ghosts = not sess.xhub_show_ghosts
            elif ch == "7":
                efi = _ask("  Target EFI/OC folder (Enter to compile only): ").strip() or None
                res = sess.generate_and_install_xhub_standalone(efi_dir=efi, merge_into_single_ssdt=True)
                print(f"  Compiled: {res['aml_path']}")
                if res.get("install"):
                    print(f"  Installed single unified AML: {res['install']['installed_aml']}")
                _ask("  Press Enter...")
        except Exception as e:
            print(f"\n  ERROR: {e}")
            _ask("  Press Enter...")


def _pci_cosmetic_submenu(sess: UnifiedSession) -> None:
    while True:
        _header("PCI Cosmetic SSDT (macOS Unsupported Devices — Zero-Conflict)")
        pc = sess.get_pci_cosmetic_state()
        print(f"  Devices Found:      {pc['total_count']} ({pc['enabled_count']} enabled, {pc['conflict_count']} conflicts skipped)")
        print(f"  Include in Build:   {'YES' if pc['include_in_build'] else 'NO'}")
        print(f"  Output Mode:        {'Separate SSDT-PCICOSM.aml' if pc['separate_ssdt'] else 'Merged into ' + sess.unified_ssdt_name + '.aml'}")
        print(f"  Only Unsupported:   {'YES' if pc['only_unsupported'] else 'NO'}\n")

        if os.name == "nt":
            print("  1. Scan Live Windows PCI Devices")
        print("  2. Load Unsupported PCI Devices from Hardware Report")
        print("  3. List / Toggle Devices")
        print("  4. Toggle Separate SSDT-PCICOSM.aml vs Unified Merge")
        print("  5. Toggle Only Unsupported in macOS")
        print("  6. Export Standalone SSDT-PCICOSM.dsl + .aml")
        print("  B. Back to Main Menu\n")

        ch = _ask("  Select: ").strip().lower()
        if ch in ("b", "back"):
            return
        try:
            if ch == "1" and os.name == "nt":
                res = sess.scan_windows_pci_cosmetic()
                print(f"  Scanned {res['total_count']} device(s), {res['enabled_count']} ready.")
                _ask("  Press Enter...")
            elif ch == "2":
                res = sess.refresh_pci_cosmetic_from_report()
                print(f"  Loaded {res['total_count']} device(s), {res['enabled_count']} ready.")
                _ask("  Press Enter...")
            elif ch == "3":
                for i, d in enumerate(sess.pci_cosmetic_devices, 1):
                    mark = "[x]" if (d.enabled and not d.conflict_reason) else "[ ]"
                    note = f" (SKIPPED: {d.conflict_reason})" if d.conflict_reason else ""
                    print(f"  {i:>2}. {mark} {d.acpi_path:<24} {d.name} [{d.device_type}]{note}")
                pick = _ask("  Toggle # (or Enter): ").strip()
                if pick.isdigit() and 1 <= int(pick) <= len(sess.pci_cosmetic_devices):
                    idx = int(pick) - 1
                    sess.update_pci_cosmetic_device(idx, {"enabled": not sess.pci_cosmetic_devices[idx].enabled})
            elif ch == "4":
                sess.pci_cosmetic_separate_ssdt = not sess.pci_cosmetic_separate_ssdt
            elif ch == "5":
                sess.pci_cosmetic_only_unsupported = not sess.pci_cosmetic_only_unsupported
            elif ch == "6":
                res = sess.generate_pci_cosmetic_standalone()
                print(f"  Compiled: {res['aml_path']} ({res['included_count']} device(s))")
                _ask("  Press Enter...")
        except Exception as e:
            print(f"\n  ERROR: {e}")
            _ask("  Press Enter...")


def run_cli(sess: UnifiedSession) -> None:
    while True:
        _header(f"{__app_name__} v{__version__} (CLI Mode)")
        st = sess.get_state_summary()
        print(f"  Hardware Report: {st['hardware_report_path'] or 'Not loaded'}")
        if st["hardware_report_path"]:
            print(f"  Motherboard:     {st['motherboard'].get('Name', 'Unknown')}")
            print(f"  macOS Target:    {st['macos_name']} ({st['macos_version']})")
            print(f"  SMBIOS:          {st['smbios_model']}")
        print(f"  XHUB Mapper:     {st['xhub']['acpi_label'] or 'Not loaded'} ({len(st['xhub']['controllers'])} hub(s))")
        print(f"  ACPI Output:     SINGLE UNIFIED FILE -> {sess.unified_ssdt_name}.aml\n")

        if os.name == "nt":
            print("  E. Export Hardware Report (Windows Hardware Sniffer)")
        print("  1. Load Hardware Report (.json)")
        print("  2. Select macOS Version")
        print("  3. Customize ACPI Patches (OpCore)")
        print("  4. Customize Kexts (OpCore)")
        print("  5. Customize SMBIOS Model")
        print("  6. XHUB USB Port Mapper (Kext-less ACPI)")
        print("  7. PCI Cosmetic SSDT (macOS Unsupported Devices)")
        print("  8. Standalone Merge Multiple SSDT/DSDT into 1 File")
        print("  9. Build Unified OpenCore EFI (Single SSDT Output)")
        print("  Q. Quit\n")

        opt = _ask("  Select option: ").strip().lower()
        if opt == "q":
            return
        try:
            if opt == "e" and os.name == "nt":
                sess.export_hardware_report_windows()
                print("  Hardware report exported and analyzed.")
                _ask("  Press Enter...")
            elif opt == "1":
                rp = _ask("  Path to Report.json: ").strip()
                if rp:
                    sess.load_hardware_report(rp)
                    print("  Report loaded and compatibility checked.")
                    _ask("  Press Enter...")
            elif opt == "2":
                vers = sess.get_available_macos_versions()
                if not vers:
                    print("  Load Hardware Report first.")
                    _ask("  Press Enter...")
                    continue
                for v in vers:
                    tag = " [OCLP]" if v["requires_oclp"] else ""
                    sug = " (Suggested)" if v["suggested"] else ""
                    print(f"    {v['major']}. {v['name']}{tag}{sug}")
                pick = _ask("  Enter Darwin major version (e.g. 24): ").strip()
                if pick:
                    sess.select_macos_version(pick)
            elif opt == "3":
                sess.ac.customize_patch_selection()
            elif opt == "4":
                if sess.macos_version:
                    sess.k.kext_configuration_menu(sess.macos_version)
            elif opt == "5":
                if sess.customized_hardware and sess.macos_version:
                    sess.smbios_model = sess.s.customize_smbios_model(
                        sess.customized_hardware, sess.smbios_model, sess.macos_version
                    )
                    sess.set_smbios_model(sess.smbios_model)
            elif opt == "6":
                _xhub_submenu(sess)
            elif opt == "7":
                _pci_cosmetic_submenu(sess)
            elif opt == "8":
                src = _ask("  Path to folder with .dsl/.aml SSDTs: ").strip()
                if src:
                    res = sess.merge_acpi_files_standalone([src])
                    print(f"  Merged {len(res['merged_sources'])} file(s) -> {res['aml_path'] or res['dsl_path']}")
                    _ask("  Press Enter...")
            elif opt == "9":
                res = sess.build_unified_efi(progress_cb=lambda s, p: print(f"  [{p:3d}%] {s}"))
                print("\n  BUILD SUCCESSFUL!")
                print(f"  EFI Folder:     {res['efi_dir']}")
                print(f"  Unified SSDT:   {res['unified_aml']}")
                print(f"  Merged Sources: {', '.join(res['merged_ssdts'])}")
                if res["bios_requirements"]:
                    print("  BIOS Checklist:")
                    for req in res["bios_requirements"]:
                        print(f"    - {req}")
                _ask("\n  Press Enter...")
        except Exception as e:
            print(f"\n  ERROR: {e}")
            _ask("  Press Enter...")
