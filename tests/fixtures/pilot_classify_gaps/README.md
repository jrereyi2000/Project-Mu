# `pilot_classify_gaps` fixtures (builder-42, 2026-11-17)

The saved looks behind the two measured classification gaps in M-1878: a **COACH CENTRAL** page
and the **LEAGUE** page on draft week, both of which read `HUB_WEEKLY` on the parent catalog, and
the `ROSTER` row whose selected label never OCRs.

Every frame is a **saved** look copied out of `data/pilot_runs` (which is git-ignored), with its
own Windows OCR words and boxes from `win_agent`; nothing here is drawn by hand. The `source`
field in each file is the run directory it came from.

| Fixture | Frame | What it proves |
|---|---|---|
| `coach_central` | `data/pilot_runs/2026-11-17_playeredit_list/steps/0001_HUB_WEEKLY.json` | the COACH CENTRAL page under a `GAMEDAY` tab row: `MY STAFF / ABILITIES / PLAYSHEETS / GOALS`, `STAFF PROGRESS`, the coach-approval breakdown. Read `HUB_WEEKLY` on the parent because the hub's tab-row anchor is shared and its `any` list takes the tab row's own words. |
| `coach_central_draft_week` | `data/pilot_runs/2026-11-10_drafttab3/steps/0002_HUB_WEEKLY.json` | the same page on draft week, when the `GAMEDAY` tab is replaced by `DRAFT` — it has **no** `GAMEDAY` word, so it needs the `also` reading of `HUB_OTHER`. |
| `league_page_draft_week` | `data/pilot_runs/2026-11-10_drafttab3/steps/0001_HUB_WEEKLY.json` | the LEAGUE page on draft week (`NFL STANDINGS / SCHEDULE / STATS&AWARDS / LEAGUE TRANSACTIONS / LEAGUE HISTORY`), one of the two the hub swallowed. |
| `league_page` | `data/pilot_runs/2026-11-17_playeredit_ring/steps/0001_HUB_OTHER.json` | the same LEAGUE page with its `GAMEDAY` tab readable: `HUB_OTHER` already, and it must stay there — proof the fix adds no churn. |
| `hub_weekly` | `data/pilot_runs/2026-11-17_playeredit_tabs/steps/0001_HUB_WEEKLY.json` | a real WEEKLY HUB (`2026. WEEK 3`, `@BROWNS`) — still `HUB_WEEKLY`. |
| `coach_central_sim_overlay` | `data/pilot_runs/2026-11-10_130335_advance/steps/0013_HUB_WEEKLY.json` | the COACH CENTRAL page under the sim overlay, where OCR splits `COACH APPROVAL` across four lines and glues `LIVEEVENT` / `A p p R OVA L`; its page rail still reads, so the anchor does not depend on the heading. |

The `ROSTER` row's own frame is not copied here: it already lives in `tests/fixtures/pilot_playeredit/`
as `hub_roster_roster_row` (the step between `ADJUST LINEUP` and `CONTRACTS`), and the gap-2
tests read it from there rather than duplicating a 143-word frame.
