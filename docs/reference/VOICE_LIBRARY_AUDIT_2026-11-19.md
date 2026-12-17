# Voice library audit — how many voices exist, who they cover, and whether a remix gives you several

> **Retired note (2026-12-16, `OPEN_DECISIONS` D49).** The Gemini 3.8 TTS voice cast / `tools/voice_cast/` route this
> audit served was retired on 2026-12-16 (Q4 = A, D34 superseded); its Gemini TTS catalogue numbers and renders are kept as
> dated history only. Local Kokoro remains the future local voice route; no paid Gemini API route is live.

**Session:** `voice-library-audit` (`deepseek-v4.1-flash`), 2026-11-19, research/data session. **$0.0643 spent of a
$1.00 cloud cap.** No product code, no PC, no Madden, no save, no database read or write; every artefact is git-ignored
under `data/`.

**Why:** JR's question before any design work — *"how many existing voices are there, how many can we assign to people in
the league at start, and is there anything we can do to tweak an existing voice to make it sound like multiple?"* This
is the measurement that decides D34's next step and `VOICE_CAST_SCAFFOLDING_PLAN.md`'s Q1.

**Artefacts**
- `data/voice_cast/library.json` — the whole catalogue, every record, paged to exhaustion.
- `data/reference/voice_library_audit/` — 14 rendered WAVs + 11 design previews, `README.md` (plain labels for
  listening), `audit.json`, `acoustics.json`, `coverage.json`, `spend.json`, and the four scripts that produced them.

---

## 1. The three answers, with numbers

### (a) How many voices exist, and of what kind

**2,144 records: 2,140 prebuilt catalogue voices and 4 stored custom voices** (the four the 2026-11-19 spike designed —
they come back first in every listing, which is how `ListVoices` is documented to behave). The catalogue spans **52
languages and 74 accents**; American English is **217 prebuilt voices** (the "Extended Voice Library"), and that is the
entire American-English space available without designing anything. Those 217 break down as **109 male, 104 female, 4
neutral**, across exactly **eight accent labels** — East Coast 52, Northwest 42, General American 30, Inland Southern 27,
West Coast 24, Gulf Coast 24, Midwest 16, Portuguese-Accented English 2 — with pitch split low 131 / medium 48 / high 38,
**48 distinct personas** (the top ones are customer-support, commercial, tech-support and tutor voices, not broadcasters)
and seven contexts (Enterprise Agent 79, Conversational/Edu 60, Content & Media 44, Growth & Marketing 24, Entertainment
& Gaming 8, plus two singles). The 30 studio voices the docs name (Kore, Puck, Charon, Fenrir, Gacrux …) are **inside
the 217, not additional** — a correction to the spike's phrasing. Nothing American-English is hiding in another
`language_code`.

### (b) How many of the cast can be assigned at start, with no design

**All 126 of them, and all 158 if head coaches are added — 0 designs, 0 stored-voice slots, $0 one-off.** The cast
(32 GMs + 1 owner + 27 national press-pool attendees + 66 beat reporters) is **1.72 people per available en-US voice**,
so every person can hold a different voice id with room to spare, and a 28-speaker presser never repeats one. Per role:
**32 of 32 GMs** have 22–49 gender-matched candidates inside their own metro's accent family (worst cases are the six
Midwest teams at 22), **27 of 27 nationals** have at least 3 (108 male + 103 female across the eight accents; the two
that are organisations rather than people are not blocked, only ungendered), **66 of 66 beat reporters** are assignable
— the code records no gender for any of them, but even the smallest accent×gender pool (Midwest male, 6) and General
American alone (16 male / 13 female) cover a whole beat. The one honest gap is **gender**, which is stored nowhere for
anyone: it is inferable from the name for 27 of 32 GMs and 25 of 27 nationals, and for **0 of 66 beat reporters**, so
52 of 126 (41 %) have a known gender today and the rest need the persona record to grow a field. Coverage does not
depend on it: both halves of every accent family clear three candidates.

### (c) Does remixing give usable distinct voices per stored slot, and at what cost

**It gives usable distinct voices, but it is not a slot multiplier: every remix stores a new independent `voice_...`, so
one remix = one slot, exactly like a fresh design.** Cost is trivial — median **$0.00254** per remix including its
preview audio (range $0.00174–$0.00762), against the plan's estimate of $0.0069. What the experiment shows is that the
**base voice dominates the instruction**: the same instruction applied to two different bases lands 3.07–4.24 apart on a
crude timbre metric, while two variants of one base land 2.16–3.46 apart — the same six files read as **two families of
three**, not three voices twice, and you can hear which family a voice came from. Within a family the variants are
usually as far apart as two different catalogue voices, but the instructions are obeyed unevenly: **pitch moved the
wrong way in 1 of 6 remixes** (the Southern coach asked to go "older, lower" came back **+2.0 semitones higher**);
one asked to sound "younger and brighter" moved only **+0.6 semitones**, under the threshold where a listener notices, and
one asked for "quicker" came back 0.36 s **slower**. On the five-step age axis, **the first two steps are 0.48 semitones
apart — one voice, not two** — and step four **reverses** (+2.14 st after "older, lower"). So: remix is a good way to
build a *family* (a GM and his coach sounding related, three beat reporters on one beat, one persona at three ages) and
a bad way to manufacture many independent voices from one slot.

---

## 2. What a listing costs, and the one fact that decides the plan

**Listing is free and was measured to be free.** Three `GET /v1beta/voices` pages (page_size 1000; 1000 + 1000 + 144) in
0.704 s returned all 2,144 records with no audio and no stored voice created; `spend.json` books it at **$0.00**. A
listing returns no `usage` object at all, and no synthesis happens, so there is nothing to bill.

**Prebuilt and catalogue voices are referenced, not stored.** The evidence is in the response records themselves:
**0 of 2,140 prebuilt records carry an `expire_time`** and **0 carry a `model`**, where a stored custom voice carries
both (`voice_aazbq4fytd3d`, `expire_time 2027-11-19`, `model models/gemini-3.8-flash-tts`). The SDK's own field
documentation says it: "Unset for prebuilt catalog voices (`prebuilt`), which do not expire." Behaviourally: this
session rendered prebuilt `Gacrux` and `Sadaltager` three times while the stored-voice count stayed at 4, then added 13
stored voices and deleted them back to 4. **A prebuilt voice occupies no slot and costs nothing to use beyond the
synthesis itself.** That is the fact the plan needed: the cast's slots are only for voices somebody designs.

---

## 3. The coverage pass, team by team

**An honest note on this table's one input.** `engines/market_constants.py` holds **market gravity** (`B`, `S_all_time`,
and `L`/`D`/`N` for eight teams) and **no geography at all** — no city, state, region or accent. So no code in the repo
derives "accent from the market", which is what the plan's §2.2 assumes. The mapping below is **this session's own
32-row input table** (metro → the catalogue's own eight accent labels), and shipping it as data is a small piece of work
the scaffold needs. The catalogue is the authority on the vocabulary: there is no "New York" or "Boston" label, only
East Coast, so 32 metros collapse onto six of the eight labels.

`GM candidates` is the number of prebuilt en-US voices whose accent is in the team's family **and** whose gender matches
the GM's name (both counts where the name leaves gender open). `?` marks the five GMs whose name the code cannot sex
(Hollis ×3, Dana ×2).

| Team | Metro | Accent family | 2026 GM | GM gender | GM candidates |
|---|---|---|---|---|---|
| ATL | Atlanta | Inland Southern, General American | Beth Novak | F | 26 |
| AZ | Phoenix | West Coast, General American | Hollis Lockhart | ? | 28 m / 25 f |
| BAL | Baltimore | East Coast, General American | Ulysses Dunmore | M | 43 |
| BUF | Buffalo | East Coast, General American | Silas Tremblay | M | 43 |
| CAR | Charlotte | Inland Southern, General American | Silas Jessup | M | 29 |
| CHI | Chicago | Midwest, General American | Xavier Crenshaw | M | 22 |
| CIN | Cincinnati | Midwest, General American | Renee Northcutt | F | 23 |
| CLE | Cleveland | Midwest, General American | Winston Ellsworth | M | 22 |
| DAL | Dallas | Inland Southern, Gulf Coast, General American | Jerome Underhill | M | 41 |
| DEN | Denver | General American, West Coast | Hollis Quaid | ? | 28 m / 25 f |
| DET | Detroit | Midwest, General American | Gideon Ashcroft | M | 22 |
| GB | Green Bay | Midwest, General American | Priya Vasquez | F | 23 |
| HOU | Houston | Gulf Coast, General American | Vera Abernathy | F | 24 |
| IND | Indianapolis | Midwest, General American | Felicia Blackwood | F | 23 |
| JAX | Jacksonville | Inland Southern, Gulf Coast, General American | Sterling Whitlock | M | 41 |
| KC | Kansas City | Midwest, General American | Dana Pemberton | ? | 22 m / 23 f |
| LAC | Los Angeles | West Coast, General American | Tamsin Delacroix | F | 25 |
| LAR | Los Angeles | West Coast, General American | Harlan Zielinski | M | 28 |
| LV | Las Vegas | West Coast, General American | Zora Zamora | F | 25 |
| MIA | Miami | Gulf Coast, General American | Tamsin Fontaine | F | 24 |
| MIN | Minneapolis | Northwest, Midwest, General American | Lorraine Bellweather | F | 43 |
| NE | Boston | East Coast, General American | Everett Yarborough | M | 43 |
| NO | New Orleans | Gulf Coast, Inland Southern, General American | Vera Greer | F | 37 |
| NYG | New York | East Coast, General American | Keaton Kingsley | M | 43 |
| NYJ | New York | East Coast, General American | Desmond Oyelaran | M | 43 |
| PHI | Philadelphia | East Coast, General American | Dana Ramsdell | ? | 43 m / 37 f |
| PIT | Pittsburgh | Midwest, East Coast, General American | Omar Wakefield | M | 49 |
| SEA | Seattle | Northwest, General American | Zeke Marchetti | M | 38 |
| SF | San Francisco | West Coast, General American | Zora Iverson | F | 25 |
| TB | Tampa | Gulf Coast, Inland Southern, General American | Hollis Ingram | ? | 41 m / 37 f |
| TEN | Nashville | Inland Southern, General American | Everett Lindqvist | M | 29 |
| WAS | Washington | East Coast, General American | Yolanda Radcliffe | F | 37 |

**Roles summarised**, against the brief's three buckets:

| Role | In the cast | ≥3 candidates | 1–2 | none | Gender known |
|---|---|---|---|---|---|
| GMs | 32 | **32** | 0 | 0 | 27 (5 unknown: Hollis ×3, Dana ×2) |
| Owner | 1 | **1** (JR's own team's accent) | 0 | 0 | unknown in code |
| National press pool | 27 | **27** | 0 | 0 | 25 (2 are organisations) |
| Beat reporters | 66 | **66** (no gender recorded; every pool clears 3 either way) | 0 | 0 | 0 |
| **Total** | **126** | **126** | **0** | **0** | **52** |

The 2034 cast will be different people but the same sizes (32/1/93), so the answer holds; the accent of a 2034 GM comes
from the team he runs, so the per-team table is the durable part, not the names.

---

## 4. The remix experiment

**Shape:** `POST /v1beta/voices`, `type="prompted"`, `prompted.base_voice` = a prebuilt name (`Gacrux`) or a stored id
(`voice_aazbq4fytd3d`), `prompted.input` = a short relative-change instruction, `store=True`. It returned a new
`voice_...` and a `sample_audio` WAV preview every time, in 6.4–22.2 s. Then the same **22-word, 120-character** line was
rendered through every result on `gemini-3.8-flash-lite-tts`.

| Group | Base | Instructions | Result |
|---|---|---|---|
| 6 remixes | Gacrux (prebuilt, F) | older/slower/gravel/Southern; younger/brighter/Northeast/quicker; warmer/mid/relaxed/softer | **−7.1 / +0.6 / −2.0 semitones; +1.08 / +0.36 / −0.48 s** |
| 6 remixes | `voice_aazbq4fytd3d` (designed, M, Southern) | the same three | **+2.0 / +3.6 / +0.5 semitones; +0.88 / −0.84 / −0.28 s** |
| 5 remixes | Sadaltager (prebuilt, M) | a five-step age axis | see §5 |

**Does a listener hear six distinct voices or one voice six ways?** On the measurements: **neither — two families of
three.** Cross-base pairs (same instruction, different base) are 3.07–4.24 apart; within-base pairs 2.16–3.46; two
genuinely different catalogue voices are 3.07–4.17 apart. So the instruction moves the voice a lot, but the base's
identity survives underneath, and the six do not collapse into one. Where that leaves JR is a question of ear, not of
tolerance: the files are labelled plainly in
`data/reference/voice_library_audit/README.md` with what each was asked to do and what it measured, one line each,
including the cases where the instruction was **not** obeyed (pitch reversed once, one "brighter" that is inaudible, one "quicker" that came back slower).
**This session has no audio input and listened to nothing** — the measurements rank the files; JR's verdict decides.

**Cost:** median **$0.00254** per remix (13 creates, $0.0454 total) and median **$0.00124** per 120-character line
(15 renders, $0.0189 total; ≈ **$0.0103 / 1k chars**, between the spike's Flash and Flash-Lite figures and consistent
with Flash-Lite). Total **$0.0643**.

---

## 5. The variant limit: where five steps of one axis stop being different

Base: Sadaltager (prebuilt, male, medium, General American). Five instructions, each a step further along "age/pitch".
Each row is the measured step from the row above, in semitones (12 = an octave; **under ~1 semitone is inaudible to a
listener without a direct A/B**) and seconds of duration for identical text.

| Step | Instruction | F0 | Δ semitones | Δ seconds | Verdict |
|---|---|---|---|---|---|
| base | — | 125 Hz | — | — | — |
| a1 | noticeably younger, brighter, slightly quicker | 134 Hz | **+1.26** | −0.92 | audible, a real step |
| a2 | much younger, early twenties, lighter, faster | 130 Hz | **−0.48** | −0.08 | **flattens here: one voice, not two** |
| a3 | noticeably older, lower, slightly slower | 101 Hz | −4.37 | +1.24 | a big jump, three steps after "slightly" |
| a4 | much older, lower, slower, more rasp | 115 Hz | **+2.14** | −1.00 | **reverses: asked older, came back higher** |
| a5 | very old, very low, very slow, near eighty | 97 Hz | −2.92 | +1.28 | a genuinely old voice, far from a2–a4 |

**Where it flattens: at the first two steps** (0.48 st, 0.08 s), and the axis stops being a continuum after that — the
third step is four semitones, the fourth points the wrong way. A cast builder should therefore pick **distinct points**
(a2, a3, a5), not a five-way continuum of one base: two of the five were wasted slots in this run. Cost of the discovery:
5 slots, $0.0161, all deleted afterwards.

---

## 6. API behaviour that differs from the documentation (findings, not guesses)

1. **`voices.delete` exists and frees the slot immediately.** The SDK has `client.voices.delete(id)`; 14 calls returned
   an empty `{}` body, the voice disappeared from the next `ListVoices`, and the stored count went **18 → 17** and **15
   → 4**. The plan's **R3** ("the API may have no voice-delete verb, so a retired voice holds a slot for a year") is
   **closed**: retirement returns the slot now, so the 200-voice cap only binds on the live set. The 1-year TTL is a
   backstop for abandoned voices, not the only way to recover one.
2. **A prebuilt voice cannot be fetched by id.** `voices.get("Kore")`, `voices.get("kore")` and
   `voices.get("voices/Kore")` all return **`404 … "The voice was not found or the caller does not have permission to
   access it."`** even though `ListVoices` returns it with `id: "kore"` and the field docs say to pass `voices/{id}` as
   the name. Prebuilt voices are **list-and-reference only**; the scaffold must resolve them from its own catalogue copy
   (`data/voice_cast/library.json`), not from `GetVoice`.
3. **`usage`/`expire_time` extension on use was not observed.** The docs say synthesis and `base_voice` use extend a
   stored voice's `expire_time`. `voice_aazbq4fytd3d` was used as the base for three remixes and rendered again, and its
   `expire_time` is still exactly its creation time + 1 year, to the microsecond. Track `last_used_at` in the registry
   rather than trusting the API to keep the voice alive.
4. **Free-text `search` is noisy.** `voices.list(search="Kore")` returned 118 voices and put `ko-kr-advisor-1…9` and
   `ko-kr-assistant-*` ahead of `kore` itself. Filter by `accent`/`gender`/`pitch` and match ids locally.
5. **`voices.create` previews are cheaper than the plan assumed.** Median **$0.00254** (mean $0.00349) against the plan's
   $0.0069 estimate; 126 designs would be **≈ $0.44**, not $0.87.
6. **No tail stalls this run.** 15 renders took 2.84–3.75 s wall; the spike's two ~135 s stalls did not recur, so a 6–8 s
   timeout with one retry stays the right guard but is not expected to fire often.

---

## 7. What this changes in the plan

- **Q1's options are now measured, not estimated:**

  | Option | Slots | One-off design cost | Render cost | Note |
  |---|---|---|---|---|
  | **Assign from the library** | **0** | **$0** | $0.00124 / 120 chars | **126 of 126 covered**, 217 voices for 126 people; every role ≥3 candidates |
  | **Remix** | **1 per voice** (11 remixes = 11 slots) | **$0.00254 median** | same | 2 families of 3 from 2 bases; pitch obeyed in 4 of 6; 2 of 5 axis steps wasted |
  | **Design from scratch** | 1 per voice | $0.00349 mean | same | the same slot price as a remix, with a free audition preview |

- **The 200-slot cap stops being the plan's central problem.** The cast needs no slot at all; the cap now only binds on
  how many voices somebody chooses to design or remix on purpose, and a retired voice's slot comes back immediately.
- **The cast can be zero-design.** A design run is then about *specific* voices the library cannot give — no New York,
  Boston or Deep South label exists, only "East Coast"/"Inland Southern"; nothing in the catalogue sounds like an
  eighty-year-old owner or a loud TV debate host — not about covering 126 people.
- **The plan needs a 32-row team→accent table** (§2.2 assumes a market-derived accent; `market_constants.py` has no
  geography). §3 above is that table.
- **The cast needs a gender field.** It is stored nowhere; 74 of 126 have no recorded gender, and a voice cannot be
  assigned without one. Deriving it from the GM name pool reaches 27 of 32 GMs and none of the 66 beat reporters.
- **Remix is a family tool, not a slot tool.** Use it to make a GM and his head coach sound related, or one beat at
  three ages; do not use it to turn one slot into six.

---

## 8. Spend, exactly

| Item | Calls | Cost |
|---|---|---|
| `GET /v1beta/voices` (whole catalogue, 3 pages) | 3 | **$0.0000** |
| `POST /v1beta/voices` (design preview / remix) | 13 | **$0.0454** |
| `POST /v1beta/interactions` (one 120-char line each) | 15 | **$0.0189** |
| `DELETE /v1beta/voices` | 14 | **$0.0000** |
| **Total** | | **$0.0643** of the $1.00 cap |

Ledger: `data/reference/voice_library_audit/spend.json` (every call, its tokens and its cost). The 11 remix voices were
deleted after rendering, so the project holds **4 stored voices** (the spike's) and **196 free slots**.

---

## 9. What this did not do

- **No listening.** The session has no audio input; `README.md` labels every WAV for JR instead.
- **No per-team beat-reporter counts.** They need one `agent_memories` query (`group by assigned_team_id`), which is a
  database read this session was not to make; the measured aggregate (66 over 32 teams, 1–5 each) is used, and no team
  can exhaust its accent family even at 5.
- **No owners beyond JR's one.** `team_owners` is empty until `ensure_owners` runs, as the plan's R2 says.
- **No design of a cast.** Two bases and eleven remixes, all deleted — 13 of the $1.00, none of the plan's work.
