// #press-<id>: one published press conference, shareable (PRESSER_HISTORY_PLAN §2.4, U3; PROJECT_SPEC §5.1/§5.2).
// It reads `GET /api/press/{conference_id}` (server/press_api.py: the `Conference` shape plus the other team's
// presser for the same game) and renders the same room, transcript and labels the podium panel uses — the reading
// surface, so a published presser stays readable after the Game Center's box moves on to the next game. The page
// never writes: one GET on load, and two links out (the archive and the other coach's presser). Shapes:
// types/press.ts.
import { SharedStyles, StateNote } from "../franchise/RosterCapModule";
import { PRESS_CSS } from "../franchise/PressConferencePanel";
import { END_REASON_LABEL, RESULT_LABEL, STATUS_LABEL, Room, Transcript, scoreLine } from "./PressView";
import type { PressDetailResponse, PressStatus } from "../../types/press";
import { usePressData } from "./api";
import "../team/frontOffice.css";

const PAGE_CSS = `
.pv-page { max-width: var(--container-narrow); margin: 0 auto; padding: 30px var(--gutter) 90px; }
.pv-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 22px; padding-bottom: 16px; border-bottom: 2px solid var(--ink); }
.pv-head h1 { margin: 7px 0 9px; font: 700 var(--fs-32) var(--font-sans); letter-spacing: -.03em; }
.pv-page a.fr-btn { display: inline-flex; align-items: center; }
.pc-opponent-note { color: var(--text-muted); font: 600 var(--fs-12) var(--font-sans); }
.pv-state { padding: 26px 0 0; }
.pv-missing { margin: 0 0 16px; color: var(--ink); font: 600 var(--fs-13)/1.5 var(--font-sans); }
@media (max-width: 900px) { .pv-page { padding: 20px 16px 70px; } }
`;

/**
 * The other coach's presser when it was not held (JR, 2026-11-13, M-1095): DECLINED and FAILED read as a
 * sentence about him, not as an internal status tag. A presser still scheduled or in review keeps its pill.
 */
const NO_MEETING: Partial<Record<PressStatus, string>> = {
  DECLINED: "That coach didn't take a meeting.",
  FAILED: "That coach's presser didn't happen.",
};

export default function PressConferencePage({ conferenceId }: { conferenceId: number }) {  const [state] = usePressData<PressDetailResponse>(`/${conferenceId}`);
  const conference = state.status === "ready" ? state.data.conference : null;
  const opponent = state.status === "ready" ? state.data.opponent : null;

  return (
    <main className="pv-page">
      <style href="fr-press" precedence="default">{PRESS_CSS}</style>
      <style href="press-conference" precedence="default">{PAGE_CSS}</style>
      <SharedStyles />

      {conference ? (
        <>
          <header className="pv-head">
            <div>
              <span className="pc-eyebrow">PRESS ROOM · SEASON {conference.season} · WEEK {conference.week}</span>
              <h1>{conference.subject_name}</h1>
              <p className="pc-meta">
                <span>{scoreLine(conference)}</span>
                {conference.result && (
                  <b className={`pc-pill ${conference.result.toLowerCase()}`}>{RESULT_LABEL[conference.result]}</b>
                )}
                <b className="pc-pill closed">{STATUS_LABEL[conference.status]}</b>
                {conference.end_reason && <span>{END_REASON_LABEL[conference.end_reason]}</span>}
                {conference.tier && <span className="pc-tier">{conference.tier}</span>}
              </p>
            </div>
            <a className="fr-btn" href="#press">All pressers</a>
          </header>

          <Room conference={conference} />
          <Transcript conference={conference} autoScroll={false} />

          <section className="pc-links pc-section">
            <h3>This week's press room</h3>
            <p className="pc-opponent">
              <span>Opponent's presser</span>
              {!opponent ? (
                <span>Not on file</span>
              ) : opponent.status === "CLOSED" ? (
                <a className="fr-btn" href={`#press-${opponent.conference_id}`}>Read the other coach's presser</a>
              ) : NO_MEETING[opponent.status] ? (
                <span className="pc-opponent-note">{NO_MEETING[opponent.status]}</span>
              ) : (
                <b className={`pc-pill ${opponent.status.toLowerCase()}`}>{STATUS_LABEL[opponent.status]}</b>
              )}
            </p>
          </section>
        </>
      ) : (
        <section className="pv-state">
          {state.status === "unavailable" ? (
            <p className="pv-missing">This presser isn't on file.</p>
          ) : (
            <StateNote state={state} what="the presser" />
          )}
          <a className="fr-btn" href="#press">All pressers</a>
        </section>
      )}
    </main>
  );
}
