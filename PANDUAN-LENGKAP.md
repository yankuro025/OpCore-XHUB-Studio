# Panduan Lengkap Penggunaan OpCore XHUB Studio

**OpCore XHUB Studio** adalah aplikasi *all-in-one* lintas-platform (Windows, macOS, Linux — *zero-dependency* Python stdlib) yang menggabungkan seluruh alur kerja Hackintosh ke dalam **1 aplikasi desktop**:

1. **OpCore-Simplify** — Auto-build OpenCore EFI dari `Report.json` + DSDT/ACPI.
2. **XHUB-Mapper v3.2.0** — USB Port Mapping 100% kext-less (`SSDT-XHUB`).
3. **Full-SSDT PCI Cosmetic** — Penamaan perangkat PCI di *System Information → PCI* secara bersih di ACPI.
4. **Single-SSDT Merger** — Semua SSDT digabung menjadi **1 file tunggal (`EFI/OC/ACPI/SSDT-UNIFIED.aml`)**.
5. **OCAT Config Studio** — Editor visual 8-section `config.plist`, `ocvalidate.exe` resmi, Smart Schema Sync, OpenCore/Kext Updater, Quirks Presets, Diff Viewer, dan ESP Mounter.
6. **macOS Downloader & USB Bootloader** — Download macOS Recovery resmi dari server Apple (`osrecovery.apple.com`) + 1-klik install ke USB flashdisk.

---

## 1. Persyaratan & Cara Menjalankan

- **Python 3.9+** (tidak perlu `pip install` library eksternal).
- **Koneksi internet** saat pertama kali mengunduh OpenCorePkg, Kexts, atau macOS Recovery.

### Windows
- **Disarankan:** Double-click **`OpCore-XHUB.vbs`** (membuka jendela aplikasi desktop langsung tanpa jendela CMD).
- **Alternatif:** Double-click **`OpCore-XHUB.bat`** atau jalankan lewat terminal:
  ```powershell
  python OpCore-XHUB.py
  ```

### macOS
- Double-click **`OpCore-XHUB.command`** atau jalankan di Terminal:
  ```bash
  python3 OpCore-XHUB.py
  ```
- Jika Finder menampilkan *"could not be executed because you do not have appropriate access privileges"* (karena file disalin dari Windows/USB/Drive sehingga izin eksekusi `+x` hilang), jalankan perintah berikut **1 kali** di Terminal di dalam folder `Tool Hackie`:
  ```bash
  chmod +x OpCore-XHUB.command && xattr -dr com.apple.quarantine OpCore-XHUB.command 2>/dev/null || true
  ```
  *(Tips cepat: ketik `chmod +x ` lalu drag-and-drop file `OpCore-XHUB.command` dari Finder ke jendela Terminal, lalu tekan Enter.)*

### Mode CLI / Browser Khusus
```bash
python OpCore-XHUB.py --cli              # Mode terminal interaktif
python OpCore-XHUB.py --web --port 9000  # Buka di browser reguler pada port 9000
python OpCore-XHUB.py test               # Jalankan seluruh unit test verifikasi
```

---

## 2. Alur Utama Pembuatan EFI (Panduan Bergambar Tab 1 – Tab 6)

### Tab 1 — Hardware & macOS *(1× Load untuk Semua Modul)*

![Tab 1 — Hardware & macOS](docs/images/01-hardware-macos.png)

1. **Ambil / Muat Hardware Report:**
   - **Di Windows:** Jika belum punya `Report.json`, klik **Export Hardware Report (Windows)** — aplikasi otomatis mengekstrak `SysReport\Report.json` dan seluruh tabel ACPI (`SysReport\ACPI\*.aml`).
   - **Di macOS:** Klik **Scan from This Mac** untuk memindai hardware langsung.
   - **Dari Mesin Lain / File yang Sudah Ada:** Klik **Browse Report.json** (atau tempel path lalu **Load Report**). Tool otomatis mengisolasi report eksternal agar tidak tercampur ACPI/PCI PC lokal Anda.
   - **Mode DSDT-Only:** Jika hanya punya `.aml`/`.dsl`, klik **Browse .aml / .dsl** → **Load AML/DSL**.
2. **Pilih Target Hardware Type:**
   - **`Auto`** — Deteksi otomatis dari `Report.json` / DSDT.
   - **`Desktop PC`** — Menonaktifkan & menyembunyikan kext/patch khusus Laptop (`SMCBatteryManager`, `VoodooI2C`, `BrightnessKeys`, `SSDT-PNLF`, dll.).
   - **`Laptop`** — Mengaktifkan kext baterai, trackpad, dan backlight serta menyembunyikan sensor Desktop (`SMCSuperIO`).
3. **Pilih Target macOS & SMBIOS:**
   - Pilih versi macOS target (misalnya **macOS Sequoia 15** atau **macOS Tahoe 26**).
   - Pilih model **SMBIOS** yang sesuai (`MacPro7,1`, `iMac20,1`, `MacBookPro16,x`).
4. **Copy SMBIOS dari `config.plist` Lama *(Opsional)*:**
   - Klik **Copy SMBIOS from Old `config.plist`** agar `SystemProductName`, `SystemSerialNumber`, `MLB`, `SystemUUID`, dan `ROM` lama tetap dipertahankan.

---

### Tab 2 — ACPI Patches & Unified Single-SSDT

![Tab 2 — ACPI Patches](docs/images/02-acpi-patches.png)

1. **Unified Single-SSDT Settings:**
   - Semua patch SSDT OpCore + `SSDT-XHUB` + `SSDT-PCICOSM` digabung ke **1 file tunggal `SSDT-UNIFIED.aml`**.
   - Pastikan **`Include XHUB USB Port Map inside this single unified SSDT`** dan **`Auto-disable conflicting USB kexts`** tercentang.
   - Pastikan **`Tidy EFI Kexts (prune duplicate/unused PlugIns & disabled Kernel->Add entries)`** tetap aktif agar `EFI/OC/Kexts/` dan `config.plist -> Kernel -> Add` tetap ringkas dan bersih.
2. **`USBX` vs `USB Reset` dengan XHUB USB Mapper:**
   - **`USBX` (`SSDT-USBX`) TIDAK konflik** dengan **XHUB USB Mapper** (`SSDT-XHUB`): `USBX` menyuntikkan properti daya/arus USB Apple (`Device (USBX)` di `\_SB`), sedangkan `SSDT-XHUB` memetakan port di root hub (`RHUB` → `XHUB`). Keduanya **saling melengkapi dan aman aktif bersamaan**.
   - Patch **`USB Reset` harus tetap nonaktif** saat XHUB aktif karena dapat bentrok.
3. **Validasi DSDT Otomatis:** Patch yang tidak cocok dengan DSDT akan menampilkan peringatan *mismatch*.

---

### Tab 3 — Kexts *(Otomatis Optimal + Kategori per Device)*

![Tab 3 — Kexts per Device Category](docs/images/03-kexts-categories.png)

1. **Mode Otomatis Optimal *(Ramah Pemula)*:**
   - Begitu `Report.json` atau `DSDT` dimuat di Tab 1, seluruh kext wajib (`Lilu`, `VirtualSMC`), GPU (`WhateverGreen`/`NootRX`/`NootedRed`), Audio (`AppleALC` + otomatis `SimpleHDA` di macOS 26 Tahoe), Wi-Fi (`ForbiddenItlwm` + `BTLEAdvFixup` / `Broadcom` / `Realtek`), Bluetooth (`BlueToolFixup`), LAN Ethernet, Storage (`NVMeFix`), Sensor, dan aturan anti-konflik otomatis diaktifkan.
   - Jika sempat mengubah centang manual, klik **`Auto-Optimize (Recommended)`** kapan saja untuk kembali ke setelan paling optimal.
   - `CPUFriend` (+ `CPUFriendDataProvider`) dan `FeatureUnlock` sengaja bersifat opsional manual; `XHCI-unsupported` otomatis dimatikan saat XHUB aktif (hanya perlu dicentang manual bila controller USB tetap bermasalah).
2. **Akses Cepat per Kategori Device:**
   - Gunakan bar pill kategori (**`Semua Kategori`**, **`Aktif Saja`**, **Core / Required**, **Graphics / GPU**, **Audio**, **Wi-Fi**, **Bluetooth**, **Ethernet LAN**, **USB**, **Storage**, **Card Reader**, **Input**, **Sensors (VirtualSMC)**, **CPU / TSC Sync**, **Brand Specific**, **Extras**) atau ketik di kotak **Filter kexts...**.

---

### Tab 4 — XHUB USB Mapper *(Scan USB Aktif + Verifikasi Fisik)*

![Tab 4 — XHUB USB Mapper](docs/images/04-xhub-usb-mapper.png)

![Tab 4 — Tabel Port & Status LIVE](docs/images/04b-xhub-port-table.png)

1. **Pindai & Terapkan Perangkat USB Aktif Otomatis:**
   - Klik **`Scan Active USB`** untuk membaca controller & perangkat USB yang sedang aktif (`Windows PnP` / `macOS IORegistry` / `Report.json`).
   - Hasil scan langsung **diterapkan otomatis** ke baris port controller dengan badge **`LIVE`** (kolom **`Use`** tercentang, **`Label / Comment`** terisi nama perangkat, dan Bluetooth otomatis diset ke **`internal`** / `0xFF`).
2. **Wajib Verifikasi Fisik Manual:**
   - Tabel ACPI (`DSDT`/`SSDT`) hanya berisi deklarasi firmware OEM, bukan kabel fisik yang benar-benar terpasang. Colokkan perangkat **USB 2.0** (`HSxx`) & **USB 3.0** (`SSxx`) ke setiap port fisik satu per satu, lalu klik **Scan Active USB** (1 port USB 3.0 fisik dihitung 2 port: `HS` + `SS`).
   - Centang **maksimal 15 port** per controller, lalu atur kolom **`Connector Type (_UPC)`**:
     - `typea` (`0x00`) = USB 2.0 Type-A
     - `usb3-a` (`0x03`) = USB 3.0 Type-A
     - `typec-switch` (`0x09`) / `typec-noswitch` (`0x0A`) = USB Type-C
     - `internal` (`0xFF`) = Internal (Bluetooth / Webcam / Card Reader / RGB Header)
   - *Catatan:* Hub mati/kosong disembunyikan otomatis; centang **Show Dormant/Ghost Hubs** bila ingin menampilkannya.
3. **Simpan & Muat Ulang Mapping:**
   - Klik **Save ports.json** → tersimpan permanen di `Saved\ports.json` (aman dari overwrite saat build EFI). Di sesi berikutnya tinggal klik **Load Saved ports.json** (atau import `usb.json` / `USB.plist`).

---

### Tab 5 — PCI Cosmetic SSDT

![Tab 5 — PCI Cosmetic SSDT](docs/images/05-pci-cosmetic.png)

Menampilkan seluruh perangkat PCI agar tampil rapi di **macOS *System Information → PCI*** dengan `AAPL,slot-name` otomatis (`Built-In`, `Slot-1`, `M.2 Slot-1 (NVMe)`, dll.):
- **Full SSDT (`acpi_dsm`, `acpi_replace`, `acpi_new`, `acpi_xhci_dsm`):** Seluruh perangkat chipset, NVMe (termasuk opsi **NVMe → Apple SSD Controller**), SATA, Wi-Fi, LAN, Audio, dan USB XHCI digabung bersih ke **`SSDT-UNIFIED.aml`**.
- **Safe `DeviceProperties`:** Khusus **HDMI/DP Audio milik GPU diskrit** (`Navi HDMI/DP Audio`) otomatis ditempatkan di `DeviceProperties` aman tanpa menyentuh bridge `PEG` di ACPI.
- Anda bebas mengedit `Model`, `Type`, atau `Slot` serta menambahkan **Brand prefix** langsung sebelum build.

---

### Tab 6 — Build Unified EFI & Post-Install Guides

![Tab 6 — Build Unified EFI](docs/images/06-build-unified-efi.png)

1. Periksa 3 kartu ringkasan: **Target macOS & SMBIOS**, **Unified ACPI Output (`1 File: SSDT-UNIFIED.aml`)**, dan **USB Mapping Mode (`Kext-less ACPI (XHUB)`)**.
2. Klik **`Build Unified OpenCore EFI`**. Aplikasi otomatis mengunduh OpenCorePkg & Kexts ke `OCK_Files/`, menggabungkan semua SSDT ke **1 file `Results\EFI\OC\ACPI\SSDT-UNIFIED.aml`**, merapikan `EFI/OC/Kexts/` & `config.plist -> Kernel -> Add` (**Tidy EFI Kexts**), serta mengisi checklist **BIOS / UEFI Requirements**.
3. Periksa panel **Post-Install & Driver Guides** (panduan langkah lanjutan bila memakai driver khusus seperti `WhateverXe`, `AMDRadeonRDNA4`, `NullArc`, `NullMothNVIDIA`, `WiFiTahoeBridge`, `WTLWireless`, `AirportMtwlm`, `QwzWifi`, atau `AirportItlwm-Tahoe`).
4. Klik **`Open Results Folder`** untuk mengambil `Results\EFI`.

---

## 3. Panduan Utility Tools (Sidebar Bawah)

### 🍎 macOS Downloader & USB
Digunakan untuk membuat **USB Installer macOS (Online Recovery)** langsung dari Windows/macOS:
1. **Download macOS Recovery:**
   - Pilih versi macOS dari daftar (**macOS 26 Tahoe**, **15 Sequoia**, **14 Sonoma**, **13 Ventura**, **12 Monterey**, **11 Big Sur**, **10.15 Catalina**, **10.13 High Sierra**).
   - Klik **Download Recovery** — file resmi `BaseSystem.dmg` + `BaseSystem.chunklist` diunduh langsung dari `osrecovery.apple.com` ke `Saved\macOS_Recovery\<versi>\com.apple.recovery.boot\`.
2. **Install ke USB Bootloader (1-Klik):**
   - Colokkan flashdisk USB (format **FAT32** agar bisa boot UEFI) → klik **Scan USB Drives** → klik **Pilih USB Ini**.
   - Pilih image macOS Recovery yang sudah diunduh, pastikan **Copy OpenCore `EFI/`** dan **Copy `com.apple.recovery.boot/`** tercentang.
   - Klik **Install Bootloader + macOS Recovery ke USB**.
   - *Pengaman:* Drive sistem Windows (`C:\`) otomatis diblokir, dan `EFI` lama di USB otomatis di-backup ke `Saved\EFI_Backups\`.

---

### 🛠 OCAT Config Studio *(OCAuxiliaryTools Native)*
Editor `config.plist` bergaya desktop **OCAuxiliaryTools**:
- **Top Ribbon Toolbar:**
  - **Results EFI / Open:** Buka `Results\EFI\OC\config.plist` atau file `config.plist` mana pun.
  - **Save:** Simpan perubahan (otomatis membuat backup di `Saved\EFI_Backups\` dan langsung menjalankan **`ocvalidate.exe`** resmi OpenCore 1.0.9).
  - **Scan EFI:** Memindai `EFI\OC\{ACPI,Kexts,Drivers,Tools}` di disk dan menambahkan file baru (termasuk nested `PlugIns/*.kext`) ke `config.plist`.
  - **Sync Schema:** Migrasi otomatis `config.plist` lama ke schema OpenCore terbaru (`Sample.plist`) — menambah key baru & membersihkan key usang tanpa menghapus pengaturan Anda.
  - **Indikator kanan atas (`No issues found` / `N issue(s)`):** Klik untuk membuka laporan lengkap `ocvalidate` dan audit titik hijau/merah keberadaan file di disk.
- **Mode Editor (`Config`):**
  - Rail kiri vertikal **8 Section** (`ACPI`, `Booter`, `DeviceProperties`, `Kernel`, `Misc`, `NVRAM`, `PlatformInfo`, `UEFI`) + sub-tab horizontal di kanan.
  - Tampilan **2-pane Master-Detail** untuk `DeviceProperties` & `NVRAM`.
  - Grid checkbox **Quirks** + tabel padat dengan tombol bawah `+ Add`, `− Remove`, `↑ Move Up`, `↓ Move Down`.
- **Mode `Sync OC`:** Cek selisih SHA-256 biner OpenCore & versi Kext terhadap cache `OCK_Files`, lalu 1-klik **Backup & Upgrade EFI + Schema**.
- **Mode `Database / Diff`:** Terapkan preset Quirks (Intel Desktop Gen 6–9 / Gen 10–14, Intel Laptop, AMD Ryzen) dalam 1 klik, serta bandingkan `config.plist` aktif terhadap `Sample.plist` atau backup lama.
- **Mode `ESP Mount`:** Deteksi partisi GPT EFI Windows/macOS, mount ESP (memerlukan *Run as Administrator* di Windows), backup EFI, dan deploy `Results\EFI` ke partisi tujuan.

---

### ⚙ Single-SSDT Merger
Utilitas mandiri untuk menggabungkan folder berisi banyak file `.dsl` / `.aml` (misalnya dari EFI lama) menjadi **1 file tunggal `SSDT-UNIFIED.aml`** lengkap dengan deduplikasi `External(...)` dan kompilasi `iasl.exe`.

---

## 4. Mode CLI & Otomatisasi

```bash
# Scan ACPI + korelasi Report.json -> simpan ports.json
python OpCore-XHUB.py scan SysReport/ACPI --report SysReport/Report.json -o Saved/ports.json

# Generate & install SSDT-XHUB (tergabung ke 1 SSDT tunggal di EFI)
python OpCore-XHUB.py generate Saved/ports.json --efi Results/EFI

# Gabungkan folder ACPI berisi banyak SSDT menjadi 1 file .aml
python OpCore-XHUB.py merge path/to/ACPI_folder -n SSDT-UNIFIED

# Jalankan seluruh unit test (10 test)
python OpCore-XHUB.py test
```

---

## 5. Struktur Folder Penting

| Folder / File | Fungsi |
| :--- | :--- |
| `Results/EFI/` | Output akhir OpenCore EFI siap copy/deploy ke USB atau partisi ESP |
| `Results/ACPI_Sources/` | Arsip `.dsl` individual sebelum digabung ke `SSDT-UNIFIED.aml` |
| `Saved/ports.json` | Simpanan permanen mapping USB XHUB (aman dari overwrite saat build) |
| `Saved/EFI_Backups/` | Backup otomatis `config.plist` dan folder `EFI` sebelum edit/upgrade/deploy |
| `Saved/macOS_Recovery/` | Simpanan permanen image macOS Recovery hasil download dari Apple |
| `OCK_Files/` | Cache lokal OpenCorePkg (`Sample.plist` & biner) serta seluruh Kexts |
| `SysReport/` | `Report.json` dan dump tabel ACPI (`*.aml`) dari hardware Anda |
| `Scripts/` | Engine OpCore + binary resmi `iasl.exe`, `acpidump.exe`, `ocvalidate.exe` |

---

## 6. Tips & Troubleshooting Cepat

- **Wi-Fi Broadcom (BCM4360) terkunci di 20 MHz:** Pastikan **`AirportBrcmFixup.kext`** (+ `AirPortBrcmNIC_Injector.kext`, **tanpa** `AirPortBrcm4360_Injector`) aktif dan tambahkan `brcmfx-country=#a` (atau `US`/`ID`) di `NVRAM -> boot-args`.
- **UI macOS agak laggy / micro-stutter di Intel Gen 12–14 (Alder/Raptor Lake):** Aktifkan **`CpuTscSync.kext`** dan hapus `ctrsmt=full` dari `boot-args` bila muncul stutter.
- **Boot Picker menampilkan banyak entry `NO NAME` / `EFI`:** Buka **OCAT Config Studio** → pastikan `Misc -> Boot -> HideAuxiliary = True` dan `Misc -> Security -> ScanPolicy = 2703107` (atau tambahkan file `.contentVisibility` berisi teks `Disabled` di folder `EFI\BOOT` partisi ESP lain).
- **Gagal validasi saat edit `config.plist`:** Klik tombol **Sync Schema** di **OCAT Config Studio** lalu **Save** untuk menyamakan key dengan OpenCore 1.0.9 secara otomatis.
- **Mount ESP gagal di Windows (*Access Denied*):** Klik kanan **`OpCore-XHUB.bat`** → **Run as Administrator**, lalu mount ulang dari tab **OCAT Config Studio → ESP Mount**.
