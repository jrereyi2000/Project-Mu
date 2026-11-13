#!/usr/bin/env node
/*
 * ui_layout_check.mjs — measure the Project Mu network's layout, type floor and text contrast.
 *
 * Plan: docs/in_progress/UI_TYPE_AND_CONTAINER_PLAN.md §2.7 (the measurement tool).
 * This is the hand-run evidence tool for the type-scale work; `tests/test_ui_type_scale.py`
 * is the offline source guard.
 *
 * For every surface × width it prints one row: the document width against the viewport (and
 * the sideways overflow), the smallest font size and how many text runs are below the 10 px
 * floor, the worst contrast pair (ratio, size, text, selector), and the widest content block.
 *
 * Gate rules, as amended in the plan's "As built (wave 1)" note and U6's review, plus the
 * measurement fixes of `data/audit_reports/audit-codex/ui-plan.md` F1/F2:
 *   - Every visible non-whitespace *text run* is measured, not just element leaves: the text
 *     nodes are walked with a TreeWalker and each run is sized and coloured by its parent's
 *     computed style and Range rects. Direct text beside a child element and one-character text
 *     (a score, a count, a rank) are text like any other, and each run is counted once.
 *   - Contrast is the *painted* pair, never the raw computed RGB: the glyph and the backdrop beside
 *     it are built the way the browser paints them, element by element from the text outward.
 *     Every background layer is composited over the ones behind it (so a `rgba()` backdrop is
 *     never treated as solid), and each element's computed `opacity` multiplies the *coverage* of
 *     the group it renders — a group is composited as a whole — so a faded group that paints its
 *     own backdrop fades the text and that backdrop together.
 *   - Classification uses the unrounded contrast; the ratio is rounded to two decimals only when
 *     it is presented, so a raw 4.499 is a failure and never a pass.
 *   - Excluded from contrast: everything inside `.ticker`, disabled controls (`:disabled`,
 *     `[aria-disabled="true"]`), `[aria-hidden="true"]` and their descendants, and runs whose
 *     painted stack cannot be resolved: a gradient or image background anywhere behind the text,
 *     or a stack that never reaches an opaque layer. Those are reported as `unmeasurable`, never
 *     as failures. Text whose colour paints no glyphs (`color: transparent`) is not measured.
 *   - Brand chips are reported separately as `brand`, never failures by default and failures under
 *     `--strict`: a leaf whose computed colour is white or near-white (all channels >= 240) and
 *     whose effective background matches the element's own computed `--team-color` (hex, within
 *     +/-2 per channel) or `--red`. This is the same construct as the ticker: white text on the
 *     team colour is a brand chip, not label text (Carolina blue is 4.03:1, gold is 1.6:1).
 *   - Contrast is HARD on the Gridiron surfaces: newsroom, team, standings, schedule,
 *     stats-team, rankings, records, awards, franchise-gc, franchise-roster.
 *   - Contrast is ADVISORY on fantasy, napper, social and draft (their palettes are §1
 *     non-goals): printed and counted, but not a violation unless `--strict` is passed.
 *   - The 10 px type floor and sideways scroll are HARD on every surface in both modes.
 *   - Read-only: only GET/HEAD/OPTIONS leave the browser. Any other method is aborted, recorded
 *     and printed; the tool never POSTs.
 *
 * Exit codes:
 *   0  clean
 *   1  fetch/navigation failure (the site could not be reached or answered >= 400)
 *   2  usage error (unknown flag, unknown surface, bad width)
 *   3  `playwright` cannot be resolved, or Chromium could not be installed
 *   4  a hard gate violation (sideways scroll, text under 10 px, or hard-surface contrast), or
 *      `--selftest` found a fixture the measurement missed or false-flagged
 *
 * Example:
 *   node tools/ui_layout_check.mjs --url http://127.0.0.1:8000 --widths 2560,1440,1050,900 \
 *     --surfaces all --json /tmp/opencode/ui-type/u6-run.json
 *
 *   node tools/ui_layout_check.mjs --selftest      # the collector's own fixtures, no site needed
 *
 * `playwright` is resolved from the repository root but never added to Mu_Network/package.json.
 * If its browser is missing it is installed into /tmp/opencode/ui_layout_check/browsers.
 */

import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const require = createRequire(path.join(ROOT, "package.json"));

const SURFACES = new Map([
  ["newsroom", "#"],
  // The app matches team abbreviations lower-case (`team.abbr === "car"`); `#team-CAR`
  // falls through to the newsroom, so measure the real team hub.
  ["team", "#team-car"],
  ["standings", "#standings"],
  ["schedule", "#schedule"],
  ["stats-team", "#stats-team"],
  ["rankings", "#rankings"],
  ["records", "#records"],
  ["awards", "#awards"],
  ["draft", "#draft"],
  ["social", "#social"],
  ["fantasy", "#fantasy"],
  ["franchise-gc", "#franchise-game-center?team=CAR"],
  ["franchise-roster", "#franchise-roster-cap?team=CAR"],
  ["napper", "#napper"],
]);

// §1 non-goals: these own palettes are reported but not failed unless --strict.
const ADVISORY = new Set(["fantasy", "napper", "social", "draft"]);

const DEFAULT_URL = "http://127.0.0.1:8000";
const DEFAULT_WIDTHS = [2560, 1920, 1440, 1100, 1050, 900, 800];
const BROWSER_CACHE = "/tmp/opencode/ui_layout_check/browsers";
const NAV_TIMEOUT = 45000;

const USAGE = `Usage: node tools/ui_layout_check.mjs [options]

  --url URL             site root (default ${DEFAULT_URL})
  --widths LIST         comma-separated viewport widths (default ${DEFAULT_WIDTHS.join(",")})
  --surfaces LIST       comma-separated surfaces, or "all" (the default):
                        ${[...SURFACES.keys()].join(", ")}
  --shots DIR           write one PNG per surface × width into DIR
  --json FILE           write the full measurement as JSON
  --strict              promote advisory contrast to a hard failure
  --selftest            measure the known fixtures in Chromium and check the collector
                        catches each one (no site needed; exit 4 on a missed/false fixture)
  -h, --help            print this help

Exit codes: 0 clean, 1 navigation failure, 2 usage error,
            3 playwright unavailable, 4 hard gate violation or self-test failure.`;

function usageError(message) {
  console.error(`ui_layout_check: ${message}\n`);
  console.error(USAGE);
  process.exit(2);
}

function parseArgs(argv) {
  const opts = {
    url: DEFAULT_URL,
    widths: DEFAULT_WIDTHS,
    surfaces: [...SURFACES.keys()],
    shots: null,
    json: null,
    strict: false,
    selftest: false,
  };
  const take = (i, flag) => {
    const v = argv[i];
    if (v === undefined) usageError(`${flag} needs a value`);
    return v;
  };
  for (let i = 0; i < argv.length; i++) {
    let arg = argv[i];
    let inline = null;
    const eq = arg.indexOf("=");
    if (arg.startsWith("--") && eq !== -1) {
      inline = arg.slice(eq + 1);
      arg = arg.slice(0, eq);
    }
    const value = (flag) => (inline !== null ? inline : take(++i, flag));
    switch (arg) {
      case "-h":
      case "--help":
        console.log(USAGE);
        process.exit(0);
      case "--url":
        opts.url = value("--url");
        break;
      case "--widths": {
        const raw = value("--widths");
        const widths = raw.split(",").map((s) => s.trim()).filter(Boolean).map(Number);
        if (widths.length === 0) usageError("--widths is empty");
        for (const w of widths) {
          if (!Number.isFinite(w) || w <= 0 || Math.round(w) !== w) {
            usageError(`--widths has a bad width: ${JSON.stringify(w)}`);
          }
        }
        opts.widths = widths;
        break;
      }
      case "--surfaces": {
        const raw = value("--surfaces").trim();
        if (raw === "all") {
          opts.surfaces = [...SURFACES.keys()];
        } else {
          const names = raw.split(",").map((s) => s.trim()).filter(Boolean);
          if (names.length === 0) usageError("--surfaces is empty");
          for (const name of names) {
            if (!SURFACES.has(name)) usageError(`unknown surface: ${name}`);
          }
          opts.surfaces = names;
        }
        break;
      }
      case "--shots":
        opts.shots = value("--shots");
        break;
      case "--json":
        opts.json = value("--json");
        break;
      case "--strict":
        if (inline !== null) usageError("--strict takes no value");
        opts.strict = true;
        break;
      case "--selftest":
        if (inline !== null) usageError("--selftest takes no value");
        opts.selftest = true;
        break;
      default:
        usageError(`unknown argument: ${argv[i]}`);
    }
  }
  if (!opts.selftest && !/^https?:\/\//i.test(opts.url)) {
    usageError(`--url must be http(s): ${opts.url}`);
  }
  opts.url = opts.url.replace(/\/+$/, "");
  return opts;
}

/* ---------------------------------------------------------------- playwright */

function loadPlaywright() {
  try {
    return require("playwright");
  } catch (err) {
    console.error("ui_layout_check: `playwright` cannot be resolved from the repository root.\n");
    console.error("Install it outside Mu_Network/package.json with:\n");
    console.error("  npm i -D playwright");
    console.error("  npx playwright install chromium\n");
    console.error(`(${err.code || err.message})`);
    process.exit(3);
  }
}

function installChromium() {
  fs.mkdirSync(BROWSER_CACHE, { recursive: true });
  let cli;
  try {
    const pkg = require.resolve("playwright/package.json");
    cli = path.join(path.dirname(pkg), "cli.js");
  } catch {
    cli = null;
  }
  if (!cli || !fs.existsSync(cli)) {
    console.error("ui_layout_check: cannot find playwright's CLI to install Chromium.");
    console.error("  npx playwright install chromium");
    process.exit(3);
  }
  console.log(
    `ui_layout_check: Chromium is missing; installing it into ${BROWSER_CACHE} ` +
      "(playwright install chromium) — this runs once.",
  );
  const res = spawnSync(process.execPath, [cli, "install", "chromium"], {
    env: { ...process.env, PLAYWRIGHT_BROWSERS_PATH: BROWSER_CACHE },
    stdio: "inherit",
  });
  if (res.status !== 0) {
    console.error("ui_layout_check: Chromium install failed.");
    process.exit(3);
  }
  process.env.PLAYWRIGHT_BROWSERS_PATH = BROWSER_CACHE;
}

async function launchChromium(chromium) {
  try {
    return await chromium.launch({ headless: true });
  } catch (err) {
    const message = String(err && err.message);
    if (!/Executable doesn't exist|download new browsers|playwright install|browserType\.launch/i.test(message)) {
      throw err;
    }
    installChromium();
    return await chromium.launch({ headless: true });
  }
}

/* --------------------------------------------------------------- in-page check */

// Runs in the page. Returns plain JSON only: counts, the worst pair and small samples.
function measurePage() {
  const parseColor = (s) => {
    if (!s) return null;
    const m = String(s).match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const parts = m[1].split(",").map((x) => parseFloat(x));
    if (parts.length < 3 || parts.some((n) => !Number.isFinite(n))) return null;
    return { rgb: parts.slice(0, 3), a: parts.length > 3 ? parts[3] : 1 };
  };
  const linear = (c) => {
    c /= 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  };
  const luminance = ([r, g, b]) => 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
  // Unrounded on purpose: the gate compares this exact value against 4.5, so a raw 4.499 fails.
  const contrast = (a, b) => {
    const l1 = luminance(a);
    const l2 = luminance(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };
  const round2 = (v) => Math.round(v * 100) / 100;
  // Source-over: `top` painted onto `under`. Both are {rgb, a}; the result keeps the composite
  // alpha and un-premultiplies its colour, so a translucent layer is never treated as solid.
  const over = (top, under) => {
    const a = top.a + under.a * (1 - top.a);
    if (a <= 0) return { rgb: [0, 0, 0], a: 0 };
    const rgb = top.rgb.map(
      (c, i) => (c * top.a + under.rgb[i] * under.a * (1 - top.a)) / a,
    );
    return { rgb, a };
  };

  // The painted text colour and the painted backdrop beside it, as the pair the gate compares.
  // Walked from the text outward: each element's background layer goes *under* what is already
  // accumulated, then that element's `opacity` scales the coverage of the group it renders (a
  // group is composited as a whole, so its opacity multiplies alpha, not just colour). That makes
  // a translucent backdrop, a faded group that paints its own backdrop, and an ordinary opaque
  // stack all come out as painted. Null when the stack cannot be resolved: a gradient or image
  // background anywhere behind the text, a non-numeric opacity, or no opaque layer at all.
  const paintedPair = (el, fg) => {
    let text = { rgb: fg.rgb, a: fg.a };
    let backdrop = { rgb: [0, 0, 0], a: 0 };
    for (let p = el; p; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.backgroundImage && cs.backgroundImage !== "none") return null;
      const opacity = parseFloat(cs.opacity || "1");
      if (!Number.isFinite(opacity)) return null;
      const layer = parseColor(cs.backgroundColor);
      if (layer && layer.a > 0) {
        text = over(text, layer);
        backdrop = over(backdrop, layer);
      }
      text = { rgb: text.rgb, a: text.a * opacity };
      backdrop = { rgb: backdrop.rgb, a: backdrop.a * opacity };
      if (backdrop.a >= 1) break; // opaque behind the text: nothing further out can change it
    }
    if (backdrop.a < 1) return null;
    return { text: text.rgb, bg: backdrop.rgb };
  };

  const selectorFor = (el) => {
    const parts = [];
    for (let p = el, i = 0; p && p !== document.body && i < 3; p = p.parentElement, i++) {
      let seg = p.tagName.toLowerCase();
      if (p.id) seg += `#${p.id}`;
      const cls = typeof p.className === "string" ? p.className.trim().split(/\s+/).filter(Boolean) : [];
      for (const c of cls.slice(0, 2)) seg += `.${c.replace(/[^\w-]/g, "")}`;
      parts.unshift(seg);
    }
    return parts.join(" > ") || el.tagName.toLowerCase();
  };

  const parseHex = (value) => {
    const match = String(value || "").trim().match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
    if (!match) return null;
    let hex = match[1];
    if (hex.length === 3) hex = hex.split("").map((c) => c + c).join("");
    const n = parseInt(hex, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  };
  const near = (a, b) => a.every((v, i) => Math.abs(v - b[i]) <= 2);

  // A brand chip: near-white text on the element's own --team-color (or the brand --red).
  // Reported, never a contrast failure by default; `--strict` promotes it.
  const isBrandChip = (el, fg, bg) => {
    if (!fg || !bg) return false;
    if (!fg.rgb.every((c) => c >= 240)) return false;
    const cs = getComputedStyle(el);
    const team = parseHex(cs.getPropertyValue("--team-color"));
    if (team && near(bg, team)) return true;
    const red = parseHex(cs.getPropertyValue("--red")) || [227, 24, 55];
    return near(bg, red);
  };

  const contrastExcluded = (el) => {
    if (el.closest(".ticker")) return "ticker";
    if (el.closest('[aria-disabled="true"], :disabled')) return "disabled";
    if (el.closest('[aria-hidden="true"]')) return "aria-hidden";
    return null;
  };

  // Elements whose text is never painted text: scripts, styles, and SVG geometry.
  const SKIP_TAGS = [
    "SCRIPT",
    "STYLE",
    "NOSCRIPT",
    "TEMPLATE",
    "SVG",
    "PATH",
    "DEFS",
    "LINEARGRADIENT",
    "RADIALGRADIENT",
    "STOP",
  ];
  const SKIP_SELECTOR = "svg, script, style, noscript, template";

  // A text node paints only when its box has used geometry: display:none, a hidden ancestor and
  // unrendered content (a <select>'s <option>, say) all give no rects.
  const paints = (node) => {
    const range = document.createRange();
    range.selectNodeContents(node);
    for (const r of range.getClientRects()) {
      if (r.width > 0 && r.height > 0) return true;
    }
    return false;
  };

  // Every visible non-whitespace text run, each counted once: a TreeWalker hands over each text
  // node in document order, so a parent's own text and a child's text are separate runs and no
  // descendant text is counted twice.
  const runs = [];
  // One run: its size, its painted contrast, and the classifications that keep it out of the gate.
  const measureRun = (el, text) => {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") return;
    const fs = parseFloat(cs.fontSize);
    if (!Number.isFinite(fs) || fs <= 0) return;
    // Effectively invisible text (opacity under 0.2 anywhere in the chain) is not painted text
    // and is not measured; anything above it is measured *as painted*, opacity included.
    let chainOpacity = 1;
    for (let p = el; p; p = p.parentElement) {
      const o = parseFloat(getComputedStyle(p).opacity || "1");
      if (!Number.isFinite(o)) return;
      chainOpacity *= o;
    }
    if (chainOpacity < 0.2) return;
    const fg = parseColor(cs.color);
    if (!fg || fg.a === 0) return; // a transparent colour paints no glyphs
    const pair = paintedPair(el, fg);
    const excluded = contrastExcluded(el);
    runs.push({
      fs,
      ratio: pair ? contrast(pair.text, pair.bg) : null,
      text: text.slice(0, 60),
      selector: selectorFor(el),
      excluded,
      brand: !excluded && pair ? isBrandChip(el, fg, pair.bg) : false,
    });
  };

  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = (node.nodeValue || "").replace(/\s+/g, " ").trim();
    if (!text) continue; // whitespace-only nodes paint no glyphs
    const el = node.parentElement;
    if (!el) continue;
    if (SKIP_TAGS.includes(el.tagName.toUpperCase())) continue;
    if (el.closest(SKIP_SELECTOR)) continue;
    if (!paints(node)) continue;
    measureRun(el, text);
  }

  // A closed <select> paints its selected option's text, but that <option> text node has no box
  // of its own and the select has no text node, so the walk above never sees the value. Measure
  // it once per visible single-choice select, with the select's own style and backdrop.
  for (const select of document.querySelectorAll("select")) {
    if (select.multiple || !select.selectedOptions || select.selectedOptions.length !== 1) continue;
    if (select.getClientRects().length === 0) continue;
    const text = (select.selectedOptions[0].text || "").replace(/\s+/g, " ").trim();
    if (!text) continue;
    measureRun(select, text);
  }

  const de = document.documentElement;
  const viewportWidth = de.clientWidth;
  const docWidth = de.scrollWidth;

  let widest = null;
  const candidates = document.querySelectorAll("main, main > *, main section, main article");
  for (const el of candidates) {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") continue;
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.width > (widest ? widest.width : 0)) {
      widest = { width: Math.round(r.width), selector: selectorFor(el) };
    }
  }

  const small = runs.filter((l) => l.fs < 10);
  const brand = runs.filter((l) => l.brand);
  const measured = runs.filter((l) => !l.excluded && !l.brand && l.ratio !== null);
  const unmeasurable = runs.filter((l) => !l.excluded && !l.brand && l.ratio === null);
  // The unrounded ratio decides; the two-decimal one is only what gets printed.
  const low = measured.filter((l) => l.ratio < 4.5);
  const worst = measured.slice().sort((a, b) => a.ratio - b.ratio)[0] || null;

  return {
    viewportWidth,
    docWidth,
    overflow: docWidth - viewportWidth,
    leaves: runs.length,
    minFontSize: runs.length ? Math.min(...runs.map((l) => l.fs)) : null,
    underTen: small.length,
    underTenSample: small.slice(0, 12).map((l) => ({
      fs: l.fs,
      text: l.text,
      selector: l.selector,
    })),
    worst: worst
      ? {
          ratio: round2(worst.ratio),
          ratioExact: Number(worst.ratio.toFixed(6)),
          fs: worst.fs,
          text: worst.text,
          selector: worst.selector,
        }
      : null,
    contrastFailures: low.length,
    contrastFailureSample: low
      .slice()
      .sort((a, b) => a.ratio - b.ratio)
      .slice(0, 12)
      .map((l) => ({
        ratio: round2(l.ratio),
        ratioExact: Number(l.ratio.toFixed(6)),
        fs: l.fs,
        text: l.text,
        selector: l.selector,
      })),
    brandLeaves: brand.length,
    brandSample: brand.slice(0, 12).map((l) => ({
      ratio: l.ratio === null ? null : round2(l.ratio),
      fs: l.fs,
      text: l.text,
      selector: l.selector,
    })),
    unmeasurable: unmeasurable.length,
    excludedLeaves: runs.filter((l) => l.excluded).length,
    widest,
  };
}

/* --------------------------------------------------------------------- main */

const opts = parseArgs(process.argv.slice(2));

// Set up the read-only guard before anything is fetched.
let chromium;
try {
  ({ chromium } = loadPlaywright());
} catch (err) {
  console.error(`ui_layout_check: playwright failed to load: ${err.message}`);
  process.exit(3);
}

const rows = [];
const blockedRequests = [];
const navigationErrors = [];
let shotsWritten = 0;
let browser;

// The gate, shared by the real surfaces and `--selftest`: one place decides what a measurement
// means, so a fixture and a page are judged by the same rules.
function gateFor(surface, m, strict) {
  const hardSurface = !ADVISORY.has(surface) || strict;
  const hardViolations = [];
  if (m.overflow > 0) hardViolations.push(`sideways scroll +${m.overflow}px`);
  if (m.underTen > 0) hardViolations.push(`${m.underTen} text runs under 10px`);
  if (hardSurface && m.contrastFailures > 0) {
    hardViolations.push(`${m.contrastFailures} text runs under 4.5:1`);
  }
  if (strict && m.brandLeaves > 0) {
    hardViolations.push(`${m.brandLeaves} brand-chip runs (--strict)`);
  }
  const advisoryViolations = [];
  if (!hardSurface && m.contrastFailures > 0) {
    advisoryViolations.push(`${m.contrastFailures} advisory contrast runs under 4.5:1`);
  }
  return { hardSurface, hardViolations, advisoryViolations };
}

async function runWidth(width) {
  const context = await browser.newContext({
    viewport: { width, height: 1000 },
    deviceScaleFactor: 1,
    ignoreHTTPSErrors: true,
  });

  // Read-only by construction: abort and record every non-GET/HEAD/OPTIONS request.
  await context.route("**/*", async (route) => {
    const req = route.request();
    const method = req.method();
    if (method === "GET" || method === "HEAD" || method === "OPTIONS") {
      await route.continue();
      return;
    }
    blockedRequests.push({ method, url: req.url(), at: new Date().toISOString() });
    await route.abort("blockedbyclient");
  });

  for (const surface of opts.surfaces) {
    // A fresh page per surface: some routes do not re-render on a same-document hash change,
    // and a stale previous surface would be measured under the wrong name.
    const page = await context.newPage();
    const route = SURFACES.get(surface);
    const url = `${opts.url}/${route}`;
    let httpStatus = null;
    try {
      const response = await page.goto(url, { waitUntil: "networkidle", timeout: NAV_TIMEOUT });
      if (response) httpStatus = response.status();
      await page.waitForFunction(() => document.body && document.body.innerText.trim().length > 0, {
        timeout: 15000,
      });
      await page.waitForTimeout(900);
    } catch (err) {
      const message = String((err && err.message) || err).split("\n")[0];
      navigationErrors.push({ surface, width, url, message });
      console.error(`ui_layout_check: ${surface} @ ${width}: navigation failed: ${message}`);
      await page.close();
      continue;
    }
    if (httpStatus !== null && httpStatus >= 400) {
      navigationErrors.push({ surface, width, url, message: `HTTP ${httpStatus}` });
      console.error(`ui_layout_check: ${surface} @ ${width}: HTTP ${httpStatus}`);
      await page.close();
      continue;
    }

    let m;
    try {
      m = await page.evaluate(measurePage);
    } catch (err) {
      const message = String((err && err.message) || err).split("\n")[0];
      navigationErrors.push({ surface, width, url, message: `measure failed: ${message}` });
      console.error(`ui_layout_check: ${surface} @ ${width}: measure failed: ${message}`);
      await page.close();
      continue;
    }

    if (opts.shots) {
      fs.mkdirSync(opts.shots, { recursive: true });
      const file = path.join(opts.shots, `${surface}-${width}.png`);
      await page.screenshot({ path: file });
      shotsWritten += 1;
    }

    const { hardSurface, hardViolations, advisoryViolations } = gateFor(surface, m, opts.strict);

    const row = {
      surface,
      route,
      width,
      ...m,
      contrastGate: hardSurface ? "hard" : "advisory",
      brandGate: opts.strict ? "hard" : "reported",
      classifications: {
        brand: m.brandLeaves,
        unmeasurable: m.unmeasurable,
        excluded: m.excludedLeaves,
        advisory: hardSurface ? 0 : m.contrastFailures,
      },
      hardViolations,
      advisoryViolations,
    };
    rows.push(row);
    printRow(row);
    await page.close();
  }
  await context.close();
}

function short(s, n) {
  const v = String(s).replace(/\s+/g, " ").trim();
  return v.length > n ? v.slice(0, n - 1) + "…" : v;
}

function printRow(r) {
  const doc = `${r.docWidth}/${r.viewportWidth}${r.overflow > 0 ? ` (+${r.overflow})` : ""}`;
  const minFs = r.minFontSize === null ? "—" : `${r.minFontSize}px`;
  const worst = r.worst
    ? `${r.worst.ratio.toFixed(2)}:1 ${r.worst.fs}px ${r.worst.selector} "${short(r.worst.text, 26)}"`
    : "none measured";
  const widest = r.widest ? `${r.widest.width}px ${r.widest.selector}` : "—";
  const gate = r.hardViolations.length ? "FAIL" : r.advisoryViolations.length ? "warn" : "ok";
  console.log(
    [
      String(r.width).padStart(5),
      r.surface.padEnd(17),
      `doc ${doc}`.padEnd(21),
      `min ${minFs}`.padEnd(9),
      `<10px ${String(r.underTen).padStart(3)}`,
      `brand ${String(r.brandLeaves).padStart(2)}`,
      `worst ${worst}`,
      `widest ${widest}`,
      gate,
    ].join("  "),
  );
}

/* ------------------------------------------------------------------ selftest */

// The fixtures the collector must get right, taken from the audit that found F1/F2
// (`data/audit_reports/audit-codex/ui-plan.md`): text beside a child, one-character text,
// whitespace-only nodes, painted alpha, element and ancestor opacity, an opaque control, and a
// pair whose raw ratio sits in the 4.495–4.5 band the old rounded comparison let through.
// `expected` gives the range each measurement must land in; a miss (or a false flag) is exit 4.
const FIXTURE_DEFAULTS = {
  leaves: [0, 0],
  minFontSize: null,
  underTen: [0, 0],
  contrastFailures: [0, 0],
  brand: [0, 0],
  unmeasurable: [0, 0],
  excluded: [0, 0],
  hardViolations: [0, 0],
  worstExact: null,
};

const SELFTEST_FIXTURES = [
  {
    // F1: the 8px direct text beside the <span> is text and must be measured, once each.
    name: "text-beside-a-child",
    html: '<body style="background:white"><p style="font-size:8px;color:#aaa">Unreadable text <span style="font-size:12px;color:black">OK</span></p></body>',
    leaves: [2, 2],
    minFontSize: 8,
    underTen: [1, 1],
    contrastFailures: [1, 1],
    worstExact: [2.3, 2.35],
    hardViolations: [2, 2],
  },
  {
    // F1: a one-character run (a score, a count, a rank) is text.
    name: "one-character-text",
    html: '<body style="background:white"><span style="font-size:8px;color:#aaa">8</span></body>',
    leaves: [1, 1],
    minFontSize: 8,
    underTen: [1, 1],
    contrastFailures: [1, 1],
    worstExact: [2.3, 2.35],
    hardViolations: [2, 2],
  },
  {
    // F1: nested text is two runs, not one doubled one.
    name: "nested-text-counted-once",
    html: '<body style="background:white"><p style="font-size:12px;color:black">outer <span>inner</span></p></body>',
    leaves: [2, 2],
    minFontSize: 12,
    worstExact: [20.9, 21.01],
  },
  {
    // F1: whitespace-only nodes paint nothing.
    name: "whitespace-only-text",
    html: '<body style="background:white"><span style="font-size:8px;color:#aaa">   \n\t </span></body>',
  },
  {
    // display:none and visibility:hidden paint nothing and are not measured.
    name: "hidden-text",
    html: '<body style="background:white"><span style="display:none;font-size:8px">gone</span><span style="visibility:hidden;font-size:8px">gone</span></body>',
  },
  {
    // F2: rgba(0,0,0,0.1) on white is #e6e6e6 (~1.25:1), not the raw black's 21:1.
    name: "foreground-alpha",
    html: '<body style="background:white"><span style="font-size:12px;color:rgba(0,0,0,0.1)">Faint</span></body>',
    leaves: [1, 1],
    minFontSize: 12,
    contrastFailures: [1, 1],
    worstExact: [1.2, 1.3],
    hardViolations: [1, 1],
  },
  {
    // F2: opacity 0.3 on black text is ~#b3b3b3 (~2.11:1).
    name: "element-opacity",
    html: '<body style="background:white"><span style="font-size:12px;color:black;opacity:0.3">Faint</span></body>',
    leaves: [1, 1],
    minFontSize: 12,
    contrastFailures: [1, 1],
    worstExact: [2.05, 2.15],
    hardViolations: [1, 1],
  },
  {
    // F2: an ancestor's opacity counts too.
    name: "ancestor-opacity",
    html: '<body style="background:white"><div style="opacity:0.35"><span style="font-size:12px;color:black">Faint</span></div></body>',
    leaves: [1, 1],
    minFontSize: 12,
    contrastFailures: [1, 1],
    worstExact: [2.4, 2.5],
    hardViolations: [1, 1],
  },
  {
    // F2: opaque black on white is still 21:1 — the fix must not fail a clean pair.
    name: "opaque-control",
    html: '<body style="background:white"><span style="font-size:12px;color:black">Solid</span></body>',
    leaves: [1, 1],
    minFontSize: 12,
    worstExact: [20.9, 21.01],
  },
  {
    // F2: raw 4.4983:1 rounds to 4.5 and used to pass; the unrounded value must fail.
    name: "near-threshold-raw-4.499",
    html: '<body style="background:white"><span style="font-size:12px;color:rgb(0,113,244)">Edge</span></body>',
    leaves: [1, 1],
    minFontSize: 12,
    contrastFailures: [1, 1],
    worstExact: [4.49, 4.5],
    hardViolations: [1, 1],
  },
  {
    // The brand-chip exclusion still holds: white on the element's own --team-color is reported,
    // never a failure.
    name: "brand-chip-excluded",
    html: '<body style="background:white;--team-color:#000"><span style="font-size:12px;color:white;background:#000">PASS</span></body>',
    leaves: [1, 1],
    minFontSize: 12,
    brand: [1, 1],
  },
  {
    // The ticker exclusion still holds: its contrast is reported, never a failure.
    name: "ticker-excluded",
    html: '<body style="background:white"><div class="ticker"><span style="font-size:12px;color:#aaa">Wire</span></div></body>',
    leaves: [1, 1],
    minFontSize: 12,
    excluded: [1, 1],
  },
  {
    // Disabled and aria-hidden controls are still excluded from contrast.
    name: "disabled-controls-excluded",
    html: '<body style="background:white"><button disabled style="font-size:12px;color:#aaa">Go</button><span aria-hidden="true" style="font-size:12px;color:#aaa">x</span></body>',
    leaves: [2, 2],
    minFontSize: 12,
    excluded: [2, 2],
  },
  {
    // N1(a): a backdrop with alpha 0.9 is composited over the layer behind it, never treated as
    // solid white. rgba(255,255,255,.9) over #000 paints 229.5, so #767676 reads ~3.62:1, not the
    // 4.54:1 the raw colour pair gives.
    name: "backdrop-alpha-090-over-black",
    html: '<body style="background:white"><div style="background:#000"><div style="background:rgba(255,255,255,0.9)"><span style="font-size:12px;color:#767676">x</span></div></div></body>',
    leaves: [1, 1],
    minFontSize: 12,
    contrastFailures: [1, 1],
    worstExact: [3.55, 3.7],
    hardViolations: [1, 1],
  },
  {
    // N1(a) at the 0.86 step the audit used: over #000 the backdrop paints 219.3 and #6a6a6a
    // reads ~3.92:1, not the 5.41:1 of the raw pair.
    name: "backdrop-alpha-086-over-black",
    html: '<body style="background:white"><div style="background:#000"><div style="background:rgba(255,255,255,0.86)"><span style="font-size:12px;color:#6a6a6a">x</span></div></div></body>',
    leaves: [1, 1],
    minFontSize: 12,
    contrastFailures: [1, 1],
    worstExact: [3.85, 4.0],
    hardViolations: [1, 1],
  },
  {
    // N1(b): a faded group that paints its own backdrop fades the text and that backdrop
    // together. White on #000 inside opacity .5 is white over the group's black faded onto the
    // page's white: 255 on 128, ~3.98:1, not the 5.28:1 a text-only fade reports.
    name: "faded-group-paints-backdrop",
    html: '<body style="background:white"><div style="opacity:0.5;background:#000"><p style="font-size:12px;color:#fff">x</p></div></body>',
    leaves: [1, 1],
    minFontSize: 12,
    contrastFailures: [1, 1],
    worstExact: [3.9, 4.05],
    hardViolations: [1, 1],
  },
  {
    // N2: a closed <select> paints its selected option, whose own text node has no box of its
    // own. Its displayed value is one run, sized and coloured by the select.
    name: "select-displayed-value",
    html: '<body style="background:white"><select style="font-size:8px;color:#ccc"><option>Opt one</option><option>Opt two</option></select></body>',
    leaves: [1, 1],
    minFontSize: 8,
    underTen: [1, 1],
    contrastFailures: [1, 1],
    hardViolations: [2, 2],
  },
];

function fixtureProblems(fixture, m, gate) {
  const problems = [];
  const range = (label, value, [lo, hi]) => {
    if (!(value >= lo && value <= hi)) problems.push(`${label} ${value}, expected ${lo}–${hi}`);
  };
  range("text runs", m.leaves, fixture.leaves);
  if (m.minFontSize !== fixture.minFontSize) {
    problems.push(`min font ${m.minFontSize}, expected ${fixture.minFontSize}`);
  }
  range("runs under 10px", m.underTen, fixture.underTen);
  range("contrast failures", m.contrastFailures, fixture.contrastFailures);
  range("brand runs", m.brandLeaves, fixture.brand);
  range("unmeasurable runs", m.unmeasurable, fixture.unmeasurable);
  range("excluded runs", m.excludedLeaves, fixture.excluded);
  range("hard violations", gate.hardViolations.length, fixture.hardViolations);
  if (fixture.worstExact) {
    const exact = m.worst ? m.worst.ratioExact : null;
    if (exact === null) problems.push("no worst pair measured");
    else range("worst ratio", exact, fixture.worstExact);
  }
  return problems;
}

async function runSelftest() {
  const page = await browser.newPage();
  const results = [];
  console.log(
    `self-test: ${SELFTEST_FIXTURES.length} fixtures through measurePage in Chromium ` +
      "(no site, no network):",
  );
  try {
    for (const decl of SELFTEST_FIXTURES) {
      const fixture = { ...FIXTURE_DEFAULTS, ...decl };
      await page.setContent(fixture.html);
      const m = await page.evaluate(measurePage);
      // A Gridiron surface: contrast is hard here, like the surfaces this tool certifies.
      const gate = gateFor("newsroom", m, false);
      const problems = fixtureProblems(fixture, m, gate);
      const worst = m.worst ? `${m.worst.ratioExact.toFixed(3)}:1 ${m.worst.fs}px` : "none";
      console.log(
        [
          fixture.name.padEnd(26),
          `runs ${String(m.leaves).padStart(2)}`,
          `min ${m.minFontSize === null ? "—" : `${m.minFontSize}px`}`.padEnd(7),
          `<10px ${String(m.underTen).padStart(2)}`,
          `contrast ${String(m.contrastFailures).padStart(2)}`,
          `brand ${String(m.brandLeaves).padStart(2)}`,
          `worst ${worst.padEnd(14)}`,
          problems.length ? `MISSED: ${problems.join("; ")}` : "ok",
        ].join("  "),
      );
      results.push({
        name: fixture.name,
        expected: {
          leaves: fixture.leaves,
          minFontSize: fixture.minFontSize,
          underTen: fixture.underTen,
          contrastFailures: fixture.contrastFailures,
          brand: fixture.brand,
          excluded: fixture.excluded,
          worstExact: fixture.worstExact,
          hardViolations: fixture.hardViolations,
        },
        measured: {
          leaves: m.leaves,
          minFontSize: m.minFontSize,
          underTen: m.underTen,
          contrastFailures: m.contrastFailures,
          brandLeaves: m.brandLeaves,
          unmeasurable: m.unmeasurable,
          excludedLeaves: m.excludedLeaves,
          worst: m.worst,
        },
        hardViolations: gate.hardViolations,
        ok: problems.length === 0,
        problems,
      });
    }
  } finally {
    await page.close();
  }

  const bad = results.filter((r) => !r.ok);
  console.log("");
  console.log(
    bad.length === 0
      ? `self-test: ${results.length}/${results.length} fixtures measured as expected.`
      : `self-test: ${bad.length} of ${results.length} fixtures NOT measured as expected: ` +
        bad.map((r) => r.name).join(", "),
  );
  if (opts.json) {
    const payload = {
      plan: "docs/in_progress/UI_TYPE_AND_CONTAINER_PLAN.md §2.7",
      selftest: true,
      generatedAt: new Date().toISOString(),
      fixtures: results,
      failures: bad.map((r) => r.name),
    };
    fs.mkdirSync(path.dirname(path.resolve(opts.json)), { recursive: true });
    fs.writeFileSync(path.resolve(opts.json), JSON.stringify(payload, null, 2) + "\n");
    console.log(`ui_layout_check: JSON written to ${path.resolve(opts.json)}`);
  }
  return bad.length === 0 ? 0 : 4;
}

/* --------------------------------------------------------------------- main */

async function runSite() {
  console.log(
    "legend: brand = near-white text on the element's --team-color / --red background " +
      "(reported, fails only under --strict); unmeasurable = the painted stack cannot be resolved " +
      "(a gradient/image background behind the text, or no opaque layer in the stack).",
  );
  for (const width of opts.widths) {
    await runWidth(width);
  }

  const hard = rows.filter((r) => r.hardViolations.length > 0);
  const advisory = rows.filter((r) => r.advisoryViolations.length > 0);
  const summary = {
    rows: rows.length,
    sidewaysScrollRows: rows.filter((r) => r.overflow > 0).length,
    underTenLeaves: rows.reduce((n, r) => n + r.underTen, 0),
    contrastFailureLeaves: rows.reduce((n, r) => n + r.contrastFailures, 0),
    brandLeaves: rows.reduce((n, r) => n + r.brandLeaves, 0),
    unmeasurableLeaves: rows.reduce((n, r) => n + r.unmeasurable, 0),
    hardViolationRows: hard.length,
    advisoryViolationRows: advisory.length,
    navigationErrors: navigationErrors.length,
    blockedRequests: blockedRequests.length,
    shotsWritten,
  };

  if (blockedRequests.length > 0) {
    console.warn(
      `ui_layout_check: WARNING — blocked ${blockedRequests.length} non-read request(s); ` +
        "the run stayed read-only.",
    );
    for (const b of blockedRequests.slice(0, 10)) console.warn(`  ${b.method} ${b.url}`);
  }

  console.log("");
  console.log(
    `${summary.rows} rows (${opts.surfaces.length} surfaces × ${opts.widths.length} widths): ` +
      `${summary.sidewaysScrollRows} sideways scroll, ` +
      `${summary.underTenLeaves} text runs under 10px, ` +
      `${summary.contrastFailureLeaves} contrast runs under 4.5:1 ` +
      `(${advisory.length} advisory row${advisory.length === 1 ? "" : "s"}, ` +
      `${summary.unmeasurableLeaves} unmeasurable), ` +
      `${summary.brandLeaves} brand-chip runs${opts.strict ? " (hard)" : " (reported)"}, ` +
      `${hard.length} hard violation row${hard.length === 1 ? "" : "s"}.`,
  );
  if (hard.length > 0) {
    console.log("Hard violation rows:");
    for (const r of hard) console.log(`  ${r.width} ${r.surface}: ${r.hardViolations.join("; ")}`);
  }
  if (advisory.length > 0) {
    console.log(`Advisory contrast rows (${opts.strict ? "promoted to hard by --strict" : "not a failure"}):`);
    for (const r of advisory) console.log(`  ${r.width} ${r.surface}: ${r.advisoryViolations.join("; ")}`);
  }
  if (navigationErrors.length > 0) {
    console.log(`Navigation failures: ${navigationErrors.length}`);
    for (const e of navigationErrors) console.log(`  ${e.width} ${e.surface}: ${e.url} — ${e.message}`);
  }

  const payload = {
    plan: "docs/in_progress/UI_TYPE_AND_CONTAINER_PLAN.md §2.7",
    url: opts.url,
    generatedAt: new Date().toISOString(),
    widths: opts.widths,
    surfaces: opts.surfaces,
    strict: opts.strict,
    rows,
    blockedRequests,
    navigationErrors,
    summary,
  };
  if (opts.json) {
    fs.mkdirSync(path.dirname(path.resolve(opts.json)), { recursive: true });
    fs.writeFileSync(path.resolve(opts.json), JSON.stringify(payload, null, 2) + "\n");
    console.log(`ui_layout_check: JSON written to ${path.resolve(opts.json)}`);
  }
  return navigationErrors.length > 0 ? 1 : hard.length > 0 ? 4 : 0;
}

browser = await launchChromium(chromium);
let exitCode;
try {
  exitCode = opts.selftest ? await runSelftest() : await runSite();
} finally {
  await browser.close();
}

// Set the code and let Node flush stdout/stderr naturally: no process.exit() truncation in a pipe.
process.exitCode = exitCode;
