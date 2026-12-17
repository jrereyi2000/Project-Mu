# Article art and audio: feasibility study

> **Retired-API note (2026-12-16, `OPEN_DECISIONS` D49).** The paid Gemini Developer API (Gemini image, Gemini text/TTS)
> was retired on 2026-12-16. Gemini pricing/cost rows below are kept as dated comparison research only; current image work
> is local ComfyUI (or the Codex subscription / Antigravity subscription tools) and voice work is local Kokoro, never a
> paid API key.

**Status:** research only, 2026-11-13, session `illustrations-and-audio` (claude-opus-5-5), brief at board M-1415. Nothing was built, run or changed on the PC.

**Price note:** the prices below were looked up on 2026-11-13 through third-party price aggregators, not the vendors' own price sheets: invideo.io (Aug 2026), pricepertoken.com, assemblyai.com and aiagent-navi.com. **Only invideo.io carries a date**; the other three were read on 2026-11-13 without recording their page dates, and the first draft did not record which tracker gave each row, so each table's Source column gives the best provenance this draft has. Prices marked *(memory)* come from my own knowledge, which stops at June 2026. Check each vendor's page before committing money. Model shutdown dates change quickly, so they are quoted where a source gave one.

---

## Part A: AI-generated article illustrations

### A1. What the newsroom displays today

- **There is no image field anywhere in the data path.** `news_feed` (`db/init_db.sql:2252-2284`) has headline, content, excerpt, slot, article_type, the Agent Wire columns and the fact-gate verdict, and no image column. The `/api` newsroom slotted payload (`server/api.py:3129-3140`; `api.py` has no image field anywhere) puts articles into slots but carries no image URL.
- **Home page hero:** one hard-coded Unsplash stock photo for every week (`Mu_Network/src/components/newsroom/NewsroomHomePage.tsx:95-99`, `photo-1634306320557…`, alt "Football player celebrating under stadium lights"). A celebration photo appears even when the hero story is about a loss. That is already a small version of the fact risk described in A7.
- **Article page:** `data.image` is one of two hard-coded Unsplash URLs (`ArticlePage.tsx:58`, `:116`), rendered at `:183-186`. The figcaption is fixed text, "Week 17 brings the season's biggest questions into sharper focus", with an invented credit, **"GRIDIRON IMAGES"**, shown on every article in every week.
- `src/` contains five Unsplash references. Unsplash's licence allows free use, so they are legal. They are generic placeholders, not art.
- **Generated art that already exists:** player headshots (`static/players/<id>.webp`, 1,694 files, 86 MB) and a coach-headshot pipeline (`headshots/coach_headshots.py`, which writes `static/coaches/<coach_key>.webp`; **not yet run, so that directory does not exist**). The pipeline that makes them (`headshots/local/backends.py`: Diffusers with SDXL/Flux, ComfyUI or a mock backend) and the nightly GPU queue (`pipeline/gpu_queue/`, where tier 2 is headshots and tier 3 is audio) are reusable. Article art would be a new job kind and needs no new infrastructure.

**Cheap fix that needs no AI:** take the caption from the article and drop "GRIDIRON IMAGES". That fixes the false credit even if nothing below goes ahead.

### A2. What to generate

| Option | Images a week | Fact risk | Consistency | Verdict |
|---|---|---|---|---|
| One custom hero per article | 19 (×3 candidates = 57) | Medium | Hard | **Yes, but only for the front page's slotted stories** (hero, game of the week, about 4–6 a week) |
| Per game | ~16 | Medium | Medium | No. Several articles cover the same game, so a per-article brief already covers it |
| **Per team "mood plates", made once** | about 200 in total (32 teams × ~6 moods: triumph, heartbreak, grind, offseason, draft, front office) | **Very low**: no event is shown | Easy: made in one batch with one style | **Yes: the default for every article** |
| Weekly set (cover plus section banners) | ~5 | Low | Easy | Optional extra |
| Agent Wire posts | 126 | High (posts are fast reactions) | n/a | **No images, except MEME/PREVIEW post kinds, 4.0–4.7% (5–6 a week in 2026 W2–W3)**, and only if JR wants them |

**Recommendation:** a two-layer system. (1) A one-off library of about 200 team mood plates is the fallback for every article and costs nothing per week. (2) Custom heroes only for the 4–6 slotted front-page stories, with up to 19 if the budget allows.

### A3. On-brand and legally safe

**Scope (JR, 2026-11-13):** illustration starts only in the live league, **after 2034**. By then the players are Mu's own generated players, not real people, and the app is **personal use only**. That removes most of the legal problem:

- **Real players: not an issue.** Faces of Mu players are allowed. Use the player's **own headshot** (`static/players/<id>.webp`) as the identity reference (gpt-image, Gemini image and Flux Kontext/Redux all accept a reference image, and a local IP-Adapter/PuLID does the same), so the player in an article looks like the player on his profile. This is a feature the stock-photo route can never offer. One guard remains: the 2034 league can still include a few real-named coaches or legacy players carried over from the 2026 era. Mark those `real_person` and give them plates only.
- **NFL marks: low concern for personal use**, but still **avoid logos and readable text for quality reasons**. Image models render logos and lettering badly, and garbled marks or wrong jersey numbers look worse than none. Use team colour pairs and plain uniforms, and add negative prompts for logos, text, numbers and wordmarks.
- **House style.** Photorealism is now legally acceptable, but **a consistent editorial look is still recommended**. A painted or illustrated style holds a slate together better, and **an illustration reads as commentary while a photo reads as evidence** (A7). A photoreal "game moment" invents an event, so if JR wants photoreal, keep it to portrait-style shots (a player on the sideline, at the podium, in the locker room) and not invented on-field plays.

### A4. Keeping a 19-article slate visually consistent

1. **A fixed prompt template.** Only four slots vary: team colours, mood, subject object or silhouette, and composition. The style, lens, grain and palette clause never changes. The writer never writes the prompt text.
2. **Fixed model, seed policy and aspect ratio** (16:9 at 1600×900 for heroes, cropped to 4:3 for cards). Pin the model version, because a vendor's silent model swap is the biggest cause of drift.
3. **A style anchor.** On a local model, a small style LoRA trained on the approved mood plates is the strongest lock. On hosted models, use a reference image (gpt-image and Flux Kontext/Redux accept image references) taken from the approved plate set.
4. **Generate 3 candidates and score them** with a cheap vision checker (A7) for whether the style matches and nothing is forbidden. Pick the best candidate automatically and keep the others for JR to swap in.

### A5. Model options (prices per 1024² or ~1 MP image; read 2026-11-13, or memory ≤ 2026-06)

| Model | Price | Source | Notes |
|---|---|---|---|
| Google Gemini image (Flash Image line) | ~$0.04 | *(memory, ≤2026-06)* | Good at editing with a reference image, which helps consistency |
| OpenAI **gpt-image** (gpt-image-1 / -2) | ~$0.005–0.011 (low) to ~$0.17–0.21 (high); landscape costs ~1.5× | aggregator, 2026-11-13 | Billed per token. The best at following prompts and composing a scene. Moderation refuses real people |
| **Flux 2** via Fal or Replicate | klein ~$0.014–0.015; pro ~$0.03/MP; "Flux 2 Pro v1.1" ~$0.055 | aggregator, 2026-11-13 | The best price for the quality. Kontext/Redux reference modes help consistency |
| SDXL via Fal or Replicate | ~$0.002–0.01 | *(memory, ≤2026-06)* | Cheap, older, and needs a LoRA to look good |
| **Local on the PC** (RTX 5070 Ti 16 GB) | $0 marginal | *(memory, not measured)* | SDXL runs comfortably. Flux dev/schnell need fp8/NF4 to fit in 16 GB, at roughly 15–40 s per image. **Only possible when Madden is not running.** Run it through the existing nightly GPU queue as a tier-2-style job, next to headshots. Licences: Flux schnell is Apache-2.0; Flux dev is non-commercial, which is fine for a private app; SDXL is OpenRAIL |

**Removed from the live list: Google Imagen 4 Fast/Standard** ($0.02 / $0.04, August 2026 aggregator snapshot). Aggregators reported the series **retired on 2026-08-17**, three months before this doc; its successor's price was not checked, so it is not an option to build on.

**Recommendation:** make the mood-plate library locally (Flux schnell or SDXL with a style LoRA) at no cost. Make the weekly custom heroes with **Flux 2 via Fal**, or with local generation when it fits the nightly window. Keep gpt-image as the fallback when a scene is hard.

### A6. Where it plugs in: writer → database → UI

```
article saved → fact_gate verdict (clean|rewritten) ──► art brief built from STRUCTURED facts
                                                        (team, opponent, result W/L, mood, slot)
                                                        never from article prose
        ▼
 art job queued (gpu_queue job kind "article_art", or a cloud call)
        ▼
 3 candidates → vision check → static/articles/<news_feed.id>.webp
        ▼
 news_feed: + image_path, image_brief JSONB, image_status ('generated'|'plate'|'none'|'rejected')
        ▼
 api.py slotted payload + article payload carry image_url (plate fallback by team+mood)
        ▼
 NewsroomHomePage / ArticlePage use image_url; caption = "Illustration · generated" + article dek
```

A `flagged` fact-gate article gets a team plate, never a custom hero. If the vision check rejects the image, the article falls back to a plate, so the page never shows a broken image.

### A7. Fact-gate risk: an image that implies something false

Examples: a trophy-lift image on a playoff *preview*; a stretcher or injury image when no injury happened; a celebration image on a loss (the current Unsplash hero already does this); a readable scoreboard or jersey number; a face that doesn't match the named player's headshot.

Mitigations, in order of value:
1. **Only structured facts reach the prompt.** The mood comes from the actual game result (W/L, margin, streak), not from the writer's prose.
2. **Banned-content list in the template:** no text, numbers, scoreboards, trophies (except for a verified Super Bowl or award), injuries, stretchers, medical scenes, officials making calls, or the face of anyone flagged `real_person`.
3. **A vision checker** (a cheap multimodal flash model, ~$0.001 an image *(memory)*) answers fixed yes/no questions: any text or numbers? a logo? a face that doesn't match the reference headshot? an injury? does the mood match "win" or "loss"? Store the answers in `image_brief`, alongside `fact_gate`.
4. Illustration, not photorealism (A3).

### A8. Cost lines (per week: 19 articles + 126 Agent Wire posts)

**Volume source:** `madden_mu2026.news_feed`, 2026 W3, counted 2026-11-13: 19 articles (content_type ≠ `social`, no `post_kind`) and 126 Agent Wire posts. 2026 W2 was 14 and 129. The per-week figures below are that week's slate.

| | Realistic | Money no object |
|---|---|---|
| Mood-plate library (one-off) | ~200 local images, $0 (one overnight queue run); or ~$3–8 on Flux 2 | 600 images (more moods) on gpt-image high, ~$120 |
| Custom heroes | 6 slotted stories × 3 candidates × ~$0.03 = **~$0.55/week** | All 19 articles × 4 candidates × ~$0.20 = ~$15/week |
| Agent Wire | none | 126 posts × 2 × ~$0.20 = ~$50/week |
| Vision check | ~$0.02/week | ~$0.60/week (a frontier VLM) |
| **Monthly** | **~$2–3/month** (or $0 fully local) | **~$290/month** (plus ~$120 one-off) |

**Storage and CDN:** a 1600×900 WebP is about 150–250 KB. 60 images a week is about 12 MB, roughly 0.6 GB a year. The existing `/static` mount serves it with no new route, the same way as headshots. No CDN is needed for a local, single-user app. If the app is ever made public, Cloudflare R2 (no egress fees, ~$0.015/GB-month *(memory)*) costs pennies.

### A9. Cheapest decisive experiment (about $1 and one hour, no Madden)

Take last week's slotted articles and build the art brief from their structured facts. Generate the 6 heroes plus 12 mood plates on Flux 2 (Fal) at about $0.50, put them into a static copy of the newsroom home and article pages, and run the vision checker over them. Include two heroes that use a generated player's headshot as the identity reference. **Decision questions for JR:** (1) Painted editorial style or photoreal portraits? (2) Does the player look like his headshot? (3) Did any image imply something untrue that the checker missed? The experiment can be run today on existing generated (rookie) players, without waiting for 2034.

### A10. Top infeasibility risks

1. **Implied facts get through** (A7). The checker misses subtle cases, such as a mood that fits the wrong team. The risk grows if JR chooses photoreal.
2. **Identity drift:** the article image doesn't look like the player's headshot, which undermines the main point of per-player art. Measure this in A9.
3. **Vendor churn:** Imagen 4's reported 2026-08-17 retirement shows that a pinned model can disappear. The local route is the hedge against this.
4. **Local GPU time:** the 5070 Ti is free only when Madden is idle. Busy sim nights could push art past publish time, so plates must always be ready as the fallback.
5. Style drift across months without a LoRA or reference anchor.

---

## Part B: Audio

### B1. Podcasts from the week's articles and Agent Wire

**Shape:** one weekly flagship show, 12–15 minutes, with 2–3 original synthetic voices (host, film analyst, hot-take pundit). V3_STUDIO_PLAN §6 already plans this, and PRE_PC_WORK_2 A3 sets the rule: **original voices only, never a clone of a real journalist** (several newsroom personas are modelled on real writers).

**Pipeline:** week's articles (only those with `clean` or `rewritten` fact-gate status) + the top Agent Wire posts and trends → an LLM writes a script as a speaker-tagged segment list (the shape of the `produce(segments)` interface in PRE_PC_WORK_2 A3) → the fact gate runs **on the script** too → TTS for each line → mix with a music bed → `static/audio/<season>-w<week>.mp3` plus a player on the newsroom page.

**Volume:** ~2,200 words ≈ 13k characters ≈ 15 min of audio. Script input is ~19 articles × ~1.2k words plus posts ≈ 40k tokens in and ~4k out.

**TTS options:**

| Engine | Price | Source | 15-min episode | Notes |
|---|---|---|---|---|
| OpenAI gpt-4o-mini-tts | $0.60/M text in + $12/M audio out ≈ **$0.015/min** | aggregator, 2026-11-13 | ~$0.23 | Steerable delivery. Aggregators report it, together with tts-1 and tts-1-hd, on OpenAI's deprecation list for **2027-01-06**: check before building on it |
| OpenAI tts-1 / tts-1-hd | $15 / $30 per M characters | aggregator, 2026-11-13 | ~$0.20 / $0.40 | Same reported shutdown date |
| Google Gemini TTS (preview) | $1/M text in + $20/M audio out | aggregator, 2026-11-13 | ~$0.50 | Native multi-speaker dialogue. One source lists the preview models as **retiring 2026-11-17**, so a GA successor is needed |
| ElevenLabs (Flash v2.5 to v3) | ~$40–200 per M characters, depending on plan and model; the figures disagree | aggregator, 2026-11-13 (figures disagree) | ~$0.50–2.60 | Most expressive, with a dialogue mode |
| **Local** (Kokoro-82M is Apache-2.0; multi-speaker models such as Dia, Sesame CSM and VibeVoice can be evaluated, licences vary) | $0 | *(memory, not measured)* | $0 | Runs on the nightly queue at tier 3. Kokoro also runs on CPU (measured 5–6× real time, `VOICE_EXPERIMENT_KOKORO_2026-11-13.md`). V3 lists F5-TTS, CosyVoice and ChatTTS as candidates |

**Per-episode cost:** script ~$0.05 (gemini-3.8-flash at $0.75/$3.75 per M, `newsroom/social_writer.py:16`) + TTS $0.23–0.50 = **~$0.30–0.55** in the cloud, or $0.05 with local TTS. Money no object: a frontier model writes the script (~$0.50) + ElevenLabs v3 (~$2.60) + an editing pass ≈ **$3–4 an episode**. **Note:** the script price **doubles on 2027-01-01** (`newsroom/social_writer.py:14`), so the script becomes ~$0.10 and a live commentary line ~$0.20–0.50 a game.

### B2. Live commentary of a game

#### The source: structured feed, scorebug OCR, or vision

**Mu already has a better source than both the scorebug and vision.** Madden rewrites **`INGAME-RESUMEDATA` after every play**, and `pipeline/ingame_resume.py` decodes it: score, clock, quarter, down and distance, ball spot, **every play with passer, runner, receiver, yards and points**, events (interception, sack), drives, injuries and each player's running stat line (`pipeline/ingame_resume.py:155-156`; the `ingame_resume.py` entry in PROJECT_SPEC's Repository Layout; checked 2026-10-30 on a played Panthers–Falcons game; V3_STUDIO_PLAN "Live Color Layer").

| Source | Who did it? | Accuracy | Cost | GPU |
|---|---|---|---|---|
| **INGAME-RESUMEDATA poll** | Yes: player IDs, yards | Exact (it is Madden's own state) | $0 (reading a ~700 KB file: 13 snapshots in `verify_output/save_snapshots/*_INGAME-RESUMEDATA`, 700,322 bytes each, 2026-10-30 01:31–01:41) | None |
| Scorebug OCR (the pilot's reader, `tools/madden_pilot/sim.py`: possession, clock, the `1ST & xx` marker) | No: only score, clock, down | Good on a fixed layout, with known OCR traps | $0, but uses CPU for capture | None (Windows OCR) |
| Vision LLM on frames | Guesses | Poor. `LOCAL_VISION_LATENCY.md` measured `qwen2.5vl:7b` at 0.49 screen-kind accuracy on menus, and gameplay is harder | Cloud: ~$0.001–0.01 a frame × 1–2 fps × an hour = $5–70 a game; local is free but needs a GPU | Heavy |

**The structured feed is far cheaper and more accurate. Vision should not be the commentary source.** Keep the scorebug reader only as a cross-check and as the clock between plays.

#### JR's idea: watch the stream from another laptop

- **The GPU conflict exists only if a model runs on the PC's GPU.** With the structured feed, a **cloud** LLM and **cloud** TTS, the commentary stack on the PC is a file poll and two HTTPS calls: no GPU and almost no CPU. **The laptop does not remove a conflict, because this design has none to remove.**
- Streaming to a laptop **adds** load to the PC: an NVENC encode (a separate encoder block, usually a few percent of game performance *(memory, not measured)*) for Sunshine/Moonlight or Steam Remote Play. It also adds latency: ~50–200 ms over a LAN, or 2–10 s through Twitch or YouTube *(memory, not measured)*.
- **When the laptop does help:** (a) if JR wants **local** models with no cloud cost (local LLM plus Kokoro TTS on the laptop; the PC shares `INGAME-RESUMEDATA` over an SMB share and the laptop polls it), or (b) if the laptop is simply where JR watches and listens. In both cases the laptop should read the **file**, not the video.
- **Recommendation:** run the commentary from the PC (file poll + cloud calls) and play it out of the PC speakers, mixed with Madden's audio with the in-game commentary volume turned down (Madden's own play-by-play can only be swapped clip for clip with a mod, not removed live *(unverified — no repo source found)*). Use the laptop only for a fully local, zero-cost variant.

#### Latency budget

There are usually 15–30 s between snaps (V3 plan). Budget from the whistle to the first spoken word:

| Step | Estimate |
|---|---|
| Madden writes the file after the play | **unknown: must be measured** (it is written "after every play", which may be after the whistle or at the next play call) |
| Poll interval | 0.25–0.5 s |
| LLM first token (flash class, ~2k cached context, ~30-word line) | 0.4–1.5 s *(memory, not measured)* |
| Streaming TTS first audio | 0.2–0.6 s *(memory, not measured; Kokoro CPU measured 0.18–0.33 s, `VOICE_EXPERIMENT_KOKORO_2026-11-13.md` §5)* |
| **Total, excluding the file delay** | **~1–2.5 s** |

**It feels live if the first word comes within ~3 s of the whistle and the line ends before the next snap.** If a newer play appears in the file before a line has played, drop the stale line. Keep short stock reactions ready for big plays so the first sound is instant.

#### STT

**The structured design needs none.** STT is needed only for (a) JR talking back to the booth, or (b) transcribing Madden's own commentary so the colour layer doesn't repeat it. Options *(memory, verify)*: OpenAI gpt-4o-mini-transcribe ~$0.003/min, whisper-1 $0.006/min, Deepgram Nova-3 ~$0.004–0.008/min streaming, local faster-whisper $0 on CPU. A whole game is about 60–90 min, so cloud STT costs **about $0.25–0.55 a game** (whisper-1 at $0.006/min × 90 min = $0.54).

#### Per-game cost (about 150 plays *(estimate; the DB has no play-level table)*, about 1 h on screen)

| | Realistic | Money no object |
|---|---|---|
| LLM | colour line on ~60–150 plays: ~300k in (mostly cached) + 8k out on flash ≈ **$0.10–0.25** | Frontier model, two voices (play-by-play + colour), richer context ≈ $2–4 |
| TTS | ~10–12 min of speech on gpt-4o-mini-tts ≈ **$0.18** | ElevenLabs v3, two voices, ~25 min ≈ $2–5 |
| STT | none | ~$0.50 (talk-back) |
| **Per game** | **~$0.30–0.45** | **~$5–10** |

### B3. Monthly cost lines (audio)

| | Realistic | Money no object |
|---|---|---|
| Podcasts | 1 flagship a week ≈ **$1.50–2.50/month** cloud ($0.20 with local TTS) | Daily show + 32 weekly team shows on ElevenLabs ≈ **$500–680/month** (≈169 episodes × the doc's own $3–4 an episode; $450 only if team shows are shorter) |
| Live commentary | 4–5 watched games a month ≈ **$1.50–2/month** | Every on-screen game (~30 a month, one at a time) ≈ $150–300/month |
| Pregame, halftime and simmed-game recaps (V3 build order 1–3) | Included under podcasts, ~$0.05 each | ~$100/month |
| **Total** | **~$3–5/month** | **~$700–850/month** |

### B4. Cheapest decisive experiments

1. **Live feed latency, $0, no model.** During the next game shown on screen (any pilot session that reaches live play), run `tools.save_write_logger` on `INGAME-RESUMEDATA` and the pilot's recorder together, then compare the whistle time on the recording with the file's mtime for ~30 plays. Run it **in the mode JR actually uses (CPU vs CPU / watch)**, not only a game a human plays. This one measurement decides whether the live design works at all.
   **Final gate (JR, 2026-11-13):** the experiment passes only after a whole game simulated by the Madden pilot at **`SPEED: SLOW`** (the sim footer's speed setting, read by `tools/madden_pilot/sim.py` `sim_speed`). That is the mode a commentated game would actually run in. For every play, log the file's mtime and the plays it decodes. The gate checks that (a) a new `PLRS` play appears for every snap, with none missed or merged, (b) each play lands before the next snap with enough margin for the ~1–2.5 s generation budget in B2, and (c) score and clock match the scorebug reader throughout. If the file only updates at quarter or drive boundaries in slow sim, the live design falls back to the scorebug.
2. **Podcast, about $0.50.** One episode from last week's articles: script on the default newsroom model, gpt-4o-mini-tts or Kokoro, no music. JR listens to five minutes and decides whether it is worth hearing.

### B5. Top infeasibility risks

1. **INGAME-RESUMEDATA is not written, or is written late, in CPU-vs-CPU or watch mode.** It has only been confirmed on **one played game (2026-10-30, `pipeline/ingame_resume.py:155-156`)**; it has never been checked in CPU-vs-CPU/watch or at `SPEED: SLOW`. Fallback: the scorebug reader, which loses who did what.
2. **Clashing with Madden's own commentary.** Madden cannot be stopped mid-line *(unverified — no repo source)*, so the colour layer must speak between plays, or Madden's commentary must be muted and Mu must call play-by-play too (two voices, more cost).
3. **TTS vendor churn:** reported shutdowns of OpenAI TTS (2027-01-06) and Gemini preview TTS (2026-11-17). Hide them behind PRE_PC_WORK_2 A3's `synthesize()` interface with a local fallback.
4. **Listenability:** LLM banter repeats itself and sounds flat. This needs a variety memory (the lines already used this game and this season), and that is a writing problem more than a model problem.
5. **Facts in the script:** a podcast or colour line can state something false, just as an article can. The script needs the same fact gate.
6. **Voice-likeness rule:** never clone a real broadcaster or journalist, even "in the style of".

---

## Summary

| | Realistic monthly | Money no object | Decisive first step |
|---|---|---|---|
| A. Article art (post-2034, personal use) | ~$2–3 (or $0 local) | ~$290 + ~$120 one-off | 18 images, ~$1: which style, and does the player match his headshot? |
| B. Audio (podcasts + live) | ~$3–5 | ~$700–850 | Measure INGAME-RESUMEDATA's write delay in watch mode ($0) |

Neither part is blocked by cost. Because art is limited to the post-2034 league of generated players for personal use, Part A has no legal blocker left. It depends on a style decision and on whether players match their headshots. Part B depends on one latency measurement. JR's laptop idea doesn't hurt anything, but it isn't needed: the structured play feed plus cloud models never touches the GPU.
