# OpCore XHUB Studio — Catatan Progres & Upgrade (6 Desember 2026)

Dokumen ini menyimpan seluruh progres pengembangan, perbaikan, dan hasil verifikasi pada sesi upgrade **DSDT / AML / DSL Input, Live macOS Scanner, AST DSDT Analyzer, dan PCI Cosmetic DSDT**.

---

## 1. File Baru & File yang Diubah

| File | Perubahan Utama |
|---|---|
| `core/macos_scanner.py` *(baru)* | Live hardware scanner untuk macOS (tanpa `sudo`) menggunakan `sysctl`, `ioreg -r -c IOPCIDevice -d 1 -a`, `AppleSmartBattery`, dan `system_profiler` → menghasilkan `SysReport/Report_macOS.json` yang 100% lolos `ReportValidator`. |
| `core/dsdt_analyzer.py` | - Ekstraksi `hardware_summary` langsung dari DSDT/SSDT (Motherboard, CPU, BIOS, GPU, Network, Audio, USB, ACPI Devices) untuk mode DSDT-only.<br>- Upgrade **AST / scope-aware** (`xhub.parse_tree` + `_is_sta_always_zero()` + `_strip_external_lines()`) agar stub BIOS Desktop AMI (`BAT0`/`LID0` dengan `_STA -> Return (Zero)`) tidak lagi salah terdeteksi sebagai Laptop.<br>- Dukungan penuh **AMD Ryzen Mobile (APU Vega)**: deteksi `GP17`/`VGA` → **`NootedRed`** + **`SMCRadeonSensors`** + `HibernationFixup`, AMD GPIO (`AMDI0030`), AMD I2C (`AMDI0010`/`AMDI0011`), `PNP0C50` → **`VoodooI2C` + `VoodooI2CHID`**, Synaptics/ThinkPad → `VoodooRMI` + `VoodooSMBus`, HP (`HPQ*`) → **`CMOS`** + **`RTCMemoryFixup`**.<br>- Pola **RehabMan / Olarila / Dortania**: instant-wake `_PRW 0x0D/0x6D`, scoped dual-GPU `_OFF` → `Disable Devices`, Dell OEM (`DLL0`/`DELL`) → `SMCDellSensors`, Intel Gen 12–14 Hybrid (`PC00`+`AWAC`+≥12 `ACPI0007`) → `CpuTopologyRebuild`, Intel HEDT (`UNC0`) → `CpuTscSync`, Card Reader (`RTSX`/`SDXC`) → `RealtekCardReader`+`Friend`, diagnostik EC >8-bit / `ADP1` / `Mutex` non-zero / Thunderbolt.<br>- Klasifikasi otomatis **Profil Kombinasi Platform (`profile`)**. |
| `core/pci_cosmetic.py` | Menambahkan `extract_from_acpi_sources()` untuk mengekstrak langsung seluruh device PCI (`_ADR` di bawah `PCI0`/`PC00`) dari DSDT/SSDT lengkap dengan `ACPI Path`, `PCI Path`, `AAPL,slot-name`, `device_type`, `model`, dan conflict check `_DSM`/`_OFF`. |
| `core/kext_rules.py` | - Menambahkan `"NootedRed": ["Lilu"]` ke `KEXT_BUNDLES`.<br>- Memperkuat Step 4 (Global Sweep) agar otomatis mencegah bentrok antar keluarga **Wi-Fi (`WIFI_FAMILIES`)** dan **Bluetooth (`BT_FAMILIES`)** meskipun tanpa klik toggle manual. |
| `core/unified_session.py` | - `load_xhub_acpi(..., allow_no_usb=True)` + dukungan input multi-file (`;` atau list).<br>- Mode DSDT-only untuk `select_macos_version()`, `set_smbios_model()`, `get_available_macos_versions()`, dan **`build_unified_efi()`** (via `_build_dsdt_fallback_hardware()`).<br>- `export_hardware_report_macos()` & `export_hardware_report_system()` untuk **Scan from This Mac**.<br>- `load_pci_cosmetic_from_dsdt()`, `scan_macos_pci_cosmetic()`, dan `scan_live_pci_cosmetic()` untuk Tab 5.<br>- Fix reset kext lama sebelum `active_groups` saat ganti DSDT, serta proteksi agar `Auto-Detect from DSDT` tidak menimpa Wi-Fi/BT/LAN/GPU akurat dari `Report.json`. |
| `core/ocat_engine.py` | Merapikan 3 pemanggilan `open(...)` menjadi `with open(...)` (menghilangkan seluruh `ResourceWarning: unclosed file`). |
| `web/server.py` | - Mendukung `multiple: true` pada `_native_browse()` & `POST /api/browse` (macOS AppleScript & Windows/Linux Tk).<br>- Endpoint `POST /api/report/export` mendukung Windows & macOS otomatis.<br>- Endpoint baru `POST /api/pci-cosmetic/load-dsdt` (single/multi-file) & `POST /api/pci-cosmetic/scan-windows` mendukung macOS & Windows.<br>- Parameter `allow_no_usb` pada `POST /api/xhub/load-acpi`. |
| `web/static/index.html` | - Menambahkan input path `.aml` / `.dsl`, tombol **Browse .aml / .dsl**, **Load AML / DSL**, dan indikator status DSDT/Profil pada Tab 1 (**Hardware & macOS**).<br>- Menambahkan tombol **Load DSDT (.aml / .dsl)** + input path DSDT pada Tab 5 (**PCI Cosmetic SSDT**). |
| `web/static/app.js` | - Menampilkan tombol **Scan from This Mac** (Tab 1) dan **Scan Mac PCI** (Tab 5) saat berjalan di macOS.<br>- Mendukung pemilihan multi-file `.aml`/`.dsl` & tekan `Enter` di Tab 1 & Tab 5.<br>- Mengaktifkan tombol **Build Unified EFI** saat `hardware_source === "dsdt"`.<br>- Menampilkan Profil Kombinasi & diagnostik DSDT di banner Tab 1 & Tab 2. |
| `tests/test_unified.py` | Menambahkan unit test `test_hardware_tab_aml_dsl_input`, `test_macos_live_hardware_scan`, serta perluasan `test_dsdt_auto_detect_desktop_and_laptop` (Ryzen Mobile HP/AMD + pola RehabMan Dell/`_PRW`/Dual-GPU/EC/Mutex). |

---

## 2. Hasil Verifikasi Akhir

- **Unit Test Lengkap** (`python3 -m unittest tests/test_unified.py -v`): **15/15 OK**, **0 `ResourceWarning`**.
- **Syntax Frontend** (`node --check web/static/app.js`): **OK**.
- **Koleksi 12 Laptop Ryzen Mobile** (`Acer`, `Asus`, `HP`, `Huawei`, `Lenovo`): **12/12 PERFECT** (0 missing kext, 0 false warning, `NootedRed` + `SMCRadeonSensors` + `VoodooI2CHID`/`VoodooRMI` + OEM kext/patch otomatis terpilih).
- **Uji `System DSDT.aml`**: terdeteksi akurat sebagai **`Desktop` (`Intel Desktop Gen 12–14 Hybrid`)** dengan `CpuTopologyRebuild` & `SMCSuperIO`, tanpa false positive Laptop, serta 61 PCI device terdeteksi di PCI Cosmetic SSDT.
- **Audit Bentrok Kext**: **100% CLEAN** di seluruh skenario (DSDT-only, `Report.json`, `Report.json + DSDT Auto-Detect`, dan 12 DSDT Ryzen Mobile).

---

## 3. Cara Menjalankan

```bash
cd "/Volumes/Apps & Game/Tool Hackie"
python3 OpCore-XHUB.py --port 8765
```
Atau klik ganda `OpCore-XHUB.command` lalu buka `http://127.0.0.1:8765`.
