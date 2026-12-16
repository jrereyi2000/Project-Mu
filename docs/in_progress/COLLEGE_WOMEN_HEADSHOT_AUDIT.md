# College women headshot audit — rounds 1-4

Working record for the iterative headshot generation and ranking test. The
prompts come from `python3 -m tools.likeness prompt` (`--slug baddie…`,
`--persona woman --age 20`), are rendered with the offline Codex runner
(`tools/headshot_batch_codex.py`, `gpt-image-2.5-sunburst` through Codex's
built-in `image_gen`), and are sorted with the local picker
(`tools/headshot_bucket_ui.py`). Images and prompts live in the git-ignored
`data/headshots/college_women/` folder; the per-round audit tables are in
`data/headshots/college_women/audit.md` and `audit_round2.md`.

## Bucket ladder

`wife_material` > `very tuff` > `tuff` > `smoove` > `mids`, scored 5 / 4 / 3 /
2 / 1. Round 1 files are `baddie_NN.png`, round 2 `baddie2_NN.png`, round 3
`baddie3_NN.png`, round 4 `baddie4_NN.png`.
- Round 1 prefixed its very-tuff files with `very ` (e.g. `very baddie_04.png`).

## Rounds at a glance

| round | prefix | prompts | mean score | wife | v.tuff | tuff | smoove | mids |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | `baddie` | 50 | 2.20 | 2 | 8 | 8 | 12 | 20 |
| 2 | `baddie2` | 50 | **2.92** | 11 | 8 | 10 | 8 | 13 |
| 3 | `baddie3` | 50 | **3.36** | 15 | 10 | 8 | 12 | 5 |
| 4 | `baddie4` | 100 | **1.83** | 10 | 5 | 9 | 10 | 66 |
| combined 1+2 | | 100 | 2.56 | 13 | 16 | 18 | 20 | 33 |
| combined all 4 | | 250 | 2.43 | 38 | 31 | 35 | 42 | 104 |

Round 2's mean jumped +0.72 over round 1. Decomposing with the combined
per-race means: about **+0.34** is race composition (round 2 moved weight from
East Asian into Black and mixed: 16/12/5/17 vs 16/18/11/5), about **+0.38** is
within-race movement and the feature reweighting (white-american 1.83 -> 2.75,
black-american 2.88 -> 3.38, east-asian 1.73 -> 1.40 on n=5), which is mostly
signal plus small-sample noise.

## Round 3-4 results — the flat-race rounds

Round 3 (flat 25/25/25/25 among black/white/east-asian/mixed) scored **3.36**
— the highest round, with every one of the big four races strong: black 3.10
(n10), white 3.58 (n12), east-asian 3.33 (n12), mixed 3.38 (n16). Round 4
(flat 9 singles + mixed, all other weights frozen from round 2) scored **1.83**
— the lowest round, 66 of 100 mids.

Round 3 is a batch-level outlier rather than a race signal: east-asian scored
1.73 (r1), 1.40 (r2), **3.33** (r3), 1.46 (r4); white 1.83, 2.75, **3.58**,
2.44. Black (2.88, 3.38, 3.10, 3.14) and mixed (n/a, 3.06, 3.38, 2.75) are
stable. We found no prompt or feature-draw difference that explains round 3's
uniform lift; treat it as a lenient/quality-luck batch and don't mix its
absolute level into race comparisons (round-adjusted numbers below).

### Round 4 by race (flat race pool, feature weights frozen)

| race category | n | mean | SE | top-2 share | buckets (w / v.t / t / s / m) |
|---|---:|---:|---:|---:|---|
| black-american | 7 | **3.14** | 0.59 | 43% | 2 / 1 / 1 / 2 / 1 |
| latino | 6 | 3.00 | 0.68 | 33% | 2 / 0 / 1 / 2 / 1 |
| mixed (8 pairings) | 8 | 2.75 | 0.56 | 38% | 1 / 2 / 2 / 0 / 3 |
| white-american | 9 | 2.44 | 0.53 | 33% | 1 / 2 / 1 / 1 / 4 |
| southeast-asian | 8 | 2.12 | 0.64 | 25% | 2 / 0 / 0 / 1 / 5 |
| native-american | 11 | 2.00 | 0.40 | 9% | 1 / 0 / 3 / 1 / 6 |
| east-asian | 13 | 1.46 | 0.33 | 8% | 1 / 0 / 1 / 0 / 11 |
| middle-eastern | 12 | 1.25 | 0.13 | 0% | 0 / 0 / 0 / 3 / 9 |
| south-asian | 15 | **1.00** | 0.00 | 0% | 0 / 0 / 0 / 0 / 15 |
| pacific-islander | 11 | **1.00** | 0.00 | 0% | 0 / 0 / 0 / 0 / 11 |

The 31 round-4 images from the retry pass (usage-limit resume) scored 1.77
versus 1.86 for the original 69 — no generation-timing bias.

This flat round validates the initial race weighting directionally: the
races it down-weighted are the ones that collapsed (south-asian and
pacific-islander 100% mids; middle-eastern 9/12 mids; east-asian 11/13 mids),
while black, mixed and white sat on top. Two caveats: latino is only n=6 in
this round (3.00) so it may deserve more weight than its initial `:2`; and
southeast-asian / native-american are thin (n=8/11). Round 4's feature draws
also inverted several earlier feature signals inside the round (lean > average,
heavy > straight brows, siren eyes), so read single-round feature rows with
suspicion.

### All 250 by race category

| race category | n | mean | SE | top-2 share | by round (mean, n) |
|---|---:|---:|---:|---:|---|
| black-american | 49 | **3.12** | 0.21 | 45% | r1 2.88 (16), r2 3.38 (16), r3 3.10 (10), r4 3.14 (7) |
| mixed (all pairings) | 41 | **3.12** | 0.23 | 44% | r2 3.06 (17), r3 3.38 (16), r4 2.75 (8) |
| latino | 7 | 3.00 | 0.58 | 29% | r1 3.00 (1), r4 3.00 (6) |
| white-american | 51 | 2.57 | 0.20 | 31% | r1 1.83 (18), r2 2.75 (12), r3 3.58 (12), r4 2.44 (9) |
| southeast-asian | 8 | 2.12 | 0.64 | 25% | r4 2.12 (8) |
| east-asian | 41 | 2.07 | 0.22 | 17% | r1 1.73 (11), r2 1.40 (5), r3 3.33 (12), r4 1.46 (13) |
| native-american | 11 | 2.00 | 0.40 | 9% | r4 2.00 (11) |
| middle-eastern | 14 | 1.57 | 0.25 | 7% | r1 3.50 (2), r4 1.25 (12) |
| pacific-islander | 11 | **1.00** | 0.00 | 0% | r4 1.00 (11) |
| south-asian | 17 | **1.00** | 0.00 | 0% | r1 1.00 (2), r4 1.00 (15) |

Mixed pairings with n>=2 (all rounds): black+white 3.31 (16), black+east-asian
3.67 (6), white+east-asian 3.00 (13); the six other round-4 pairings are n=1.

An OLS on the 182 big-four-plus-mixed prompts controlling for round and the
main features (tone, build, mouth, brows, nose, jaw, eye shape, cheekbones,
length) still puts race strongly in the picture: east-asian -1.01 and white
-0.59 relative to black, mixed -0.28; round 3 is +0.71 vs round 1 and round 4
-0.40. So the race ordering is not just feature-draw or round-composition
noise, though the small-group numbers remain uncertain.

## Sampling bugs found in round 1 (all fixed)

- **Mixed-race blends never drawn (0/50).** `black-american,white-american:15`
  in `--race` parsed `:15` as the last key's weight inside the blend (1:15
  white) with pool weight 1; the three blends carried ~3% of the pool. Fixed
  (`82f4d2da`): a trailing `:N` on a weightless blend weights the whole blend;
  `@N` still works.
- **`a button nose` never drawn (0/50).** A custom value beside table values
  with no explicit weights was dropped. Fixed (`82f4d2da`): unknown values
  compete at the subset's mean table weight.
- **`--pin skin="clear, even skin"` / `--pin mark=freckles` never reached the
  prompt.** `subject()` omitted skin texture and mark (they were block-only).
  Fixed (`82f4d2da`); the prompt now speaks both. A later double-comma in the
  combined sentence was fixed in `e184bc1f`.
- **`--only brows=straight|thick|heavy|light` lost the noun** ("straight, doe
  brown eyes"); use `straight brows` etc. Fixed in round 2's command.
- **`--only cheekbones=` bypassed the body-fat `CHEEK_BANDS` phrasing** when
  the 5 old phrases were supplied (uniform 12/11/10/9/8). Kept under explicit
  weights in rounds 2+.
- **No-op pools:** listing every value of tone/undertone/texture/hair_color/
  face_shape/eye_color constrains nothing.
- **`--attr 10`** gave all 50 the same `unbelievably model-like beautiful
  woman` + `near-perfect facial symmetry`.
- **`--only hair_style=...` with weights** was flattened to uniform whenever
  the pool intersected the drawn texture/length cell (`b4151797`); fixed.
- **Dye could override a `hair_color` pool** (copper red 1); fixed so dye stays
  in the pool when one is given.
- **Batch runner wait:** fixed-wave scheduling let one retrying straggler idle
  the other workers; now a flat worker pool with `--pause 0` (`1515a8c4`).

## Round 2 command — verified weights

Round 2 kept all explicit feature pools and reweighted race to
`black-american:32|white-american:20|east-asian:8|latino:2|south-asian:1|middle-eastern:2|black-american,white-american:18|white-american,east-asian:10|black-american,east-asian:7`.
A 2,000-draw simulation of the same pools matched the requested proportions
(e.g. tone 20/6/24/28/22, build 40/35/13/8/4, texture 30/22/24/24, length
40/40/20). The 50-draw sample's deviations (medium-deep brown 5 vs ~14,
athletic 25 vs ~17.5, short 13 vs ~20) are sampling noise. Round 2 naturally
drew 16 Black American, 12 white, 5 East Asian, 17 mixed (9 Black+white,
6 white+East Asian, 2 Black+East Asian).

## Feature findings (rounds 1-2, 100; wife=5 … mids=1)

| feature | prefers | disfavours |
|---|---|---|
| build | **average 3.14** (n28) | athletic 2.35 (n49), lean 2.25, very-thin 2.33 |
| mouth | **full lips 3.27**, small 2.93 | thin 1.57, wide 2.00 |
| brows | **straight 3.24**, heavy 2.74 | light 1.97 |
| nose | button 3.75 (n4), **narrow 3.15** | slightly broad 2.00, straight 2.42 |
| jaw | soft rounded 2.81 | tapered 2.14 |
| cheekbones | prominent 2.86, sculpted 2.84 | flat 1.93, soft 2.27 |
| tone | light 2.72, light-olive 2.62 | medium-deep 2.40 (weak) |
| undertone | warm 2.85, neutral 2.81 | cool 2.06, golden 2.10 |
| eye colour | green 4.00 (n8), grey 3.67 (n3), hazel 2.85 | dark brown 2.19, brown 2.20 |
| hair length | medium 2.83 | short 2.48, long 2.43 |
| texture | curly 2.93, coily 2.83 | straight 2.12 |
| race | BW mixed 3.33 (n9), **black-american 3.12** (n32) | white 2.20 (n30), east-asian 1.62 (n16) |
| hair colour | black 2.57 (23) | browns/blonds small |

Signals that looked big in round 1 and did **not** survive round 2 (small
samples): curly texture (4.25 -> 2.40), warm undertone (top -> mid), siren eyes
(top -> middle), long hair (bottom -> top), sculpted cheekbones (top -> middle).
Trust the combined table and treat round-only swings as noise.

### Within-race signals (rounds 1-2, cells 2-8, directional)

- **black-american (n=32, avg 3.12)** — tone light 4.6 (5) / medium tan 3.4 (5)
  > medium-deep 2.8 > deep 2.5; warm 3.7 (15) > neutral 3.0 > cool/olive 2.2-
  2.4; average/athletic good, lean 2.6; jaw ordinary 4.1 (11) best, tapered
  2.2 (8) worst; nose narrow 4.7 (3), upturned 3.6 (5) > straight 2.8, broad
  2.7; mouth small 3.8 / full 3.6 > wide 2.3, thin 2.0; brows thick 3.5 /
  straight 3.3 > heavy/light 2.9; eyes **blue 4.2, hazel 4.2, green 4.0** vs
  dark brown 2.6, brown 2.0; length medium 3.4 > long 3.1 > short 2.9;
  texture straight 4.5 (2) / curly 3.8 (8) > wavy 2.8 / coily 2.8 (16).
- **white-american (n=30, avg 2.20, 12 mids)** — tone medium tan 2.5 (6) > deep
  2.2 / light 2.2 (18); olive 3.2 (4) > neutral 2.5 > warm 2.2 > golden 1.6;
  build very-thin 2.8 (4) / average 2.5 (6) > athletic 1.9 (17); jaw soft
  rounded 3.2 (6) > wide 2.1 > ordinary 1.9; nose narrow 2.9 (9) > straight
  2.1 > upturned 2.0 > broad 1.4; mouth full 2.8 / small 2.7 > even 1.8 >
  wide 1.5; brows heavy 3.0 / straight 2.7 > thick 2.6 > **light 1.4 (12)**;
  eye shape round/doe/almond > siren 1.8 (12); colour brown 3.3 / blue 3.0 /
  grey 3.0 > **dark brown 1.7 (15)**; texture wavy 2.7 (12) > straight 1.9 >
  curly 1.5; length short 2.5 > medium 2.3 > long 2.0; cheekbones sculpted
  2.6 / prominent 2.5 > high 1.9 > flat 1.5.
- **east-asian (n=16, avg 1.62, 10 mids)** — upward: tone light 2.0 (4) >
  medium tan 1.7 (9) > light-olive 1.0; warm 2.1 (7) > cool 1.2 > neutral 1.0;
  soft rounded jaw 2.4 (5) > ordinary 1.4 > tapered 1.0; full lips 3.0 (2) >
  even 1.6 > wide 1.0; straight nose 2.1 (7) > upturned 1.3 > broad 1.2;
  wavy 2.0 (4) > straight 1.5 (12); flat 2.0 (3) > sculpted 1.8 > prominent
  1.5 > soft 1.2; straight brows 2.0 (2) > thick 1.9 > light 1.0.
- **mixed (n=17, avg 3.06; 6 tuff, 3 wife, 3 v.tuff, 3 mids, 2 smoove)** — tone
  medium tan 4.5 (2) > light 3.0 (4) > deep 2.6 (7); golden 4.5 (2), neutral
  3.6 (5) > warm 2.7 (6); average 3.7 (7) > athletic 2.5 (8); jaw ordinary 3.2
  (8) > tapered 3.0 > soft 2.8; nose upturned 3.5 (6), button 3.3 (3) >
  straight 2.3 (7); mouth even 3.8 (5) / full 3.4 (5) > wide 2.2; brows
  straight 4.2 (4) > heavy 2.9; eye shape almond 4.0 (3) > siren 3.2 (6) >
  doe 2.7 > round 2.3; eye colour green 5.0 (3) > dark brown 2.8 (6);
  cheekbones sculpted 3.8 (6) > high 3.0 > prominent 2.6 > soft 2.0; length
  medium 4.0 (4) > long 3.1 > short 2.3; texture coily 3.6 (5) / straight 3.2
  / wavy 3.2 > curly 1.7 (3).

Caveats: race is confounded with hair colour (still race-driven) and, in
round 1, with tone/texture; cells are 2-8; round 1 and round 2 had different
feature weights and prompt wording (skin/freckles added, brows fixed), so
within-race merges carry a little across-round confound.

## All-250 feature findings (rounds 1-4)

| feature | prefers | disfavours |
|---|---|---|
| build | **lean 2.62** (n39), **average 2.56** (n88) | athletic 2.30 (97), very-thin 2.22 (18), slim 2.12 (8) |
| mouth | **full lips 2.73** (74), small 2.57 (54) | thin 2.07 (14), wide 2.08 (39), even 2.26 (69) |
| brows | **straight 2.63** (60), heavy 2.50 (66), thick 2.42 (76) | **light 2.08** (48) |
| nose | **narrow 2.89** (47), upturned 2.68 (53) | slightly broad 2.03 (31), button 2.19 (16), straight 2.24 (103) |
| jaw | **ordinary 2.67** (102) | wide 2.08 (49), tapered 2.34 (29), soft rounded 2.36 (70) |
| cheekbones | prominent 2.55 (47), high 2.55 (40), sculpted 2.48 (92) | **flat 1.90** (31) |
| tone | medium tan 2.68 (69), light-olive 2.64 (14), light 2.37 (63) | medium-deep 2.27 (51), deep brown 2.26 (53) |
| undertone | neutral 2.58 (53), warm 2.56 (97) | olive 2.18 (34), golden 2.19 (32), cool 2.29 (34) |
| eye colour | **green 3.24** (17), hazel 2.83 (29), grey 2.64 (11) | dark brown 2.21 (94), brown 2.27 (55) |
| hair colour | dirty blond 3.11 (9), blond 3.00 (7), light brown 2.77 (13) | **auburn 1.92** (13), dark brown 2.33 (73), medium brown 2.36 (22) |
| hair length | **medium 2.63** (92) | short 2.24 (87), long 2.39 (71) |
| texture | **curly 2.84** (56), wavy 2.68 (65) | straight 2.06 (70), coily 2.20 (59) |
| race | black & mixed 3.12, latino 3.00 (n7) | ME 1.57, PI 1.00, SA 1.00 |

Hair style (n>=5, all rounds): top are **a curly lob 3.86** (7), **wavy bangs
with the rest pulled back 3.67** (6), **ringlets framing the face 3.67** (6),
a half-up half-down style 3.20 (5), a wavy lob 3.08 (13), a middle part with
face-framing layers 3.00 (7), half-up with wavy top 2.93 (15); bottom are
**ear-length hair tucked behind the ears 1.20** (10), **a curly undercut with
a longer top 1.20** (5), a short pixie cut 1.29 (7), a tousled pixie 1.40 (5),
a sleek bob with a middle part 1.40 (5), a high ponytail 1.60 (5).

Round-adjusted effects (score minus round mean) agree on the main lines: lean
+0.36 / average +0.06 vs slim -0.46 / very-thin -0.21; narrow nose +0.56 vs
broad -0.34; full lips +0.31 vs thin -0.54; curly +0.41 vs coily -0.27 and
straight -0.24; straight brows +0.14 vs light -0.31; green eyes +0.66 vs dark
brown -0.19; medium length +0.18 vs long -0.12 / short -0.09. Leaning vs the
rounds-1-2 table, "average build" is now matched by "lean" (the r4 draw
favoured lean), and "straight brows" is now above "heavy" by a small margin.

### Within-race signals (all 250; big three only, cells 3-25)

- **black-american (n=49, avg 3.12)** — tone light 3.5 (10), light-olive 3.5
  (4), medium tan 3.3 (9) > medium-deep 3.2 (12) > deep 2.6 (14); build
  very-thin 3.7 (3) / average 3.2 (18) / athletic 3.1 (19) > lean 2.6 (8);
  mouth full 3.5 (15), small 3.4 (10) > even 2.9 (14), wide 2.7 (7), thin 2.0
  (3); brows straight 3.5 (12), thick 3.5 (13) > heavy 2.8 (13), light 2.6
  (11); nose narrow 4.0 (8), upturned 3.3 (7) > broad 2.9 (8), straight 2.8
  (25); jaw ordinary 3.7 (18), wide 3.4 (10) > soft 2.5 (12), tapered 2.4
  (9); eye shape hooded 4.2 (4), siren 3.4 (19) > doe/almond 3.0, round 1.5
  (4); colour hazel 4.0 (9), blue 3.8 (5), green 3.6 (5) > dark brown 2.9
  (16), brown 2.0 (10); cheekbones prominent 3.7 (11) > sculpted/high 3.2 >
  soft 2.9 > flat 2.1 (7); texture curly 3.5 (17), straight 3.3 (6) > wavy/
  coily 2.8; length long 3.3 (15), medium 3.2 (18) > short 2.9 (16); hair
  black 3.3 (33) > dark brown 2.8 (11).
- **white-american (n=51, avg 2.57)** — tone deep 2.8 (9), medium tan 2.7 (12)
  > light 2.4 (20) > medium-deep 2.1 (8); build **lean 3.9** (8), average 2.8
  (13), very-thin 2.7 (6) > athletic 1.9 (23); mouth full 3.1 (15), small 2.9
  (13), thin 2.8 (5) > even 2.1 (10), wide 1.5 (8); brows heavy 3.2 (10),
  straight 3.1 (9) > thick 2.3 (13), light 2.2 (19); nose narrow 3.2 (13) >
  upturned 2.6 (13), straight 2.4 (19) > broad 1.4 (5); jaw soft 3.1 (10) >
  ordinary/wide 2.4; eye shape almond 2.8, round 2.8, doe 2.7, siren 2.5 >
  hooded 1.7 (3); colour blue 3.6 (7), hazel 3.0 (6) > brown 2.6 (11), dark
  brown 2.1 (20); cheekbones prominent 2.9 (11), sculpted 2.8 (17) > high 2.4
  (12), soft 2.3 (6), flat 1.6 (5); texture curly 3.2 (9), wavy 2.9 (18) >
  coily 2.2 (5), straight 2.0 (19); length short 2.7 (15), medium 2.7 (19) >
  long 2.3 (17); hair dirty blond 3.2 (6), dark brown 3.0 (9), black 2.8 (6),
  blond 2.7 (6), light brown 2.6 (7) > auburn 2.2 (6), medium brown 2.1 (7).
- **east-asian (n=41, avg 2.07; r3 is 12 of these)** — tone deep 2.7 (6),
  medium tan 2.3 (18) > medium-deep 1.8 (5), light 1.7 (9), light-olive 1.0
  (3); build average 2.7 (12) > athletic 2.0 (17) > lean 1.6 (5), very-thin
  1.4 (5); mouth full 3.0 (8), small 2.1 (8) > even 1.7 (19); brows straight
  2.7 (6), heavy 2.3 (10), thick 2.2 (18) > light 1.0 (7); nose upturned 2.6
  (8) > straight 2.0 (21) > broad 1.6 (9); jaw soft 2.5 (10) > tapered 2.0
  (6), ordinary 2.0 (20), wide 1.6 (5); eye shape almond/doe/siren 2.2-2.3 >
  hooded 1.4 (7); colour dark brown 2.5 (15), brown 2.4 (7) > hazel 1.7 (7),
  blue 1.6 (9); cheekbones prominent 2.5 (6), flat 2.3 (7), soft 2.0 (9),
  sculpted 1.9 (17); texture wavy 2.6 (12) > curly 2.3 (3), coily 2.0 (5),
  straight 1.8 (21); length medium 2.4 (13) > long 2.0 (14), short 1.9 (14);
  hair dark brown 2.2 (17), black 2.0 (23).

The six small groups (latino 7, SEA 8, native 11, PI 11, ME 14, SA 17) are
too small for feature cells; their bucket placement is the signal (PI and SA
all mids; ME 9 mids; latino 2 wife / 2 tuff on n=7).

## Race tally and the plan to derive race weights

Counts across the 250 generated prompts (rounds 1-4; round 4 completed
100/100 on 2026-12-15 after two resume passes: 30 jobs blocked by the Codex
usage limit at 12:0x were re-run at 13:32, and the three moderation-blocked
prompts (41, 63, 72) succeeded on fresh-seed retries). Round 3 used
25/25/25/25 flat weights; round 4 used the flat 9-singles-plus-mixed pool
below.

| race / blend | r1 | r2 | r3 | r4 | total |
|---|---:|---:|---:|---:|---:|
| black-american | 16 | 16 | 10 | 7 | 49 |
| white-american | 18 | 12 | 12 | 9 | 51 |
| east-asian | 11 | 5 | 12 | 13 | 41 |
| south-asian | 2 | 0 | 0 | 15 | 17 |
| middle-eastern | 2 | 0 | 0 | 12 | 14 |
| pacific-islander | 0 | 0 | 0 | 11 | 11 |
| native-american | 0 | 0 | 0 | 11 | 11 |
| southeast-asian | 0 | 0 | 0 | 8 | 8 |
| latino | 1 | 0 | 0 | 6 | 7 |
| any mixed (all pairings) | 0 | 17 | 16 | 8 | 41 |
| - black + white | 0 | 9 | 7 | 0 | 16 |
| - white + east-asian | 0 | 6 | 7 | 0 | 13 |
| - black + east-asian | 0 | 2 | 2 | 2 | 6 |
| - other pairings | 0 | 0 | 0 | 6 | 6 |

Round 4's race output landed on target (9 singles x 10% + mixed 10% across 36
pairings): 92 singles + 8 mixed drawn. The large three have 41-51 samples each;
the lagging six (south-asian 17, middle-eastern 14, pacific-islander 11,
native-american 11, southeast-asian 8, latino 7) still need the next
targeted 50-batches to reach ~25 each.

## Status and derived race weights

Round 4 finished on target (**100/100, 92 singles + 8 mixed**): the flat
round did its job — it showed the initial race weighting was directionally
right. In particular, the race categories the initial weights starved
(south-asian, pacific-islander, middle-eastern, east-asian) are the ones
that stacked up in `mids`, while black and mixed stayed at 3.12 in every
round.

Where that leaves the derived race weighting (all-250 means, with the
round-4 flat round as the clean stimulus check):

- **Top tier (~3.0-3.1)**: black-american (n49, SE 0.21), mixed (n41, SE
  0.23), latino (n7, SE 0.58). Mixed splits well across pairings > n=2:
  black+white 3.31, black+east-asian 3.67, white+east-asian 3.00.
- **Middle (~2.0-2.6)**: white-american (n51, 2.57), southeast-asian (n8,
  2.12), east-asian (n41, 2.07 — but 3.33 in r3 vs 1.4-1.7 in the other three
  rounds), native-american (n11, 2.00).
- **Low (~1.0-1.6)**: middle-eastern (n14, 1.57; r4 1.25), south-asian (n17,
  1.00, all mids), pacific-islander (n11, 1.00, all mids).

Suggested next step, if we want tighter numbers before locking weights: two
more targeted 50-batches toward the lagging six (south-asian +8, middle-
eastern +11, pacific-islander +14, native-american +14, southeast-asian +17,
latino +18 to reach ~25 each = 82 prompts). If JR would rather stop paying
for breadth, the current 250 is already enough to recommend a practical race
pool for future rounds: keep **black-american and mixed heavy, white-american
moderate, latino modest (small n), and keep east-asian / middle-eastern /
south-asian / pacific-islander / native-american / southeast-asian at a low
"keep an eye on them" weight** rather than zero (to catch any inverse drift).
Latino and the small new groups are the only places where a few more samples
would still change the answer.

Plan (historical, for reference):


1. **Target n ~25 per race category** (SD ~1.3 -> SE ~0.26; a ~0.5 gap in race
   mean is ~2 SE). Existing 150 count toward the target.
2. **Next batch = 100 prompts with no race restriction**: all **9 single-race
   keys** weighted equally, plus a **mixed aggregate** equal to one single race
   split evenly over all 36 two-race pairings (so each single race is 10% and
   mixed is 10% overall). Feature weights stay identical to rounds 2-3 (average
   build, full lips, straight brows, narrow/button nose, explicit tone/texture/
   length weights, skin + freckles pins, `--attr 10`) and the slug is fresh
   (`baddie4`) so the seeds are new. Command:

   ```bash
   python3 -m tools.likeness prompt --slug baddie4 --persona woman --age 20 \
     --race "<9 singles at :10 each, 36 pairs at :0.2778 each>" \
     --only "tone=light:20|light-olive:6|medium tan:24|medium-deep brown:28|deep brown:22" \
     --only "undertone=warm:40|neutral:22|olive:14|golden:12|cool:12" \
     --only "texture=curly:30|wavy:22|coily:24|straight:24" \
     --only "hair_length=medium:40|short:40|long:20" \
     --only "build=average:40|athletic:35|lean:13|very-thin:8|slim:4" \
     --only "jaw=a soft, rounded jawline:35|an ordinary jawline:35|a wide jaw:20|a tapered jawline:10" \
     --only "nose=a straight nose:35|an upturned nose:25|a narrow nose:20|a button nose:10|a slightly broad nose:10" \
     --only "mouth=full lips:30|a small mouth:25|an even, medium mouth:25|a wide mouth:15|thin lips:5" \
     --only "brows=heavy brows:35|straight brows:25|thick brows:25|light brows:15" \
     --only "eye_shape=siren:40|almond-shaped:25|doe:20|hooded:10|round:5" \
     --only "cheekbones=sculpted cheekbones:35|prominent cheekbones:25|high cheekbones:15|soft cheeks:15|flat cheekbones:10" \
     --pin "skin=clear, even skin" \
     --pin "mark=freckles across the nose and cheekbones" \
     --attr 10 --variants 100 --out college_women_profiles_4.json
   python3 -m tools.headshot_batch_codex \
     --profiles college_women_profiles_4.json \
     --out data/headshots/college_women \
     --name-prefix baddie4 --manifest manifest_baddie4.json \
     --batch 10 --pause 0 --retries 8 --timeout 900
   ```

   The run lands in the same shared folder/picker (`baddie4_01..100.png`).
   **Done 2026-12-15: 100/100 generated, all RGBA.**
3. **Keep going in 50-batches targeted at the lowest-count categories** (the
   new races: latino, south-asian, southeast-asian, pacific-islander,
   native-american, middle-eastern) until each reaches ~25. Then derive race
   weights from the stratified per-race means / top-two-bucket share (and
   report mixed separately, since its per-pair n is small). Sampling weights do
   not bias a race's mean — they only set its n — so the derived weights can be
   computed from all rounds together once each category has enough samples.
4. Use the derived race weights (proportional to the per-race score or top-two
   share) in the next generation round; keep feature weights frozen across
   races so the race comparison stays a stimulus comparison.


## Hairstyle audit, zero list, and black-hair pool expansion (2026-12-15)

**Zero list decision (JR):** of the 12 bottom-rated styles proposed as
provisional zeroes, keep only the pixie/bob entries for now: `a short pixie
cut`, `a tousled pixie`, `a sleek bob with a middle part`. The other nine
stay in the pool (no hair weights are being tuned; these three will be left
out of future `--only hair_style` pools).

**Black hairstyle audit.** Of the 250 prompts, 71 had Black heritage (49
black-american + 22 black mixed). Textures (from the style name): coily 27,
curly 23, wavy 12, straight 9. That is a consequence of the rounds 2-4 global
`--only texture=curly:30|wavy:22|coily:24|straight:24` pool overriding the
race table (`RACE_TEXTURES["black-american"]` is 64% coily), so braids and
twist-outs (previously only in the coily woman list) could appear on only
about a third of Black prompts. The coily woman list had 24 styles, of which
braids/twists/locs/afros were 16; several long braid styles were never drawn
at all (`box braids to the shoulder`, `a low bun of braids`, `a braided updo`
0 uses each; `knotless braids`, `shoulder-length locs`, `a silk press` 1
each). Black-american-only category means (tiny n, directional): braids 2.80
(n5), twists/knots 1.33 (n3), locs 3.00 (n4), afro/puff 3.00 (n7), other
styles 3.40 (n30). No change was made to texture weights or braid weights.

**Pool expansion (no tuning, just more names):**
- `coily` woman list: 24 -> 46 styles, adding braids (`jumbo box braids`,
  `waist-length box braids`, `knotless braids into a bun`, `tribal braids`,
  `stitch braids`, `lemonade braids`, `goddess braids`, `fulani braids`),
  twists (`two-strand twists`, `passion twists`, `chunky twists`, `twists
  pulled back into a low bun`, `a defined twist-out`, `a twist-out with a
  middle part`, `a twist-out puff`, `a twist-out updo`, `flat twists into a
  high ponytail`) and locs (`short locs`, `freeform locs`, `starter locs`,
  `locs pulled back`, `locs into a high bun`). The four locs styles that
  were previously in the shared pool but only in the men's list are now
  drawable for women too.
- `curly` woman list: 18 -> 39 styles, adding a shared subset of braids,
  twists and twist-outs so curly-textured Black faces can wear them too.
- `headshots/likeness_pools.json`: `braids` 6 -> 14 entries, a new `twists`
  pool (12 entries), `locs` 6 -> 7 entries. A test now requires every entry
  in the braids/twists/locs/natural pools to exist in a woman's coily or
  curly list.

## Re-hair experiment (round 5a)

`tools/headshot_rehair_codex.py` edited 91 candidate `smoove`/`mids`
headshots (black-american 21, white-american 28, east-asian 27, mixed 12,
latino 3) — all subjects except those whose race is in the dropped set
(south-asian, middle-eastern, southeast-asian, pacific-islander,
native-american; mixed pairings containing any of those were also skipped).
Each source PNG was attached to `codex exec -i` and the built-in image_gen
tool changed only the hairstyle to a new style drawn uniformly from the same
texture's woman list, excluding the original style and the provisional 12
dislikes. Outputs are `rehair_<original-stem>.png` in the shared folder, with
`prompts/rehair_<stem>.txt` recording source, old style and new style, and
`manifest_rehair.json` recording status. 91/91 succeeded, all RGBA; ArcFace
face-identity cosine between original and edit was median 0.922 (mean 0.906,
min 0.785, max 0.964), so the face was preserved across the batch. JR sorts
the re-haired versions into buckets like a normal round; compare old bucket
vs new bucket to measure the hairstyle contribution.


### Re-hair results (JR sorted all 91)

- 52/91 landed in exactly the same bucket; 11 moved up and 28 moved down.
- Mean score 1.41 -> 1.33 (delta -0.08). Old `smoove` (n=37) averaged 2.00
  and the re-hairs averaged 1.41, with 28 of the 37 landing in `mids`; old
  `mids` (n=54) went 1.00 -> 1.28, with 7 moving up (1 wife, 1 very tuff,
  3 tuff, 2 smoove). Old smooves that improved: 2 -> very tuff, 2 -> tuff;
  5 stayed smoove.
- Biggest up moves: `a deep side part with soft waves -> a wavy ponytail with
  a scarf` (mids -> wife), `a medium afro -> box braids to the shoulder` and
  `a wavy ponytail with a scarf -> shoulder-length waves pulled back with a
  clip` (mids/smoove -> very tuff), `a wavy lob -> a wavy shoulder-length cut
  with layers` (smoove -> very tuff). Down moves cluster in old smooves
  changed to bobs/braids/updos.
- Conclusion (JR): the face dominates; changing only the hairstyle did not
  change his opinion on nearly any image, so we will not repeat the re-hair
  experiment.

## Round 5 (completed 2026-12-16) — asian-american / wasian / latino catch-up

130 prompts, slug `baddie5`, `college_women_profiles_5.json`, output prefix
`baddie5` in the shared folder. Race pool: `asian-american:50 |
white-american,east-asian:37 | latino:43` (drawn 48 Asian American, 34
wasian, 48 Latino -> totals 48 / 47 / 55 vs black-american 49). All feature
weights frozen from rounds 2-4, `--pin skin="clear, even skin"`, `--pin
mark=freckles across the nose and cheekbones`, `--attr 10`; hair_style pool
is every woman style across the four textures except the three zeroed styles
(`a short pixie cut`, `a tousled pixie`, `a sleek bob with a middle part`).
All 130/130 generated (99 on 2026-12-16 morning, the remaining 31 after the
13:48 retry — 3 moderation blocks cleared on fresh seeds), all RGBA, in the
shared folder as `baddie5_01..130.png` for sorting.
