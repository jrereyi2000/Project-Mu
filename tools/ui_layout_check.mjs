#!/usr/bin/env node
/*
 * ui_layout_check.mjs — measure the Project Mu network's layout, type floor and text contrast.
 *
 * Plan: docs/in_progress/UI_TYPE_AND_CONTAINER_PLAN.md §2.7 (the measurement tool).
 * This is the hand-run evidence tool for the type-scale work; `tests/test_ui_type_scale.py`
 * is the offline source guard.
 *
 * For every surface × width it prints one row: the document width against the viewport (and
 * the sideways overflow), the smallest font size and how many text leaves are below the 10 px
 * floor, the worst contrast pair (ratio, size, text, selector), and the widest content block.
 *
 * Gate rules, as amended in the plan's "As built (wave 1)" note and U6's review:
 *   - Excluded from contrast: everything inside `.ticker`, disabled controls (`:disabled`,
 *     `[aria-disabled="true"]`), `[aria-hidden="true"]` and their descendants, and leaves whose
 *     effective background cannot be resolved to a solid colour with alpha >= 0.85. Those are
 *     reported as `unmeasurable`, never as failures.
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
 *   4  a hard gate violation (sideways scroll, text under 10 px, or hard-surface contrast)
 *
 * Example:
 *   node tools/ui_layout_check.mjs --url http://127.0.0.1:8000 --widths 2560,1440,1050,900 \
 *     --surfaces all --json /tmp/opencode/ui-type/u6-run.json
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
  -h, --help            print this help

Exit codes: 0 clean, 1 navigation failure, 2 usage error,
            3 playwright unavailable, 4 hard gate violation.`;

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
      default:
        usageError(`unknown argument: ${argv[i]}`);
    }
  }
  if (!/^https?:\/\//i.test(opts.url)) usageError(`--url must be http(s): ${opts.url}`);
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
  const contrast = (a, b) => {
    const l1 = luminance(a);
    const l2 = luminance(b);
    return Math.round(((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)) * 100) / 100;
  };

  // A solid backdrop at alpha >= 0.85, or null when the backdrop is a gradient/image,
  // a semi-transparent paint, or otherwise not resolvable.
  const background = (el) => {
    for (let p = el; p; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.backgroundImage && cs.backgroundImage !== "none") return null;
      const c = parseColor(cs.backgroundColor);
      if (!c) continue;
      if (c.a >= 0.85) return c.rgb;
      if (c.a > 0) return null;
      // alpha 0 paints nothing: keep walking to the ancestor that does.
    }
    const bodyBg = parseColor(getComputedStyle(document.body).backgroundColor);
    return bodyBg && bodyBg.a >= 0.85 ? bodyBg.rgb : null;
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

  const leaves = [];
  for (const el of document.querySelectorAll("body *")) {
    if (el.children.length) continue;
    const tag = el.tagName.toUpperCase();
    if (["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "SVG", "PATH", "DEFS", "LINEARGRADIENT", "STOP"].includes(tag)) {
      continue;
    }
    const text = (el.innerText || "").trim();
    if (text.length < 2) continue;
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") continue;
    if (parseFloat(cs.opacity || "1") < 0.2) continue;
    const fs = parseFloat(cs.fontSize);
    if (!Number.isFinite(fs) || fs <= 0) continue;

    const fg = parseColor(cs.color);
    const bg = fg ? background(el) : null;
    const ratio = fg && bg ? contrast(fg.rgb, bg) : null;
    const excluded = contrastExcluded(el);
    leaves.push({
      fs,
      ratio,
      text: text.slice(0, 60),
      selector: selectorFor(el),
      excluded,
      brand: !excluded && isBrandChip(el, fg, bg),
    });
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

  const small = leaves.filter((l) => l.fs < 10);
  const brand = leaves.filter((l) => l.brand);
  const measured = leaves.filter((l) => !l.excluded && !l.brand && l.ratio !== null);
  const unmeasurable = leaves.filter((l) => !l.excluded && !l.brand && l.ratio === null);
  const low = measured.filter((l) => l.ratio < 4.5);
  const worst = measured.slice().sort((a, b) => a.ratio - b.ratio)[0] || null;

  return {
    viewportWidth,
    docWidth,
    overflow: docWidth - viewportWidth,
    leaves: leaves.length,
    minFontSize: leaves.length ? Math.min(...leaves.map((l) => l.fs)) : null,
    underTen: small.length,
    underTenSample: small.slice(0, 12).map((l) => ({
      fs: l.fs,
      text: l.text,
      selector: l.selector,
    })),
    worst: worst
      ? { ratio: worst.ratio, fs: worst.fs, text: worst.text, selector: worst.selector }
      : null,
    contrastFailures: low.length,
    contrastFailureSample: low
      .slice()
      .sort((a, b) => a.ratio - b.ratio)
      .slice(0, 12)
      .map((l) => ({ ratio: l.ratio, fs: l.fs, text: l.text, selector: l.selector })),
    brandLeaves: brand.length,
    brandSample: brand.slice(0, 12).map((l) => ({
      ratio: l.ratio,
      fs: l.fs,
      text: l.text,
      selector: l.selector,
    })),
    unmeasurable: unmeasurable.length,
    excludedLeaves: leaves.filter((l) => l.excluded).length,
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

    const hardSurface = !ADVISORY.has(surface) || opts.strict;
    const hardViolations = [];
    if (m.overflow > 0) hardViolations.push(`sideways scroll +${m.overflow}px`);
    if (m.underTen > 0) hardViolations.push(`${m.underTen} text leaves under 10px`);
    if (hardSurface && m.contrastFailures > 0) {
      hardViolations.push(`${m.contrastFailures} text leaves under 4.5:1`);
    }
    if (opts.strict && m.brandLeaves > 0) {
      hardViolations.push(`${m.brandLeaves} brand-chip leaves (--strict)`);
    }
    const advisoryViolations = [];
    if (!hardSurface && m.contrastFailures > 0) {
      advisoryViolations.push(`${m.contrastFailures} advisory contrast leaves under 4.5:1`);
    }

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

browser = await launchChromium(chromium);
console.log(
  "legend: brand = near-white text on the element's --team-color / --red background " +
    "(reported, fails only under --strict); unmeasurable = no solid backdrop at alpha >= 0.85.",
);
try {
  for (const width of opts.widths) {
    await runWidth(width);
  }
} finally {
  await browser.close();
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
    `${summary.underTenLeaves} text leaves under 10px, ` +
    `${summary.contrastFailureLeaves} contrast leaves under 4.5:1 ` +
    `(${advisory.length} advisory row${advisory.length === 1 ? "" : "s"}, ` +
    `${summary.unmeasurableLeaves} unmeasurable), ` +
    `${summary.brandLeaves} brand-chip leaves${opts.strict ? " (hard)" : " (reported)"}, ` +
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

// Set the code and let Node flush stdout/stderr naturally: no process.exit() truncation in a pipe.
process.exitCode = navigationErrors.length > 0 ? 1 : hard.length > 0 ? 4 : 0;
