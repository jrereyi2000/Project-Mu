# Project Mu: Phone Simulator Plan

**Status:** approved by JR (2026-12-11); building, wave 1 of 3 done (orchestrated by phone-sim-plan itself on JR's word, 2026-12-11) — approved as written — §8 recommendations accepted: Q0 build, Q1 local web page, Q2 plain JS on Node 26, Q3 JSONL in git, Q4 agents write all prose, Q5 companion that becomes the record, Q6 import Week 1 transcripts as draft.
- As built (U1): person/message subtypes are `person_kind`/`message_kind` (they clashed with the record `kind`); IG gate reads a new person field `sender_kind`; updates are explicit (`append(rec,{update:true})`/`update(id,patch)`); `addFacts` also skips same-content re-ingests from a later snapshot (Week 2's file repeats Week 1's row); the approve token hash is `config.jr_token_sha256` (null = refuse); `{texture}…{/texture}` is the exemption syntax. Lint over the 16 real Week 1 posts: 0 errors, 3 warnings (R3 met).

**Builds on:** [`docs/canonical_profiles/PHONE_LAYER.md`](../canonical_profiles/PHONE_LAYER.md) (the chat-run phone layer), [`docs/canonical_profiles/README.md`](../canonical_profiles/README.md) (ground rules 4, 6, 7), PROJECT_SPEC Repository Layout lines for `pipeline/save_reader/cfb_save_reader.mjs` and `docs/canonical_profiles/`.

**Goal:** Give the college phone layer a durable home. Today every thread lives inside an agent chat, and when the chat dies the thread dies with it; the only permanent records are a JSON state file, two facts snapshots and one archived feed page. This plan builds a small local Node program, `phone-sim`, that stores every player's phone (iMessage threads, Instagram DMs, the public feed), takes its numbers only from `cfb_save_reader` facts files, marks every line as draft until JR approves it, and shows it all in a phone-shaped page in a browser. Agents still write the words. The program keeps the record, enforces the rules and builds each agent's context, so a fresh session picks up a thread from the record and not from memory.

It also answers JR's second question (2026-12-11): whether to adopt Saintz OS — by patching it for several players and Dynasty, or by converting the Dynasty save into Road to Glory saves — instead of building. §2.0 compares the three routes. The recommendation is to build, and to run a cheap read-only spike on the adopt route in parallel.

**Delivers:**
- `tools/phone_sim/` — a Node 26 ES-module package with no runtime dependencies (`package.json`, `lib/*.mjs`, `cli.mjs`, `server.mjs`, `ui/`, `test/`).
- A data model in which every record carries a provenance and a canon state (`draft`, `proposed`, `canon`, `vetoed`), and canon records are append-only.
- CLI `node tools/phone_sim/cli.mjs <command>`: `import-legacy`, `import-opencode`, `facts add`, `context`, `draft add`, `say`, `packet`, `approve`, `veto`, `lint`, `checkpoint`, `serve`.
- A local web UI on `127.0.0.1:17440`: Messages, Instagram and Feed tabs, a week picker, draft vs canon styling, and JR's approval panel.
- A one-time, idempotent migration of Franklin's Week 1–2 record (state file, archived feed page, facts snapshots, and the Week 1 person-thread transcripts still in OpenCode's database) that changes no existing file.
- A rewrite of `PHONE_LAYER.md` saying which rules the program supersedes and which survive.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `PHONE_LAYER.md:3-8` says the layer is "replicated in chats, not in the game and not in code. No .fbmod, no save reader, no engine, no UI." `PHONE_LAYER.md:13-14`: "Each layer is a long-lived agent session; its conversation is the thread memory." | The plan supersedes that line explicitly (§2.9). A save reader already exists (S5), so the "no save reader" clause is already stale. |
| S2 | `PHONE_LAYER.md` §Persistence (lines ~404-445): agent memory is never a source of truth; state lives in `state/<slug>.json`, `state/facts/*.json`, and the College-section checkpoint. Only `<player>-college` / canon-timeline write state, after JR approves. | The program's store becomes the third durable place: the thread record. The write rule survives as a code rule (§2.6). |
| S3 | `state/kavon-franklin.json` holds `sessions.persons[]` (six live person sessions with OpenCode `session_id`s), `homepage_index.imessage` (ten entries), `national_profile` (2,100, Tier 0, one history row), `open_threads[]` (six) and `weekly_facts[]` (two snapshots). `state/treymane-davis.json` and `state/george-crawford.json` are seeds with nothing assigned. | The importer reads all of it. The state file stays the source for the national profile and the session roster (§2.7). |
| S4 | The Week 1 person-thread transcripts exist only in OpenCode: `/tmp/opencode/franklin-*-imessage.log` (about 330 KB across seven logs; `/tmp` is cleared on reboot) and `~/.local/share/opencode/opencode.db` tables `session_v2`, `session_message(id, session_id, type, seq, time_created, data)`, `session_part(message_id, session_id, ordinal, type, data)`. Amaya's session `ses_mu_1797027711_18881` has 35 messages there. | The Week 1 RP exists nowhere in the repo. `import-opencode` reads it from the database read-only (§2.8). The spike (§3) confirms that JR's own lines are recoverable in order. |
| S5 | `pipeline/save_reader/cfb_save_reader.mjs:39-43` gives the cornerstone targets. `:265-302` `readCfbSave` returns `{reader, reader_version, source_file, game_year, game_type, schema, schedule, players[]}`; each player has `games[]` with `stats` (raw `GameOffensiveStats` fields) and a resolved `game`. It opens a temp copy read-only (`:83-89`). | The program reads these JSON files and never opens a save itself. It does not depend on `madden-franchise`. |
| S6 | In `state/facts/dynasty-snapshot-2026-12-11-week2.json`, Franklin's Week 2 game has `season_year: 2` and `season_week: 2`; `schedule.latest_played` is a stale `NationalChampionship` row (franklin-college, M-4625 §4). | Week ids come from the player's own game rows, never from `schedule`. The calendar year is `season_year_base + season_year`, with `season_year_base = 2026` set in config (§2.3). |
| S7 | Week 2 has `RECEIVEYARDSAFTER 169` against `RECEIVEYARDS 162` (M-4622 §4, M-4625 §3). `DOWNSPLAYED` is a count with no team-plays denominator (M-4625 §2). | The facts layer has field flags (`suspect`, `no_denominator`). Grounding lint refuses a percentage built on `DOWNSPLAYED` and warns on a suspect field (§2.4). |
| S8 | "Nothing to record" is recorded on purpose: no injury, portal or Coach Trust in Weeks 1–2 (`kavon-franklin-hb.md` §2028 Week 1; M-4602; M-4625 §1). | An absence is a stored value, `{"field":"injury","value":"none_recorded"}`, never a `null` the next writer fills in (§2.3). |
| S9 | The approved Week 1 feed is archived verbatim at `state/phone/franklin-feed-2028-w1.md` (11 accounts, 16 posts, approved by JR, board M-4597/M-4614), together with five JR rulings: real mastheads, no LSU nag, no feed quotes ever, HawkWire and Belt After Dark recur, no follower counts. | The importer parses it into canon feed records and keeps the `.md` untouched. The five rulings become per-player lint rules (§2.5). |
| S10 | Named moments are JR's alone: "the 62-yarder" and the Week 2 75-yarder are unnamed `TBD-JR` (state `open_threads`, M-4625 §6). | Nothing in the program names a play. A draft that introduces a name for a play is linted as a canon candidate. |
| S11 | `pipeline/save_reader/package.json` uses `node --test test/*.test.mjs`. Node is v26.13.0, and `node:sqlite` `DatabaseSync` is available (checked 2026-12-11). | Tests use `node:test`. SQLite would need no native dependency if JR picks it (Q3). |
| S12 | `Mu_Network/` is a React 19 + Vite 8 + Tailwind 4 app with a build step. The coord daemon (`tools/coord_daemon.sh`) binds loopback and Tailscale and refuses browser requests. | The phone UI is its own loopback-only page with no build step (§2.10). Mu_Network is the wrong host: it is the league's public-facing frontend, and its build step slows iteration. |
| S13 | `CLAUDE.md` coordination plane: JR's authority is the server-held secret `MU_COORD_JR_TOKEN`, held only in JR's environment. | `approve`/`veto` require the same token, so an agent session cannot make anything canon (§2.6). |
| S14 | Saintz OS (the mod the layer imitates) is a closed Windows installer (`Saintz-OS-Setup.exe`, v1.4.1, 2026-11-08) with no published source and no licence. Its notes cover Road to Glory and high-school careers, one career at a time, and say nothing about Dynasty or several players. It writes followers, coach trust and NIL points into the newest save. ([v1.4.1 release](https://github.com/realsaintzdev/saintz-os-releases/releases/tag/v1.4.1)) | Patching it means changing a closed binary we have no right to modify. Its save writes break the read-only rule for the save of record. §2.0 weighs this. |

## 1. Scope

**In:**
- §2.0: the build-vs-adopt comparison, plus an adopt spike that is read-only and runs on save copies.
- The `tools/phone_sim/` package: model, file store, rules, facts ingest, grounding lint, context-pack builder, weekly packet, approval, checkpoint export.
- iMessage threads, Instagram DMs (gated by tier), and the read-only public feed, for any player who has a state file.
- A local web UI (read, compose JR's lines, approve) and a CLI that agents call.
- Migration of Franklin's Week 1–2 record, plus Davis and Crawford's seeded state files (nothing assigned yet).
- The `PHONE_LAYER.md` / `canonical_profiles/README.md` rewrite, and the PROJECT_SPEC entries.

**Out (non-goals):**
- No game integration: no Madden or CFB save writes, no `.fbmod`, nothing running inside the game.
- No network publishing: loopback only, no Tailscale exposure, no real social accounts, no outgoing posts.
- No prose generation inside the program, and no LLM API calls from it in this plan. Agents write every word (§2.2).
- No session spawning by the program. Canon-timeline stays the only spawner.
- No automatic follower-growth model. `<player>-college` still proposes the number; the program only derives the tier from it.
- No edits to profile Markdown (`kavon-franklin-hb.md` and the others). `checkpoint` prints a Markdown block that canon-timeline appends by hand.
- No patching or redistribution of Saintz OS, and no rewrite of the Dynasty save of record (§2.0).
- Phase 2, listed in §2.11 and not built here: a UI ↔ OpenCode bridge so JR can RP live from the phone page.

## 2. Design

### 2.0 Build or adopt (JR, 2026-12-11)

| Route | What it takes | What breaks | Verdict |
|---|---|---|---|
| **A. Patch Saintz OS** for several players and Dynasty | Reverse-engineer a closed, unlicensed Windows binary (S14), then re-patch it at every release (two releases in two days in November). | No right to modify or redistribute it, so we would own a fork of someone else's work. It writes into the save, which breaks "canonical save read-only". It has its own cast and its own idea of content, and knows nothing of Mama Rose, Amaya, JR's rulings or the approval flow. It reads one career at a time. | **No.** One legitimate variant: JR asks the developer (realsaintzdev) for Dynasty and multi-player support, or a read-only export. That costs a message, not a build. |
| **B. Convert the Dynasty save into Road to Glory saves**, one per cornerstone, so Saintz OS runs unmodified | Write CFB 27 career-mode saves with `madden-franchise` (CFB save writing is not verified in this repo; our writer is Madden-only), one save per player. | The single shared world — one league holding Franklin, Davis and later Crawford, with the same schedule and opponents — splits into three. Every week would need a re-conversion. Saintz OS would then write followers and coach trust into those saves, so its numbers would compete with our state file. It still knows nothing of our cast or approval flow, so we would build the canon layer anyway. | **Not as the main route.** Worth one spike (below) only to learn what makes a save "RTG". |
| **C. Build `phone-sim`** (this plan) | About four units of Node with no dependencies (§5). | Nothing upstream. We maintain it. | **Recommended.** It is the only route that keeps the shared Dynasty world, the read-only save, JR's approvals and the written cast. |

**Adopt spike (optional, runs alongside wave 1; needs `CLAIM · Madden PC` only for step 3):**
1. Read-only: with `madden-franchise`, open a copy of the Dynasty save and a copy of a throwaway RTG career save (JR makes one in CFB 27). List table names and the game-mode fields that differ. This answers what a conversion would have to write.
2. Point Saintz OS (save sync **off** in its settings) and Legend on Campus (a second save-reading companion app, per [creator posts](https://x.com/Jurrisco/status/2079374910586065218)) at a folder holding only a **copy** of the Dynasty save. Record whether either one reads it at all.
3. Report on the board. If a companion reads Dynasty natively, JR can use it as eye candy next to `phone-sim` (it shows the game; `phone-sim` holds canon). That changes no unit here.

### 2.1 Shape: one package, two surfaces

`tools/phone_sim/` is one Node package with three layers:

```
lib/        simulation core: model, store, rules, facts, lint, context, packet  (no I/O beyond the store)
cli.mjs     agent + JR entry point; every write goes through lib/store.mjs
server.mjs  node:http on 127.0.0.1:17440; JSON API over lib/ + static ui/
ui/         index.html, app.mjs, phone.css — plain ES modules, no build step
```

One package can serve both the core and the UI because the UI is just another client of `lib/`, as the CLI is. Trade-offs for Q1:

| UI option | For | Against |
|---|---|---|
| **Local web page (recommended)** | No build step and no dependency. Opens in Windows Chrome from WSL at `localhost:17440`. Easy to style like a phone. Agents never need it. | Needs a server running (`serve` in a tmux window). |
| Electron | Real app window and tray. | About 200 MB of dependencies, a Windows/WSL packaging problem, and a second runtime to keep updated. It buys nothing the web page lacks. |
| Terminal (TUI) | Lives in tmux beside the agents. | A poor phone feel: no bubbles, no images later, cramped feed. Fine as a fallback through `cli.mjs packet`. |

Language (Q2): plain JavaScript ES modules with JSDoc types, the same as `pipeline/save_reader`. Node 26 can run TypeScript by stripping types, but no other repo tool uses TypeScript.

### 2.2 Generation boundary

**Agents write every word. The program writes none.**

| The program does | Agents do |
|---|---|
| Store every message and post with provenance | Write the prose (person replies, homepage starters, feed posts) |
| Build the context pack for a thread (`context`): the person's full profile section copied verbatim, the thread transcript so far, that week's facts strip, open loops, the national-profile snapshot, and the person template from `PHONE_LAYER.md` | Decide respond, initiate or stay silent (README rule 6) |
| Gate who may DM: tier rules, the media-request exception (M-4597), max one thread per person per channel | Invent people (as `INVENTED-DRAFT`) and propose follower moves |
| Lint every draft against facts and JR's rulings (§2.5) | Fix drafts the lint flags, or argue the flag in the packet |
| Assemble the weekly packet and canon candidates (`packet`) | Send the packet to JR on the board, as today |
| Record JR's approvals and vetoes (`approve`/`veto`) | — |

An agent submits work with `draft add` (a JSON file of messages/posts). JR's own player lines come from the UI compose box or `say`. A thread therefore no longer needs its session alive to survive: a replacement session runs `context` and continues from the stored transcript.

### 2.3 Data model

Every record shares these fields:

```js
/** @typedef {{
 *   id: string,              // ulid-like: `${kind}_${Date.now().toString(36)}_${rand4}`
 *   player: string,          // state-file slug: "franklin"
 *   week: string,            // "2028-W02" (calendar year = season_year_base + facts season_year)
 *   canon: 'draft'|'proposed'|'canon'|'vetoed',
 *   origin: 'jr'|'agent'|'import'|'facts',
 *   by: string,              // "jr" | "<model> (<label>)" | "import:<source>"
 *   created_at: string,      // ISO real time
 *   approval: string|null,   // approval record id once canon/vetoed
 *   supersedes: string|null, // id of the record this one corrects (README rule 7)
 *   note: string|null
 * }} Base */
```

Record kinds (each extends `Base`):

- **`person`** — `{slug, name, kind: 'cast'|'generated'|'account'|'brand', tag: 'FIXED-JR'|'CANON-SPEC'|'INVENTED-DRAFT', profile_ref: "kavon-franklin-hb.md#Siblings"|null, profile_text: string|null, handle: string|null, followers: int|null}`. A generated person carries `profile_text` in full, and adults only.
- **`thread`** — `{id: "<player>:<channel>:<person>", channel: 'imessage'|'ig', person, session: {label, opencode_session_id}|null, status: 'active'|'dormant'|'closed', opened_week}`. **One per person per channel**: the id makes the max-two rule structural.
- **`message`** — `{thread, seq: int, author: 'player'|'person', in_world_at: "Sun 12:22 PM"|null, kind: 'text'|'voice_note'|'tapback'|'photo'|'system', body, inline: boolean}`. `author: 'player'` requires `origin: 'jr'` — **only JR writes the player's lines**, enforced in `store.append`.
- **`post`** — `{account (person slug), in_world_at, body, engagement: {likes, reposts, replies}|null, reply_to: post id|null}`.
- **`facts_week`** — `{file: "state/facts/....json", reader_version, sha256, game: {...resolved}, line: {...raw stats}, derived: {scrimmage_yds, touches, season_to_date...}, flags: {RECEIVEYARDSAFTER: 'suspect', DOWNSPLAYED: 'no_denominator'}, absences: [{field:'injury', value:'none_recorded'}, ...]}`. Always `canon: 'canon'` and `origin: 'facts'`: **facts are never draft** (M-4625 §6). They carry the file path and hash instead of an approval.
- **`profile_move`** — `{followers_ig, tier (derived), reasons[]}`. Proposed by college, canon on approval.
- **`candidate`** — `{type: 'new_person'|'status_change'|'named_moment'|'promise'|'feud'|'milestone'|'open_thread', text, refs: [record ids]}`.
- **`approval`** — `{decided_by: 'jr', decision: 'approve'|'veto'|'edit', items: [ids], board_ref: "M-####"|null, chat_note: string|null}`.
- **`ruling`** — `{rule_id, text, lint: {...}|null}` (§2.5).

Canon transitions: `draft → proposed` (when it enters a packet) → `canon` or `vetoed` (only through `approval`). A canon record is never edited. A correction is a new record with `supersedes` and a `note` (README rule 7). `played` exchanges (JR live in a thread) stay `draft` until a week's approval includes them, which matches today's "treat it as played, not written" (M-4621).

Config `tools/phone_sim/config.json`: `{ "season_year_base": 2026, "port": 17440, "data_root": "docs/canonical_profiles/state/phone", "state_root": "docs/canonical_profiles/state" }`.

### 2.4 Facts ingest

`lib/facts.mjs` exports `ingestFacts(snapshotPath, playerSlug, {seasonYearBase}) → facts_week[]`:

- It finds the player by `pgid` from the state file (`player.pgid_in_canonical_save`) and refuses a `found: false` player with "no game recorded" (it does not create an empty week).
- It makes one `facts_week` per `games[]` row, with week id from that row's `game.season_year` and `season_week`, and **never** from `schedule.latest_played` (S6).
- `derived` holds only arithmetic on the row and earlier rows (scrimmage yards = `RUSHYARDS + RECEIVEYARDS`, touches = `RUSHATTEMPTS + RECEIVECATCHES`, season-to-date sums). No rates that need data the save lacks.
- `FIELD_FLAGS` constant: `RECEIVEYARDSAFTER` is `suspect` when greater than `RECEIVEYARDS`; `DOWNSPLAYED` is always `no_denominator`.
- `absences` are added by `facts add --absent injury,portal,coach_trust` (college states them; the reader does not know them).
- It is idempotent: the same file hash for the same player and week is a no-op, and a different hash for an existing week is refused unless `--supersede` is given with a note.
- A player with TeamIndex 255 or another placeholder team gets `team: null` with `team_note: "placeholder — infer nothing"` (M-4619).

### 2.5 Rules and grounding lint

`lib/rules.mjs`:

- `TIERS = [{tier:0,max:10_000},{tier:1,max:100_000},{tier:2,max:500_000},{tier:3,max:1_500_000},{tier:4,max:Infinity}]` and `tierFor(followers)`, copied from the `PHONE_LAYER.md` table.
- `IG_GATE`: the minimum tier for each sender kind (`school_woman:1`, `local_business:1`, `city_woman:2`, `regional_brand:2`, `ig_model:3`, `national_brand:3`, `celebrity:4`); `media_request` and `cast` are always allowed. `store.append` refuses an IG thread whose person is below the gate.
- `assertOneThread(player, channel, person)`.

`lib/lint.mjs` exports `lintDraft(record, ctx) → [{level:'error'|'warn', code, span, text}]`:

- **`NUMBER_UNGROUNDED` (warn):** a number in the body that is not in that week's `line`/`derived`/game score/quarters, the season-to-date figures, or the checkpointed national profile. Clock times, ages and dates in `in_world_at` are exempt, and a number inside a span the agent marks `{texture}` (for example `{texture}13-year group chat`) is exempt. It is a warning, not an error, because "6 o'clock" is texture.
- **`RATE_NO_DENOMINATOR` (error):** a percentage near `snap`/`downs`.
- **`SUSPECT_FIELD` (error):** a number equal to a field flagged `suspect`.
- **`NAMED_MOMENT` (warn):** a quoted or capitalised nickname for a play ("the 62-yarder" as a title). It is raised as a `named_moment` candidate and never auto-accepted.
- **Ruling lints** from `rulings.json` per player, seeded from S9: `feed_no_quotes` (error: a quote attributed to the player in a `post`), `feed_no_follower_counts` (error: a follower or milestone number in a `post`), `no_lsu_nag` (warn: `LSU` in a post, so JR sees it).
- **`PLAYER_LINE_NOT_JR` (error):** `author:'player'` from any origin but `jr`.

The packet shows the lint result next to each draft, so JR sees every flag.

### 2.6 Approval, canon and who writes what

- `approve --player franklin --week 2028-W02 --items all|<ids> [--except <ids>] --ref M-#### [--note ...]` and `veto ...` need `MU_COORD_JR_TOKEN` in the environment, and it must match `MU_PHONE_SIM_JR_TOKEN_SHA256` in `config.json` (the program stores only the hash). There is no flag that bypasses this. The UI approval panel works only when `serve` was started with the token in JR's environment. Otherwise the panel shows read-only.
- `approve` refuses records with `error` lint unless each one is listed with `--override <id>:<reason>`. That keeps JR's word final while showing it was deliberate.
- **Agents write drafts only** (`draft add`, `facts add`, `profile propose`). Canon-timeline keeps the role "sole canon writer" by being the session that runs `checkpoint` and commits. The canon flip itself needs JR's token.
- On approval, `approve` also updates the state file (`national_profile`, `open_threads`, the `homepage_index` mirror) through a strict JSON patch, and writes a dated `updated_by: "phone-sim approve (<approval id>)"`. It never touches profile Markdown.
- `checkpoint --player franklin --week 2028-W02` prints the College-section Markdown (facts strip, approved threads summary, feed summary, open threads) for canon-timeline to append and commit, as today.

### 2.7 Persistence (Q3)

**Recommended: append-only JSON Lines in git**, under `docs/canonical_profiles/state/phone/<player>/`:

```
people.jsonl            persons and accounts
threads.jsonl           thread records
messages/<thread-id>.jsonl
feed/<week>.jsonl
facts.jsonl             facts_week records
candidates.jsonl
approvals.jsonl
rulings.json
```

- Every write is one appended line through `lib/store.mjs`, under a lock file `.<player>.lock` (`fs.openSync(path,'wx')` with a stale-lock timeout, the same pattern as the board). The current state of a record is its last line by id. Canon lines cannot be followed by a change line, only by a `supersedes` record.
- Why JSONL: it diffs in git, auditors read it, it survives with the repo, and the volume is tiny (estimate: a few hundred lines a week per player). It also matches the existing "JSON state file is the source of truth" habit.
- Option B (SQLite through `node:sqlite`): better queries, but a binary file in git or an untracked file that a backup has to cover. Use it only if the volume grows a hundredfold.
- `state/kavon-franklin.json` stays as it is and remains the source for `national_profile` and `sessions`. `phone-sim` reads it on every command, and writes it only through `approve` (§2.6).

### 2.8 Migration (Weeks 1–2 are not rewritten)

`import-legacy --player franklin` is idempotent: it keys on a source hash and skips anything already imported. It **reads only**. No existing file under `state/`, `state/facts/` or `state/phone/franklin-feed-2028-w1.md` is modified, and the test proves it by hashing them before and after.

- **State file:** persons and threads from `sessions.persons[]` and `homepage_index.imessage`. Thread-only entries (Jerome, Cell) become threads with no session. Uncle Ray is `dormant`. `dre-group-chat` becomes a `candidate` note, "exists unnamed; deliberately unwritten". Open threads become `candidate{type:'open_thread'}` records with their `TBD-*` status in `note`.
- **Starters:** every verbatim starter in `thread_state` becomes `message` rows with `canon:'canon'` and `approval:"legacy-2026-12-11-w1"` (one synthetic approval record citing the Week 1 checkpoint, `board_ref` M-4602/M-4614, `chat_note` "JR-approved Week 1 checkpoint, imported").
- **Feed:** the archived `.md` is parsed into 11 `person{kind:'account'}` and 16 `post` records, `canon:'canon'`, with the same legacy approval citing M-4597. The parse is checked by the count (11/16). The `.md` stays the citation of record.
- **Facts:** both snapshot files go through `ingestFacts` into 2028-W01 and 2028-W02, with the absences recorded for both weeks (S8).
- **National profile:** a `profile_move` 2,100 canon (W01). The proposed 3,500 and 6,400 moves become `proposed` (`TBD-JR`), not canon.
- **Week 1 RP transcripts:** `import-opencode --player franklin --thread franklin:imessage:amaya --session ses_mu_1797027711_18881` opens `~/.local/share/opencode/opencode.db` with `mode=ro`, reads the session's text parts in order, and keeps only the person's bubbles and JR's lines (agent tool output and system prompts are dropped). They are imported as `canon:'draft'` with `origin:'import'`. They happened live, but JR never approved the transcripts word for word. Starters already imported are matched and skipped. JR can approve them later as one item per thread.
- **Week 2:** facts only. Week 2 drafts in flight in sessions arrive through `draft add` when those sessions finish, or stay in their chats if JR keeps them there (Q5).
- Davis and Crawford: `import-legacy` creates empty player folders (no persons, no facts), because nothing is assigned.

### 2.9 What it supersedes in PHONE_LAYER.md, and what survives

| PHONE_LAYER rule | Under phone-sim |
|---|---|
| "No .fbmod, no save reader, no engine, no UI" (`:3-8`) | **Superseded** by a local program and UI. Still no `.fbmod`, still no save writes. |
| "Its conversation is the thread memory" (`:13-14`, §Persistence "Live") | **Superseded.** The thread record in `state/phone/<player>/` is the memory, and a session is a writer that can be replaced. |
| Max 2 sessions per person (one IG, one iMessage) | **Kept, and enforced as data**: one thread per person per channel. "One live session per thread" stays practice (Q5). |
| Person-prompt template assembled by hand | **Replaced** by `context <thread>`, which fills the same template from the record. |
| Homepage index and inline-exchange storage in the state file | **Moved** to `threads.jsonl`/`messages/`. `approve` keeps the state file's `homepage_index` as a mirror for readers that have not switched. |
| Inline replies forwarded by board HANDOFF | **Kept for MVP**: JR's line is recorded by `say`/UI, and the homepage still hands it on by board. The bridge (§2.11) removes the relay later. |
| Grounding rules (no invented numbers, invented people stay draft, people before plot, cross-player through canon-timeline, ages against `timeline.md`) | **Kept**. The first two are also linted. |
| Canon-timeline sole spawner and sole canon writer; spawn lazily; Muse Ember route | **Kept**. The program never spawns. Canon flips need JR's token. |
| JR approves what becomes canon; College section append-only (README rule 7) | **Kept and enforced**: canon records cannot change, corrections supersede. |
| Canonical save read-only, copy first | **Kept**. The program never opens a save; it reads reader JSON. |
| National profile tiers, normalisation, IG gate | **Kept**, encoded in `rules.mjs`. |

### 2.10 UI

`server.mjs` (`node:http`, binds `127.0.0.1` only, refuses any request whose `Host` header is not `localhost:17440` or `127.0.0.1:17440`):

- `GET /api/players` · `GET /api/:player/weeks` · `GET /api/:player/threads?channel=` · `GET /api/:player/threads/:id/messages` · `GET /api/:player/feed/:week` · `GET /api/:player/packet/:week` (packet + lint)
- `POST /api/:player/threads/:id/say` `{body}` (JR's line; the server is JR's process) · `POST /api/:player/approve` and `/veto` (token-gated, §2.6)
- `ui/`: a phone frame with three tabs. **Messages** shows a thread list with unread dots, then bubbles (player on the right in blue, person on the left in grey). **Instagram** shows the DM inbox, with an empty state "Tier 0 — no DMs" when gated. **Feed** shows posts with engagement. Draft records have a dashed outline and a "DRAFT" chip, vetoed ones are struck through, and canon is solid. A week picker sits at the top, and the approval drawer shows the packet with its lint flags.

### 2.11 Phase 2 (not in this plan): the live bridge

The UI compose box posts JR's line, and the server drives the thread's OpenCode session (`opencode run --session <id>` or the v2 API) with the context pack, then stores the reply as a draft. JR would RP from the phone page instead of the OpenCode window. It needs its own plan: process control, cost and quota, and the rule that the program drives sessions but never spawns them.

### 2.12 MVP for Week 3

The first version is useful when, for Franklin's Week 3:
1. Weeks 1–2 are imported and visible in the UI, Week 1 canon solid and the RP transcripts in draft.
2. `facts add` ingests the Week 3 snapshot with absences.
3. Homepages and person sessions get their context from `context` and submit through `draft add`.
4. JR reads the week's phone in one page and approves with `approve`. The state file and the College-section checkpoint text follow from it.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | JR's own lines in OpenCode sessions might not be stored as user messages in `session_message`/`session_part`, for example if typed in the TUI versus driven by `opencode run`. | Spike step 1 (below). | Import person bubbles only, and add JR's lines from the board/inline records. Mark the transcript `partial`. |
| R2 | Agent sessions skip the CLI and keep writing prose straight into chat. | The PHONE_LAYER rewrite makes `draft add` the only path into a packet, and `packet` shows only what is in the store. | The thread stays in the chat and is lost as before; canon-timeline refuses packets not built by `packet`. |
| R3 | Grounding lint is noisy (texture numbers), and agents learn to ignore it. | Run `lint` over the imported Week 1 feed (16 approved posts) in U2's test; the target is zero errors and fewer than 5 warnings. | Widen the exemptions (`{texture}` spans, number words). Keep errors narrow. |
| R4 | The `season_year_base = 2026` assumption is wrong for later seasons. | Check that W01/W02 map to 2028 and that the rollover week maps to 2029 when it happens. | Change one config value. The week ids in stored records are already explicit. |
| R5 | Two sessions append at once and corrupt a JSONL file. | Lock test in U1 (two writers, 200 appends each). | Locked single-line appends. The loader skips a torn last line and reports it. |
| R6 | Feed `.md` parse errors (hand-formatted). | U2 test asserts 11 accounts and 16 posts against the real archive, read-only. | Fall back to importing the page as one canon `post{kind:'archive'}` block that cites the file. |
| R7 | The adopt spike shows a companion app reads Dynasty natively. | Spike §2.0. | It changes no unit; JR may run it beside `phone-sim` for looks. Only a native Dynasty and multi-player tool that takes our cast and approvals would reopen §2.0. |

**Spike first (before wave 1, about 30 minutes, by the orchestrator, read-only):** open `opencode.db` with `mode=ro`, dump Amaya's session (`ses_mu_1797027711_18881`) message and part types in `seq` order, and confirm (a) JR's lines are present as user-type messages and (b) person bubbles can be told apart from tool chatter. That fixes `import-opencode`'s filter before U2 starts.

**Spike result (run 2026-12-11 by phone-sim-plan, read-only, Amaya's session):** R1 is cleared. `session_message` has 8 `user`, 20 `assistant` and 7 `idle` rows. JR's lines are `type='user'` rows, with the text in `session_message.data` JSON `.text` and the time in `.time.created` (epoch ms). The first `user` row is the spawn prompt (it starts `Your session label is`): drop it. Person bubbles are `session_part` rows of `type='text'` (JSON `.text`) on `assistant` messages whose text starts `**<Name>** · iMessage · <in-world time>`; each bubble is a line starting `> `. Every other assistant text (setup chatter), and the `reasoning` and `tool` parts, are dropped. Order by `session_message.seq`. All 7 JR lines and 8 Amaya bubble groups were recovered in order. The adopt spike (§2.0) is optional and does not block anything.

## 4. Tests (synthetic, offline, nothing touches a database or a save)

All of them use `node --test tools/phone_sim/test/*.test.mjs` with temp directories (`fs.mkdtempSync`). Fixtures are synthetic, except the read-only migration test, which copies the real Franklin files into a temp directory first.

- `test/store.test.mjs`: append and reload; last-line-wins; a canon record refuses a change line and accepts a `supersedes`; the lock holds with two writers (R5); a torn last line is skipped and reported.
- `test/rules.test.mjs`: `tierFor` boundaries (9,999 / 10,000 / 1,500,000); IG gate refuses a `city_woman` at Tier 1 and allows `media_request` at Tier 0; a second thread for the same person and channel is refused; `author:'player'` from an agent is refused.
- `test/facts.test.mjs`: synthetic snapshot → week ids from game rows while `latest_played` is ignored; derived scrimmage yards and touches; suspect flag when YAC > receiving yards; `DOWNSPLAYED` no_denominator; absent player refused; same-hash re-ingest is a no-op; a different hash needs `--supersede`; placeholder team → `team: null`.
- `test/lint.test.mjs`: an ungrounded number warns; a `{texture}` span is exempt; a snap percentage errors; a suspect number errors; a quote in a feed post errors under `feed_no_quotes`; a named-moment candidate is raised.
- `test/approve.test.mjs`: no token → refused; wrong token → refused; error lint without `--override` → refused; approve flips draft → canon and writes the approval; the state-file patch touches only the allowed keys.
- `test/context.test.mjs`: the pack contains the profile section verbatim, the transcript in order, only this week's facts, and the template text.
- `test/import_legacy.test.mjs`: on a temp copy of the real Franklin state, facts and feed `.md`: 6 person threads plus thread-only entries, 11 accounts, 16 posts, W01 and W02 facts, profile 2,100 canon and 6,400 proposed; source files' sha256 unchanged; a second run adds nothing.
- `test/import_opencode.test.mjs`: a synthetic SQLite file built with `node:sqlite` in the opencode schema subset (S4) → bubbles and JR lines in order, tool parts dropped, already-imported starters skipped, and the database opened read-only (a write attempt throws).
- `test/server.test.mjs`: the server binds loopback; a foreign `Host` gets 403; GET threads and feed return JSON; `say` appends with `origin:'jr'`; approve without a token in the server's environment gets 403.

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: Core library

- **Owns:** `tools/phone_sim/package.json` (new), `tools/phone_sim/config.json` (new), `tools/phone_sim/lib/model.mjs`, `lib/store.mjs`, `lib/rules.mjs`, `lib/facts.mjs`, `lib/lint.mjs`, `lib/context.mjs`, `lib/packet.mjs`, `lib/approve.mjs` (all new), `tools/phone_sim/test/store.test.mjs`, `test/rules.test.mjs`, `test/facts.test.mjs`, `test/lint.test.mjs`, `test/approve.test.mjs`, `test/context.test.mjs` (new)
- **Reads:** this plan §2.2–2.7; `docs/canonical_profiles/PHONE_LAYER.md`; `docs/canonical_profiles/state/kavon-franklin.json`; `docs/canonical_profiles/state/facts/dynasty-snapshot-2026-12-11-week2.json`; `pipeline/save_reader/cfb_save_reader.mjs:265-302`
- **Depends on:** none
- **Done when:** the library exports the functions named in §2.3–2.6, with no runtime dependencies, and all six test files pass.
- **Verify:** `cd tools/phone_sim && node --test test/*.test.mjs` → all pass; `node -e "import('./lib/store.mjs')"` shows no missing-module error.

### U2: CLI and migration importers

- **Owns:** `tools/phone_sim/cli.mjs`, `tools/phone_sim/lib/import_legacy.mjs`, `tools/phone_sim/lib/import_opencode.mjs` (new), `tools/phone_sim/test/import_legacy.test.mjs`, `test/import_opencode.test.mjs`, `test/cli.test.mjs` (new)
- **Reads:** U1's `lib/`; this plan §2.8; the spike result; `docs/canonical_profiles/state/phone/franklin-feed-2028-w1.md`
- **Depends on:** U1
- **Done when:** every §Delivers command except `serve` works; the migration test passes on a temp copy with source hashes unchanged; `lint` over the imported Week 1 feed reports 0 errors and fewer than 5 warnings (R3).
- **Verify:** `node --test test/import_*.test.mjs test/cli.test.mjs` → pass; `node cli.mjs --help` lists the commands.

### U3: Local server and phone UI

- **Owns:** `tools/phone_sim/server.mjs`, `tools/phone_sim/ui/index.html`, `ui/app.mjs`, `ui/phone.css` (new), `tools/phone_sim/test/server.test.mjs` (new)
- **Reads:** U1's `lib/`; this plan §2.10
- **Depends on:** U1
- **Done when:** `node server.mjs` (and `cli.mjs serve`, U2's lazy import) serves the three tabs over a fixture data root, with draft and canon styled apart, `say` working, and the approval drawer read-only without a token.
- **Verify:** `node --test test/server.test.mjs` → pass; `node server.mjs --data-root test/fixtures/demo` and `curl -s localhost:17440/api/players` → JSON.

### U4: Cutover (run the migration and rewrite the protocol)

- **Owns:** `docs/canonical_profiles/state/phone/franklin/**` (new, generated by `import-legacy`/`import-opencode`), `docs/canonical_profiles/state/phone/treymane-davis/`, `docs/canonical_profiles/state/phone/george-crawford/` (new, empty seeds), `docs/canonical_profiles/PHONE_LAYER.md`, `docs/canonical_profiles/README.md`. (U2 owns `cli.mjs` and adds `serve` as a lazy `import('./server.mjs')`, so U4 needs no code file.)
- **Reads:** §2.8, §2.9; the board for canon-timeline's claims
- **Depends on:** U2, U3
- **Done when:** canon-timeline has posted a `RELEASE` on `docs/canonical_profiles/**` for the cutover window; Franklin's Weeks 1–2 are in the store and visible in the UI; `PHONE_LAYER.md` carries the §2.9 table and the new weekly flow; the README points at `phone-sim`; `git diff --stat` shows no change to `state/*.json`, `state/facts/*`, `franklin-feed-2028-w1.md` or any profile `.md`.
- **Verify:** `node tools/phone_sim/cli.mjs packet --player franklin --week 2028-W01` prints 16 canon posts and the canon starters; `git diff --name-only HEAD -- docs/canonical_profiles/state/*.json docs/canonical_profiles/state/facts docs/canonical_profiles/*-*.md` is empty.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 0 | Spike (opencode.db read) | — | Fixes U2's transcript filter. The adopt spike runs alongside and blocks nothing. |
| 1 | U1 | spike | Everything else imports the core. |
| 2 | U2, U3 | U1 | Disjoint files (CLI/importers vs server/UI), both on U1's interface. |
| 3 | U4 | U2, U3 | Needs the working CLI and UI and a quiet canon window. It touches canon-timeline's folder. |

**File ownership check:**

| File | Unit |
|---|---|
| `docs/canonical_profiles/PHONE_LAYER.md` | U4 |
| `docs/canonical_profiles/README.md` | U4 |
| `docs/canonical_profiles/state/phone/franklin/**` | U4 |
| `docs/canonical_profiles/state/phone/george-crawford/` | U4 |
| `docs/canonical_profiles/state/phone/treymane-davis/` | U4 |
| `tools/phone_sim/cli.mjs` | U2 |
| `tools/phone_sim/config.json` | U1 |
| `tools/phone_sim/lib/approve.mjs` | U1 |
| `tools/phone_sim/lib/context.mjs` | U1 |
| `tools/phone_sim/lib/facts.mjs` | U1 |
| `tools/phone_sim/lib/import_legacy.mjs` | U2 |
| `tools/phone_sim/lib/import_opencode.mjs` | U2 |
| `tools/phone_sim/lib/lint.mjs` | U1 |
| `tools/phone_sim/lib/model.mjs` | U1 |
| `tools/phone_sim/lib/packet.mjs` | U1 |
| `tools/phone_sim/lib/rules.mjs` | U1 |
| `tools/phone_sim/lib/store.mjs` | U1 |
| `tools/phone_sim/package.json` | U1 |
| `tools/phone_sim/server.mjs` | U3 |
| `tools/phone_sim/test/approve.test.mjs` | U1 |
| `tools/phone_sim/test/cli.test.mjs` | U2 |
| `tools/phone_sim/test/context.test.mjs` | U1 |
| `tools/phone_sim/test/facts.test.mjs` | U1 |
| `tools/phone_sim/test/import_legacy.test.mjs` | U2 |
| `tools/phone_sim/test/import_opencode.test.mjs` | U2 |
| `tools/phone_sim/test/lint.test.mjs` | U1 |
| `tools/phone_sim/test/rules.test.mjs` | U1 |
| `tools/phone_sim/test/server.test.mjs` | U3 |
| `tools/phone_sim/test/store.test.mjs` | U1 |
| `tools/phone_sim/ui/app.mjs` | U3 |
| `tools/phone_sim/ui/index.html` | U3 |
| `tools/phone_sim/ui/phone.css` | U3 |

No path appears twice. U3's test fixtures (`test/fixtures/demo/`) belong to U3.

## 7. Spec changes when built

- Repository Layout: add `tools/phone_sim/` (package, `lib/`, `cli.mjs`, `server.mjs`, `ui/`, `test/`) and `docs/canonical_profiles/state/phone/<player>/` (JSONL store). Update the `canonical_profiles/` line: the phone layer is now chats plus `phone-sim`, not chats only, and the "no mod/engine/UI" wording goes.
- `cfb_save_reader.mjs` line: add "consumed by `tools/phone_sim` `facts add`".
- Any spec section on local ports: `17440` is the phone-sim loopback UI.

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q0 | Build our own (C), or adopt Saintz OS by patching it (A) or by converting the Dynasty save into RTG saves (B)? | **Build (C).** A means modifying a closed, unlicensed binary that writes into saves. B splits the one shared world into three saves, and we would still have to build the canon/approval layer. Optional: run the read-only adopt spike, and message the Saintz OS developer about Dynasty support. |
| Q1 | UI shape: local web page, Electron, or terminal? | **Local web page** on `127.0.0.1:17440`, no build step. |
| Q2 | Language/runtime: plain JS on Node 26, or TypeScript? | **Plain JS ES modules + JSDoc on Node 26**, matching `pipeline/save_reader`. |
| Q3 | Persistence: append-only JSONL in git, or SQLite? | **JSONL in git** under `state/phone/<player>/`, to diff, audit and keep with the repo. |
| Q4 | Generation: agents keep writing the prose (the program holds rules, context and record), or the program also generates? | **Agents write all prose.** The program stores, gates, lints and builds context. The live UI ↔ OpenCode bridge is a separate Phase 2 plan. |
| Q5 | Companion to the chat layer, or replacement? | **Companion that becomes the record.** Chats stay the place JR RPs, but nothing counts unless it is in the store, and packets come only from `packet`. Person sessions become replaceable writers. |
| Q6 | Import the Week 1 RP transcripts from OpenCode as draft (JR may approve them later), or leave them out? | **Import as draft.** They are otherwise one reboot or one OpenCode cleanup away from gone. |


## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | worktree-agent-a0f498a6d1f130d3e | .claude/worktrees/agent-a0f498a6d1f130d3e | merged (42/42 tests) | 2b1654bf |

## 10. Amendment (2026-12-12) — MuPhone is the UI; the week is simulated

JR decisions of 2026-12-12, recorded by canon-timeline (board M-4700 and
after). This section amends, and where it conflicts supersedes, §2/§5/§8.

1. **The UI is MuPhone.** The phone surface is the standalone iPhone 18
   simulator (`MuPhone/`, git submodule → `github.com/jrereyi2000/iPhoneSim`),
   run on PC2 beside CFB 27. Its loopback client
   (`src/simulator/phoneSimClient.ts`) already parses our record shapes and
   filters `canon === 'vetoed'`. **U3's `ui/` is dropped**; U3 becomes
   `server.mjs` only — an adapter to MuPhone's contract:
   `GET /api/players`, `GET /api/:player/weeks`,
   `GET /api/:player/threads?channel=imessage|ig`,
   `GET /api/:player/threads/:id/messages`, `GET /api/:player/feed/:week`,
   `POST /api/:player/threads/:id/say` (appends a JR draft line). Plus two
   agent-only surfaces: the context pack for a thread and a bulk draft add.
   The shapes are fixed by the client: threads `person`/`person_name`/
   `handle`/`last_message`; messages `seq`/`author`/`message_kind`/
   `in_world_at`/`body`; feed `account`/`engagement`; `canon` on every row.
2. **Sessions are deprecated** (JR, 2026-12-12). No per-player or
   per-person chat sessions in the loop. Thread memory is the store.
3. **The week is simulated end to end**, including the player's own lines
   (JR, 2026-12-12). The program gains three commands:
   `simulate --player --week` (build a run: thread states of play, both
   sides of every thread, feed page, profile move, candidates; lint every
   draft), `packet --player --week` (the digest at
   `state/phone/<player>/weeks/<week>/packet.md`), and
   `approve --player --week` (one approval record promotes a run).
   Re-runs abandon the old run id; nothing is deleted.
4. **Simulation rules are part of the protocol** (PHONE_LAYER.md §Weekly
   checkpoint v3): player voice card; no commitments in simulated player
   lines (promises, deals, milestones, school choices become candidates);
   facts first; silence is the default, ≤6 messages per thread per week and
   ≤2 hot threads; in-world time after the game; a continuity ledger in
   every digest; one canonical run per week.
5. **Approval stays explicit per week** (silence is not approval) until JR
   replaces it with auto-approve plus a veto window.
6. **Bootstrap:** one preseason-2029 catch-up issue (2028 close-out:
   transfer, Oregon move, Amaya distance, family reaction, profile to
   410k) approved once, then weekly from 2029 Week 1.
7. **Q1/Q5 of §8 are superseded**: the UI question is settled (MuPhone),
   and the layer is not a companion to the chat sessions — it replaces
   them. Q4 stands in its end state: prose is generated by a simulation
   run (agent or, later, the project's own LLM pipeline), never by a live
   session holding state.

**Remaining build:** U2 (`cli.mjs`, importers) + the amended U3
(`server.mjs`, no UI) + `simulate`/`packet`/`approve`; then the U4
migration, which must not change the 2028 canon, `state/*.json`,
`state/facts/*` or any profile `.md`.

### 10a. Amendment (2026-12-12) — box score and depth chart are week facts

JR direction: the packet carries the **entire box score** of the week, not
just the player's line, and the timeline must be **aware of the depth
chart**. Verified against the save (read-only probes, 2026-12-12):

- **Box score is readable for the current season.** Per-player game rows
  live in `GameOffensiveStats`, `GameDefensiveStats`, `GameKickingStats`,
  `GameOLineStats`, `GameOffensiveKPReturnStats` and
  `GameDefensiveKPReturnStats`; `Player.GameStats` references them and each
  row resolves its `SeasonGame` (both teams, score, quarters). A team's
  players can be selected by `Player.TeamIndex`, so one week's box score
  costs a scan of the two rosters per game.
- **Depth chart is fully readable.** `Team.DepthChart` → a `DepthChart`
  row → one field per position (`QB`, `HB`, `PWHB`, `3DRB`, `WR`, `SLWR`,
  `TE`, …) → a `Player[]` holder with `Player0…Player5`, i.e. the full
  six-deep order. Each slot resolves to a Player (name, position, OVR,
  class, pgid). Oregon's HB room reads Franklin 94, Arrington 82, Lee 78,
  James 73; ULM's reads Gafney 85, Williams 85, Lewis 85, Kavanagh 76.
- **The live save keeps only the current season; checkpoints keep the
  rest.** In the preseason-2029 save, the 2028 regular season's per-game
  rows are gone (only 48 postseason `SeasonGame` rows remain), and the
  depth chart is current-state only. **But `DYNASTY-TEMP` is an
  end-of-2028-season checkpoint** (JR, 2026-12-12) in the canonical save
  folder, so the 2028 season can be backfilled from it, and the live save
  supplies 2029 week by week. The prototype must verify both.

**Reader v3 scope (adds to `cfb_save_reader.mjs`):**

- `--week <seasonYear> <week>` → `state/facts/weeks/<season>/W<nn>/box.json`
  (all games that week: game id, teams, score, quarters, per-player rows by
  category, derived team totals) and `schedule.json`.
- `--depth` → `depth.json` (every team's six-deep chart; players by
  pgid/name/pos/OVR/class) and the player's own slice.
- `meta.json`: save sha256, reader version, read_at, season/week, counts.
  Idempotent by hash. A missing box/depth for a played week is an error in
  the weekly checkpoint, not a silent skip.

**Store changes (`tools/phone_sim`):**

- `facts_week` gains `box_score: {file, sha256, game_id, team_totals}` and
  `depth_chart: {file, sha256, team, position, rank, room: [{pgid, name,
  pos, ovr, class}]}`. The week files are shared across players; the store
  holds references, never copies.
- The context pack and packet render the box score and the relevant depth
  charts; the lint may use box-score names/numbers as the grounding set.

**Caveat on `--depth --week` (canon-timeline, 2026-12-12):** the flag
writes the save's **current** chart beside the week's box, so a backfill
from an end-of-season checkpoint labels the end-of-season chart with that
week's id. It is not a historical chart. Only a live week's capture is
truly that week's chart; backfilled depth is context, not week fact.
