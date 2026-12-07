# OpCore XHUB Studio

[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.9%2B-green.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey.svg)](#panduan-pakai)

**OpCore XHUB Studio** adalah aplikasi standalone terpadu (Desktop Web UI + CLI/TUI, 100% Python stdlib tanpa dependency eksternal) yang menggabungkan pembuatan OpenCore EFI otomatis, **XHUB USB Port Mapper (kext-less)**, **AST DSDT Auto-Analyzer**, **Live macOS & Windows Hardware Scanner**, **PCI Cosmetic SSDT**, **Fn Brightness SSDT Studio**, **macOS Recovery Downloader & USB Creator**, **OCAT Config Studio**, dan **Single-File Unified SSDT Merger** menjadi **1 aplikasi utuh**.

![OpCore XHUB Studio — Hardware & macOS](docs/images/01-hardware-macos.png)

## Tampilan Aplikasi

| Tab 2 — ACPI Patches & Unified SSDT | Tab 3 — Kexts per Kategori Perangkat |
| :---: | :---: |
| ![ACPI Patches](docs/images/02-acpi-patches.png) | ![Kexts per Kategori](docs/images/03-kexts-categories.png) |
| **Tab 4 — XHUB USB Mapper (Scan Active USB)** | **Tab 4 — Tabel Port USB & Internal `0xFF`** |
| ![XHUB USB Mapper](docs/images/04-xhub-usb-mapper.png) | ![XHUB Port Table](docs/images/04b-xhub-port-table.png) |
| **Tab 5 — PCI Cosmetic SSDT** | **Tab 6 — Build Unified EFI** |
| ![PCI Cosmetic SSDT](docs/images/05-pci-cosmetic.png) | ![Build Unified EFI](docs/images/06-build-unified-efi.png) |

> 📖 **Panduan Bergambar Step-by-Step Lengkap:** lihat **[PANDUAN-LENGKAP.md](PANDUAN-LENGKAP.md)**.

---

## Fitur Utama

1. **1× Load untuk Semua Tab (Tab 1 — Hardware & macOS)**
   - **Scan from This Mac** *(macOS, tanpa `sudo`)*: membaca CPU, GPU, Network, Audio, USB, NVMe, PCI Path & ACPI Path langsung via `sysctl`, `ioreg`, dan `system_profiler` → otomatis menghasilkan `SysReport/Report_macOS.json`.
   - **Export Hardware Report (Windows)**: mengekstrak `SysReport/Report.json` + `SysReport/ACPI` otomatis lewat Hardware Sniffer.
   - **Input `.aml` / `.dsl` (Single & Multi-File)**: muat 1 file `DSDT.aml`/`.dsl`, beberapa file `DSDT + SSDT` sekaligus, atau folder ACPI — langsung mengisi ringkasan hardware, versi macOS, SMBIOS, ACPI Patches, Kexts, XHUB USB Mapper, dan PCI Cosmetic SSDT (bisa langsung **Build Unified EFI** bahkan tanpa `Report.json`).
   - **Copy SMBIOS Lama**: salin Serial, MLB, UUID & ROM dari `config.plist` lama agar iServices tetap aman.
2. **AST / Scope-Aware DSDT Auto-Analyzer (Tab 2 & Tab 3)**
   - Membedakan **Desktop vs Laptop** secara akurat (mengabaikan stub BIOS AMI Desktop dengan `_STA -> Return (Zero)`).
   - Otomatis mengenali **Profil Kombinasi Platform**:
     - **AMD Ryzen Mobile Laptop (APU Vega)** → otomatis memilih `NootedRed` + `SMCRadeonSensors` + `HibernationFixup` + `AppleMCEReporterDisabler` + `ForgedInvariant` + AMD GPIO (`AMDI0030`) + `VoodooI2C`/`VoodooI2CHID` atau `VoodooRMI`/`VoodooSMBus` + OEM SMC (`YogaSMC`, `AsusSMC`, HP `CMOS` + `RTCMemoryFixup`).
     - **Intel Desktop (Gen 12–14 Hybrid / Modern)** → `FakeEC`, `PLUG`, `RTCAWAC`, `USBX`, `PMC`, `CpuTopologyRebuild`, `SMCSuperIO`.
     - **Intel Laptop (iGPU / Dual-GPU `_OFF`)** → `PNLF`, `BATP`, `ECEnabler`, `GPI0`, `XOSI`, `PRW` (`0x0D`/`0x6D`), `Disable Devices` (dGPU `_OFF`), Dell `SMCDellSensors`.
     - **Intel HEDT (X79 / X99 / X299)** → `UNC`, `APIC`, `RTC0`, `AppleMCEReporterDisabler`, `CpuTscSync`.
   - **Anti-Konflik Kext Otomatis**: menjamin 1-paket wajib aktif bersama dan mencegah bentrok antar GPU kext, Wi-Fi family, Bluetooth family, I2C satellite, LAN, SATA, Card Reader, TSC, serta XHUB vs USB kexts.
3. **XHUB USB Port Mapper — 100% Kext-less (Tab 4)**
   - Memetakan hingga 15 port USB per controller langsung di ACPI (`SSDT-XHUB`) dengan import/export `ports.json`, `usb.json` (USBToolBox), dan `USB.plist` (USBMap).
4. **PCI Cosmetic SSDT (Tab 5)**
   - Mendukung **Load DSDT (`.aml`/`.dsl`)**, **Scan Mac PCI** (macOS), **Scan Windows PCI** (Windows), dan **Load from Report.json** untuk menyuntikkan `AAPL,slot-name`, `device_type`, dan `model` secara aman tanpa konflik `_DSM`.
5. **Single-File Unified SSDT Merger (Tab 6 & Utility)**
   - Menggabungkan seluruh SSDT (`SSDT-EC`, `SSDT-PLUG`, `SSDT-RTCAWAC`, `SSDT-USBX`, `SSDT-PNLF`, `SSDT-XHUB`, `SSDT-PCICOSM`, `SSDT-BKEY`, dll.) menjadi **1 file tunggal `EFI/OC/ACPI/SSDT-UNIFIED.aml`** tanpa file SSDT terpecah.
6. **Utility Tools Terintegrasi**
   - **AppleALC Audio Studio** (`codec_dump.txt` analyzer, visualisasi routing SVG Hex+Dec, generator `PlatformsXX.xml`/`layoutXX.xml`/`PinConfig`/`alc-verb`, dan **AppleALC Slim Builder** khusus 1 codec + 1 Layout-ID).
   - **Fn Brightness SSDT Studio**, **macOS Downloader & USB Creator**, **OCAT Config Studio** (validasi `ocvalidate`, migrasi skema, mount/backup/deploy ESP), serta **UI Style Manager** (10 tema + 3 chrome).

---

## Panduan Pakai

> 📖 **Panduan Bergambar Lengkap (Step-by-Step + Screenshot):** baca **[PANDUAN-LENGKAP.md](PANDUAN-LENGKAP.md)** untuk tutorial visual setiap tab (`docs/images/`).

### Persyaratan
- **Python 3.9+** (tanpa `pip install` — 100% Python standard library).
- **macOS, Windows, atau Linux**.
- `iasl` (otomatis diunduh/ditemukan oleh engine saat dekompilasi atau kompilasi `.aml`/`.dsl`).

### 1. Menjalankan Aplikasi

#### macOS
```bash
cd "Tool Hackie"
python3 OpCore-XHUB.py --port 8765
```
Atau klik ganda **`OpCore-XHUB.command`**, lalu buka `http://127.0.0.1:8765`.

#### Windows
- Klik ganda **`OpCore-XHUB.vbs`** (membuka jendela Desktop App tanpa CMD), atau jalankan **`OpCore-XHUB.bat`** / `python OpCore-XHUB.py`.

#### Linux
```bash
python3 OpCore-XHUB.py --web --port 8765
```

### 2. Alur Penggunaan Cepat (Workflow 6 Langkah)

1. **Tab 1 — Hardware & macOS**
   - Pilih salah satu cara input:
     - **Di macOS**: klik **Scan from This Mac** untuk membaca seluruh hardware Mac ini langsung.
     - **Di Windows**: klik **Export Hardware Report (Windows)** atau **Browse Report.json**.
     - **Dari file DSDT/SSDT**: klik **Browse .aml / .dsl** (bisa pilih 1 atau beberapa file `DSDT + SSDT` sekaligus) atau tempel path ke kolom input lalu tekan `Enter` / klik **Load AML / DSL**.
   - Pilih **Target Hardware Type** (`Auto` / `Desktop` / `Laptop`), **Target macOS Version**, dan **SMBIOS Model** (opsional: klik **Copy SMBIOS from Old config.plist**).
2. **Tab 2 — ACPI Patches**
   - Periksa profil kombinasi & patch ACPI yang otomatis tercentang. Atur nama file output tunggal (default: `SSDT-UNIFIED`). Patch **`USBX`** aman & saling melengkapi dengan **XHUB USB Mapper** (biarkan **`USB Reset`** tetap nonaktif).
3. **Tab 3 — Kexts**
   - Periksa kext yang otomatis dipilih; aturan anti-konflik akan otomatis menjaga dependensi 1-paket dan mematikan kext yang bentrok.
4. **Tab 4 — XHUB USB Mapper**
   - Klik **Scan Active USB** untuk langsung menerapkan perangkat aktif ke tabel port controller, lalu verifikasi fisik USB 2.0 (`HSxx`) & USB 3.0 (`SSxx`) hingga maksimal 15 port aktif per controller (`USB 2`, `USB 3`, `Type-C`, `Internal` untuk Bluetooth), dan klik **Save ports.json** bila ingin disimpan.
5. **Tab 5 — PCI Cosmetic SSDT** *(opsional)*
   - Klik **Load DSDT (.aml / .dsl)**, **Scan Mac PCI** / **Scan Windows PCI**, atau **Load from Report.json** → **Preview SSDT** → aktifkan *Include in EFI Build* atau *Export SSDT-PCICOSM.aml*.
6. **Tab 6 — Build Unified EFI**
   - Klik **Build Unified EFI** → hasil EFI lengkap tersimpan di `Results/EFI/` dengan **1 file `EFI/OC/ACPI/SSDT-UNIFIED.aml`**.

> [!NOTE]
> **Catatan Alami untuk Mesin Lain:**
> Jika di mesin lain hanya memuat file `DSDT.aml` saja (tanpa `Report.json`), DSDT memang tidak menyimpan PCI ID kartu **Wi-Fi**, **LAN Ethernet**, **Audio Codec**, dan **dGPU diskrit**. Jadi untuk hasil 100% akurat di mesin lain, tetap disarankan menggabungkan **`Report.json` (Windows)** / **`Scan from This Mac` (macOS)** + **DSDT/ACPI**.

### 3. Mode CLI & Subcommand

```bash
# Mode interaktif CLI/TUI
python3 OpCore-XHUB.py --cli

# Scan ACPI untuk USB hubs
python3 OpCore-XHUB.py scan SysReport/ACPI --report SysReport/Report.json -o Results/ports.json

# Generate & install SSDT-XHUB (gabung menjadi 1 SSDT tunggal)
python3 OpCore-XHUB.py generate Results/ports.json --efi Results/EFI

# Gabungkan banyak file .dsl/.aml menjadi 1 SSDT tunggal
python3 OpCore-XHUB.py merge path/to/ACPI_folder -n SSDT-UNIFIED

# Jalankan seluruh unit test verifikasi
python3 OpCore-XHUB.py test
```

---

## Thanks Note & Credits

Proyek ini dapat terwujud berkat kerja keras para developer dan kontributor open-source di komunitas Hackintosh. Terima kasih sebesar-besarnya kepada:

### Engine & Core Tools
- **[lzhoang2801 — OpCore-Simplify](https://github.com/lzhoang2801/OpCore-Simplify)** — Base engine pembuatan EFI OpenCore, Compatibility Checker, Hardware Customizer, Kext Maestro, Config Prodigy, dan Report Validator.
- **[5T33Z0 — XHUB-Mapper, OC-Little-Translated & AppleALC-Guides](https://github.com/5T33Z0/AppleALC-Guides)** — Engine USB Port Mapping kext-less (`SSDT-XHUB`), dokumentasi hotpatch ACPI, serta panduan & referensi `AppleALC Slim Builder` + `AppleALC_Layout-ID` untuk `core/applealc_studio.py`.
- **[CorpNewt — SSDTTime & ProperTree](https://github.com/corpnewt/SSDTTime)** — Engine ACPI/DSDT analysis & SSDT hotpatch (`ACPIGuru`), `macrecovery`, dan inspirasi utilitas plist.
- **[headkaze — Hackintool (`PCIDevice.swift`)](https://github.com/headkaze/Hackintool)** — Referensi logika PCI path, slot-name, class-code, dan ACPI cosmetic `_DSM` yang diporting ke `core/pci_cosmetic.py`.
- **[andreszerocross](https://github.com/andreszerocross)** — Referensi sample patch SSDT yang menjadi dasar analisis patch PCI cosmetic (`_DSM`) dan rename ACPI di `core/pci_cosmetic.py`.
- **[ic005k — OCAuxiliaryTools (OCAT)](https://github.com/ic005k/OCAuxiliaryTools)** — Inspirasi arsitektur validasi, migrasi skema, preset, dan manajemen ESP pada `core/ocat_engine.py`.
- **[Intel ACPICA (`iASL`)](https://www.acpica.org/)** — Compiler & disassembler AML/ASL standar industri.

### Bootloader, Kexts & Kernel Patches
- **[Acidanthera](https://github.com/acidanthera)** — `OpenCorePkg`, `ocvalidate`, `macrecovery`, `Lilu`, `VirtualSMC` (+ plugins), `WhateverGreen`, `AppleALC`, `RestrictEvents`, `NVMeFix`, `HibernationFixup`, `BrightnessKeys`, `CpuTscSync`, `RTCMemoryFixup`, `BrcmPatchRAM`, `AirportBrcmFixup`, `VoodooPS2`, `FeatureUnlock`, `CryptexFixup`, `DebugEnhancer`.
- **[ChefKissInc](https://chefkissinc.github.io/)** — `NootedRed` (AMD Ryzen Vega APU), `NootRX` (AMD Navi 22), `ForgedInvariant`, `SMCRadeonSensors`.
- **[AMD-OSX — AMD_Vanilla](https://github.com/AMD-OSX/AMD_Vanilla)** — OpenCore kernel patches untuk prosesor AMD Ryzen & Threadripper.
- **[OpenIntelWireless](https://github.com/OpenIntelWireless)**, **[DexterSLamb](https://github.com/DexterSLamb/itlwm)**, **[retropineaple — ForbiddenItlwm](https://github.com/retropineaple/ForbiddenItlwm)**, **[kgp-macPro — AirportItlwm-Tahoe](https://github.com/kgp-macPro/AirportItlwm-Tahoe)**, **[Ersiter — Eric-AirportItlwm](https://github.com/Ersiter/Eric-AirportItlwm)** — `itlwm`, `AirportItlwm`, `IntelBluetoothFirmware`, serta dukungan Sonoma/Sequoia/Tahoe & Intel Wi-Fi 7 BE200.
- **[VoodooI2C](https://github.com/VoodooI2C/VoodooI2C)**, **[VoodooSMBus](https://github.com/VoodooSMBus/VoodooSMBus)**, **[VoodooRMI](https://github.com/VoodooSMBus/VoodooRMI)**, **[AlpsHID](https://github.com/blankmac/AlpsHID)** — Driver touchpad I2C, SMBus, RMI4, dan ALPS.
- **[1Revenger1 — ECEnabler](https://github.com/1Revenger1/ECEnabler)** — Pembacaan field baterai EC >8-bit tanpa patch DSDT manual.
- **[hieplpvip — AsusSMC](https://github.com/hieplpvip/AsusSMC)**, **[zhen-zen — YogaSMC](https://github.com/zhen-zen/YogaSMC)**, **[Xiashangning — BigSurface](https://github.com/Xiashangning/BigSurface)** — Dukungan SMC & hotkey khusus laptop ASUS, Lenovo, dan Microsoft Surface.
- **[Mieze](https://github.com/Mieze)**, **[SongXiaoXi — AppleIGC](https://github.com/SongXiaoXi/AppleIGC)** — `RealtekRTL8111`, `LucyRTL8125Ethernet`, `IntelMausiEthernet`, `AtherosE2200Ethernet`, dan `AppleIGC`.
- **[0xFireWolf — RealtekCardReader](https://github.com/0xFireWolf/RealtekCardReader)** & `RealtekCardReaderFriend`.
- **[b00t0x — WhateverXe](https://github.com/b00t0x/WhateverXe-Graphics)**, **[RX4Darwin — AMDRadeonRDNA4](https://github.com/RX4Darwin/AMDRadeonRDNA4.kext)**, **[luuumi-dev — NullArc](https://github.com/luuumi-dev/nullarc)**, **[NullMoth — nvidia-macos-driver](https://github.com/nullmoth/nvidia-macos-driver)** — Driver grafis eksperimental Intel Xe, AMD RDNA 3/4, dan NVIDIA GTX/RTX.
- **[laobamac — SimpleBCM & SimpleHDA](https://github.com/laobamac)**, **[hamedafra — WiFiTahoeBridge](https://github.com/hamedafra/WiFiTahoeBridge)** — Driver Wi-Fi Broadcom & Audio rootless macOS Tahoe.
- **[FranciumOS-org — AirPort_RTW89](https://github.com/FranciumOS-org/AirPort_RTW89)** & **[JoMei9019-real — Feixiao](https://github.com/JoMei9019-real/Feixiao)** — Driver Wi-Fi Realtek `rtw89` & `rtw88` (`RTL8852`/`RTL8922`/`RTL8821CE`).
- **[watchthelight-labs — WTLWireless](https://github.com/watchthelight-labs/WTLWireless)**, **[HackSucks — AirportMtwlm](https://github.com/HackSucks/mtwlm)**, **[yusufcanyavic — YYavicWiFi](https://github.com/yusufcanyavic/YYavicWiFi)** — Driver Wi-Fi & Bluetooth eksperimental MediaTek (`MT7921`, `MT7922 / RZ616`, `MT7925 / RZ717`).
- **[f0xeri — qwz-macos](https://github.com/f0xeri/qwz-macos)** — `QwzWifi` & `QwzAirport` untuk Qualcomm FastConnect 7800 (`WCN7850 / NCM865`).

### Dokumentasi & Referensi DSDT / ACPI
- **[Dortania — OpenCore Install Guide & Getting Started With ACPI](https://dortania.github.io/Getting-Started-W-ACPI/)** — Panduan rujukan utama OpenCore & ACPI.
- **[Daliansky — OC-little](https://github.com/daliansky/OC-little)** — Kumpulan hotpatch SSDT lanjutan.
- **[RehabMan — Laptop-DSDT-Patch](https://github.com/RehabMan/Laptop-DSDT-Patch)** — Referensi pola klasik DSDT laptop (`battery`, `graphics`, `system`, `usb`, `syntax`).
- **Komunitas Olarila & Kontributor Ryzen Mobile DSDT Collection** — Referensi DSDT lintas vendor laptop & chipset yang membantu penyempurnaan AST DSDT Analyzer.

---

## Lisensi

Proyek ini dirilis di bawah lisensi **[BSD 3-Clause License](LICENSE)** agar 100% kompatibel dengan seluruh proyek upstream yang menjadi basisnya:
- `OpCore-Simplify` (lzhoang2801) — **BSD-3-Clause**
- `XHUB-Mapper` (5T33Z0) — **MIT**
- `SSDTTime` (CorpNewt) — **MIT**

> **Disclaimer:** Proyek ini ditujukan untuk edukasi dan kemudahan konfigurasi OpenCore EFI. Selalu backup EFI Anda sebelum melakukan perubahan pada partisi ESP.
