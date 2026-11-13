# Article-illustration experiment (2026-11-13)

The A9 experiment from [ART_AND_AUDIO_FEASIBILITY.md](ART_AND_AUDIO_FEASIBILITY.md#a9-cheapest-decisive-experiment-about-1-and-one-hour-no-madden),
run locally instead of on Flux 2 (Fal) because **no Fal or Replicate key exists** in this
environment — only `GEMINI_API_KEY`, which this experiment never used. Six hero images and
twelve mood plates for the **week-3 slotted articles of 2026**, generated on JR's RTX 5070 Ti.

**Look at them here:** `data/reference/article_art/site/index.html` (open in a browser).
Source candidates: `data/reference/article_art/raw/`. Git-ignored; nothing in `Mu_Network/src`
changed.

---

## 1. What ran, and what it cost

| | |
|---|---|
| Model | `stabilityai/stable-diffusion-xl-base-1.0`, fp16, from the local HF cache (offline) |
| Sampler | DPM-Solver++ (Karras), 34 steps, CFG 7.0, 1024×576 |
| Money | **$0.** No API call of any kind. ~10 minutes of a 350 W card ≈ **$0.01 of electricity** |
| GPU time | **271 s** for 54 candidate images (mean 5.0 s; heroes 4.3 s, plates 5.4 s) + ~190 s for the first pass + ~2 min of identity probes = **under 10 minutes of generation** (the experiment's wall clock was ~45 min: the rest was looking at the frames and writing this) |
| Peak VRAM | **8.84 GiB** (fits beside a game on the 16 GB card; Madden was not running) |
| Output | 18 chosen images → 18 WebP, **mean 50 KB** (27–80 KB), 0.88 MB total; 36.7 MB of PNG originals kept off the site |
| Drafts | 54 candidates (3 per item) + 18 from the first pass + 6 identity probes |

The experiment also survived a harness restart: the first pass was launched with
`setsid nohup` and kept generating through it, which is why nothing was lost.

## 2. Method: what the art brief was allowed to know

`data/reference/article_art/art.py` reads the six slotted rows of `news_feed` (2026 week 3)
out of `madden_mu2026` through `docker exec … psql`, with `article_teams`, `article_players`,
the subject `games` row and the teams' previous-week result. **The article prose is never
read.** The brief is built only from: slot, article type, fact-gate status, tagged teams and
players with their mention roles and counts, and the score of the game that subject
reference points at.

From those, `mood_for()` picks one of six moods (`triumph`, `heartbreak`, `grind`,
`anticipation`, `front-office`, `borrowed-time`) and a subject object; a fixed house template
adds the painted style, the team palette and a wide 16:9 composition. This is the A7 rule
implemented literally: the mood comes from the result, not from the writer's prose. A banned
list (no text, numbers, scoreboards, logos, trophies, injuries, officials) goes in the
negative prompt and in the brief.

Heroes get three candidates each; the plate library is 6 moods × 2 teams.

## 3. How good is it? (candidate picked: 3 per slot, one rejected)

| Slot | Article | Mood | Picture | Read |
|---|---|---|---|---|
| Hero 500 | "Why Half the NFL's Unbeaten Teams Are Living on Borrowed Time" | borrowed-time | a stone obelisk alone on a plain | **Best in the set.** A real editorial metaphor for fragile 2-0 starts. The chosen one lost the "hairline fractures" the brief asked for, so it leans on the headline to carry "borrowed time" |
| Slot 1 · 499 | "Why Week 3 Will Blow Up Everything You Thought You Knew" | forecast | a stadium bowl under a bruised sky, floodlights lit | Good, generic. The second and third candidates stopped reading as a stadium at all (a floodlit gantry, a power line in a field) |
| Slot 2 · 496 | "How Lou Anarumo Built a Prison for Patrick Mahomes" | demolition | a painted portrait of the quarterback, no scheme, no loss | **Fails as illustration.** It is a good painted portrait and it is the right man's shirt colour, but nothing in it says "prison" or "42–0". A calm star portrait under a demolition story is tonally wrong |
| Slot 3 · 497 | "Why Jaxson Dart Represents Football's Most Dangerous High-Wire Act" | high-wire | a painted portrait of the quarterback | **Fails as illustration**, same reason: no cable, no risk, no high wire |
| Slot 4 · 498 | "What Front Offices Are Really Learning from the First Two Weeks" | front-office | a war room at the end of the day: lamp, papers, framed walls | **Works.** The mood and the article agree |
| Slot 5 · 501 | "The Arrowhead Dismantling Proves Jonathan Taylor Is the League's Ultimate Lever" | triumph | a runner in blue and white in a corridor of light | **Works**, and the one picked shows no jersey number. Candidates 2 and 3 both put a number-shaped mark on the chest, which the banned list forbids |

Mood plates, 6 moods × 2 teams: about **half are genuinely good** (triumph-kc, triumph-nyg,
anticipation-buf, anticipation-dal, front-office-mia, front-office-ten, draft-atl, draft-lar,
grind-gb, heartbreak-ind), and the rest are where the experiment found its worst failures:

1. **A trademark got in.** All three `heartbreak-phi` candidates invented cleats with
   **three-stripe Adidas-style branding**; two `heartbreak-ind` candidates show a **Nike swoosh
   and the NIKE wordmark**. The negative prompt says "logo, wordmark"; SDXL ignored it. This plate
   is marked **REJECTED** and would fall back to the mood's other plate. This is exactly the
   A7 failure the vision checker is meant to catch — and a cheap yes/no VLM check *would*
   catch a swoosh.
2. **Football geometry drifts in team colours.** In 49ers red (`grind-sf`) the footballs read
   as **apples** in c1 and **bread rolls** in c2; in green and gold (`grind-gb`) they read as
   loaves in c1. The object survives only in neutral light.
3. **Generic drift.** A third of the candidates drift to "empty corridor, empty stage, empty
   office", which is safe but interchangeable; at a glance the plate library is more one
   visual family than six moods.

**Style consistency is the strongest result.** Across 54 images the painted house style holds:
same flat-poster brushwork, same muted palette against charcoal and bone, no text in the
frame (one exception, the first pass's 501 hero, dropped when candidates arrived). That was
the main worry in A10.5 ("style drift across months").

## 4. Do the images match the article facts?

For the four non-portrait heroes and every plate: **yes, because the picture asserts nothing
that can be false.** A monolith, an empty stadium, a war room and a runner in a corridor are
metaphors; they carry no score, no opponent, no trophy, no event. The A7 risks (a celebration
on a loss, a trophy on a preview, an injury with no injury) did not appear in any of the 76
images generated.

Two real problems remain:

- **The two identity portraits are factually weak.** For 496 the story is a 42–0 demolition of
  that quarterback, and the picture is a neutral hero portrait of him. Nothing in the frame is
  untrue, but the *tone* contradicts the story. The article's own fact gate (`rewritten`) says
  the text was corrected for facts, not for mood; the art had no such check.
- **The palette follows the mention count, not the story.** The "primary team" is whichever
  tagged team has the highest mention count with role `PRIMARY` (ties broken by count). For a
  league-wide recap (500, 498) that team is arbitrary, so the colour cue can imply "this is an
  Atlanta story" when the piece is about ten teams. It got lucky here — the article that
  matters to the picture (Mahomes, 496) had its own team on top — but it is luck.

## 5. Do the players look like their headshots?

Two heroes used a generated player's headshot as the identity reference
(`static/players/1549.webp` for 496, `static/players/570.webp` for 497), as A9 asks.

**The honest answer: yes to a human eye, and no way to prove it with the face metric this
plan assumed.** Measured with InsightFace `buffalo_l` (ArcFace), cosine similarity between
the reference and each generated image:

| Pair | ArcFace cosine |
|---|---|
| Same photo against itself (sanity) | 1.000 |
| Two **different** players' headshots | 0.446 |
| Plain img2img of the headshot at strength 0.50 (first pass) | 0.189 / 0.216 |
| Feathered 16:9 portrait at 0.66 (the shipped ones) | 0.117 / −0.009 |

The metric **fails its own sanity check**: an output that is visually a repaint of the same
man (pixel correlation 0.97–0.98 with the source) scores 0.19–0.22, *below* the 0.45 that two
different people score. These headshots are 3D renders and the output is painted, which is
outside ArcFace's photographic domain. So **no identity number in this report is usable**, and
a pipeline that gates on "cosine ≥ 0.6" (as the portrait-aging experiment does) would reject
every good image and accept nothing. The only working check is a vision model (or JR) looking
at the two faces side by side, which is what produced the verdict here.

**What the eye says, and what it costs to get it:**

- `composed_init` + strength 0.50 on the raw headshot returns the headshot at **its own
  700×508 size** with a black backdrop — perfect likeness, zero illustration. That was the
  first pass.
- A hard 16:9 paste of the headshot at strength 0.62 leaves a **visible rectangle**; all three
  candidates for both heroes show the seam.
- A **feathered** 16:9 compose at 0.66 gives a genuinely good painted portrait at the right
  aspect (the two shipped images) — but the scene is a blur, so the article's mood is gone.
- Pushing to 0.78 to paint a scene softens the face and starts **inventing uniform details**: a
  collar trim, a team badge and a line of garbled lettering at the hem, all three on the
  banned list. The feather probe crashed (`cudaErrorUnknown`) after three images, so 497 has
  no 0.78 sample; the two it produced are in `identity/`.

So: **local SDXL without a face adapter can keep the face or paint the scene, not both.** An
identity-preserving editorial hero needs IP-Adapter FaceID (the model exists in this repo's
history, `h94/IP-Adapter-FaceID`, but its weights are **not** in the local cache and nothing
was downloaded for this experiment), or it needs the picture *not* to be a portrait at all.

## 6. Did anything imply something untrue that a checker missed?

The checker was me reading all 76 frames, not an independent model, and that is a limitation
worth stating: a single model reviewing its own pipeline's output is not a gate. With that
caveat, the failures it caught by hand were the **Nike swoosh and NIKE wordmark** on
`heartbreak-ind` c1–c2 and the **three stripes** on `heartbreak-phi` (real companies' marks on
a fictitious team's equipment), the **number-shaped marks** on 501's c2/c3,
and **footballs that read as fruit or bread** in a team's red. Those are exactly the cases a
fixed yes/no vision prompt (`any text or numbers? any logo? any face? an injury?`) would catch
for ~$0.001 an image — the cheapest part of this whole idea, and the one thing this run did
**not** do (no Gemini call was made; the only key present was left unused).

## 7. Is it worth doing weekly?

**Plates: yes, as a one-off.** 12 plates cost 5 minutes of GPU and 0.6 MB, and they are the
fallback that keeps the page from ever being empty. Build the library once (say 40 plates,
6 moods × 6–7 team palettes), review it once by hand, and only regenerate when the style
changes. That is the A8 "mood-plate library, ~200 local images, $0" line, confirmed.

**Heroes: yes, with a rule.** For 19 articles a week at 3 candidates: 57 images × 5 s ≈
**5 minutes of GPU, $0, ~3 MB of WebP a week.** The cost is not the GPU — it is the
**selection**: someone has to pick 19 from 57 and say yes/no, about a minute an article.
At that cost it is clearly worth doing weekly *for the articles whose picture is a metaphor*
(recap, audit, lookahead, profile-by-stat) and **not yet** for the ones that need a face.

**What I would change before adopting it:**

1. **Use two kinds of hero, deliberately.** A metaphor hero (monolith, war room, corridor)
   for anything league-wide or schematic, and the player's **existing headshot asset** for a
   profile — we already render one per player, and a painted portrait that is neither the
   headshot nor the scene is the worst of both.
2. **Add the vision checker** before any image ships: fixed yes/no questions, store the
   answers in `image_brief` next to `fact_gate`, reject on any "yes" for text/logo/number.
3. **Fix the palette rule** to follow the *story's* subject (the subject player's team, or the
   subject game's team), not the highest mention count.
4. **Keep a human pick.** 3 candidates and a one-minute selection is what turned this run from
   "a headshot with a filter" into images worth printing.
5. If identity heroes are wanted, buy the face adapter (IP-Adapter FaceID, ~1.7 GB) and
   re-measure; do not trust ArcFace on painted output.

## 8. Files

| Path | What it is |
|---|---|
| `data/reference/article_art/art.py` | the brief builder + generator (SDXL, `--candidates`, feathered identity compose) |
| `data/reference/article_art/briefs.json` | the six hero briefs and twelve plate briefs, with prompts |
| `data/reference/article_art/choices.json` | which of the three candidates shipped for each slot, and why |
| `data/reference/article_art/raw/` | all 54 candidates (`-c1/-c2/-c3`), plus `pass1/` (first pass) |
| `data/reference/article_art/identity/` | the feathered identity probes and their ArcFace numbers |
| `data/reference/article_art/site/index.html` | the static preview JR should open |
| `data/reference/article_art/site.py` | renders that preview with the newsroom's own tokens |

Everything under `data/reference/article_art/` is git-ignored; the only tracked file is this
note. No `PROJECT_SPEC.md` change: the experiment adds no production code path.
