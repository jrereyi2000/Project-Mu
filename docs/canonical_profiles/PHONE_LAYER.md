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
  **Superseded 2026-12-12:** the phone-sim store holds the threads and
  MuPhone is the surface — see §Current implementation below.
- **Person conversations are their own spawned chats** (JR, 2026-12-11):
  when JR replies to a message and no chat for that person + channel
  exists yet, spawn one — **max 2 sessions per person** (one IG, one
  iMessage). All subsequent messages to/from that person route to it.
- **IG DMs are a dating/brand growth simulator** (JR, 2026-12-11): who
  can DM the player scales with his **national profile** — no profile,
  empty DMs; then local-school women, local-city women, IG models, and
  celebrities at the very top; brands scale the same way. JR chooses
  whom to engage.
- **National profile is tracked weekly by `<player>-college`** (JR):
  handle, follower counts (normalized to current top CFB players),
  tier, and brand-deal/NIL status, updated every week against the
  canonical timeline. **Assigned at spawn**: when a college session is
  spawned it assigns that player's starting handle, follower count and
  brand-deal status (from the profile's fame framing), for checkpointing
  on JR's approval.
- **Family/friends get their full profile in the prompt** (JR): person
  sessions for written-cast people carry that person's full profile
  section verbatim, not a one-line summary.
- **The canon-timeline session spawns.** It is the only spawner and the
  only canon writer. **Superseded 2026-12-12:** spawning is optional
  drafting help; canon is written by JR through the store's approval
  gate (see §Current implementation).
- **Spawn lazily**, at a player's first week in the canonical college
  save — not before.
- **Muse Ember 1.1 Free everywhere** (`opencode/muse-ember-1.1-free`,
  pinned via `MU_MUSE_MODEL` on the spawn command; never the bare `muse`
  default, which is Spark).
- Approved output is recorded **per player**, in that player's
  `College (CFB 27 RTG)` section (README rule 7).

## Current implementation (2026-12-12) — MuPhone, not sessions

The session layer below is **deprecated**. JR's direction of 2026-12-12:

- **The canonical timeline is played on CFB 27 on PC2.** The dynasty save
  is synced back to PC1 and read with `cfb_save_reader.mjs`; the save is
  the record of what happened on the field.
- **The phone is MuPhone**, the standalone iPhone 18 simulator
  (`MuPhone/`, git submodule → `github.com/jrereyi2000/iPhoneSim`), run on
  PC2 beside the game. It is the surface the phone is played in:
  Messages, Instagram, X, the public feed, and the plugin App Store.
- **The record is the phone-sim store**, `tools/phone_sim` (JSONL under
  `docs/canonical_profiles/state/phone/<player>/`): one record per
  message, post, thread and person, append-only, `draft` → `canon` only
  through JR's approval. MuPhone reads and writes it through the loopback
  server (`tools/phone_sim/server.mjs`, `127.0.0.1:17440` — the URL
  MuPhone's client already expects; see `PHONE_SIM_PLAN.md`).
- **Sessions are no longer thread memory.** A conversation survives a
  dead session because it is not held in a session: it is in the store.
  Spawning a per-player or per-person session is now optional and
  temporary — a way to draft prose, not a home for canon.
- **The chapter is the primary weekly artifact.** The series model
  (`SERIES.md`) makes each week a ~3,000-word chapter; the phone issue is
  the companion view derived from the same beat sheet, not the lead
  output. The phone still holds the canonical texts/DMs/feed, and its
  facts still come from the save. **Book One starts at 2028 Week 1**
  (Monday 28 August 2028); its phone weeks come from the `DYNASTY-TEMP`
  end-of-2028 checkpoint, not the live save.

What survives unchanged: the grounding rules (below), the national-profile
tiers and gate, the max-two-threads-per-person rule (structural in the
store's thread ids), the approval flow (only JR makes canon), and the
read-only canonical save.

The sections that follow (§The tree through §Person-conversation prompt,
and the session half of §Persistence) are kept as the **historical
protocol** they were built under: they record how the layer was run from
2026-12-11 until this change and remain valid for reading old board
messages and old checkpoints. Where they conflict with this section, this
section wins.

## Weekly checkpoint v3 (2026-12-12) — the simulated week

JR is the **showrunner**, not a participant (JR, 2026-12-12): every
conversation is simulated, including the player's own lines. The phone is
read back as a weekly issue; MuPhone is playback.

### Flow

1. **Save sync.** The week is played in CFB 27 on PC2; the dynasty save
   is synced back and read read-only (`cfb_save_reader.mjs`).
2. **Facts.** Two kinds are captured for the week, and both are
   **current-state-only in the save** — neither survives a season
   rollover, so a week not captured is a week lost:
   - **The player snapshot** (the existing `cfb_save_reader` strip) is
     ingested as `facts_week` records (`phone_sim facts add`). Facts are
     canon automatically — the save is the record of what happened — and
     never need approval.
   - **The week's box score** — every game: both teams, score, quarters,
     and every player's stat row (passing, rushing, receiving, defense,
     kicking, line, returns) plus derived team totals — and **the depth
     chart** (six-deep at every position, per team), archived under
     `state/facts/weeks/<season>/W<nn>/` (`box.json`, `depth.json`,
     `meta.json` with the save hash and reader version).
   A `facts_week` record references both files (path + sha256) and carries
   the player's own slice: his depth-chart rank and room, and his game's
   id. The packet renders the full box score and the relevant depth charts
   from the archive; the store never duplicates them.
   **What is committed:** the player's game box and his team's + the
   opponent's depth charts (the compact slice, a few hundred KB). A
   league-wide extract of all games/teams is regenerable from the season
   save and is not versioned.
   **Retention rule:** if the week's box score or depth chart is missing,
   the checkpoint fails and says so. A played week lives in the season's
   save: the **live save** carries the current season, and each completed
   season is recoverable from its **end-of-season checkpoint** — for 2028,
   `DYNASTY-TEMP` in the canonical save folder (JR, 2026-12-12). Extracting
   from a checkpoint is a one-off backfill, not a substitute for the
   weekly capture: a completed season with no checkpoint is a season lost.
3. **Week brief (optional).** JR may leave one line of direction for the
   week (a `directive` record). With no brief the run is autonomous.
4. **Simulate.** One run per player-week (`run_id`) writes the whole week:
   per thread a state of play (who initiates, mood, which open loop
   moves), then the messages for **both sides**, the public feed page, the
   national-profile move, and any new-person candidates. Every draft is
   linted against the week's facts and rulings before it is shown.
5. **Digest.** The checkpoint artifact is
   `state/phone/<player>/weeks/<week>/packet.md`: the **box score** (both
   teams, full stat rows and team totals), the **depth chart** (his room
   and rank, the opponent's key rooms, and any movement), the **college
   storylines**, per thread — who moved, the mood, the full text — then
   the feed page, the profile delta, the loops opened and closed, and the
   candidates. This is what JR reads.
6. **Review.** JR approves the week as one batch, or vetoes / re-runs a
   single thread with a note. **Silence is not approval.** Explicit
   per-week approval is the current mode; auto-approve with a veto window
   may replace it later, when the voices are trusted (JR decides).
7. **Canonize.** One approval record promotes the run's drafts to canon;
   the College section and evolution log get the week's entry; the state
   file's profile and open threads are updated; MuPhone playback includes
   the week.
8. **Rollback.** A vetoed or abandoned run is re-run under a new run id.
   Canon corrections use `supersedes`; nothing is deleted.

### Simulation rules (binding on every run)

- **The player's voice.** Each player has a voice card drawn from his
  profile's tells — Franklin: terse, "yes sir", dries up when hurt,
  funnier with kids than reporters; Davis: expressive, quotable, works
  every room; Crawford: earnest, credit-giving, guarded with media. The
  player is the **slowest replier** in every thread.
- **No commitments.** A simulated player line may never promise, accept a
  deal, declare a relationship milestone, choose a school, or apologise
  for something canon does not have. Those become **candidates** for JR;
  they are never asserted as messages.
- **Facts first.** No invented numbers, scores, dates or results; the lint
  is mandatory (`NUMBER_UNGROUNDED`, `SUSPECT_FIELD`, the ruling lints).
- **People first.** Silence is the default. A thread carries at most six
  messages in a week and at most two threads may be "hot" in the same
  week; every other person is living their own life.
- **In-world time.** A message that references the game sits after it on
  the in-world clock.
- **Continuity ledger.** Every open loop is carried into the digest
  explicitly (opened / moved / closed / dormant). Nothing is silently
  dropped between weeks.
- **One canonical run per week.** Only one run per player-week can be
  approved; a re-run supersedes it.

### MuPhone modes

- **Playback (default):** canonical weeks only, read-only.
- **Studio (JR only):** the current week's drafts, shown dashed.
- The week selector is the checkpoint boundary.

### Bootstrap

The phone's canonical state ends at 2028 Week 2 while the save is at
preseason 2029. **One catch-up issue** closes the gap — the transfer, the
move to Oregon, Amaya at distance, the family's reaction, the profile jump
to 410k — approved once, then weekly from 2029 Week 1.

## The tree

> **Deprecated (2026-12-12):** the session tree below is historical. The
> current implementation is MuPhone + the phone-sim store, above.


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

> **Deprecated (2026-12-12):** spawning sessions is now optional drafting
> help, not the layer. MuPhone + the phone-sim store is the record.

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
**Homepage startup exception (JR, 2026-12-11):** `<player>-imessage`
and `<player>-feed` spawn **with `<player>-college` at college startup**
— iMessage's first task is the family/friends text check against the
current save state, the feed's is the current week's public homepage —
rather than waiting for the first facts week or any engagement. The IG
homepage still spawns lazily at the first facts week; person sessions
only on JR engagement (below).

3. Hands each session its facts strip as a board `HANDOFF` addressed to
   its label. It never types into another session's window; packets come
   back as board messages the same way.

### Person sessions (spawned on engagement only)

> **Deprecated (2026-12-12):** threads live in MuPhone and the store; a
> person session is an optional drafting voice, never the thread's home.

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

> **Deprecated (2026-12-12) as session charters.** The data the charters
> describe (threads, roster, profile, open loops) now lives in the store
> and is edited in MuPhone; the voice rules below still describe the
> layer's writing discipline.

- **`<player>-college` (player timeline)** — owns that player's college
  arc between games: depth chart, Coach Trust, injuries, portal, the
  facts strip for each week, and the canon-candidates list. It does not
  write the public/DM/text voice itself — that is the layers' work.
- **`<player>-feed`** — the public **homepage**: local beat writers,
  fans, national/scout accounts, rival players, milestone notifications
  (verified, follower counts). Reacts to the specific plays in the facts
  strip, never to invented ones. No person sessions hang off the feed;
  a follow-up becomes an IG person session if JR engages (below).
- **`<player>-ig-dm`** — the DM **inbox homepage + router**, and the
  dating/brand growth simulator: what arrives is gated by the player's
  national-profile tier (see §National profile) — empty at no profile,
  then women (and brands) escalating local-school → local-city → IG
  models → celebrities, each DM presented with its **starter message**
  for JR to engage or ignore. Fans and trash talk (Kameron Ellis →
  Davis) ride along at the tiers where they belong. Existing person
  sessions route through it as before. Incoming only — the player's
  replies are JR's, written in the person chat, never the homepage's
  invention.
- **`<player>-imessage`** — the thread-list **homepage + router** for
  people he knows: family group chats, siblings, best friends, roommate,
  partner, position coach. Long arcs live here (Brianna Cole fading out
  for Crawford — `FIXED-JR` she will not make college; Amaya Reed at
  distance for Franklin; Davis's no-girlfriend revolving door). JR can
  also reply **inline in this homepage window** to any of that week's
  messages — the quick one-liner path (step 5): the homepage forwards
  JR's text verbatim to that person's session (requesting its spawn via
  canon-timeline if none exists, seeded with starter + the inline
  exchange) and surfaces the person's reply back in the thread list.
  Inline replies and the person chat are the same thread, never two
  parallel ones.
- **`<player>-<person>-ig` / `-imessage` (person sessions)** — the live
  RP conversation with one person, played by JR opposite the agent.
  Spawned on JR's engagement (above), seeded with the homepage's starter
  message; every later message routes here. Each week (below) the
  session decides for itself whether this person responds, initiates, or
  stays silent — silence is a normal outcome: people have their own
  lives (README rule 6).

## Person-conversation prompt (template — DRAFT, JR to refine)

> **Deprecated (2026-12-12):** kept for historical reference and as the
> voice brief an optional drafting session may be given. The conversation
> itself is MuPhone + the store.

Spawned by canon-timeline (board NOTICE first) when JR engages. Bracketed
parts are filled per person; the starter message is always verbatim from
the homepage that generated it:

```
Your session label is <LABEL> (e.g. crawford-brianna-ig). You are
<PERSON> (full profile in the context pack below) in a private
<Instagram DM / iMessage> conversation with <PLAYER>. JR plays <PLAYER>
live in this chat; you play <PERSON>. This is an ongoing RP thread, not
a report: stay in character for the whole session.

Read first: PROJECT_SPEC.md; docs/canonical_profiles/README.md;
PHONE_LAYER.md (Grounding rules); <PLAYER's profile file>;
relationships.md. Then the context pack below.

Context pack:
- Full profile of <PERSON> (verbatim — do not summarize away):
  <for written cast (family/friends/partner/coach/rival): their full
  section from <PLAYER>'s profile file + their relationships.md entry.
  For homepage-generated people (dating candidates, brand reps, fans):
  the full generated profile — name, age (adults only), school/city,
  handle + follower count, who they are, why they are messaging, vibe.
  Generated people stay INVENTED-DRAFT until checkpointed.>
- Relationship/status: <status, arc state, tags>
- Thread so far: <checkpoint summary from the homepage index>
- This week's relevant facts (from the save/facts strip): <only what
  <PERSON> could plausibly know or have seen>
- Starter message (first message of the thread, verbatim):
  "<STARTER>"
- Prior homepage exchange (only if JR already replied inline on the
  homepage before this spawn — verbatim, in order):
  <JR inline reply / person reply relayed back / JR inline reply ...>
  Continue THIS thread from the last JR line — do not re-send the
  starter or restart the conversation. If there is no prior exchange,
  send the starter, then wait for JR.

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

## National profile (owned by the weekly run, updated weekly)

One profile per player, owned and updated by the weekly simulation run and
checkpointed in his College section (current block + dated history). It is
the gate for the IG dating/brand simulator and the scoreboard the feed
reacts to. (The `spawn` wording below is historical; assignment now happens
in the player's first run.)

```
national_profile:
  handle: "@<assigned at spawn>"          # IG primary; X follows
  followers_ig: <int>                     # the gating number
  followers_total: <int>                  # optional, all platforms
  tier: 0..4                              # derived from followers_ig
  history: [{week, followers_ig, tier, reasons[]}]   # every week
  brand_deals: [{brand, status: offered|active|ended, since_week, notes}]
```

**Normalization (JR):** follower counts are anchored to *current* top
CFB players, not inflated future numbers. Real-world anchors (2025):
Arch Manning ~0.5M IG, Jeremiah Smith ~0.7–1.0M, Ryan Williams ~1.3M,
Travis Hunter ~1.6M, Shedeur Sanders ~2.7M (the era's ceiling, partly a
celebrity-family effect). Tiers:

| Tier | IG followers | Who can DM him (dating/brand gate) |
| --- | --- | --- |
| 0 — No profile | < 10k | **IG DMs empty** (no strangers; family/friends live on iMessage) |
| 1 — Local | 10k–100k | Women at his school; local fans; small local businesses |
| 2 — City/regional | 100k–500k | Women in his college city/region, local influencers; regional brands, school collective |
| 3 — National star | 500k–1.5M | IG models and national influencers; national brands/NIL campaigns |
| 4 — Superstar | > 1.5M | **Celebrities** (music/film/big-sport names at his level), biggest brands/agents |

Volume scales with tier too (a dormant profile gets nothing; a
superstar's inbox is a problem to manage). Women escalate in fame and
attractiveness across tiers — homepage-generated, full-profiled,
`INVENTED-DRAFT` until checkpointed, adults only — and JR engages whom
he chooses; ignoring a DM costs nothing and is the usual case.

**Assignment at spawn.** When `<player>-college` spawns, it assigns the
starting profile (handle, follower count, tier, initial brand-deal
status) from the profile's fame framing and timeline stage, and puts it
to JR as a canon candidate in the first packet:

- **Franklin** — overlooked 2-star, UL Monroe freshman: Tier 0
  (hundreds–few thousand followers, mostly Monroe/Homer ties). The
  simulator starts empty and he has to earn every rung.
- **Davis** — framed from HS as the most famous player in America,
  generational WR, Hall-of-Fame father: starts national (Tier 3 band,
  ~0.5–1.5M) at college entry, celebrity-adjacent by his draft year if
  he plays to the framing.
- **Crawford** — highest-graded HS QB ever coming out: starts national
  (Tier 3 band) at college entry, with Tier 4 in reach on a Heisman-tier
  arc. Counts are assigned inside the band at spawn, not fixed here.

(These bands follow each profile's written framing in §The four /
`timeline.md`; the exact starting numbers are the spawn assignment.)

**Weekly update.** Each week, from that week's facts only (games played
and role, performance vs his baseline, named moments, team success/
rankings, injuries, portal/school-market change, signing/award beats JR
supplies), the college session moves the count with saturating growth
(big jumps when small or after signature moments, diminishing returns
at the top), records the reason tags, and checks tier crossings. Brand
status moves only on real events in-thread: an *offered* brand DM JR
engages (brand-rep person session), a deal JR accepts in that chat, or
an expiry JR rules. Dollar figures in offers are draft texture until a
deal is checkpointed. The updated profile snapshot rides along in every
weekly update message to the homepages (step 2 below) — the IG homepage
gates that week's generation on it, and the feed reacts to tier
crossings and milestones.

## Weekly flow

> **Superseded (2026-12-12) by §Weekly checkpoint v3 above.** This
> session-to-session flow is historical. In the current model the whole
> week — both sides of every thread — is simulated in one run, the digest
> is the checkpoint, and JR approves as showrunner.

1. JR plays/sims the week in the canonical CFB 27 save (below). The
   player session reads that week from the save — `cfb_save_reader.mjs`
   facts JSON for the cornerstone targets, or JR's supplied facts where
   JR prefers — and records the **facts strip**: only facts JR supplied
   or the save itself contains, never invented ones. Named moments
   ("the 1-yard TD", a pick he threw, an injury) come from JR.
2. The player session updates the national profile for the week
   (§National profile) and sends one **weekly update message** to each
   child homepage (`<player>-feed`, `-ig-dm`, `-imessage`): the facts
   strip, the profile snapshot, week context (opponent, stakes,
   depth-chart/Coach Trust beats), and pointers to that week's open
   threads. Board `HANDOFF`s, as ever.
3. **Homepages generate the week.** Feed: that week's posts. IG homepage:
   new incoming messages **gated by the profile tier** (empty at Tier 0;
   women/brands escalating by tier), each with a starter message for JR;
   iMessage homepage: new texts from the known cast. Both are the week's
   inbox/thread-list front page — and routing (step 4).
4. **Existing conversations decide.** Each homepage routes the relevant
   slice of the weekly update to its existing person sessions; each
   person session decides — respond, initiate, or stay silent this
   week — and returns its message(s) (or its silence) plus a thread-state
   note. Their output surfaces on the homepage (inbox/thread list), so
   JR reads the week's phone in three places, not twelve.
5. **JR engages where he chooses — two surfaces, one thread.**
   (a) *Inline (iMessage homepage):* JR replies directly in the homepage
   window to that week's message — the one-liner path when no full
   conversation is expected. The homepage forwards JR's text verbatim to
   that person's session; if none exists it requests the spawn from
   canon-timeline seeded with starter + the inline exchange so far, and
   the person's next reply surfaces back in the homepage thread list.
   (b) *Person chat:* opening the message spawns the person session if
   none exists (starter + prior inline exchange verbatim, template
   above) or continues the existing one; JR plays <PLAYER> there
   directly for a full conversation. Either way every later message
   routes to that same person session, and the homepage index
   checkpoints the inline transcript so a later spawn never restarts a
   thread. Unanswered messages simply wait in their thread.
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
  `README.md` (§ Canonical college save). **Placeholder team readings are
  nothing** (JR, 2026-12-11): a non-rostered player whose TeamIndex maps to
  a programme like "FCS East" is a game placeholder, not a commitment —
  record the field, infer nothing from it.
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
  Franklin's Week 1 UL Monroe line vs Mississippi State (at UL Monroe) resolved in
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

> **Current (2026-12-12):** the record is the phone-sim store
> (`state/phone/<player>/*.jsonl`, via `tools/phone_sim`) and the state
> file below. MuPhone reads and writes the store; a thread outlives any
> session. The bullets that mention sessions are the historical protocol.

Agent memory is **never** a source of truth: sessions die at context
hand-over (60%) and quota resets, and a fresh session re-deriving
follower counts, handles, deals or thread rosters from vibes is how the
canon drifts. State lives in files:

- **Phone-sim store (current thread record):**
  `state/phone/<player>/` — append-only JSONL for people, threads,
  messages, feed posts, facts weeks, candidates, approvals and profile
  moves, written through `tools/phone_sim` and read by MuPhone. Canon
  records are never edited; a correction is a new record carrying
  `supersedes`, the same append-only discipline as README rule 7.
- **State file (authoritative numbers + index):**
  `state/<slug>.json` per player (seeded 2026-12-11; national profile
  explicitly unassigned/`null` until assigned). `null` means "assign
  through the protocol" — never invent a replacement handle, count or
  deal. Only the college session / canon-timeline write state, after JR
  approval.
- **Archived facts strips:** `state/facts/*.json` — `cfb_save_reader`
  snapshots referenced from each state file's `weekly_facts`. Stats,
  scores and lines are quoted from the save snapshot, never remembered,
  and ingested into the store as `facts_week` records.
- **Live:** ~~the spawned session's own conversation holds thread
  memory~~ — **deprecated 2026-12-12**; the store holds the transcript.
- **Checkpoint:** on JR's approval, the timeline side writes the
  open-thread state into the player's College section — active threads,
  their status, and anything a replacement reader needs to resume.
  This is the same evolution-log discipline as README rule 7: append,
  never rewrite.
- **National profile:** current handle/followers/tier/brand-deals block
  plus the weekly history (week, count, tier, reason tags) — checkpointed
  every approved week: a later reader resumes the count, never restarts it.
- **Homepage index:** each IG/iMessage homepage's roster (person →
  channel, status, last touched, thread-state summary) is checkpointed
  the same way. In the store it is derived from the thread and person
  records rather than hand-kept; the state file's index remains the
  human-readable mirror.

## First trigger (checklist for the spawning session)

> **Deprecated (2026-12-12):** this checklist is historical. The current
> trigger is: the save is synced with the player's first played week, a
> `facts_week` is ingested, and the player's phone appears in MuPhone.

- [ ] JR has played/simmed a week for this player in the canonical dynasty
      save and supplied the first facts strip (or authorized extracting it)
- [ ] Board `NOTICE`: why + labels (`<player>-college`, `<player>-feed`,
      `<player>-ig-dm`, `<player>-imessage`)
- [ ] `MU_MUSE_MODEL=opencode/muse-ember-1.1-free tools/spawn_agent.sh
      <label> muse "<charter prompt>"` × 4 (dry-run first)
- [ ] College session assigns the starting national profile (handle,
      followers/tier, brand-deal status — §National profile bands) and
      includes it in the first packet's canon candidates for JR's approval
- [ ] `<player>-imessage` + `<player>-feed` spawned at college startup
      (family/friends thread check + current-week feed) if not already live
- [ ] Weekly update message to each homepage label; homepage packets
      (incl. routed person-session replies/decisions) collected on the board
- [ ] Person sessions only on JR engagement: board NOTICE, spawn with the
      template prompt incl. the starter message verbatim, max 2 per person
- [ ] Weekly packet + canon candidates to JR in the timeline chat
- [ ] On approval: College section + evolution log (+ web/timeline if a
      status changed), committed by path with the `Model:` trailer
