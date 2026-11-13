// #press shared reading view (PRESSER_HISTORY_PLAN §2.5, U2; PROJECT_SPEC §5.2):
// the transcript, the room, the checker warnings and the presser's labels, moved out of the podium panel so the
// panel, the presser page (`#press-<id>`) and the archive (`#press`) render a turn the same way. The CSS rules stay
// in `franchise/PressConferencePanel.tsx` (`PRESS_CSS`), which is exported so every surface can render them with
// `<style href="fr-press" precedence="default">`; nothing here carries a style of its own.
// Shapes: types/press.ts.
import { useEffect, useRef } from "react";
import type {
  Attendee, CheckIssue, Conference, PressEndReason, PressResult, PressRole, PressStatus, PressTurnKind,
  PressTurnSource, Turn,
} from "../../types/press";

/** The states in which the Game Center offers the podium, and the presser is still JR's to walk. */
export const PODIUM_STATUSES: PressStatus[] = ["SCHEDULED", "LIVE", "REVIEW"];

/**
 * What the reader can do with a presser: `podium` while JR can still walk it, `read` once it is published, and
 * `null` when there is nothing to show (no conference, an AI coach's presser, or a DECLINED / FAILED one — D1).
 */
export function presserMode(c: Conference | null): "podium" | "read" | null {
  if (!c || c.controller !== "USER") return null;
  if (PODIUM_STATUSES.includes(c.status)) return "podium";
  if (c.status === "CLOSED") return "read";
  return null;
}

export const STATUS_LABEL: Record<PressStatus, string> = {
  SCHEDULED: "Scheduled", LIVE: "Live", REVIEW: "In review", CLOSED: "Published", DECLINED: "Declined", FAILED: "Failed",
};
/**
 * The other coach's presser when it was not held (JR, 2026-11-13, M-1095; audit `J3`, M-1162/M-1123): a sentence
 * about that coach, never an internal status tag. It lives here so the presser page, the podium panel's opponent
 * line and its history links read the same words. A presser that is still SCHEDULED, LIVE or REVIEW is a state
 * rather than a refusal and keeps its pill (`STATUS_LABEL`); DECLINED and FAILED say what happened instead.
 */
export const NO_MEETING: Partial<Record<PressStatus, string>> = {
  DECLINED: "That coach didn't take a meeting.",
  FAILED: "That coach's presser didn't happen.",
};

/** The sentence for an opponent's presser that was not held, or `null` for a status that is still a state. */
export function opponentSentence(status: PressStatus | null | undefined): string | null {
  return (status && NO_MEETING[status]) || null;
}

export const END_REASON_LABEL: Record<PressEndReason, string> = {
  RAN_OUT: "Ran out of questions", SUBJECT_ENDED: "The coach ended it", PATIENCE: "Patience ran out",
  CAP: "Hit the question cap", DECLINED: "Declined",
};
export const RESULT_LABEL: Record<PressResult, string> = { W: "Win", L: "Loss", T: "Tie" };
export const ROLE_LABEL: Record<PressRole, string> = { BEAT: "Beat", NATIONAL: "National" };
export const KIND_LABEL: Record<PressTurnKind, string> = {
  OPENING: "Opening", QUESTION: "Question", FOLLOW_UP: "Follow-up", REACT: "Reaction", ANSWER: "Answer",
  NO_COMMENT: "No comment", CLOSING: "Closing", NOTE: "Note",
};
export const SOURCE_LABEL: Record<PressTurnSource, string> = {
  AGENT: "", USER: "Your words", FALLBACK: "Fallback", ENGINE: "Engine note",
};

/** The last turn is a reporter's question while the presser waits for JR's answer. */
export function pendingQuestion(turns: Turn[]): Turn | null {
  const last = [...(turns ?? [])].reverse().find((t) => t.kind !== "NOTE");
  return last && last.speaker === "REPORTER" ? last : null;
}

/** "CAR 24-17 ATL", or "CAR v ATL" before the score is recorded. */
export function scoreLine(c: Conference): string {
  return c.score ? `${c.team} ${c.score} ${c.opponent}` : `${c.team} v ${c.opponent}`;
}

/** The checker's advisory warnings on one turn (`press_facts.check_line` issues). */
export function Issues({ issues }: { issues: CheckIssue[] }) {
  if (!issues || issues.length === 0) return null;
  return (
    <ul className="pc-issues" role="note">
      {issues.map((issue, i) => (
        <li key={`${issue.kind}-${i}`}>
          Checker ({issue.kind.toLowerCase()}): "{issue.claim}" — the record says{" "}
          {issue.recorded === null || issue.recorded === undefined ? "something else" : String(issue.recorded)}.
        </li>
      ))}
    </ul>
  );
}

/** One transcript turn: who spoke, the kind, the off-record flag and the checker's issues. */
export function TurnRow({ turn, subject }: { turn: Turn; subject: string }) {
  const reporter = turn.reporter;
  return (
    <article className={`pc-turn ${turn.speaker.toLowerCase()}${turn.on_record ? "" : " off-record"}`}>
      <header>
        <strong>{turn.speaker === "SUBJECT" ? subject : reporter?.display_name ?? "Reporter"}</strong>
        {turn.speaker === "REPORTER" && reporter && <span>{reporter.handle} · {ROLE_LABEL[reporter.role]}</span>}
        <b className="pc-kind">{KIND_LABEL[turn.kind]}</b>
        {!turn.on_record && <b className="pc-flag">Off the record</b>}
        {SOURCE_LABEL[turn.source] && <span>{SOURCE_LABEL[turn.source]}</span>}
      </header>
      <p>{turn.text}</p>
      <Issues issues={turn.issues} />
    </article>
  );
}

/**
 * A presser's turns in order, scrolled to the newest one as it lands.
 *
 * `autoScroll` defaults on because the podium panel is a scrolling dialog that must follow each new turn. The
 * shareable presser page turns it off: a full page load mounts with the whole transcript already in the document
 * and `scrollIntoView` there would push the masthead, the score line and the pills off the top (PRESSER_HISTORY
 * audit F1). A reading page therefore opens at the top.
 */
export function Transcript({ conference, autoScroll = true }: { conference: Conference; autoScroll?: boolean }) {
  const endRef = useRef<HTMLDivElement | null>(null);
  const turns = [...(conference.turns ?? [])].sort((a, b) => a.seq - b.seq);
  useEffect(() => {
    if (!autoScroll) return;
    endRef.current?.scrollIntoView({ block: "nearest" });
  }, [turns.length, autoScroll]);
  if (turns.length === 0) return <p className="fo-state">No one has spoken yet.</p>;
  return (
    <div className="pc-transcript" aria-label="Transcript">
      {turns.map((t) => <TurnRow key={t.id} turn={t} subject={conference.subject_name} />)}
      <div ref={endRef} />
    </div>
  );
}

/** One reporter in the room. */
export function PersonCard({ attendee }: { attendee: Attendee }) {
  return (
    <article className="pc-person">
      <strong>{attendee.display_name}</strong>
      <small>{attendee.handle} · {ROLE_LABEL[attendee.role]}</small>
      {attendee.role === "NATIONAL" && attendee.pool_tier && <b className="pc-tier">{attendee.pool_tier}</b>}
    </article>
  );
}

/** The presser's cast: everyone seated in the room. */
export function Room({ conference }: { conference: Conference }) {
  const attendees = conference.attendees ?? [];
  return (
    <section className="pc-section">
      <h3>In the room <span>{attendees.length}</span></h3>
      {attendees.length === 0 ? (
        <p className="fo-state">No reporters were cast for this presser.</p>
      ) : (
        <div className="pc-attendees">
          {attendees.map((a) => <PersonCard key={a.agent_id} attendee={a} />)}
        </div>
      )}
    </section>
  );
}
