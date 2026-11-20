# Project Mu: Voice Cast Scaffolding Plan

**Status:** built and on main (2026-11-19), all three waves; awaiting audit.
**Builds on:** [`OPEN_DECISIONS.md`](../reference/OPEN_DECISIONS.md) **D34** (Gemini 3.8 TTS for the ~64 named cast;
Kokoro keeps the players), [`VOICE_AGENTS_FEASIBILITY.md`](../reference/VOICE_AGENTS_FEASIBILITY.md) §10 (the measured
spike), [`REGIONAL_ACCENT_POC_PLAN.md`](REGIONAL_ACCENT_POC_PLAN.md) (the **players'** layer — a different question, not
touched here), PROJECT_SPEC §3.3f (GM personas), §3.3p (personality lifecycle), §7.8 (Agent Wire desk), §7.11 (pressers).

**Goal:** build the machinery that designs and uses the cast's voices **now**, without designing a single voice, so that
the day the sim league reaches 2034 the whole run is one command. The reason is JR's: a voice designed for a 2027 sim
season is wasted work, because the 2034 league's GMs, owners and media may be different people, and Gemini's 200-voice
project cap makes every wasted design cost a slot that a real 2034 voice then cannot have.

**Delivers:**
- `python3 -m tools.voice_cast cast --season S` — the speaking cast for a season, derived from the database, with the
  cap accounting.
- `python3 -m tools.voice_cast brief --season S` — one deterministic design brief per person, hashed.
- `python3 -m tools.voice_cast design --season S [--limit N] [--dry-run]` — Voice Design calls, idempotent, capped.
- `python3 -m tools.voice_cast render --person KEY --text …` — one cached line in that person's voice.
- `python3 -m tools.voice_cast report` / `listen` — the registry as a table, and a listen page for JR per voice.
- `python3 -m tools.voice_cast probe` — the two Live-API questions (text-out modality, designed voice).
- `data/voice_cast/registry.json` — person → `voice_...`, brief hash, TTL, spend (git-ignored).

**JR's answers (2026-11-19):**
- **Q1 — the cast and the beat's voices:** **stock (catalogue/prebuilt) voices for the beat reporters, so those slots stay
  free.** Everything else is designed: the 32 GMs, the owner, the 27 nationals, and the head coaches (who answer at the
  presser and therefore must speak). That is **60 designed voices** for GMs + owner + nationals, **92** with the head coaches,
  and **0 slots** for the beat's 32 (or 66) voices. It leaves 108 slots of the 200 free for the turnover the sim will create.
- **Q2 — the registry lives in a JSON file** under `data/voice_cast/`.
- **Q3 — yes: every voice is approved per voice on the listen page** before a production render. That includes a stock
  assignment, which is cheap to change but still JR's to accept.
- **Q4 — JR runs the 2034 data session himself.** The scaffold's job is to make that a single command with a dry-run estimate
  in front of it; it does not schedule the run.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | A GM tenure carries `gm_profiles.voice_card`, "the register he talks in (in speech terms, not adjectives)", `CARD_KEYS = ("register", "samples", "tics", "avoids", "wants")` (`engines/gm_voices.py:4`, `:15`, `:33`; `parse_card` `:53`) | The design brief for a GM is **already authored** — it is the voice card. The brief unit reads it; it does not invent prose. |
| S2 | One invented GM per team, stable across seasons, name and bio from one model call or a seeded pool (`engines/gm_personas.py:1-8`); `FIRST_TENURE = 2030` (`:27`); `read_teams(cur, season)` `:255`, `read_open(cur)` `:266` | **The 2034 GM set is a query, not a list.** GMs are hired and replaced by the carousel, so a person in 2026 may be gone by 2034. `FIRST_TENURE = 2030` means every GM alive in 2034 was created by the sim. |
| S3 | Writer/media personas are 40 archetypes seeded per identity (`newsroom/config/agent_personas.json`; `newsroom/personas.py:478` `seed_writers_to_db`) | Media voices are stable across seasons — the one part of the cast whose identity does not depend on the sim. 40, not 32. |
| S4 | Owners have reviewed profiles and a lifecycle alias (`personality/owner_profiles.py:262` `lifecycle_entries`, `db-owner` on `team_owners`) | Owners' briefs come from their reviewed profile, like coaches'. `team_owners` is empty in a tuning DB until `ensure_owners` runs (builder-81). |
| S5 | The owner inbox kind exists and says so: "the owners' identities exist in the league (U6's `team_owners` and the lifecycle batch)" (`engines/inbox/kinds/owner.py:20`) | Owners **want** a voice; the speaking surface is already built and waiting. |
| S6 | There is no TTS code in the repo — no synthesis, no cache, no registry, no spend log (`engines/`, `newsroom/`, `tools/` searched for `tts`/`speech`/`text_to_speech`) | Everything in this plan is new surface. Nothing to retrofit. |
| S7 | The spike's own record shape (`data/reference/voice_spike/created_voices.json`): `voice_id`, `display_name`, `model`, `type: "prompted"`, `gender`, `accent`, `create_wall_s`, `duration_s`, `usage`, **`expire_time`** | This is the registry row, already proven. `expire_time` is the 1-year TTL and must be tracked from day one. |
| S8 | Documented limits: **200 stored voices per project** (prompted + replicated share it), **1-year TTL from last use**; multi-speaker is **two prebuilt speakers only**; the Live API documents `prebuilt_voice_config` only, and its `response_modalities` examples are `["AUDIO"]` (`VOICE_AGENTS_FEASIBILITY.md` §10, the model and Live docs) | The cap is the central accounting problem. Retirement frees nothing until the TTL expires. Live text-out and custom voices on Live are **unverified** — hence the probe. |
| S9 | `engines/spoken.py` already turns names, picks and rounds into speakable forms (`spoken_name` `:31`, `spoken_pick` `:59`) | The render unit reuses it, so a line says "Jalen Carter", not "J.C." — the spike found names and picks clean, and this keeps that advantage. |
| S10 | Measured spike cost and latency: **$0.0117–0.0168/1k chars** Flash (mean $0.0143), **$0.0122–$0.0129** Flash-Lite; streaming TTFA **1.139–1.703 s**, with two **135 s** tail stalls; design previews ≈ **$0.0069** each (list-equivalent) | Design is cheap (104 voices ≈ $0.72). Synthesis is where money and risk are, so **caching is not an optimisation, it is the cost model**, and the retry/filler is mandatory. |

## 1. Scope

**In:**
- The cast for a season, from the database: GMs (open tenure at that season), owners (`team_owners`), media (the 40
  writer personas), optionally head coaches.
- A deterministic design brief per person, derived from the persona data that already exists.
- A voice registry with the cap, TTL and spend accounting, failing closed on a corrupt file.
- Voice Design calls that are idempotent per brief and refuse to exceed the cap.
- Cached rendering of a single line, with a timeout, one retry and a pre-rendered filler.
- The two-question Live probe.
- A report and a listen page, so JR approves voices one by one.

**Out (non-goals):**
- **Designing any voice now.** The scaffold ships; the run waits for the 2034 cast. Nothing in this plan spends a design
  slot.
- The **players'** layer (2,847 voices; Kokoro blends vs the 217 `en-US` library voices) — that is
  `REGIONAL_ACCENT_POC_PLAN.md`, reframed to players only under D34.
- A duplex pipeline. The probe only *answers* whether one is possible on Gemini; a build is a later plan gated on a
  measured sub-500 ms budget.
- Re-designing the four spike voices; they stay as spike artifacts in `data/reference/voice_spike/`.
- Any change to how a line is *written* (the voice register work in `engines/gm_voices.py` and the inbox) — this plan
  only asks what the voice sounds like, not what it says.
- Diarised dialogue mixing, background audio, and any audio in the web UI.

## 2. Design

### 2.1 The cast is a query (`tools/voice_cast/cast.py`)

```python
CAST_ROLES = ("gm", "owner", "media", "coach")
CAP = 200                     # Gemini's stored-voice project cap (VOICE_AGENTS_FEASIBILITY §10)

STOCK_ROLES = ("media:beat",)          # Q1: the beat is assigned from the catalogue, never designed

def cast(cur, season, *, roles=("gm", "owner", "media")) -> list[dict]:
    """[{"person_key", "role", "team", "display_name", "voice_source", "persona_source", "brief_input"}]
    voice_source is "stock" for a beat reporter (no slot, no TTL) and "design" for everyone else."""

def summarise(people, registry) -> dict:
    """{by_role: {...}, total, designed, headroom, dormant, expiring_within_days}"""
```

- `person_key` is **stable and never a name**: `gm:<gm_profiles.id>`, `owner:<team abbreviation>`,
  `media:<persona_id>`, `coach:<coaches.id>`. A replacement GM is a different person and therefore a different voice;
  that is the whole reason the key is an id.
- GMs come from `gm_profiles` open at the season (`end_season IS NULL OR end_season >= season`, `start_season <= season`),
  which is the same shape as `engines/gm_personas.read_open`.
- Owners come from `team_owners` (`end_season IS NULL`); if the table is empty the command says so and names `ensure_owners`
  rather than inventing owners.
- Media comes from the writer persona rows (`persona_sliders` where `persona_type='writer'`).
- `brief_input` is the raw persona material the brief unit needs, gathered here so the brief unit is pure.

**Cap arithmetic, stated plainly** (measured 2026-11-19, and settled by Q1): **32 GMs + 1 owner + 27 nationals = 60
designed voices**, **92** with the 32 head coaches, and the **beat's 32–66 voices are stock**, so they spend **no slots** and
carry no TTL. That leaves **108 of the 200** free for the turnover the sim will produce. All 64 coordinators would add 64
designed voices (156 with coaches) — out of scope for now. `summarise` refuses a cast whose *designed* total would exceed
`CAP`, counting stored voices only, and reports the stock assignments separately.

### 2.2 The brief is derived, hashed and reproducible (`tools/voice_cast/brief.py`)

```python
def brief_for(person, persona) -> dict:
    """{"persona_key", "display_name_hint", "gender", "accent_target", "age_band", "pace",
        "register", "style_hint", "brief_text", "brief_sha256"}"""
```

- A GM's `register` is the authored `gm_profiles.voice_card` (`gm_voices.parse_card`), which is speech-terms guidance
  already (`engines/gm_voices.py:15`). Fall back to the trait template when a card is missing, exactly as
  `gm_voices._card_for` does.
- An owner's and a coach's come from their reviewed profile's `voice` block (`personality/owner_profiles.py`,
  `personality/coach_profiles.py`).
- A media persona's come from its archetype entry.
- `accent_target` is a **designed attribute**, not a clone: a market-derived target (team city/region) that the brief
  states, so the spike's Southern-vs-General-American result is reproduced deliberately rather than by luck. For a named
  real-world counterpart the brief may instead target **likeness** — JR has ruled that allowed for this private build
  (**D37**), which lifts the old "never clone a named person" stance for the cast. Note the API constraint either way: the
  `replicated` type wants reference *and consent* audio we do not have, so likeness is reached by **design/remix**, and it
  spends a stored slot exactly like any other custom voice.
- `brief_sha256` is the sha of the canonical JSON of everything except the hash. **Design is idempotent on it**: a
  re-design happens only when the brief changes or the voice expires.

### 2.3 The registry is the money and the cap (`tools/voice_cast/registry.py`)

File: `data/voice_cast/registry.json` (git-ignored, next to the spike's artifacts). Atomic write (temp + rename).
**Fails closed**: an unreadable or schema-invalid file raises and writes nothing — the same lesson builder-79's audit
found in `tools/madden_pilot/jobs.py:703-709`, where a corrupt read was treated as empty and the next write wiped every
other record.

```python
class Registry:
    def load(path) -> "Registry"        # raises RegistryError on a bad file; never returns empty
    def get(person_key) -> dict | None
    def put(row) / def retire(person_key, reason)
    def active() -> list                # status == "active"
    def headroom(cap=CAP) -> int        # cap - (active + dormant-not-expired)
    def spend(run_id, kind, person_key, usd, tokens=None)   # append-only ledger
```

A row is S7's shape plus `person_key`, `brief_sha256`, `stock`, `created_at`, `last_used_at`, `status`, `preview_path`.
`headroom` counts **stored voices only** (`stock: false`), and counts a retired one as occupying a slot **until its
`expire_time` passes**, because the API's TTL is one year from last use (S8) and nothing in the docs promises a delete verb
(R3). A `stock: true` row is a **catalogue reference**: no slot, no TTL, and swapping it costs nothing but a re-render.

### 2.4 Design (`tools/voice_cast/design.py`)

```python
def assign_stock(client, person, brief, registry) -> dict      # catalogue match, no design, no slot
def design_one(client, brief, registry, *, model="gemini-3.8-flash-lite-tts", dry_run=False) -> dict
def design_cast(client, season, *, limit=None, dry_run=False, registry, cast, briefs) -> dict
```

`assign_stock` is the Q1 path and it costs **nothing**: it filters `client.voices.list(...)` by the person's accent target,
gender and pitch, picks one deterministically (a stable hash of `person_key`, so a re-run proposes the same voice), and
records a `stock: true` row. `design_cast` then handles **only** `voice_source == "design"` rows, so the cost estimate and the
cap guard cover exactly the 60/92 designed voices and nothing else. (The library audit measures how many stock candidates
exist before this is built; if a filter has no candidates, `assign_stock` records the gap rather than designing instead.)

- `POST /v1beta/voices`, `type="prompted"`, which returns a persistent `voice_...` **and a `sample_audio` WAV preview**
  (the spike used exactly this path).
- Order of guards, all before any call: cast summary → `headroom` → the season check → `--limit`.
- **The season check is the deferral JR asked for.** `design` requires `--season` and refuses a season that is not the
  league's current season unless `--force`, so a 2034 run cannot happen by accident and a 2027 run cannot be started
  because someone typed the wrong flag.
- `--dry-run` prints the cast, the briefs and the estimated spend ($0.0069 × N, from S10) and calls nothing.
- Idempotent: a person with a live voice and the same `brief_sha256` is skipped and reported as `reused`.
- Every call writes: the registry row, the preview WAV under `data/voice_cast/previews/`, and one `spend` ledger entry.

### 2.5 Render, cache, filler (`tools/voice_cast/render.py`)

```python
def render_line(client, voice_id, text, *, style=None, model="gemini-3.8-flash-lite-tts",
                timeout=8.0, retries=1) -> bytes
def render_cached(...) -> {"path", "from_cache", "seconds", "usd"}
def filler(person_key) -> bytes        # the pre-rendered "one moment" line
```

- Unary request, `response_format={"type": "audio"}` → WAV with a RIFF header, written straight to disk (no wrapper;
  that is the 3.8 change).
- `speech_metadata.style` carries the turn's delivery; the text is the verbatim line, passed through `engines/spoken.py`
  for names and picks (S9).
- Cache key: `sha256(voice_id | text | style | model)`, files under `data/voice_cast/cache/`. Cached audio is the cost
  model (S10), not an optimisation.
- **Timeout 6–8 s, one retry, then the filler.** Two runs in the spike stalled at 135 s; a stall must never reach a page.
- The timeout is enforced client-side and the render reports `timeout` explicitly, so the caller can decide.

### 2.6 The CLI, the report and the listen page (`tools/voice_cast/__main__.py`, `listen.py`)

`cast`, `brief`, `design`, `render`, `report`, `listen`, `probe` — `report` prints the registry as a table (person, team,
voice, accent, created, expires, status, spend); `listen` writes a single HTML page with one row per voice: the preview
WAV, the brief, and an approve/reject box, so JR's approval is per voice and recorded in the registry as
`approved_by: JR`, `approved_at`. Missing approval is not a blocker for design, only for a production render.

### 2.7 The probe (`tools/voice_cast/probe.py`)

Two questions, four cents at most, no design slots:
1. Does `gemini-3.8-live` accept `response_modalities=["TEXT"]`? (Undocumented on this model; it is step 1 of a
   half-cascade.)
2. Does it accept a **designed** `voice_...` (`type="prompted"`), as opposed to the **replicated** voice the spike saw
   rejected (`APIError 1007: Replicated voice is not supported for this model`)?

Writes `data/voice_cast/probe_<date>.json` with the exact request, the exact error or the TTFA, and the spend. It does not
build a cascade.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | The 2034 cast is not known and will not be until the sim reaches it; GM turnover changes identities | Run `cast --season 2026` and `--season 2027` today: the command must work against any season with zero designs | The scaffold is still correct; only the run waits. This is the plan's whole premise. |
| R2 | A tuning DB may have no `team_owners` rows (measured: 0 in `madden_tune_p5_02`) | `cast` reports the count and names `ensure_owners` (builder-81) rather than inventing owners | Owners are absent from the cast until their rows exist; the run reports it |
| R3 | The API may have no voice-delete verb, so a retired voice holds a slot for a year | The probe and the design response are checked for a delete/expire field (`expire_time` is present in S7) | `headroom` counts dormant voices; a full cap blocks new designs until TTL |
| R3 **CLOSED 2026-11-19** | **`client.voices.delete(id)` exists** and frees the slot immediately: 14 calls returned `{}` and the voice left the next listing, 18→17 and 15→4 stored (§9.6) | Measured by the library audit | `headroom` can count only the live set; the 1-year TTL is a backstop for abandoned voices, not the only way back |
| R4 | Spend: design is cheap (~$0.72 for 104), synthesis is not ($0.0122–0.0129/1k chars) | `--dry-run` estimates before every run; the ledger records actuals | A cap flag per run (`--max-usd`, default $2) refuses beyond it |
| R5 | The rendered line may not match the designed voice's preview | The listen page plays both, and the spike already showed preview→line consistency held | A voice is re-designed; the registry keeps the brief that produced it |
| R6 | Live text-out and custom voices on Live are unverified (S8) | The probe (2.7) | Phase 2 stays a cascade or waits; phase 1 (cached renders) is unaffected |
| R7 | A season's cast may exceed the cap if coaches are included (200 exactly) | `summarise` refuses an over-cap cast before any call | JR's Q1 decides the composition |
| R7 **MOOT for assignment 2026-11-19** | The cast never reaches the cap if its seats are **assigned** from the library rather than designed: 126 (158 with coaches) needs **0 slots** (§9.3) | The library audit's coverage pass | The cap binds only on the number of voices deliberately designed or remixed |

**Spike first:** none. The scaffolding is testable against 2026 today; the probe is a unit, not a gate, because it only
changes phase 2.

## 4. Tests (synthetic, no live DB, no network)

- `tests/test_voice_cast_cast.py` — the person keys are ids, not names; a replacement GM yields a different key; an empty
  `team_owners` names `ensure_owners`; the cap arithmetic counts dormant-not-expired **and ignores stock rows**; an over-cap
  cast is refused; every beat reporter is `voice_source: "stock"` and every GM/owner/national `"design"`.
- `tests/test_voice_cast_brief.py` — the same persona yields the same `brief_sha256` twice; changing the register changes
  it; a missing card falls back to the trait template; a GM brief carries the card's register verbatim.
- `tests/test_voice_cast_registry.py` — a corrupt file raises and writes nothing (the other rows survive); `retire` keeps
  the row and `headroom` stays consumed until expiry; the spend ledger is append-only; an atomic write leaves no partial
  file.
- `tests/test_voice_cast_design.py` — with an injected fake client: idempotent on `brief_sha256`; the season guard refuses a
  non-current season without `--force`; `--dry-run` makes no call and prints the estimate; the fourth guard order holds
  (no call when headroom is 0); **`assign_stock` records a `stock: true` row and makes no create call**; the same person twice
  proposes the same catalogue voice; a filter with no candidates records a gap instead of designing; `design_cast` never
  touches a `voice_source: "stock"` person and its estimate counts designed voices only.
- `tests/test_voice_cast_render.py` — the cache key changes with style and model; a timeout produces the filler and the
  `timeout` flag; a second identical call is `from_cache: True` and costs nothing.
- `tests/test_voice_cast_cli.py` — every subcommand's `--help` exits 0; `design` on a season with an empty registry writes
  nothing.

Run with `pytest -m "not integration"` on those files. Nothing here touches a database or the network.

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: the cast query and the cap

- **Owns:** `tools/voice_cast/__init__.py` (new), `tools/voice_cast/cast.py` (new), `tests/test_voice_cast_cast.py` (new)
- **Reads:** `engines/gm_personas.py:255`/`:266`, `newsroom/personas.py:478`, `personality/owner_profiles.py:262`,
  `engines/inbox/kinds/owner.py:20`
- **Depends on:** none
- **Done when:** `cast(cur, 2027)` returns one row per open GM, owner and media persona with an id-based `person_key` and the
  right `voice_source` (beat = `stock`, the rest = `design`); `summarise` reports the by-role counts, the designed total, the
  stock count, headroom and an over-cap refusal.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_voice_cast_cast.py` → all pass.

### U2: the deterministic brief

- **Owns:** `tools/voice_cast/brief.py` (new), `tests/test_voice_cast_brief.py` (new)
- **Reads:** `engines/gm_voices.py:15`/`:53`/`_card_for`, `personality/owner_profiles.py`, `newsroom/config/agent_personas.json`
- **Depends on:** U1 (the `brief_input` shape, fixed in §2.1)
- **Done when:** `brief_for` returns the §2.2 dict for a GM, an owner and a media persona; the same input yields the same
  `brief_sha256`.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_voice_cast_brief.py` → all pass.

### U3: the registry, the cap and the ledger

- **Owns:** `tools/voice_cast/registry.py` (new), `tests/test_voice_cast_registry.py` (new)
- **Reads:** `data/reference/voice_spike/created_voices.json` (the row shape), `tools/madden_pilot/jobs.py:703-709`
  (the fail-open lesson)
- **Depends on:** none
- **Done when:** load/put/retire/headroom/spend behave as §2.3, and a corrupt file raises instead of reading empty.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_voice_cast_registry.py` → all pass.

### U4: design

- **Owns:** `tools/voice_cast/design.py` (new), `tests/test_voice_cast_design.py` (new)
- **Reads:** `VOICE_AGENTS_FEASIBILITY.md` §10.1/§10.2 (the call shape), `tools/voice_cast/registry.py`, `cast.py`, `brief.py`
- **Depends on:** U1, U2, U3
- **Done when:** with a fake client, a cast of three designs three, a second run reuses all three, the season guard refuses,
  `--dry-run` calls nothing, headroom 0 blocks, and a stock person is assigned from the catalogue without a create call.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_voice_cast_design.py` → all pass.

### U5: render, cache and filler

- **Owns:** `tools/voice_cast/render.py` (new), `tests/test_voice_cast_render.py` (new)
- **Reads:** `engines/spoken.py:31`/`:59`, `VOICE_AGENTS_FEASIBILITY.md` §10.3
- **Depends on:** U3 (the ledger), U2 (the style hint shape)
- **Done when:** one line renders to a WAV, a repeat is served from cache at zero cost, a timeout yields the filler with a
  `timeout` flag, and a name goes through `spoken_name`.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_voice_cast_render.py` → all pass.

### U6: the CLI, the report and the listen page

- **Owns:** `tools/voice_cast/__main__.py` (new), `tools/voice_cast/listen.py` (new), `tests/test_voice_cast_cli.py` (new)
- **Reads:** every module above
- **Depends on:** U1–U5
- **Done when:** `python3 -m tools.voice_cast --help` lists the seven subcommands; `report` prints the table from a fixture
  registry; `listen` writes an HTML page whose rows carry the preview path, the brief and an approve/reject control.
- **Verify:** `.venv/bin/python -m tools.voice_cast --help` → exit 0 with seven subcommands; the CLI tests pass.

### U7: the Live probe

- **Owns:** `tools/voice_cast/probe.py` (new), `tests/test_voice_cast_probe.py` (new)
- **Reads:** `VOICE_AGENTS_FEASIBILITY.md` §10.5, the Live API docs (prebuilt-only, `["AUDIO"]`)
- **Depends on:** none (a live probe runs only with `--live` and a `.env` key; the unit's tests use a fake client)
- **Done when:** `probe --live` records both answers to `data/voice_cast/probe_<date>.json` and spends cents; the unit test
  proves the request shapes without a network call.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_voice_cast_probe.py` → all pass.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2, U3 | — | Three disjoint new modules; U2 builds against U1's fixed `brief_input` shape, nothing shared |
| 2 | U4, U5, U7 | U1–U3 | U4 needs cast+brief+registry; U5 needs the registry; U7 is independent but has no slot in wave 1 |
| 3 | U6 | U1–U5 | The CLI imports all of them |

**File ownership check:**

| File | Unit |
|---|---|
| `tools/voice_cast/__init__.py` | U1 |
| `tools/voice_cast/__main__.py` | U6 |
| `tools/voice_cast/brief.py` | U2 |
| `tools/voice_cast/cast.py` | U1 |
| `tools/voice_cast/design.py` | U4 |
| `tools/voice_cast/listen.py` | U6 |
| `tools/voice_cast/probe.py` | U7 |
| `tools/voice_cast/registry.py` | U3 |
| `tools/voice_cast/render.py` | U5 |
| `tests/test_voice_cast_brief.py` | U2 |
| `tests/test_voice_cast_cast.py` | U1 |
| `tests/test_voice_cast_cli.py` | U6 |
| `tests/test_voice_cast_design.py` | U4 |
| `tests/test_voice_cast_probe.py` | U7 |
| `tests/test_voice_cast_registry.py` | U3 |
| `tests/test_voice_cast_render.py` | U5 |

No path appears twice. No existing file is modified, so this plan collides with no live work.

## 7. Spec changes when built

- **§1.1 Repository Layout:** `tools/voice_cast/` (eight modules) and `data/voice_cast/` (registry, previews, cache; all
  git-ignored).
- **A new §7.x "Voice cast":** the cast query and the cap arithmetic, the registry path and row shape, the design
  season-guard, the render cache key, and the four-cost picture (design ~$0.0069/voice, render $0.0122–0.0129/1k chars,
  cached renders $0, the Live probe cents).
- **§3.3f / §7.8 / §7.11 cross-references:** one line each on where a GM's, an owner's and a media voice comes from
  (`gm_profiles.voice_card`, the owner profile, the archetype).
- **`OPEN_DECISIONS.md` D34:** its "next step is a plan" line is answered by this plan, cited by name.

## 8. Decisions for JR — answered

| # | Question | JR's answer (2026-11-19) |
|---|---|---|
| Q1 | Who is in the cast, and how many voices does the beat get? | **Stock voices for the beat reporters so the slots stay free.** Designed: 32 GMs + 1 owner + 27 nationals (+ 32 head coaches, who answer at the presser) = **60, or 92 with coaches**. The beat's 32–66 voices are catalogue. 108 slots stay free. |
| Q2 | Where does the registry live? | **A JSON file** under `data/voice_cast/`. |
| Q3 | Does every voice need JR's approval? | **Yes**, per voice on the listen page, stock assignments included. |
| Q4 | Who runs the design when the sim reaches 2034? | **JR runs the data session.** The scaffold makes it one command with a dry-run estimate in front of it. |

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 cast | 1 | voice-cast/u1 | /tmp/opencode/vc-u1 | merged, 20 tests pass | 0c17ea47 |
| U1b brief_input contract | 1 | voice-cast/u1b | /tmp/opencode/vc-u1b | merged, 30 cast + 27 brief tests | see git |
| U2 brief | 1 | voice-cast/u2 | /tmp/opencode/vc-u2 | merged, 27 tests pass | see git |
| U3 registry | 1 | voice-cast/u3 | /tmp/opencode/vc-u3 | merged, 34 tests pass | 5b29f29c |
| U4 design + stock | 2 | voice-cast/u4 | /tmp/opencode/vc-u4 | merged, 145 tests on main | see git |
| U5 render | 2 | voice-cast/u5 | /tmp/opencode/vc-u5 | merged, 113 tests on main | see git |
| U7 probe | 2 | voice-cast/u7 | /tmp/opencode/vc-u7 | merged, 9 probe tests | see git |
| U6 CLI | 3 | voice-cast/u6 | /tmp/opencode/vc-u6 | merged, 165 tests on main | see git |
| (fix) AZ alias | — | main | — | orchestrator fix `4538134a` (its title says U6, but U6 is `8b9c1323`): `brief.py` TEAM_ALIASES had no `AZ`, so Arizona's GM and beat reporter read `accent_target: "none"` (2 real briefs — the other 39 `none` briefs are team-less national media, by design); added `AZ→ARI` + a test over every league code | see git |
