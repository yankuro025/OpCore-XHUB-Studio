// OpCore XHUB Studio — CSP-safe UI Style Manager (10+1 Themes, 3 Chrome Layouts, Light/Dark, CSSStyleSheet Palettes, Presets & Cross-Device Sync)
(function () {
  "use strict";

  const STORAGE_PREFIX = "oxs_style_";
  const LEGACY_THEME_KEY = "oxs_ui_theme";
  const NAV_COLLAPSED_KEY = "oxs_nav_collapsed";
  const API_ENDPOINT = "/api/ui-style";

  const UI_STYLES = [
    { id: "", name: "Klasik (Bawaan)", preferredMode: null },
    { id: "glass", name: "Glassmorphism", preferredMode: "dark" },
    { id: "liquid-glass", name: "Liquid Glass", preferredMode: "dark" },
    { id: "aurora", name: "Aurora Gradient", preferredMode: "dark" },
    { id: "y2k-aero", name: "Y2K / Frutiger Aero", preferredMode: "light" },
    { id: "ios-hig", name: "iOS (Apple HIG)", preferredMode: "light" },
    { id: "cyberpunk", name: "Cyberpunk / HUD", preferredMode: "dark" },
    { id: "terminal", name: "Terminal / CLI", preferredMode: "dark" },
    { id: "spatial", name: "Spatial UI", preferredMode: "dark" },
    { id: "emerald-notch", name: "Emerald Notch", preferredMode: "light" },
    { id: "cyan-wave", name: "Cyan Wave", preferredMode: "dark" },
  ];

  const PALETTES = [
    { id: "blue", label: "Tema / Biru", light: null, dark: null },
    {
      id: "emerald", label: "Zamrud",
      light: { primary: "#059669", hover: "#047857", on: "#ffffff", focus: "#10b981", soft: "rgba(5, 150, 105, 0.16)" },
      dark: { primary: "#10b981", hover: "#34d399", on: "#052e1e", focus: "#34d399", soft: "rgba(16, 185, 129, 0.20)" },
    },
    {
      id: "indigo", label: "Indigo",
      light: { primary: "#4f46e5", hover: "#4338ca", on: "#ffffff", focus: "#6366f1", soft: "rgba(79, 70, 229, 0.16)" },
      dark: { primary: "#6366f1", hover: "#818cf8", on: "#ffffff", focus: "#818cf8", soft: "rgba(99, 102, 241, 0.22)" },
    },
    {
      id: "rose", label: "Mawar",
      light: { primary: "#e11d48", hover: "#be123c", on: "#ffffff", focus: "#f43f5e", soft: "rgba(225, 29, 72, 0.16)" },
      dark: { primary: "#f43f5e", hover: "#fb7185", on: "#ffffff", focus: "#fb7185", soft: "rgba(244, 63, 94, 0.22)" },
    },
    {
      id: "amber", label: "Amber",
      light: { primary: "#d97706", hover: "#b45309", on: "#ffffff", focus: "#f59e0b", soft: "rgba(217, 119, 6, 0.16)" },
      dark: { primary: "#f59e0b", hover: "#fbbf24", on: "#271502", focus: "#fbbf24", soft: "rgba(245, 158, 11, 0.20)" },
    },
    {
      id: "teal", label: "Teal",
      light: { primary: "#0d9488", hover: "#0f766e", on: "#ffffff", focus: "#14b8a6", soft: "rgba(13, 148, 136, 0.16)" },
      dark: { primary: "#14b8a6", hover: "#2dd4bf", on: "#042420", focus: "#2dd4bf", soft: "rgba(20, 184, 166, 0.20)" },
    },
    {
      id: "slate", label: "Slate",
      light: { primary: "#475569", hover: "#334155", on: "#ffffff", focus: "#64748b", soft: "rgba(71, 85, 105, 0.18)" },
      dark: { primary: "#94a3b8", hover: "#cbd5e1", on: "#0f172a", focus: "#cbd5e1", soft: "rgba(148, 163, 184, 0.22)" },
    },
    { id: "custom", label: "Kustom", light: null, dark: null },
  ];

  const VALID_MODES = new Set(["light", "dark", "system"]);
  const VALID_UISTYLES = new Set(UI_STYLES.map((s) => s.id));
  const VALID_CHROMES = new Set(["floating", "mediline", "classic"]);
  const VALID_BARS = new Set(["plain", "color"]);
  const VALID_PALETTES = new Set(PALETTES.map((p) => p.id));

  const DEFAULT_STYLE = {
    mode: "dark",
    palette: "blue",
    custom: { primary: "#3b82f6", bg: "", surface: "", text: "" },
    bars: "plain",
    sbfx: "",
    uistyle: "",
    chrome: "floating",
  };

  let presetsCache = [];
  let paletteSheet = null;

  function ensurePaletteSheet() {
    if (paletteSheet) return paletteSheet;
    if (typeof CSSStyleSheet !== "undefined" && "adoptedStyleSheets" in document) {
      paletteSheet = new CSSStyleSheet();
      document.adoptedStyleSheets = [...document.adoptedStyleSheets, paletteSheet];
    }
    return paletteSheet;
  }

  function readKey(k) {
    try {
      return localStorage.getItem(STORAGE_PREFIX + k) || "";
    } catch {
      return "";
    }
  }

  function writeKey(k, v) {
    try {
      localStorage.setItem(STORAGE_PREFIX + k, String(v ?? ""));
    } catch {
      /* ignore */
    }
  }

  function migrateLegacyThemeIfNeeded() {
    if (readKey("config")) return;
    try {
      const legacy = localStorage.getItem(LEGACY_THEME_KEY);
      if (!legacy || legacy === "default") return;
      const map = {
        glassmorphism: "glass",
        "liquid-glass": "liquid-glass",
        "aurora-gradient": "aurora",
        "y2k-frutiger-aero": "y2k-aero",
        "ios-hig": "ios-hig",
        cyberpunk: "cyberpunk",
        "terminal-ui": "terminal",
        "spatial-ui": "spatial",
        "emerald-notch": "emerald-notch",
        "cyan-wave": "cyan-wave",
      };
      const mapped = map[legacy] || "";
      const meta = UI_STYLES.find((s) => s.id === mapped);
      writeKey(
        "config",
        JSON.stringify({
          ...DEFAULT_STYLE,
          uistyle: mapped,
          mode: meta?.preferredMode || "dark",
        })
      );
    } catch {
      /* ignore */
    }
  }

  function cleanStyle(raw) {
    const d = raw && typeof raw === "object" ? raw : {};
    const c = d.custom && typeof d.custom === "object" ? d.custom : {};
    return {
      mode: VALID_MODES.has(d.mode) ? d.mode : DEFAULT_STYLE.mode,
      palette: VALID_PALETTES.has(d.palette) ? d.palette : "blue",
      custom: {
        primary: /^#[0-9a-fA-F]{6}$/.test(c.primary || "") ? c.primary.toLowerCase() : DEFAULT_STYLE.custom.primary,
        bg: /^#[0-9a-fA-F]{6}$/.test(c.bg || "") ? c.bg.toLowerCase() : "",
        surface: /^#[0-9a-fA-F]{6}$/.test(c.surface || "") ? c.surface.toLowerCase() : "",
        text: /^#[0-9a-fA-F]{6}$/.test(c.text || "") ? c.text.toLowerCase() : "",
      },
      bars: VALID_BARS.has(d.bars) ? d.bars : "plain",
      sbfx: typeof d.sbfx === "string" ? d.sbfx : "",
      uistyle: VALID_UISTYLES.has(d.uistyle) ? d.uistyle : "",
      chrome: VALID_CHROMES.has(d.chrome) ? d.chrome : "floating",
    };
  }

  function getStyleState() {
    migrateLegacyThemeIfNeeded();
    let saved = DEFAULT_STYLE;
    try {
      const parsed = JSON.parse(readKey("config") || "null");
      if (parsed) saved = cleanStyle(parsed);
    } catch {
      /* ignore */
    }
    const osDark = typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches;
    const dark = saved.mode === "dark" || (saved.mode === "system" && Boolean(osDark));
    const sync = readKey("sync") !== "0";
    return { ...saved, dark, sync };
  }

  function darkenHex(hex, factor = 0.85) {
    const n = parseInt(hex.slice(1), 16);
    const r = Math.max(0, Math.min(255, Math.round(((n >> 16) & 255) * factor)));
    const g = Math.max(0, Math.min(255, Math.round(((n >> 8) & 255) * factor)));
    const b = Math.max(0, Math.min(255, Math.round((n & 255) * factor)));
    return `#${((1 << 24) + (r << 16) + (g << 8) + b).toString(16).slice(1)}`;
  }

  function applyPaletteTokensSheet(st) {
    const sheet = ensurePaletteSheet();
    if (!sheet) return;
    if (st.palette === "blue") {
      // Leave theme's signature --primary untouched when palette is default ("blue")
      sheet.replaceSync("");
      return;
    }
    const modeKey = st.dark ? "dark" : "light";
    if (st.palette === "custom") {
      const p = st.custom.primary || "#3b82f6";
      const hover = darkenHex(p, 0.86);
      const decls = [
        `--primary:${p}`,
        `--primary-hover:${hover}`,
        `--focus:${p}`,
        `--primary-soft:color-mix(in srgb,${p} 18%,transparent)`,
        `--bar-bg:${p}`,
        `--bar-border:color-mix(in srgb,${p} 75%,#000)`,
      ];
      if (st.custom.bg) decls.push(`--bg:${st.custom.bg}`);
      if (st.custom.surface) decls.push(`--surface:${st.custom.surface}`);
      if (st.custom.text) decls.push(`--text:${st.custom.text}`);
      sheet.replaceSync(`:root[data-theme][data-palette="custom"]{${decls.join(";")}}`);
      return;
    }

    const palObj = PALETTES.find((p) => p.id === st.palette);
    const spec = palObj?.[modeKey];
    if (!spec) {
      sheet.replaceSync("");
      return;
    }
    const decls = [
      `--primary:${spec.primary}`,
      `--primary-hover:${spec.hover}`,
      `--on-primary:${spec.on}`,
      `--primary-soft:${spec.soft}`,
      `--focus:${spec.focus}`,
      `--bar-bg:${spec.primary}`,
      `--bar-border:color-mix(in srgb,${spec.primary} 75%,#000)`,
    ];
    // High specificity selector (:root[data-theme][data-palette="..."]) overrides per-theme defaults intentionally when user chooses a palette afterward
    sheet.replaceSync(`:root[data-theme="${modeKey}"][data-palette="${st.palette}"]{${decls.join(";")}}`);
  }

  function applyStyle(next) {
    if (next) {
      writeKey("config", JSON.stringify(cleanStyle(next)));
      if (typeof next.sync === "boolean") writeKey("sync", next.sync ? "1" : "0");
    }
    const st = getStyleState();
    const root = document.documentElement;
    root.dataset.theme = st.dark ? "dark" : "light";
    if (st.palette === "blue") delete root.dataset.palette;
    else root.dataset.palette = st.palette;
    if (st.bars === "color") root.dataset.bars = "color";
    else delete root.dataset.bars;
    if (st.sbfx) root.dataset.sbfx = st.sbfx;
    else delete root.dataset.sbfx;
    if (st.uistyle) root.dataset.uistyle = st.uistyle;
    else delete root.dataset.uistyle;
    if (st.chrome === "classic" || st.chrome === "mediline") root.dataset.chrome = st.chrome;
    else delete root.dataset.chrome;

    applyPaletteTokensSheet(st);
    syncControlsWithState(st);
    return st;
  }

  // Theme-first behavior: selecting a UI style resets palette to default ("blue") so its signature --primary takes effect,
  // and applies its preferredMode (user can still override Light/Dark or Palette afterward).
  function selectUiStyle(uistyleId) {
    const cur = getStyleState();
    const chosen = UI_STYLES.find((s) => s.id === uistyleId) || UI_STYLES[0];
    const next = { ...cur, uistyle: chosen.id, palette: "blue" };
    if (chosen.preferredMode) next.mode = chosen.preferredMode;
    return applyStyle(next);
  }

  function syncControlsWithState(st) {
    const meta = UI_STYLES.find((s) => s.id === st.uistyle) || UI_STYLES[0];
    const pill = document.getElementById("pill-uistyle");
    if (pill) pill.textContent = `Style: ${meta.name} (${st.dark ? "Dark" : "Light"})`;

    const quickMode = document.getElementById("btn-quick-mode");
    if (quickMode) quickMode.textContent = st.dark ? "☀ Terang" : "🌙 Gelap";

    const syncChk = document.getElementById("sm-sync-toggle");
    if (syncChk) syncChk.checked = Boolean(st.sync);

    document.querySelectorAll("#sm-seg-mode button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.modeOpt === st.mode));
    });
    document.querySelectorAll("#sm-seg-chrome button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.chromeOpt === st.chrome));
    });
    document.querySelectorAll("#sm-seg-bars button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.barStyle === st.bars));
    });
    document.querySelectorAll("#sm-uistyle-grid .uistyle-opt").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.uistyleOpt === st.uistyle));
    });
    document.querySelectorAll("#sm-palette-row .sm-pal-btn").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.pal === st.palette));
    });

    const customBox = document.getElementById("sm-custom-box");
    if (customBox) customBox.classList.toggle("hidden", st.palette !== "custom");

    const mapHex = {
      "sm-hex-primary": st.custom.primary || "#3b82f6",
      "sm-hex-bg": st.custom.bg || (st.dark ? "#0c0f14" : "#f4f7fb"),
      "sm-hex-surface": st.custom.surface || (st.dark ? "#171d27" : "#ffffff"),
      "sm-hex-text": st.custom.text || (st.dark ? "#e6edf5" : "#0f172a"),
    };
    Object.entries(mapHex).forEach(([id, val]) => {
      const el = document.getElementById(id);
      if (el && /^#[0-9a-fA-F]{6}$/.test(val)) el.value = val;
    });

    const jsonBox = document.getElementById("sm-json-box");
    if (jsonBox && document.activeElement !== jsonBox) {
      jsonBox.value = JSON.stringify(cleanStyle(st), null, 2);
    }
  }

  function renderPresetList() {
    const list = document.getElementById("sm-presets-list");
    if (!list) return;
    if (!presetsCache.length) {
      list.innerHTML = `<div class="small muted">Belum ada preset tersimpan.</div>`;
      return;
    }
    list.innerHTML = presetsCache
      .map((p, idx) => {
        const meta = UI_STYLES.find((s) => s.id === (p.style?.uistyle || "")) || UI_STYLES[0];
        const safeName = String(p.name || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
        return `
        <div class="sm-preset">
          <div class="sm-preset-info">
            <div class="sm-preset-name">${safeName}</div>
            <div class="sm-preset-meta">${meta.name} • ${p.style?.mode || "dark"} • ${p.style?.chrome || "floating"} • ${p.style?.palette || "blue"}</div>
          </div>
          <div class="sm-row">
            <button type="button" class="btn btn-sm btn-primary" data-apply-preset="${idx}">Pakai</button>
            <button type="button" class="btn btn-sm" data-del-preset="${idx}">Hapus</button>
          </div>
        </div>`;
      })
      .join("");

    list.querySelectorAll("[data-apply-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = presetsCache[Number(btn.dataset.applyPreset)];
        if (!p) return;
        const next = applyStyle({ ...cleanStyle(p.style), sync: getStyleState().sync });
        notifyToast(`Preset "${p.name}" diterapkan.`);
        if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
      });
    });

    list.querySelectorAll("[data-del-preset]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.dataset.delPreset);
        presetsCache = presetsCache.filter((_, i) => i !== idx);
        renderPresetList();
        try {
          await saveStyleToServer(getStyleState(), presetsCache);
          notifyToast("Preset dihapus dari server.");
        } catch (e) {
          notifyToast(e.message, true);
        }
      });
    });
  }

  function setSyncStatus(text) {
    const el = document.getElementById("sm-sync-status");
    if (el) el.textContent = text;
  }

  function notifyToast(msg, isErr = false) {
    if (typeof window.showToast === "function") {
      window.showToast(msg, isErr);
    }
  }

  async function syncStyleFromServer(force = false) {
    try {
      const res = await fetch(API_ENDPOINT, { cache: "no-store" });
      if (!res.ok) return null;
      const data = await res.json();
      presetsCache = Array.isArray(data?.presets) ? data.presets : [];
      renderPresetList();
      const cur = getStyleState();
      if (data?.active && (force || (cur.sync && data.updated_at))) {
        applyStyle({ ...cleanStyle(data.active), sync: force ? true : cur.sync });
        setSyncStatus(data.updated_at ? `Tersinkron (${data.updated_at})` : "Terhubung");
      } else if (data?.updated_at) {
        setSyncStatus(`Server: ${data.updated_at} (mode lokal aktif)`);
      }
      return data;
    } catch {
      setSyncStatus("Offline / Lokal");
      return null;
    }
  }

  async function saveStyleToServer(active = getStyleState(), presets = presetsCache) {
    const res = await fetch(API_ENDPOINT, {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ active: cleanStyle(active), presets }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const out = await res.json();
    presetsCache = Array.isArray(out?.presets) ? out.presets : presets;
    renderPresetList();
    setSyncStatus(out?.updated_at ? `Tersimpan (${out.updated_at})` : "Tersimpan");
    return out;
  }

  function buildUiStyleModalContents() {
    const grid = document.getElementById("sm-uistyle-grid");
    if (grid) {
      grid.innerHTML = UI_STYLES.map(
        (s) => `
        <button type="button" class="uistyle-opt" data-uistyle-opt="${s.id}" aria-pressed="false">
          <span class="uistyle-prev" data-uistyle="${s.id}"></span>
          <span class="uistyle-lbl">${s.name}</span>
        </button>`
      ).join("");

      grid.querySelectorAll(".uistyle-opt").forEach((btn) => {
        btn.addEventListener("click", () => {
          const st = selectUiStyle(btn.dataset.uistyleOpt || "");
          if (st.sync) saveStyleToServer(st, presetsCache).catch(() => {});
        });
      });
    }

    const palRow = document.getElementById("sm-palette-row");
    if (palRow) {
      palRow.innerHTML = PALETTES.map(
        (p) => `
        <button type="button" class="btn btn-sm sm-pal-btn" data-pal="${p.id}" aria-pressed="false">
          <span class="sm-swatch sm-swatch-${p.id}"></span>${p.label}
        </button>`
      ).join("");

      palRow.querySelectorAll(".sm-pal-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const cur = getStyleState();
          const next = applyStyle({ ...cur, palette: btn.dataset.pal || "blue" });
          if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
        });
      });
    }
  }

  function initEvents() {
    const shell = document.getElementById("app-shell");
    const toggleBtn = document.getElementById("btn-toggle-sidebar");
    const collapsed = localStorage.getItem(NAV_COLLAPSED_KEY) === "1";
    if (shell && collapsed) shell.classList.add("nav-collapsed");

    toggleBtn?.addEventListener("click", () => {
      if (!shell) return;
      const isCollapsed = shell.classList.toggle("nav-collapsed");
      try {
        localStorage.setItem(NAV_COLLAPSED_KEY, isCollapsed ? "1" : "0");
      } catch {
        /* ignore */
      }
    });

    document.getElementById("btn-quick-mode")?.addEventListener("click", () => {
      const cur = getStyleState();
      const next = applyStyle({ ...cur, mode: cur.dark ? "light" : "dark" });
      if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
    });

    const dlg = document.getElementById("dlg-style-manager");
    const openDlg = () => {
      syncControlsWithState(getStyleState());
      renderPresetList();
      if (dlg && typeof dlg.showModal === "function") dlg.showModal();
    };
    document.getElementById("btn-open-style-manager")?.addEventListener("click", openDlg);
    document.getElementById("btn-sidebar-style-manager")?.addEventListener("click", openDlg);
    document.getElementById("sm-btn-close")?.addEventListener("click", () => dlg?.close());
    dlg?.addEventListener("click", (ev) => {
      if (ev.target === dlg) dlg.close();
    });

    document.querySelectorAll("#sm-seg-mode button").forEach((b) => {
      b.addEventListener("click", () => {
        const cur = getStyleState();
        const next = applyStyle({ ...cur, mode: b.dataset.modeOpt || "dark" });
        if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
      });
    });

    document.querySelectorAll("#sm-seg-chrome button").forEach((b) => {
      b.addEventListener("click", () => {
        const cur = getStyleState();
        const next = applyStyle({ ...cur, chrome: b.dataset.chromeOpt || "floating" });
        if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
      });
    });

    document.querySelectorAll("#sm-seg-bars button").forEach((b) => {
      b.addEventListener("click", () => {
        const cur = getStyleState();
        const next = applyStyle({ ...cur, bars: b.dataset.barStyle || "plain" });
        if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
      });
    });

    document.getElementById("sm-sync-toggle")?.addEventListener("change", (ev) => {
      const cur = getStyleState();
      applyStyle({ ...cur, sync: ev.target.checked });
    });

    document.getElementById("sm-btn-push")?.addEventListener("click", async () => {
      try {
        await saveStyleToServer(getStyleState(), presetsCache);
        notifyToast("Style berhasil diterapkan ke server (lintas perangkat).");
      } catch (e) {
        notifyToast(e.message, true);
      }
    });

    document.getElementById("sm-btn-pull")?.addEventListener("click", async () => {
      const data = await syncStyleFromServer(true);
      if (data) notifyToast("Style berhasil diambil dari server.");
      else notifyToast("Gagal mengambil style dari server.", true);
    });

    const onCustomHexChange = () => {
      const cur = getStyleState();
      applyStyle({
        ...cur,
        palette: "custom",
        custom: {
          primary: document.getElementById("sm-hex-primary")?.value || "#3b82f6",
          bg: document.getElementById("sm-hex-bg")?.value || "",
          surface: document.getElementById("sm-hex-surface")?.value || "",
          text: document.getElementById("sm-hex-text")?.value || "",
        },
      });
    };
    ["sm-hex-primary", "sm-hex-bg", "sm-hex-surface", "sm-hex-text"].forEach((id) => {
      document.getElementById(id)?.addEventListener("input", onCustomHexChange);
    });

    document.getElementById("sm-btn-save-preset")?.addEventListener("click", async () => {
      const inp = document.getElementById("sm-preset-name");
      const name = (inp?.value || "").trim();
      if (!name) return notifyToast("Masukkan nama preset terlebih dahulu.", true);
      const cur = cleanStyle(getStyleState());
      const entry = { id: `preset-${Date.now()}`, name, style: cur };
      presetsCache = [entry, ...presetsCache.filter((p) => p.name !== name)].slice(0, 20);
      if (inp) inp.value = "";
      renderPresetList();
      try {
        await saveStyleToServer(cur, presetsCache);
        notifyToast(`Preset "${name}" tersimpan.`);
      } catch (e) {
        notifyToast(e.message, true);
      }
    });

    document.getElementById("sm-btn-copy-json")?.addEventListener("click", async () => {
      const jsonStr = JSON.stringify(cleanStyle(getStyleState()), null, 2);
      const box = document.getElementById("sm-json-box");
      if (box) box.value = jsonStr;
      try {
        await navigator.clipboard.writeText(jsonStr);
        notifyToast("JSON style disalin ke clipboard.");
      } catch {
        box?.select();
        notifyToast("JSON siap disalin dari kotak teks.");
      }
    });

    document.getElementById("sm-btn-import-json")?.addEventListener("click", async () => {
      const raw = document.getElementById("sm-json-box")?.value || "";
      try {
        const parsed = JSON.parse(raw);
        const cur = getStyleState();
        const next = applyStyle({ ...cleanStyle(parsed), sync: cur.sync });
        notifyToast("Konfigurasi JSON berhasil diimpor.");
        if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
      } catch (e) {
        notifyToast(`JSON tidak valid: ${e.message}`, true);
      }
    });

    window.matchMedia?.("(prefers-color-scheme: dark)")?.addEventListener("change", () => {
      const st = getStyleState();
      if (st.mode === "system") applyStyle();
    });
  }

  buildUiStyleModalContents();
  applyStyle();
  initEvents();
  syncStyleFromServer(false);
})();
