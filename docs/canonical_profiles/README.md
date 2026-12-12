# Canonical Profiles — the Panthers cornerstones

> Human backstories for the four men Project Mu is built around. The database
> holds their ratings, stats and contracts; **this folder holds who they are** —
> where they come from, who raised them, who they love, and what they carry
> into every season the sim plays. Built interactively with JR (2026-12-11);
> designed to evolve as their lives evolve.

## The four

| Person | Role | File | Status |
|---|---|---|---|
| George Crawford | QB | [george-crawford-qb.md](george-crawford-qb.md) | **Full origin v0.4** — Santa Margarita/Trinity League, generational accuracy (4 INTs in 1,514 HS attempts, 0 as Jr/Sr), undefeated as a junior and senior with every California passing record, two title games with Davis, tri-varsity captain (football/basketball/track, D1 offers all three, chose football), both parents ex-college athletes who met at **USC**, Personality `[3,5,8,4,7,8]` (leading-man layer: decides out loud, "we're good", never wrong about football and regularly wrong about people); recruiting ledger v0.4 (54 reported offers/51 real, the five-month stall, top eight, five officials, 26 Jul 2030 commitment); **college USC**, `FIXED-JR` 2026-12-12 |
| Trey'mane Davis | WR | [treymane-davis-wr.md](treymane-davis-wr.md) | **Full origin v0.4** — Santa Margarita/Trinity League, all-world stats (378–8,620–115), two championship games vs Mater Dei with Crawford, father Terrell Davis (HOF RB), most-famous-player-in-America fame framing, no girlfriend, physical arc to 6'5″/220, Personality `[4,7,8,6,4,7]` current five traits (HYPE_MAN/WORKOUT_FANATIC deferred to future cornerstone >5 expansion); recruiting ledger v0.4 (44 real offers of 46 reported, top eight, five officials, 21 Sep 2028 commitment); **college Ohio State**, `FIXED-JR` 2026-12-12; **freshman NIL ≈$2.42M** (Nike design credit, turned down $1.15M) v0.5 |
| Ka'Von Franklin | HB | [kavon-franklin-hb.md](kavon-franklin-hb.md) | **Full origin v0.15** — Monroe/Neville (District 2-5A) → UL Monroe, 2-star amped stats (6,911 rush/90 TD + 101 rec/1,251/14 CMC hybrid), LSU ghosting (no offer ever), recruiting ledger (six offers ever, one FBS), physical arc 170→185→187→205, Personality `[4,4,5,3,7,9]`; **2028 freshman season played** (14 GP, 3,746 scrimmage yds, 40 TD, first-team All-America, Heisman runner-up, ULM 10–4); **transfers to Oregon** (`FIXED-JR`, 9 Jan 2029 — $1.60M base + $1.0M-capped trigger pool, LSU's $1.70M and Miami's $2.00M refused) under shape v2 |
| Marcus Whitfield | Head coach / GM | [marcus-whitfield-hc.md](marcus-whitfield-hc.md) | **Full origin v0.2** — b. Mar 9, 2004, Charlotte/Weddington QB → Stanford QB '22–25 → NFL backup '26–27 → QB coach '30–31 → OC '32–33 (team `TBD-SIM`) → Carolina HC/GM Jan 2034 at 29, youngest ever; favorites Cam/Brady/Luck/LT/Polamalu/Revis/Megatron; girlfriend Jenna Calloway; Personality `[4,6,7,6,5,8]`; **full donor player insertion deferred to pre-canonical start (close-out P7-08)** |

Plus: [relationships.md](relationships.md) (who means what to whom, updated as
lives change), [timeline.md](timeline.md) (one master clock for all four),
[TEMPLATE.md](TEMPLATE.md) (the shape every file follows), and
[PHONE_LAYER.md](PHONE_LAYER.md) (the college arc's phone:
**MuPhone**, the standalone iPhone 18 simulator, played on PC2 beside
CFB 27 and backed by the `tools/phone_sim` store — the session-based
layer of 2026-12-11 is deprecated, see the file's §Current
implementation).

## Ground rules (JR, 2026-12-11)

1. **The 2034 franchise is completely overwritten.** The old 2026–2036 timeline
   in `madden_2036` / the record book is *not* binding on these men. Their
   eye-popping old numbers (Crawford's 67 TDs, Davis's 2,406 yards) are
   decoration from a discarded universe, not promises the fresh sim must keep.
2. **Frozen anchors — only these:**
   - Marcus Whitfield was the Bears OC (under Ben Johnson) before the canonical
     league launches, and ends up running Carolina.
   - Carolina's history stays broadly similar in shape, and all four converge
     on the Panthers **by the end** — the 2034 takeover era.
   - Before that convergence, everything is invented: hometowns, families,
     colleges, draft paths, early teams. Divorced from Carolina; they *arrive*.
3. **Backstory stops at high-school senior year.** Each player is mapped ad hoc
   into a College Football 27 Road to Glory save as a college freshman.
   College — the choice, the roommate, the girlfriend at distance, the depth
   chart war — is **lived, not pre-written**. These files end where RTG begins,
   with open threads listed for the game to resolve.
4. **Invented people are drafted, not canonised.** Family, partners and friends
   who don't exist in any database are invented whole (names, jobs, histories)
   so JR can react, rename and veto. Nothing invented is canon until JR says so.
5. **Grounded realism.** Real jobs, real money, real towns. Faith, mothers,
   agents, cars and grudges — the texture a beat writer could actually use.
6. **People before plot** (JR, 2026-12-11, after Franklin v0.6). Family and
   friends are people first — flawed, mundane, sometimes absent or unfair,
   with lives that don't orbit the athlete's arc. No seamless thematic
   mirroring: if a detail exists mainly to echo the storyline (a parent's
   injury foreshadowing the son's, the perfect quote at the perfect moment),
   cut it or make it ordinary. Applies folder-wide; Crawford's v0.2 gets the
   same de-seaming pass when JR revisits it. **Detail standard for family
   life** (JR, 2026-12-11, Franklin v0.8): concrete and domestic — specific
   ages and routines (who drilled him at six, who timed him, who cooked
   what on which night, who called the stop), sibling age gaps and numbers
   worn, parents balancing each other (push vs. landing) — lived texture a
   writer could stage, not themes. **Process:** major backstory expansions
   are drafted in chat for JR's approval *before* they are written and
   committed (JR, 2026-12-11).
7. **Profiles evolve; they are not rewritten.** New chapters append as seasons
   are lived/simmed (a dated "Evolution log" per file, mirrored in
   `timeline.md`). A past entry is corrected only with a note saying why.

## Canonical college save (JR, 2026-12-11)

The college segment's save of record is the CFB 27 Dynasty save:

- **Path:** `C:\Users\jrere\iCloudDrive\DYNASTY-MUNIVERSE-AUTOSAVE`
  (WSL on PC-1: `/mnt/c/Users/jrere/iCloudDrive/DYNASTY-MUNIVERSE-AUTOSAVE`)
- **Live phone-layer state** is permanent, not in agent memory:
  `state/<slug>.json` per player (national profile, thread index, open
  threads), the phone-sim store under `state/phone/<player>/`, and
  archived reader snapshots in `state/facts/`. Read those before
  generating anything phone-related; see
  [PHONE_LAYER.md](PHONE_LAYER.md) §Persistence.
- **Read it with** `pipeline/save_reader/cfb_save_reader.mjs`
  (`node pipeline/save_reader/cfb_save_reader.mjs <save> [--out facts.json]`),
  which opens a temp copy read-only — never open the canonical file
  directly. Reader **v2** (2026-12-12) adds per-player card fields (all
  `*Rating` fields, Height inches, Weight decoded +160, dev trait, star
  rating), `games_totals` sums, matched `awards` (annual/all-America/
  weekly PlayerAward rows), `rankings` placements (incl. Heisman), a named
  `team_schedule` with record and bowls, and a Franchise `context`
  (season/week/stage). See [PHONE_LAYER.md](PHONE_LAYER.md) for the
  verified details.
- **State when recorded:** **end of the 2028 season — Week 17 BowlSeason**
  (SeasonInfo 2028 / CurrentYear 2; league schedule 906 of 909 games played
  through the National Championship). Read 2026-12-12 from the canonical
  `DYNASTY-MUNIVERSE-AUTOSAVE` (03:37, after JR's in-game weight fix) and
  from the advanced copy `DYNASTY-TEMP`; both agree on the season.
  **Franklin's freshman season is complete and recorded** in his College
  section: 14 GP, 3,746 scrimmage yards, 40 TDs, first-team All-America and
  Heisman runner-up in the save's own ordering; UL Monroe finished **10–4**
  and lost the Myrtle Beach Bowl 19–7 to Charlotte. The AUTOSAVE re-read
  decodes his weight at **205 lb** (raw 45), confirming the ruling that 205
  governs over the stale 187 listing. **Davis is on Ohio State's
  roster** as a freshman (OVR 93, No. 8, the best-rated receiver in the
  room) after his January-2029 enrolment; **Franklin is at Oregon** as a
  sophomore (OVR 89) with the transfer applied in-game; Crawford is two
  classes behind Davis and is not in the save yet.
  *History:* state was post-2028 Week 1 when first recorded (2026-12-11,
  corrected the same day from a post-2027 note; 2028 matches `timeline.md`,
  where Franklin's UL Monroe freshman season is 2028).

## Status tags

Every fact in these files carries one of these. When in doubt, the tag wins.

| Tag | Meaning |
|---|---|
| `FIXED-JR` | JR decided it in chat. Don't change it without asking. |
| `CANON-SPEC` | In `PROJECT_SPEC.md` / migrations / record book. Binding unless JR overrides (the 2034 overwrite overrides the old stat lines). |
| `INVENTED-DRAFT` | Drafted in this build for JR to rename/veto. Plausible, never yet approved. |
| `TBD-RTG` | Intentionally unwritten — will be decided by living it in CFB 27 Road to Glory. |
| `TBD-JR` | An open question for JR, listed at the end of the person's file. |

## How a file grows

`Origin (birth → HS senior year)` is written once, here. Each file also
carries a **Physical changes** log (JR, 2026-12-11 — storylines include how
each man physically changes: heights/weights by stage, muscle gains,
injury effects; e.g. Franklin 170 lb at his junior-spring camp → 185 →
187 senior year → ~205 by his UL Monroe freshman fall). Then, per life stage,
a new section is appended: **College (CFB 27 RTG)** → **Draft / early league**
→ **Panthers convergence** → **Each season after**. Each appended section gets
a dated log entry; `relationships.md` and `timeline.md` are updated in the
same edit. The College sections are populated live — not pre-written —
through the phone layer in [PHONE_LAYER.md](PHONE_LAYER.md) (MuPhone +
the phone-sim store; the earlier chat sessions are deprecated). The
`personality/` engine (traits, sliders, relationship events) is
a separate system — these profiles are its human source material, not a
replacement for it, and nothing here feeds an engine until JR wires it.

## Source of this build

Interactive session `panthers-canon-profiles` (JR + muse-ember-1.1-free,
2026-12-11). JR decisions recorded in the conversation: folder location,
canon stance, invented-people rule, HS-senior-year endpoint, grounded tone,
Crawford first.
