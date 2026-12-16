// OpCore XHUB Studio — CSP-safe UI Style Manager (12+1 Themes, 4 Chrome Layouts, 6+1 Mobile Nav,
// Light/Dark, adoptedStyleSheets Palettes, Scrollbar Position, Typography/Motion, Presets & Sync)
(function () {
  "use strict";

  const STORAGE_PREFIX = "oxs_style_";
  const LEGACY_THEME_KEY = "oxs_ui_theme";
  const NAV_COLLAPSED_KEY = "oxs_nav_collapsed";
  const PIN_STORAGE_PREFIX = "oxs_mobnav_pins_v1_";
  const API_ENDPOINT = "/api/ui-style";
  const PIN_API_ENDPOINT = "/api/auth/mobnav";

  const UI_STYLES = [
    { id: "", name: "Klasik (Bawaan)", preferredMode: null },
    { id: "glass", name: "Glassmorphism", preferredMode: "dark", lightPrimary: "#6366f1", darkPrimary: "#818cf8" },
    { id: "liquid-glass", name: "Liquid Glass", preferredMode: "dark", lightPrimary: "#7a5af8", darkPrimary: "#b197fc" },
    { id: "aurora", name: "Aurora Gradient", preferredMode: "dark", lightPrimary: "#7c3aed", darkPrimary: "#a78bfa" },
    { id: "y2k-aero", name: "Y2K / Frutiger Aero", preferredMode: "light", lightPrimary: "#0b88c9", darkPrimary: "#4fd2ff" },
    { id: "ios-hig", name: "iOS (Apple HIG)", preferredMode: "light", lightPrimary: "#007aff", darkPrimary: "#0a84ff" },
    { id: "cyberpunk", name: "Cyberpunk / HUD", preferredMode: "dark", lightPrimary: "#008ca8", darkPrimary: "#00e5ff" },
    { id: "terminal", name: "Terminal / CLI", preferredMode: "dark", lightPrimary: "#147a4f", darkPrimary: "#3ecf8e" },
    { id: "spatial", name: "Spatial UI", preferredMode: "dark", lightPrimary: "#3b82f6", darkPrimary: "#78a6ff" },
    { id: "emerald-notch", name: "Emerald Notch", preferredMode: "light", lightPrimary: "#0f7a5a", darkPrimary: "#34d399" },
    { id: "cyan-wave", name: "Cyan Wave", preferredMode: "dark", lightPrimary: "#0ea5d9", darkPrimary: "#6beeff" },
    { id: "brass-pine", name: "Brass & Pine", preferredMode: "light", lightPrimary: "#c68d2c", darkPrimary: "#dfa43a" },
    { id: "burgundy-v11", name: "Burgundy V11", preferredMode: "light", preferredChrome: "v11", lightPrimary: "#a63e5b", darkPrimary: "#e06b88" },
  ];

  const PALETTES = [
    { id: "blue", name: "Tema / Biru", lightPrimary: "#1f62b8", darkPrimary: "#3b82f6", lightBg: "#f1f5fb", darkBg: "#0c0f14" },
    { id: "emerald", name: "Zamrud", lightPrimary: "#0f5c4d", darkPrimary: "#3fb79b", lightBg: "#f4f6f5", darkBg: "#0f1513" },
    { id: "indigo", name: "Indigo", lightPrimary: "#4f46e5", darkPrimary: "#818cf8", lightBg: "#f4f5fc", darkBg: "#0f111f" },
    { id: "rose", name: "Rubi", lightPrimary: "#be123c", darkPrimary: "#fb7185", lightBg: "#fcf4f5", darkBg: "#1c0f13" },
    { id: "amber", name: "Amber", lightPrimary: "#c2410c", darkPrimary: "#fb923c", lightBg: "#fcf7f2", darkBg: "#1a120d" },
    { id: "teal", name: "Toska", lightPrimary: "#0e7490", darkPrimary: "#22d3ee", lightBg: "#f1f8fa", darkBg: "#0c171b" },
    { id: "slate", name: "Grafit", lightPrimary: "#334155", darkPrimary: "#94a3b8", lightBg: "#f4f6f8", darkBg: "#0f1318" },
    { id: "custom", name: "Kustom" },
  ];

  const MOBNAV_STYLES = [
    { id: "liquid-glass", name: "01 · Liquid Glass" },
    { id: "glow-line", name: "02 · Glow Line" },
    { id: "expand-pill", name: "03 · Expand Pill" },
    { id: "notch-dock", name: "04 · Notch Dock" },
    { id: "bounce-dot", name: "05 · Bounce Dot" },
    { id: "magnifier", name: "06 · Magnifier" },
    { id: "classic", name: "Klasik (Rata)" },
  ];

  const VALID_MODES = new Set(["light", "dark", "system"]);
  const VALID_UISTYLES = new Set(UI_STYLES.map((s) => s.id));
  const VALID_PALETTES = new Set(PALETTES.map((p) => p.id));
  const VALID_CHROMES = new Set(["floating", "mediline", "v11", "classic"]);
  const VALID_MOBNAVS = new Set(MOBNAV_STYLES.map((m) => m.id));
  const VALID_BARS = new Set(["plain", "color"]);
  const VALID_SBFX = new Set(["", "wave", "wave-move", "gradient", "dots", "diagonal", "arc"]);
  const VALID_SCROLLBARS = new Set(["hidden", "left", "right"]);
  const VALID_TEXT_SIZES = new Set(["s", "m", "l", "xl"]);
  const VALID_CORNERS = new Set(["sharp", "medium", "round", "pill"]);
  const VALID_DENSITIES = new Set(["compact", "normal", "spacious"]);
  const VALID_HFONTS = new Set(["system", "rounded", "serif", "mono"]);
  const VALID_MOTIONS = new Set(["smooth", "subtle", "off"]);

  const DEFAULT_STYLE = {
    mode: "dark",
    palette: "blue",
    custom: { primary: "#3b82f6", bg: "", surface: "", text: "" },
    bars: "plain",
    sbfx: "",
    uistyle: "",
    chrome: "floating",
    mobnav: "liquid-glass",
    mobnavRadius: 999,
    scrollbar: "hidden",
    textSize: "m",
    corners: "medium",
    density: "normal",
    headingFont: "system",
    motion: "smooth",
  };

  const DEFAULT_PIN_IDS = ["hardware", "acpi", "kexts", "xhub", "build"];

  let presetsCache = [];
  let serverPinsCache = null;
  let tokenSheet = null;

  function cleanMobnavRadius(raw) {
    if (raw === "" || raw === null || raw === undefined) return 999;
    const n = Number(raw);
    return Number.isFinite(n) ? Math.min(999, Math.max(0, Math.round(n))) : 999;
  }

  // ---------------------------------------------------------------- pure color & contrast helpers
  function normalizeHex(raw) {
    const s = String(raw ?? "").trim().replace(/^#/, "");
    if (/^[0-9a-fA-F]{3}$/.test(s)) return "#" + s.split("").map((c) => c + c).join("").toLowerCase();
    if (/^[0-9a-fA-F]{6}$/.test(s)) return "#" + s.toLowerCase();
    return null;
  }

  function hexToRgb(hex) {
    const h = normalizeHex(hex) || "#000000";
    return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
  }

  function rgbToHex(r, g, b) {
    const c = (n) => Math.min(255, Math.max(0, Math.round(n))).toString(16).padStart(2, "0");
    return `#${c(r)}${c(g)}${c(b)}`;
  }

  function rgbToHsl(r, g, b) {
    const rn = r / 255;
    const gn = g / 255;
    const bn = b / 255;
    const max = Math.max(rn, gn, bn);
    const min = Math.min(rn, gn, bn);
    const d = max - min;
    let h = 0;
    let s = 0;
    const l = (max + min) / 2;
    if (d !== 0) {
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      if (max === rn) h = (gn - bn) / d + (gn < bn ? 6 : 0);
      else if (max === gn) h = (bn - rn) / d + 2;
      else h = (rn - gn) / d + 4;
      h *= 60;
    }
    return [h, s * 100, l * 100];
  }

  function hslToHex(h, s, l) {
    const sn = Math.min(100, Math.max(0, s)) / 100;
    const ln = Math.min(100, Math.max(0, l)) / 100;
    const a = sn * Math.min(ln, 1 - ln);
    const f = (n) => {
      const k = (n + (((h % 360) + 360) % 360) / 30) % 12;
      const col = ln - a * Math.max(Math.min(k - 3, 9 - k, 1), -1);
      return Math.round(255 * col);
    };
    return rgbToHex(f(0), f(8), f(4));
  }

  function mixHex(a, b, w) {
    const [r1, g1, b1] = hexToRgb(a);
    const [r2, g2, b2] = hexToRgb(b);
    return rgbToHex(r1 * w + r2 * (1 - w), g1 * w + g2 * (1 - w), b1 * w + b2 * (1 - w));
  }

  function relLum(hex) {
    const lin = (v) => {
      const c = v / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    };
    const [r, g, b] = hexToRgb(hex);
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
  }

  function contrastRatio(a, b) {
    const la = relLum(a);
    const lb = relLum(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }

  function contrastOn(hex) {
    const L = relLum(hex);
    const cw = 1.05 / (L + 0.05);
    const cd = (L + 0.05) / (relLum("#0a1018") + 0.05);
    return cw >= cd ? "#ffffff" : "#0a1018";
  }

  function buildCustomTokens(custom, dark) {
    const primary = normalizeHex(custom?.primary) || DEFAULT_STYLE.custom.primary;
    const bg = normalizeHex(custom?.bg) || "";
    const surface = normalizeHex(custom?.surface) || "";
    const text = normalizeHex(custom?.text) || "";
    const [h, s, l] = rgbToHsl(...hexToRgb(primary));

    if (dark) {
      const pEff = l < 52 ? hslToHex(h, Math.min(s, 85), 64) : primary;
      const bgEff = bg || hslToHex(h, Math.min(s, 28), 9);
      const surfaceEff = surface || hslToHex(h, Math.min(s, 26), 13);
      const textEff = text || hslToHex(h, Math.min(s, 22), 93);
      return {
        "--bg": bgEff,
        "--surface": surfaceEff,
        "--surface-2": mixHex(surfaceEff, "#ffffff", 0.92),
        "--border": mixHex(surfaceEff, "#ffffff", 0.80),
        "--text": textEff,
        "--muted": mixHex(textEff, surfaceEff, 0.65),
        "--primary": pEff,
        "--primary-hover": mixHex(pEff, "#ffffff", 0.82),
        "--on-primary": contrastOn(pEff),
        "--primary-soft": mixHex(pEff, surfaceEff, 0.24),
        "--focus": mixHex(pEff, "#ffffff", 0.75),
        "--shadow": "0 1px 2px rgba(0, 0, 0, .4)",
      };
    }
    const pEff = primary;
    const bgEff = bg || hslToHex(h, Math.min(s, 45), 96);
    const surfaceEff = surface || "#ffffff";
    const textEff = text || hslToHex(h, Math.min(s, 28), 14);
    return {
      "--bg": bgEff,
      "--surface": surfaceEff,
      "--surface-2": surface ? mixHex(surfaceEff, hslToHex(h, Math.min(s, 35), 85), 0.7) : hslToHex(h, Math.min(s, 42), 93),
      "--border": mixHex(surfaceEff, hslToHex(h, Math.min(s, 25), 55), 0.74),
      "--text": textEff,
      "--muted": mixHex(textEff, surfaceEff, 0.65),
      "--primary": pEff,
      "--primary-hover": mixHex(pEff, "#000000", 0.82),
      "--on-primary": contrastOn(pEff),
      "--primary-soft": mixHex(pEff, surfaceEff, 0.14),
      "--focus": mixHex(pEff, "#ffffff", 0.88),
      "--shadow": "0 1px 2px rgba(20, 40, 70, .08), 0 4px 12px rgba(20, 40, 70, .06)",
    };
  }

  function deriveBarTokens(primaryHex) {
    const fg = contrastOn(primaryHex);
    let bg = primaryHex;
    let guard = 0;
    while (contrastRatio(bg, fg) < 4.6 && guard++ < 60) {
      bg = mixHex(bg, fg === "#ffffff" ? "#000000" : "#ffffff", 0.93);
    }
    const [r, g, b] = hexToRgb(fg);
    return {
      "--bar-bg": bg,
      "--bar-fg": fg,
      "--bar-border": mixHex(bg, fg === "#ffffff" ? "#000000" : "#ffffff", 0.78),
      "--bar-hover": `rgba(${r}, ${g}, ${b}, 0.12)`,
      "--bar-active": `rgba(${r}, ${g}, ${b}, 0.18)`,
      "--bar-fx": fg === "#ffffff" ? "rgba(0, 0, 0, .15)" : "rgba(255, 255, 255, .28)",
    };
  }

  // ---------------------------------------------------------------- localStorage & schema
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
        "brass-pine": "brass-pine",
        "burgundy-v11": "burgundy-v11",
      };
      const mapped = map[legacy] || "";
      const meta = UI_STYLES.find((s) => s.id === mapped);
      writeKey(
        "config",
        JSON.stringify({
          ...DEFAULT_STYLE,
          uistyle: mapped,
          mode: meta?.preferredMode || "dark",
          chrome: meta?.preferredChrome || "floating",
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
        primary: normalizeHex(c.primary) || DEFAULT_STYLE.custom.primary,
        bg: normalizeHex(c.bg) || "",
        surface: normalizeHex(c.surface) || "",
        text: normalizeHex(c.text) || "",
      },
      bars: VALID_BARS.has(d.bars) ? d.bars : "plain",
      sbfx: VALID_SBFX.has(d.sbfx) ? d.sbfx : "",
      uistyle: VALID_UISTYLES.has(d.uistyle) ? d.uistyle : "",
      chrome: VALID_CHROMES.has(d.chrome) ? d.chrome : "floating",
      mobnav: VALID_MOBNAVS.has(d.mobnav) ? d.mobnav : "liquid-glass",
      mobnavRadius: cleanMobnavRadius(d.mobnavRadius),
      scrollbar: VALID_SCROLLBARS.has(d.scrollbar) ? d.scrollbar : "hidden",
      textSize: VALID_TEXT_SIZES.has(d.textSize) ? d.textSize : "m",
      corners: VALID_CORNERS.has(d.corners) ? d.corners : "medium",
      density: VALID_DENSITIES.has(d.density) ? d.density : "normal",
      headingFont: VALID_HFONTS.has(d.headingFont) ? d.headingFont : "system",
      motion: VALID_MOTIONS.has(d.motion) ? d.motion : "smooth",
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

  function ensureTokenSheet() {
    if (tokenSheet) return tokenSheet;
    if (typeof CSSStyleSheet !== "undefined" && "adoptedStyleSheets" in document) {
      tokenSheet = new CSSStyleSheet();
      document.adoptedStyleSheets = [...document.adoptedStyleSheets, tokenSheet];
    }
    return tokenSheet;
  }

  function applyTokensSheet(st) {
    const customTokens = buildCustomTokens(st.custom, st.dark);
    const preset = PALETTES.find((p) => p.id === st.palette) || PALETTES[0];
    const styleDef = UI_STYLES.find((s) => s.id === st.uistyle);
    const effPrimary =
      st.palette === "custom"
        ? customTokens["--primary"]
        : st.palette === "blue" && styleDef && styleDef.lightPrimary
        ? st.dark
          ? styleDef.darkPrimary
          : styleDef.lightPrimary
        : st.dark
        ? preset.darkPrimary
        : preset.lightPrimary;

    const barToks = deriveBarTokens(effPrimary);
    const barVars = Object.entries(barToks)
      .map(([k, v]) => `${k}: ${v};`)
      .join(" ");
    const baseCss = `:root { --custom-p: ${customTokens["--primary"]}; --custom-s: ${customTokens["--surface"]}; --custom-b: ${customTokens["--bg"]}; --mobnav-radius: ${cleanMobnavRadius(st.mobnavRadius)}px; ${barVars} }`;

    let customCss = "";
    if (st.palette === "custom") {
      const vars = Object.entries(customTokens)
        .map(([k, v]) => `${k}: ${v};`)
        .join(" ");
      customCss = `\n:root[data-theme][data-palette="custom"] { color-scheme: ${st.dark ? "dark" : "light"}; ${vars} }`;
    } else if (st.palette !== "blue") {
      const palHover = mixHex(effPrimary, st.dark ? "#ffffff" : "#000000", 0.84);
      const palOn = contrastOn(effPrimary);
      const baseBg = st.dark ? preset.darkBg : preset.lightBg;
      const palSoft = mixHex(effPrimary, st.dark ? baseBg : "#ffffff", st.dark ? 0.24 : 0.14);
      const palSurf = st.dark ? mixHex(baseBg, "#ffffff", 0.93) : "#ffffff";
      const palSurf2 = st.dark ? mixHex(baseBg, "#ffffff", 0.88) : mixHex(effPrimary, "#ffffff", 0.08);
      const palBorder = st.dark ? mixHex(effPrimary, baseBg, 0.28) : mixHex(effPrimary, "#ffffff", 0.24);
      const surfVars =
        st.uistyle && ["glass", "liquid-glass", "aurora", "spatial"].includes(st.uistyle)
          ? `--border: ${palBorder};`
          : `--surface: ${palSurf}; --surface-2: ${palSurf2}; --border: ${palBorder};`;
      customCss = `\n:root[data-theme][data-palette="${st.palette}"] { --primary: ${effPrimary}; --primary-hover: ${palHover}; --on-primary: ${palOn}; --primary-soft: ${palSoft}; --focus: ${effPrimary}; ${surfVars} }`;
    }

    const sheet = ensureTokenSheet();
    if (sheet) {
      sheet.replaceSync(baseCss + customCss);
    }

    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", effPrimary);
  }

  function applyStyle(next) {
    if (next) {
      writeKey("config", JSON.stringify(cleanStyle(next)));
      if (typeof next.sync === "boolean") writeKey("sync", next.sync ? "1" : "0");
    }
    const st = getStyleState();
    const root = document.documentElement;
    root.dataset.theme = st.dark ? "dark" : "light";
    root.classList.toggle("dark", st.dark);
    if (st.palette === "blue") delete root.dataset.palette;
    else root.dataset.palette = st.palette;
    if (st.bars === "color") root.dataset.bars = "color";
    else delete root.dataset.bars;
    if (st.sbfx) root.dataset.sbfx = st.sbfx;
    else delete root.dataset.sbfx;
    if (st.uistyle) root.dataset.uistyle = st.uistyle;
    else delete root.dataset.uistyle;
    if (st.chrome === "classic" || st.chrome === "mediline" || st.chrome === "v11") root.dataset.chrome = st.chrome;
    else delete root.dataset.chrome;
    if (st.mobnav && st.mobnav !== "liquid-glass") root.dataset.mobnav = st.mobnav;
    else delete root.dataset.mobnav;
    if (st.scrollbar === "left" || st.scrollbar === "right") root.dataset.scrollbar = st.scrollbar;
    else delete root.dataset.scrollbar;
    if (st.textSize && st.textSize !== "m") root.dataset.textSize = st.textSize;
    else delete root.dataset.textSize;
    if (st.corners && st.corners !== "medium") root.dataset.corners = st.corners;
    else delete root.dataset.corners;
    if (st.density && st.density !== "normal") root.dataset.uiDensity = st.density;
    else delete root.dataset.uiDensity;
    if (st.headingFont && st.headingFont !== "system") root.dataset.headingFont = st.headingFont;
    else delete root.dataset.headingFont;
    if (st.motion && st.motion !== "smooth") root.dataset.motion = st.motion;
    else delete root.dataset.motion;

    applyTokensSheet(st);
    syncControlsWithState(st);
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("uistyle:mobnav-changed"));
    }
    return st;
  }

  function selectUiStylePatch(cur, uistyleId) {
    const prev = UI_STYLES.find((s) => s.id === cur?.uistyle);
    const chosen = UI_STYLES.find((s) => s.id === uistyleId) || UI_STYLES[0];
    const patch = { uistyle: chosen.id, palette: "blue" };
    if (chosen.preferredMode) patch.mode = chosen.preferredMode;
    if (chosen.preferredChrome) {
      patch.chrome = chosen.preferredChrome;
    } else if (prev && prev.preferredChrome && cur?.chrome === prev.preferredChrome) {
      patch.chrome = "floating";
    }
    return patch;
  }

  function selectUiStyle(uistyleId) {
    const cur = getStyleState();
    return applyStyle({ ...cur, ...selectUiStylePatch(cur, uistyleId) });
  }

  // ---------------------------------------------------------------- dynamic mobile bottom nav
  function collectStudioNavItems() {
    const out = [];
    document.querySelectorAll(".sidebar .nav-item[data-tab]").forEach((btn) => {
      const id = btn.dataset.tab;
      if (!id) return;
      const badge = btn.querySelector(".nav-badge")?.textContent?.trim() || "•";
      const label = btn.querySelector(".nav-label")?.textContent?.trim() || id;
      out.push({ id, badge, label });
    });
    return out;
  }

  function getActiveStudioTab() {
    const cur = document.querySelector(".sidebar .nav-item[aria-current='page']") || document.querySelector(".sidebar .nav-item.active");
    return cur?.dataset?.tab || "hardware";
  }

  function computeBottomCapacity(items, navEl) {
    if (!Array.isArray(items) || !items.length) return 0;
    const vw = typeof window !== "undefined" ? window.innerWidth : 390;
    const w = navEl && navEl.clientWidth > 120 ? navEl.clientWidth : Math.max(300, vw - 24);
    const mode = document.documentElement?.dataset?.mobnav || "liquid-glass";
    const iconOnly = mode === "glow-line" || mode === "notch-dock" || mode === "bounce-dot";
    const slotW = iconOnly ? 66 : mode === "expand-pill" ? 64 : 80;
    const reserveW = mode === "expand-pill" ? 68 : 0;
    const minSlots = Math.min(5, items.length);
    const totalSlots = Math.max(minSlots, Math.floor((w - 16 - reserveW) / slotW));
    if (items.length <= totalSlots) return items.length;
    return Math.max(Math.min(4, items.length), totalSlots - 1);
  }

  function normalizeBottomIds(rawIds, items, defaultIds = DEFAULT_PIN_IDS) {
    const valid = new Set(items.map((i) => i.id));
    const out = [];
    const seen = new Set();
    const pushValid = (list) => {
      for (const id of Array.isArray(list) ? list : []) {
        if (valid.has(id) && !seen.has(id)) {
          seen.add(id);
          out.push(id);
        }
      }
    };
    pushValid(rawIds);
    if (!out.length) pushValid(defaultIds);
    if (!out.length && items.length) out.push(items[0].id);
    return out;
  }

  function readLocalPins() {
    try {
      const raw = JSON.parse(localStorage.getItem(PIN_STORAGE_PREFIX + "default") || "null");
      return Array.isArray(raw) ? raw : null;
    } catch {
      return null;
    }
  }

  function writeLocalPins(pins) {
    try {
      if (Array.isArray(pins) && pins.length) {
        localStorage.setItem(PIN_STORAGE_PREFIX + "default", JSON.stringify(pins));
      } else {
        localStorage.removeItem(PIN_STORAGE_PREFIX + "default");
      }
    } catch {
      /* ignore */
    }
  }

  function resolveSavedPins(items) {
    if (Array.isArray(serverPinsCache) && serverPinsCache.length) {
      const norm = normalizeBottomIds(serverPinsCache, items);
      writeLocalPins(norm);
      return norm;
    }
    const local = readLocalPins();
    if (local && local.length) return normalizeBottomIds(local, items);
    return normalizeBottomIds(DEFAULT_PIN_IDS, items);
  }

  function expandPriorityOrder(savedPins, items) {
    const rest = items.filter((i) => !savedPins.includes(i.id)).map((i) => i.id);
    return [...savedPins, ...rest];
  }

  function updateBottomNavActive(navEl, bottomIds, activePage) {
    if (!navEl) return;
    navEl.querySelectorAll("[data-mob-tab]").forEach((btn) => {
      const t = btn.dataset.mobTab;
      const active = t === activePage || (t === "more" && !bottomIds.includes(activePage));
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
  }

  function activateTab(tabId) {
    const sidebarBtn = document.querySelector(`.sidebar .nav-item[data-tab="${tabId}"]`);
    if (sidebarBtn) sidebarBtn.click();
  }

  function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function renderMobileBottomNav() {
    const navEl = document.getElementById("mobile-bottom-nav");
    if (!navEl) return;
    const items = collectStudioNavItems();
    if (!items.length) return;
    const saved = resolveSavedPins(items);
    const ordered = expandPriorityOrder(saved, items);
    const cap = computeBottomCapacity(items, navEl);
    const hasOverflow = items.length > cap;
    const visibleIds = ordered.slice(0, cap);
    const byId = new Map(items.map((i) => [i.id, i]));
    const activeTab = getActiveStudioTab();

    const htmlParts = visibleIds.map((id) => {
      const item = byId.get(id);
      if (!item) return "";
      const shortLabel = item.label.replace(/\s+Studio$|\s+Mapper$|\s+SSDT$/i, "").split("&")[0].trim();
      return `<button type="button" data-mob-tab="${escapeHtml(item.id)}" title="${escapeHtml(item.label)}"><span class="mobnav-ico">${escapeHtml(item.badge)}</span><span class="mobnav-txt">${escapeHtml(shortLabel)}</span></button>`;
    });

    if (hasOverflow) {
      htmlParts.push(`<button type="button" data-mob-tab="more" title="Menu Lainnya"><span class="mobnav-ico">⋯</span><span class="mobnav-txt">Lainnya</span></button>`);
    }

    navEl.innerHTML = htmlParts.join("");
    updateBottomNavActive(navEl, visibleIds, activeTab);

    navEl.querySelectorAll("[data-mob-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.mobTab;
        if (target === "more") {
          openMobileMoreDialog(visibleIds);
        } else {
          activateTab(target);
        }
      });
    });
  }

  function openMobileMoreDialog(visibleIds) {
    const dlg = document.getElementById("dlg-mobnav-more");
    const grid = document.getElementById("mobnav-more-grid");
    if (!dlg || !grid) return;
    const items = collectStudioNavItems();
    const activeTab = getActiveStudioTab();
    grid.innerHTML = items
      .map((item) => {
        const pinned = visibleIds.includes(item.id) ? "" : " •";
        const cls = item.id === activeTab ? "btn btn-primary" : "btn";
        return `<button type="button" class="${cls}" data-more-tab="${escapeHtml(item.id)}">${escapeHtml(item.badge)} ${escapeHtml(item.label)}${pinned}</button>`;
      })
      .join("");
    grid.querySelectorAll("[data-more-tab]").forEach((b) => {
      b.addEventListener("click", () => {
        dlg.close();
        activateTab(b.dataset.moreTab);
      });
    });
    if (typeof dlg.showModal === "function") dlg.showModal();
  }

  async function saveMobnavPins(pins) {
    const items = collectStudioNavItems();
    const cleaned = normalizeBottomIds(pins, items);
    serverPinsCache = cleaned;
    writeLocalPins(cleaned);
    renderMobnavPinEditor();
    renderMobileBottomNav();
    try {
      const res = await fetch(PIN_API_ENDPOINT, {
        method: "PUT",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pins: cleaned }),
      });
      if (res.ok) {
        const out = await res.json();
        if (Array.isArray(out?.pins)) {
          serverPinsCache = out.pins;
          writeLocalPins(out.pins);
        }
      }
    } catch {
      /* offline fallback stored in localStorage */
    }
  }

  async function resetMobnavPins() {
    const items = collectStudioNavItems();
    const def = normalizeBottomIds(DEFAULT_PIN_IDS, items);
    serverPinsCache = def;
    writeLocalPins(def);
    renderMobnavPinEditor();
    renderMobileBottomNav();
    try {
      await fetch(PIN_API_ENDPOINT, { method: "DELETE", credentials: "same-origin" });
    } catch {
      /* ignore */
    }
    notifyToast("Pintasan navigasi mobile dikembalikan ke default.");
  }

  function renderMobnavPinEditor() {
    const prevEl = document.getElementById("sm-mobnav-pin-preview");
    const listEl = document.getElementById("sm-mobnav-pin-list");
    const availEl = document.getElementById("sm-mobnav-avail-list");
    if (!prevEl || !listEl || !availEl) return;

    const items = collectStudioNavItems();
    const byId = new Map(items.map((i) => [i.id, i]));
    const saved = resolveSavedPins(items);
    const navEl = document.getElementById("mobile-bottom-nav");
    const cap = Math.max(4, computeBottomCapacity(items, navEl));

    prevEl.innerHTML = saved.slice(0, cap).map((id, idx) => {
      const it = byId.get(id);
      if (!it) return "";
      return `<div class="mobnav-prev-item${idx === 0 ? " is-active" : ""}"><span>${escapeHtml(it.badge)}</span><span>${escapeHtml(it.label.split(" ")[0])}</span></div>`;
    }).join("");

    listEl.innerHTML = saved
      .map((id, idx) => {
        const it = byId.get(id);
        if (!it) return "";
        return `
        <div class="mobnav-pin-row">
          <div class="mobnav-pin-main"><span>${escapeHtml(it.badge)}</span><span>${escapeHtml(it.label)}</span></div>
          <div class="mobnav-pin-actions">
            <button type="button" class="btn btn-sm" data-pin-up="${idx}" ${idx === 0 ? "disabled" : ""} title="Geser naik">↑</button>
            <button type="button" class="btn btn-sm" data-pin-down="${idx}" ${idx === saved.length - 1 ? "disabled" : ""} title="Geser turun">↓</button>
            <button type="button" class="btn btn-sm" data-pin-del="${idx}" ${saved.length <= 1 ? "disabled" : ""} title="Hapus dari prioritas">✕</button>
          </div>
        </div>`;
      })
      .join("");

    const remaining = items.filter((it) => !saved.includes(it.id));
    availEl.innerHTML = remaining.length
      ? remaining
          .map(
            (it) =>
              `<button type="button" class="btn btn-sm mobnav-avail-btn" data-pin-add="${escapeHtml(it.id)}">+ ${escapeHtml(it.badge)} ${escapeHtml(it.label)}</button>`
          )
          .join("")
      : `<span class="small muted">Semua menu sudah ada di daftar prioritas.</span>`;

    listEl.querySelectorAll("[data-pin-up]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.pinUp);
        if (idx <= 0) return;
        const copy = [...saved];
        [copy[idx - 1], copy[idx]] = [copy[idx], copy[idx - 1]];
        saveMobnavPins(copy);
      });
    });

    listEl.querySelectorAll("[data-pin-down]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.pinDown);
        if (idx >= saved.length - 1) return;
        const copy = [...saved];
        [copy[idx + 1], copy[idx]] = [copy[idx], copy[idx + 1]];
        saveMobnavPins(copy);
      });
    });

    listEl.querySelectorAll("[data-pin-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.pinDel);
        if (saved.length <= 1) return;
        saveMobnavPins(saved.filter((_, i) => i !== idx));
      });
    });

    availEl.querySelectorAll("[data-pin-add]").forEach((btn) => {
      btn.addEventListener("click", () => {
        saveMobnavPins([...saved, btn.dataset.pinAdd]);
      });
    });
  }

  // ---------------------------------------------------------------- sync & UI bindings
  function syncControlsWithState(st) {
    const meta = UI_STYLES.find((s) => s.id === st.uistyle) || UI_STYLES[0];
    const pill = document.getElementById("pill-uistyle");
    if (pill) pill.textContent = `Style: ${meta.name} (${st.dark ? "Dark" : "Light"})`;

    const v11Label = document.getElementById("sb-v11-style-name");
    if (v11Label) v11Label.textContent = meta.name;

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
    document.querySelectorAll("#sm-seg-scrollbar button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.scrollbarOpt === st.scrollbar));
    });
    document.querySelectorAll("#sm-seg-sbfx button").forEach((b) => {
      b.setAttribute("aria-pressed", String((b.dataset.sbfxOpt || "") === st.sbfx));
    });
    document.querySelectorAll("#sm-uistyle-grid .uistyle-opt").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.uistyleOpt === st.uistyle));
    });
    document.querySelectorAll("#sm-mobnav-grid .mobnav-opt").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.mobnavOpt === st.mobnav));
    });
    document.querySelectorAll("#sm-palette-row .sm-pal-btn").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.pal === st.palette));
    });
    document.querySelectorAll("#sm-seg-text-size button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.textSizeOpt === st.textSize));
    });
    document.querySelectorAll("#sm-seg-corners button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.cornersOpt === st.corners));
    });
    document.querySelectorAll("#sm-seg-density button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.densityOpt === st.density));
    });
    document.querySelectorAll("#sm-seg-hfont button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.headingFontOpt === st.headingFont));
    });
    document.querySelectorAll("#sm-seg-motion button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.motionOpt === st.motion));
    });

    const rad = cleanMobnavRadius(st.mobnavRadius);
    document.querySelectorAll("#sm-mobnav-radius-quick [data-mobnav-rad]").forEach((b) => {
      b.setAttribute("aria-pressed", String(Number(b.dataset.mobnavRad) === rad));
    });
    const radRange = document.getElementById("sm-mobnav-radius-range");
    if (radRange && document.activeElement !== radRange) radRange.value = String(Math.min(36, rad));
    const radNum = document.getElementById("sm-mobnav-radius-num");
    if (radNum && document.activeElement !== radNum) radNum.value = String(rad);

    const customBox = document.getElementById("sm-custom-box");
    if (customBox) customBox.classList.toggle("hidden", st.palette !== "custom");

    const mapHex = {
      "sm-hex-primary": st.custom.primary || "#3b82f6",
      "sm-hex-bg": st.custom.bg || (st.dark ? "#0c0f14" : "#f1f5fb"),
      "sm-hex-surface": st.custom.surface || (st.dark ? "#151b24" : "#ffffff"),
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
        const safeName = escapeHtml(p.name || "");
        return `
        <div class="sm-preset">
          <div class="sm-preset-info">
            <div class="sm-preset-name">${safeName}</div>
            <div class="sm-preset-meta">${escapeHtml(meta.name)} • ${escapeHtml(p.style?.mode || "dark")} • ${escapeHtml(p.style?.chrome || "floating")} • ${escapeHtml(p.style?.palette || "blue")}</div>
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
      if (Array.isArray(data?.mobnav_pins) && data.mobnav_pins.length) {
        serverPinsCache = data.mobnav_pins;
        writeLocalPins(serverPinsCache);
      }
      renderPresetList();
      renderMobnavPinEditor();
      renderMobileBottomNav();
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
          <span class="uistyle-prev" data-uistyle-prev="${s.id}"></span>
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

    const mobGrid = document.getElementById("sm-mobnav-grid");
    if (mobGrid) {
      mobGrid.innerHTML = MOBNAV_STYLES.map(
        (m) => `
        <button type="button" class="mobnav-opt" data-mobnav-opt="${m.id}" aria-pressed="false">
          <span class="mobnav-lbl">${m.name}</span>
          <span class="mobnav-prev" data-mobnav-prev="${m.id}"><i></i></span>
        </button>`
      ).join("");

      mobGrid.querySelectorAll(".mobnav-opt").forEach((btn) => {
        btn.addEventListener("click", () => {
          const cur = getStyleState();
          const next = applyStyle({ ...cur, mobnav: btn.dataset.mobnavOpt || "liquid-glass" });
          if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
        });
      });
    }

    const palRow = document.getElementById("sm-palette-row");
    if (palRow) {
      palRow.innerHTML = PALETTES.map(
        (p) => `
        <button type="button" class="btn btn-sm sm-pal-btn" data-pal="${p.id}" aria-pressed="false">
          <span class="sm-swatch sm-swatch-${p.id}"></span>${p.name}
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

  function bindSegmentedPatch(selector, attr, key, transform = (v) => v) {
    document.querySelectorAll(`${selector} button`).forEach((b) => {
      b.addEventListener("click", () => {
        const cur = getStyleState();
        const val = transform(b.dataset[attr] ?? "");
        const next = applyStyle({ ...cur, [key]: val });
        if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
      });
    });
  }

  function initSidebarV11Search() {
    const inp = document.getElementById("sb-v11-search-input");
    if (!inp) return;
    const filter = () => {
      const q = inp.value.trim().toLowerCase();
      document.querySelectorAll(".sidebar .nav-list [role='group']").forEach((grp) => {
        let visibleInGroup = 0;
        grp.querySelectorAll(".nav-item").forEach((btn) => {
          const lbl = (btn.querySelector(".nav-label")?.textContent || btn.title || "").toLowerCase();
          const hit = !q || lbl.includes(q);
          btn.hidden = !hit;
          if (hit) visibleInGroup++;
        });
        grp.hidden = visibleInGroup === 0;
      });
    };
    inp.addEventListener("input", filter);
    inp.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        const first = document.querySelector(".sidebar .nav-item:not([hidden])");
        if (first) {
          ev.preventDefault();
          first.click();
        }
      } else if (ev.key === "Escape") {
        inp.value = "";
        filter();
        inp.blur();
      }
    });
    document.addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
        const root = document.documentElement;
        const hasV11 = root.dataset.chrome === "v11" || (root.dataset.uistyle === "burgundy-v11" && root.dataset.chrome !== "mediline");
        if (hasV11) {
          ev.preventDefault();
          inp.focus();
          inp.select();
        }
      }
    });
  }

  function initEvents() {
    const shell = document.getElementById("app-shell");
    const toggleBtn = document.getElementById("btn-toggle-sidebar");
    const v11CollapseBtn = document.getElementById("sb-v11-collapse-btn");
    const collapsed = localStorage.getItem(NAV_COLLAPSED_KEY) === "1";
    if (shell && collapsed) shell.classList.add("nav-collapsed");

    const toggleSidebar = () => {
      if (!shell) return;
      if (window.innerWidth < 900) {
        shell.classList.toggle("nav-open");
        return;
      }
      const isCollapsed = shell.classList.toggle("nav-collapsed");
      try {
        localStorage.setItem(NAV_COLLAPSED_KEY, isCollapsed ? "1" : "0");
      } catch {
        /* ignore */
      }
    };
    toggleBtn?.addEventListener("click", toggleSidebar);
    v11CollapseBtn?.addEventListener("click", toggleSidebar);

    document.getElementById("btn-quick-mode")?.addEventListener("click", () => {
      const cur = getStyleState();
      const next = applyStyle({ ...cur, mode: cur.dark ? "light" : "dark" });
      if (next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
    });

    const dlg = document.getElementById("dlg-style-manager");
    const openDlg = () => {
      syncControlsWithState(getStyleState());
      renderPresetList();
      renderMobnavPinEditor();
      if (dlg && typeof dlg.showModal === "function") dlg.showModal();
    };
    document.getElementById("btn-open-style-manager")?.addEventListener("click", openDlg);
    document.getElementById("btn-sidebar-style-manager")?.addEventListener("click", openDlg);
    document.getElementById("sb-v11-style-btn")?.addEventListener("click", openDlg);
    document.getElementById("sb-v11-avatar")?.addEventListener("click", openDlg);
    document.getElementById("sb-v11-more")?.addEventListener("click", openDlg);
    document.getElementById("sm-btn-close")?.addEventListener("click", () => dlg?.close());
    dlg?.addEventListener("click", (ev) => {
      if (ev.target === dlg) dlg.close();
    });

    const moreDlg = document.getElementById("dlg-mobnav-more");
    document.getElementById("mobnav-more-close")?.addEventListener("click", () => moreDlg?.close());
    moreDlg?.addEventListener("click", (ev) => {
      if (ev.target === moreDlg) moreDlg.close();
    });

    bindSegmentedPatch("#sm-seg-mode", "modeOpt", "mode");
    bindSegmentedPatch("#sm-seg-chrome", "chromeOpt", "chrome");
    bindSegmentedPatch("#sm-seg-bars", "barStyle", "bars");
    bindSegmentedPatch("#sm-seg-scrollbar", "scrollbarOpt", "scrollbar");
    bindSegmentedPatch("#sm-seg-sbfx", "sbfxOpt", "sbfx");
    bindSegmentedPatch("#sm-seg-text-size", "textSizeOpt", "textSize");
    bindSegmentedPatch("#sm-seg-corners", "cornersOpt", "corners");
    bindSegmentedPatch("#sm-seg-density", "densityOpt", "density");
    bindSegmentedPatch("#sm-seg-hfont", "headingFontOpt", "headingFont");
    bindSegmentedPatch("#sm-seg-motion", "motionOpt", "motion");

    // Manual mobile dock radius controls
    const setMobnavRadius = (raw, persist = false) => {
      const cur = getStyleState();
      const val = cleanMobnavRadius(raw);
      const next = applyStyle({ ...cur, mobnavRadius: val });
      if (persist && next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
    };
    document.querySelectorAll("#sm-mobnav-radius-quick [data-mobnav-rad]").forEach((b) => {
      b.addEventListener("click", () => setMobnavRadius(Number(b.dataset.mobnavRad), true));
    });
    const radRange = document.getElementById("sm-mobnav-radius-range");
    const radNum = document.getElementById("sm-mobnav-radius-num");
    radRange?.addEventListener("input", () => setMobnavRadius(Number(radRange.value) >= 36 ? 999 : Number(radRange.value), false));
    radRange?.addEventListener("change", () => setMobnavRadius(Number(radRange.value) >= 36 ? 999 : Number(radRange.value), true));
    radNum?.addEventListener("input", () => setMobnavRadius(radNum.value, false));
    radNum?.addEventListener("change", () => setMobnavRadius(radNum.value, true));

    document.getElementById("sm-btn-reset-mobnav")?.addEventListener("click", resetMobnavPins);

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

    const onCustomHexChange = (persist = false) => {
      const cur = getStyleState();
      const next = applyStyle({
        ...cur,
        palette: "custom",
        custom: {
          primary: document.getElementById("sm-hex-primary")?.value || "#3b82f6",
          bg: document.getElementById("sm-hex-bg")?.value || "",
          surface: document.getElementById("sm-hex-surface")?.value || "",
          text: document.getElementById("sm-hex-text")?.value || "",
        },
      });
      if (persist && next.sync) saveStyleToServer(next, presetsCache).catch(() => {});
    };
    ["sm-hex-primary", "sm-hex-bg", "sm-hex-surface", "sm-hex-text"].forEach((id) => {
      const el = document.getElementById(id);
      el?.addEventListener("input", () => onCustomHexChange(false));
      el?.addEventListener("change", () => onCustomHexChange(true));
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

    window.addEventListener("resize", () => renderMobileBottomNav());
    window.addEventListener("uistyle:mobnav-changed", () => renderMobileBottomNav());
    window.addEventListener("oxs:tab-changed", () => renderMobileBottomNav());
    initSidebarV11Search();
  }

  window.OxStyleManager = {
    UI_STYLES,
    PALETTES,
    MOBNAV_STYLES,
    getStyleState,
    applyStyle,
    selectUiStyle,
    syncStyleFromServer,
    saveStyleToServer,
  };

  buildUiStyleModalContents();
  applyStyle();
  initEvents();
  renderMobileBottomNav();
  syncStyleFromServer(false);
})();
