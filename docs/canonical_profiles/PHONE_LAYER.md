# Phone layer — chats for the college arc

> How the college segment of the canonical timeline gets its living texture:
> a Saintz OS-style phone — public social feed, Instagram DMs, iMessage
> threads — **replicated in chats, not in the game and not in code**. No
> .fbmod, no save reader, no engine, no UI. The Saintz OS mod itself is not
> recreated or copied; only its functionality (feeds/DMs/threads that react
> dynamically to the player's actual play) is reproduced here, grounded in
> the cast already written into each profile.

Decided by JR in chat, 2026-12-11 (`panthers-canon-profiles`):

- **The chats hold the persistent threads.** Each layer is a long-lived
  agent session; its conversation is the thread memory.
- **The canon-timeline session spawns.** It is the only spawner and the
  only canon writer.
- **Spawn lazily**, at a player's first week in the canonical college
  save — not before.
- **Muse Ember 1.1 Free everywhere** (`opencode/muse-ember-1.1-free`,
  pinned via `MU_MUSE_MODEL` on the spawn command; never the bare `muse`
  default, which is Spark).
- Approved output is recorded **per player**, in that player's
  `College (CFB 27 RTG)` section (README rule 7).

## The tree

```
canon-timeline            — spawns everything below; owns the master
│                           clock, cross-player continuity and canon
│                           arbitration; sole writer of canon files
├── crawford-college    ─┬─ crawford-feed      (public social)
│                        ├─ crawford-ig-dm     (incoming DMs)
│                        └─ crawford-imessage  (known cast, ongoing)
├── davis-college       ─┬─ davis-feed
│                        ├─ davis-ig-dm
│                        └─ davis-imessage
└── franklin-college    ─┬─ franklin-feed
                         ├─ franklin-ig-dm
                         └─ franklin-imessage
```

Whitfield has no phone tree: his college/pro years are sim-decided and
predate this layer.

Labels are kebab-case work labels, signed `from: muse-ember-1.1-free
(<label>)` on the board like any session.

## Spawning (canon-timeline only, lazy)

When JR brings a player's first facts from the canonical save (below), the
canon-timeline session:

1. Posts a board `NOTICE` saying why and naming the new labels (spawn
   protocol: say why on the board first, give the new label).
2. Spawns the player session, then its three layer sessions, e.g.:

   ```
   MU_MUSE_MODEL=opencode/muse-ember-1.1-free tools/spawn_agent.sh \
     crawford-college muse "<prompt>"
   MU_MUSE_MODEL=opencode/muse-ember-1.1-free tools/spawn_agent.sh \
     crawford-feed muse "<prompt>"
   ```

   Every prompt carries: the exact label, the layer's charter (below),
   the files to read first (`PROJECT_SPEC.md`, this folder's `README.md`,
   the player's profile, `relationships.md`, `timeline.md`), and the
   rules below. Never a bare prompt (JR, 2026-12-08).
3. Hands each session its facts strip as a board `HANDOFF` addressed to
   its label. It never types into another session's window; packets come
   back as board messages the same way.

If a layer session dies (context hand-over at 60%, quota, sign-off), its
replacement is spawned the same way and re-reads the player's College
section — the checkpoint in §"Persistence" is what it resumes from.

## Charters

- **`<player>-college` (player timeline)** — owns that player's college
  arc between games: depth chart, Coach Trust, injuries, portal, the
  facts strip for each week, and the canon-candidates list. It does not
  write the public/DM/text voice itself — that is the layers' work.
- **`<player>-feed`** — the public reaction: local beat writers, fans,
  national/scout accounts, rival players, milestone notifications
  (verified, follower counts). Reacts to the specific plays in the facts
  strip, never to invented ones.
- **`<player>-ig-dm`** — incoming DMs only, unless JR dictates or picks a
  reply: fans (requests that can follow up weeks later), NIL/brand
  pitches that escalate with the RTG Brand meter, haters after a bad
  game, opponent trash talk (e.g. Kameron Ellis → Davis). The player's
  own replies are JR's words or JR's choice, never the layer's invention.
- **`<player>-imessage`** — ongoing threads with people he knows: family
  group chats, siblings, best friends, roommate, partner, position coach.
  This is where long arcs live (Brianna Cole fading out for Crawford —
  `FIXED-JR` she will not make college; Amaya Reed at distance for
  Franklin; Davis's no-girlfriend revolving door). Thread state carries
  across weeks inside this chat.

## Weekly flow

1. JR plays/sims the week in the canonical CFB 27 save (below) and brings
   the facts to canon-timeline (or directly to the player session):
   result, his line, and any moment he wants remembered by name ("the
   1-yard TD", a pick he threw, an injury). Screenshots/box scores welcome.
   The reader below can instead extract the strip from the canonical
   save, with JR's go-ahead for that week.
2. The player session records the **facts strip** — only facts JR supplied
   or the save itself contains (via that reader), never invented ones.
3. `HANDOFF`s go to the three layer labels; each returns its packet.
4. The player session assembles one weekly packet
   (facts strip → feed → IG DMs → iMessage) ending with **canon
   candidates**: anything that would enter the record (new recurring
   person, relationship status change, verified/milestone, feud started).
5. JR approves / edits / vetoes in the timeline chat.
6. Approved items only are appended — by the timeline side, never by a
   layer session — to the player's `College (CFB 27 RTG)` section with a
   dated evolution-log entry; `relationships.md` and `timeline.md` are
   touched only when a status or milestone actually changed.

## Facts-strip source — the canonical CFB 27 save (verified 2026-12-11)

- **Save of record (JR, 2026-12-11):**
  `C:\Users\jrere\iCloudDrive\DYNASTY-MUNIVERSE-AUTOSAVE` — a CFB 27
  Dynasty save (`DYNASTY-MUNIVERSE`), the college segment's canonical
  file. (The profiles speak of college lived in RTG; this dynasty file is
  where the cornerstones' college weeks are actually recorded.)
- **The same library reads it — verified, not assumed.** A read-only probe
  on a *copy* (`saveOnChange: false`, the pattern in
  `pipeline/save_reader/pc_save_reader.mjs:86-92`) with the pinned
  `madden-franchise` 4.4.1 (`pipeline/save_reader/package.json`) opened the
  save cleanly: auto-detected `gameYear 27`, `gameType college`, bundled
  CFB schema `C27_468_2` (major 468, minor 2), 2,471 tables. Upstream
  (`github.com/bep713/madden-franchise`) lists College Football 27 PC
  Dynasty support as full, with a `college` game-type override available.
- **Cornerstones in the save now:** Trey'mane Davis (`PresentationId`
  780785, WR, OVR 93) and Ka'Von Franklin (897259, HB, OVR 84) are present;
  George Crawford is **not in the save yet** — expected, he is two classes
  behind (record his pgid when he enters). The save sits at **post-2028
  Week 1** (JR, 2026-12-11; corrected the same day from an earlier
  post-2027 note, which would have put Franklin's freshman year a
  season before `timeline.md`'s 2028): Franklin is a college freshman at UL Monroe
  with Week 1 played, while **Davis is still in high school** — his
  all-zero stat refs and unsigned TeamIndex 255 are that, not a reader
  gap. The full path + save state are also recorded in this folder's
  `README.md` (§ Canonical college save).
- **Tables a facts extractor needs** (all present): `Player` (`FirstName`,
  `LastName`, `PresentationId`, `TeamIndex`, `Position`, `OverallRating`,
  `GameStats[]`, `SeasonStats`), `SeasonGame` ×5 (`SeasonYear`,
  `SeasonWeek`, `SeasonWeekType`, `HomeTeam`, `AwayTeam`),
  `GameOffensiveStats`/`GameDefensiveStats` (each row's `SeasonGame` ref),
  `Team` (polls/standings), `Conference`, `Recruit`.
- **`pc_save_reader.mjs` itself is not reusable** — it assumes 32 NFL
  teams, salary-cap fields and Madden's `PLYR_*` naming. The *library* is
  reusable, and the thin CFB reader now exists (built 2026-12-11, the
  `pipeline/cfb_save_reader.js` sketched in `V2_MASTER_PLAN.md` §9):
  `pipeline/save_reader/cfb_save_reader.mjs`
  (`node cfb_save_reader.mjs <DYNASTY-save> [--out facts.json]`,
  reader_version 1) follows `Player.GameStats → Game*Stats.SeasonGame`
  for the cornerstone targets and emits a facts JSON (player, school via
  `TeamIndex`, per-game lines with resolved game/score, season totals,
  schedule scope). Verified on the canonical save: Davis found with
  empty game/season lists (all-zero refs — no recorded game yet),
  Franklin's Week 1 UL Monroe line at Mississippi State resolved in
  full, Crawford reported absent. Facts strips may be JR-supplied
  (step 1 above) or extracted with this reader; the chats still
  generate all content — a reader only ever supplies facts.
- **Never open the canonical file directly:** copy first, open the copy
  read-only, exactly as the Madden reader does.

## Grounding rules (all layers)

- **No invented numbers.** Stats, scores and play-by-play come from JR's
  facts strip. Texture (a fan's reaction, a mom's wording) may be
  invented; results may not.
- **Invented people stay draft** (`INVENTED-DRAFT`) until JR approves
  them, per README rule 4. New recurring characters enter only through
  canon candidates.
- **No seamless mirroring** (README rule 6): people have lives that do
  not orbit the athlete's arc; a message exists because that person would
  send it, not to echo the plot.
- **Cross-player contact goes through canon-timeline** (e.g. Crawford ↔
  Davis big/little-brother texts), checking the master clock: Franklin
  and Davis draft in spring 2032, Crawford in spring 2034, and the three
  college arcs do not overlap in the same locker room.
- **Ages/classes are checked against `timeline.md`** before any draft
  post is treated as plausible (who is in college, who is a rookie).

## Persistence

Two layers, both required:

- **Live:** the spawned session's own conversation holds thread memory
  (last week's DM fan, the feud's score, the group chat's running joke).
- **Checkpoint:** on JR's approval, the timeline side writes the
  open-thread state into the player's College section — active threads,
  their status, and anything a replacement session must know to resume.
  This is the same evolution-log discipline as README rule 7: append,
  never rewrite.

## First trigger (checklist for the spawning session)

- [ ] JR has played/simmed a week for this player in the canonical dynasty
      save and supplied the first facts strip (or authorized extracting it)
- [ ] Board `NOTICE`: why + labels (`<player>-college`, `<player>-feed`,
      `<player>-ig-dm`, `<player>-imessage`)
- [ ] `MU_MUSE_MODEL=opencode/muse-ember-1.1-free tools/spawn_agent.sh
      <label> muse "<charter prompt>"` × 4 (dry-run first)
- [ ] `HANDOFF` facts strip to each label; packets collected on the board
- [ ] Weekly packet + canon candidates to JR in the timeline chat
- [ ] On approval: College section + evolution log (+ web/timeline if a
      status changed), committed by path with the `Model:` trailer
