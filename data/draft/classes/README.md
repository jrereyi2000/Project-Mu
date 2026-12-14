# Draft class files

One class file per draft season, committed here with its manifest:

```
CAREERDRAFT-CFB2030            # the game's own name: no extension, CAREERDRAFT- prefix
CAREERDRAFT-CFB2030.manifest.json
cfb_2030.<ext>                 # the short form, if a writer prefers it (either stem is recognised)
cfb_2030.manifest.json
```

The manifest holds `draft_season`, `file`, `sha256`, `bytes`, `writer`, `writer_version`, `tuning_version`,
`prospects` (count, and optionally the prospect names), `created_at`.

- **Two stems are recognised, and the game's wins.** `CAREERDRAFT-CFB<season>` is what Madden itself lists and what
  PC-2 syncs in, so that is the name used here; `cfb_<season>.<ext>` is accepted if a writer emits it.
- **The staged name is fixed and carries no season: `CAREERDRAFT-DRAFTCLASS`.** The game lists a class by its
  filename, and a year in that filename is the one thing a screen reader can misread and silently import the wrong
  class (JR, 2026-12-14), and the game does not require the year in the name (JR, 2026-12-14), so the fixed name is
  final. The season is known from the pipeline, so the list holds exactly one entry to pick. A class
  file already in the saves folder that a run did not write — PC-2's own synced seasons, say — is **never deleted**;
  staging names it on stderr so an extra entry in the list is visible.
- **Where the classes come from.** PC-2 writes the CFB dynasty saves into `Madden NFL 27/PC2 Saves/`; the class files
  produced from them land in `Madden NFL 27/saves/` as `CAREERDRAFT-CFB<season>`. `python3 -m tools.draft_class_store
  stage --season N` copies the committed one into that folder (or wherever `--saves` points).
- **A class re-emitted with a new tuning** keeps its name and overwrites; the manifest's `sha256` is checked.
- **`prospects` may be unknown at first.** `CAREERDRAFT-CFB2027/28/29` were taken before any import, so their
  manifests carry `"prospects": null`; `verify` refuses a count-less, name-less manifest rather than passing silently.
  Fill the count from the first import's snapshot (`actual_count`) and re-run `verify`.
- **The season is the draft year the class is for** (the league season + 1 at the time it is imported), and it is
  the only part of the name the store interprets. The extension, when there is one, is whatever the writer emits; the
  store reads the file, so nothing here depends on the format (`docs/in_progress/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md` D1).
- **Exactly one class file per season.** `python3 -m tools.draft_class_store stage --season N` refuses a season with
  no class file *or* with two: an ambiguous season is never guessed, so replace a class rather than adding a second.
- **`sha256` must match the file.** Staging refuses a class whose manifest is missing or whose `sha256` is not the
  file's own hash.
- **A tuning change means a new file and a re-import.** The class is generated outside Project Mu; when its tuning
  changes, write a new class, commit it over the season's file (with a regenerated manifest), and run the import
  again. Madden replaces the class on re-import (D3), so re-importing is safe; Project Mu never edits the file.
- **Staging writes one fixed name.** `stage` copies the class to `<saves>/DRAFTCLASS.<ext>` through a temporary file
  and an atomic rename, removes any other stale `DRAFTCLASS.*` file, and refuses a name matching the save watcher's
  `CAREER-*` pattern: the game's import list must hold exactly one entry, and the staged copy must never be
  snapshotted as a save. The class is read back from the next save with
  `python3 -m tools.draft_class_store verify --season N --snapshot SNAP.json`.

Nothing in this folder is a save, a portrait or generated data: the files are committed and versioned with the
writer's settings, so a season's class can always be re-staged and re-imported.
