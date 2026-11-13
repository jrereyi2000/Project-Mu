# Voice agents: feasibility, cost and what it would take

**Question (JR, 2026-11-13, via M-1414):** if Mu's agent conversations moved from text to **voice**, so that JR
could talk to any owner or player, what is feasible, what would it cost, and what would it take?
**Status:** this is a feasibility study. Nothing is built or planned yet, the PC was not used, and no number below was measured
on the PC. Author: `claude-opus-5-5 (agent-voice)`, 2026-11-13.

**The short answer:**
1. **It is feasible, but only in Mu's own UI and only as a cascaded pipeline.** The pipeline is speech-to-text → the existing
   text agent → per-agent text-to-speech. Speech-to-speech "realtime" models give the best latency, but each offers a small
   fixed catalogue of voices, so they cannot give 2,900 characters distinct voices.
2. **Money is not the blocker.** At list prices, a 10-minute GM call costs about **$0.10–$0.75** in the cloud and about
   **$0 marginal** if run locally. Daily use comes to roughly **$15–$100 a month**.
3. **Three things decide it:** the reply model's **time to first token**, which has never been measured for Mu; **unique voices
   at scale**, which means voice design rather than cloning and runs into vendor voice-slot limits; and the **likeness rules**
   for real players and real-inspired owners.
4. **Recommended shape:**
   - Push-to-talk first, then barge-in.
   - Hand-designed premium voices for the 64 GMs and owners.
   - A parametric (blended) local voice for every player.
   - Asynchronous "voice memos" and press-conference questions pre-rendered. Only live calls stream.

Prices were checked on **2026-11-13**, mostly through secondary aggregators that disagree with each other. Each price
carries the date of its source. Confirm a vendor's own pricing page before spending against it.

---

## 1. Where the voice lives

- **Not in Madden.** Madden 27 exposes no voice or chat API to mods, and the pilot only reads the screen and presses keys
  (`docs/reference/MADDEN_PILOT.md`). Nothing about voice can live in the game.
- **In Mu's own UI.** That UI is `Mu_Network`, React 19 + Vite, served by `server/api.py` at `/`. The browser has everything
  a voice client needs:
  - `getUserMedia` with `echoCancellation` / `noiseSuppression` / `autoGainControl`, which the browser's own echo
    cancellation needs for barge-in;
  - Web Audio playback;
  - WebSocket or WebRTC to the server.
- **Desktop and phone come almost for free.** The same page runs in a desktop browser or on JR's phone. **Mic capture needs
  a secure context**, though: `localhost` works, but phone or laptop access needs HTTPS. Tailscale's certificates or a
  reverse proxy would provide it. Without HTTPS the browser refuses the microphone.
- **Natural surfaces, in order of fit:**
  1. **Press conference.** JR, as the coach, answers reporters out loud. The reporters' questions are TTS and JR's answers
     are STT. It already has a turn structure (`start → pick → answer`) and short reporter lines.
  2. **Inbox calls with a GM or owner.** These would be a voice front-end on the existing `/draft` + `/reply` threads that
     `gm_writer` and the voice cards already drive.
  3. **Player one-on-ones.** These are new and need a player-side writer, which does not exist today.
  4. **Voice memos.** A GM's inbox message also arrives as audio. This is asynchronous and has no latency budget.
- **The rule that keeps the rest of Mu intact:** **text stays the record.** The STT transcript becomes the message JR sent,
  and the agent's reply text is what is stored, fact-gated and audited. Audio only renders that text. Every existing check,
  table and history view keeps working, and voice can be switched off without losing anything.

## 2. The pipeline, stage by stage

```
JR's mic ─► VAD / endpointing ─► streaming STT ─► agent reply (LLM, streamed) ─► sentence chunker ─► TTS (agent's voice, streamed) ─► speaker
              ▲                                                                                                           │
              └──────────────── barge-in: JR speaks → stop playback, cut the reply at what was heard ◄─────────────────┘
```

### 2.1 The latency budget for something that feels like a conversation

People leave gaps of about 200 ms between turns. Voice agents feel acceptable at about **0.8–1.2 s** from mouth to ear and
feel like a walkie-talkie past about **2 s**. These are industry rules of thumb, not measured for Mu.

| Stage | Budget | What Mu knows |
|---|---|---|
| End of speech detection (VAD endpointing) | 200–500 ms | **Unknown for Mu.** It is a tunable silence window: shorter answers sooner but cuts JR off. Push-to-talk makes it 0 ms. |
| STT final transcript (streaming) | 100–300 ms after the end of speech | Vendor-typical. **Not measured.** |
| **Reply: time to first token** | **≤ 500 ms** | **Unknown, and the critical one.** Mu has only measured *whole* replies: `glm-5.3-flash` on Go gives an inbox reply in **2.28 s p50 / 3.06 s p95** (`GLM_UNIFICATION_MEASUREMENTS.md` §2), a live inbox reply came back in 1.9 s (`LIVE_LEAGUE_CHECKS_2026-11-12.md`), and the local `gemma4:12b` gave a press coach answer of 98 tokens in **0.99 s** warm (`PRESS_CONFERENCE_CORPUS.md` §7.2). |
| TTS time to first audio | 75–250 ms | Cartesia Sonic: vendor claim < 90 ms, third-party 116–248 ms (2026-05 to 2026-07). Kokoro on GPU: 22–180 ms (vendor benchmarks, RTX 5090 down to 3050). ElevenLabs Flash: low and "real-time" by vendor claim, **not verified here**. |
| Network and playback buffer | 50–150 ms | |
| **Total** | **~0.8–1.5 s** if the reply streams | Without streaming, the measured 2.3 s whole-reply time alone breaks the budget: about **3 s** mouth to ear. |

**What this means:**
- **Streaming is mandatory for live calls.** The reply has to stream, and TTS has to start on the first sentence while the
  model is still writing the second. Today's text sites return JSON (reply plus appraisal). A voice reply needs the spoken
  sentence first and the structured part after it.
- **Fillers hide the gap.** Pre-render each voice's own tics ("Here is the thing —", "Maybe.") from its voice card and play
  one the moment JR stops speaking. This buys 300–600 ms that sounds in character rather than like a pause. The tics already
  exist in `data/gm_voices_2026.json`.
- **Spoken replies have to be shorter than written ones.** A real coach's press answer averages **80.5 words**, about
  32 s spoken (`PRESS_CONFERENCE_CORPUS.md` §5.1). That is fine for a press conference, but a call turn should be one to
  three sentences, so `gm_writer`'s style contract needs a "spoken" length.

### 2.2 Duplex and barge-in

- **Phase 1 is push-to-talk** (hold a key or the button). It needs no echo cancellation, no endpointing errors and no
  interruption logic. It is the right first build and is already usable.
- **Phase 2 is full duplex.** It needs:
  - browser echo cancellation plus a server-side VAD (Silero-class);
  - an interruption rule: if JR speaks for more than about 300 ms while the agent is talking, stop playback, cancel the
    in-flight LLM and TTS calls, and **truncate the stored reply at the words actually played**, so the agent doesn't
    "remember" saying what JR talked over.
- **This plumbing does not have to be written from scratch.** Open-source frameworks already provide it, for example
  LiveKit Agents and Pipecat (both permissive licences, both run self-hosted). Pick one rather than write a VAD and
  turn-taking loop.

### 2.3 Speech to text

- **Cloud streaming STT:** Deepgram Nova-3 is roughly the bar. **Local STT is also an option:** a Whisper-family
  turbo model via faster-whisper, or an NVIDIA Parakeet-class model.
- **Football names are the accuracy risk.** Player surnames like Tagovailoa, Ngata or Okereke get misheard. Both the cloud
  services (keyterm or keyword boosting, a paid add-on at Deepgram) and local Whisper (an initial prompt) can bias towards
  a vocabulary. Feed them the roster names in context: the opponent's, the team's and the player being discussed.
- **This is untested for Mu.** STT accuracy on these names should be part of the first experiment (§7).

### 2.4 The agent's reply

- **No new model is needed.** The text side exists: GM voice cards, `gm_writer`'s fact sheet v2, the inbox `/reply` path,
  and the press-conference agents.
- **What voice adds:** streaming, a spoken-length contract, and a "first sentence early" output shape.

### 2.5 Text to a voice for each agent

See §3 and §4. Voice cards help here too: their `register` field is already written "in speech terms", for example *"Speaks
low and slow, asks more than he answers, and lets you fill the quiet"* (AZ). That is close to what a voice-design prompt or
a steerable TTS's style instruction expects.

## 3. Unique voices at scale

**The cast:**

| Who | How many | Real people? | Source audio we may use |
|---|---|---|---|
| GMs | 32 (2026 cast, authored cards) | **Fictional** (Beth Novak ATL, Hollis Lockhart AZ, …) | none needed |
| Owners | 32 | **Real-inspired**: `newsroom/config/owner_personas/` holds cited profiles of the actual owners | **none; do not clone** |
| Players | 2,847 | **Real NFL players** (Madden roster) | **none; do not clone** |
| Also available | coaches, reporters (press conference) | coaches real, reporters fictional | none |

**Design, not cloning.** No consented source audio exists for anyone in this cast. Lifting broadcast or interview audio of real
players or owners to clone them is off the table, legally (§3.3) and under vendor terms: ElevenLabs, for example, requires
consent to clone a voice and blocks public-figure voices. So every voice has to be **designed**, either:
- **from a text description** (ElevenLabs Voice Design; Hume-style or "instruction" TTS such as OpenAI's `gpt-4o-mini-tts`), or
- **parametrically**, by blending base speaker embeddings in an open model (Kokoro voice-pack interpolation, or XTTS or
  Orpheus speaker latents) plus pitch and rate offsets, seeded from the person's ID so the same player always sounds the same.

### 3.1 What "distinct" can realistically mean

| Tier | Who | Method | Distinctness |
|---|---|---|---|
| **A: hand-cast** | 32 GMs + 32 owners (+ coaches if wanted) | Description-designed voices (ElevenLabs Voice Design or equal). Prompt from the voice card's `register`; JR listens to 3 previews and keeps one | Genuinely unique, studio quality |
| **B: featured** | ~100–300 players JR actually talks to (QBs, stars, captains, trade targets) | Description-designed from a generated card (age, region, position, personality traits Mu already has) | Unique, good quality |
| **C: everyone else** | ~2,500 players | **Parametric blend, local**: a deterministic `hash(player_id)` picks a blend of 2–3 base voices and small pitch/rate offsets, rendered when first needed | Distinct *within any one conversation*; across 2,500 voices some will sound alike. **Unknown:** how many blends JR can tell apart (that is experiment §7) |

**Persistence matters as much as uniqueness.** A designed voice has to be **saved** and referenced by ID: ElevenLabs Voice
Design returns different previews every time. A blended voice has to be **deterministic** (the seed plus the blend recipe
stored in the database).

### 3.2 What it costs to create the voices

| Route | Cost per voice | 64 (tier A) | 300 (tier B) | 2,847 (all) | Limit |
|---|---|---|---|---|---|
| ElevenLabs Voice Design | One secondary source says a design preview is billed as about **1,000 characters** of credits. With about 3 attempts × 3 previews, that is roughly 9k characters, **≈ $0.45–$0.90 a voice** at the API rate of $0.05–$0.10/1k (source dated 2026; **not confirmed on ElevenLabs' own page**) | **≈ $30–60** | **≈ $135–270** | **≈ $1.3k–2.6k** | **Saved-voice slots per plan.** One 2026 source gives Starter 10 / Creator 30; higher tiers were not verified. Thousands of saved voices means Enterprise (price **unknown**, custom), or not storing tier C at the vendor at all |
| OpenAI steerable TTS (`gpt-4o-mini-tts` + instructions) | $0 to create | $0 | $0 | $0 | Only the preset base timbres (about 10). The style instruction changes delivery, not identity, so it is **not unique at scale**. One secondary source says it retires on **2027-01-06** |
| Kokoro blends (local, Apache-2.0, 82M parameters) | $0, plus JR's listening time | $0 | $0 | $0 | Quality below the premium cloud voices. How many base voices are usable in US English, and how distinct the blends are, is **unknown until listened to** |
| Orpheus (local, about 3B, Llama-derived, Apache-2.0 per its release) | $0 | $0 | $0 | $0 | Needs a GPU, about 6–8 GB at fp16 (estimate). **Latency on the 5070 Ti is unknown** |
| XTTS-v2 (local, voice latents) | $0 | — | — | — | **Coqui Public Model License: non-commercial.** Coqui the company closed in early 2024. Fine for JR's private use, a dead end if Mu is ever shared or sold |

**The human cost dominates the money cost.** Casting 64 voices at about 3 minutes of listening each is roughly 3 hours of
JR's time. Casting 300 is about 15 hours, and casting 2,847 by ear is not realistic. Tier C exists for that reason.

### 3.3 Likeness and legal limits for real players and owners (not legal advice)

- **Voice is part of a person's likeness.** Several US states protect it directly, among them **Tennessee's ELVIS Act
  (2024)** and **California's 2024 digital-replica laws** (AB 2602, AB 1836). A federal **NO FAKES Act** has been proposed;
  its status as of 2026-11 was **not checked**.
- **Player names and likenesses for games are licensed collectively.** That licence runs through the **NFLPA's group
  licensing** programme. Madden has it; Mu does not.
- **What follows for Mu:**
  1. **Never clone** a real player's or owner's voice, and never prompt a design to *sound like* them ("a voice like Jerry
     Jones"). Design generic voices from neutral attributes such as age, region and energy.
  2. **Private use is lowest risk.** Synthetic speech in a real person's name, saying things the person never said, is the
     risky artefact if it leaves JR's machine (clips, a podcast, a public demo). Keep voice output **out of anything
     published**, or switch to the fictional cast (GMs, reporters) for anything shared. This links to the audio half of
     `ART_AND_AUDIO_FEASIBILITY.md`.
  3. Label generated audio as synthetic in the UI, and store no voice that was derived from a real recording.
  4. **The 32 fictional GMs carry none of this.** They are the safest place to start, which is another reason to start
     there.

## 4. Vendor and model shortlist (prices checked 2026-11-13)

"Source date" is the date of the page the number came from, mostly secondary price trackers, not the vendor.
**Verify each number on the vendor page before buying.**

### 4.1 Text to speech

| Vendor / model | Price | Source date | Latency (time to first audio) | Unique-voice route | Notes |
|---|---|---|---|---|---|
| **ElevenLabs Flash v2.5** (API) | **$0.05 / 1k chars** (most cited); $0.04 reported in some 2026-10 listings | 2026-07 / 2026-09; 2026-10 | Vendor claims real-time low latency; **not verified** | Voice Design, saved voices | Built for live streaming. On subscriptions, Flash costs 0.5 credit per character |
| **ElevenLabs Multilingual v2 / v3** | ≈ **$0.10 / 1k chars** (1 credit per character). **Not re-verified today**; from mid-2026 recall | ≤ 2026-06 | v3 is meant for expressive offline rendering, not live use (**unverified**) | Same | v3's audio tags ([sighs] and so on) suit pre-rendered memos |
| **Cartesia Sonic 3.x** | ≈ **$49 / 1M chars** normalised; about 1 credit per character; Pro plan $5/month for 100k credits | 2026-05 to 2026-08 | **116–248 ms measured by third parties** (vendor < 90 ms) | Voice design and clone; plan slot limits **unknown** | The latency leader among cloud options |
| **OpenAI `gpt-4o-mini-tts`** | $0.60 / 1M text-in tokens + $12 / 1M audio-out tokens ≈ **$0.015 / min** (estimate) | 2025-03 launch; still cited 2026 | **Unknown** | **None**: preset voices plus a style instruction | One source says it retires on 2027-01-06 in favour of `gpt-realtime-2.1-mini` |
| **OpenAI realtime (speech to speech)** | **Unknown**: no current price found | — | Best latency in the class (no separate STT and TTS hops) | **None**: fixed voice catalogue | Rules itself out for unique voices; could serve a single "narrator" |
| **Azure Neural TTS** | **$15–16 / 1M chars**; Neural HD $22 / 1M | 2026-07 (price tracker) | **Unknown** | Custom Neural Voice needs consented recordings (a clone route), so **not usable** for this cast | The cheapest serious cloud TTS; about 400 prebuilt voices give some variety without design |
| **Google Chirp 3: HD** | **$30 / 1M chars** (0–1M tier, from Google's pricing page) | 2026-11-13 (page as indexed) | **Unknown** | Prebuilt voices; custom voice requires consent | Free tier disputed between sources |
| **PlayHT** | **None: the service is gone.** Meta acquired it (2025-07); the API shut down by 2025-12-31 | 2026 | — | — | Off the list |
| **Kokoro-82M** (local) | $0 | — | **22–180 ms on GPU** (vendor benchmarks); under 1 GB VRAM | Voice-pack blending | Apache-2.0. An OpenAI-compatible server image exists. The best local fit for tier C |
| **Orpheus 3B** (local) | $0 | — | **Unknown** | Speaker conditioning, emotion tags | Heavier; competes with Madden and Ollama for VRAM |
| **Piper** (local) | $0 | — | Fast on CPU (unmeasured here) | Fixed trained voices only | Sounds robotic for conversation. Licence moved under a GPL fork (**verify**) |
| **XTTS-v2** (local) | $0 | — | **Unknown** | Speaker latents | Non-commercial licence (§3.2) |

### 4.2 Speech to text

| Vendor / model | Price | Source date | Notes |
|---|---|---|---|
| **Deepgram Nova-3** (streaming) | **$0.0048 / min** (promotional) against a regular $0.0077 / min; multilingual $0.0058 (promotional) / $0.0092; diarisation about +$0.002 | 2026 (Deepgram page and trackers) | Keyterm boosting for roster names is an add-on |
| **OpenAI `gpt-4o-transcribe` / `gpt-4o-mini-transcribe`** | **$0.006 / min** / **$0.003 / min**; newer `gpt-transcribe` $0.0045 / min | 2026 (OpenAI pricing page as indexed) | Better suited to batch than live; `gpt-realtime-whisper` (live) **$0.017 / min**. One source says mini-transcribe retires 2027-02-26 |
| **Azure real-time STT** | **$1 / audio hour** (≈ $0.0167 / min), 5 h a month free | 2026-07 | |
| **Local Whisper turbo / Parakeet** | $0 | — | Uses GPU or CPU; latency on the PC **unknown** |

### 4.3 The PC's own GPU

The PC has an RTX 5070 Ti with 16 GB. Its local models are documented in `LOCAL_VISION_LATENCY.md`: `qwen2.5vl:7b` takes 6.5 GB
and loads cold in 75 s, and the local press model `gemma4:12b` takes 79.5 s to load cold.

Local voice would compete with **Madden itself** for that GPU. `pipeline/gpu_queue` already ranks audio as **Tier 3**
(lowest) and checks whether Madden is idle, which suits pre-rendering at night but not a live call while Madden is running.
- **Kokoro (< 1 GB VRAM) is fine alongside Madden.** It may also run fast enough on the CPU; that speed is **unknown on this
  PC**.
- **Live Orpheus or a local reply LLM during a Madden session would contend for VRAM.**
- **What follows:** run live calls on cloud TTS and STT, or on Kokoro alone, and leave the GPU to Madden. Pre-rendering goes
  through the GPU queue overnight.

## 5. The cheap path: pre-rendered lines versus live streaming

| Content | Pre-render or cache? | Why |
|---|---|---|
| Fillers and tics per voice ("Here is the thing —", "Maybe.", greetings, "I'll get back to you") | **Pre-render once and cache forever** | A few dozen lines per voice. They mask latency (§2.1) |
| **Voice memos** (an inbox message also delivered as audio) | **Pre-render when the message is written** | Asynchronous, so there is no latency budget. It can use the best expressive model (ElevenLabs v3, or Orpheus overnight through the GPU queue) |
| **Press conference reporter questions** | **Render as each round is generated**, while JR is still answering | Questions average **21.5 words** (about 130 characters), 12 per presser, so **~1,600 characters a presser**. Time to synthesise is not the problem |
| Agent Wire, podcast and recap readings | Pre-render (covered in `ART_AND_AUDIO_FEASIBILITY.md`) | Asynchronous |
| **Live call replies** | **Stream**: they cannot be cached | Every reply is fact-specific and unique |

- **Cache key and storage.** Key the cache on `sha256(voice_id, model, text)`. Opus audio at 32 kbps is about **0.24 MB a
  minute**, so even 100 hours is about 1.4 GB.
- **When pre-rendering wins:** anything asynchronous or repeated. It lets Mu use the best, slowest voice model at night for $0
  locally, or at the cheapest cloud rate.
- **When live streaming wins:** a live exchange, and nothing else. It costs latency engineering and pays cloud TTS per
  character, so keep it to the calls JR actually holds.
- A voice-memo-only first version gets most of the "they have voices" experience with **no** duplex work at all.

## 6. Cost

### 6.1 Unit prices used (from §4, dated)

| Item | Low | High |
|---|---|---|
| Synthesis per 1,000 characters | Kokoro local **$0**, Azure **$0.016**, Google Chirp 3 HD **$0.030**, Cartesia **≈ $0.049** | ElevenLabs Flash **$0.05**, Multilingual / v3 **≈ $0.10** |
| Voice creation per voice | Kokoro blend **$0**, OpenAI preset **$0** | ElevenLabs Voice Design **≈ $0.45–0.90** (unconfirmed per-preview billing) + slot plan |
| STT per minute | local **$0**, OpenAI mini-transcribe **$0.003**, Deepgram **$0.0048 (promotional)** | Deepgram regular **$0.0077**, Azure **$0.0167**, OpenAI realtime-whisper **$0.017** |
| Reply LLM per turn | `glm-5.3-flash` on Go **≈ $0.0001** (20 inbox calls cost $0.00236, `GLM_UNIFICATION_MEASUREMENTS.md` §2), already inside the Go allowance | A frontier model with a long call history, **≈ $0.005–0.02** a turn (estimate) |

### 6.2 Worked example: one 10-minute GM call

**Assumptions:**
- The GM speaks about 5 minutes and JR about 4. The other minute is gaps.
- The GM speaks at about 150 words a minute, about 6 characters a word including spaces: **~4,500 characters** of TTS.
- STT bills the open microphone: about **10 minutes** if streaming the whole call, about 4 with push-to-talk.
- About 20 reply turns, each prompt about 4k tokens (voice card, fact sheet and transcript).

| Stack | TTS | STT | Reply LLM | **Total per call** |
|---|---|---|---|---|
| **Local-first** (Kokoro + local Whisper + GLM on Go) | $0 | $0 | ≈ $0.002 | **≈ $0.00** (electricity only) |
| **Cheap cloud** (Azure Neural + Deepgram promotional + GLM) | 4.5k × $0.016/1k = **$0.07** | 10 × $0.0048 = **$0.05** | $0.002 | **≈ $0.12** |
| **Live-quality cloud** (ElevenLabs Flash + Deepgram regular + GLM) | 4.5k × $0.05/1k = **$0.23** | 10 × $0.0077 = **$0.08** | $0.002 | **≈ $0.31** |
| **Money no object** (ElevenLabs v3/Multilingual + Deepgram regular + frontier LLM) | 4.5k × $0.10/1k = **$0.45** | **$0.08** | 20 × $0.01 = **$0.20** | **≈ $0.73** |

A **press conference** (12 questions, about 1,600 characters of reporter TTS plus about 6 minutes of JR's answers through STT)
costs about **$0.03–$0.21** on the same stacks.

### 6.3 Cost line 1: money is no object

**One-off:**
- Hand-design tier A (64) and tier B (~300) in ElevenLabs Voice Design: **≈ $165–330** in credits.
- Tier C (~2,500) at the same quality: **≈ $1.1k–2.3k**. This needs an **Enterprise** plan for the voice slots; its price is
  **unknown** (custom quote).
- Optional: commission human voice actors for the 64 fictional or core characters. Not priced here; that cost is unknown.

**Running, at heavy use (about 2 hours of conversation a day, 60 hours a month, the agent speaking half of it):**
- TTS: about **3.2M characters a month**, which is **≈ $160 (Flash) – $325 (v3)**.
- STT: 60 h × $0.0077 per minute, which is **≈ $28**.
- Frontier reply model: **≈ $50–150**.
- **Total ≈ $250–500 a month, plus the Enterprise fee.** None of this is a hard cap: the money line is bounded by JR's
  hours, not by price.

### 6.4 Cost line 2: a realistic monthly budget for daily use

**Assumptions:** about 30 minutes a day of live calls and press conferences, about 15 hours a month, the agent speaking about
7.5 of them (**≈ 405k characters**), plus voice memos (about 10 a day of 300 characters, **≈ 90k characters**).

| Option | Voices | Monthly |
|---|---|---|
| **A. Local-first** | Kokoro blends for everyone. Whisper local. GLM on Go (already paid for) | **≈ $0**, plus JR's casting time; quality mid |
| **B. Cheap cloud** | Azure prebuilt or Kokoro; Deepgram STT | TTS ≈ $8 + STT ≈ $7 = **≈ $15** |
| **C. Recommended hybrid** | ElevenLabs for the 64 GMs and owners (fits a mid-tier plan's slots) and Flash for live calls; Kokoro blends for players; Deepgram STT | Live TTS (GMs and owners, about 300k characters) ≈ $15 + memos ≈ $5–9 (v3) + STT ≈ $7, so **≈ $30–35 a month at API rates**. The ElevenLabs subscription needed for 64 saved slots may exceed the usage: plan prices were **not verified today** |
| **D. All-premium** | ElevenLabs for everyone JR talks to | **≈ $50–100** |

**The realistic budget is about $30–100 a month**, and about $15 if cheap voices are acceptable. The one-off cost of casting
the 64 core voices is **≈ $30–60**.

## 7. The cheapest decisive experiment

**One evening, about $5–25 of credits, no Mu code changed, no PC needed** (run from the laptop). It answers the three things
that decide it.

1. **Voices (the uniqueness question).**
   - Take 6 GM cards from `data/gm_voices_2026.json`. Design each twice: in ElevenLabs Voice Design from the card's `register`,
     and as a Kokoro blend.
   - Render each GM's two `samples` lines in both voices.
   - Make 12 more Kokoro blends from random player IDs.
   - **Blind test:** play the clips shuffled. JR names which GM each clip is, and marks any two players that sound like the
     same person.
   - **Pass if** JR matches at least 5 of 6 GMs to their cards on the designed voices, and fewer than 2 of the 12 player
     blends clash.
2. **Latency (the time-to-first-token question).**
   - Stream one inbox-style reply from `glm-5.3-flash` on Go, and one from the local `gemma4:12b`, and log time to first
     token.
   - Pipe the first sentence into ElevenLabs Flash or Cartesia streaming and log time to first audio.
   - Ten runs each.
   - **Pass if** p50 time to first token is at most 700 ms and the estimated mouth-to-ear time is at most 1.5 s with
     push-to-talk.
3. **Names (the STT question).**
   - JR reads 20 sentences containing hard roster names. Run them through Deepgram (with and without keyterms) and local
     Whisper turbo.
   - **Pass if** names are at least 90% correct with boosting.

**The verdict that follows:**
- All three pass: propose a push-to-talk GM and press-conference build.
- Latency fails: build **voice memos and press-conference questions only** (asynchronous), which still gives voices without
  conversation.
- Voices fail: limit voices to the 64 core characters and leave players as text.

## 8. The top three things that could make it infeasible

1. **Reply latency.** Mu has only ever measured whole replies, at **2.28 s p50 / 3.06 s p95** for `glm-5.3-flash`. If the Go
   route's time to first token is above about 1 s, or Go buffers instead of streaming, live calls feel like a walkie-talkie.
   Fillers and push-to-talk soften this; they do not fix it. The fallback is asynchronous voice only.
2. **Uniqueness at scale.**
   - **Vendor side:** design-quality voices are limited by saved-voice slots (thousands means Enterprise, at an unknown price).
   - **Local side:** blended voices may fall into a "same five guys" sameness.
   - **Consistency:** a voice must stay the same across seasons and sessions.
   - If the experiment shows blends are not distinguishable, "talk to any of 2,847 players" shrinks to "talk to the people who
     matter".
3. **Likeness and terms.**
   - Owners and players are real people. A designed voice speaking invented quotes under a real name is the kind of digital
     replica that ELVIS-style laws and vendor rules target, especially once audio leaves JR's machine.
   - Cloning is ruled out entirely.
   - If Mu is ever shared or published, real-name voices may have to go, leaving the fictional GMs and reporters.
   - Vendor model churn compounds this: PlayHT vanished with its users' voices in 2025, and OpenAI's mini TTS and transcribe
     models are reportedly retiring in early 2027. Keep each voice's design recipe (description and seed) in Mu's own
     database, so a voice can be recreated on another vendor.

*Close fourth:* GPU contention with Madden on the 16 GB card. Plan around it with cloud or Kokoro for live calls and the GPU
queue for overnight rendering.

## 9. What a build would take, when it comes

This is the outline of a future `/propose`. It is not a plan.

1. **Server:**
   - a streaming reply mode for `engines/gm_writer.py` (spoken length; sentence first, structure after);
   - a `voice_profiles` table (person ID, tier, vendor, voice ID or blend recipe, seed, and the description used);
   - a TTS/STT provider module beside `engines/llm_provider.py`;
   - a WebSocket audio endpoint;
   - the audio cache.
2. **UI:** a push-to-talk component in `Mu_Network`, on the press conference first and the inbox thread second.
3. **Casting tool:** generate three previews per core character, JR picks one, store it.
4. **Later:** duplex and barge-in through LiveKit Agents or Pipecat, voice memos through the GPU queue, and a player-side
   writer for player calls.

## Sources (checked 2026-11-13)

ElevenLabs pricing and Voice Design:
[activepieces 2026](https://www.activepieces.com/blog/elevenlabs-pricing-2026-plans-credits-and-costs),
[puter 2026-06](https://developer.puter.com/tutorials/elevenlabs-api-pricing/),
[invideo 2026-08](https://invideo.io/blog/ai-voice-model-pricing/),
[dev.to](https://dev.to/techsifted/elevenlabs-pricing-2026-plans-credits-and-api-costs-explained-1549),
[ElevenLabs Voice Design help](https://elevenlabs.io/docs/help-center/product/voices/voice-design).

OpenAI:
[pricing page](https://developers.openai.com/api/docs/pricing?no_head=1),
[launch coverage](https://www.neowin.net/news/openai-announces-next-generation-audio-models-to-power-voice-agents/),
[developersdigest](https://www.developersdigest.tech/models/speech/openai).

Cartesia:
[eesel](https://www.eesel.ai/blog/cartesia-sonic-3-pricing),
[cloudtalk 2026-05](https://www.cloudtalk.io/blog/cartesia-pricing/),
[Vapi humanness index](https://humannessindex.vapi.ai/models/cartesia-sonic),
[speechify 2026-07](https://speechify.ai/alternatives/cartesia).

Azure:
[perkstack 2026-07](https://perkstack.co/blog/cheapest-azure-tts-api),
[Azure Speech pricing](https://azure.microsoft.com/fr-fr/pricing/details/speech/).

Google:
[Cloud TTS pricing](https://cloud.google.com/text-to-speech/pricing),
[Artificial Analysis Chirp 3 HD](https://artificialanalysis.ai/text-to-speech/models/chirp3-hd).

Deepgram:
[pricing](https://deepgram.com/pricing),
[convertaudiototext](https://convertaudiototext.com/blog/deepgram-nova-3-explained).

PlayHT:
[texttolab](https://texttolab.com/blog/play-ht-shutdown-alternatives),
[cognitivefuture](https://cognitivefuture.ai/elevenlabs-vs-playht-alternatives/).

Kokoro and Orpheus:
[gigagpu Kokoro latency](https://gigagpu.com/kokoro-tts-latency-by-gpu/),
[spheron 2026](https://www.spheron.network/blog/deploy-open-source-tts-gpu-cloud-2026/),
[Baseten TTS models](https://www.baseten.co/inference-engineering/book/06-modalities/tts-models/).

Mu's own numbers:
`docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §2,
`docs/reference/LIVE_LEAGUE_CHECKS_2026-11-12.md`,
`docs/reference/PRESS_CONFERENCE_CORPUS.md` §5.1 and §7.2,
`docs/reference/LOCAL_VISION_LATENCY.md` §1,
`engines/gm_voices.py`, `data/gm_voices_2026.json`.
