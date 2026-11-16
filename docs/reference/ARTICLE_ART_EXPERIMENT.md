# Article-illustration experiment (2026-11-13)

The A9 experiment from [ART_AND_AUDIO_FEASIBILITY.md](ART_AND_AUDIO_FEASIBILITY.md#a9-cheapest-decisive-experiment-about-1-and-one-hour-no-madden),
run locally instead of on Flux 2 (Fal) because **no Fal or Replicate key exists** in this
environment — only `GEMINI_API_KEY`, which no image generation here used (the one paid call is
the ~$0.02 `gemini-3.8-flash` vision check recorded in §6). Six hero images and
twelve mood plates for the **week-3 slotted articles of 2026**, generated on JR's RTX 5070 Ti.

**Look at them here:** `data/reference/article_art/site/index.html` (open in a browser).
**Update 2026-11-14:** §9 reruns the same briefs on **FLUX.2-klein-4B** — that is the engine
to use, and everything in §7's verdict below should be read through §9. Its page is
`data/reference/article_art/site/exp2.html`.
Source candidates: `data/reference/article_art/raw/`. Git-ignored; nothing in `Mu_Network/src`
changed.

---

## 1. What ran, and what it cost

| | |
|---|---|
| Model | `stabilityai/stable-diffusion-xl-base-1.0`, fp16, from the local HF cache (offline) |
| Sampler | DPM-Solver++ (Karras), 34 steps, CFG 7.0, 1024×576 |
| Money | **$0 for image generation.** No API call of any kind for the images; the only spend in the experiment is the `gemini-3.8-flash` vision check in §6 (**~$0.02**). ~10 minutes of a 350 W card ≈ **$0.01 of electricity** |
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

This section first said no checker ran. **That was wrong, and the correction matters:** an
independent check did run, on the same 18 picks, by the session that generated them
(`exp-article-art`, board M-1476) — a `gemini-3.8-flash` vision pass at **~$0.02** for the
set. It flagged **5 of 18** images: one jersey number, two trademarks (the Nike swoosh), one
"wrong ball", one "broken perspective", and scored the set **mood 3.1/5, composition 3.2/5**.
Its ArcFace numbers on the identity picks (0.159 and 0.092) independently land where this
session's did, which is further evidence that the face metric is the wrong tool here.

So two different readers, one of them a separate model, agree on the specific failures I found
by hand — the **NIKE swoosh and wordmark** on `heartbreak-ind` c1–c2, the **three stripes** on
`heartbreak-phi`, and the **number-shaped marks** on 501's c2/c3 — and the vision pass adds two
I had not named: a ball that reads as the wrong object and a broken perspective. Neither
reader flagged anything as implying a false *event*: no celebration on a loss, no trophy on a
preview, no injury, no readable score.

That is the useful result: a fixed yes/no vision prompt at ~$0.001 an image
(`any text or numbers? any logo? any face? an injury? does the mood match win or loss?`) would
have caught **every** concrete failure in this set for about two cents a week, and it is the
cheapest part of the whole idea. The failure mode to design against is not a checker that
misses a false event; it is a pipeline that ships a trademark because nobody ran the checker.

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
| `data/reference/article_art/site/exp2.html` | §9's FLUX.2-klein-4B preview page |
| `data/reference/article_art/exp2/flux_art.py`, `exp2/flux_edit.py` | §9's generators: text-to-image and edit passes on `FLUX.2-klein-4B` |
| `data/reference/article_art/exp2/site2.py` | renders `site/exp2.html` |
| `data/reference/article_art/exp2/run-*.out`, `exp2/log-*.json`, `exp2/flux_smoke.out` | §9's run logs and per-image timings/VRAM records |
| `data/reference/article_art/site.py` | renders that preview with the newsroom's own tokens |

Everything under `data/reference/article_art/` is git-ignored; the only tracked file is this
note. No `PROJECT_SPEC.md` change: the experiment adds no production code path.

---

## 9. Follow-up, 2026-11-14: the same briefs on FLUX.2-klein-4B

The first pass used SDXL at 1024×576. Three of its weaknesses were engine choices, not art
choices, so this pass reruns **the same six hero briefs and the same twelve plates, same seeds**
on `black-forest-labs/FLUX.2-klein-4B` — already in the HF cache (23 GB), with
`Flux2KleinPipeline` in the installed diffusers 0.42.1. **$0, no download, no cloud call.**

| | exp 1 (SDXL 1.0) | exp 2 (FLUX.2-klein 4B) |
|---|---|---|
| Resolution | 1024×576 (off SDXL's native bucket) | **1344×768** (1.75:1) |
| Prompt | CLIP, **truncated at 77 tokens** — the style block lost its tail | Qwen3 encoder, **512 tokens**, whole brief lands |
| Steps / guidance | 34 / CFG 7.0 (needed a negative prompt) | **4 / 1.0**, distilled (negative prompt is inert) |
| Loading | fp16, 8.84 GiB peak | 8-bit transformer (bitsandbytes), **3.2 GiB peak** in torch's allocator |
| Time | 5.0 s an image | **20–27 s** an image (edits 30 s) |
| Generated | 76 images over the session | **38 images in ~16 min of generation** (~20 with model loads) |
| WebP | 50 KB mean | **142 KB** mean at the larger size |

*(VRAM note for anyone reusing the card: `nvidia-smi` in this WSL setup reports a flat
8.7 GiB whether the card is idle or loaded and does not track our allocations; `torch`'s
`mem_get_info` and allocator peak are the numbers to trust.)*

### What improved

- **Objects are now the objects.** The `grind` cart holds footballs with laces — the exact
  picture that came out as apples and bread rolls on SDXL. Same brief, same palette, same seed
  family.
- **Trademarks are gone.** `heartbreak-phi`, the plate that shipped three-stripe Adidas
  branding in exp 1, now renders a pair of **plain unbranded boots**; `heartbreak-ind` swapped
  its Nike swooshes for a plain shoe. Not one of the twelve plates carries a logo or a word.
- **The paint holds.** These read as painted editorial illustration, not "AI image": visible
  gouache and canvas, honest shadows, and the muted palette actually follows the team colours.
  The borrowed-time obelisk is the picture the brief asked for, fractures and all.
- **Composition follows the brief.** Empty stadium bowl under a bruised sky for the lookahead;
  war room with pinned index cards; tunnel run for the Taylor piece. Exp 1 needed three
  candidates to find one that agreed with its brief; here all six do.

### The new failure, and the fix

Distilled klein runs at guidance 1.0, so **there is no negative prompt** — "no jersey numbers,
no logos" in the positive prompt is a request the model honours or ignores, and on any player
in uniform it usually ignores it. Exp 2's raw output carried **jersey numbers** (12, 17, 7), a
**sleeve surname**, an NFL shield at the collar and a swoosh on a shoulder. The disused
SDXL negative prompt would have suppressed some of that; klein cannot use one.

The fix is klein's **editing mode**, and it works: take the frame that passed everything else
and repaint the offence (`image=[frame]`, four steps, 30 s). "Repaint the jersey plain: remove
the number on the chest, the crest at the collar and the shoulder logo" removed all of it from
`identity-496`, `identity-497` and `hero-501` while keeping the face, the pose, the light and
the brushwork. `hero-501`'s jumbotron lettering also went. So banned content on klein is a
**post-pass, not a prompt**: generate → vision/OCR check → edit the offending region → re-check.

One caveat found in the same run: an edit is only safe when the subject is already right. Run
on a *generic* helmeted portrait, the same instruction removed the helmet and re-imagined the
face; run on the reference-driven portrait, it kept the likeness. Edit after identity is
established, not instead of it.

### Identity heroes: the route that works

**Multi-reference is the answer.** Klein takes the headshot as a reference image
(`image=[headshot]`) and paints a new 1344×768 scene around the face — "the same face and hair
as the reference photograph", tunnel behind, wide space right. 24 s, then the 30 s edit pass to
strip the crest. Both identity heroes now keep a recognisable likeness **and** show a scene;
that is precisely the trade exp 1 measured as impossible (keep the face *or* paint the scene).

Do not read a cosine for it. §5's finding stands — ArcFace scores painted output below its
own different-person baseline — so the verdict here is the same one a reader gives: these two
are the players in their own tunnel.

### New defect, before a plate library is built

The twelve plates contain **six compositions**. A mood's two teams differ only in the palette,
so the model converges: `heartbreak-ind` and `heartbreak-phi` are the same shoe on the same
bench in different colour, and `front-office-mia`/`-ten` differ only in grading. The library
needs a per-team **composition** variant list, not a per-team palette swap.

### Revised verdict

**Adopt klein, with the edit pass and a two-reader gate.** For 19 articles a week at 3
candidates: 57 × 25 s ≈ **24 minutes of GPU**, $0, ~8 MB of WebP — plus one 30 s edit per image
that carries a person or a uniform. The cost is still the selection, not the silicon. The
sequence that produced the pictures in `site/exp2.html` is:

1. brief from structured facts (as exp 1 — no prose, no invention);
2. klein, 1344×768, 3 candidates, long prompt;
3. pick by eye, then a vision/OCR check for text, numbers and marks;
4. edit pass on anything flagged;
5. ship, with the mood plate as the fallback.

The two things exp 1 got wrong that klein fixes are worth naming, because they were not taste
calls: **the prompt was being cut in half**, and **the picture was being made at the wrong
size**.
