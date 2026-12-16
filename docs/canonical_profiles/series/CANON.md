# Story canon — the continuity system

**Status:** draft · 2026-12-13 · answers JR's question: *if a chapter
invents a new characteristic, where does it live so later chapters can use
it?*

Short answer: it does **not** exist yet for the book. The bibles hold
current truth, but nothing records *when* a fact entered the story or
stops a later chapter from contradicting it. The phone layer has a
continuity ledger per week; the book needs the same discipline.

## The layers

| Layer | File | Holds | Changes |
|---|---|---|---|
| Facts | `state/facts/*` | what the save says | never (a new read is a new snapshot) |
| Character bibles | `cast/<slug>.md` | current truth: voice, engine, relationships, **Names**, **Continuity log** | append to the log; the body only with JR's approval |
| Chapter delta | `series/<year>/canon/CH<nn>.md` | what this chapter established, in table form | one file per chapter |
| Ledger | `series/<year>/canon/LEDGER.md` | the index of every delta by subject/type — the story's memory | append-only |
| Registry | `cast/REGISTRY.md` | who exists, tier, first/last seen | promotion/exit |
| Phone store | `state/phone/` | the companion artifacts | per week |

The bibles are **current state**; the ledger is **history**. A reader of
chapter 9 checks the ledger for what chapter 4 established, and the bibles
for who the person is now.

## Chapter delta format

`series/<year>/canon/CH<nn>.md`:

```
# Chapter 1 — canon delta

| # | Type | Subject | Fact | Who knows | Status | Note |
|---|---|---|---|---|---|---|
| 1 | object | Franklin / No. 22 | A freshman also wants 22; Franklin keeps it, the freshman takes 24 | the team | resolved | the first locker-room friction |
| 2 | relationship | Davis / a girl | They break up after the opener | inner circle | open | phone: her DMs go quiet |
| 3 | trait | Crawford | He is left-handed; writes and eats left-handed | everyone | active | first shown in the physics lab |
```

**Types:** `trait`, `habit`, `relationship`, `object`, `event`, `promise`,
`feud`, `injury`, `nickname`, `world`, `secret`.

Rules for a delta:
- Only **new or changed** facts. It is not a chapter summary.
- A fact belongs to the **earliest chapter that establishes it**. Later
  chapters reference it; they do not re-establish it.
- Implicit facts count. If the prose shows a character afraid of dogs, that
  is a `trait` even if nobody says it.
- `Who knows` matters: a secret known to two people is a different fact
  from a public one.
- `Status`: `active`, `resolved`, `open`, `superseded`.
- A retcon is a new row with `superseded` on the old one and JR's approval;
  nothing is deleted.

## Process

1. **Canon check (before drafting).** The beat sheet is checked against the
   ledger and the bibles: no scene may contradict an active fact.
2. **Scene drafts.** Each scene ends with a `[canon: ...]` block listing
   what it invented (trait, object, relationship, event, nickname). The
   writer does not decide canonicity; it proposes.
3. **Continuity editor.** Consolidates the blocks into `CH<nn>.md`, removes
   duplicates, flags contradictions, and updates the ledger index.
4. **JR approval.** Approving the chapter approves the delta, or edits it.
   A fact JR strikes is not canon; a fact JR adds is.
5. **Commit.** The delta, the ledger, and the affected bibles' Continuity
   logs (append-only). The bibles' bodies change only when a fact alters
   who the character is (a new fear, a lost relationship), and then only
   with JR's approval.
6. **Phone layer.** The same delta feeds the week's phone artifacts: a
   breakup produces DMs and texts; a number dispute produces a group-chat
   thread. The phone does not invent a fact the chapter did not establish.

## The nicknames (proposal for JR)

Names are `nickname` entries in the ledger and a **Names** section in each
principal's bible. Fan names are plural: each player has a **primary** and
**secondaries**, plus a separate locker-room name and, for some, a number
nickname. There is no "hates" list.

| Character | Primary media/fan | Secondaries | Number | Locker room | Origin |
|---|---|---|---|---|---|
| **Franklin** | **"Deuce"** (level 2 — crowd chant) | **"KF2"** (level 3 — media/merch) | Deuce / KF2 (22/2) | K-Von | The number: 22 in college, 2 in the pros, with the two-star grade as the origin he owns; KF2 is initials + pro number (the CJ2K pattern). He normally goes by Ka'Von; no third name. |
| **Davis** | **"Six"** (level 4 — widely used) | **TD** (fans/media only; FIXED-JR 2026-12-16) | "Six" from 2030 | Trey (never "T") | He wears 8 as a freshman (2029), switches to **6** as a sophomore (2030) because he and Crawford are massive LeBron fans (JR 2026-12-16), and after a scoring run a fan account posts "every time he touches it, it's six." Gated on the performance, not the number alone. |
| **Crawford** | **"Apollo"** (level 5 public, not family) | **"King George"** (level 2 — fan; given by LeBron James in a post during his first Heisman run, USC 2032, contingent on it being played; unacknowledged in public until MVP + Super Bowl in one season); GC10 (level 2 — shorthand) | GC10 (10) | G, later Cap; family: George | A USC locker-room joke after he shadowboxes: "Apollo Creed over here." A sports writer hears it, assumes the god of archery, and writes how fitting it is; the public believes it. The room knows the boxing origin; teammates tell the real story later. Family says George; friends say G. |
| **Whitfield** | — | — | — | Whit | No nickname; the coach goes by Coach or Whit. |

Marked **proposed** until JR approves; Davis's "Six" is a planned gate, not
a current name. Once approved they are `FIXED-JR` in the bibles and the
ledger. **How often each name is used** — and the Apollo correction lore —
is specified in [`NICKNAME_USAGE.md`](NICKNAME_USAGE.md); the prose must
match the level, not use every name everywhere.

## Examples of the kinds of facts this catches

- **Locker-room controversy:** a freshman wants Franklin's No. 22; the room
  picks sides; Franklin keeps it and the freshman takes 24 → `object` +
  `feud`, `who knows: the team`, `status: resolved`.
- **A breakup:** Davis and a girl end it after a game → `relationship`,
  `who knows: inner circle`, `status: open`; the phone shows the quiet.
- **A habit:** Crawford always eats the same pregame meal → `habit`; later
  chapters can use it without re-explaining.
- **A promise:** Tonya makes Franklin promise to call after every game →
  `promise`; a later chapter can break it and the ledger knows.
- **A nickname:** a beat writer coins "Deuce" → `nickname`; the next
  chapter can use it without inventing a second origin.
