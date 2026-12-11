# Marcus Whitfield — Head coach / GM

**Status:** Full origin draft v0.2 · 2026-12-11 · JR-approved in chat before commit
**Endpoint:** January 2034 hiring by Carolina. Unlike the players he has no
RTG phase of his own — his file grows by invented biography (pre-2034) then
lived seasons. Names/jobs/stats are `INVENTED-DRAFT` unless tagged
`FIXED-JR`; the 2032–33 OC team is `TBD-SIM` (assigned from the canonical
sim's dominant staff in that window — deliberately not pre-assigned).

## Snapshot

- Born: **March 9, 2004** (`FIXED-JR`), Charlotte, North Carolina
- Hired as Carolina head coach **and GM in January 2034, age 29** — the
  youngest head coach ever hired (Sean McVay was 30) (`FIXED-JR` shape)
- School: **Weddington High School (Warriors)**, Matthews/Charlotte —
  quarterback, multi-year starter (`FIXED-JR` school, JR 2026-12-11)
- College: **Stanford, quarterback, 4 years (2022–25)** — scout-team/
  backup behind Tanner McKee and Ashton Daniels; never starts a game
  (`FIXED-JR` shape; real-room overlap handled in Origin)
- Playing career after: **NFL backup, 2 years (2026–27)**, then straight
  into coaching (`FIXED-JR` shape; draft team texture `INVENTED-DRAFT`)
- Coaching ascent: Stanford GA 2028 → Stanford QB coach 2029 → NFL QB
  coach 2030–31 → **offensive coordinator on a record-setting offense
  2032–33** (team `TBD-SIM`) → Carolina HC/GM 2034
- Family in one line: Charlotte banking-and-schoolhouse parents who are
  twenty minutes away when Carolina calls; younger sister Claire,
  Stanford '27; steady girlfriend Jenna Calloway, a Charlotte sports
  psychologist he met in a Stanford classroom.
- Favorites growing up (`FIXED-JR`, JR 2026-12-11): **Panthers** fan.
  Players: **Cam Newton** (the Charlotte QB lineage — Independence to
  Auburn to Carolina — that Whitfield grew up inside), **Tom Brady**
  (preparation and accuracy as a way of life), **Andrew Luck** (the
  Stanford ideal he measured himself against), **LaDainian Tomlinson**,
  **Troy Polamalu**, **Darrelle Revis**, **Calvin Johnson** (the
  transcendent non-QBs whose games prefigure the offense he builds:
  versatility, chaos, isolation, dominance).
- Character seed (spec-canon, retained): builds around **young,
  traits-rich players and perimeter speed**; accepts **calculated
  volatility** for a higher ceiling; **measured in negotiations, quick
  to move once the price is right**; voice "pragmatic yet
  ceiling-obsessed," framing moves around athleticism, developmental
  runway and youthful speed (`2026_12_20_marcus_whitfield_full_control.sql`
  voice, carried from the stub).

## Personality (JR-approved shape 2026-12-11 — mapped to the `personality/` system)

Sliders are `(temperament, sociability, confidence, openness, warmth, drive)`,
each 0–10, validated total 24–36. Traits from
`newsroom/config/persona_traits.json` with coach-role eligibility checked,
max two per category, conflicts checked. Catalogue effects for the traits
picked here are 0.0/empty — character material only, no hidden mechanics.

**Sliders: `[4, 6, 7, 6, 5, 8]` = 36.**

| Slider | Value | Reading |
|---|---|---|
| Temperament | 4 | Calm-leaning: even in the huddle and the draft room; frustration goes into staffing changes, not volume. |
| Sociability | 6 | Socially fluent — recruiting rooms, locker rooms, and owner meetings are his native languages, in ascending order of difficulty. |
| Confidence | 7 | Sure without brashness: states a judgment, prices it, moves. |
| Openness | 6 | Experimental offense, conservative about people: new schemes gladly, new *decisions* only with evidence. |
| Warmth | 5 | Players'-coach warmth without sentimentality: protective in public, unsparing in private. |
| Drive | 8 | Wonderkind engine: the Stanford scout-team kid who out-prepared starters, now out-preparing staffs. |

**Traits (5, conflicts clear; categories football_mind 1 / teaching 2 /
ambition 1 / media 1):**

- **SCHEME_NERD** *(football_mind)* — credits and blames the plan; explains
  how a design created or took away openings. The OC trait.
- **QB_WHISPERER** *(teaching)* — sees the game through the quarterback's
  eyes and his development. The ex-QB coach's trait, and the core of his
  reputation with front offices.
- **PLAYERS_COACH** *(teaching)* — protects his players in public, fixes
  things in private. Second teaching slot, category-legal.
- **LEGACY_BUILDER** *(ambition)* — records and history: a man consciously
  rewriting the youngest-ever line intends to be remembered for *how* he
  built, not only that he arrived first.
- **MEASURED** *(media)* — states a judgment only as far as the evidence
  goes. The negotiation voice in trait form.

Deferred, not rejected (JR roadmap, 2026-12-11): `MENTOR`,
`YOUTH_DEVELOPER`, `WORKOUT_FANATIC` are the first additions when
cornerstone trait-cap expansion beyond five is built. Nothing in this
profile is "deliberately not picked" — it is sequenced.

### What that feels like, day to day

- **Social life:** a coaching-tree man. The inner circle is Pritchard
  (Stanford mentor), the staffs he has worked on, and his own players —
  in roughly that order of candor. Charlotte family dinners remain the
  social centre of gravity; his parents are twenty minutes away and
  the Sunday table has not cared that he became famous. With players he
  is the coach who remembers the practice-squad quarterback's name and
  his kid's birthday and then cuts a meeting short because the tape
  is waiting.
- **Interests:** film and scheme diagrams are recreation as much as work
  (the Stanford scout-team kid never actually stopped); building the
  small statistical models college programs now hire analysts for —
  he was coding play-value trackers as a GA before it had a budget
  line; Panthers games with his father when the calendar allows;
  Stanford football on autumn Saturdays, watched the way alumni
  watch, which is to say critically and with the remote in hand.
- **Romantic life:** steady girlfriend **Jenna Calloway** (draft surname,
  `INVENTED-DRAFT` — JR fixes the name): Charlotte-based sports
  psychologist, met in a Stanford classroom as undergraduates, together
  through the NFL-backup years, the Stanford GA/QB-coach years back in
  Palo Alto, and the itinerant QB-coach/OC years on the road. She built
  her practice in Charlotte and stayed; the January 2034 homecoming
  hiring also ends a years-long commuter arrangement. She is the only
  person who has known him since before the résumé existed, and the
  only professional backstage access his life allows — which, given
  her profession, both of them find a little funny.
- **In a new room:** he listens first, prices second, moves third —
  the measured negotiator as a social fact, not a slogan. Players
  meet the warmth; owners meet the arithmetic; the press gets the
  short, evidence-bounded version and learns not to ask twice.

## Origin — birth to January 2034

### Where he grew up

Charlotte, in a Weddington/Matthews house where Panthers Sundays were
liturgy and Stanford Saturdays became a second one after he enrolled.
Marcus was the patient kid — the one who organized the cul-de-sac
games, kept the scorebook nobody asked him to keep, and was bored
everywhere except inside a system he could study. His parents raised
three adults' worth of expectations into one child and a younger
sister, and the household ran on the unglamorous machinery of good
schools, printed calendars, and both parents' full attention — the
resourcefulness of the Whitfield house was competence, not struggle,
and Marcus grew up assuming preparation was simply what people did.

### Parents & sister

- **Father — James Whitfield** (`INVENTED-DRAFT` name). Charlotte
  banking/logistics executive; played high-school football, no further,
  and has told the story exactly that flatly for twenty years. He is
  the source of the measured-quick negotiation pattern (a man who
  prices everything once, correctly, and then moves) and of the
  household's Sunday habit: Panthers games, volume up, the scout-team
  kid taking notes in the recliner next to him from age ten.
- **Mother — Ellen Whitfield** (`INVENTED-DRAFT` name). School
  administrator; the academic standard in the house (4.0 was a
  Whitfield family expectation long before it was a recruiting
  headline) and, with a son now famous, the manager of the fame
  logistics for the whole family — the appearance calendar, the
  reporter requests, the privacy engineering. She had Marcus charting
  his own Weddington practices before any coach asked him to, which
  is where the film-rat reputation actually starts.
- **Sister — Claire Whitfield** (`INVENTED-DRAFT` name). Younger,
  Stanford class of 2027: the sibling who got to be a Stanford student
  in the ordinary way her brother never did, and the family member
  most likely to be receiving texts during a Stanford broadcast that
  begin "your brother's offense would never—". She is the household's
  connective tissue to Palo Alto and, on the record, its funniest
  member.

### Weddington (high school)

Weddington (Warriors) is a real Charlotte-metro football power, and
Marcus was its quarterback: a multi-year starter whose reputation in
North Carolina recruiting circles was *processor* before it was
*prospect* — the kid defenses hated because the ball came out on time
to the right player, every snap, for three seasons. Draft placeholder
lines (`INVENTED-DRAFT`, RTG-scale): Jr — 2,142 pass yards, 26 TDs,
6 INTs, plus a rushing score or three a month; Sr — 2,864 yards,
34 TDs, 4 INTs, first-team all-state, the county's offensive player
of the year twice and its quarterback of the year three times if you
count the local papers' generosity. College recruiters graded him a
clean developmental scholarship quarterback: smart, accurate, not an
elite arm, body still to come. Stanford's offer — the one he wanted
since he started charting games at ten — arrived in his junior spring,
and the family's only serious conversation about it was about the
*other* schools in the pile. There weren't many. There didn't need
to be.

### Stanford (2022–25): the invisible apprenticeship

He enrolls fall 2022 into a room anchored by **Tanner McKee** (2022–23)
and then **Ashton Daniels** (2024–25), with Jack West's ghost in the
depth chart behind them — a fourth scholarship quarterback who
redshirts the culture, runs scout team like a starter, and makes both
starters better in practice while never starting a game
(`FIXED-JR` shape; real-room overlap as drafted with JR). Career
college line, for the record and approximately nothing else: a handful
of mop-up attempts across four years, one touchdown pass in a blowout
against an FCS opponent that the Stanford student section remembers
and the national record does not. The asset is the reputation inside
the building: quarterbacks coach Tavita Pritchard tells recruits
about the scout-team kid who knew the whole offense, including the
parts he wasn't supposed to be running yet. Marcus graduates in 2025
with a degree, no draft stock to speak of, and a mentor whose tree he
is about to climb at speed.

### NFL backup (2026–27)

Drafted nowhere, signed everywhere briefly: the workout-tour spring of
2026 ends with a developmental QB3/practice-squad deal — drafted team
texture `INVENTED-DRAFT` (**Carolina Panthers**, hometown camp, final
cuts in year two at 23) — two seasons of kneel-downs, scout team, and
a back-row seat in a pro quarterback room. It matters later for exactly
one reason, which his future players will hear in his voice: *he has
been the kid in the room whose job was to be ready and never needed.*
Rooms get built accordingly.

### Coaching ascent (2028–33) and the Carolina hire

- **2028:** Stanford graduate assistant / offensive analyst under
  Pritchard, age 24. The tree reclaims him immediately, as trees do
  with their best scout-team quarterbacks.
- **2029:** Stanford assistant QB coach, 25 — youngest coach on the
  staff, and Daniels's personal coach into a career year.
- **2030–31:** NFL QB coach, 26–27 (team `TBD-SIM`, presumably the
  staff he follows into the OC job). Two years in the league's
  quarterback rooms, running the meeting as much as the drill.
- **2032–33:** Offensive coordinator, 28–29, on a **record-setting
  offense** — two peak seasons, reputation made, play-calling shared
  with/under the head coach (draft texture: the head coach retains
  the marquee calls; the *system* — personnel packaging, perimeter
  speed, developmental runway — is visibly Whitfield's). The staff
  is assigned by the canonical sim's dominant team in that window
  (`TBD-SIM`, JR decision 2026-12-11) — whoever is setting records
  in 2032–33 gets him, and his Carolina bio is written then.
- **January 2034:** Carolina hires him as head coach **and GM** at 29,
  the youngest head coach ever hired, succeeding the post-2033
  Panthers regime. The Charlotte kid comes home to full control —
  headset and personnel department — twenty minutes from the house
  he grew up in. The compressed timeline is the point: by the time
  his players arrive (Davis and Franklin at 21–22 in his first
  draft class, Crawford two years later), he is barely older than
  them, and everybody in the building knows it.

### Physical changes (`INVENTED-DRAFT` placeholders; every canonical file carries one)

| When | Listing | Note |
|---|---|---|
| HS senior | 6'2″, 195 lb | The processor quarterback; arm ordinary, timing elite. |
| Stanford senior (2025) | 6'3″, 212 lb | Scout-team body, starter's build — the room notices before the depth chart does. |
| NFL backup (2026–27) | 6'3″, 218 lb | Pro body by camp two; still never needed on Sunday. |
| Coach (2034) | 6'3″, ~215 lb | Keeps the body the way he keeps everything: scheduled. |

### Database insertion — full donor, deferred to pre-start (JR decision)

Whitfield **fully exists in the database/save as a player** before the
canonical 2026 league starts: full donor insertion (spare free-agent QB
record renamed to Marcus Whitfield in the base save via the mirror-create
donor path, DB player row linked by pgid, player personality profile
seeded with role-link carry-over to his coach profile at conversion),
trials on `CAREER-TUNE-*` clones with `tools.offseason_check` first.
Recorded as close-out **P7-08** in `docs/CLOSE_OUT_CHECKLIST.md` §9
(JR decision 2026-12-11). Not lore-only, not DB-only.

### Open threads at the hire (all future/sim-decided unless `FIXED-JR`)

- The 2032–33 OC staff's identity (`TBD-SIM`) and thus the exact
  record-setting seasons in his coach bio.
- Jenna Calloway and the Charlotte practice as the homecoming
  equilibrium is renegotiated by a 29-year-old head coach's calendar.
- The peer-age problem, stated plainly: he will draft men two years
  younger than himself, and the youngest-ever label will be the first
  thing every opponent's media room reaches for. Circumstances, not
  a flaw thesis (JR ruling, folder-wide).

## Evolution log

- 2026-12-11 — Stub created with spec anchors + GM-bio character seed.
- 2026-12-11 — **Timeline scaffold recorded (JR):** first scaffold had
  born 2000, Stanford 2018–21, NFL backup 2022–23, Bears OC 2028–33;
  superseded same day by the compressed wonderkind timeline below
  (born 2004, OC only 2032–33, team `TBD-SIM`).
- 2026-12-11 — **v0.2: full origin (JR-approved in chat before commit).**
  Birth year reframed at JR's steer to **2004** (youngest-ever hire at
  29 edging McVay's 30; 2005 was the alternative, kept in reserve):
  Weddington HS QB (not Independence — corrected at JR's direction),
  Stanford QB 2022–25 behind McKee/Daniels under Pritchard, NFL backup
  2026–27 (Panthers draft texture), Stanford GA/QB coach 2028–29, NFL
  QB coach 2030–31, OC on a record-setting offense 2032–33 with team
  `TBD-SIM` (JR: assign from the sim's dominant staff in that window —
  the old Bears-OC-2028–33 anchor is superseded). Favorites corrected
  at JR's direction: Cam Newton, Tom Brady, Andrew Luck, LaDainian
  Tomlinson, Troy Polamalu, Darrelle Revis, Calvin Johnson (Brees and
  Rice removed); Panthers fan. Girlfriend **Jenna Calloway** (draft
  surname): Charlotte sports psychologist, met at Stanford in class
  (JR shape). Personality sliders `[4,6,7,6,5,8]`; traits SCHEME_NERD /
  QB_WHISPERER / PLAYERS_COACH / LEGACY_BUILDER / MEASURED, effects 0.0
  (Mentor/Youth Developer/Workout Fanatic deferred to the future >5
  cornerstone expansion). Full donor player insertion decided (JR) and
  deferred to just before canonical start — close-out P7-08.

## JR open questions

1. James / Ellen / Claire Whitfield — names and the Charlotte
   banking-plus-schoolhouse texture right, or recast?
2. Jenna Calloway (surname draft) and the Stanford-classroom meeting —
   keep?
3. Panthers as the 2026–27 backup team (draft texture) — keep, or move
   the UDFA landing when the sim's 2026 QB rooms are known?
4. Sliders `[4,6,7,6,5,8]` and the five traits — right set, or swap
   Mentor in for one of them now?
5. Weddington HS lines are placeholders — scale right for the Charlotte
   power-program context?
