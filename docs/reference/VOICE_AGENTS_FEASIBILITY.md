# Voice agents: feasibility, cost and what it would take

> **Retired note (2026-12-16, `OPEN_DECISIONS` D49).** The Gemini 3.8 TTS / Live route and `tools/voice_cast/` were retired
> on 2026-12-16 (Q4 = A, D34 superseded); §10's Gemini TTS measurements, pricing and `.env GEMINI_API_KEY` probe are kept
> as dated history only. Local Kokoro remains the future local voice route. No paid Gemini API route is live.

**Question (JR, 2026-11-13, via M-1414):** if Mu's agent conversations moved from text to **voice**, so that JR
could talk to any owner or player, what is feasible, what would it cost, and what would it take?

**Direction (JR, 2026-11-13, after the first draft):**
- **Nobody's voice is hand-designed.** Every GM, owner and player gets a **local voice blended from a corpus of base
  voices**.
- **GMs and owners need not sound like anyone.** Instead, the voice card's description is **rewritten from the voice they
  were actually given**.
- **Voice lives in Mu's web UI only.** It has nothing to do with Madden.

This version follows that direction. Premium cloud voices remain only as a reference and fallback (§4).

**Status:** this is a feasibility study. Nothing is built or planned yet, the PC was not used, and no number below was
measured on the PC. Author: `claude-opus-5-5 (agent-voice)`, 2026-11-13.

**Measured since (2026-11-13).** The Kokoro experiment (`VOICE_EXPERIMENT_KOKORO_2026-11-13.md`; frozen run in
`data/reference/voice_experiment_run_2026-11-13_36/`) ran most of §7 on a CPU and changes several claims below:

| Question | Measured (36 voices: 30 players, 6 GMs) | Where this doc changes |
|---|---|---|
| Do blends stay distinct? | Acoustic separation is real — EER **11.4 %**, d′ 2.45. **12 of 1,260 directed trials (1.0 %)** are closer than two recordings of one person — **10 of 630 person pairs (1.6 %)** — or **11.7 %** on the loose reading. **JR's blind listen is still pending** and decides which reading applies to §7's 10 % line. | §3.3, §7 |
| Is a weight-vector distance a good guard? | **No.** Recipe distance predicts acoustic distance only weakly (ρ ≈ 0.47–0.49), and 5 of the 6 closest-sounding pairs sit above the 0.25 redraw threshold. The guard has to check **rendered audio**. | §3.1, §9 |
| Do pitch and rate widen the space? | Barely: the blend alone keeps **96.4 %** of the median voice-to-voice distance, so pitch and rate add **4 %** while risking "sounds processed". | §3.1, §3.3 |
| Does it scale to 2,847 players? | Per conversation, yes (the guard costs 0–2 extra draws in a group of 6). League-wide, no: about **27–28 near-twins per player**, and capacity at a 10 % twin share is **36 voices**. | §3.3, §8 |
| How fast is Kokoro on CPU? | **5–6× real time on 8 idle threads**; first audio 0.18 s ("Yeah."), 0.21 s ("Here is the thing."), **0.33 s** for a full sentence. Under load it is **slower than real time** (1.2–1.6 s per audio-second). | §2.1, §4.3 |
| What does the guard cost? | ≈ **15 wall-minutes** (≈ **106 CPU-minutes**) to render and check 2,847 voices; ≈ **2 wall-hours** (≈ **13 CPU-hours**) to pre-render their tics. | §3.1 |

The run measured 36 voices, not 2,911. "Costs $0 and no listening time" was wrong on the second half: JR's
blind listen is still the verdict, and the rendered-audio guard costs the CPU time above. The run is frozen
(`FROZEN.txt` + `SHA256SUMS`, 168 wavs) so a rerun cannot move these numbers. **The Kokoro note itself is
PARTIAL** (audit-16 M-1494: its frozen wavs re-score 11 near-twin trials / 8 voices against the note's 12 / 9,
because scoring ran on float audio while the wavs are PCM_16), so treat these as the run's own summary, and
the note's correction as the authority if the two disagree. JR's direction (local blended
voices, no cloning) stands as written.

**The short answer:**
1. **It is feasible as a local, cascaded pipeline in the web UI:** JR's speech → text, the existing text agent, and a
   per-person blended voice (Kokoro-class, local).
   Speech-to-speech "realtime" models give the best latency, but each offers a small fixed catalogue of voices, so they
   cannot give 2,900 people distinct voices.
2. **Running it is almost free.** All-local voices and speech-to-text cost **$0**. Replies come from `glm-5.3-flash` on the
   existing Go plan, at **under $0.25 a month** of its allowance. Daily use comes to **about $0–7 a month**, the top of the
   range being a cloud speech-to-text fallback. **There is no one-off money cost:** voices are generated from a recipe,
   not cast (the measured one-off is CPU time, not dollars — see "Measured since").
3. **Latency:** with push-to-talk and streamed replies, mouth to ear is **about 0.6–1.2 s** with a local reply model and
   **about 1–2 s** with GLM on Go. These are estimates; the reply model's time to first token has never been measured.
   Kokoro's own first audio is now measured at **0.18–0.33 s on CPU** (§2.1).
4. **It does not need the PC.** Neither the experiment nor the product needs the PC or its GPU (§4.3). Kokoro runs on a CPU,
   and GLM is a network call. Only an optional local-reply-model arm needs the PC's GPU.
5. **Three things decide it:**
   - whether **blends from a few base voices stay distinct** (Kokoro has few male English bases);
   - the reply model's **time to first token**;
   - the **likeness rules** for real players and real-inspired owners.

Prices were checked on **2026-11-13**, mostly through secondary aggregators that disagree with each other. Each price
carries the date of its source. Confirm a vendor's own pricing page before spending against it.

---

## 1. Where the voice lives

- **Only in Mu's own web UI.** That UI is `Mu_Network` (React 19 + Vite), served by `server/api.py` at `/`. Voice has no
  connection to Madden.
- **The browser has everything a voice client needs:**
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
     `engines/gm_writer.py` and the voice cards already drive.
  3. **Player one-on-ones.** These are new and need a player-side writer, which does not exist today.
  4. **Voice memos.** A GM's inbox message also arrives as audio. This is asynchronous and has no latency budget.
- **The rule that keeps the rest of Mu intact:** **text stays the record.** The STT transcript becomes the message JR sent,
  and the agent's reply text is what is stored, fact-gated and audited. Audio only renders that text. Every existing check,
  table and history view keeps working, and voice can be switched off without losing anything.

## 2. The pipeline, stage by stage

```
JR's mic ─► VAD / endpointing ─► STT ─► agent reply (LLM, streamed) ─► sentence chunker ─► TTS (the person's blended voice, streamed) ─► speaker
              ▲                                                                                                                    │
              └──────────────── barge-in: JR speaks → stop playback, cut the reply at what was heard ◄──────────────────────────┘
```

### 2.1 The latency budget for something that feels like a conversation

People leave gaps of about 200 ms between turns. Voice agents feel acceptable at about **0.8–1.2 s** from mouth to ear and
feel like a walkie-talkie past about **2 s**. These are industry rules of thumb, not measured for Mu.

The table assumes push-to-talk, so no time is spent detecting the end of JR's speech.

| Stage | All local | Reply from GLM on Go | What Mu knows |
|---|---|---|---|
| STT on a short phrase | 0.2–0.4 s (Whisper turbo, GPU) / **unknown** on CPU | same | Not measured. On CPU, a smaller Whisper model or a cloud STT keeps this under 0.5 s |
| **Reply's first sentence** (about 15 tokens) | **0.2–0.5 s** warm | **Unknown: probably 0.5–1.5 s** | Mu has measured only *whole* replies:<br>• `glm-5.3-flash` gives an inbox reply in **2.28 s p50 / 3.06 s p95** (`GLM_UNIFICATION_MEASUREMENTS.md` §2);<br>• a live inbox reply came back in 1.9 s (`LIVE_LEAGUE_CHECKS_2026-11-12.md`);<br>• the local `gemma4:12b` gave a 98-token press answer in **0.99 s** warm, but takes **79.5 s** to load cold (`PRESS_CONFERENCE_CORPUS.md` §7.2) |
| Kokoro time to first audio | 0.18–0.33 s (CPU, measured) | same | **Measured on CPU 2026-11-13:** 0.18 s for "Yeah.", 0.21 s for "Here is the thing.", 0.33 s for a full sentence; 5–6× real time on 8 threads, slower under load (`VOICE_EXPERIMENT_KOKORO_2026-11-13.md` §5). Vendor GPU benchmarks give 22–180 ms |
| Network and playback buffer | 0.05 s | 0.05–0.15 s | |
| **Mouth to ear** | **≈ 0.6–1.2 s** | **≈ 1–2 s** | Without streaming, the measured 2.3 s whole-reply time makes it about **3 s** |

**What this means:**
- **Streaming is mandatory for live calls.** The reply has to stream, and TTS has to start on the first sentence while the
  model is still writing the second. Today's text sites return JSON (reply plus appraisal). A voice reply needs the spoken
  sentence first and the structured part after it.
- **Keep a local reply model loaded.** A cold one adds about 80 s to the first reply of a session.
- **Fillers hide the gap.** Pre-render each person's own tics ("Here is the thing —", "Maybe.") in their voice and play one
  the moment JR stops speaking. This buys 300–600 ms that sounds in character rather than like a pause. The tics already
  exist in `data/gm_voices_2026.json`.
- **Spoken replies have to be shorter than written ones.** A real coach's press answer averages **80.5 words**, about
  32 s spoken (`PRESS_CONFERENCE_CORPUS.md` §5.1). That is fine for a press conference, but a call turn should be one to
  three sentences.

### 2.2 Duplex and barge-in

- **Phase 1 is push-to-talk** (hold a key or the button). It needs no echo cancellation, no endpointing errors and no
  interruption logic. It is the right first build and is already usable.
- **Phase 2 is full duplex.** It needs:
  - browser echo cancellation plus a server-side VAD (Silero-class);
  - endpointing, which adds a 200–500 ms silence window: shorter answers sooner but cuts JR off;
  - an interruption rule: if JR speaks for more than about 300 ms while the agent is talking, stop playback, cancel the
    in-flight calls, and **truncate the stored reply at the words actually played**.
- **This plumbing does not have to be written from scratch.** LiveKit Agents and Pipecat are open source and run
  self-hosted. Pick one rather than write a VAD and turn-taking loop.

### 2.3 Speech to text

- **Run it locally by default** (a Whisper-family turbo model through faster-whisper, or a Parakeet-class model). Deepgram
  Nova-3 is the cloud fallback.
- **Football names are the accuracy risk.** Player surnames like Tagovailoa or Okereke get misheard. Bias recognition
  towards the roster names in context (a Whisper initial prompt; a Deepgram keyterm). This is untested for Mu, so it is part
  of the experiment (§7).

### 2.4 The agent's reply

- **No new model is needed.** The text side exists: GM voice cards, `engines/gm_writer.py`'s fact sheet v2, the inbox
  `/reply` path, and the press-conference agents.
- **What voice adds:** streaming, a spoken-length contract, and a "first sentence early" output shape.

## 3. Unique voices at scale: blended local voices for everyone

**The cast:**

| Who | How many | Real people? |
|---|---|---|
| GMs | 32 (2026 cast, authored cards) | **Fictional** (Beth Novak ATL, Hollis Lockhart AZ, …) |
| Owners | 32 | **Real-inspired**: `newsroom/config/owner_personas/` holds cited profiles of the actual owners |
| Players | 2,847 | **Real NFL players** (Madden roster) |
| Also available | coaches, reporters | coaches real, reporters fictional |

No source audio is used for anyone, and nobody is cloned. Every voice is **generated** from a recipe.

### 3.1 The recipe

Each person's voice is a small, deterministic recipe, seeded from their ID and stored in the database:
- **2–3 base voices and their weights.** Kokoro's voices are style vectors, so a weighted mix of them is a new voice.
- **A pitch offset and a speaking rate**, kept within a small range so the result does not sound processed.
  **Measured 2026-11-13: they add only 4 % of the spread** (the blend alone keeps 96.4 %), so treat them as
  character, not as a distinctness lever.
- **Optional:** energy or expressiveness, where the model supports it.

The same recipe always renders the same voice, across seasons and sessions. A new hire or rookie gets a recipe the moment
they first speak. Recipes take no vendor slots and no fee: **2,911 voices cost $0 in vendor fees**. The measured cost
is CPU time, not money: rendering and checking each voice costs ≈ **15 wall-minutes** (≈106 CPU-minutes) for the
cast and pre-rendering their tics ≈ **2 wall-hours** (≈13 CPU-hours), and **JR's blind listen is still outstanding**
(it decides whether the 1.0 % strict — 1.6 % per person pair — or 11.7 % loose reading of the distinctness test
applies).

Light constraints make the recipes sensible rather than random:
- Draw the bases from the matching sex and accent pool.
- Bias pitch by age (veterans and owners lower and slower, rookies brighter).
- Optionally add region (home state or college) where a base voice with that accent exists.
- **Keep the voices apart:** reject a new recipe that lands too close to anyone in the same team or the same conversation
  (a simple distance between weight vectors), so a QB and his GM never share a voice. **Measured 2026-11-13: that guard
  is too weak** — recipe distance predicts acoustic distance at only ρ ≈ 0.47–0.49, and 5 of the 6 closest-sounding
  pairs sit above the 0.25 threshold, so the build must check **rendered audio** instead.

### 3.2 Rewriting the voice card from the voice

The voice card follows the voice, not the other way round.
- **Turn the recipe into words automatically.** Pitch and rate bands become "deep", "light", "unhurried" or "clipped";
  each base voice gets a one-time human tag (for example "gravelly", "warm", "nasal").
- **Feed the result into the card.** It becomes the `register` line of the voice card, kept alongside the existing
  speech-terms register for GMs. A future card generator for owners and players can do the same.
- **The writer then describes how a person sounds consistently with how they actually sound.** The 32 authored GM registers
  ("Speaks low and slow …") are reconciled once: either adjust the recipe's rate and pitch to fit the card, or rewrite the
  card's sound words to fit the voice, as JR prefers.

### 3.3 Is the base corpus wide enough?

This is the main open question.
- **Kokoro's English corpus is thin on men.** Confirmed by the 2026-11-13 run: Kokoro v1.0 ships about **54 voices**,
  of which exactly **9 American and 4 British male** English ones. NFL players are nearly all men, so about 2,847 voices
  would be blended from about **13 male bases**.
- **Blending gives a real space, but per-conversation, not league-wide.** Measured: 1.0 % of directed trials are
  near-twins (1.6 % per person pair; 11.7 % on the loose reading), about **27–28 near-twins per player** at 2,847, and
  capacity at a 10 % twin share is **36 voices** — while pitch and rate add only 4 %. A global "everyone unique" cast
  is out of reach with 9 bases.
- **What matters is "distinct within a conversation".** JR hears a few voices at a time, so a backup in one team and a
  backup in another sounding alike rarely matters. The measured per-conversation guard costs 0–2 extra draws in a group
  of 6.

**Ways to widen the corpus, all local and free:**
1. **Pitch and rate — measured as cosmetic, not a widening lever (4 % of the spread).** Keep them for character, not for
   separation.
2. **Create more base voices from text descriptions.** Parler-TTS (Apache-2.0, from memory) generates a voice from a
   description like "a gravelly older man, slow, slight Southern accent". Use it offline to create dozens of new base
   voices; Kokoro then blends them if they can be converted into its voice format, which is **unknown and needs checking**.
3. **Use a second model with a larger speaker space** as the base source:
   - **Orpheus 3B**: Apache-2.0 according to its release; needs the GPU; latency **unknown**.
   - **StyleTTS2**: style vectors can be sampled.
   - **XTTS-v2**: speaker latents. Coqui Public Model License, **non-commercial**, so fine privately and a dead end if Mu is
     ever shared.

### 3.4 Likeness and legal limits (not legal advice)

- **Voice is part of a person's likeness.** Several US states protect it directly, among them **Tennessee's ELVIS Act
  (2024)** and **California's 2024 digital-replica laws** (AB 2602, AB 1836). A federal NO FAKES Act has been proposed; its
  status as of 2026-11 was **not checked**.
- **Player names for games are licensed collectively.** That licence runs through the NFLPA's group licensing programme.
  Madden has it; Mu does not.
- **What follows for Mu:**
  1. **Generic blended voices that imitate nobody are the right shape.** Never clone, and never steer a voice towards a real
     person.
  2. **The remaining risk is what is said, not the voice.** Synthetic speech saying invented quotes under a real name is the
     risky artefact if it leaves JR's machine. Keep voice output **out of anything published**, or use only the fictional
     cast (GMs, reporters) there.
  3. Label generated audio as synthetic in the UI.

## 4. Vendor and model shortlist (prices checked 2026-11-13)

**The plan is local (Kokoro and Whisper).** The cloud rows are kept as fallbacks and for comparison. "Source date" is the date
of the page the number came from, mostly secondary price trackers, not the vendor.

### 4.1 Text to speech

| Vendor / model | Price | Source date | Latency (time to first audio) | Notes |
|---|---|---|---|---|
| **Kokoro-82M** (local), **the choice** | $0 | — | **22–180 ms on GPU** (vendor benchmarks); under 1 GB VRAM; **CPU measured 5–6× real time, 0.18–0.33 s to first audio** | Apache-2.0. Blendable voice packs. An OpenAI-compatible server image exists |
| **Parler-TTS** (local), base-voice maker | $0 | — | Slower than Kokoro (**unknown**); not for live use | Voices from text descriptions (§3.3) |
| **Orpheus 3B** (local) | $0 | — | **Unknown** | Needs a GPU, about 6–8 GB at fp16 (estimate) |
| **XTTS-v2** (local) | $0 | — | **Unknown** | Non-commercial licence |
| **Piper** (local) | $0 | — | Fast on CPU (unmeasured) | Fixed voices, robotic for conversation. Licence moved under a GPL fork (**verify**) |
| ElevenLabs Flash v2.5 | **$0.05 / 1k chars** (most cited); $0.04 in some 2026-10 listings | 2026-07 to 2026-10 | Vendor claims real-time; **not verified** | Voice Design previews reportedly billed about 1,000 characters each (secondary source). Saved-voice slot limits per plan |
| ElevenLabs Multilingual v2 / v3 | ≈ **$0.10 / 1k chars**. **Not re-verified today**; from mid-2026 recall | ≤ 2026-06 | v3 is for expressive offline use (**unverified**) | |
| Cartesia Sonic 3.x | ≈ **$49 / 1M chars** normalised; Pro plan $5/month for 100k credits | 2026-05 to 2026-08 | **116–248 ms measured by third parties** (vendor < 90 ms) | |
| OpenAI `gpt-4o-mini-tts` | ≈ **$0.015 / min** (estimate from token prices) | 2025-03; still cited 2026 | **Unknown** | About 10 preset voices only. One source says it retires on 2027-01-06 |
| OpenAI realtime (speech to speech) | **Unknown** | — | Best in the class | Fixed voice catalogue, so not usable for unique voices |
| Azure Neural TTS | **$15–16 / 1M chars**; Neural HD $22 / 1M | 2026-07 | **Unknown** | About 400 prebuilt voices. Custom voices need consented recordings |
| Google Chirp 3: HD | **$30 / 1M chars** (0–1M tier) *(superseded on Google TTS by §10, 2026-11-19)* | 2026-11-13 (Google page as indexed) | **Unknown** | Superseded by Gemini 3.8 TTS (§10) |
| PlayHT | **None: the service is gone** (Meta acquired it in 2025-07; the API shut down by 2025-12-31) | 2026 | — | |

### 4.2 Speech to text

| Vendor / model | Price | Source date | Notes |
|---|---|---|---|
| **Local Whisper turbo / Parakeet**, **the choice** | $0 | — | Latency on the target machine **unknown**. On CPU, use a smaller model |
| Deepgram Nova-3 (streaming) | **$0.0048 / min** (promotional) against a regular $0.0077 / min; keyterm boosting is an add-on | 2026 | The cloud fallback |
| OpenAI `gpt-4o-transcribe` / `gpt-4o-mini-transcribe` | **$0.006 / min** / **$0.003 / min**; live `gpt-realtime-whisper` **$0.017 / min** | 2026 | |
| Azure real-time STT | **$1 / audio hour**, 5 h a month free | 2026-07 | |

### 4.3 Does it need the PC?

**No.**

| Part | Needs the PC's GPU? |
|---|---|
| Kokoro voices | No. 82M parameters, under 1 GB, runs on a CPU. **Measured 5–6× real time on 8 idle threads** (0.18–0.33 s to first audio); slower than real time under heavy CPU load (`VOICE_EXPERIMENT_KOKORO_2026-11-13.md` §5) |
| Replies from GLM on Go | No. It is a network call from wherever Mu's server runs |
| Speech to text | No. A small local Whisper model on CPU, or Deepgram for about $7 a month |
| Base-voice creation (Parler-TTS) | No. It is a one-off batch, slow on a CPU but run once |
| Local reply model (`gemma4:12b`) | **Yes.** This is the only part that wants the PC's GPU (RTX 5070 Ti, 16 GB). It is the fastest reply route, but it competes with Madden for memory when both run. It is optional |

The product runs wherever Mu's server runs. If that is the PC, Kokoro still leaves the GPU to Madden.

## 5. The cheap path: pre-rendered lines versus live streaming

Local synthesis costs nothing, so the choice here is about **latency, not money**.

| Content | Pre-render or cache? | Why |
|---|---|---|
| Fillers and tics per voice | **Pre-render once and cache** | They mask reply latency (§2.1) |
| **Voice memos** (an inbox message also delivered as audio) | **Render when the message is written** | No latency budget. It can use the slowest, best local model overnight (for example Orpheus through `pipeline/gpu_queue`, where audio is Tier 3 and waits for Madden to be idle) |
| **Press conference reporter questions** | **Render as each round is generated** | About 130 characters a question, about 1,600 a presser |
| **Live call replies** | **Stream** | Fact-specific, so they cannot be cached |

Cache key: `sha256(recipe, model, text)`. Opus audio at 32 kbps is about **0.24 MB a minute**, so even 100 hours is about
1.4 GB.

A voice-memo-only first version gives every agent a voice with **no** duplex work at all.

## 6. Cost

### 6.1 Unit prices

| Item | Local (the plan) | Cloud fallback |
|---|---|---|
| Synthesis per 1,000 characters | **$0** (Kokoro) | Azure $0.016, Google $0.030, Cartesia ≈ $0.049, ElevenLabs $0.05–0.10 |
| Voice creation per voice | **$0** (a recipe) | ElevenLabs Voice Design ≈ $0.45–0.90 (unconfirmed) plus slot plan |
| STT per minute | **$0** | Deepgram $0.0048 (promotional) – $0.0077, OpenAI mini $0.003, Azure $0.0167 |
| Reply per turn | `glm-5.3-flash` on Go **≈ $0.0001** (20 inbox calls cost $0.00236), inside the Go allowance; local `gemma4:12b` **$0** | A frontier model ≈ $0.005–0.02 (estimate) |

### 6.2 Worked example: one 10-minute GM call

**Assumptions:**
- The GM speaks about 5 minutes (about 4,500 characters) and JR about 4.
- About 20 reply turns.

| Stack | TTS | STT | Reply | **Total** |
|---|---|---|---|---|
| **All local** (Kokoro + Whisper + local `gemma4:12b`) | $0 | $0 | $0 | **$0** (electricity) |
| **Plan** (Kokoro + Whisper + GLM on Go) | $0 | $0 | ≈ $0.002 | **≈ $0.002** |
| Plan with cloud STT (Deepgram, regular rate, 10 min) | $0 | $0.08 | $0.002 | **≈ $0.08** |
| For comparison: ElevenLabs Flash + Deepgram + GLM | $0.23 | $0.08 | $0.002 | ≈ $0.31 |

### 6.3 Daily use

At about 30 minutes of calls a day, about 15 hours a month, with about 1,800 reply turns:

| Item | Monthly |
|---|---|
| Voices (Kokoro, local) | **$0** |
| STT, local | **$0**. Deepgram fallback **≈ $7** |
| Replies (GLM on Go) | **≈ $0.20** of the existing allowance |
| One-off voice creation | **$0** |
| **Total** | **≈ $0–7 a month**, plus electricity |

At heavy use (2 hours a day) it is still **≈ $1 a month**, or about $28 with Deepgram. Money is not a constraint on this
route. The constraints are quality and latency.

### 6.4 If money were no object

Spending more buys two things: **better-sounding voices** (premium cloud TTS for every line, ≈ $160–325 a month at
2 hours a day if every minute is agent speech; on the 50/50 split this doc assumes, about $80–160) and **a faster,
smarter reply model**. It buys no more distinct voices than the recipe route, because vendor
voice slots are the limit there. The recommendation is to stay local and spend nothing unless the experiment says the
blends sound too poor or too alike.

## 7. The cheapest decisive experiment

**Free, one evening, no Mu code changed, no PC needed.** It can run on any machine with a CPU and internet access.

1. **Distinct voices.**
   - Install Kokoro (CPU).
   - Generate **30 male recipes** from random player IDs (2–3 bases, pitch and rate within bounds), plus 6 for GMs with the
     same-team distance check.
   - Render the same sentence in each.
   - **Blind test:** JR listens in shuffled pairs and marks any pair that sounds like the same person, plus any voice that
     sounds processed.
   - **Pass if** fewer than about 10% of pairs clash and none sound processed. If it fails, add Parler-made base voices
     (§3.3) and repeat.
   - **Run 2026-11-13 (machine part):** 1.0 % of directed trials (1.6 % per person pair) on the strict reading — a
     pass — and 11.7 % on the loose one — a marginal fail; nothing obviously processed. **JR's blind listen is still
     pending and is the verdict.**
2. **Speed on CPU.** Log Kokoro's time to first audio and real-time factor on the CPU.
   **Pass if** time to first audio is under about 300 ms and synthesis runs faster than real time.
   **Run 2026-11-13:** 5–6× real time on 8 threads, 0.18 s ("Yeah.") and 0.21 s ("Here is the thing.") — a pass for
   short openers — but **0.33 s for a full sentence, so the 300 ms line is missed**; under load it is slower than real
   time. Clause-level chunking plus pre-rendered fillers is the fix.
3. **Reply latency.**
   - Stream ten inbox-style replies from `glm-5.3-flash` on Go and log the time to the first token and the first full
     sentence.
   - Optional: the same on the local `gemma4:12b`. This arm alone needs the PC's GPU.
   - **Pass if** p50 time to the first sentence is at most about 700 ms.
   - **Not run.**
4. **Names.** JR reads 20 sentences containing hard roster names. Run them through local Whisper, with the names as a
   prompt and without.
   **Pass if** names are at least 90% correct with the prompt.
   **Not run.**

**The verdict that follows:**
- All pass: propose a push-to-talk build on the press conference and GM inbox.
- Reply latency fails: build voice memos and press questions first (asynchronous). Those still give every agent a voice.
- Voices fail even with extra bases: try a second base model (Orpheus or StyleTTS2), or a premium TTS for the 64 GMs and
  owners only.

## 8. The top three things that could make it infeasible

1. **The base corpus is too narrow.** About 13 male English bases may not blend into voices JR can tell apart, or wide
   pitch and rate may sound processed. If extra base voices from Parler or another model can't fix that, "talk to any of
   2,847 players" shrinks to "everyone sounds like one of a few dozen men". **Measured 2026-11-13:** per-conversation
   distinctness survives (the guard costs 0–2 extra draws), global distinctness does not (~27–28 near-twins per player,
   capacity 36 voices at a 10 % twin share); pitch and rate add only 4 %.
2. **Reply latency.** Only whole replies have been measured (2.28 s p50 for GLM). If Go's time to first token is above about
   1 s, or Go buffers instead of streaming, live calls feel like a walkie-talkie. The fallbacks are the local reply model on
   the PC's GPU (fast, but it contends with Madden) or asynchronous voice only.
3. **Likeness.** Generic voices avoid imitation, but invented speech under a real player's or owner's name remains the risky
   artefact if audio is ever shared. That would limit any published audio to the fictional cast.

*Close fourth:* local model churn and licences. Kokoro and Parler are permissive; XTTS is non-commercial; Piper's licence
changed. Keeping each voice's recipe and the base-voice files in Mu's own storage means nothing depends on a vendor
staying in business, as PlayHT's users learned in 2025.

## 9. What a build would take, when it comes

This is the outline of a future `/propose`. It is not a plan.

1. **Server:**
   - a `voice_profiles` table (person ID, recipe: bases, weights, pitch, rate, seed, model version; plus the generated
     description);
   - a recipe generator with the same-team distance check;
   - a description generator that writes the voice card's sound words;
   - a local TTS/STT service (a Kokoro server and faster-whisper) behind a provider module beside
     `engines/llm_provider.py`, with a cloud fallback switch;
   - a streaming reply mode for `engines/gm_writer.py` (spoken length; sentence first, structure after);
   - a WebSocket audio endpoint;
   - the audio cache.
2. **UI:** a push-to-talk component in `Mu_Network`, on the press conference first and the inbox thread second.
3. **Later:** duplex and barge-in through LiveKit Agents or Pipecat, voice memos through the GPU queue, and a player-side
   writer for player calls.

---

## 10. Gemini TTS generation & Google voice spike (2026-11-19)

**Session:** `voice-google-spike` (`gemini-4-hydrogen-high`), bounded spike with a $1.00 cloud spend cap (`M-2118`,
`M-2141`–`M-2143`, `M-2157`–`M-2158`). **No production code changed; no PC/Madden/DB touched.** Initial run hit
`402` on depleted prepay credits; JR topped up AI Studio, after which all synthesis, TTFA, multi-speaker, and Live runs completed.

### What this changes

1. **The study's Google TTS row (§4.1: `Chirp 3 HD` at $30 / 1M chars, no voice design) is superseded.** Google's Gemini
   TTS generation (`gemini-3.8-flash-tts`, `gemini-3.8-flash-lite-tts`) ships native **Voice Design** (natural-language
   prompt → persistent `voice_...` ID), remixing, and replication on `POST /v1beta/voices` at a measured **$0.0117–$0.0168 / 1k chars**
   (mean **$0.0143 / 1k** Flash, **~$0.0122–$0.0129 / 1k** Flash-Lite) through 2026-12-31 (**$0.024–$0.029 / 1k** from 2027-01-01) —
   **3–8× cheaper today than ElevenLabs ($0.05–$0.10 / 1k)**.
2. **"Google has no duplex path" is superseded for prebuilt voices, and confirmed closed for custom voices.**
   `models/gemini-3.8-live` (`bidiGenerateContent`) gave **0.717 s TTFA** on prebuilt `Kore`, **but** explicitly rejected a
   designed `voice_...` ID with **`APIError 1007: Replicated voice is not supported for this model.`** Custom designed
   voices still require cascaded streaming (`interactions.create(..., stream=True)`, measured **1.14–1.70 s TTFA** nominal) + LiveKit/Pipecat for Phase 2 duplex.
3. **Scale ceiling is 200 stored custom voices per project**, not unlimited. That covers the ~64 GM/owner/media cast
   comfortably, but 2,847 roster players cannot each hold a `voice_...` slot — at scale, players must draw from the
   **217 `en-US` Extended Voice Library** voices (plus remixing / per-conversation assignment) or Kokoro blends.

### 10.1 Verified access, model IDs & SDK call shapes (`google-genai 2.34.0`)

Tested against `.env` (`GEMINI_API_KEY`) on 2026-11-19 (`v1beta` via `genai.Client(api_key=..., http_options={"api_version": "v1beta"})`):

| Model ID | Reported `version` | Role / features | `supported_actions` | Live smoke result (post top-up) |
|---|---|---|---|---|
| `models/gemini-3.8-flash-tts` | `3.8-flash-tts` | Design ✔, replication ✔, remixing ✔, multi-speaker ✔ (130 langs, expressive/studio) | `generateContent`, `countTokens`, `batchGenerateContent` | **OK** (`interactions.create` unary, `stream=True`, 2-speaker) |
| `models/gemini-3.8-flash-lite-tts` | `3.8-flash-lite-tts` | Same feature row (101 langs, cheaper single-speaker) | `generateContent`, `countTokens`, `batchGenerateContent` | **OK** (`interactions.create` unary + `stream=True`, renders 3.8 `voice_...` IDs) |
| `models/gemini-3.1-flash-tts-preview` | `3.1-flash-tts-preview` | Preview; no voice design/replication | `generateContent`, `countTokens`, `batchGenerateContent` | **OK** (`generate_content` prebuilt `Kore`: 3.192 s wall, 2.84 s audio, `$0.000726`) |
| `models/gemini-2.5-pro-preview-tts` | `gemini-2.5-pro-preview-tts-2025-05-19` | Older preview; no voice design/replication | `countTokens`, `generateContent`, `batchGenerateContent` | **OK** (`generate_content` prebuilt `Kore`: 4.079 s wall, 3.09 s audio, `$0.001548`) |
| `models/gemini-3.8-live` | `3.1-flash-live-03-2026` | Bidirectional Live API (prebuilt voices only) | `bidiGenerateContent` | **OK** prebuilt `Kore` (0.717 s TTFA); **1007 rejected** custom `voice_...` |

**Exact API call shapes verified live:**
- **Voice library (`GET /v1beta/voices`):** `client.voices.list(language_code=["en-US"], page_size=100)` returned **217 `en-US` prebuilt voices**
  (`East Coast` 52, `Northwest` 42, `General American` 30, `Inland Southern` 27, `Gulf Coast` 24, `West Coast` 24,
  `Midwest` 16, `Portuguese-Accented English` 2), plus 30 studio voices (`Kore`, `Puck`, `Charon`, `Fenrir`, `Algenib`, etc.).
- **Voice design (`POST /v1beta/voices`):** `client.voices.create(voice={"type": "prompted", "display_name": ..., "gender": ..., "accent": ..., "language_code": "en-US", "prompted": {"input": ...}}, store=True)`
  (`store=True` is mandatory for `type="prompted"`). Returns `voice_<id>`, `expire_time` (1-year inactivity TTL), `usage`, and a 24 kHz mono 16-bit `audio/wav` audition clip.
- **TTS synthesis (`POST /v1beta/interactions`, `v1beta` required):**
  `client.interactions.create(model="gemini-3.8-flash-tts", input=[{"type": "user_input", "content": [{"type": "text", "text": "..."}]}], response_format={"type": "audio", "mime_type": "audio/wav"}, generation_config={"speech_config": [{"voice": voice_id}]})`.
  Streaming passes `stream=True` + `mime_type="audio/l16", sample_rate=24000` and reads `event_type == "step.delta"` (`delta.type == "audio"`). Native 2-speaker dialogue passes `speech_config: {"speakers": [{"speaker": ..., "voice": ...}, ...]}` with `speech_metadata` annotations on each text part.

### 10.2 Voice design, register briefs, accent control & names/numbers (`data/reference/voice_spike/`)

Four voices were designed from 2–3 sentence `gm_voices.py`-vocabulary register briefs (speech terms, cadence, timbre, region — no cloning, D1-compliant), then tested on ~15-word football lines carrying NFL first names, years, and spoken draft picks (`engines/spoken.py` style). Manifests: `created_voices.json`, `spike_report.json`.

**Design previews (`client.voices.create`):**

| Preview WAV (`data/reference/voice_spike/`) | Voice ID | Brief / Role & Accent | Create wall | Preview duration | `usage` tokens |
|---|---|---|---|---|---|
| `design_01_southern_coach_preview.wav` | `voice_aazbq4fytd3d` | Older Southern head coach (`Inland Southern`, gravelly baritone, unhurried pauses) | 17.17 s | 28.80 s | 235 in / 720 audio out / 369 thought |
| `design_02_northeast_gm_preview.wav` | `voice_g8dxn3e2duut` | Clipped Northeast GM (`East Coast`, female, fast, cuts filler, impatient) | 12.74 s | 15.16 s | 225 in / 379 audio out / 173 thought |
| `design_03_westcoast_oc_preview.wav` | `voice_f620jrbezt9z` | Young West-Coast OC (`West Coast`, bright tenor, quick bursts, California vowels) | 16.62 s | 28.84 s | 216 in / 721 audio out / 270 thought |
| `design_04_neutral_coach_preview.wav` | `voice_futz3wd0junm` | Neutral control (`General American`, identical brief as `design_01` without drawl) | 20.99 s | 47.76 s | 239 in / 1,194 audio out / 233 thought |

**Rendered 15-word football lines (`interactions.create`):**

| Rendered WAV (`data/reference/voice_spike/`) | Model & Voice | Line (chars) | Wall (s) | Audio (s) | Tokens (in / audio) | Cost (USD) |
|---|---|---|---|---|---|---|
| `line_01_southern_coach_flash.wav` | `3.8-flash-tts` · `voice_aazbq4fytd3d` | *"Look, Malik, we are not moving our 2028 first for a backup cornerback today."* (76) | 137.82 *(stall)* | 5.52 s | 22 / 138 | $0.001253 |
| `line_02_northeast_gm_flash.wav` | `3.8-flash-tts` · `voice_g8dxn3e2duut` | *"Give me a yes or a no on Trevor, not three rounds of maybe today."* (65) | 2.97 s | 3.44 s | 18 / 86 | $0.000783 |
| `line_03_westcoast_oc_flash.wav` | `3.8-flash-tts` · `voice_f620jrbezt9z` | *"On third and six, Ja'Marr cleared the safety by two steps right out of motion."* (78) | 3.67 s | 4.00 s | 21 / 100 | $0.000910 |
| `line_04_neutral_coach_flash.wav` | `3.8-flash-tts` · `voice_futz3wd0junm` | Same 76-char Malik / `2028 first` line as `line_01` (accent control) | 3.93 s | 5.64 s | 22 / 141 | $0.001280 |
| `line_05_southern_coach_lite.wav` | `3.8-flash-lite-tts` · `voice_aazbq4fytd3d` | Same 76-char Malik / `2028 first` line as `line_01` (`flash-lite` A/B) | 3.22 s | 6.48 s | 22 / 162 | $0.000983 |

**Firsthand listen verdict on all rendered lines:**
- **Voice identity & register fit:** Each `voice_...` kept the exact persona from its audition preview onto the new line (`southern_coach` deep gravelly drawl, `northeast_gm` brisk clipped female East Coast, `westcoast_oc` energetic young West Coast tenor).
- **Accent control (`line_01` vs. `line_04`):** Both held the same older gravelly baritone timbre; `line_01` kept a natural, non-cartoonish Inland Southern drawl while `line_04` stayed clean General American. **Accent is reliably designable without cloning.**
- **Names, numbers & picks (`engines/spoken.py`):** `"Malik"`, `"2028 first"` (*"twenty twenty-eight first"*), `"Trevor"`, `"Ja'Marr"`, `"third and six"`, `"fourteen points"` all pronounced cleanly with zero stumbles on both `flash` and `flash-lite`.
- **`flash` vs. `flash-lite` (`line_01` vs. `line_05`):** `flash-lite` rendered the custom `voice_aazbq4fytd3d` identity and Southern drawl cleanly, paused slightly longer (`6.48 s` vs `5.52 s`), and cost 22% less on that line (33% less per audio token).

### 10.3 Measured latency, tail stalls, token equivalence & cost per 1,000 characters

- **Verified token equivalence:** Across all 9 unary `3.8` responses (`voices.create` + `interactions.create`), audio output tokens equal **exactly 25.00 tokens/second** (`138/5.52`, `86/3.44`, `100/4.00`, `141/5.64`, `162/6.48`, `300/12.00`).
- **Measured streaming TTFA (`interactions.create(..., stream=True)`, 3 runs each on 70–76 char lines, `audio/l16`):**
  - **`gemini-3.8-flash-lite-tts`:** TTFA **`1.139 s`**, **`1.193 s`**, **`135.285 s`** *(tail outlier)*; total wall `2.837 s`, `2.664 s`, `136.719 s` (`stream_lite_sample.wav` saved from run 1).
  - **`gemini-3.8-flash-tts`:** TTFA **`1.405 s`**, **`1.618 s`**, **`1.703 s`**; total wall `2.966 s`, `2.954 s`, `3.797 s`.
  - **Tail-stall caveat:** 2 of 11 `interactions.create` calls (`line_01` at `137.82 s` and `flash-lite` stream run 3 at `135.29 s`) stalled ~135 s before returning — any production wrapper needs a short request timeout (e.g. 6–8 s) + retry.
  - **Comparison vs. Kokoro:** Even nominal streaming TTFA (**1.14–1.70 s**) is **3.5–9× slower** than Kokoro CPU's measured **0.18–0.33 s**, so live calls still benefit from pre-rendered per-voice fillers (§2.1).
- **Measured cost per 1,000 characters** (`ai.google.dev/gemini-api/docs/pricing`, checked 2026-11-19; Batch halves audio out):

| Model | Input / 1M | Audio out / 1M (2026 → 2027) | Measured 2026 cost / 1k chars *(basis)* | 2027 cost / 1k chars |
|---|---|---|---|---|
| `gemini-3.8-flash-lite-tts` | $0.50 → $1.00 | **$6.00** → $12.00 | **~$0.0122–$0.0129** *(17.76 s / 220 chars streamed; 6.48 s / 76 chars unary)* | ~$0.0244–$0.0259 |
| `gemini-3.8-flash-tts` | $0.50 → $1.00 | **$9.00** → $18.00 | **$0.0117–$0.0168** *(mean **$0.0143** across `line_01..04`)* | ~$0.0286 |
| ElevenLabs Flash v2.5 / Multilingual | — | — | **$0.05–$0.10** (§4.1) | $0.05–$0.10 |
| Kokoro-82M (local) | — | — | **$0** (CPU time only) | $0 |

- **Exact total spike spend:** **`~$0.021` billed synthesis** (`$0.013641` logged across legacy/unary/multi-speaker runs + `~$0.0063` across the 6 streamed runs at 25 tok/s + `~$0.0007` Live audio) plus `$0.0276` list-equivalent on the 4 `voices.create` previews — **~$0.048 total** inside the $1.00 cap.

### 10.4 Free tier evaluation

Asked by JR on 2026-11-19:
- **No Free Tier on 3.8 TTS:** Google's official pricing table lists Free Tier as **Not available** for `gemini-3.8-flash-tts`, `gemini-3.8-flash-lite-tts`, `gemini-3.1-flash-tts-preview`, and `gemini-2.5-pro-preview-tts` (only `gemini-2.5-flash-preview-tts`, which lacks Voice Design, offers a Free Tier).
- **Prepay projects never fall back:** Before top-up, `.env`'s prepay-enabled key returned **`402 RESOURCE_EXHAUSTED`** on all synthesis/Live calls rather than using a free tier (only `voices.create` succeeded at $0 balance).
- **Terms & rate limits:** Google's Unpaid Services terms permit human review and model training on Free Tier prompts/audio (disqualifying private franchise/save text), and Free Tier RPM/RPD caps (~5 RPM / ~20–100 RPD) exhaust in ~1 conversation. Paid Tier (~$0.012–$0.014 / 1k chars) is non-training.

### 10.5 Duplex, Live API & multi-speaker exchange

- **Live API (`gemini-3.8-live`):** Prebuilt `Kore` (`live_prebuilt_kore.wav`, 2.20 s) connected in **0.302 s** with **0.717 s TTFA**, **but** passing `voice_aazbq4fytd3d` failed with `APIError: 1007 None. Replicated voice is not supported for this model.` Live API cannot drive designed GM/coach voices directly.
- **Multi-speaker exchange:**
  - `multispeaker_presser_flash.wav` (native 2-speaker `Kore` + `Fenrir` on `gemini-3.8-flash-tts`): **5.871 s wall**, **12.00 s** audio, 46 in + 300 out = **$0.002723**. Natural reporter/coach turn-taking, **but prebuilt voices only** and capped at 2 speakers.
  - `multispeaker_custom_concat.wav` (prebuilt `Kore` reporter + custom `voice_aazbq4fytd3d` coach concatenated from `audio/l16` with a 250 ms gap): **8.462 s wall**, **15.62 s** audio, **$0.003435**. Clean, natural presser exchange while keeping custom designed voices.

### 10.6 Recommendation for JR (evidence only — not decided)

> **DECIDED 2026-11-19 (JR: "Gemini wins").** Gemini 3.8 TTS is the voice layer for the ~64 named cast; Kokoro keeps the
> 2,847 players. The decision and its constraints are recorded as **D34** in `OPEN_DECISIONS.md`, which also marks D31
> (the Kokoro-native accent route) as superseded **for the cast only**. The bullets below are the evidence as it stood
> before JR's call, kept for the audit trail.

- **vs. ElevenLabs:** On our criteria, **Gemini 3.8 TTS wins on cost (3–8× cheaper in 2026), register-brief voice design, and accent control without cloning**, and handled NFL names/numbers/picks (`Malik`, `Ja'Marr`, `2028 first`, `third and six`) cleanly in every test line. Its main caveats are **1.14–1.70 s nominal TTFA** (needs pre-rendered fillers + 6–8 s retry timeouts to guard against occasional ~135 s stalls) and the **200 custom-voice project cap**.
- **vs. Kokoro accent route (D31):**
  - **For the ~64 named cast (GMs, owners, coaches, media):** **Strong candidate to replace Kokoro + Colab/GPU accent training** — fits easily under 200 slots, eliminates accent training entirely, and works with `flash-lite` at ~$0.012 / 1k chars (~$0.05 per 10-minute call).
  - **For 2,847 players:** **Does not replace Kokoro/library by individual design** (hard 200-slot limit); at-scale player voices would either share from the **217 `en-US` library voices** or stay on local Kokoro blends ($0, 0.18–0.33 s CPU TTFA).
- **Next step (for JR to call):** Listen to `data/reference/voice_spike/` (`line_01..05` and `multispeaker_custom_concat.wav` vs `multispeaker_presser_flash.wav`) against the frozen Kokoro samples, and choose whether to adopt Gemini 3.8 (`flash-lite` + custom `voice_...` for the named cast, library or Kokoro for players) or stay local on Kokoro (D31).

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
**`docs/reference/VOICE_EXPERIMENT_KOKORO_2026-11-13.md`** (the measured Kokoro run; frozen copy in
`data/reference/voice_experiment_run_2026-11-13_36/`),
`engines/gm_voices.py`, `data/gm_voices_2026.json`.
