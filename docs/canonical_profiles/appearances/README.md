# Character appearance sheets

The canonical timeline's look generator. One tree, one pipeline, one record per
image, for every character who needs a face (APPEARANCES.md is the human index;
this folder is the machinery).

## Layout

```
appearances/
├── README.md              # this file: stages, rules, naming, git policy
├── prompts/               # canonical prompt text, one file per stage
├── references/
│   └── teams/<slug>/      # jersey.<ext>, home.<ext>, away.<ext>, college.<ext>
├── characters/<slug>/
│   ├── manifest.json      # canon (hand-written): identity, inputs, eras, scope
│   ├── status.json        # provenance (written by the runner): output + inputs + prompt hashes
│   ├── inputs/            # base.<ext>, body_ref.<ext>
│   ├── sheet/             # PNG masters (git-ignored)
│   └── previews/          # small WebPs for browsing (committed)
├── index.json             # slug list / roll-up
└── _inbox/                # loose-file triage (git-ignored)
```

Paths inside a manifest are relative to its own folder.

## Scope presets

`scope` in the manifest decides which stages exist for that character:

| scope | stages |
|---|---|
| `principal` | base, age variants, physique, de-age body, NFL portraits, college portraits, uniforms |
| `side` | base, age variants, physique (per age, directly) |
| `portrait` | base only (adults, children, anyone needing one face) |

Future stages (uniform accessories, back/right/left profiles, tattoo, draft day)
are opt-in per manifest once their prompt and reference exist. They are not
part of any scope today.

## Stages

| File | Stage | Inputs (order) | Output |
|---|---|---|---|
| `01_base.txt` | BASE | `_base` | `<slug>_base_<base_label>` |
| `02_deage_face.txt` | DE-AGE FACE | `_base_<base_label>` | `<slug>_base_<label>` for a younger age |
| `03_age_face.txt` | AGE FACE | `_base_<base_label>` | `<slug>_base_<label>` for an older age |
| `04_physique.txt` | PHYSIQUE | `_base_<label>`, `_body_ref` | `<slug>_full_body_<label>` |
| `05_deage_body.txt` | DE-AGE BODY | `_full_body_20s`, `_base_10s` | `<slug>_full_body_10s` |
| `06_nfl_portrait.txt` | NFL PORTRAIT | `_base_<label>`, `jersey` | `<slug>_nfl_portrait_<label>` |
| `07_uniform.txt` | UNIFORM | `_full_body_<label>`, `<team>/<venue>` | `<slug>_<Team>_<Home\|Away>_uniform_base_<label>` |
| `08_college_portrait.txt` | CLOTHING SWAP | `_base_<label>`, `<team>/college` | `<slug>_college_portrait_<label>` |

Rules:

- **Principal age flow:** `base_label` is normally `20s`. Younger labels use
  DE-AGE FACE, older labels AGE FACE. Physique runs for `20s` only;
  `full_body_10s` comes from DE-AGE BODY. There is no 30s full body, so uniforms
  exist only for the labels that have one (`10s` and `20s`).
- **Side flow:** PHYSIQUE runs for every label directly from that label's base.
- **Uniforms:** one output per team × venue × label. A team slot exists when the
  age entry names `college_team` or `nfl_team`. All three principals converge on
  the Panthers, so their 20s/30s NFL uniforms are Panthers.
- **Prompts are verbatim.** `{TARGET_AGE}` and `{NUMBER}` are the only
  placeholders; the runner substitutes the label's age. `{NUMBER}` is used by
  the uniform prompt only. The NFL portrait prompt is deliberately number-free:
  the crop does not show the jersey number, and asking for one makes the model
  warp the framing to fit it (and stamp numbers onto the shoulder patches).
  For CLOTHING SWAP the runner appends the image→clothing mapping line.
- **Age FACE keeps its bracketed marker list** exactly as written.

## Naming

`<slug>_<stage tokens>[_<venue>]_<label>.png`:

- `<slug>_base_<label>.png`
- `<slug>_full_body_<label>.png`
- `<slug>_nfl_portrait_<label>.png`
- `<slug>_college_portrait_<label>.png`
- `<slug>_<Team>_<Home|Away>_uniform_base_<label>.png`

Team tokens follow the reference folder: `panthers`, `ulm`, `oregon`, `osu`,
`usc` (capitalised in the filename as in the manifest's team names).

## Manifest schema

```json
{
  "slug": "franklin",
  "display_name": "Ka'Von Franklin",
  "profile": "../../cast/kavon-franklin-hb.md",
  "scope": "principal",
  "base": "inputs/base.png",
  "body_ref": "inputs/body_ref.jpeg",
  "base_label": "20s",
  "jersey": "../../references/teams/panthers/jersey.jpg",
  "ages": [
    {"label": "10s", "age": 18, "college_team": "ULM", "college_number": "22"},
    {"label": "20s", "age": 22, "college_team": "Oregon", "college_number": "22",
     "nfl_team": "Panthers", "nfl_number": "2"},
    {"label": "30s", "age": 30, "nfl_team": "Panthers", "nfl_number": "2"}
  ]
}
```

## Tool

`python3 -m tools.character_sheets plan [--character SLUG] [--json]` prints the
dependency-resolved jobs (done / ready / blocked, rendered prompt, inputs,
output). `status` shows the table. `verify` checks files and transparency.
`record --character SLUG --job JOB_ID --run LABEL --model MODEL` writes the
`status.json` provenance entry after a run (`--model` defaults from `--run` for
`comfyui` = `local-comfyui-edit`, `agy` = `nano-banana-3`, `codex` =
`codex-image`). The tool is read-only over the tree except for `record`.

## Local / subscription appearance packets

When the Antigravity subscription quota is unavailable, the same jobs can be run
offline locally in ComfyUI (primary) or in an offline subscription image session
(`agy`, or the Codex subscription image-tool pattern in
`tools/headshot_batch_codex.py`). Never use a paid API key or token. The
`nano-banana-3` labels in `status.json` are Antigravity subscription provenance;
canonical hashes and statuses are not rewritten.

```
python3 -m tools.appearance_packets build --zip          # per-job folders + index.csv + per-character zips
python3 -m tools.appearance_packets status               # pending jobs
python3 -m tools.appearance_packets ingest --route comfyui  # take results from _drops/ (route: comfyui|agy|codex)
```

Each packet folder holds `01_…`, `02_…` in order, `prompt.txt`, `save_as.txt`
and `packet.md`. `build` also writes `packets/prompts.md`, a single file with
every pending prompt, its image order and its save-as name. Run the job locally
in ComfyUI or in an offline subscription session with the images in order, use
the prompt exactly, run once, save the result as `save_as`, drop it in
`_drops/`, then run `ingest`, which verifies the PNG, moves it to the canonical
path, records provenance and refreshes the preview. A job whose inputs have not
been generated yet is skipped until they exist. `packets/` and `_drops/` are
git-ignored.

## Viewer

A throwaway local gallery of everything generated so far:

```
python3 -m tools.appearance_viewer
python3 -m http.server 8000 --directory docs/canonical_profiles/appearances/_viewer
```

`_viewer/` is git-ignored: an index page plus one full-image carousel per
character (arrows or ←/→, counter, filmstrip), with 512px thumbnails and the
masters hardlinked in. Delete the folder when done.

## Runner

Each image is one offline Antigravity session (Nano Banana 3 sub-agent): exact
rendered prompt, input images in the listed order, one output path. Sessions
report nothing to the board. Retry a failed job once, then surface it.

## Git policy

Local and git-ignored: `inputs/`, `sheet/` masters and `_inbox/`. Committed:
`manifest.json`, `status.json`, `prompts/`, `references/`, `previews/` and this
README.
