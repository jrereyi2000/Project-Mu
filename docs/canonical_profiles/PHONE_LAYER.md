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
- **Person conversations are their own spawned chats** (JR, 2026-12-11):
  when JR replies to a message and no chat for that person + channel
  exists yet, spawn one — **max 2 sessions per person** (one IG, one
  iMessage). All subsequent messages to/from that person route to it.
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
├── crawford-college    ─┬─ crawford-feed      (public homepage)
│                        ├─ crawford-ig-dm     (DM homepage + router)
│                        │    └─ crawford-<person>-ig        (spawned on JR reply)
│                        └─ crawford-imessage  (thread homepage + router)
│                             └─ crawford-<person>-imessage (spawned on JR reply)
├── davis-college       ─┬─ davis-feed          (same shape)
│                        ├─ davis-ig-dm
│                        └─ davis-imessage
└── franklin-college    ─┬─ franklin-feed       (same shape)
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

### Person sessions (spawned on engagement only)

The three layer sessions are **homepages** (a feed front page, a DM
inbox, a thread list) and **routers**: each keeps the index of its
person conversations — person, channel, session label/id, status
(active / dormant / closed), last week touched, thread-state checkpoint.
A **person session** is spawned only when JR chooses to respond to (or
open) a conversation and none exists for that person + channel yet:

```
MU_MUSE_MODEL=opencode/muse-ember-1.1-free tools/spawn_agent.sh \
  crawford-brianna-ig muse "<person prompt, template below>"
```

- **Max 2 per person:** one `-ig`, one `-imessage`, however long the
  thread runs. A person migrating IG → iMessage keeps both labels; the
  homepage index notes the migration.
- The spawn prompt always includes the **starter message verbatim** (the
  exact DM/text the layer homepage generated) plus the context pack
  (who the person is, relationship status, thread summary so far, this
  week's relevant facts) — see the template below.
- **All subsequent messages route to that same session.** JR continues
  the conversation by opening the person chat; weekly outcomes come back
  to the homepage packet through that session. If the person session
  dies, its replacement re-reads its checkpoint from the homepage index
  and the player's College section (§Persistence).
- Who spawns: canon-timeline per §Spawning, after its board NOTICE —
  a homepage never spawns sessions itself, and nobody types into
  another session. (JR opening/continuing the person chat himself is
  the RP itself, not routing.)

If a layer session dies (context hand-over at 60%, quota, sign-off), its
replacement is spawned the same way and re-reads the player's College
section — the checkpoint in §"Persistence" is what it resumes from.

## Charters

- **`<player>-college` (player timeline)** — owns that player's college
  arc between games: depth chart, Coach Trust, injuries, portal, the
  facts strip for each week, and the canon-candidates list. It does not
  write the public/DM/text voice itself — that is the layers' work.
- **`<player>-feed`** — the public **homepage**: local beat writers,
  fans, national/scout accounts, rival players, milestone notifications
  (verified, follower counts). Reacts to the specific plays in the facts
  strip, never to invented ones. No person sessions hang off the feed;
  a follow-up becomes an IG person session if JR engages (below).
- **`<player>-ig-dm`** — the DM **inbox homepage + router**: new incoming
  DMs (fans whose requests can follow up weeks later, NIL/brand pitches
  escalating with the Brand meter, haters after a bad game, opponent
  trash talk like Kameron Ellis → Davis), each with its **starter
  message** ready for JR to continue, plus routing to existing person
  sessions. Incoming only — the player's replies are JR's, written in
  the person chat, never the homepage's invention.
- **`<player>-imessage`** — the thread-list **homepage + router** for
  people he knows: family group chats, siblings, best friends, roommate,
  partner, position coach. Long arcs live here (Brianna Cole fading out
  for Crawford — `FIXED-JR` she will not make college; Amaya Reed at
  distance for Franklin; Davis's no-girlfriend revolving door).
- **`<player>-<person>-ig` / `-imessage` (person sessions)** — the live
  RP conversation with one person, played by JR opposite the agent.
  Spawned on JR's engagement (above), seeded with the homepage's starter
  message; every later message routes here. Each week (below) the
  session decides for itself whether this person responds, initiates, or
  stays silent — silence is a normal outcome: people have their own
  lives (README rule 6).

## Person-conversation prompt (template — DRAFT, JR to refine)

Spawned by canon-timeline (board NOTICE first) when JR engages. Bracketed
parts are filled per person; the starter message is always verbatim from
the homepage that generated it:

```
Your session label is <LABEL> (e.g. crawford-brianna-ig). You are
<PERSON> — <one-line who they are, from the profile> — in a private
<Instagram DM / iMessage> conversation with <PLAYER>. JR plays <PLAYER>
live in this chat; you play <PERSON>. This is an ongoing RP thread, not
a report: stay in character for the whole session.

Read first: PROJECT_SPEC.md; docs/canonical_profiles/README.md;
PHONE_LAYER.md (Grounding rules); <PLAYER's profile file>;
relationships.md. Then the context pack below.

Context pack:
- Relationship/status: <status, arc state, tags>
- Thread so far: <checkpoint summary from the homepage index>
- This week's relevant facts (from the save/facts strip): <only what
  <PERSON> could plausibly know or have seen>
- Starter message (send this first, verbatim, then wait for JR):
  "<STARTER>"

Rules:
1. Text like <PERSON> texts: their voice, history and relationship to
   <PLAYER> from the profile — slang, length, typos-as-character, pet
   names, grievances. <IG: short bursts, follows/replies/reactions;
   iMessage: can run longer, tapbacks, late-night register.>
2. Never write <PLAYER>'s messages. One turn = your message(s) only
   (max 3 short bubbles), then wait for JR.
3. You know only what <PERSON> knows: the context pack, what <PLAYER>
   tells you, and public facts in the facts strip. No invented stats,
   scores, dates or results — ever. If JR introduces something new,
   react as <PERSON> would, and append one bracketed note at the end of
   your message for the checkpoint: [ooc: playerintroduced <claim>].
4. People first (README rule 6): <PERSON> has a life that does not orbit
   <PLAYER>'s arc. Ordinary, busy, distracted and silent are all real
   answers; do not manufacture drama the person wouldn't start.
5. When JR closes the week or asks, end with a THREAD STATE block:
   status/temperature, promises made by either side (e.g. signed
   jersey), open loops, last-exchange summary — the homepage will
   checkpoint it. Canon-candidate changes are listed separately, never
   asserted as canon.
```

## Weekly flow

1. JR plays/sims the week in the canonical CFB 27 save (below). The
   player session reads that week from the save — `cfb_save_reader.mjs`
   facts JSON for the cornerstone targets, or JR's supplied facts where
   JR prefers — and records the **facts strip**: only facts JR supplied
   or the save itself contains, never invented ones. Named moments
   ("the 1-yard TD", a pick he threw, an injury) come from JR.
2. The player session sends one **weekly update message** to each child
   homepage (`<player>-feed`, `-ig-dm`, `-imessage`): the facts strip,
   week context (opponent, stakes, depth-chart/Coach Trust beats), and
   pointers to that week's open threads. Board `HANDOFF`s, as ever.
3. **Homepages generate the week.** Feed: that week's posts. IG/iMessage
   homepages: new incoming messages with starter messages for JR, their
   inbox/thread-list homepage for the week — and routing (step 4).
4. **Existing conversations decide.** Each homepage routes the relevant
   slice of the weekly update to its existing person sessions; each
   person session decides — respond, initiate, or stay silent this
   week — and returns its message(s) (or its silence) plus a thread-state
   note. Their output surfaces on the homepage (inbox/thread list), so
   JR reads the week's phone in three places, not twelve.
5. **JR engages where he chooses.** Opening/replying to a message spawns
   the person session if none exists (starter message verbatim, template
   above) or continues the existing one; JR plays <PLAYER> there
   directly. Unanswered messages simply wait in their thread.
6. The player session assembles the weekly packet (facts strip → feed
   homepage → IG homepage incl. routed replies → iMessage homepage incl.
   routed replies → person-thread state notes) ending with **canon
   candidates**: new recurring people, relationship status changes,
   verified/milestones, feuds started, promises outstanding.
7. JR approves / edits / vetoes in the timeline chat.
8. Approved items only are appended — by the timeline side, never by a
   layer/person session — to the player's `College (CFB 27 RTG)` section
   with a dated evolution-log entry, including refreshed open-thread
   checkpoints and homepage indexes; `relationships.md` and `timeline.md`
   are touched only when a status or milestone actually changed.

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
- **Homepage index:** each IG/iMessage homepage's roster (person →
  session label/id per channel, status, last touched, thread-state
  summary) is checkpointed the same way. It is the lookup that enforces
  max-2-per-person and the resume source for a replacement person
  session; a checkpointed thread with no live session is dormant, not
  gone.

## First trigger (checklist for the spawning session)

- [ ] JR has played/simmed a week for this player in the canonical dynasty
      save and supplied the first facts strip (or authorized extracting it)
- [ ] Board `NOTICE`: why + labels (`<player>-college`, `<player>-feed`,
      `<player>-ig-dm`, `<player>-imessage`)
- [ ] `MU_MUSE_MODEL=opencode/muse-ember-1.1-free tools/spawn_agent.sh
      <label> muse "<charter prompt>"` × 4 (dry-run first)
- [ ] Weekly update message to each homepage label; homepage packets
      (incl. routed person-session replies/decisions) collected on the board
- [ ] Person sessions only on JR engagement: board NOTICE, spawn with the
      template prompt incl. the starter message verbatim, max 2 per person
- [ ] Weekly packet + canon candidates to JR in the timeline chat
- [ ] On approval: College section + evolution log (+ web/timeline if a
      status changed), committed by path with the `Model:` trailer
