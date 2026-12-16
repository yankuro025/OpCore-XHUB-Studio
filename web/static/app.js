let appState = null;
let selectedCtrlIdx = 0;
let pollTimer = null;

async function api(path, method = "GET", body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok || !data.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

function showToast(msg, level = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.toggle("error", level === true || level === "error");
  el.classList.toggle("warn", level === "warn");
  el.classList.remove("hidden");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add("hidden"), level === "warn" ? 6500 : 4200);
}

// Navigation
function switchStudioTab(tabId) {
  const targetBtn = document.querySelector(`.nav-item[data-tab="${tabId}"]`);
  const targetPanel = document.getElementById(`tab-${tabId}`);
  if (!targetBtn || !targetPanel) return;
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.remove("active");
    b.removeAttribute("aria-current");
  });
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
  targetBtn.classList.add("active");
  targetBtn.setAttribute("aria-current", "page");
  targetPanel.classList.add("active");

  const mainEl = document.querySelector(".main-content");
  if (mainEl) {
    mainEl.classList.remove("page-enter");
    void mainEl.offsetWidth;
    mainEl.classList.add("page-enter");
  }
  document.getElementById("app-shell")?.classList.remove("nav-open");
  window.dispatchEvent(new CustomEvent("oxs:tab-changed", { detail: { tab: tabId } }));
}
window.switchStudioTab = switchStudioTab;

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchStudioTab(btn.dataset.tab));
});

async function refreshState() {
  try {
    const res = await api("/api/state");
    appState = res.data;
    renderAll();
  } catch (e) {
    showToast(e.message, true);
  }
}

function renderAll() {
  if (!appState) return;
  renderSidebar();
  renderHardware();
  renderAcpi();
  renderKexts();
  renderXhub();
  renderPciCosmetic();
  renderBrightnessKeys();
  renderBuild();
  autoFillAppleAlcLookup();
}

function renderSidebar() {
  const st = appState;
  document.getElementById("pill-report").textContent = st.hardware_report_path
    ? `Report: ${st.motherboard?.Name || "Loaded"}`
    : st.hardware_source === "dsdt"
    ? `DSDT: ${st.motherboard?.Name || "Loaded"}`
    : "Report: Not loaded";

  const ctrls = st.xhub?.controllers || [];
  document.getElementById("pill-xhub").textContent = ctrls.length
    ? `XHUB: ${ctrls.length} hub(s)`
    : "XHUB: Not loaded";

  document.getElementById("pill-ssdt").textContent = `Output: 1 File (${st.unified_ssdt.name}.aml)`;
  const exportBtn = document.getElementById("btn-export-report");
  if (exportBtn) {
    const canLiveScan = Boolean(st.is_windows || st.platform === "darwin");
    exportBtn.classList.toggle("hidden", !canLiveScan);
    if (st.platform === "darwin") {
      exportBtn.textContent = "Scan from This Mac";
    } else if (st.is_windows) {
      exportBtn.textContent = "Export Hardware Report (Windows)";
    }
  }
}

function renderHardware() {
  const st = appState;
  if (st.hardware_report_path) {
    document.getElementById("input-report-path").value = st.hardware_report_path;
  }
  const hwAcpiInput = document.getElementById("input-hw-acpi-path");
  const activeAcpiPath = (st.xhub?.acpi_paths && st.xhub.acpi_paths[0]) || "";
  if (hwAcpiInput && document.activeElement !== hwAcpiInput) {
    hwAcpiInput.value = activeAcpiPath;
  }
  const hwAcpiStatus = document.getElementById("hw-acpi-status");
  if (hwAcpiStatus) {
    if (st.xhub?.acpi_label) {
      const prof = st.dsdt_analysis?.profile?.name ? ` • Profil: ${st.dsdt_analysis.profile.name}` : "";
      const plat = !prof && st.dsdt_analysis?.platform ? ` • DSDT Platform: ${st.dsdt_analysis.platform}` : "";
      const hubs = (st.xhub?.controllers || []).length;
      const srcName = activeAcpiPath ? activeAcpiPath.split(/[\\/]/).pop() : "";
      hwAcpiStatus.textContent = `ACPI / DSDT aktif: ${st.xhub.acpi_label}${srcName ? ` (${srcName})` : ""}${prof}${plat} • ${hubs} USB hub`;
      hwAcpiStatus.className = "small";
    } else {
      hwAcpiStatus.innerHTML = `ACPI / DSDT: Belum dimuat (pilih file <code>.aml</code> / <code>.dsl</code> atau folder ACPI).`;
      hwAcpiStatus.className = "muted small";
    }
  }
  const platSel = document.getElementById("select-platform-mode");
  if (platSel) platSel.value = st.platform_mode || "Auto";
  const platBadge = document.getElementById("badge-effective-platform");
  if (platBadge) platBadge.textContent = `Platform: ${st.effective_platform || "Auto"}`;
  document.getElementById("hw-mobo").textContent = st.motherboard?.Name || "—";
  document.getElementById("hw-chipset").textContent = st.motherboard?.Chipset
    ? `${st.motherboard.Chipset} (${st.motherboard.Platform || ""})`
    : "Waiting for hardware report";

  document.getElementById("hw-cpu").textContent = st.cpu?.["Processor Name"] || "—";
  document.getElementById("hw-cpu-sub").textContent = st.cpu?.Codename
    ? `${st.cpu.Manufacturer} • ${st.cpu.Codename} (${st.cpu["Core Count"]}${
        typeof st.cpu["Core Count"] === "number" ? " cores" : ""
      })`
    : "—";

  document.getElementById("hw-bios").textContent = st.bios?.["Firmware Type"] || "—";
  document.getElementById("hw-bios-sub").textContent = st.bios?.["Secure Boot"]
    ? st.hardware_source === "dsdt"
      ? `${st.bios["Secure Boot"]}`
      : `Secure Boot: ${st.bios["Secure Boot"]}`
    : "—";

  // macOS versions
  const macSel = document.getElementById("select-macos");
  const vers = st.available_macos_versions || [];
  macSel.disabled = vers.length === 0;
  macSel.innerHTML = vers.length
    ? vers
        .map(
          (v) =>
            `<option value="${v.darwin}" ${st.macos_version === v.darwin ? "selected" : ""}>${v.name} (Darwin ${v.major})${
              v.requires_oclp ? " — Requires OCLP" : ""
            }${v.suggested ? " ★ Suggested" : ""}</option>`
        )
        .join("")
    : `<option value="">Load Hardware Report first...</option>`;

  document.getElementById("oclp-banner").classList.toggle("hidden", !st.needs_oclp);

  // SMBIOS
  const smSel = document.getElementById("select-smbios");
  const models = st.smbios_models || [];
  smSel.disabled = !st.smbios_model;
  smSel.innerHTML = models
    .map(
      (m) =>
        `<option value="${m.name}" ${st.smbios_model === m.name ? "selected" : ""}>${m.name} (${m.cpu}${
          m.cpu_generation ? " • " + m.cpu_generation : ""
        })</option>`
    )
    .join("");

  const dis = st.disabled_devices || [];
  document.getElementById("disabled-devices-box").textContent = dis.length
    ? `Disabled devices: ${dis.join(", ")}`
    : "";

  const imp = st.imported_smbios;
  const impBox = document.getElementById("imported-smbios-box");
  const btnApplyNow = document.getElementById("btn-apply-smbios-now");
  const btnClearImp = document.getElementById("btn-clear-smbios");
  if (imp && impBox) {
    impBox.innerHTML = `<strong>SMBIOS Lama Aktif (akan disalin ke EFI baru):</strong><br/>
      Model: <code>${escapeHtml(imp.SystemProductName)}</code> • SN: <code>${escapeHtml(imp.SystemSerialNumber)}</code><br/>
      MLB: <code>${escapeHtml(imp.MLB)}</code> • ROM: <code>${escapeHtml(imp.ROM_hex || "—")}</code><br/>
      UUID: <code>${escapeHtml(imp.SystemUUID)}</code>`;
    impBox.classList.remove("hidden");
    btnApplyNow.classList.remove("hidden");
    btnClearImp.classList.remove("hidden");
  } else if (impBox) {
    impBox.classList.add("hidden");
    btnApplyNow?.classList.add("hidden");
    btnClearImp?.classList.add("hidden");
  }

  // Hardware details
  const grid = document.getElementById("hw-details-grid");
  if (!st.hardware_report_path && st.hardware_source !== "dsdt") {
    grid.innerHTML = `<p class="muted">Load a Hardware Report atau file DSDT/SSDT (.aml / .dsl) to inspect GPU, Audio, Network, and USB Controllers.</p>`;
  } else {
    const sections = [
      ["GPUs", Object.keys(st.gpu || {})],
      ["Network", Object.keys(st.network || {})],
      ["Audio", Object.keys(st.sound || {})],
      ["USB Controllers", Object.keys(st.usb_controllers || {})],
    ];
    if (st.hardware_source === "dsdt" && (st.acpi_devices || []).length) {
      sections.push(["ACPI Devices (DSDT)", st.acpi_devices]);
    }
    grid.innerHTML = sections
      .map(
        ([title, items]) =>
          `<div class="hw-box"><h4>${title}</h4><ul>${
            items.length ? items.map((i) => `<li>${escapeHtml(i)}</li>`).join("") : `<li class="muted">None</li>`
          }</ul></div>`
      )
      .join("");
  }
}

function renderAcpi() {
  const st = appState;
  document.getElementById("input-ssdt-name").value = st.unified_ssdt.name;
  document.getElementById("input-oem-id").value = st.unified_ssdt.oem_id;
  document.getElementById("input-table-id").value = st.unified_ssdt.table_id;
  document.getElementById("chk-include-xhub").checked = !!st.xhub.include_in_build;
  document.getElementById("chk-clean-usb-kexts").checked = !!st.unified_ssdt.clean_usb_kexts;
  const tidyEl = document.getElementById("chk-tidy-efi-kexts");
  if (tidyEl) tidyEl.checked = st.unified_ssdt.tidy_efi_kexts !== false;

  const patches = st.acpi_patches || [];
  const hidePlatAcpi = document.getElementById("chk-hide-platform-acpi")?.checked ?? true;
  const visiblePatches = hidePlatAcpi ? patches.filter((p) => !p.platform_blocked || p.checked) : patches;
  const hiddenAcpiCount = patches.length - visiblePatches.length;
  const enabled = patches.filter((p) => p.checked).length;
  document.getElementById("acpi-patch-count").textContent =
    `${enabled} enabled` + (hiddenAcpiCount > 0 ? ` • ${hiddenAcpiCount} hidden (${st.effective_platform})` : "");

  const da = st.dsdt_analysis;
  const acpiBanner = document.getElementById("dsdt-detect-banner-acpi");
  if (da) {
    const profLine = da.profile
      ? ` — <strong>${escapeHtml(da.profile.name)}</strong> <span class="muted">(${escapeHtml(da.profile.guide || "")})</span>`
      : "";
    const notes = [...(da.profile?.notes || []), ...(da.diagnostics || [])];
    const diagHtml = notes.length
      ? `<br/><small class="muted">${notes.map((d) => `• ${escapeHtml(d)}`).join("<br/>")}</small>`
      : "";
    acpiBanner.innerHTML = `<strong>DSDT Auto-Analysis (${escapeHtml(da.platform)})${profLine}:</strong> Detected ${
      Object.keys(da.acpi_patches || {}).length
    } ACPI patch(es) &amp; ${Object.keys(da.kexts || {}).length} kext(s) directly from your DSDT/SSDT tables.${diagHtml}`;
    acpiBanner.classList.remove("hidden");
  } else {
    acpiBanner.classList.add("hidden");
  }

  const list = document.getElementById("acpi-patches-list");
  list.innerHTML = visiblePatches
    .map(
      (p) => `
      <label class="check-item ${p.checked ? "checked" : ""} ${p.dsdt_warning ? "has-warning" : ""}">
        <input type="checkbox" data-acpi-idx="${p.index}" ${p.checked ? "checked" : ""} />
        <div>
          <strong>${escapeHtml(p.name)} ${p.dsdt_warning ? '<span class="badge badge-warn">Tidak cocok DSDT</span>' : ""}</strong>
          <small>${escapeHtml(p.description || "")}</small>
          ${p.dsdt_warning ? `<span class="dsdt-warn-note">⚠ ${escapeHtml(p.dsdt_warning)}</span>` : ""}
        </div>
      </label>`
    )
    .join("");

  list.querySelectorAll("input[data-acpi-idx]").forEach((cb) => {
    cb.addEventListener("change", async () => {
      try {
        const res = await api("/api/acpi/toggle", "POST", { index: Number(cb.dataset.acpiIdx), checked: cb.checked });
        await refreshState();
        if (res.data?.warning) {
          showToast(`⚠ Peringatan DSDT (${res.data.name}): ${res.data.warning}`, "warn");
        }
      } catch (e) {
        showToast(e.message, true);
      }
    });
  });
}

const KEXT_CATEGORY_META = [
  { id: "Required", label: "Core / Required" },
  { id: "Graphics", label: "Graphics / GPU" },
  { id: "Audio", label: "Audio" },
  { id: "Wi-Fi", label: "Wi-Fi" },
  { id: "Bluetooth", label: "Bluetooth" },
  { id: "Ethernet", label: "Ethernet LAN" },
  { id: "USB", label: "USB" },
  { id: "Storage", label: "Storage (NVMe / SATA)" },
  { id: "Card Reader", label: "Card Reader" },
  { id: "Input", label: "Input (Touchpad / PS2)" },
  { id: "VirtualSMC Plugins", label: "Sensors (VirtualSMC)" },
  { id: "TSC Synchronization", label: "CPU / TSC Sync" },
  { id: "Brand Specific", label: "Brand Specific" },
  { id: "Extras", label: "Extras & Power / CPU" },
];
let selectedKextCategory = "all";

function renderKexts() {
  const st = appState;
  const q = (document.getElementById("input-kext-search").value || "").toLowerCase();
  const kexts = st.kexts || [];
  const hidePlatKexts = document.getElementById("chk-hide-platform-kexts")?.checked ?? true;
  const enabled = kexts.filter((k) => k.checked).length;
  const platformFiltered = hidePlatKexts ? kexts.filter((k) => !k.platform_blocked || k.checked) : kexts;
  const hiddenKextCount = kexts.length - platformFiltered.length;
  document.getElementById("kext-count").textContent =
    `${enabled} enabled` + (hiddenKextCount > 0 ? ` • ${hiddenKextCount} hidden (${st.effective_platform})` : "");

  const da = st.dsdt_analysis;
  const kextBanner = document.getElementById("dsdt-detect-banner-kext");
  if (da) {
    kextBanner.innerHTML = `<strong>DSDT Auto-Analysis (${escapeHtml(da.platform)}):</strong> Auto-selected ${
      Object.keys(da.kexts || {}).length
    } kext(s) from DSDT. <span class="muted">Note: Wi-Fi, Ethernet LAN, and exact dGPU PCI IDs still benefit from Report.json.</span>`;
    kextBanner.classList.remove("hidden");
  } else {
    kextBanner.classList.add("hidden");
  }

  const searchFiltered = platformFiltered.filter(
    (k) => !q || k.name.toLowerCase().includes(q) || (k.description || "").toLowerCase().includes(q) || (k.category || "").toLowerCase().includes(q)
  );

  // Build ordered category list (known device categories first, any extras fallback at end)
  const knownIds = new Set(KEXT_CATEGORY_META.map((m) => m.id));
  const extraIds = [...new Set(platformFiltered.map((k) => k.category || "Extras").filter((c) => !knownIds.has(c)))];
  const orderedCats = [...KEXT_CATEGORY_META, ...extraIds.map((id) => ({ id, label: id }))];

  // Render category filter pills
  const tabsEl = document.getElementById("kext-category-tabs");
  if (tabsEl) {
    const enabledVisible = searchFiltered.filter((k) => k.checked).length;
    const pills = [
      { id: "all", label: "Semua Kategori", count: `${enabledVisible}/${searchFiltered.length}` },
      { id: "enabled", label: "Aktif Saja", count: String(enabledVisible) },
      ...orderedCats
        .map((cat) => {
          const items = searchFiltered.filter((k) => (k.category || "Extras") === cat.id);
          if (!items.length) return null;
          const act = items.filter((k) => k.checked).length;
          return { id: cat.id, label: cat.label, count: act ? `${act}/${items.length}` : String(items.length) };
        })
        .filter(Boolean),
    ];
    if (selectedKextCategory !== "all" && selectedKextCategory !== "enabled" && !pills.some((p) => p.id === selectedKextCategory)) {
      selectedKextCategory = "all";
    }
    tabsEl.innerHTML = pills
      .map(
        (p) => `
        <button type="button" class="kext-cat-pill ${selectedKextCategory === p.id ? "active" : ""}" data-kext-cat="${escapeHtml(p.id)}">
          <span>${escapeHtml(p.label)}</span>
          <span class="kext-cat-pill-cnt">${escapeHtml(p.count)}</span>
        </button>`
      )
      .join("");
    tabsEl.querySelectorAll("button[data-kext-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedKextCategory = btn.dataset.kextCat;
        renderKexts();
      });
    });
  }

  const list = document.getElementById("kexts-list");
  if (!searchFiltered.length) {
    list.innerHTML = `<p class="muted">Tidak ada kext yang cocok dengan filter.</p>`;
    return;
  }

  const renderCard = (k) => `
      <label class="check-item ${k.checked ? "checked" : ""} ${k.dsdt_warning ? "has-warning" : ""}">
        <input type="checkbox" data-kext-idx="${k.index}" ${k.checked ? "checked" : ""} />
        <div>
          <strong>${escapeHtml(k.name)} ${!k.compatible ? '<span class="badge badge-warn">Incompatible</span>' : ""} ${
            k.dsdt_warning ? '<span class="badge badge-warn">Tidak cocok DSDT</span>' : ""
          }</strong>
          <small>${escapeHtml(k.description || k.category || "")}</small>
          ${k.dsdt_warning ? `<span class="dsdt-warn-note">⚠ ${escapeHtml(k.dsdt_warning)}</span>` : ""}
        </div>
      </label>`;

  const visibleCats =
    selectedKextCategory === "all" || selectedKextCategory === "enabled"
      ? orderedCats
      : orderedCats.filter((c) => c.id === selectedKextCategory);

  const groupsHtml = visibleCats
    .map((cat) => {
      const items = searchFiltered.filter(
        (k) => (k.category || "Extras") === cat.id && (selectedKextCategory !== "enabled" || k.checked)
      );
      if (!items.length) return "";
      const act = items.filter((k) => k.checked).length;
      return `
        <div class="kext-cat-group" data-kext-group="${escapeHtml(cat.id)}">
          <div class="kext-cat-header">
            <h4>${escapeHtml(cat.label)}</h4>
            <span class="badge ${act ? "badge-success" : ""}">${act} / ${items.length} aktif</span>
          </div>
          <div class="checklist-grid">
            ${items.map(renderCard).join("")}
          </div>
        </div>`;
    })
    .filter(Boolean)
    .join("");

  list.innerHTML = groupsHtml || `<p class="muted">Belum ada kext aktif pada kategori ini.</p>`;

  list.querySelectorAll("input[data-kext-idx]").forEach((cb) => {
    cb.addEventListener("change", async () => {
      try {
        const res = await api("/api/kext/toggle", "POST", { index: Number(cb.dataset.kextIdx), checked: cb.checked });
        await refreshState();
        const notes = [];
        if (res.data?.auto_enabled?.length) notes.push(`+1 Paket: ${res.data.auto_enabled.join(", ")}`);
        if (res.data?.auto_disabled?.length) notes.push(`-Konflik dimatikan: ${res.data.auto_disabled.join(", ")}`);
        if (res.data?.warning) {
          showToast(`⚠ Peringatan DSDT (${res.data.name}): ${res.data.warning}`, "warn");
        } else if (notes.length) {
          showToast(notes.join(" | "));
        }
      } catch (e) {
        showToast(e.message, true);
      }
    });
  });
}

function renderLiveUsbDevices(liveUsb) {
  const metaEl = document.getElementById("xhub-live-usb-meta");
  const bodyEl = document.getElementById("xhub-live-devices-body");
  if (!metaEl || !bodyEl) return;

  const info = liveUsb || {};
  const ctrls = info.controllers || [];
  const devs = info.devices || [];
  const sources = (info.sources || []).join(", ") || "offline";

  const ap = info.applied || {};
  const apText = ap.ports_applied ? ` • ${ap.ports_applied} port diterapkan ke controller` : "";
  metaEl.textContent = info.scanned_at
    ? `Sumber: ${sources} (${info.scanned_at}) • ${ctrls.length} controller aktif • ${devs.length} perangkat USB terdeteksi${apText}`
    : `Klik "Scan Active USB" untuk mendeteksi perangkat USB yang sedang aktif dari OS + Report.json.`;

  const ctrlHtml = ctrls.length
    ? `<ul class="xhub-live-list">${ctrls
        .map(
          (c) => `
          <li class="xhub-live-item">
            <div class="xhub-live-item-main">
              <strong>${escapeHtml(c.name || "USB Controller")}</strong>
              <div class="xhub-live-item-sub">${escapeHtml(c.acpi_path || c.pci_address || c.driver || "-")}</div>
              ${
                c.active_ports && c.active_ports.length
                  ? `<div class="xhub-live-item-sub">Active IOReg ports: ${escapeHtml(c.active_ports.join(", "))}</div>`
                  : ""
              }
            </div>
            <span class="badge badge-success">${escapeHtml(c.source || "ACTIVE")}</span>
          </li>`
        )
        .join("")}</ul>`
    : `<p class="muted small">Belum ada controller aktif terdeteksi. Klik <strong>Scan Active USB</strong> atau load <code>Report.json</code>.</p>`;

  const devHtml = devs.length
    ? `<ul class="xhub-live-list">${devs
        .map((d) => {
          const tags = [
            d.is_bluetooth ? '<span class="badge badge-info">BT → internal (0xFF)</span>' : "",
            d.is_hub ? '<span class="badge badge-warn">Hub</span>' : "",
          ]
            .filter(Boolean)
            .join(" ");
          return `
          <li class="xhub-live-item">
            <div class="xhub-live-item-main">
              <strong>${escapeHtml(d.name || "USB Device")}</strong> ${tags}
              <div class="xhub-live-item-sub">VID:PID ${escapeHtml(d.vid_pid || "-")} • ${escapeHtml(d.port_hint || "-")}</div>
              ${d.parent ? `<div class="xhub-live-item-sub">Parent: ${escapeHtml(d.parent)}</div>` : ""}
            </div>
            <span class="badge">${escapeHtml(d.source || "Live")}</span>
          </li>`;
        })
        .join("")}</ul>`
    : `<p class="muted small">Belum ada perangkat USB aktif terdeteksi. Klik <strong>Scan Active USB</strong> sambil mencolok device USB.</p>`;

  bodyEl.innerHTML = `
    <div class="xhub-live-box">
      <h4>Active USB Controllers (${ctrls.length})</h4>
      ${ctrlHtml}
    </div>
    <div class="xhub-live-box">
      <h4>Connected / Active USB Devices (${devs.length})</h4>
      ${devHtml}
    </div>`;
}

function renderXhub() {
  const xs = appState.xhub;
  renderLiveUsbDevices(xs.live_usb);
  const acpiInput = document.getElementById("input-xhub-acpi");
  const activeOrExtracted = (xs.acpi_paths && xs.acpi_paths[0]) || xs.extracted_acpi_dir || "";
  if (acpiInput && document.activeElement !== acpiInput) {
    acpiInput.value = activeOrExtracted;
  }
  document.getElementById("xhub-status-text").textContent = xs.acpi_label
    ? `${xs.acpi_label} • ${xs.live_count} active, ${xs.ghost_count} ghost • iasl: ${xs.iasl_path ? "ready" : "not found"}`
    : "No ACPI loaded yet. Load an ACPI folder or Hardware Report.";

  document.getElementById("chk-show-ghosts").checked = !!xs.show_ghosts;
  document.getElementById("chk-emit-disabled").checked = !!xs.emit_disabled;
  document.getElementById("select-darwin-check").value = xs.darwin_check || "osi";

  const ctrls = xs.controllers || [];
  const sel = document.getElementById("select-xhub-controller");
  if (selectedCtrlIdx >= ctrls.length) selectedCtrlIdx = 0;

  sel.innerHTML = ctrls.length
    ? ctrls
        .map((c, idx) => {
          const cnt = c.ports.filter((p) => p.keep).length;
          return `<option value="${idx}" ${idx === selectedCtrlIdx ? "selected" : ""}>${c.path}.${c.hub} (${cnt}/15)</option>`;
        })
        .join("")
    : `<option value="">No controllers</option>`;

  const tbody = document.getElementById("xhub-ports-tbody");
  const liveBadge = document.getElementById("xhub-live-badge");
  const btBadge = document.getElementById("xhub-bt-badge");

  if (!ctrls.length) {
    liveBadge.textContent = "";
    btBadge.classList.add("hidden");
    tbody.innerHTML = `<tr><td colspan="6" class="muted center">Load ACPI tables or import USBMap/USBToolBox to view USB ports.</td></tr>`;
    updatePortMeter(0);
    return;
  }

  const c = ctrls[selectedCtrlIdx];
  liveBadge.textContent = c.is_live ? "ACTIVE" : "OFFLINE / GHOST";
  liveBadge.className = `badge ${c.is_live ? "badge-success" : "badge-warn"}`;
  liveBadge.title = c.live_info || "";

  if (c.bt_hint) {
    btBadge.textContent = `Bluetooth Hint: ${c.bt_hint} → set 'internal'`;
    btBadge.classList.remove("hidden");
  } else {
    btBadge.classList.add("hidden");
  }

  const keptCount = c.ports.filter((p) => p.keep).length;
  updatePortMeter(keptCount);

  const types = xs.port_types || [];
  tbody.innerHTML = c.ports
    .map((p, pIdx) => {
      const oem = p.orig_connectable == null ? (p.upc_dynamic ? "dyn" : "?") : parseInt(p.orig_connectable, 16) ? "on" : "off";
      const liveTag = p.live_active ? ` <span class="badge badge-success">LIVE</span>` : "";
      return `
        <tr class="${p.keep ? "selected-row" : ""}">
          <td><input type="checkbox" data-p-keep="${pIdx}" ${p.keep ? "checked" : ""} /></td>
          <td><strong>${escapeHtml(p.name)}</strong>${liveTag}</td>
          <td><input type="text" data-p-adr="${pIdx}" value="${escapeHtml(p.adr || "")}" placeholder="?" style="width:74px" /></td>
          <td>
            <select data-p-type="${pIdx}">
              ${types.map((t) => `<option value="${t}" ${p.type === t ? "selected" : ""}>${t}</option>`).join("")}
            </select>
          </td>
          <td><span class="badge">${oem}</span></td>
          <td><input type="text" data-p-label="${pIdx}" value="${escapeHtml(p.label || "")}" placeholder="Description..." /></td>
        </tr>`;
    })
    .join("");

  tbody.querySelectorAll("input[data-p-keep]").forEach((el) => {
    el.addEventListener("change", () => patchPort(Number(el.dataset.pKeep), { keep: el.checked }));
  });
  tbody.querySelectorAll("select[data-p-type]").forEach((el) => {
    el.addEventListener("change", () => patchPort(Number(el.dataset.pType), { type: el.value }));
  });
  tbody.querySelectorAll("input[data-p-label]").forEach((el) => {
    el.addEventListener("change", () => patchPort(Number(el.dataset.pLabel), { label: el.value }));
  });
  tbody.querySelectorAll("input[data-p-adr]").forEach((el) => {
    el.addEventListener("change", () => patchPort(Number(el.dataset.pAdr), { adr: el.value }));
  });
}

function updatePortMeter(count) {
  const lbl = document.getElementById("port-count-label");
  const fill = document.getElementById("port-meter-fill");
  lbl.textContent = `${count} / 15 ports${count > 15 ? " (OVER LIMIT!)" : ""}`;
  lbl.style.color = count > 15 ? "#fca5a5" : "";
  fill.style.width = `${Math.min(100, (count / 15) * 100)}%`;
  fill.classList.toggle("over", count > 15);
}

async function patchPort(portIdx, updates) {
  try {
    const res = await api("/api/xhub/port", "POST", { controller: selectedCtrlIdx, port: portIdx, updates });
    appState.xhub = res.data;
    renderXhub();
    renderBuild();
  } catch (e) {
    showToast(e.message, true);
  }
}

function renderBuild() {
  const st = appState;
  document.getElementById("build-summary-os").textContent = st.macos_name || "Not selected";
  document.getElementById("build-summary-smbios").textContent = st.smbios_model || "—";

  const enabledPatches = (st.acpi_patches || []).filter((p) => p.checked).length;
  document.getElementById("build-summary-ssdt").textContent = `1 File (${st.unified_ssdt.name}.aml)`;
  document.getElementById("build-summary-patches").textContent = `${enabledPatches} OpCore patch(es) + ${
    st.xhub.include_in_build && st.xhub.controllers.length ? "XHUB USB Map" : "No XHUB"
  }`;

  const xhubActive = st.xhub.include_in_build && st.xhub.controllers.length > 0;
  document.getElementById("build-summary-usb").textContent = xhubActive ? "Kext-less ACPI (XHUB)" : "Manual / Kext-based";
  document.getElementById("build-summary-usb-sub").textContent = xhubActive
    ? `${st.xhub.controllers.length} controller(s) merged into ${st.unified_ssdt.name}.aml`
    : "Load ACPI in XHUB tab for automatic kext-less USB mapping";

  const bs = st.build_status || {};
  document.getElementById("build-step-text").textContent = bs.step || "Ready to build.";
  document.getElementById("build-pct-text").textContent = `${bs.progress || 0}%`;
  document.getElementById("build-progress-fill").style.width = `${bs.progress || 0}%`;
  const hasBuildSource = Boolean(st.hardware_report_path || st.hardware_source === "dsdt");
  document.getElementById("btn-start-build").disabled = !!bs.running || !hasBuildSource;

  const resBox = document.getElementById("build-result-box");
  const manualBox = document.getElementById("build-manual-kexts-box");
  if (bs.last_result) {
    const r = bs.last_result;
    const manualList = r.manual_download_kexts || [];
    resBox.innerHTML = `<strong>${manualList.length ? "Build Selesai (dengan catatan download manual)" : "Build Successful!"}</strong><br/>
      EFI Folder: <code>${escapeHtml(r.efi_dir)}</code><br/>
      Single Unified SSDT: <code>${escapeHtml(r.unified_aml || "None")}</code><br/>
      Merged Sources (${r.merged_ssdts.length}): ${escapeHtml(r.merged_ssdts.join(", ") || "None")}`;
    resBox.classList.remove("hidden");

    if (manualBox) {
      if (manualList.length) {
        const itemsHtml = manualList
          .map(
            (mk) =>
              `<li><strong>${escapeHtml(mk.name)}</strong> (<code>${escapeHtml(mk.bundle_name)}</code>) — ${escapeHtml(mk.reason || "")}<br/>` +
              `Wajib download manual di: ${
                mk.manual_url
                  ? `<a href="${escapeHtml(mk.manual_url)}" target="_blank" rel="noopener">${escapeHtml(mk.manual_url)}</a>`
                  : "<em>Cek repo resmi kext</em>"
              }<br/>Lalu salin ke: <code>${escapeHtml(mk.efi_path || "EFI/OC/Kexts/")}</code></li>`
          )
          .join("");
        manualBox.innerHTML = `<strong>⚠ Catatan: ${manualList.length} Kext Harus Download Manual</strong> (build EFI tetap dilanjutkan tanpa memblokir file lain):<ul class="bios-list">${itemsHtml}</ul>`;
        manualBox.classList.remove("hidden");
      } else {
        manualBox.classList.add("hidden");
      }
    }
  } else {
    resBox.classList.add("hidden");
    if (manualBox) manualBox.classList.add("hidden");
  }

  const errBox = document.getElementById("build-error-box");
  if (bs.error) {
    errBox.textContent = `Build Error: ${bs.error}`;
    errBox.classList.remove("hidden");
  } else {
    errBox.classList.add("hidden");
  }

  const biosList = document.getElementById("bios-checklist");
  const reqs = st.bios_requirements || [];
  biosList.innerHTML = reqs.length
    ? reqs.map((r) => `<li>${escapeHtml(r)}</li>`).join("")
    : `<li class="muted">No special BIOS warnings detected (or Hardware Report not loaded).</li>`;

  const piCard = document.getElementById("post-install-card");
  const piBody = document.getElementById("post-install-body");
  const guides = st.post_install_guides || [];
  if (piCard && piBody) {
    piCard.classList.remove("hidden");
    piBody.innerHTML = guides.map((g) => `
      <details class="ocat-preset-card" style="margin-bottom:8px;" ${g.active ? "open" : ""}>
        <summary style="cursor:pointer;display:flex;align-items:center;justify-content:space-between;gap:8px;list-style:none;">
          <strong style="font-size:13px;">
            ${g.active ? '<span class="badge badge-ok" style="margin-right:6px;">ACTIVE</span>' : '<span class="badge badge-info" style="margin-right:6px;">GUIDE</span>'}
            ${escapeHtml(g.title)}
          </strong>
          <a href="${escapeHtml(g.repo)}" target="_blank" rel="noopener" class="badge badge-info" style="text-decoration:none;" onclick="event.stopPropagation();">Referensi / Repo ↗</a>
        </summary>
        <ol style="margin:8px 0 2px 20px;padding:0;font-size:12.5px;line-height:1.6;">
          ${(g.steps || []).map((s) => `<li>${escapeHtml(s)}</li>`).join("")}
        </ol>
      </details>
    `).join("");
  }

  const logBox = document.getElementById("activity-log");
  logBox.textContent = (st.logs || []).join("\n");
  logBox.scrollTop = logBox.scrollHeight;

  renderExportProgressBar(st);

  const es = st.export_status || {};
  const anyRunning = Boolean(bs.running || es.running);
  if (anyRunning && !pollTimer) {
    pollTimer = setInterval(refreshState, es.running ? 600 : 1200);
  } else if (!anyRunning && pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

let wasExportRunning = false;
let exportDismissed = false;

function renderExportProgressBar(st) {
  const bar = document.getElementById("bottom-export-bar");
  const titleEl = document.getElementById("export-progress-title");
  const stepEl = document.getElementById("export-step-text");
  const pctEl = document.getElementById("export-pct-text");
  const fillEl = document.getElementById("export-progress-fill");
  const closeBtn = document.getElementById("btn-close-export-bar");
  const exportBtn = document.getElementById("btn-export-report");
  if (!bar) return;

  const es = st.export_status || {};
  const isMac = st.platform === "darwin";
  if (exportBtn) {
    exportBtn.disabled = !!es.running;
    if (es.running) {
      exportBtn.textContent = isMac ? "Scanning Mac..." : "Exporting Hardware...";
    } else {
      exportBtn.textContent = isMac ? "Scan from This Mac" : "Export Hardware Report (Windows)";
    }
  }

  if (es.running) {
    exportDismissed = false;
    wasExportRunning = true;
    bar.classList.remove("hidden", "is-done", "is-error");
    if (closeBtn) closeBtn.classList.add("hidden");
    titleEl.textContent = isMac ? "Scanning Hardware Mac..." : "Exporting Hardware Report...";
    stepEl.textContent = es.step || "Memproses...";
    const pct = Math.max(5, Math.min(100, Number(es.progress || 0)));
    pctEl.textContent = `${pct}%`;
    pctEl.className = "badge badge-info";
    fillEl.style.width = `${pct}%`;
    return;
  }

  if (wasExportRunning) {
    wasExportRunning = false;
    if (es.error) {
      showToast(es.error, true);
    } else if (es.progress >= 100) {
      showToast(isMac ? "Hardware Mac berhasil di-scan & dianalisis!" : "Hardware Report exported & analyzed!");
    }
  }

  if (!exportDismissed && (es.error || (es.step && es.progress >= 100))) {
    bar.classList.remove("hidden");
    bar.classList.toggle("is-error", !!es.error);
    bar.classList.toggle("is-done", !es.error && es.progress >= 100);
    if (closeBtn) closeBtn.classList.remove("hidden");
    titleEl.textContent = es.error
      ? "Export Hardware Gagal"
      : isMac
      ? "Scan Hardware Mac Selesai"
      : "Export Hardware Report Selesai";
    stepEl.textContent = es.error || es.step || "Selesai";
    pctEl.textContent = es.error ? "Error" : "100%";
    pctEl.className = es.error ? "badge badge-danger" : "badge badge-success";
    fillEl.style.width = es.error ? "100%" : `${Number(es.progress || 100)}%`;
  } else {
    bar.classList.add("hidden");
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// Event bindings
document.getElementById("btn-close-export-bar")?.addEventListener("click", () => {
  exportDismissed = true;
  document.getElementById("bottom-export-bar")?.classList.add("hidden");
});

document.getElementById("btn-export-report").addEventListener("click", async () => {
  const isMac = appState?.platform === "darwin";
  exportDismissed = false;
  wasExportRunning = true;
  const bar = document.getElementById("bottom-export-bar");
  if (bar) {
    bar.classList.remove("hidden", "is-done", "is-error");
    document.getElementById("export-progress-title").textContent = isMac ? "Scanning Hardware Mac..." : "Exporting Hardware Report...";
    document.getElementById("export-step-text").textContent = "Memulai proses scan hardware...";
    document.getElementById("export-pct-text").textContent = "5%";
    document.getElementById("export-progress-fill").style.width = "5%";
  }
  showToast(isMac ? "Scanning hardware from this Mac... please wait." : "Running Hardware Sniffer... please wait.");
  try {
    await api("/api/report/export/start", "POST", {});
    await refreshState();
  } catch (e) {
    wasExportRunning = false;
    showToast(e.message, true);
  }
});

document.getElementById("btn-browse-report").addEventListener("click", async () => {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      title: "Select Hardware Report (Report.json)",
      filetypes: [["JSON Files", "*.json"], ["All Files", "*.*"]],
    });
    if (res.path) {
      document.getElementById("input-report-path").value = res.path;
      await api("/api/report/load", "POST", { path: res.path });
      await refreshState();
      showToast("1× Load selesai: Hardware Report + ACPI + XHUB + PCI Cosmetic siap!");
    }
  } catch (e) {
    showToast(e.message, true);
  }
});

async function loadAcpiFolderSmart(toastPrefix) {
  try {
    const xs = appState?.xhub || {};
    const extracted = xs.extracted_acpi_dir || "";
    const alreadyLoadedExtracted =
      extracted &&
      Array.isArray(xs.acpi_paths) &&
      xs.acpi_paths.some((p) => String(p).toLowerCase() === extracted.toLowerCase());

    if (extracted && !alreadyLoadedExtracted) {
      document.getElementById("input-xhub-acpi").value = extracted;
      const hwAcpiEl = document.getElementById("input-hw-acpi-path");
      if (hwAcpiEl) hwAcpiEl.value = extracted;
      await api("/api/xhub/load-acpi", "POST", { path: extracted });
      await refreshState();
      showToast(`${toastPrefix} (otomatis dari Extract ACPI Hardware: ${extracted})`);
      return;
    }

    const res = await api("/api/browse", "POST", {
      mode: "folder",
      title: "Select ACPI / DSDT Folder (default: Extract ACPI Hardware)",
      initialdir: extracted || undefined,
    });
    if (res.path) {
      document.getElementById("input-xhub-acpi").value = res.path;
      const hwAcpiEl = document.getElementById("input-hw-acpi-path");
      if (hwAcpiEl) hwAcpiEl.value = res.path;
      await api("/api/xhub/load-acpi", "POST", { path: res.path, allow_no_usb: true });
      await refreshState();
      showToast(toastPrefix);
    }
  } catch (e) {
    showToast(e.message, true);
  }
}

async function loadAcpiPathFromHardware(pathOrList, toastPrefix) {
  const paths = Array.isArray(pathOrList)
    ? pathOrList.map((p) => String(p || "").trim()).filter(Boolean)
    : String(pathOrList || "")
        .split(";")
        .map((p) => p.trim())
        .filter(Boolean);
  if (!paths.length) return showToast("Masukkan path file .aml / .dsl atau folder ACPI terlebih dahulu.", true);
  try {
    const displayVal = paths.join(" ; ");
    const hwAcpiEl = document.getElementById("input-hw-acpi-path");
    const xhubAcpiEl = document.getElementById("input-xhub-acpi");
    if (hwAcpiEl) hwAcpiEl.value = displayVal;
    if (xhubAcpiEl) xhubAcpiEl.value = paths[0];
    const out = await api("/api/xhub/load-acpi", "POST", { paths, allow_no_usb: true });
    await refreshState();
    const d = out.data || {};
    const hubInfo = d.controllers_total ? `${d.controllers_total} USB hub` : "0 USB hub";
    showToast(`${toastPrefix} (${d.tables_loaded || 0} table, ${hubInfo})`);
  } catch (e) {
    showToast(e.message, true);
  }
}

async function browseAcpiFileSmart(toastPrefix) {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      multiple: true,
      title: "Select DSDT / SSDT File(s) (.aml or .dsl)",
      filetypes: [
        ["ACPI / DSDT Files", "*.aml *.dsl"],
        ["AML Binary", "*.aml"],
        ["DSL Source", "*.dsl"],
        ["All Files", "*.*"],
      ],
    });
    const picked = (res.paths && res.paths.length) ? res.paths : (res.path ? [res.path] : []);
    if (picked.length) {
      await loadAcpiPathFromHardware(picked, toastPrefix);
    }
  } catch (e) {
    showToast(e.message, true);
  }
}

document.getElementById("btn-browse-acpi-file").addEventListener("click", () => {
  browseAcpiFileSmart("File AML/DSL berhasil dimuat");
});

document.getElementById("btn-hw-browse-aml").addEventListener("click", () => {
  browseAcpiFileSmart("File AML/DSL berhasil dimuat");
});

document.getElementById("btn-hw-load-acpi").addEventListener("click", () => {
  const path = document.getElementById("input-hw-acpi-path").value.trim();
  loadAcpiPathFromHardware(path, "File AML/DSL berhasil dimuat");
});

document.getElementById("input-hw-acpi-path").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    document.getElementById("btn-hw-load-acpi").click();
  }
});

document.getElementById("btn-browse-acpi-shared").addEventListener("click", () => {
  loadAcpiFolderSmart("1× Load DSDT selesai: OpCore + XHUB + PCI Cosmetic terisi otomatis!");
});

document.getElementById("btn-load-report").addEventListener("click", async () => {
  const path = document.getElementById("input-report-path").value.trim();
  if (!path) return showToast("Please enter a path to Report.json", true);
  try {
    await api("/api/report/load", "POST", { path });
    await refreshState();
    showToast("Hardware Report loaded!");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("select-macos").addEventListener("change", async (ev) => {
  try {
    await api("/api/macos/select", "POST", { version: ev.target.value });
    await refreshState();
    showToast("Target macOS updated.");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("select-smbios").addEventListener("change", async (ev) => {
  try {
    await api("/api/smbios/select", "POST", { model: ev.target.value });
    await refreshState();
    showToast("SMBIOS updated.");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-import-smbios").addEventListener("click", async () => {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      title: "Select OLD OpenCore config.plist to copy SMBIOS from",
      filetypes: [["OpenCore Config", "*.plist"], ["All Files", "*.*"]],
    });
    if (res.path) {
      await api("/api/smbios/import", "POST", { path: res.path });
      await refreshState();
      showToast("SMBIOS lama berhasil di-import! Akan otomatis dipakai saat Build EFI.");
    }
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-apply-smbios-now").addEventListener("click", async () => {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      title: "Select NEW OpenCore config.plist (Cancel to apply to Results/EFI/OC/config.plist)",
      filetypes: [["OpenCore Config", "*.plist"], ["All Files", "*.*"]],
    });
    const out = await api("/api/smbios/apply-to-plist", "POST", { target_path: res.path || "" });
    await refreshState();
    showToast(`SMBIOS berhasil disalin ke ${out.data.target_plist}!`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-clear-smbios").addEventListener("click", async () => {
  try {
    await api("/api/smbios/clear", "POST", {});
    await refreshState();
    showToast("SMBIOS lama di-reset (Build EFI akan generate SMBIOS baru).");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("input-kext-search").addEventListener("input", renderKexts);
document.getElementById("chk-hide-platform-acpi").addEventListener("change", renderAcpi);
document.getElementById("chk-hide-platform-kexts").addEventListener("change", renderKexts);

document.getElementById("select-platform-mode").addEventListener("change", async (ev) => {
  try {
    await api("/api/platform/select", "POST", { mode: ev.target.value });
    await refreshState();
    showToast(`Target platform set to ${ev.target.value}.`);
  } catch (e) {
    showToast(e.message, true);
  }
});

async function runDsdtAutoDetect(applyPatches, applyKexts) {
  try {
    if (!appState?.acpi_loaded && !(appState?.xhub?.acpi_paths || []).length) {
      const extracted = appState?.xhub?.extracted_acpi_dir || "";
      if (extracted) {
        await api("/api/xhub/load-acpi", "POST", { path: extracted, allow_no_usb: true });
      } else {
        const picked = await api("/api/browse", "POST", {
          mode: "file",
          multiple: true,
          title: "Select DSDT / SSDT (.aml or .dsl) for Auto-Detect",
          filetypes: [
            ["ACPI / DSDT Files", "*.aml *.dsl"],
            ["AML Binary", "*.aml"],
            ["DSL Source", "*.dsl"],
            ["All Files", "*.*"],
          ],
        });
        const files = (picked.paths && picked.paths.length) ? picked.paths : (picked.path ? [picked.path] : []);
        if (!files.length) return;
        await api("/api/xhub/load-acpi", "POST", { paths: files, allow_no_usb: true });
      }
    }
    const res = await api("/api/dsdt/auto-detect", "POST", {
      apply_patches: applyPatches,
      apply_kexts: applyKexts,
    });
    await refreshState();
    showToast(`DSDT Auto-Detect (${res.data.platform}) applied!`);
  } catch (e) {
    showToast(e.message, true);
  }
}

async function runHardwareResync(applyPatches, applyKexts) {
  try {
    const needLiveScan = !appState?.report_loaded && !appState?.acpi_loaded;
    if (needLiveScan) {
      showToast("Memindai hardware live & menyinkronkan ulang...");
    }
    const res = await api("/api/hardware/resync", "POST", {
      apply_patches: applyPatches,
      apply_kexts: applyKexts,
      refresh_live: needLiveScan,
    });
    await refreshState();
    const d = res.data || {};
    showToast(`Re-Sync dari ${d.mode || "Hardware"} (${d.platform || "Auto"}): ${d.acpi_enabled ?? 0} ACPI, ${d.kext_enabled ?? 0} Kext aktif!`);
  } catch (e) {
    showToast(e.message, true);
  }
}

document.getElementById("btn-hw-resync-acpi")?.addEventListener("click", () => runHardwareResync(true, false));
document.getElementById("btn-hw-resync-kext")?.addEventListener("click", () => runHardwareResync(false, true));
document.getElementById("btn-dsdt-auto-acpi").addEventListener("click", () => runDsdtAutoDetect(true, false));
document.getElementById("btn-dsdt-auto-kext").addEventListener("click", () => runDsdtAutoDetect(false, true));
document.getElementById("btn-auto-optimize-kexts")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/kext/auto-optimize", "POST", {});
    await refreshState();
    showToast(`Auto-Optimize selesai: ${res.data.enabled_count} kext optimal aktif!`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-save-unified-settings").addEventListener("click", async () => {
  try {
    await api("/api/settings/unified", "POST", {
      name: document.getElementById("input-ssdt-name").value,
      oem_id: document.getElementById("input-oem-id").value,
      table_id: document.getElementById("input-table-id").value,
      include_xhub: document.getElementById("chk-include-xhub").checked,
      clean_usb_kexts: document.getElementById("chk-clean-usb-kexts").checked,
      tidy_efi_kexts: document.getElementById("chk-tidy-efi-kexts")?.checked ?? true,
    });
    await refreshState();
    showToast("Unified Single-SSDT settings saved.");
  } catch (e) {
    showToast(e.message, true);
  }
});

// XHUB events
async function runScanLiveUsb() {
  try {
    showToast("Memindai controller & perangkat USB aktif...");
    const res = await api("/api/xhub/live-usb", "POST", { live_os: true });
    if (res.data) {
      appState.xhub = res.data;
      renderXhub();
      renderBuild();
      const lu = res.data.live_usb || {};
      const ap = lu.applied || {};
      const appliedTxt = ap.ports_applied
        ? ` & ${ap.ports_applied} port langsung diterapkan ke controller`
        : "";
      showToast(
        `Scan USB aktif selesai: ${(lu.controllers || []).length} controller, ${(lu.devices || []).length} perangkat${appliedTxt}.`
      );
    } else {
      await refreshState();
    }
  } catch (e) {
    showToast(e.message, true);
  }
}
document.getElementById("btn-scan-live-usb")?.addEventListener("click", runScanLiveUsb);
document.getElementById("btn-refresh-live-usb")?.addEventListener("click", runScanLiveUsb);

document.getElementById("btn-browse-acpi").addEventListener("click", () => {
  loadAcpiFolderSmart("ACPI tables scanned!");
});

document.getElementById("btn-load-xhub-acpi").addEventListener("click", async () => {
  let path = document.getElementById("input-xhub-acpi").value.trim();
  if (!path && appState?.xhub?.extracted_acpi_dir) {
    path = appState.xhub.extracted_acpi_dir;
    document.getElementById("input-xhub-acpi").value = path;
  }
  if (!path) return showToast("Enter an ACPI folder or DSDT/SSDT path.", true);
  try {
    await api("/api/xhub/load-acpi", "POST", { path });
    await refreshState();
    showToast("ACPI tables scanned!");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-load-saved-ports").addEventListener("click", async () => {
  try {
    const res = await api("/api/xhub/import", "POST", { path: "" });
    await refreshState();
    const d = res.data;
    showToast(
      d.matched !== undefined
        ? `Loaded Saved ports.json: ${d.matched} port aktif berhasil dipulihkan!`
        : `Loaded Saved ports.json (${d.controllers || 0} controller).`
    );
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-import-portmap").addEventListener("click", async () => {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      title: "Import ports.json / USBMap (.plist) / USBToolBox (usb.json)",
      filetypes: [["Port Maps", "*.json *.plist"], ["All Files", "*.*"]],
    });
    if (res.path) {
      const out = await api("/api/xhub/import", "POST", { path: res.path });
      await refreshState();
      const d = out.data;
      showToast(
        d.matched !== undefined
          ? `Imported! ${d.matched} port aktif berhasil dipulihkan.`
          : `Port map imported (${d.controllers || 0} controller).`
      );
    }
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-save-ports-json").addEventListener("click", async () => {
  try {
    const res = await api("/api/xhub/save-json", "POST", {});
    showToast(`Saved: ${res.path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("select-xhub-controller").addEventListener("change", (ev) => {
  selectedCtrlIdx = Number(ev.target.value) || 0;
  renderXhub();
});

document.getElementById("chk-show-ghosts").addEventListener("change", async (ev) => {
  await api("/api/xhub/options", "POST", { show_ghosts: ev.target.checked });
  await refreshState();
});
document.getElementById("chk-emit-disabled").addEventListener("change", async (ev) => {
  await api("/api/xhub/options", "POST", { emit_disabled: ev.target.checked });
  await refreshState();
});
document.getElementById("select-darwin-check").addEventListener("change", async (ev) => {
  await api("/api/xhub/options", "POST", { darwin_check: ev.target.value });
  await refreshState();
});

document.getElementById("btn-infer-adr").addEventListener("click", async () => {
  try {
    const res = await api("/api/xhub/infer-adr", "POST", { controller: selectedCtrlIdx });
    await refreshState();
    showToast(`Inferred _ADR for ${res.data.filled.length} port(s).`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-preview-dsl").addEventListener("click", async () => {
  try {
    const res = await api("/api/xhub/preview");
    const d = res.data;
    const card = document.getElementById("xhub-dsl-preview-card");
    const code = document.getElementById("xhub-dsl-code");
    code.textContent = d.errors?.length ? `ERRORS:\n${d.errors.join("\n")}` : d.dsl;
    card.classList.remove("hidden");
  } catch (e) {
    showToast(e.message, true);
  }
});
document.getElementById("btn-close-preview").addEventListener("click", () => {
  document.getElementById("xhub-dsl-preview-card").classList.add("hidden");
});

document.getElementById("btn-browse-efi").addEventListener("click", async () => {
  const res = await api("/api/browse", "POST", { mode: "folder", title: "Select OpenCore EFI or EFI/OC Folder" });
  if (res.path) document.getElementById("input-install-efi").value = res.path;
});

document.getElementById("btn-xhub-compile").addEventListener("click", async () => {
  const efiDir = document.getElementById("input-install-efi").value.trim();
  try {
    const res = await api("/api/xhub/generate", "POST", { efi_dir: efiDir, merge_single: true });
    await refreshState();
    showToast(res.data.install ? `Installed single SSDT: ${res.data.install.installed_aml}` : `Compiled: ${res.data.aml_path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

// Standalone Merger events
document.getElementById("btn-browse-merge-src").addEventListener("click", async () => {
  const res = await api("/api/browse", "POST", { mode: "folder", title: "Select Folder with SSDT/DSDT (.dsl / .aml)" });
  if (res.path) document.getElementById("input-merge-source").value = res.path;
});

document.getElementById("btn-run-merge").addEventListener("click", async () => {
  const src = document.getElementById("input-merge-source").value.trim();
  if (!src) return showToast("Select a source folder first.", true);
  try {
    const res = await api("/api/merger/merge", "POST", {
      path: src,
      output_name: document.getElementById("input-merge-outname").value.trim() || "SSDT-UNIFIED",
      output_dir: document.getElementById("input-merge-outdir").value.trim() || null,
    });
    const out = document.getElementById("merge-output-log");
    out.textContent = JSON.stringify(res.data, null, 2);
    out.classList.remove("hidden");
    showToast(`Merged ${res.data.merged_sources.length} file(s) into 1 unified SSDT!`);
  } catch (e) {
    showToast(e.message, true);
  }
});

// Build EFI events
document.getElementById("btn-start-build").addEventListener("click", async () => {
  try {
    await api("/api/build/start", "POST", {});
    await refreshState();
    showToast("Started Unified OpenCore EFI build...");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-open-results").addEventListener("click", async () => {
  await api("/api/open-folder", "POST", {});
});

function renderPciCosmetic() {
  const pc = appState.pci_cosmetic || {};
  const scanBtn = document.getElementById("btn-pci-scan-win");
  if (scanBtn) {
    const canLivePci = Boolean(appState.is_windows || appState.platform === "darwin");
    scanBtn.classList.toggle("hidden", !canLivePci);
    scanBtn.textContent = appState.platform === "darwin" ? "Scan Mac PCI" : "Scan Windows PCI";
  }
  const pciDsdtInput = document.getElementById("input-pci-dsdt-path");
  const activeAcpiPath = (appState.xhub?.acpi_paths && appState.xhub.acpi_paths[0]) || "";
  if (pciDsdtInput && activeAcpiPath && document.activeElement !== pciDsdtInput) {
    pciDsdtInput.value = activeAcpiPath;
  }
  document.getElementById("chk-pci-include").checked = !!pc.include_in_build;
  document.getElementById("chk-pci-separate").checked = !!pc.separate_ssdt;
  document.getElementById("chk-pci-only-unsupported").checked = !!pc.only_unsupported;
  const chkAppleNvme = document.getElementById("chk-pci-apple-nvme");
  if (chkAppleNvme) chkAppleNvme.checked = !!pc.apple_nvme;
  const inpPrefix = document.getElementById("input-pci-brand-prefix");
  if (inpPrefix && document.activeElement !== inpPrefix) inpPrefix.value = pc.brand_prefix || "";

  const devs = pc.devices || [];
  document.getElementById("pci-status-text").textContent = devs.length
    ? `${pc.total_count} device(s) • ${pc.ssdt_count || 0} Direct _DSM • ${pc.replace_count || 0} Replacement • ${pc.child_count || 0} Child Endpoint • ${pc.conflict_count || 0} blocked`
    : "No PCI devices scanned yet. Load DSDT (.aml/.dsl) atau Load from Report.json.";

  const tbody = document.getElementById("pci-devices-tbody");
  if (!devs.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted center">Load file DSDT (.aml / .dsl) atau Report.json untuk menampilkan perangkat PCI.</td></tr>`;
    return;
  }

  tbody.innerHTML = devs
    .map((d, idx) => {
      const canEnable = d.can_enable !== false;
      const badge = !canEnable
        ? `<span class="badge badge-danger" title="${escapeHtml(d.conflict_reason)}">Blocked</span>`
        : d.injection_mode === "device_properties"
        ? `<span class="badge badge-info" title="${escapeHtml(d.conflict_reason)}">Safe DeviceProperties</span>`
        : d.injection_mode === "acpi_xhci_dsm"
        ? `<span class="badge badge-success" title="${escapeHtml(d.conflict_reason)}">Full SSDT • XHCI Safe</span>`
        : d.injection_mode === "acpi_gpu_switch"
        ? `<span class="badge badge-success" title="${escapeHtml(d.conflict_reason)}">Full SSDT • GPU (${escapeHtml(d.target_device_name)})</span>`
        : d.injection_mode === "acpi_new"
        ? `<span class="badge badge-success" title="${escapeHtml(d.conflict_reason)}">Full SSDT • New (${escapeHtml(d.target_device_name)})</span>`
        : d.injection_mode === "acpi_child"
        ? `<span class="badge badge-info" title="${escapeHtml(d.conflict_reason)}">Full SSDT • Child (${escapeHtml(d.target_device_name)})</span>`
        : d.injection_mode === "acpi_replace"
        ? `<span class="badge badge-warn" title="${escapeHtml(d.conflict_reason)}">Full SSDT • Replace (${escapeHtml(d.target_device_name)})</span>`
        : d.unsupported_in_macos
        ? `<span class="badge badge-info">Full SSDT (_DSM) • Unsupported</span>`
        : `<span class="badge badge-success">Full SSDT (_DSM) • Supported</span>`;
      return `
        <tr class="${d.enabled && canEnable ? "selected-row" : ""}">
          <td><input type="checkbox" data-pci-en="${idx}" ${d.enabled && canEnable ? "checked" : ""} ${!canEnable ? "disabled" : ""} /></td>
          <td><code>${escapeHtml(d.acpi_path || "—")}</code><br/><small class="muted">${escapeHtml(d.device_path || "")}</small></td>
          <td><input type="text" data-pci-name="${idx}" value="${escapeHtml(d.name || "")}" /></td>
          <td><input type="text" data-pci-type="${idx}" value="${escapeHtml(d.device_type || "")}" /></td>
          <td><input type="text" data-pci-slot="${idx}" value="${escapeHtml(d.slot_name || "")}" /></td>
          <td style="white-space:nowrap;">
            <input type="number" data-pci-layout="${idx}" value="${d.layout_id != null ? d.layout_id : ""}" placeholder="layout" min="1" max="999" style="width:66px;" title="Audio layout-id (e.g. 11, 12, 66)" />
            <input type="text" data-pci-devid="${idx}" value="${escapeHtml(d.spoof_device_id || "")}" placeholder="dev-id" maxlength="9" style="width:74px;" title="PCI device-id hex (e.g. 43A0)" />
          </td>
          <td>${badge}${d.conflict_reason ? `<br/><small class="muted">${escapeHtml(d.conflict_reason)}</small>` : ""}</td>
        </tr>`;
    })
    .join("");

  tbody.querySelectorAll("input[data-pci-en]").forEach((el) => {
    el.addEventListener("change", () => patchPciDevice(Number(el.dataset.pciEn), { enabled: el.checked }));
  });
  tbody.querySelectorAll("input[data-pci-name]").forEach((el) => {
    el.addEventListener("change", () => patchPciDevice(Number(el.dataset.pciName), { name: el.value }));
  });
  tbody.querySelectorAll("input[data-pci-type]").forEach((el) => {
    el.addEventListener("change", () => patchPciDevice(Number(el.dataset.pciType), { device_type: el.value }));
  });
  tbody.querySelectorAll("input[data-pci-slot]").forEach((el) => {
    el.addEventListener("change", () => patchPciDevice(Number(el.dataset.pciSlot), { slot_name: el.value }));
  });
  tbody.querySelectorAll("input[data-pci-layout]").forEach((el) => {
    el.addEventListener("change", () => patchPciDevice(Number(el.dataset.pciLayout), { layout_id: el.value }));
  });
  tbody.querySelectorAll("input[data-pci-devid]").forEach((el) => {
    el.addEventListener("change", () => patchPciDevice(Number(el.dataset.pciDevid), { spoof_device_id: el.value }));
  });
}

async function patchPciDevice(idx, updates) {
  try {
    const res = await api("/api/pci-cosmetic/device", "POST", { index: idx, updates });
    appState.pci_cosmetic = res.data;
    renderPciCosmetic();
  } catch (e) {
    showToast(e.message, true);
  }
}

// PCI Cosmetic SSDT events
document.getElementById("btn-pci-scan-win").addEventListener("click", async () => {
  const isMac = appState?.platform === "darwin";
  try {
    showToast(isMac ? "Scanning live Mac PCI devices..." : "Scanning Windows PCI devices...");
    await api("/api/pci-cosmetic/scan-windows", "POST", {
      only_unsupported: document.getElementById("chk-pci-only-unsupported").checked,
    });
    await refreshState();
    showToast(isMac ? "Mac PCI scan complete!" : "Windows PCI scan complete!");
  } catch (e) {
    showToast(e.message, true);
  }
});

async function loadPciDsdtPath(pathOrList) {
  const paths = Array.isArray(pathOrList)
    ? pathOrList.map((p) => String(p || "").trim()).filter(Boolean)
    : String(pathOrList || "")
        .split(";")
        .map((p) => p.trim())
        .filter(Boolean);
  try {
    showToast("Memuat DSDT untuk PCI Cosmetic SSDT...");
    const out = await api("/api/pci-cosmetic/load-dsdt", "POST", {
      paths,
      only_unsupported: document.getElementById("chk-pci-only-unsupported").checked,
    });
    await refreshState();
    const total = out.data?.total_count || 0;
    showToast(`DSDT berhasil dimuat: ${total} PCI device terdeteksi untuk PCI Cosmetic SSDT!`);
  } catch (e) {
    showToast(e.message, true);
  }
}

async function browsePciDsdtFile() {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      multiple: true,
      title: "Select DSDT / SSDT File(s) (.aml or .dsl) for PCI Cosmetic SSDT",
      filetypes: [
        ["ACPI / DSDT Files", "*.aml *.dsl"],
        ["AML Binary", "*.aml"],
        ["DSL Source", "*.dsl"],
        ["All Files", "*.*"],
      ],
    });
    const picked = (res.paths && res.paths.length) ? res.paths : (res.path ? [res.path] : []);
    if (picked.length) {
      const inp = document.getElementById("input-pci-dsdt-path");
      if (inp) inp.value = picked.join(" ; ");
      await loadPciDsdtPath(picked);
    }
  } catch (e) {
    showToast(e.message, true);
  }
}

document.getElementById("btn-pci-load-dsdt").addEventListener("click", browsePciDsdtFile);
document.getElementById("btn-pci-browse-dsdt").addEventListener("click", browsePciDsdtFile);
document.getElementById("btn-pci-scan-dsdt").addEventListener("click", () => {
  const path = document.getElementById("input-pci-dsdt-path").value.trim();
  loadPciDsdtPath(path);
});
document.getElementById("input-pci-dsdt-path").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    document.getElementById("btn-pci-scan-dsdt").click();
  }
});

document.getElementById("btn-pci-scan-report").addEventListener("click", async () => {
  try {
    await api("/api/pci-cosmetic/scan-report", "POST", {
      only_unsupported: document.getElementById("chk-pci-only-unsupported").checked,
    });
    await refreshState();
    showToast("Loaded PCI cosmetic devices from Report.json.");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-pci-enable-all").addEventListener("click", async () => {
  try {
    const res = await api("/api/pci-cosmetic/enable-all", "POST", { enabled: true });
    await refreshState();
    showToast(`Enabled ${res.data.enabled_count} Full-SSDT device(s) (${res.data.ssdt_count} direct + ${res.data.rename_count} _DSM→XDSM).`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("chk-pci-include").addEventListener("change", async (ev) => {
  await api("/api/pci-cosmetic/options", "POST", { include_in_build: ev.target.checked });
  await refreshState();
});
document.getElementById("chk-pci-separate").addEventListener("change", async (ev) => {
  await api("/api/pci-cosmetic/options", "POST", { separate_ssdt: ev.target.checked });
  await refreshState();
});
document.getElementById("chk-pci-only-unsupported").addEventListener("change", async (ev) => {
  await api("/api/pci-cosmetic/options", "POST", { only_unsupported: ev.target.checked });
  await refreshState();
});

document.getElementById("chk-pci-apple-nvme").addEventListener("change", async (ev) => {
  await api("/api/pci-cosmetic/options", "POST", { apple_nvme: ev.target.checked });
  await refreshState();
});

document.getElementById("input-pci-brand-prefix").addEventListener("change", async (ev) => {
  await api("/api/pci-cosmetic/options", "POST", { brand_prefix: ev.target.value });
  await refreshState();
});

document.getElementById("btn-pci-preview").addEventListener("click", async () => {
  try {
    const res = await api("/api/pci-cosmetic/preview");
    const d = res.data;
    const card = document.getElementById("pci-dsl-preview-card");
    const code = document.getElementById("pci-dsl-code");
    code.textContent = d.dsl || "// No enabled conflict-free PCI cosmetic devices.";
    card.classList.remove("hidden");
  } catch (e) {
    showToast(e.message, true);
  }
});
document.getElementById("btn-pci-close-preview").addEventListener("click", () => {
  document.getElementById("pci-dsl-preview-card").classList.add("hidden");
});

document.getElementById("btn-pci-export").addEventListener("click", async () => {
  try {
    const res = await api("/api/pci-cosmetic/generate", "POST", {});
    await refreshState();
    showToast(`Exported SSDT-PCICOSM.aml (${res.data.included_count} device(s)) -> ${res.data.aml_path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

// =========================================================================
// OCAT Config Studio (Authentic OCAuxiliaryTools Desktop UI)
// =========================================================================

let ocatState = null;
let ocatSection = "ACPI";
let ocatSubTab = "Add";
let ocatSelectedMaster = "";
let ocatSelectedRow = -1;
let ocatDirty = false;

const OCAT_SUBTAB_ORDER = {
  ACPI: ["Add", "Delete", "Patch", "Quirks"],
  Booter: ["MmioWhitelist", "Patch", "Quirks"],
  DeviceProperties: ["Add", "Delete"],
  Kernel: ["Add", "Block", "Emulate", "Force", "Patch", "Quirks", "Scheme"],
  Misc: ["BlessOverride", "Boot", "Debug", "Entries", "Security", "Serial", "Tools"],
  NVRAM: ["Add", "Delete", "LegacySchema", "General"],
  PlatformInfo: ["Generic", "DataHub", "PlatformNVRAM", "SMBIOS", "General"],
  UEFI: ["Drivers", "APFS", "AppleInput", "Audio", "Input", "Output", "ProtocolOverrides", "Quirks", "ReservedMemory", "General"],
};

function switchOcatView(viewName) {
  document.querySelectorAll(".ocat-mode-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.ocatView === viewName);
  });
  document.querySelectorAll(".ocat-view").forEach((v) => v.classList.remove("active"));
  const target = document.getElementById(`ocat-view-${viewName}`);
  if (target) target.classList.add("active");
}

function setOcatDirty(flag) {
  ocatDirty = flag;
  const el = document.getElementById("ocat-dirty-hint");
  if (el) el.textContent = flag ? "● Unsaved — click Save" : "";
}

async function loadOcatState() {
  try {
    const res = await api("/api/ocat/state");
    ocatState = res.data;
    setOcatDirty(false);
    renderOcatAll();
  } catch (e) {
    console.warn("OCAT state load skipped:", e.message);
  }
}

function renderOcatAll() {
  if (!ocatState) return;
  const pathInput = document.getElementById("input-ocat-path");
  if (pathInput && ocatState.config_path) pathInput.value = ocatState.config_path;

  const ocVerBadge = document.getElementById("ocat-badge-ocver");
  if (ocVerBadge) ocVerBadge.textContent = `OC ${ocatState.cached_oc_version || "1.0.9"}`;

  const val = ocatState.validation || {};
  const valText = document.getElementById("ocat-badge-validate");
  const valPill = document.getElementById("btn-ocat-validate-pill");
  const valDot = document.getElementById("ocat-val-dot");
  if (valText && valPill && valDot) {
    if (!ocatState.loaded) {
      valText.textContent = "ocvalidate: —";
      valPill.className = "ocat-validate-pill";
      valDot.className = "ocat-dot";
    } else if (val.ok) {
      valText.textContent = "No issues found";
      valPill.className = "ocat-validate-pill ok";
      valDot.className = "ocat-dot ok";
    } else {
      valText.textContent = `${val.issue_count || 1} issue(s) found`;
      valPill.className = "ocat-validate-pill err";
      valDot.className = "ocat-dot miss";
    }
  }

  const aud = ocatState.audit || {};
  const audBadge = document.getElementById("ocat-badge-audit");
  if (audBadge && ocatState.loaded) {
    const miss = (aud.acpi?.missing || 0) + (aud.kexts?.missing || 0) + (aud.drivers?.missing || 0) + (aud.tools?.missing || 0);
    const untr = (aud.acpi?.untracked?.length || 0) + (aud.kexts?.untracked?.length || 0) + (aud.drivers?.untracked?.length || 0) + (aud.tools?.untracked?.length || 0);
    audBadge.textContent = miss === 0 ? `EFI OK (${untr} untracked)` : `EFI: ${miss} missing, ${untr} untracked`;
  }

  const valLog = document.getElementById("ocat-validate-log");
  if (valLog) {
    valLog.textContent = val.raw || (ocatState.loaded ? "No validation output." : "Load a config.plist to run ocvalidate.");
  }

  renderOcatEditor();
  renderOcatAudit();
  renderOcatPresets();
}

function _ocatAuditMap(sec, subKey) {
  const aud = ocatState?.audit || {};
  let bucket = null;
  if (sec === "ACPI" && subKey === "Add") bucket = aud.acpi;
  else if (sec === "Kernel" && subKey === "Add") bucket = aud.kexts;
  else if (sec === "UEFI" && subKey === "Drivers") bucket = aud.drivers;
  else if (sec === "Misc" && subKey === "Tools") bucket = aud.tools;
  if (!bucket || !bucket.items) return null;
  const map = {};
  for (const it of bucket.items) map[it.index] = it.exists;
  return map;
}

function _getSectionSubTabs(secObj) {
  const order = OCAT_SUBTAB_ORDER[ocatSection] || [];
  const complexKeys = [];
  let hasScalars = false;
  for (const [k, v] of Object.entries(secObj)) {
    if (v !== null && typeof v === "object" && !("__plist_data__" in v) && !("__plist_date__" in v)) {
      complexKeys.push(k);
    } else {
      hasScalars = true;
    }
  }
  const tabs = [
    ...order.filter((k) => complexKeys.includes(k)),
    ...complexKeys.filter((k) => !order.includes(k)),
  ];
  if (hasScalars) tabs.push("General");
  return tabs;
}

function renderOcatEditor() {
  const tabsBar = document.getElementById("ocat-inner-tabs");
  const body = document.getElementById("ocat-editor-body");
  if (!body || !tabsBar) return;

  if (!ocatState || !ocatState.loaded || !ocatState.config) {
    tabsBar.innerHTML = "";
    body.innerHTML = `<p class="muted center" style="padding:36px;">Load a <code>config.plist</code> above to open the OCAuxiliaryTools editor.</p>`;
    return;
  }

  const secObj = ocatState.config[ocatSection];
  if (!secObj || typeof secObj !== "object") {
    tabsBar.innerHTML = "";
    body.innerHTML = `<p class="muted center">Section <code>${escapeHtml(ocatSection)}</code> is empty.</p>`;
    return;
  }

  const subTabs = _getSectionSubTabs(secObj);
  if (!subTabs.includes(ocatSubTab)) {
    ocatSubTab = subTabs[0] || "";
    ocatSelectedRow = -1;
    ocatSelectedMaster = "";
  }

  // Render horizontal OCAT sub-tabs
  tabsBar.innerHTML = "";
  for (const t of subTabs) {
    const btn = document.createElement("button");
    btn.className = "ocat-inner-tab" + (t === ocatSubTab ? " active" : "");
    const val = t === "General" ? null : secObj[t];
    const cnt = Array.isArray(val) ? ` (${val.length})` : "";
    btn.textContent = `${t}${cnt}`;
    btn.onclick = () => {
      ocatSubTab = t;
      ocatSelectedRow = -1;
      ocatSelectedMaster = "";
      renderOcatEditor();
    };
    tabsBar.appendChild(btn);
  }

  const q = (document.getElementById("input-ocat-search")?.value || "").trim().toLowerCase();
  body.innerHTML = "";

  if (ocatSubTab === "General") {
    const scalars = Object.entries(secObj).filter(([k, v]) => {
      const isScalar = v === null || typeof v !== "object" || "__plist_data__" in v || "__plist_date__" in v;
      return isScalar && (!q || k.toLowerCase().includes(q) || JSON.stringify(v).toLowerCase().includes(q));
    });
    body.appendChild(_buildQuirksOrKvPanel(secObj, scalars, false));
    return;
  }

  const subVal = secObj[ocatSubTab];
  if (Array.isArray(subVal)) {
    body.appendChild(_buildOcatTablePanel(ocatSection, ocatSubTab, subVal, q));
  } else if (subVal && typeof subVal === "object") {
    // Master-detail 2-pane layout for DeviceProperties.Add/Delete & NVRAM.Add/Delete/LegacySchema
    const isMasterDetail =
      (ocatSection === "DeviceProperties" && (ocatSubTab === "Add" || ocatSubTab === "Delete")) ||
      (ocatSection === "NVRAM" && (ocatSubTab === "Add" || ocatSubTab === "Delete" || ocatSubTab === "LegacySchema"));
    if (isMasterDetail) {
      body.appendChild(_buildMasterDetailPanel(ocatSection, ocatSubTab, subVal, q));
    } else {
      const entries = Object.entries(subVal).filter(([k, v]) => !q || k.toLowerCase().includes(q) || JSON.stringify(v).toLowerCase().includes(q));
      body.appendChild(_buildQuirksOrKvPanel(subVal, entries, false));
    }
  }
}

function _buildQuirksOrKvPanel(targetObj, entries, allowAddKey) {
  const wrap = document.createElement("div");
  const grid = document.createElement("div");
  grid.className = "ocat-quirks-grid";

  for (const [k, v] of entries) {
    const cell = document.createElement("div");
    cell.className = "ocat-quirk-cell";

    if (typeof v === "boolean") {
      const lbl = document.createElement("label");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = v;
      cb.onchange = () => {
        targetObj[k] = cb.checked;
        setOcatDirty(true);
      };
      lbl.append(cb, document.createTextNode(k));
      lbl.title = k;
      cell.appendChild(lbl);
    } else {
      const lbl = document.createElement("label");
      lbl.textContent = k;
      lbl.title = k;
      cell.appendChild(lbl);

      if (typeof v === "number") {
        const inp = document.createElement("input");
        inp.type = "number";
        inp.value = v;
        inp.onchange = () => {
          targetObj[k] = Number(inp.value) || 0;
          setOcatDirty(true);
        };
        cell.appendChild(inp);
      } else if (v && typeof v === "object" && "__plist_data__" in v) {
        const inp = document.createElement("input");
        inp.type = "text";
        inp.value = v.__plist_data__ || "";
        inp.placeholder = "HEX";
        inp.title = "Hexadecimal <data>";
        inp.onchange = () => {
          targetObj[k] = { __plist_data__: inp.value.replace(/[^0-9a-fA-F]/g, "").toUpperCase() };
          setOcatDirty(true);
        };
        cell.appendChild(inp);
      } else if (Array.isArray(v)) {
        const inp = document.createElement("input");
        inp.type = "text";
        inp.value = v.join(", ");
        inp.onchange = () => {
          targetObj[k] = inp.value.split(",").map((s) => s.trim()).filter(Boolean);
          setOcatDirty(true);
        };
        cell.appendChild(inp);
      } else {
        const inp = document.createElement("input");
        inp.type = "text";
        inp.value = v == null ? "" : String(v);
        inp.onchange = () => {
          targetObj[k] = inp.value;
          setOcatDirty(true);
        };
        cell.appendChild(inp);
      }
    }
    grid.appendChild(cell);
  }
  wrap.appendChild(grid);

  if (allowAddKey) {
    const footer = document.createElement("div");
    footer.className = "ocat-table-footer";
    footer.style.marginTop = "10px";
    const addBtn = document.createElement("button");
    addBtn.className = "btn btn-sm btn-secondary";
    addBtn.textContent = "+ Add Key";
    addBtn.onclick = () => {
      const k = prompt("New property/variable key:");
      if (!k) return;
      targetObj[k] = "";
      setOcatDirty(true);
      renderOcatEditor();
    };
    footer.appendChild(addBtn);
    wrap.appendChild(footer);
  }
  return wrap;
}

function _buildMasterDetailPanel(sec, subKey, dictObj, q) {
  const keys = Object.keys(dictObj);
  if (!ocatSelectedMaster || !(ocatSelectedMaster in dictObj)) {
    ocatSelectedMaster = keys[0] || "";
  }

  const container = document.createElement("div");
  container.className = "ocat-master-detail";

  // Left pane: Devices (DeviceProperties) or GUIDs (NVRAM)
  const left = document.createElement("div");
  left.className = "ocat-master-list";
  const head = document.createElement("div");
  head.className = "ocat-master-head";
  head.innerHTML = `<span>${sec === "NVRAM" ? "UUIDs / GUIDs" : "Devices"} (${keys.length})</span>`;
  const addMasterBtn = document.createElement("button");
  addMasterBtn.className = "btn btn-sm btn-secondary";
  addMasterBtn.textContent = "+";
  addMasterBtn.title = sec === "NVRAM" ? "Add GUID" : "Add PCI Device Path";
  addMasterBtn.onclick = () => {
    const nk = prompt(sec === "NVRAM" ? "Enter NVRAM GUID:" : "Enter PCI Device Path (e.g. PciRoot(0x0)/Pci(0x1F,0x3)):");
    if (!nk) return;
    dictObj[nk] = subKey === "Delete" || subKey === "LegacySchema" ? [] : {};
    ocatSelectedMaster = nk;
    setOcatDirty(true);
    renderOcatEditor();
  };
  head.appendChild(addMasterBtn);
  left.appendChild(head);

  const itemsWrap = document.createElement("div");
  itemsWrap.className = "ocat-master-items";
  for (const mk of keys) {
    const btn = document.createElement("button");
    btn.className = "ocat-master-item" + (mk === ocatSelectedMaster ? " active" : "");
    const span = document.createElement("span");
    span.textContent = mk;
    span.style.overflow = "hidden";
    span.style.textOverflow = "ellipsis";
    const del = document.createElement("span");
    del.textContent = "✕";
    del.style.opacity = "0.6";
    del.onclick = (ev) => {
      ev.stopPropagation();
      delete dictObj[mk];
      if (ocatSelectedMaster === mk) ocatSelectedMaster = "";
      setOcatDirty(true);
      renderOcatEditor();
    };
    btn.append(span, del);
    btn.onclick = () => {
      ocatSelectedMaster = mk;
      renderOcatEditor();
    };
    itemsWrap.appendChild(btn);
  }
  left.appendChild(itemsWrap);
  container.appendChild(left);

  // Right pane: Properties / Variables of selected Device or GUID
  const right = document.createElement("div");
  right.className = "ocat-detail-pane";
  if (!ocatSelectedMaster) {
    right.innerHTML = `<p class="muted small">Empty. Click <strong>+</strong> on the left to add an entry.</p>`;
  } else {
    const selVal = dictObj[ocatSelectedMaster];
    const title = document.createElement("div");
    title.style.cssText = "font-size:12px;font-family:monospace;color:#93c5fd;margin-bottom:8px;font-weight:600;";
    title.textContent = ocatSelectedMaster;
    right.appendChild(title);

    if (Array.isArray(selVal)) {
      const listDiv = document.createElement("div");
      listDiv.style.cssText = "display:flex;flex-direction:column;gap:5px;";
      selVal.forEach((sv, idx) => {
        const row = document.createElement("div");
        row.style.cssText = "display:flex;gap:6px;";
        const inp = document.createElement("input");
        inp.type = "text";
        inp.className = "ocat-row-input";
        inp.value = String(sv);
        inp.onchange = () => {
          selVal[idx] = inp.value;
          setOcatDirty(true);
        };
        const rm = document.createElement("button");
        rm.className = "btn btn-sm btn-secondary";
        rm.textContent = "✕";
        rm.onclick = () => {
          selVal.splice(idx, 1);
          setOcatDirty(true);
          renderOcatEditor();
        };
        row.append(inp, rm);
        listDiv.appendChild(row);
      });
      const addItem = document.createElement("button");
      addItem.className = "btn btn-sm btn-secondary";
      addItem.style.marginTop = "8px";
      addItem.textContent = "+ Add Variable";
      addItem.onclick = () => {
        selVal.push("");
        setOcatDirty(true);
        renderOcatEditor();
      };
      right.append(listDiv, addItem);
    } else if (selVal && typeof selVal === "object") {
      const innerEntries = Object.entries(selVal).filter(([ik, iv]) => !q || ik.toLowerCase().includes(q) || JSON.stringify(iv).toLowerCase().includes(q));
      right.appendChild(_buildQuirksOrKvPanel(selVal, innerEntries, true));
    }
  }
  container.appendChild(right);
  return container;
}

function _buildOcatTablePanel(sec, subKey, arr, q) {
  const wrap = document.createElement("div");
  wrap.style.cssText = "display:flex;flex-direction:column;gap:8px;";

  // Primitive string arrays (e.g. Misc.BlessOverride)
  if (arr.length > 0 && typeof arr[0] !== "object") {
    arr.forEach((val, idx) => {
      const row = document.createElement("div");
      row.style.cssText = "display:flex;gap:6px;";
      const inp = document.createElement("input");
      inp.className = "ocat-row-input";
      inp.value = String(val);
      inp.onchange = () => {
        arr[idx] = inp.value;
        setOcatDirty(true);
      };
      const rm = document.createElement("button");
      rm.className = "btn btn-sm btn-secondary";
      rm.textContent = "✕";
      rm.onclick = () => {
        arr.splice(idx, 1);
        setOcatDirty(true);
        renderOcatEditor();
      };
      row.append(inp, rm);
      wrap.appendChild(row);
    });
    const addB = document.createElement("button");
    addB.className = "btn btn-sm btn-secondary";
    addB.style.alignSelf = "flex-start";
    addB.textContent = "+ Add Entry";
    addB.onclick = () => {
      arr.push("");
      setOcatDirty(true);
      renderOcatEditor();
    };
    wrap.appendChild(addB);
    return wrap;
  }

  const firstObj = arr.find((x) => x && typeof x === "object") || {};
  const allKeys = Object.keys(firstObj);
  const priority = ["Enabled", "Path", "BundlePath", "Comment", "ExecutablePath", "PlistPath", "Arguments", "Find", "Replace", "MinKernel", "MaxKernel", "Arch"];
  const cols = [
    ...priority.filter((k) => allKeys.includes(k)),
    ...allKeys.filter((k) => !priority.includes(k)),
  ].slice(0, 7);

  const auditMap = _ocatAuditMap(sec, subKey);

  if (arr.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted small";
    empty.style.padding = "12px 0";
    empty.textContent = `No entries in ${sec} → ${subKey}. Click "+ Add" below or "Scan EFI" in the toolbar.`;
    wrap.appendChild(empty);
  } else {
    const tableWrap = document.createElement("div");
    tableWrap.className = "table-wrap";
    const table = document.createElement("table");
    table.className = "data-table ocat-dense-table";
    const thead = document.createElement("thead");
    thead.innerHTML = `<tr><th style="width:44px;">#</th>${cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr>`;
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    arr.forEach((row, idx) => {
      if (q && !JSON.stringify(row).toLowerCase().includes(q)) return;
      const tr = document.createElement("tr");
      if (idx === ocatSelectedRow) tr.className = "ocat-row-selected";
      tr.onclick = () => {
        ocatSelectedRow = idx;
        tbody.querySelectorAll("tr").forEach((r) => r.classList.remove("ocat-row-selected"));
        tr.classList.add("ocat-row-selected");
      };

      const dotHtml = auditMap != null
        ? `<span class="ocat-dot ${auditMap[idx] ? "ok" : "miss"}" title="${auditMap[idx] ? "File exists on disk" : "File MISSING in EFI/OC"}"></span>`
        : "";
      tr.innerHTML = `<td style="white-space:nowrap;">${dotHtml}${idx + 1}</td>`;

      for (const col of cols) {
        const td = document.createElement("td");
        const val = row[col];
        if (typeof val === "boolean") {
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = val;
          cb.onchange = () => {
            row[col] = cb.checked;
            setOcatDirty(true);
          };
          td.appendChild(cb);
        } else if (val && typeof val === "object" && "__plist_data__" in val) {
          const inp = document.createElement("input");
          inp.className = "ocat-row-input";
          inp.value = val.__plist_data__ || "";
          inp.placeholder = "HEX";
          inp.onchange = () => {
            row[col] = { __plist_data__: inp.value.replace(/[^0-9a-fA-F]/g, "").toUpperCase() };
            setOcatDirty(true);
          };
          td.appendChild(inp);
        } else if (typeof val === "number") {
          const inp = document.createElement("input");
          inp.type = "number";
          inp.className = "ocat-row-input";
          inp.value = val;
          inp.onchange = () => {
            row[col] = Number(inp.value) || 0;
            setOcatDirty(true);
          };
          td.appendChild(inp);
        } else {
          const inp = document.createElement("input");
          inp.type = "text";
          inp.className = "ocat-row-input";
          inp.value = val == null ? "" : String(val);
          inp.onchange = () => {
            row[col] = inp.value;
            setOcatDirty(true);
          };
          td.appendChild(inp);
        }
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    tableWrap.appendChild(table);
    wrap.appendChild(tableWrap);
  }

  // Authentic OCAT Bottom Action Bar (+ / - / ↑ / ↓)
  const footer = document.createElement("div");
  footer.className = "ocat-table-footer";
  const btns = document.createElement("div");
  btns.className = "ocat-footer-btns";

  const addBtn = document.createElement("button");
  addBtn.className = "btn btn-sm btn-secondary";
  addBtn.textContent = "+ Add";
  addBtn.onclick = () => {
    if (arr.length > 0 && typeof arr[0] === "object") {
      const tmpl = JSON.parse(JSON.stringify(arr[0]));
      for (const k of Object.keys(tmpl)) {
        if (typeof tmpl[k] === "boolean") tmpl[k] = k === "Enabled";
        else if (typeof tmpl[k] === "number") tmpl[k] = 0;
        else if (tmpl[k] && typeof tmpl[k] === "object" && "__plist_data__" in tmpl[k]) tmpl[k] = { __plist_data__: "" };
        else if (typeof tmpl[k] === "string") tmpl[k] = "";
      }
      arr.push(tmpl);
    } else {
      arr.push({ Comment: "", Enabled: true, Path: "" });
    }
    ocatSelectedRow = arr.length - 1;
    setOcatDirty(true);
    renderOcatEditor();
  };

  const rmBtn = document.createElement("button");
  rmBtn.className = "btn btn-sm btn-secondary";
  rmBtn.textContent = "− Remove";
  rmBtn.onclick = () => {
    const idx = ocatSelectedRow >= 0 && ocatSelectedRow < arr.length ? ocatSelectedRow : arr.length - 1;
    if (idx < 0) return;
    arr.splice(idx, 1);
    ocatSelectedRow = Math.min(idx, arr.length - 1);
    setOcatDirty(true);
    renderOcatEditor();
  };

  const upBtn = document.createElement("button");
  upBtn.className = "btn btn-sm btn-secondary";
  upBtn.textContent = "↑ Move Up";
  upBtn.onclick = () => {
    if (ocatSelectedRow <= 0 || ocatSelectedRow >= arr.length) return;
    [arr[ocatSelectedRow - 1], arr[ocatSelectedRow]] = [arr[ocatSelectedRow], arr[ocatSelectedRow - 1]];
    ocatSelectedRow--;
    setOcatDirty(true);
    renderOcatEditor();
  };

  const dnBtn = document.createElement("button");
  dnBtn.className = "btn btn-sm btn-secondary";
  dnBtn.textContent = "↓ Move Down";
  dnBtn.onclick = () => {
    if (ocatSelectedRow < 0 || ocatSelectedRow >= arr.length - 1) return;
    [arr[ocatSelectedRow + 1], arr[ocatSelectedRow]] = [arr[ocatSelectedRow], arr[ocatSelectedRow + 1]];
    ocatSelectedRow++;
    setOcatDirty(true);
    renderOcatEditor();
  };

  btns.append(addBtn, rmBtn, upBtn, dnBtn);
  const hint = document.createElement("span");
  hint.className = "muted small";
  hint.textContent = "Click any row to select, then move or remove.";
  footer.append(btns, hint);
  wrap.appendChild(footer);
  return wrap;
}

function renderOcatAudit() {
  const el = document.getElementById("ocat-audit-body");
  if (!el || !ocatState || !ocatState.audit) return;
  const aud = ocatState.audit;
  if (!aud.has_oc_dir) {
    el.innerHTML = `<p class="muted">EFI/OC folder not found next to this config.plist.</p>`;
    return;
  }
  const buckets = [
    { label: "ACPI (.aml)", data: aud.acpi },
    { label: "Kexts (.kext)", data: aud.kexts },
    { label: "Drivers (.efi)", data: aud.drivers },
    { label: "Tools (.efi)", data: aud.tools },
  ];
  el.innerHTML = buckets.map((b) => {
    const d = b.data || { total: 0, missing: 0, untracked: [], items: [] };
    const rows = (d.items || []).map((it) => `
      <div style="font-size:12px;margin:3px 0;font-family:monospace;">
        <span class="ocat-dot ${it.exists ? "ok" : "miss"}"></span>
        ${escapeHtml(it.path)} ${it.enabled ? "" : '<span class="muted">(off)</span>'}
      </div>`).join("");
    const untr = (d.untracked || []).length
      ? `<div class="muted small" style="margin-top:6px;">Untracked on disk: <code>${d.untracked.map(escapeHtml).join(", ")}</code></div>`
      : "";
    return `<div class="ocat-preset-card"><div class="card-toolbar"><h4>${b.label}</h4><span class="badge ${d.missing ? "badge-danger" : "badge-ok"}">${d.total} total / ${d.missing} missing</span></div>${rows || '<div class="muted small">Empty</div>'}${untr}</div>`;
  }).join("");
}

function renderOcatPresets() {
  const grid = document.getElementById("ocat-presets-grid");
  if (!grid || !ocatState || !ocatState.presets) return;
  grid.innerHTML = ocatState.presets.map((p) => `
    <div class="ocat-preset-card">
      <h4>${escapeHtml(p.label)}</h4>
      <p class="muted small" style="margin:0;">${escapeHtml(p.description)}</p>
      <div><button class="btn btn-sm btn-primary" data-ocat-preset="${escapeHtml(p.id)}">Apply Preset</button></div>
    </div>
  `).join("");
  grid.querySelectorAll("[data-ocat-preset]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api("/api/ocat/preset", "POST", { preset_id: btn.dataset.ocatPreset });
        ocatState.config = res.data.config;
        setOcatDirty(true);
        renderOcatEditor();
        showToast(`Applied ${res.data.label} (${res.data.changes.length} quirk changes). Click Save!`);
      } catch (e) {
        showToast(e.message, true);
      }
    });
  });
}

// Ribbon Mode Switching
document.querySelectorAll(".ocat-mode-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchOcatView(btn.dataset.ocatView));
});
document.getElementById("btn-ocat-validate-pill").addEventListener("click", () => switchOcatView("validate"));
document.getElementById("btn-ocat-back-editor").addEventListener("click", () => switchOcatView("editor"));

// Left Vertical 8-Section Rail
document.querySelectorAll("#ocat-section-pills .ocat-rail-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#ocat-section-pills .ocat-rail-item").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    ocatSection = btn.dataset.sec;
    ocatSubTab = "";
    ocatSelectedRow = -1;
    ocatSelectedMaster = "";
    renderOcatEditor();
  });
});

document.getElementById("input-ocat-search").addEventListener("input", () => renderOcatEditor());

// OCAT Ribbon Actions
document.getElementById("btn-ocat-load-results").addEventListener("click", async () => {
  try {
    const res = await api("/api/ocat/load", "POST", {});
    ocatState = res.data;
    setOcatDirty(false);
    renderOcatAll();
    showToast(`Loaded ${ocatState.config_path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-ocat-browse").addEventListener("click", async () => {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      title: "Select OpenCore config.plist",
      filetypes: [["Plist files", "*.plist"], ["All files", "*.*"]],
    });
    if (res.path) {
      document.getElementById("input-ocat-path").value = res.path;
      const loaded = await api("/api/ocat/load", "POST", { path: res.path });
      ocatState = loaded.data;
      setOcatDirty(false);
      renderOcatAll();
      showToast(`Loaded ${res.path}`);
    }
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-ocat-load-path").addEventListener("click", async () => {
  try {
    const p = document.getElementById("input-ocat-path").value.trim();
    const res = await api("/api/ocat/load", "POST", { path: p });
    ocatState = res.data;
    setOcatDirty(false);
    renderOcatAll();
    showToast(`Loaded ${ocatState.config_path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-ocat-save").addEventListener("click", async () => {
  try {
    if (!ocatState || !ocatState.loaded) throw new Error("Load a config.plist first.");
    const res = await api("/api/ocat/save", "POST", { config: ocatState.config, create_backup: true });
    ocatState.validation = res.data.validation;
    ocatState.audit = res.data.audit;
    setOcatDirty(false);
    renderOcatAll();
    const ok = res.data.validation?.ok;
    showToast(ok ? "Saved config.plist (auto-backup created) — ocvalidate PASS!" : `Saved with ${res.data.validation?.issue_count} ocvalidate issue(s).`, !ok);
  } catch (e) {
    showToast(e.message, true);
  }
});

async function runOcatValidate() {
  try {
    const res = await api("/api/ocat/validate", "POST", {});
    if (ocatState) ocatState.validation = res.data;
    renderOcatAll();
    showToast(res.data.ok ? "ocvalidate: No issues found!" : `ocvalidate found ${res.data.issue_count} issue(s).`, !res.data.ok);
  } catch (e) {
    showToast(e.message, true);
  }
}
document.getElementById("btn-ocat-revalidate").addEventListener("click", runOcatValidate);

document.getElementById("btn-ocat-migrate").addEventListener("click", async () => {
  try {
    const res = await api("/api/ocat/migrate", "POST", { remove_obsolete: true });
    ocatState.config = res.data.config;
    setOcatDirty(true);
    renderOcatEditor();
    showToast(`Schema synced to OpenCore ${res.data.opencore_version}: +${res.data.added_count} added, -${res.data.removed_count} removed. Click Save!`);
  } catch (e) {
    showToast(e.message, true);
  }
});

async function runOcatSyncDisk(prune) {
  try {
    const res = await api("/api/ocat/sync-disk", "POST", { remove_missing: prune });
    ocatState.config = res.data.config;
    ocatState.audit = res.data.audit;
    setOcatDirty(true);
    renderOcatAll();
    showToast(`Scan EFI done: +${res.data.added.length} added, ${res.data.removed.length} pruned. Click Save!`);
  } catch (e) {
    showToast(e.message, true);
  }
}
document.getElementById("btn-ocat-sync-disk").addEventListener("click", () => runOcatSyncDisk(false));
document.getElementById("btn-ocat-audit-sync").addEventListener("click", () => runOcatSyncDisk(false));
document.getElementById("btn-ocat-audit-prune").addEventListener("click", () => runOcatSyncDisk(true));

// Updater
document.getElementById("btn-ocat-check-updates").addEventListener("click", async () => {
  try {
    const res = await api("/api/ocat/updates");
    const d = res.data;
    document.getElementById("ocat-updates-summary").textContent =
      `Cached OpenCore ${d.cached_oc_version} — ${d.pending_oc_count} OpenCore file update(s), ${d.pending_kext_count} Kext update(s) available.`;
    document.getElementById("ocat-oc-updates-tbody").innerHTML = (d.opencore_updates || []).map((u) => `
      <tr><td><code>${escapeHtml(u.file)}</code></td><td><span class="badge ${u.status === "up-to-date" ? "badge-ok" : "badge-warn"}">${u.status}</span></td></tr>
    `).join("") || `<tr><td colspan="2" class="muted center">No OpenCore files found in EFI.</td></tr>`;
    document.getElementById("ocat-kext-updates-tbody").innerHTML = (d.kext_updates || []).map((k) => `
      <tr><td><code>${escapeHtml(k.kext)}</code></td><td>${escapeHtml(k.installed_version)} → ${escapeHtml(k.cached_version)}</td><td><span class="badge ${k.status === "up-to-date" ? "badge-ok" : k.status === "update-available" ? "badge-warn" : "badge-info"}">${k.status}</span></td></tr>
    `).join("") || `<tr><td colspan="3" class="muted center">No kexts found.</td></tr>`;
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-ocat-run-upgrade").addEventListener("click", async () => {
  try {
    const res = await api("/api/ocat/upgrade-efi", "POST", { upgrade_oc: true, upgrade_kexts: true, migrate_schema: true });
    await loadOcatState();
    document.getElementById("btn-ocat-check-updates").click();
    showToast(`Upgraded ${res.data.upgraded_files.length} file(s)! Backup saved at ${res.data.backup_dir}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

// Diff Viewer
async function runOcatDiff(otherPath) {
  try {
    const res = await api("/api/ocat/diff", "POST", { other_path: otherPath || "" });
    const d = res.data;
    document.getElementById("ocat-diff-summary").textContent =
      `Comparing against ${d.other_path} (+${d.added_lines} / -${d.removed_lines} lines)`;
    document.getElementById("ocat-diff-output").textContent = d.diff || "(No differences — configs are identical)";
  } catch (e) {
    showToast(e.message, true);
  }
}
document.getElementById("btn-ocat-diff-sample").addEventListener("click", () => runOcatDiff(""));
document.getElementById("btn-ocat-diff-browse").addEventListener("click", async () => {
  const res = await api("/api/browse", "POST", {
    mode: "file",
    title: "Select config.plist to compare against",
    filetypes: [["Plist files", "*.plist"], ["All files", "*.*"]],
  });
  if (res.path) runOcatDiff(res.path);
});

// ESP Mounter, Backup & Deploy
async function refreshOcatEsp() {
  try {
    const res = await api("/api/ocat/esp");
    const list = res.data || [];
    const tbody = document.getElementById("ocat-esp-tbody");
    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted center">No GPT EFI System Partitions detected.</td></tr>`;
      return;
    }
    tbody.innerHTML = list.map((p) => `
      <tr>
        <td>Disk ${escapeHtml(String(p.disk_number))} (${escapeHtml(p.disk_name)})</td>
        <td>Partition ${escapeHtml(String(p.partition_number))}</td>
        <td>${p.size_mb} MB</td>
        <td><code>${p.mounted ? escapeHtml(p.mount_point) : "Not mounted"}</code></td>
        <td>${p.has_opencore ? '<span class="badge badge-ok">OpenCore Found</span>' : '<span class="muted">—</span>'}</td>
        <td>
          ${p.mounted
            ? `<button class="btn btn-sm btn-secondary" data-esp-use="${escapeHtml(p.mount_point)}">Use as Deploy Target</button>`
            : `<button class="btn btn-sm btn-primary" data-esp-mount-d="${p.disk_number}" data-esp-mount-p="${p.partition_number}">Mount S:\\</button>`}
        </td>
      </tr>
    `).join("");
    tbody.querySelectorAll("[data-esp-use]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById("input-ocat-deploy-dst").value = btn.dataset.espUse;
        showToast(`Deploy target set to ${btn.dataset.espUse}`);
      });
    });
    tbody.querySelectorAll("[data-esp-mount-d]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const rawD = btn.dataset.espMountD;
          const rawP = btn.dataset.espMountP;
          const isMacDev = /^disk\d+s\d+$/i.test(rawP || "");
          const r = await api("/api/ocat/esp/mount", "POST", {
            disk_number: isMacDev ? rawD : Number(rawD),
            partition_number: isMacDev ? rawP : Number(rawP),
            device_id: isMacDev ? rawP : "",
            drive_letter: "S",
          });
          showToast(`Mounted ESP at ${r.data.mount_point}`);
          refreshOcatEsp();
        } catch (e) {
          showToast(e.message, true);
        }
      });
    });
  } catch (e) {
    showToast(e.message, true);
  }
}
document.getElementById("btn-ocat-esp-refresh").addEventListener("click", refreshOcatEsp);
document.getElementById("btn-ocat-backup-efi").addEventListener("click", async () => {
  try {
    const res = await api("/api/ocat/esp/backup", "POST", { tag: "manual" });
    showToast(`EFI backed up to ${res.backup_path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});
document.getElementById("btn-ocat-deploy-src-browse").addEventListener("click", async () => {
  const res = await api("/api/browse", "POST", { mode: "folder", title: "Select Source EFI Folder" });
  if (res.path) document.getElementById("input-ocat-deploy-src").value = res.path;
});
document.getElementById("btn-ocat-deploy-dst-browse").addEventListener("click", async () => {
  const res = await api("/api/browse", "POST", { mode: "folder", title: "Select Target Drive or Folder" });
  if (res.path) document.getElementById("input-ocat-deploy-dst").value = res.path;
});
document.getElementById("btn-ocat-deploy-run").addEventListener("click", async () => {
  try {
    const src = document.getElementById("input-ocat-deploy-src").value.trim();
    const dst = document.getElementById("input-ocat-deploy-dst").value.trim();
    if (!dst) throw new Error("Select a target drive or folder first.");
    const res = await api("/api/ocat/esp/deploy", "POST", { source_efi_dir: src || undefined, target_path: dst });
    showToast(`Deployed EFI -> ${res.data.deployed_to}` + (res.data.backup_path ? ` (old EFI backed up)` : ""));
  } catch (e) {
    showToast(e.message, true);
  }
});

// =========================================================================
// macOS Recovery Downloader & USB Bootloader Installer
// =========================================================================

let macrecState = null;
let macrecPollTimer = null;

async function loadMacRecoveryState() {
  try {
    const res = await api("/api/macrecovery/state");
    macrecState = res.data;
    renderMacRecovery();
    if (macrecState.status?.running && !macrecPollTimer) {
      macrecPollTimer = setInterval(loadMacRecoveryState, 1000);
    } else if (!macrecState.status?.running && macrecPollTimer) {
      clearInterval(macrecPollTimer);
      macrecPollTimer = null;
    }
  } catch (e) {
    console.warn("macrecovery state load skipped:", e.message);
  }
}

function renderMacRecovery() {
  if (!macrecState) return;
  const sel = document.getElementById("select-macrec-version");
  if (sel && sel.options.length === 0 && macrecState.catalog) {
    sel.innerHTML = macrecState.catalog
      .map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)} (${escapeHtml(c.board_id)}) — ${escapeHtml(c.notes)}</option>`)
      .join("");
  }

  const st = macrecState.status || {};
  document.getElementById("macrec-stage-text").textContent = st.stage || "Idle";
  document.getElementById("macrec-pct-text").textContent = `${st.percent || 0}%`;
  document.getElementById("macrec-progress-fill").style.width = `${Math.min(100, st.percent || 0)}%`;

  const speedEl = document.getElementById("macrec-speed-text");
  if (st.running && st.total_bytes > 0) {
    const dlMb = (st.downloaded_bytes / (1024 * 1024)).toFixed(1);
    const totMb = (st.total_bytes / (1024 * 1024)).toFixed(1);
    speedEl.textContent = `${st.current_file}: ${dlMb} MB / ${totMb} MB (${st.speed_mbps || 0} MB/s)`;
  } else {
    speedEl.textContent = st.last_completed ? `Saved to: ${st.last_completed}` : "";
  }

  const errBox = document.getElementById("macrec-error-box");
  if (st.error) {
    errBox.textContent = st.error;
    errBox.classList.remove("hidden");
  } else {
    errBox.classList.add("hidden");
  }

  document.getElementById("btn-macrec-download").disabled = !!st.running;
  document.getElementById("btn-macrec-cancel").classList.toggle("hidden", !st.running);

  // Downloaded table + installer dropdown
  const dls = macrecState.downloaded || [];
  const tbody = document.getElementById("macrec-downloaded-tbody");
  const instSel = document.getElementById("select-macrec-install-id");
  const prevChoice = instSel.value;

  if (!dls.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted center">Belum ada image macOS Recovery yang di-download.</td></tr>`;
    instSel.innerHTML = `<option value="">(Download macOS Recovery dulu di Langkah 1)</option>`;
  } else {
    tbody.innerHTML = dls.map((d) => `
      <tr>
        <td><strong>${escapeHtml(d.name)}</strong></td>
        <td><code>${escapeHtml(d.dmg_file)}</code></td>
        <td>${d.size_mb} MB</td>
        <td>${d.complete ? '<span class="badge badge-ok">Ready</span>' : '<span class="badge badge-warn">Incomplete</span>'}</td>
        <td><button class="btn btn-sm btn-secondary" data-use-rec="${escapeHtml(d.id)}">Use for USB</button></td>
      </tr>
    `).join("");
    tbody.querySelectorAll("[data-use-rec]").forEach((btn) => {
      btn.addEventListener("click", () => {
        instSel.value = btn.dataset.useRec;
        showToast(`Selected ${btn.dataset.useRec} for USB installation.`);
      });
    });
    instSel.innerHTML = dls.map((d) => `<option value="${escapeHtml(d.id)}">${escapeHtml(d.name)} (${d.size_mb} MB)</option>`).join("");
    if (prevChoice && dls.some((d) => d.id === prevChoice)) instSel.value = prevChoice;
  }
}

async function refreshMacRecUsb() {
  try {
    const res = await api("/api/macrecovery/usb");
    const drives = res.data || [];
    const tbody = document.getElementById("macrec-usb-tbody");
    if (!drives.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted center">Tidak ada USB flashdisk terdeteksi. Colokkan USB lalu klik Rescan USB, atau Browse folder target secara manual.</td></tr>`;
      return;
    }
    tbody.innerHTML = drives.map((d) => `
      <tr>
        <td><strong><code>${escapeHtml(d.mount_point)}</code></strong></td>
        <td>${escapeHtml(d.label)} <span class="muted small">(${escapeHtml(d.disk_name)})</span></td>
        <td><code>${escapeHtml(d.file_system)}</code></td>
        <td>${d.free_gb} / ${d.size_gb} GB</td>
        <td>${d.uefi_ready ? '<span class="badge badge-ok">FAT32 Ready</span>' : '<span class="badge badge-warn">Format ke FAT32 untuk UEFI!</span>'}</td>
        <td><button class="btn btn-sm btn-primary" data-pick-usb="${escapeHtml(d.mount_point)}">Pilih USB Ini</button></td>
      </tr>
    `).join("");
    tbody.querySelectorAll("[data-pick-usb]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById("input-macrec-target").value = btn.dataset.pickUsb;
        showToast(`USB target set to ${btn.dataset.pickUsb}`);
      });
    });
  } catch (e) {
    showToast(e.message, true);
  }
}

document.getElementById("btn-macrec-download").addEventListener("click", async () => {
  try {
    const id = document.getElementById("select-macrec-version").value;
    if (!id) return;
    await api("/api/macrecovery/download", "POST", { macos_id: id });
    showToast(`Started downloading ${id} from osrecovery.apple.com...`);
    loadMacRecoveryState();
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-macrec-cancel").addEventListener("click", async () => {
  try {
    await api("/api/macrecovery/cancel", "POST", {});
    showToast("Download cancelled.");
    loadMacRecoveryState();
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-macrec-open-dir").addEventListener("click", async () => {
  if (macrecState?.recovery_root) {
    await api("/api/open-folder", "POST", { path: macrecState.recovery_root });
  }
});
document.getElementById("btn-macrec-refresh-usb").addEventListener("click", refreshMacRecUsb);
document.getElementById("btn-macrec-usb-rescan").addEventListener("click", refreshMacRecUsb);

document.getElementById("btn-macrec-target-browse").addEventListener("click", async () => {
  const r = await api("/api/browse", "POST", { mode: "folder", title: "Select Target USB Drive or Folder" });
  if (r.path) document.getElementById("input-macrec-target").value = r.path;
});
document.getElementById("btn-macrec-efi-browse").addEventListener("click", async () => {
  const r = await api("/api/browse", "POST", { mode: "folder", title: "Select OpenCore EFI Folder" });
  if (r.path) document.getElementById("input-macrec-efi").value = r.path;
});

document.getElementById("btn-macrec-install-usb").addEventListener("click", async () => {
  try {
    const target_root = document.getElementById("input-macrec-target").value.trim();
    if (!target_root) throw new Error("Pilih USB drive atau folder target terlebih dahulu.");
    const efi_dir = document.getElementById("input-macrec-efi").value.trim();
    const recovery_id = document.getElementById("select-macrec-install-id").value;
    const include_efi = document.getElementById("chk-macrec-include-efi").checked;
    const include_recovery = document.getElementById("chk-macrec-include-rec").checked;

    const btn = document.getElementById("btn-macrec-install-usb");
    btn.disabled = true;
    btn.textContent = "Installing to USB...";
    try {
      const res = await api("/api/macrecovery/install-usb", "POST", {
        target_root,
        efi_dir: efi_dir || undefined,
        recovery_id: recovery_id || undefined,
        include_efi,
        include_recovery,
      });
      const d = res.data;
      const box = document.getElementById("macrec-install-result");
      box.innerHTML = `<strong>USB Bootloader siap boot!</strong> Target: <code>${escapeHtml(d.target_root)}</code><br/>` +
        d.copied.map((c) => `✓ ${escapeHtml(c)}`).join("<br/>") +
        (d.backup_path ? `<br/>Backup EFI lama: <code>${escapeHtml(d.backup_path)}</code>` : "");
      box.classList.remove("hidden");
      showToast("Berhasil install OpenCore EFI + macOS Recovery ke USB!");
      refreshMacRecUsb();
    } finally {
      btn.disabled = false;
      btn.textContent = "Install Bootloader + macOS Recovery ke USB";
    }
  } catch (e) {
    showToast(e.message, true);
  }
});

// =========================================================================
// Fn Brightness Keys Manual SSDT Studio
// =========================================================================

function _syncBrightnessModeVisibility() {
  const mode = document.getElementById("select-bkey-mode")?.value || "ec_qxx";
  document.getElementById("bkey-ec-inputs")?.classList.toggle("hidden", mode !== "ec_qxx");
  document.getElementById("bkey-ps2-inputs")?.classList.toggle("hidden", mode !== "ps2_map");
  document.getElementById("grp-bkey-notify")?.classList.toggle("hidden", mode === "ps2_map");
  document.getElementById("grp-bkey-adb")?.classList.toggle("hidden", mode !== "ps2_map");
}

function renderBrightnessKeys() {
  const bk = appState?.brightness_keys;
  if (!bk) return;
  const cfg = bk.config || {};
  const scan = bk.scan || {};

  const chk = document.getElementById("chk-bkey-enabled");
  if (chk) chk.checked = !!cfg.enabled;

  const badge = document.getElementById("badge-bkey-dsdt-status");
  if (badge) {
    const cands = scan.candidates || [];
    badge.textContent = scan.dsdt_loaded
      ? `DSDT OK: ${cands.length} kandidat, ${(scan.all_ec_qxx || []).length} _Qxx`
      : "DSDT: Not loaded";
    badge.className = scan.dsdt_loaded ? "badge badge-ok" : "badge badge-info";
  }

  document.getElementById("select-bkey-mode").value = cfg.mode || "ec_qxx";
  document.getElementById("select-bkey-darwin").value = cfg.darwin_check || "osi";
  document.getElementById("select-bkey-notify").value = cfg.notify_scheme || "0405_0406";
  document.getElementById("select-bkey-adb").value = cfg.adb_scheme || "6b_71";
  document.getElementById("input-bkey-ec").value = cfg.ec_path || "";
  document.getElementById("input-bkey-ps2k").value = cfg.ps2k_path || "";
  document.getElementById("input-bkey-igpu").value = cfg.igpu_path || "";
  document.getElementById("input-bkey-down-m").value = cfg.down_method || "_Q11";
  document.getElementById("input-bkey-up-m").value = cfg.up_method || "_Q12";
  document.getElementById("input-bkey-down-sc").value = cfg.down_scancode || "e04c";
  document.getElementById("input-bkey-up-sc").value = cfg.up_scancode || "e054";
  _syncBrightnessModeVisibility();

  const tbody = document.getElementById("bkey-candidates-tbody");
  const cands = scan.candidates || [];
  if (!cands.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted center">${
      scan.dsdt_loaded ? "Tidak ditemukan kandidat 0x86/0x87 langsung di DSDT — gunakan ACPIDebug Tracer." : "Load DSDT / Report.json di Tab 1 atau klik Scan DSDT di atas."
    }</td></tr>`;
    return;
  }

  tbody.innerHTML = cands.map((c) => `
    <tr>
      <td><code>${escapeHtml(c.method)}</code></td>
      <td><code>${escapeHtml(c.parent_path)}</code></td>
      <td><span class="badge ${c.direction === "down" ? "badge-warn" : c.direction === "up" ? "badge-ok" : "badge-info"}">${escapeHtml(c.direction)}</span></td>
      <td>${escapeHtml(c.reason)}</td>
      <td style="white-space:nowrap;">
        ${c.method === "BRT6"
          ? `<button class="btn btn-sm btn-primary" data-bkey-brt6="${escapeHtml(c.parent_path)}">Pakai BRT6</button>`
          : `<button class="btn btn-sm btn-secondary" data-bkey-down="${escapeHtml(c.method)}" data-bkey-ec="${escapeHtml(c.parent_path)}">Set Down</button>
             <button class="btn btn-sm btn-secondary" data-bkey-up="${escapeHtml(c.method)}" data-bkey-ec="${escapeHtml(c.parent_path)}">Set Up</button>`}
      </td>
    </tr>
  `).join("");

  tbody.querySelectorAll("[data-bkey-down]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await _saveBrightnessForm({
        mode: "ec_qxx",
        down_method: btn.dataset.bkeyDown,
        ec_path: btn.dataset.bkeyEc,
      });
      showToast(`Set Brightness Down = ${btn.dataset.bkeyDown}`);
    });
  });
  tbody.querySelectorAll("[data-bkey-up]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await _saveBrightnessForm({
        mode: "ec_qxx",
        up_method: btn.dataset.bkeyUp,
        ec_path: btn.dataset.bkeyEc,
      });
      showToast(`Set Brightness Up = ${btn.dataset.bkeyUp}`);
    });
  });
  tbody.querySelectorAll("[data-bkey-brt6]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await _saveBrightnessForm({
        mode: "dell_brt6",
        igpu_path: btn.dataset.bkeyBrt6,
      });
      showToast(`Set Dell BRT6 mode @ ${btn.dataset.bkeyBrt6}`);
    });
  });
}

async function _saveBrightnessForm(extraOverrides = {}) {
  const payload = {
    enabled: document.getElementById("chk-bkey-enabled").checked,
    mode: document.getElementById("select-bkey-mode").value,
    darwin_check: document.getElementById("select-bkey-darwin").value,
    notify_scheme: document.getElementById("select-bkey-notify").value,
    adb_scheme: document.getElementById("select-bkey-adb").value,
    ec_path: document.getElementById("input-bkey-ec").value.trim(),
    ps2k_path: document.getElementById("input-bkey-ps2k").value.trim(),
    igpu_path: document.getElementById("input-bkey-igpu").value.trim(),
    down_method: document.getElementById("input-bkey-down-m").value.trim(),
    up_method: document.getElementById("input-bkey-up-m").value.trim(),
    down_scancode: document.getElementById("input-bkey-down-sc").value.trim(),
    up_scancode: document.getElementById("input-bkey-up-sc").value.trim(),
    ...extraOverrides,
  };
  const res = await api("/api/brightness/config", "POST", payload);
  if (appState) appState.brightness_keys = res.data;
  renderBrightnessKeys();
}

[
  "chk-bkey-enabled", "select-bkey-mode", "select-bkey-darwin",
  "select-bkey-notify", "select-bkey-adb", "input-bkey-ec",
  "input-bkey-ps2k", "input-bkey-igpu", "input-bkey-down-m",
  "input-bkey-up-m", "input-bkey-down-sc", "input-bkey-up-sc",
].forEach((id) => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", () => _saveBrightnessForm());
});

document.getElementById("btn-bkey-load-dsdt").addEventListener("click", async () => {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      multiple: true,
      title: "Select DSDT / SSDT File(s) (.aml or .dsl) for Fn Brightness Scan",
      filetypes: [
        ["ACPI / DSDT Files", "*.aml *.dsl"],
        ["AML Binary", "*.aml"],
        ["DSL Source", "*.dsl"],
        ["All Files", "*.*"],
      ],
    });
    const picked = (res.paths && res.paths.length) ? res.paths : (res.path ? [res.path] : []);
    if (picked.length) {
      await api("/api/xhub/load-acpi", "POST", { paths: picked, allow_no_usb: true });
      await refreshState();
      const cnt = (appState?.brightness_keys?.scan?.candidates || []).length;
      showToast(`DSDT berhasil dimuat & dipindai (${cnt} kandidat Fn Brightness ditemukan).`);
    }
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-bkey-scan-dsdt").addEventListener("click", async () => {
  try {
    const res = await api("/api/brightness/scan-dsdt", "POST", {});
    if (appState) appState.brightness_keys = res.data;
    renderBrightnessKeys();
    showToast(`DSDT Scan selesai (${(res.data.scan?.candidates || []).length} kandidat ditemukan).`);
  } catch (e) {
    showToast(e.message, true);
  }
});

async function runLiveKeyCapture(targetSide) {
  const box = document.getElementById("bkey-capture-result");
  box.className = "alert alert-info";
  box.classList.remove("hidden");
  box.textContent = `Tekan tombol Brightness ${targetSide === "down" ? "− (Down)" : "+ (Up)"} di keyboard Anda sekarang (menunggu 8 detik)...`;

  // Also attach brief browser keydown fallback listener
  let browserFallback = null;
  const onBrowserKey = (ev) => {
    if (!["Shift", "Control", "Alt", "Meta"].includes(ev.key)) {
      browserFallback = { key: ev.key, code: ev.code, keyCode: ev.keyCode };
    }
  };
  window.addEventListener("keydown", onBrowserKey, { once: true });

  try {
    const res = await api("/api/brightness/capture-key", "POST", { timeout_sec: 8 });
    const d = res.data;
    if (d.path_detected === "ps2_scancode" && d.ps2_scancode) {
      box.className = "alert alert-success";
      box.innerHTML = `<strong>${escapeHtml(d.message)}</strong>`;
      await _saveBrightnessForm({
        mode: "ps2_map",
        [targetSide === "down" ? "down_scancode" : "up_scancode"]: d.ps2_scancode,
      });
    } else if (d.path_detected === "acpi_ec") {
      box.className = "alert alert-success";
      box.innerHTML = `<strong>${escapeHtml(d.message)}</strong>`;
      await _saveBrightnessForm({ mode: "ec_qxx" });
    } else if (browserFallback) {
      box.className = "alert alert-info";
      box.textContent = `Browser key terdeteksi: ${browserFallback.code} (${browserFallback.key}, keyCode=${browserFallback.keyCode}).`;
    } else {
      box.className = "alert alert-danger";
      box.textContent = d.message || "Tidak ada tombol terdeteksi.";
    }
  } catch (e) {
    box.className = "alert alert-danger";
    box.textContent = e.message;
  } finally {
    window.removeEventListener("keydown", onBrowserKey);
  }
}

document.getElementById("btn-bkey-cap-down").addEventListener("click", () => runLiveKeyCapture("down"));
document.getElementById("btn-bkey-cap-up").addEventListener("click", () => runLiveKeyCapture("up"));

document.getElementById("btn-bkey-preview").addEventListener("click", async () => {
  try {
    await _saveBrightnessForm();
    const res = await api("/api/brightness/preview");
    const d = res.data;
    const card = document.getElementById("bkey-preview-card");
    document.getElementById("bkey-dsl-code").textContent = d.dsl;
    const renBox = document.getElementById("bkey-renames-box");
    renBox.innerHTML = d.renames && d.renames.length
      ? `<strong>Required OpenCore ACPI → Patch Renames (${d.renames.length}):</strong>` +
        d.renames.map((r) => `<div class="muted small">• <code>${escapeHtml(r.FindText)}</code> → <code>${escapeHtml(r.ReplaceText)}</code> (<code>${escapeHtml(r.FindHex)}</code> → <code>${escapeHtml(r.ReplaceHex)}</code>, Base: <code>${escapeHtml(r.Base || "Global")}</code>)</div>`).join("")
      : `<div class="muted small">Mode ini tidak membutuhkan ACPI binary rename (0 patch).</div>`;
    card.classList.remove("hidden");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-bkey-close-preview").addEventListener("click", () => {
  document.getElementById("bkey-preview-card").classList.add("hidden");
});

document.getElementById("btn-bkey-export").addEventListener("click", async () => {
  try {
    await _saveBrightnessForm();
    const res = await api("/api/brightness/export", "POST", {});
    showToast(`Exported SSDT-BKEY.aml -> ${res.data.aml_path} (${res.data.renames_count} rename patch)`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-bkey-export-dbg").addEventListener("click", async () => {
  try {
    await _saveBrightnessForm();
    const res = await api("/api/brightness/export-debug", "POST", {});
    showToast(`Exported ACPIDebug tracer SSDT-EC-DBG.aml (${res.data.methods_count} _Qxx) -> ${res.data.aml_path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

// =========================================================================
// AppleALC Audio Studio (Codec Analyzer, Layout-ID Generator & Slim Builder)
// =========================================================================
let appleAlcState = null;

async function loadAppleAlcState() {
  try {
    const res = await api("/api/applealc/state");
    appleAlcState = res.data;
    renderAppleAlcStudio();
  } catch (e) {
    // Non-fatal on startup
  }
}

function renderAppleAlcStudio() {
  const st = appleAlcState;
  if (!st) return;

  const xBadge = document.getElementById("badge-alc-xcode");
  if (xBadge) {
    xBadge.textContent = st.xcodebuild_available
      ? "xcodebuild: Ready (macOS)"
      : "xcodebuild: macOS + Xcode required for compile";
    xBadge.className = `badge ${st.xcodebuild_available ? "badge-success" : "badge-warn"}`;
  }

  const srcInput = document.getElementById("input-alc-src-dir");
  if (srcInput && st.source_dir && document.activeElement !== srcInput) {
    srcInput.value = st.source_dir;
  }

  // Render Alternative Audio Kexts
  const altBox = document.getElementById("alc-alt-kexts-list");
  if (altBox) {
    altBox.innerHTML = (st.alt_audio_kexts || [])
      .map(
        (k) => `<div style="margin-bottom:8px;">
          <strong><a href="${escapeHtml(k.repo)}" target="_blank" rel="noopener">${escapeHtml(k.name)}</a></strong>
          <span class="muted">(${escapeHtml(k.codec)})</span><br/>
          <span class="muted">${escapeHtml(k.notes)}</span>
        </div>`
      )
      .join("");
  }

  // Render Codec Dump Analysis
  const d = st.parsed_dump;
  const analysisCard = document.getElementById("alc-analysis-card");
  const customCard = document.getElementById("alc-custom-card");
  const statusEl = document.getElementById("alc-dump-status");

  if (d) {
    statusEl.textContent = `Loaded: ${st.dump_source_label} • ${d.codec_name} (${d.vendor_id_hex}) • ${d.active_pin_count} active pins`;
    analysisCard.classList.remove("hidden");
    customCard.classList.remove("hidden");

    document.getElementById("alc-codec-title").textContent = `${d.codec_name} — Routing Schematic (Hex & Decimal)`;
    document.getElementById("alc-codec-meta").textContent =
      `Vendor: ${d.vendor_id_hex} (dec ${d.vendor_id_dec}) • Subsys: ${d.subsystem_id_hex} • ${d.node_count} nodes`;
    document.getElementById("alc-svg-container").innerHTML = d.svg || "";

    const pmLines = [];
    (d.output_paths || []).forEach((op) => {
      pmLines.push(`<div><span class="badge badge-info">OUT</span> <strong>${escapeHtml(op.role)}</strong> (${escapeHtml(op.pin_hex)}): <code>${op.path_dec.join(" → ")}</code>${op.has_eapd ? " • <strong>EAPD</strong>" : ""}</div>`);
    });
    (d.input_paths || []).forEach((ip) => {
      pmLines.push(`<div><span class="badge badge-warn">IN</span> <strong>${escapeHtml(ip.role)}</strong> (${escapeHtml(ip.pin_hex)}): <code>${ip.path_dec.join(" → ")}</code></div>`);
    });
    document.getElementById("alc-pathmaps-box").innerHTML = pmLines.length
      ? pmLines.join("")
      : `<span class="muted">Tidak ada jalur audio aktif terdeteksi.</span>`;

    document.getElementById("alc-pinverbs-box").textContent = d.pin_config_verbs || "—";
    document.getElementById("alc-verb-cmds").innerHTML = (d.alc_verbs || []).length
      ? `<strong>Perintah <code>alc-verb</code>:</strong>` +
        d.alc_verbs
          .map((v) => `<div style="margin-top:4px;">${escapeHtml(v.purpose)}:<br/><code>${escapeHtml(v.command)}</code></div>`)
          .join("")
      : `<span class="muted">Tidak ada perintah EAPD/Jack Sense khusus.</span>`;

    document.getElementById("alc-pins-tbody").innerHTML = (d.active_pins || [])
      .map(
        (p) => `<tr>
          <td><code>${escapeHtml(p.nid_hex)}</code> (<strong>${p.nid_dec}</strong>)</td>
          <td><strong>${escapeHtml(p.device)}</strong> • ${escapeHtml(p.connectivity)}</td>
          <td>${escapeHtml(p.location)}</td>
          <td><code>${escapeHtml(p.pin_default_hex)}</code></td>
          <td>${p.has_eapd ? '<span class="badge badge-warn">EAPD</span>' : "—"}</td>
          <td><code>${(p.connections_dec || []).join(", ") || "—"}</code></td>
        </tr>`
      )
      .join("");

    renderAppleAlcXmlPreview();
  } else {
    analysisCard.classList.add("hidden");
    customCard.classList.add("hidden");
  }

  // Render Slim Builder Codec & Layout selectors
  renderAppleAlcSlimSelectors();
  autoFillAppleAlcLookup();
}

function renderAppleAlcXmlPreview() {
  const st = appleAlcState;
  const box = document.getElementById("alc-xml-preview");
  if (!st || !box) return;
  const tab = document.getElementById("select-alc-preview-tab")?.value || "platforms_xml";
  if (tab === "dec_dump") {
    box.textContent = st.parsed_dump?.dec_dump || "";
  } else {
    box.textContent = (st.generated_files && st.generated_files[tab]) || "";
  }
}

function renderAppleAlcSlimSelectors() {
  const st = appleAlcState;
  const codecs = st?.available_codecs || [];
  const q = (document.getElementById("input-alc-codec-filter")?.value || "").trim().toLowerCase();
  const filtered = codecs.filter((c) => !q || c.name.toLowerCase().includes(q) || c.vendor.toLowerCase().includes(q));
  const cSel = document.getElementById("select-alc-slim-codec");
  const lSel = document.getElementById("select-alc-slim-layout");
  if (!cSel || !lSel) return;

  const prevCodec = cSel.value;
  cSel.disabled = filtered.length === 0;
  cSel.innerHTML = filtered.length
    ? filtered.map((c) => `<option value="${escapeHtml(c.name)}" ${c.name === prevCodec ? "selected" : ""}>${escapeHtml(c.name)} (${escapeHtml(c.vendor)} • ${c.layout_count} layouts)</option>`).join("")
    : `<option value="">${codecs.length ? "Tidak ada codec cocok filter" : "Scan / Clone AppleALC source dulu..."}</option>`;

  const chosen = filtered.find((c) => c.name === cSel.value) || filtered[0];
  if (chosen && chosen.layouts?.length) {
    lSel.disabled = false;
    lSel.innerHTML = chosen.layouts
      .map((l) => `<option value="${l.id}">Layout ${l.id} — ${escapeHtml(l.comment.slice(0, 72))}</option>`)
      .join("");
  } else {
    lSel.disabled = true;
    lSel.innerHTML = `<option value="">Pilih Codec dulu...</option>`;
  }
}

document.getElementById("btn-alc-browse-dump").addEventListener("click", async () => {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "file",
      title: "Select Linux / OpenCore codec_dump.txt",
      filetypes: [["Text / Dump Files", "*.txt *.dump"], ["All Files", "*.*"]],
    });
    if (res.path) {
      document.getElementById("input-alc-dump-path").value = res.path;
      const out = await api("/api/applealc/parse-dump", "POST", { file_path: res.path });
      appleAlcState = out.data;
      renderAppleAlcStudio();
      showToast(`Codec dump dianalisis: ${appleAlcState.parsed_dump?.codec_name}`);
    }
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-alc-load-sample").addEventListener("click", async () => {
  try {
    const out = await api("/api/applealc/parse-dump", "POST", { use_sample: true });
    appleAlcState = out.data;
    renderAppleAlcStudio();
    showToast("Sample Realtek ALC256 codec dump dimuat!");
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-alc-parse-path").addEventListener("click", async () => {
  const p = document.getElementById("input-alc-dump-path").value.trim();
  if (!p) return showToast("Masukkan path codec_dump.txt terlebih dahulu.", true);
  try {
    const out = await api("/api/applealc/parse-dump", "POST", { file_path: p });
    appleAlcState = out.data;
    renderAppleAlcStudio();
    showToast(`Codec dump dianalisis: ${appleAlcState.parsed_dump?.codec_name}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-alc-parse-text").addEventListener("click", async () => {
  const txt = document.getElementById("textarea-alc-dump").value.trim();
  if (!txt) return showToast("Tempel teks codec_dump.txt terlebih dahulu.", true);
  try {
    const out = await api("/api/applealc/parse-dump", "POST", { raw_text: txt });
    appleAlcState = out.data;
    renderAppleAlcStudio();
    showToast(`Codec dump dianalisis: ${appleAlcState.parsed_dump?.codec_name}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("select-alc-preview-tab").addEventListener("change", renderAppleAlcXmlPreview);

async function exportAppleAlcCustom() {
  try {
    const lid = Number(document.getElementById("input-alc-layout-id").value || 99);
    const out = await api("/api/applealc/export-custom", "POST", { layout_id: lid });
    appleAlcState = out.data.state;
    renderAppleAlcStudio();
    showToast(`Custom Layout ${lid} berhasil diekspor ke ${out.data.output_dir}`);
  } catch (e) {
    showToast(e.message, true);
  }
}

document.getElementById("btn-alc-export-custom").addEventListener("click", exportAppleAlcCustom);
document.getElementById("btn-alc-regen-export").addEventListener("click", exportAppleAlcCustom);

document.getElementById("btn-alc-browse-src").addEventListener("click", async () => {
  try {
    const res = await api("/api/browse", "POST", {
      mode: "folder",
      title: "Select acidanthera/AppleALC Source Folder",
    });
    if (res.path) {
      document.getElementById("input-alc-src-dir").value = res.path;
      const out = await api("/api/applealc/slim/scan-source", "POST", { source_dir: res.path });
      appleAlcState = out.data;
      renderAppleAlcStudio();
      showToast(`Ditemukan ${(appleAlcState.available_codecs || []).length} codec di AppleALC source!`);
    }
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-alc-scan-src").addEventListener("click", async () => {
  const dir = document.getElementById("input-alc-src-dir").value.trim();
  if (!dir) return showToast("Masukkan folder source AppleALC terlebih dahulu.", true);
  try {
    const out = await api("/api/applealc/slim/scan-source", "POST", { source_dir: dir });
    appleAlcState = out.data;
    renderAppleAlcStudio();
    showToast(`Ditemukan ${(appleAlcState.available_codecs || []).length} codec di AppleALC source!`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-alc-clone-src").addEventListener("click", async () => {
  try {
    showToast("Cloning acidanthera/AppleALC... harap tunggu.");
    const out = await api("/api/applealc/slim/clone-source", "POST", {});
    appleAlcState = out.data;
    renderAppleAlcStudio();
    showToast(`AppleALC source siap (${(appleAlcState.available_codecs || []).length} codec)!`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("input-alc-codec-filter").addEventListener("input", renderAppleAlcSlimSelectors);
document.getElementById("select-alc-slim-codec").addEventListener("change", renderAppleAlcSlimSelectors);

async function runSlimAppleAlcBuild(dryRun) {
  const codec = document.getElementById("select-alc-slim-codec").value;
  const layoutId = Number(document.getElementById("select-alc-slim-layout").value || 0);
  if (!codec || !layoutId) return showToast("Pilih Codec dan Layout-ID terlebih dahulu.", true);
  const resEl = document.getElementById("alc-slim-result");
  try {
    showToast(dryRun ? `Dry-run prune ${codec} layout ${layoutId}...` : `Building Slim AppleALC-${codec}-layout${layoutId}.kext via xcodebuild...`);
    const out = await api("/api/applealc/slim/build", "POST", {
      codec_name: codec,
      layout_id: layoutId,
      source_dir: document.getElementById("input-alc-src-dir").value.trim() || undefined,
      dry_run: dryRun,
    });
    const d = out.data;
    resEl.textContent = dryRun
      ? `Dry-Run OK: ${d.removed_codecs} codec dihapus, ${d.pruned_pins} PinConfig dihapus (${d.kept_pins} dipertahankan).`
      : `Build OK: ${d.output_kext} (${d.removed_codecs} codec & ${d.pruned_pins} PinConfig dipangkas).`;
    showToast(resEl.textContent);
  } catch (e) {
    resEl.textContent = `Error: ${e.message}`;
    showToast(e.message, true);
  }
}

document.getElementById("btn-alc-slim-dryrun").addEventListener("click", () => runSlimAppleAlcBuild(true));
document.getElementById("btn-alc-slim-build").addEventListener("click", () => runSlimAppleAlcBuild(false));

let alcLookupUserEdited = false;
let alcLookupLastAutoQuery = "";

async function runAppleAlcLookup(query, autoMeta = null) {
  const q = (query || "").trim();
  const box = document.getElementById("alc-lookup-results");
  if (!box || !q) return;
  try {
    const out = await api("/api/applealc/lookup-codec", "POST", { query: q });
    const rows = out.data || [];
    const header = autoMeta
      ? `<div class="muted small" style="margin-bottom:6px;">Auto-detected dari <strong>${escapeHtml(autoMeta.source)}</strong>: ${escapeHtml(autoMeta.name)}</div>`
      : "";
    box.innerHTML = rows.length
      ? header +
        rows
          .map((r) => `<div style="margin-bottom:6px;"><strong>${escapeHtml(r.name)}</strong> (<code>${escapeHtml(r.id)}</code>): <code>${(r.layouts || []).join(", ")}</code></div>`)
          .join("")
      : header + `<span class="muted">Tidak ditemukan codec yang cocok dengan "${escapeHtml(q)}".</span>`;
  } catch (e) {
    if (!autoMeta) showToast(e.message, true);
  }
}

function autoFillAppleAlcLookup() {
  if (alcLookupUserEdited) return;
  const input = document.getElementById("input-alc-lookup");
  if (!input) return;
  const codecs =
    (appState && appState.detected_audio_codecs && appState.detected_audio_codecs.length
      ? appState.detected_audio_codecs
      : appleAlcState && appleAlcState.detected_audio_codecs) || [];
  if (!codecs.length) return;
  const first = codecs[0];
  if (!first || !first.query) return;
  if (input.value.trim() && input.value.trim() !== alcLookupLastAutoQuery) return;
  if (alcLookupLastAutoQuery === first.query && input.value.trim() === first.query) return;
  alcLookupLastAutoQuery = first.query;
  input.value = first.query;
  runAppleAlcLookup(first.query, first);
}

document.getElementById("input-alc-lookup")?.addEventListener("input", () => {
  const val = document.getElementById("input-alc-lookup").value.trim();
  alcLookupUserEdited = Boolean(val);
});

document.getElementById("input-alc-lookup")?.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    alcLookupUserEdited = true;
    runAppleAlcLookup(ev.target.value);
  }
});

document.getElementById("btn-alc-lookup").addEventListener("click", async () => {
  const q = document.getElementById("input-alc-lookup").value.trim();
  if (!q) return;
  alcLookupUserEdited = true;
  await runAppleAlcLookup(q);
});

// =========================================================================
// HiDPI Display Studio & Post-Install Diagnostics
// =========================================================================
let hidpiState = null;

async function loadHidpiState() {
  try {
    const res = await api("/api/hidpi/state");
    hidpiState = res.data;
    renderHidpiStudio();
  } catch (e) {
    // Non-fatal
  }
}

function renderHidpiStudio() {
  const st = hidpiState;
  if (!st) return;
  const dSel = document.getElementById("select-hidpi-display");
  if (dSel) {
    const opts = ['<option value="">(Input Manual Hex)</option>'].concat(
      (st.displays || []).map(
        (d, i) => `<option value="${i}">${escapeHtml(d.name)} (Vendor: ${d.vendor_hex}, Product: ${d.product_hex})</option>`
      )
    );
    dSel.innerHTML = opts.join("");
    if ((st.displays || []).length && !document.getElementById("input-hidpi-vid").value.trim()) {
      const first = st.displays[0];
      dSel.value = "0";
      document.getElementById("input-hidpi-vid").value = first.vendor_hex;
      document.getElementById("input-hidpi-pid").value = first.product_hex;
      if (!document.getElementById("input-hidpi-name").value.trim()) {
        document.getElementById("input-hidpi-name").value = "Pro Display XDR";
      }
    }
  }
  const pSel = document.getElementById("select-hidpi-preset");
  if (pSel && !pSel.options.length) {
    pSel.innerHTML = (st.resolution_presets || [])
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`)
      .join("");
    pSel.value = "1440p";
  }
  const iSel = document.getElementById("select-hidpi-icon");
  if (iSel && !iSel.options.length) {
    iSel.innerHTML = (st.icon_presets || [])
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`)
      .join("");
    iSel.value = "pro_display_xdr";
  }
}

document.getElementById("select-hidpi-display")?.addEventListener("change", (ev) => {
  const idx = ev.target.value;
  if (idx === "" || !hidpiState?.displays?.[Number(idx)]) return;
  const d = hidpiState.displays[Number(idx)];
  document.getElementById("input-hidpi-vid").value = d.vendor_hex;
  document.getElementById("input-hidpi-pid").value = d.product_hex;
});

function _getHidpiFormPayload() {
  return {
    vendor_id: document.getElementById("input-hidpi-vid").value.trim(),
    product_id: document.getElementById("input-hidpi-pid").value.trim(),
    preset_id: document.getElementById("select-hidpi-preset").value,
    custom_resolutions: document.getElementById("input-hidpi-custom").value.trim(),
    icon_preset_id: document.getElementById("select-hidpi-icon").value,
    display_name: document.getElementById("input-hidpi-name").value.trim(),
  };
}

document.getElementById("btn-hidpi-scan")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/hidpi/scan", "POST", {});
    await loadHidpiState();
    showToast(`Terdeteksi ${(res.data || []).length} monitor aktif.`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-hidpi-generate")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/hidpi/generate", "POST", _getHidpiFormPayload());
    const d = res.data;
    document.getElementById("hidpi-preview-box").textContent = d.plist_xml;
    document.getElementById("hidpi-export-status").textContent =
      `Target: ${d.target_path} (${(d.resolutions || []).join(", ")})`;
    showToast(`Profil HiDPI ${d.display_name} (${d.vendor_hex}:${d.product_hex}) siap!`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-hidpi-export")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/hidpi/export", "POST", _getHidpiFormPayload());
    const d = res.data;
    document.getElementById("hidpi-export-status").textContent = `Exported -> ${d.output_dir}`;
    showToast(`HiDPI bundle di-export ke ${d.output_dir} (jalankan install_hidpi.command)!`);
  } catch (e) {
    showToast(e.message, true);
  }
});

async function loadDiagnosticsState() {
  try {
    const res = await api("/api/diagnostics/state");
    const d = res.data || {};
    const iBox = document.getElementById("diag-iservices-box");
    if (iBox) {
      const isrv = d.iservices || {};
      if (!isrv.supported) {
        iBox.innerHTML = `<span class="muted">${escapeHtml(isrv.summary || "Hanya tersedia di macOS.")}</span>`;
      } else {
        iBox.innerHTML = (isrv.checks || [])
          .map(
            (c) => `<div style="margin-bottom:8px;">
              <span class="badge ${c.ok ? "badge-success" : "badge-warn"}">${c.ok ? "OK" : "CHECK"}</span>
              <strong>${escapeHtml(c.name)}</strong><br/>
              <code>${escapeHtml(c.detail)}</code><br/>
              <span class="muted">${escapeHtml(c.hint)}</span>
            </div>`
          )
          .join("");
      }
    }
    const sBox = document.getElementById("diag-sleep-box");
    if (sBox) {
      const sw = d.sleep_wake || {};
      const issuesHtml = (sw.issues || []).length
        ? (sw.issues || [])
            .map((x) => `<div style="margin-bottom:6px;"><span class="badge badge-warn">${escapeHtml(x.key)}=${escapeHtml(x.current)}</span> ${escapeHtml(x.message)}</div>`)
            .join("")
        : `<div class="badge badge-success" style="margin-bottom:6px;">Setelan pmset aman!</div>`;
      const wakesHtml = (sw.wake_reasons || []).length
        ? `<div style="margin-top:8px;"><strong>Recent Wake Log:</strong><pre class="code-box" style="max-height:110px;font-size:11px;">${escapeHtml(sw.wake_reasons.join("\n"))}</pre></div>`
        : "";
      sBox.innerHTML =
        issuesHtml +
        `<div style="margin-top:6px;"><strong>Safe Hackintosh pmset command:</strong><br/><code>${escapeHtml(sw.recommended_cmd || "")}</code></div>` +
        wakesHtml;
    }
    const pSel = document.getElementById("select-diag-panic-file");
    if (pSel) {
      const logs = d.panic_logs || [];
      pSel.innerHTML = ['<option value="">-- Pilih file .panic dari /Library/Logs/DiagnosticReports --</option>']
        .concat(logs.map((l) => `<option value="${escapeHtml(l.path)}">${escapeHtml(l.name)} (${l.size} bytes)</option>`))
        .join("");
    }
    const iSel = document.getElementById("select-diag-igpu-preset");
    if (iSel && !iSel.options.length && (d.igpu_presets || []).length) {
      iSel.innerHTML = d.igpu_presets
        .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`)
        .join("");
    }
  } catch (e) {
    // Non-fatal
  }
}

function renderPanicAnalysis(res) {
  const box = document.getElementById("diag-panic-result");
  if (!box || !res) return;
  const fHtml = (res.findings || []).length
    ? res.findings
        .map(
          (f) => `<div style="margin-bottom:8px;">
            <span class="badge ${f.severity === "critical" ? "badge-danger" : "badge-warn"}">${escapeHtml(f.severity.toUpperCase())}</span>
            <strong>${escapeHtml(f.title)}</strong><br/>
            <span>${escapeHtml(f.fix)}</span>
          </div>`
        )
        .join("")
    : `<div class="muted">${escapeHtml(res.summary || "Tidak ditemukan pola panic khusus.")}</div>`;
  const kHtml = (res.suspect_kexts || []).length
    ? `<div style="margin-top:6px;"><strong>Suspect Kexts:</strong> <code>${escapeHtml(res.suspect_kexts.join(", "))}</code></div>`
    : "";
  const pLine = res.panic_line ? `<div style="margin-bottom:6px;"><code>${escapeHtml(res.panic_line)}</code></div>` : "";
  box.innerHTML = `<div><strong>Sumber:</strong> ${escapeHtml(res.source || "")}</div>` + pLine + fHtml + kHtml;
}

document.getElementById("btn-diag-refresh")?.addEventListener("click", async () => {
  await loadDiagnosticsState();
  showToast("Live Diagnostics diperbarui!");
});

document.getElementById("btn-diag-analyze-file")?.addEventListener("click", async () => {
  const path = document.getElementById("select-diag-panic-file").value;
  if (!path) return showToast("Pilih file .panic terlebih dahulu.", true);
  try {
    const res = await api("/api/diagnostics/analyze-panic", "POST", { path });
    renderPanicAnalysis(res.data);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-diag-analyze-text")?.addEventListener("click", async () => {
  const text = document.getElementById("input-diag-panic-text").value.trim();
  if (!text) return showToast("Tempel log panic terlebih dahulu.", true);
  try {
    const res = await api("/api/diagnostics/analyze-panic", "POST", { text });
    renderPanicAnalysis(res.data);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-diag-export-utc")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/diagnostics/export-utc-reg", "POST", {});
    showToast(`Exported Windows UTC Time Sync -> ${res.data.reg_path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-diag-export-ptswak")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/diagnostics/export-ptswak", "POST", {});
    showToast(`Exported SSDT-PTSWAK -> ${res.data.dsl_path} (+ ${res.data.renames_plist})`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-diag-igpu-preview")?.addEventListener("click", async () => {
  try {
    const preset_id = document.getElementById("select-diag-igpu-preset").value;
    const res = await api("/api/diagnostics/igpu-framebuffer", "POST", { preset_id, export: false });
    document.getElementById("diag-igpu-notes").textContent = res.data.preset?.notes || "";
    document.getElementById("diag-igpu-preview").textContent = res.data.plist_xml || "";
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-diag-igpu-export")?.addEventListener("click", async () => {
  try {
    const preset_id = document.getElementById("select-diag-igpu-preset").value;
    const res = await api("/api/diagnostics/igpu-framebuffer", "POST", { preset_id, export: true });
    showToast(`Exported Intel iGPU Framebuffer -> ${res.data.plist_path}`);
  } catch (e) {
    showToast(e.message, true);
  }
});

document.getElementById("btn-ocat-daily-driver")?.addEventListener("click", async () => {
  try {
    const res = await api("/api/ocat/daily-driver", "POST", {});
    await loadOcatState();
    const ch = (res.data.changes || []).length ? res.data.changes.join(" • ") : "Sudah dalam mode Clean Boot!";
    showToast(`Clean Boot: ${ch} (Klik Save!)`);
  } catch (e) {
    showToast(e.message, true);
  }
});

let ocatThemesData = null;

async function loadOcatThemes() {
  const grid = document.getElementById("ocat-themes-grid");
  if (grid) grid.innerHTML = '<p class="muted small">Memuat galeri preview tema dari chris1111/My-Simple-OC-Themes...</p>';
  try {
    const res = await api("/api/ocat/themes");
    ocatThemesData = res.data || {};
    const badge = document.getElementById("ocat-theme-active-badge");
    if (badge) badge.textContent = `Active: ${ocatThemesData.current_variant || "Default"}`;
    renderOcatThemesGrid();
  } catch (e) {
    if (grid) grid.innerHTML = `<p class="muted small">Gagal memuat tema: ${escapeHtml(e.message)}</p>`;
  }
}

function renderOcatThemesGrid() {
  const grid = document.getElementById("ocat-themes-grid");
  if (!grid || !ocatThemesData) return;
  const q = (document.getElementById("input-ocat-theme-search")?.value || "").trim().toLowerCase();
  const onlyInstalled = Boolean(document.getElementById("chk-ocat-theme-installed-only")?.checked);
  const cards = (ocatThemesData.cards || []).filter((c) => {
    if (onlyInstalled && !c.installed) return false;
    if (q && !c.name.toLowerCase().includes(q) && !c.variant.toLowerCase().includes(q)) return false;
    return true;
  });
  if (!cards.length) {
    grid.innerHTML = '<p class="muted small">Tidak ada tema yang cocok. Klik "Download Theme Pack ke EFI" terlebih dahulu jika ingin melihat yang terpasang.</p>';
    return;
  }
  grid.innerHTML = cards
    .slice(0, 60)
    .map(
      (c) => `<div class="card" style="padding:10px;margin:0;display:flex;flex-direction:column;gap:6px;">
        <img src="${escapeHtml(c.preview_url)}" alt="${escapeHtml(c.name)}" loading="lazy" style="width:100%;height:128px;object-fit:cover;border-radius:6px;background:#111;" />
        <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;">
          <strong class="small" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(c.name)}</strong>
          <span class="badge ${c.installed ? "badge-success" : "badge-info"}" style="font-size:10px;">${c.installed ? "Installed" : "Online"}</span>
        </div>
        <button class="btn btn-sm btn-primary btn-ocat-apply-theme" data-variant="${escapeHtml(c.variant)}">Pasang &amp; Save</button>
      </div>`
    )
    .join("");

  grid.querySelectorAll(".btn-ocat-apply-theme").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const variant = btn.getAttribute("data-variant");
      try {
        const res = await api("/api/ocat/themes/apply", "POST", { picker_variant: variant, picker_attributes: 145, auto_save: true });
        await loadOcatState();
        await loadOcatThemes();
        showToast(`Tema "${res.data.picker_variant}" terpasang & tersimpan ke config.plist!`);
      } catch (e) {
        showToast(e.message, true);
      }
    });
  });
}

document.getElementById("btn-ocat-themes")?.addEventListener("click", () => loadOcatThemes());
document.getElementById("btn-ocat-theme-refresh")?.addEventListener("click", () => loadOcatThemes());
document.getElementById("input-ocat-theme-search")?.addEventListener("input", () => renderOcatThemesGrid());
document.getElementById("chk-ocat-theme-installed-only")?.addEventListener("change", () => renderOcatThemesGrid());
document.getElementById("btn-ocat-theme-download")?.addEventListener("click", async () => {
  try {
    showToast("Mengunduh paket tema chris1111/My-Simple-OC-Themes ke EFI/OC/Resources/Image...");
    const ins = await api("/api/ocat/themes/install", "POST", {});
    await loadOcatThemes();
    showToast(`Selesai! ${ins.data.extracted_files} file tema diekstrak ke EFI/OC/Resources/Image.`);
  } catch (e) {
    showToast(e.message, true);
  }
});

// Init
refreshState();
loadOcatState();
loadMacRecoveryState();
loadAppleAlcState();
loadHidpiState();
loadDiagnosticsState();
