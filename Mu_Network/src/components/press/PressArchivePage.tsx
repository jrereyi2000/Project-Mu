// #press: the Press Room archive (PRESSER_HISTORY_PLAN §2.3, U3; PROJECT_SPEC §5.1/§5.2). Every CLOSED press
// conference of a season, newest week first, browsable by season, week and team over `GET /api/press/archive`
// (server/press_api.py). The filters live in the hash (#press?season=2026&week=1&team=CAR) so a filtered view can
// be linked, the way the Record Book does it; a filter left at its default is left out of the hash. Each row is one
// link to the shareable presser page (`#press-<id>`). The transcript/room/labels and their rules come from the
// shared view (`PressView.tsx`) and the panel's exported `PRESS_CSS`, so a row here and a presser page agree.
// Shapes: types/press.ts.
import { StateNote, SharedStyles } from "../franchise/RosterCapModule";
import { PRESS_CSS } from "../franchise/PressConferencePanel";
import { END_REASON_LABEL, RESULT_LABEL, STATUS_LABEL } from "./PressView";
import { displayAbbr } from "../../types/franchiseMarket";
import type { PressArchiveResponse, PressArchiveRow } from "../../types/press";
import { usePressData } from "./api";
import "../team/frontOffice.css";

type Params = { season: number | null; week: number | null; team: string };

/** `#press?season=2026&week=1&team=CAR`'s query (without the leading "#press") as the three filters. */
function parseQuery(query: string): Params {
  const q = new URLSearchParams(query.replace(/^\?/, ""));
  const number = (value: string | null) => (value && /^\d+$/.test(value) ? Number(value) : null);
  return {
    season: number(q.get("season")),
    week: number(q.get("week")),
    team: (q.get("team") || "").toUpperCase(),
  };
}

/** The archive's hash; an unset or default filter is omitted, so a plain season is `#press`. */
function toHash(p: Params): string {
  const q = new URLSearchParams();
  if (p.season !== null) q.set("season", String(p.season));
  if (p.week !== null) q.set("week", String(p.week));
  if (p.team) q.set("team", p.team);
  const s = q.toString();
  return s ? `#press?${s}` : "#press";
}

/** "CAR 27-30 CHI", or "CAR v CHI" before the result is recorded (the panel's `scoreLine` fallback). */
function gameLine(row: PressArchiveRow): string {
  if (!row.opponent) return displayAbbr(row.team);
  return `${displayAbbr(row.team)}${row.score ? ` ${row.score} ` : " v "}${displayAbbr(row.opponent)}`;
}

/**
 * The archive 404 for a team it does not know (`press_api.team_row`'s `Team 'ZZZ' not found`). A stale or mistyped
 * `#press?team=ZZZ` says that, with a way back to every team; only a 404 that is *not* this means the press API
 * itself is missing, which `StateNote` still reports (audit F2).
 */
const UNKNOWN_TEAM = /^Team '.*' not found/;

const ARCHIVE_CSS = `
.pr-page { max-width: none; padding: 0 0 90px; }
.pr-masthead { min-height: 210px; padding: 44px var(--gutter); display: flex; align-items: center; color: var(--white); background-color: var(--charcoal); background-image: linear-gradient(110deg, transparent 0 63%, #e318372b 63% 64%, transparent 64%); }
.pr-masthead > div { width: 100%; max-width: var(--container); margin: auto; }
.pr-masthead span { color: #ff526a; font: 700 var(--fs-10) var(--font-mono); letter-spacing: .14em; text-transform: uppercase; }
.pr-masthead h1 { margin: 8px 0 10px; font-size: clamp(var(--fs-40), 5vw, var(--fs-64)); line-height: .9; letter-spacing: -.055em; text-transform: uppercase; }
.pr-masthead p { margin: 0; color: #aaaeb5; font-size: var(--fs-11); }
.pr-controls { max-width: var(--container); margin: -24px auto 0; position: relative; z-index: 2; padding: 14px 18px; display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; background: var(--white); box-shadow: 0 12px 32px #11111110; }
.pr-controls label { display: flex; align-items: center; gap: 7px; color: var(--text-muted); font: 700 var(--fs-10) var(--font-mono); letter-spacing: .06em; text-transform: uppercase; }
.pr-controls select { height: 30px; max-width: 100%; padding: 0 10px; border: 1px solid var(--gray-300); background: var(--white); color: var(--ink); font: 600 var(--fs-10) var(--font-mono); }
.pr-count { margin-left: auto; color: var(--text-muted); font: 600 var(--fs-10) var(--font-mono); letter-spacing: .06em; text-transform: uppercase; }
.pr-body { max-width: var(--container); margin: 30px auto 0; padding: 0 18px; }
.pr-week + .pr-week { margin-top: 28px; }
.pr-week h2 { margin: 0 0 8px; display: flex; align-items: baseline; gap: 8px; font-size: var(--fs-14); letter-spacing: -.01em; text-transform: uppercase; }
.pr-week h2 span { color: var(--text-muted); font: 700 var(--fs-10) var(--font-mono); letter-spacing: .06em; }
.pr-table-wrap { overflow-x: auto; background: var(--white); }
.pr-table { min-width: 720px; }
.pr-head, .pr-row { display: grid; grid-template-columns: 54px 68px minmax(140px, 1.4fr) minmax(150px, 1.3fr) 84px minmax(150px, 1fr); gap: 8px 12px; align-items: center; padding: 10px 14px; }
.pr-head { color: var(--text-muted); font: 700 var(--fs-10) var(--font-mono); letter-spacing: .08em; text-transform: uppercase; border-bottom: 2px solid var(--ink); }
.pr-row { color: var(--ink); font-size: var(--fs-12); border-bottom: 1px solid var(--gray-100); }
.pr-row:hover { background: #f5f4f1; }
.pr-row:focus-visible { outline: 2px solid var(--ink); outline-offset: -2px; }
.pr-num { color: var(--text-muted); font: 700 var(--fs-11) var(--font-mono); }
.pr-team { font: 700 var(--fs-12) var(--font-mono); }
.pr-coach { font-weight: 650; }
.pr-game { font: 600 var(--fs-12) var(--font-mono); }
.pr-published { display: flex; flex-direction: column; align-items: flex-start; gap: 3px; }
.pr-published small { color: var(--text-muted); font: 600 var(--fs-10) var(--font-mono); text-transform: uppercase; }
.pr-empty { padding: 40px 0; color: var(--text-muted); font: 600 var(--fs-11) var(--font-mono); }
.pr-clear { color: var(--ink); font: 700 var(--fs-10) var(--font-mono); letter-spacing: .06em; text-transform: uppercase; text-decoration: underline; }
@media (max-width: 900px) { .pr-masthead { padding: 32px 20px; } .pr-controls, .pr-body { padding-left: 12px; padding-right: 12px; } .pr-count { margin-left: 0; } }
`;

export default function PressArchivePage({ query, teams }: { query: string; teams: { name: string; abbr: string }[] }) {
  const params = parseQuery(query);
  const search = new URLSearchParams();
  if (params.season !== null) search.set("season", String(params.season));
  if (params.week !== null) search.set("week", String(params.week));
  if (params.team) search.set("team", params.team);
  const suffix = search.toString();
  const [state] = usePressData<PressArchiveResponse>(`/archive${suffix ? `?${suffix}` : ""}`);

  const data = state.status === "ready" ? state.data : null;
  const season = params.season ?? data?.season ?? null;

  const set = (patch: Partial<Params>) => {
    const next = { ...params, ...patch };
    // The season the API answers with when the hash names none is the league's default: leave it out again, so a
    // plain `#press` keeps following the current season and a linked `#press?season=2025` stays pinned.
    if (next.season !== null && next.season === data?.season && params.season === null) next.season = null;
    window.location.hash = toHash(next);
  };

  // The weeks on offer are the season's own list from the API (`weeks`, computed before the week/team filters), plus
  // the one already chosen, so a week filter never narrows the picker to itself (audit F4). A server that predates
  // `weeks` falls back to the rows it did return, so a page opened against an old process keeps working.
  const weekChoices = data?.weeks ?? (data?.conferences ?? []).map((r) => r.week);
  const weeks = Array.from(new Set([
    ...weekChoices,
    ...(params.week !== null ? [params.week] : []),
  ])).sort((a, b) => b - a);
  const seasons = Array.from(new Set([
    ...(data?.seasons ?? []),
    ...(season !== null ? [season] : []),
  ])).sort((a, b) => b - a);

  const byWeek = new Map<number, PressArchiveRow[]>();
  for (const row of data?.conferences ?? []) {
    const rows = byWeek.get(row.week) ?? [];
    rows.push(row);
    byWeek.set(row.week, rows);
  }
  const weekGroups = [...byWeek.entries()].sort((a, b) => b[0] - a[0]);
  const teamOptions = [...teams].sort((a, b) => displayAbbr(a.abbr).localeCompare(displayAbbr(b.abbr)));
  // A 404 that names a team (audit F2) is the link's own mistake, not a missing backend; and an empty list is the
  // filters' doing whenever a week or team is chosen (audit F3).
  const unknownTeam = state.status === "unavailable" && !!params.team && UNKNOWN_TEAM.test(state.detail ?? "");
  const filtered = params.week !== null || !!params.team;

  return (
    <main className="pr-page">
      <style href="fr-press" precedence="default">{PRESS_CSS}</style>
      <style href="press-archive" precedence="default">{ARCHIVE_CSS}</style>
      <SharedStyles />

      <section className="pr-masthead">
        <div>
          <span>Press room</span>
          <h1>The Press Room</h1>
          <p>
            {season ? `Season ${season}` : "Every season"} · every published postgame press conference, newest week first
          </p>
        </div>
      </section>

      <section className="pr-controls" aria-label="Archive filters">
        <label>
          Season
          <select
            value={season === null ? "" : String(season)}
            onChange={(e) => { if (e.target.value) set({ season: Number(e.target.value), week: null }); }}
          >
            {season === null && <option value="">—</option>}
            {seasons.map((s) => <option key={s} value={String(s)}>{s}</option>)}
          </select>
        </label>
        <label>
          Week
          <select
            value={params.week === null ? "" : String(params.week)}
            onChange={(e) => set({ week: e.target.value ? Number(e.target.value) : null })}
          >
            <option value="">All weeks</option>
            {weeks.map((w) => <option key={w} value={String(w)}>Week {w}</option>)}
          </select>
        </label>
        <label>
          Team
          <select value={params.team} onChange={(e) => set({ team: e.target.value })}>
            <option value="">All teams</option>
            {teamOptions.map((t) => (
              <option key={t.abbr} value={t.abbr.toUpperCase()}>{displayAbbr(t.abbr)}</option>
            ))}
          </select>
        </label>
        {data && <span className="pr-count">{data.count} presser{data.count === 1 ? "" : "s"}</span>}
      </section>

      <section className="pr-body">
        {state.status !== "ready" && !unknownTeam && <StateNote state={state} what="the press room" />}
        {unknownTeam && (
          <p className="pr-empty">
            No team '{params.team}' — showing nothing.{" "}
            <a className="pr-clear" href={toHash({ ...params, team: "" })}>All teams</a>
          </p>
        )}
        {state.status === "ready" && weekGroups.length === 0 && (filtered ? (
          <p className="pr-empty">
            No pressers match these filters in {season ?? "this season"}.{" "}
            <a className="pr-clear" href={toHash({ ...params, week: null, team: "" })}>Clear filters</a>
          </p>
        ) : (
          <p className="pr-empty">The press room is empty for this season.</p>
        ))}
        {weekGroups.map(([week, rows]) => (
          <section className="pr-week" key={week}>
            <h2>Week {week} <span>· {rows.length} presser{rows.length === 1 ? "" : "s"}</span></h2>
            <div className="pr-table-wrap">
              <div className="pr-table">
                <div className="pr-head">
                  <span>Week</span><span>Team</span><span>Coach</span><span>Game</span><span>Result</span><span>Published</span>
                </div>
                {rows.map((row) => (
                  <a className="pr-row" href={`#press-${row.id}`} key={row.id}>
                    <span className="pr-num">{row.week}</span>
                    <span className="pr-team">{displayAbbr(row.team)}</span>
                    <span className="pr-coach">{row.subject_name}</span>
                    <span className="pr-game">{gameLine(row)}</span>
                    <span>{row.result ? RESULT_LABEL[row.result] : "—"}</span>
                    <span className="pr-published">
                      <b className="pc-pill closed">{STATUS_LABEL.CLOSED}</b>
                      <small>{END_REASON_LABEL[row.end_reason]}</small>
                    </span>
                  </a>
                ))}
              </div>
            </div>
          </section>
        ))}
      </section>
    </main>
  );
}
