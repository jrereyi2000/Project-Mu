# Marcus Whitfield — Head coach / GM

**Status:** Stub · 2026-12-11 · spec anchors only; biography `TBD-JR`
**Endpoint:** unlike the players, Whitfield has no RTG phase — his file grows
by invented biography (pre-launch) then lived seasons (2034 onward).

## Frozen / spec anchors

- Bears OC under Ben Johnson, 2028–2033, through Chicago's scoring-peak years
  — JR: "probably still stay as the Bears OC pre-launch" (`FIXED-JR`, soft).
- Carolina head coach **and GM with full control from 2034** (`CANON-SPEC`).
- Character seed from his old-universe GM bio
  (`db/migrations/2026_12_20_marcus_whitfield_full_control.sql`, bio invented
  at JR's request in that timeline): builds around **young, traits-rich
  players and perimeter speed**; accepts **calculated volatility** for a
  higher ceiling; **measured in negotiations, quick to move once the price is
  right**; voice "pragmatic yet ceiling-obsessed", framing moves around
  athleticism, developmental runway and youthful speed.

## To invent with JR (next build)

- Where he grew up, family (parents, spouse/partner, kids), education and
  playing/coaching path to the Bears OC job.
- The mentor who shaped his coaching tree; the firing/failure that made him.
- How he ends up taking Carolina — drafted-him / inherited-him /
  traded-for-him decisions for Crawford, Davis and Franklin live in
  [relationships.md](relationships.md) until JR rules.
- Habits/tells (negotiation style, draft-room tells); the flaw a 17-0 season
  would expose.

## Agreed timeline scaffold (JR, 2026-12-11 — full biography draft presented in chat, write pending)

- Born **March 9, 2004**, Charlotte, NC. Weddington High School quarterback.
- **Stanford quarterback, 4 years (2022–25)** — backup/scout-team QB behind
  real overlaps (McKee, Daniels); mentor Tavita Pritchard.
- **NFL backup, 2 years (2026–27)** — developmental QB3.
- **Coaching:** Stanford GA/analyst 2028, Stanford QB coach 2029, NFL QB
  coach 2030–31, **OC on a record-setting offense 2032–33** — team
  `TBD-SIM`, assigned from the canonical sim's dominant staff in that
  window (not pre-assigned to Chicago; the old "Bears OC 2028–2033" anchor
  above is superseded by this compressed wonderkind timeline).
- **Jan 2034:** Carolina head coach **and GM**, age 29 — youngest head
  coach ever hired (McVay was 30).
- Favorites growing up (`FIXED-JR`): **Cam Newton, Tom Brady, Andrew
  Luck, LaDainian Tomlinson, Troy Polamalu, Darrelle Revis, Calvin
  Johnson** (Brees/Rice removed at JR's direction). Panthers fan (Charlotte).
- Girlfriend: steady — **Jenna Calloway** (draft surname, `INVENTED-DRAFT`),
  Charlotte-based sports psychologist, met at Stanford in class.

## Database insertion (JR decision, 2026-12-11)

**Full donor insertion, deferred to just before the canonical DB start**
and recorded as close-out **P7-08** (`docs/CLOSE_OUT_CHECKLIST.md` §9):
rename a spare free-agent QB donor record in the base save to Marcus
Whitfield (mirror-create donor path), link the DB player row by pgid,
seed his player personality profile with role-link carry-over to his
coach profile at conversion. Trial on a `CAREER-TUNE-*` clone with
`tools.offseason_check` first. Not lore-only, not DB-only — he fully
exists in the database/save before the canonical 2026 league starts.

## Evolution log

- 2026-12-11 — Stub created with spec anchors + GM-bio character seed. No
  personal biography invented yet.
- 2026-12-11 — **Timeline scaffold + insertion decision recorded (JR).**
  Born Mar 9, 2004 (compressed wonderkind timeline supersedes the
  2000/bears-2028–33 framing); Stanford QB / NFL backup / coaching ascent
  as above; 2032–33 OC team `TBD-SIM`; full biography draft presented in
  chat (family, Weddington, Jenna Calloway, favorites as above) awaiting
  JR's go to write. Full donor player insertion decided and deferred to
  just before canonical start (close-out P7-08).
