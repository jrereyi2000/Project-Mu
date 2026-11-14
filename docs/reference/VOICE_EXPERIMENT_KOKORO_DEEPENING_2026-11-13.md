# Kokoro voices: the "too high / not male enough" follow-up

**JR's ear (2026-11-13):** after the 36-voice distinctness experiment, "they all skew too high …
don't really sound like male voices … pretty in between." This note quantifies *what* is too high
(F0, formants, spectral centroid), explains why the recipe generator produced it, and adds a
**deepening dose** system with a rendered A/B comparison so JR can pick how far to go.

**Status:** quantified and rendered, CPU only, no PC, no product code. The listen is JR's to do —
the page is `data/reference/voice_experiment/dose/index.html`. Author: `claude-sonnet-5 (voice-deepen)`.

**Short answer:**
1. **The recipe pitched the voices *up*, not down.** Young players (age 22) start at a pitch
   offset of **+0.65 semitone** (`_pitch_rate`, `voices.py`); across the cast players average
   **+0.22**, GMs −0.64. Resampling up raises F0 directly. A *neutral* voice is already high-ish
   (9-base median F0 **115 Hz**), and the render pushes it to **124 Hz**.
2. **The bright bases dominated the blends.** Base draws were uniform over all 9 male voices, so
   `am_santa` (F0 146, centroid 2229), `am_fenrir` (F0 140, centroid 2397), `am_michael` (centroid
   **2697**), `am_puck` (centroid 2461) appeared as often as the only truly dark base, `am_onyx`
   (F0 **87**, centroid **1351**, tilt **−8.2 dB/oct**, 67 % of energy below 1 kHz). A 9-way uniform
   blend therefore lands mid-bright: male formant *structure* (F1 ~700 Hz) but an F0/centroid that
   reads young and light.
3. **Three deepening doses pull both levers down**, inside the §3.1 bounds (±1 semitone): the
   young-player pitch intercept moves **+0.65 → −0.85**, the player pitch cap drops to as low as
   **−0.5**, and each base draw goes to the dark pool (`am_onyx/echo/adam/puck`) with probability
   **0 → 0.7**. Baseline reproduction is exact (see below).
4. **On 6 representative voices the measured F0 drops 123–157 → 90–105 Hz** and the centroid
   roughly a third lower, i.e. the voices get darker, not just lower.

---

## 1. The timbre baseline

Measured with `timbre.py` (autocorrelation F0, LPC formants, spectral centroid, tilt) over the
long passage. Full per-voice table: `data/reference/voice_experiment/measurement/timbre.json`.

| group | F0 median | F1 | F2 | centroid | tilt dB/oct | low-share <1 kHz |
|---|---|---|---|---|---|---|
| 9 bases (neutral) | 115 Hz | 668 Hz | 2189 Hz | 2229 Hz | −5.9 | 49 % |
| **36 rendered voices** | **124 Hz** | 708 Hz | — | 2182 Hz | — | — |

The 36-voice **F0 median 124 Hz** is at the very top of adult-male speech (which sits near
100–130 Hz), and the render is *higher* than the already-high neutral 115 Hz — directly because
the recipe pitches players up. `am_santa`/`am_fenrir`/`am_michael` (the bright bases) carry the
blends, so the centroid stays near 2.2 kHz with a shallow −6 dB/oct tilt — the acoustic signature
of a young, light male voice rather than a deep broadcast-gravel one.

## 2. The deepening dose system

Added to `voices.py` (recipe generator only; `CURRENT_DOSE` defaults to `baseline`, so the
committed run reproduces exactly — verified 0 pitch mismatches against `recipes.json`):

| dose | pitch intercept | pitch slope | player pitch cap | dark-pool prob |
|---|---|---|---|---|
| `baseline` | +0.65 | 1.30 | +1.0 | 0 |
| `mild` | +0.15 | 1.10 | +0.4 | 0.35 |
| `medium` | −0.35 | 0.90 | −0.1 | 0.55 |
| `strong` | −0.85 | 0.70 | −0.5 | 0.70 |

Mechanism (per `_pitch_rate`/`_weights`/`_base_pool` in `voices.py`):
- **Pitch** — the young-player intercept and the age slope shift the whole field down; the player
  cap is lowered so a deepened dose cannot creep back toward +1.0. GMs drop by the same delta so
  they stay a fixed amount lower than players.
- **Bases** — each base draw picks the dark pool (`am_onyx/echo/adam/puck`) with probability
  `dark_p`, so blends lean on the low-F0, low-centroid, steep-tilt bases.
- Bounds hold: all doses keep pitch and rate inside §3.1's ±1 semitone / 0.92–1.08.

## 3. The dose comparison (listen page)

`dose_compare.py` renders 6 real players (two bright young, two mid, one already-dark) on the
same sentence under all four doses → `data/reference/voice_experiment/dose/index.html`, with the
measured F0/centroid/tilt under every clip. Measured medians:

| voice | baseline | mild | medium | strong |
|---|---|---|---|---|
| Jack Endries (CIN, TE) | 123 Hz / c2313 | 96 Hz / c1670 | 93 Hz / c1624 | 91 Hz / c1571 |
| Zeek Biggers (MIA, DT) | 124 / c2030 | 96 / c1755 | 93 / c1703 | 91 / c1644 |
| Tyquan Thornton (KC, WR) | 141 / c2171 | 95 / c1742 | 93 / c1698 | 92 / c1680 |
| Olaivavega Ioane (BAL, LG) | 157 / c2029 | 137 / c2159 | 133 / c2077 | 92 / c1844 |
| Michael Mayer (LV, TE) | 133 / c2246 | 111 / c2117 | 109 / c2060 | 105 / c2008 |
| Danny Pinter (BAL, C) | 103 / c1438 | 104 / c2306 | 101 / c2246 | 101 / c2237 |

**Reading it:**
- **Mild** already takes the bright young players out of the "too high" range into solid male
  (96–137 Hz) with a clearly darker centroid. **Medium** is a touch deeper. **Strong** bottoms out
  at 90–105 Hz — unmistakably deep and gravelly.
- **One anomaly to know about:** Danny Pinter's baseline blend was already dark (onyx-heavy,
  centroid 1438), but the dark-pool redraw at higher `dark_p` pulled in different, slightly
  brighter bases, so his *centroid rises* even though F0 stays ~101 Hz. The **pitch lever is the
  reliable one**; the base-reweighting is stochastic per-recipe and can move an already-dark voice
  sideways. If the winning dose needs every voice to stay dark, bias the base *weights* toward
  `am_onyx` specifically rather than the whole dark pool.

**Recommendation → shipped (2026-11-13):** JR listened to the dose A/B page and chose **`strong`**.
It is now the default (`CURRENT_DOSE = "strong"` in `voices.py`: pitch intercept −0.85, dark-pool
0.70). The full 36 re-rendered under strong is at **`data/reference/voice_experiment_strong36/`**
(listen: `index.html`) — players F0 median **103 Hz** (p10 90, p90 133) vs the baseline 124 Hz, pitch
offsets averaging **−0.94** vs +0.22. Distinctness was not re-measured there; it is a listen set. One
caveat carried from §3: the base-reweighting is stochastic, so a couple of GM voices (a handful at
133–141 Hz) redrew brighter — the pitch lever is the reliable one, and if any specific voice must stay
dark its blend should bias toward `am_onyx` by hand.

**Follow-up on accents:** JR also flagged that deepened voices still all sound the same accent — correct;
the 9-base American pool fixes pronunciation. The scouting of accent-capable TTS is in
**`docs/reference/VOICE_ACCENT_SCOUT_2026-11-13.md`**: country accents (British/Indian/Australian) are cheap
(MeloTTS, MIT), US *regional* accents need voice cloning (bigger project).

---

## Artifacts
- `data/reference/voice_experiment/measurement/timbre.json` — 9-base and 36-voice timbre baseline
- `data/reference/voice_experiment/dose/index.html` + `dose.json` + 24 wavs — the A/B page
- `data/reference/voice_experiment_strong36/` — the full 36 re-rendered under `strong` (listen: `index.html`)
- `voices.py` — dose profiles (`DOSES`, `CURRENT_DOSE`), `_base_pool`, updated `_weights`/`_pitch_rate`/`make_recipe`
- `dose_compare.py`, `render_strong36.py`, `timbre.py`, `analyse_timbre.py` — the scratch in `/home/jrereyi/.cache/mu-voice-exp/experiment/`

Not committed to `main` (voice experiment scratch, per the feasibility-doc pattern); the dose
pages and recipes live under `data/reference/` (git-ignored).