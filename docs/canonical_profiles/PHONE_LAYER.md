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
- **Spawn lazily**, at a player's first RTG game — not before.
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

When JR starts a player's RTG run and brings the first facts (below), the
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

1. JR plays the game/week in CFB 27 Road to Glory and brings the facts to
   canon-timeline (or directly to the player session): result, his line,
   and any moment he wants remembered by name ("the 1-yard TD", a pick he
   threw, an injury). Screenshots/box scores welcome.
2. The player session records the **facts strip** — only what JR supplied.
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

- [ ] JR has started this player's RTG and supplied the first facts strip
- [ ] Board `NOTICE`: why + labels (`<player>-college`, `<player>-feed`,
      `<player>-ig-dm`, `<player>-imessage`)
- [ ] `MU_MUSE_MODEL=opencode/muse-ember-1.1-free tools/spawn_agent.sh
      <label> muse "<charter prompt>"` × 4 (dry-run first)
- [ ] `HANDOFF` facts strip to each label; packets collected on the board
- [ ] Weekly packet + canon candidates to JR in the timeline chat
- [ ] On approval: College section + evolution log (+ web/timeline if a
      status changed), committed by path with the `Model:` trailer
