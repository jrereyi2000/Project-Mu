# College women headshot audit — rounds 1-3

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
`baddie3_NN.png`.
- Round 1 prefixed its very-tuff files with `very ` (e.g. `very baddie_04.png`).

## Rounds at a glance

| round | prefix | prompts | mean score | wife | v.tuff | tuff | smoove | mids |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | `baddie` | 50 | 2.20 | 2 | 8 | 8 | 12 | 20 |
| 2 | `baddie2` | 50 | **2.92** | 11 | 8 | 10 | 8 | 13 |
| 3 | `baddie3` | 50 | pending sort | — | — | — | — | — |
| combined 1+2 | | 100 | 2.56 | 13 | 16 | 18 | 20 | 33 |

Round 2's mean jumped +0.72 over round 1. Decomposing with the combined
per-race means: about **+0.34** is race composition (round 2 moved weight from
East Asian into Black and mixed: 16/12/5/17 vs 16/18/11/5), about **+0.38** is
within-race movement and the feature reweighting (white-american 1.83 -> 2.75,
black-american 2.88 -> 3.38, east-asian 1.73 -> 1.40 on n=5), which is mostly
signal plus small-sample noise.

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

## Feature findings (combined 100, wife=5 … mids=1)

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

### Within-race signals (both rounds combined; cells 2-8, directional)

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

Plan:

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
