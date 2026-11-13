#!/usr/bin/env node
/**
 * The Press Room's read-only browser walk (PRESSER_HISTORY_PLAN §4; audit-cp M-1050 F1–F4, F6).
 *
 * The archive and the presser page are read surfaces, so their defects are visible ones — an 18-turn published
 * presser used to open scrolled past its own header (F1), a stale `#press?team=ZZZ` said the whole franchise API
 * was missing (F2), a filter-emptied list said the season was empty (F3), and a chosen week was the only week the
 * picker offered (F4). The repo's server tests cannot see any of that; this tool can.
 *
 * It serves a built `Mu_Network/dist` from a throwaway port and answers every `/api/press/**` request from
 * fixtures in this file — no database, no uvicorn, no `:8000`, no write method, no model call. Every request the
 * page makes is a GET and is counted; a non-GET fails the walk.
 *
 *   cd Mu_Network && npx vite build
 *   node tools/press_archive_walk.mjs                      # exits 0 when every check passes
 *   node tools/press_archive_walk.mjs --json out.json      # machine-readable result
 *
 * Playwright is resolved from the repository root (or `NODE_PATH` / `MU_PLAYWRIGHT_NODE_PATH`), the same way
 * `tools/ui_layout_check.mjs` does it; it is never added to `Mu_Network/package.json`.
 *
 * Exit codes: 0 pass, 1 a check failed, 2 `dist` missing or the arguments are wrong, 3 Playwright/Chromium
 * unavailable.
 */
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");

/* ---------------------------------------------------------------- fixtures */

const TEAM = { CAR: "CAR", CHI: "CHI" };

function reporter(name, handle) {
  return { agent_id: `beat_${handle}`, display_name: name, handle: `@${handle}`, role: "BEAT", pool_tier: null };
}

/** An 18-turn published presser: enough that its end is far below a 900 px viewport (the F1 repro). */
function longConference() {
  const turns = [];
  let seq = 1;
  turns.push({ id: 900 + seq, seq: seq++, speaker: "SUBJECT", kind: "OPENING", reporter: null,
    text: "Opening statement: we did not execute well enough in the second half, and that starts with me.",
    reply_to: null, source: "USER", issues: [], on_record: true });
  const names = [reporter("Joe Beat", "joebeat"), reporter("Dana Wire", "danawire"), reporter("Sam Column", "samc")];
  for (let round = 0; round < 8; round += 1) {
    const who = names[round % names.length];
    turns.push({ id: 900 + seq, seq: seq++, speaker: "REPORTER", kind: round === 0 ? "QUESTION" : "FOLLOW_UP",
      reporter: who, text: `Question ${round + 1}: what changed on the third-down plan after the half?`,
      reply_to: null, source: "AGENT", issues: [], on_record: true });
    turns.push({ id: 900 + seq, seq: seq++, speaker: "SUBJECT", kind: "ANSWER", reporter: null,
      text: `Answer ${round + 1}: we tried to get to the check-down faster and it still cost us. ` +
        "The tape will show a handful of plays where the protection did not hold up.",
      reply_to: null, source: "USER", issues: [], on_record: true });
  }
  turns.push({ id: 900 + seq, seq: seq++, speaker: "SUBJECT", kind: "CLOSING", reporter: null,
    text: "That's all, thanks.", reply_to: null, source: "USER", issues: [], on_record: true });
  return {
    id: 933, season: 2026, week: 4, game_id: 4242, team: TEAM.CAR, opponent: TEAM.CHI, result: "L",
    score: "17-24", subject_name: "Dave Canales", controller: "USER", status: "CLOSED",
    end_reason: "SUBJECT_ENDED", tier: "NOTABLE",
    attendees: names.map((n) => ({ ...n, person_key: n.agent_id, questions: 3, passes: 0, hands: 3, picked: 3,
      done: false })),
    turns,
  };
}

function row(id, week, team, opponent, score, result, coach) {
  return { id, season: 2026, week, game_id: 4200 + id, team, opponent, result, score, subject_name: coach,
    end_reason: "SUBJECT_ENDED", tier: "NOTABLE", turns: 12 };
}

const ROWS = [
  row(931, 2, TEAM.CAR, TEAM.CHI, "27-30", "L", "Dave Canales"),
  row(932, 2, TEAM.CHI, TEAM.CAR, "30-27", "W", "Ben Johnson"),
  row(933, 1, TEAM.CAR, TEAM.CHI, "17-24", "L", "Dave Canales"),
];

function archiveBody(params) {
  const week = params.get("week");
  const team = params.get("team");
  const weeks = [2, 1];                                   // the season's own weeks, before the filters (F4)
  const rows = ROWS.filter((r) => (!week || r.week === Number(week)) && (!team || r.team === team));
  return {
    season: 2026,
    week: week ? Number(week) : null,
    team: team || null,
    seasons: [2026, 2025],
    weeks,
    conferences: rows,
    count: rows.length,
  };
}

/* ---- the Game Center's podium panel (JR's answer J3, audit M-1162/M-1123) ---------------------------------- */

/**
 * JR's own presser, still SCHEDULED, so the Game Center offers **Go to the podium** and the panel can open. The
 * other team's presser for the same game was DECLINED: the panel must read that as a sentence, never as a pill.
 */
function podiumConference(status = "SCHEDULED") {
  return {
    id: 951, season: 2026, week: 3, game_id: 5301, team: TEAM.CAR, opponent: TEAM.CHI, result: "W",
    score: "24-17", subject_name: "Dave Canales", controller: "USER", status, end_reason: null, tier: "NOTABLE",
    attendees: [reporter("Joe Beat", "joebeat")], turns: [], hands: [],
  };
}

/** The opponent's presser for the same game, as `PressResponse.opponent_presser` carries it. */
const OPPONENT_DECLINED = { conference_id: 952, status: "DECLINED" };

/** The week's other pressers: one published (a real link), and the two that never happened (a sentence each). */
function historyBody() {
  const other = podiumConference("CLOSED");
  other.id = 953;
  other.subject_name = "Ben Johnson";
  other.team = TEAM.CHI;
  other.opponent = TEAM.CAR;
  other.end_reason = "RAN_OUT";
  const declined = podiumConference("DECLINED");
  declined.id = 954;
  declined.subject_name = "Coach Out West";
  declined.team = "ARI";
  // N1 (audit M-1197): FAILED had no fixture, so its sentence was guarded in source and never rendered.
  const failed = podiumConference("FAILED");
  failed.id = 955;
  failed.subject_name = "Coach No Show";
  failed.team = "SEA";
  return { conferences: [other, declined, failed] };
}

/* ---------------------------------------------------------------- playwright */

function loadPlaywright() {
  const candidates = [process.env.MU_PLAYWRIGHT_NODE_PATH, process.env.NODE_PATH, ROOT / "node_modules",
    path.join(ROOT, "Mu_Network", "node_modules")].filter(Boolean);
  const require = createRequire(import.meta.url);
  for (const candidate of candidates) {
    for (const base of String(candidate).split(path.delimiter)) {
      try {
        return require(path.join(base, "playwright"));
      } catch {
        /* next */
      }
    }
  }
  try {
    return require("playwright");
  } catch {
    return null;
  }
}

/* ---------------------------------------------------------------- static server */

const TYPES = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
  ".png": "image/png", ".woff2": "font/woff2", ".ico": "image/x-icon",
};

function serve(directory) {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    let file = path.join(directory, decodeURIComponent(url.pathname));
    if (!file.startsWith(directory)) file = path.join(directory, "index.html");
    if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(directory, "index.html");
    res.writeHead(200, { "content-type": TYPES[path.extname(file)] || "application/octet-stream" });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

/* ---------------------------------------------------------------- the walk */

async function walk(browser, origin, results, width) {
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  const page = await context.newPage();
  const writes = [];
  const errors = [];
  page.on("console", (msg) => { if (msg.type() === "error") errors.push(msg.text()); });
  page.on("request", (request) => {
    const method = request.method();
    const url = new URL(request.url());
    if (!url.pathname.startsWith("/api/")) return;
    if (method !== "GET") writes.push(`${method} ${url.pathname}`);
  });
  // The Game Center fetches `/press` itself (to offer the podium) and the panel fetches it again on open. In the
  // "raced" mode the first answer has a presser and the second does not — the race the panel's no-presser card
  // defends against — so both copy sites can be reached in one walk.
  let pressMode = "podium";
  let pressCalls = 0;
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const json = (status, body) => route.fulfill({
      status, contentType: "application/json", body: JSON.stringify(body),
    });
    if (url.pathname === "/api/press/archive") {
      if (url.searchParams.get("team") === "ZZZ") return json(404, { detail: "Team 'ZZZ' not found" });
      return json(200, archiveBody(url.searchParams));
    }
    if (url.pathname.startsWith("/api/press/")) {
      const id = Number(url.pathname.split("/").pop());
      if (id === 933) return json(200, { conference: longConference(), opponent: { conference_id: 934, status: "DECLINED" } });
      return json(404, { detail: "Press conference not found" });
    }
    if (url.pathname === "/api/franchise/CAR/press/history") return json(200, historyBody());
    if (url.pathname === "/api/franchise/CAR/press") {
      pressCalls += 1;
      const raced = pressMode === "raced" && pressCalls % 2 === 0;
      return json(200, {
        conference: raced ? null : podiumConference(),
        opponent_presser: OPPONENT_DECLINED,
      });
    }
    return json(404, { detail: "Not Found" });            // every other backend call: the page's soft states
  });

  const check = async (name, ok, detail) => {
    results.push({ width, name, ok: !!ok, detail: detail ?? null });
  };

  /** Load a route and wait for the page's own content (not just the shell). */
  const open = async (hash, ready) => {
    pressCalls = 0;                                        // one page load, one `/press` sequence
    await page.goto(`${origin}/${hash}`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector(ready, { timeout: 15000 });
    await page.waitForTimeout(150);                        // let the effect and layout settle
  };

  // F1: an 18-turn presser opens at the top, with its header in view.
  await open("#press-933", ".pv-head");
  const scrollY = await page.evaluate(() => window.scrollY);
  const head = await page.locator(".pv-head").boundingBox();
  const turns = await page.locator(".pc-turn").count();
  await check("F1 an 18-turn presser loads at scrollY 0", scrollY === 0, { scrollY, turns });
  await check("F1 its header is in view (top >= 0)", head && head.y >= 0 && head.y < 900,
    head ? { top: Math.round(head.y) } : null);
  await check("F1 the transcript really is long (18 turns)", turns === 18, { turns });
  const opponentText = await page.locator(".pc-opponent").innerText();
  await check("an opponent who declined reads as a sentence, not a status tag",
    /didn't take a meeting/i.test(opponentText) && !/DECLINED/i.test(opponentText),
    opponentText.trim().slice(0, 160));

  // F2: a stale team link names the team, not a missing backend.
  await open("#press?team=ZZZ", ".pr-body");
  const bodyZZZ = await page.locator(".pr-body").innerText();
  await check("F2 #press?team=ZZZ names the team", /No team 'ZZZ'/.test(bodyZZZ), bodyZZZ.trim().slice(0, 160));
  await check("F2 it does not blame the franchise API", !/franchise API isn't available/.test(bodyZZZ));
  await check("F2 it offers a way back to all teams",
    (await page.locator(".pr-body a", { hasText: "All teams" }).count()) === 1);

  // F3: a filter-emptied list says so and offers Clear filters.
  await open("#press?team=CAR&week=3", ".pr-body");
  const bodyFiltered = await page.locator(".pr-body").innerText();
  await check("F3 a filtered empty list says the filters did it",
    /No pressers match these filters in 2026/.test(bodyFiltered), bodyFiltered.trim().slice(0, 160));
  await check("F3 it offers Clear filters",
    (await page.locator(".pr-body a", { hasText: "Clear filters" }).count()) === 1);
  await check("F3 it does not say the season is empty",
    !/The press room is empty for this season/.test(bodyFiltered));

  // F4: with a week chosen, the week picker still lists every week of the season.
  await open("#press?week=1", ".pr-row");
  const weekOptions = await page.locator(".pr-controls label", { hasText: "Week" }).locator("option")
    .allInnerTexts();
  await check("F4 the week picker keeps every week with week=1 chosen",
    weekOptions.includes("Week 2") && weekOptions.includes("Week 1"), { weekOptions });

  // J3 (audit M-1162/M-1123): the podium panel reads the same sentence as the presser page, at both its copy
  // sites, and a declined presser in the week's list is never tagged either.
  pressMode = "podium";
  await open("#franchise-game-center?team=CAR", ".gc-podium");
  await page.getByRole("button", { name: "Go to the podium" }).click();
  await page.waitForSelector(".pc-panel .pc-opponent", { timeout: 15000 });
  const panelOpponent = (await page.locator(".pc-panel .pc-opponent").first().innerText()).trim();
  await check("J3 the podium panel's opponent line is a sentence",
    /didn't take a meeting/i.test(panelOpponent) && !/DECLINED/i.test(panelOpponent),
    panelOpponent.slice(0, 160));
  await check("J3 it is not rendered as a status pill",
    (await page.locator(".pc-panel .pc-opponent .pc-pill").count()) === 0);
  const otherTexts = (await page.locator(".pc-panel .pc-link-list small").allInnerTexts()).map((t) => t.trim());
  await check("J3 a declined presser in the week's list is a sentence too",
    otherTexts.some((t) => /didn't take a meeting/i.test(t)) && !otherTexts.some((t) => /DECLINED/i.test(t)),
    { otherTexts });
  await check("J3 a published one in that list keeps its label",
    otherTexts.some((t) => /Published/i.test(t)), { otherTexts });

  // N1 (audit M-1197): in the week's list the sentence is prose, not the row's `.pc-link small` status tag. This
  // reads the RENDERED text, so a `text-transform: uppercase` on the cell fails it, and it renders FAILED too
  // (until now only DECLINED had a fixture, so FAILED's sentence never reached a browser).
  const listNote = async (coach) => {
    const cell = page.locator(".pc-panel .pc-link-list li", { hasText: coach }).locator("small");
    return {
      text: (await cell.innerText()).trim(),
      transform: await cell.evaluate((el) => getComputedStyle(el).textTransform),
    };
  };
  const declinedNote = await listNote("Coach Out West");
  await check("N1 a declined row in the week's list keeps its sentence case",
    declinedNote.text === "That coach didn't take a meeting." && declinedNote.transform === "none", declinedNote);
  const failedNote = await listNote("Coach No Show");
  await check("N1 a failed row renders its sentence too, in sentence case",
    failedNote.text === "That coach's presser didn't happen." && failedNote.transform === "none", failedNote);
  await check("N1 neither list sentence is a status tag",
    !otherTexts.some((t) => /DECLINED|FAILED/.test(t)), { otherTexts });

  // The no-presser card: the presser went away between the Game Center's fetch and the panel's own.
  pressMode = "raced";
  pressCalls = 0;
  await page.reload({ waitUntil: "domcontentloaded" });     // a fresh document on the same route
  await page.waitForSelector(".gc-podium", { timeout: 15000 });
  await page.waitForTimeout(150);
  await page.getByRole("button", { name: "Go to the podium" }).click();
  await page.waitForSelector(".pc-panel .pc-card", { timeout: 15000 });
  const noPresser = (await page.locator(".pc-panel .pc-card").first().innerText()).replace(/\s+/g, " ").trim();
  await check("J3 the no-presser card says what happened instead of naming a status",
    /didn't take a meeting/i.test(noPresser) && !/The opponent's presser is declined/i.test(noPresser),
    noPresser.slice(0, 200));

  // The archive still lists rows and stays inside the viewport.
  await open("#press", ".pr-row");
  const rowCount = await page.locator(".pr-row").count();
  const sideways = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  await check("the archive lists the season's pressers", rowCount === 3, { rowCount });
  await check("no page-level sideways scroll", sideways === 0, { sideways });
  await check("no write method was ever sent", writes.length === 0, { writes });

  await context.close();
  return errors;
}

/* ---------------------------------------------------------------- main */

async function main() {
  const args = process.argv.slice(2);
  let directory = path.join(ROOT, "Mu_Network", "dist");
  let jsonPath = null;
  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === "--dir") directory = path.resolve(args[++i]);
    else if (args[i] === "--json") jsonPath = path.resolve(args[++i]);
    else if (args[i] === "--help" || args[i] === "-h") {
      console.log("usage: node tools/press_archive_walk.mjs [--dir Mu_Network/dist] [--json out.json]");
      return 0;
    } else {
      console.error(`press_archive_walk: unknown argument '${args[i]}'`);
      return 2;
    }
  }
  if (!fs.existsSync(path.join(directory, "index.html"))) {
    console.error(`press_archive_walk: no built site at '${directory}' (run \`npx vite build\` in Mu_Network/)`);
    return 2;
  }
  const playwright = loadPlaywright();
  if (!playwright) {
    console.error("press_archive_walk: `playwright` cannot be resolved. Set MU_PLAYWRIGHT_NODE_PATH to a " +
      "node_modules that has it (and run `npx playwright install chromium`).");
    return 3;
  }

  const server = await serve(directory);
  const origin = `http://127.0.0.1:${server.address().port}`;
  const results = [];
  let errors = [];
  let browser;
  try {
    browser = await playwright.chromium.launch();
    for (const width of [1440, 900]) errors = errors.concat(await walk(browser, origin, results, width));
  } catch (err) {
    console.error(`press_archive_walk: ${err.message}`);
    return 3;
  } finally {
    if (browser) await browser.close();
    server.close();
  }

  const failed = results.filter((r) => !r.ok);
  const payload = { ok: failed.length === 0, checks: results, failed: failed.length,
    consoleErrors: [...new Set(errors)] };
  if (jsonPath) {
    fs.mkdirSync(path.dirname(jsonPath), { recursive: true });
    fs.writeFileSync(jsonPath, `${JSON.stringify(payload, null, 2)}\n`);
  }
  for (const r of results) {
    console.log(`${r.ok ? "PASS" : "FAIL"}  ${r.width}  ${r.name}${r.ok ? "" : `  ${JSON.stringify(r.detail)}`}`);
  }
  console.log(payload.ok ? `\npress_archive_walk: ${results.length} checks passed`
    : `\npress_archive_walk: ${failed.length} of ${results.length} checks FAILED`);
  return payload.ok ? 0 : 1;
}

process.exitCode = await main();
