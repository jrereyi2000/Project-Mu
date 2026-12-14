# Draft class files

One class file per draft season, committed here with its manifest:

```
cfb_2030.<ext>          # the class the external writer emits; any extension it produces
cfb_2030.manifest.json  # draft_season, file, sha256, bytes, writer, writer_version, tuning_version,
                        # prospects (count, and optionally the prospect names), created_at
```

- **The stem is fixed: `cfb_<season>`.** The season is the draft year the class is for (the league season + 1 at the
  time it is imported). The extension is whatever the writer emits; the store reads it, so nothing here depends on
  the format (`docs/in_progress/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md` D1).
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
