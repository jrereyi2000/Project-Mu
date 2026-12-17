"""Agent Wire model comparison (docs/done/SOCIAL_MATRIX.md build step 4).

Writes the same 20 social-desk assignments with each OpenCode Go model and saves the posts, token usage and cost
to a JSON file for side-by-side review. Reads the database; writes nothing to it. Runs Go models only with
OPENCODE_GO_API_KEY (environment or .env); the retired Gemini API is refused, and a Go list's cost line says
"Go allowance (not $0 free)" instead of a $0.00 that reads as free (AUDIT R6 F4).

  python3 tools/social_model_compare.py                      # 2035 Week 9, default Go pair below
  python3 tools/social_model_compare.py --week 18 --models glm-5.3-flash muse-spark-1.3-contributor
  python3 tools/social_model_compare.py --models glm-5.3-flash:low deepseek-v4.1-flash   # model:thinking level

Prompt A/B (docs/done/AGENT_WIRE_VOICE_PLAN.md §2.6): `--prompts old|new|both` writes the same sampled
assignments with the pre-U2 post writer (loaded from git at OLD_WRITER_REV) and/or the current one, side by side
in captures/social_compare/. `OLD_WRITER_REV` is historical prompt source only, not a model route: the old source
runs against the same OpenCode Go client and Go models, and its `types` shim supplies `google.genai.types` for its
Go rewrite path only. `both` also writes a blind scoring sheet: every post's two readings side by side in
a per-post random order, with the answer key kept aside in a `_key.json` beside it. `--score SHEET` reads a
human's filled-in sheet against that key and tallies old vs new, so a week can be blind-read for the cost of no
model call at all. `--sheet-from RESULTS` re-emits a sheet and key from a comparison JSON a real run already
saved, with a chosen `--seed` (the same seed always gives the same layout); a saved `--dry-run` is refused, an
unknown `--sheet-model` is refused, and a pair with a missing or errored reading is left out of the sheet and
counted, so no blank cell can be voted on. `--dry-run` builds and saves the prompt pairs without any model call
(useful for checking the pairing offline). A real model call stays opt-in and budgeted: no call happens without
`--models` actually running, and never in `--score` or `--sheet-from`. A live run is capped at $1 by default
(`--max-spend-usd`, JR 2026-11-19): its projected cost — the prompts already built, the tool's own prices and the
writer's one possible rewrite — is checked **before** the first call, an over-ceiling run refuses and names the
projection, and the saved JSON's `spend` records the ceiling, the projection and the actual cost. Go models are
paid by the subscription allowance and have no per-token cash price, so a Go-only projection is $0 (no card
charge), and the ceiling still guards any priced model the tool's price table carries.

  python3 tools/social_model_compare.py --prompts both --db "host=localhost dbname=madden_2036 user=postgres password=postgres"
  python3 tools/social_model_compare.py --prompts both --dry-run --db "..."
  python3 tools/social_model_compare.py --sheet-from captures/social_compare/2035_w9_...json --seed 7
  python3 tools/social_model_compare.py --score captures/social_compare/2035_w9_..._blind.md --score-out /tmp/reads.json
"""
import argparse
import collections
import datetime
import json
import math
import os
import random
import subprocess
import sys
import types
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from newsroom.social_desk import load_week_context, plan_social_week  # noqa: E402
from newsroom import social_writer as new_writer  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Last commit before the U2 post-writer rewrite (newsroom/social_writer.py); the old prompt side loads this.
# Historical prompt source only: it runs against the same OpenCode Go models/client (not a Gemini route).
OLD_WRITER_REV = "0b73ab5"

# Default comparison pair: both are OpenCode Go ids, paid by the Go allowance (no paid API).
DEFAULT_MODELS = ["glm-5.3-flash", "muse-spark-1.3-contributor"]

# How many of each kind to sample (20 in all). Shares are used only when the week has stored articles;
# otherwise their places go to reactions.
QUOTA = [("REACTION", 6), ("PERFORMANCE", 3), ("BEAT", 2), ("STANDINGS", 1), ("PREVIEW", 2),
         ("MEME", 2), ("SHARE", 2)]
REPLIES = 2

# A live run's spend ceiling (JR, 2026-11-19): $1 a run unless --max-spend-usd says otherwise. The projection is
# made before any call from the prompts the run has already built: a prompt token is ~4 characters, a reply is at
# most the post's own length (MAX_CHARS), and write_post makes at most one rewrite, so each post is projected as
# two calls. The prices are the tool's own (newsroom.social_writer.PRICES through its cost_usd), so a Go or
# unpriced model projects $0.
DEFAULT_MAX_SPEND_USD = 1.00
CHARS_PER_TOKEN = 4
REWRITE_TAIL_TOKENS = 40


def sample(plan: dict) -> list:
    """20 assignments covering every kind and every kind of account, chosen the same way each run."""
    by = collections.defaultdict(list)
    for a in plan["assignments"]:
        if a["agent_id"]:
            by[a["kind"]].append(a)
    out = []
    shortfall = 0
    for kind, n in QUOTA:
        pool = by[kind]
        if kind == "REACTION":
            # mix: both fan bases of the top game, a pundit, a bandwagon fan, then more fans
            fans = [a for a in pool if a["archetype"] == "DIE_HARD_FAN"]
            others = [a for a in pool if a["archetype"] != "DIE_HARD_FAN"]
            pool = fans[:2] + others[:2] + fans[2:]
        if kind == "PREVIEW":
            fan = [a for a in pool if a["subject"]["type"] == "game"][:1]
            fantasy = [a for a in pool if a["subject"]["type"] == "fantasy"][:1]
            pool = fan + fantasy + [a for a in pool if a not in fan + fantasy]
        take = pool[:n]
        shortfall += n - len(take)
        out += take
    if shortfall:
        used = {id(a) for a in out}
        out += [a for a in by["REACTION"] if id(a) not in used][:shortfall]
    return out


def reply_author(parent_assignment, ctx, accounts, used):
    """A rival fan from the other team in the parent's game, else a pundit who isn't the parent's author."""
    tid = parent_assignment.get("team_id")
    gid = parent_assignment["subject"].get("id")
    game = next((g for g in ctx["recap_games"] if g["id"] == gid), None)
    if game and tid:
        rival = game["away_team_id"] if game["home_team_id"] == tid else game["home_team_id"]
        for a in accounts:
            if a["archetype"] == "DIE_HARD_FAN" and a["team_id"] == rival and a["agent_id"] not in used:
                return a
    for arch in ("SHANNON", "STEPHEN_A", "MCAFEE", "COWHERD"):
        for a in accounts:
            if a["archetype"] == arch and a["agent_id"] != parent_assignment["agent_id"] and a["agent_id"] not in used:
                return a
    return None


def load_old_writer(rev: str = OLD_WRITER_REV):
    """The pre-U2 newsroom/social_writer.py read out of git, as a module.

    Old code is loaded the way tools/persona_side_by_side.py reads old config: from `git show`, not from the
    working tree. The module still imports current helpers (personas, fantasy_desk, llm_provider) at call time."""
    try:
        src = subprocess.run(["git", "show", f"{rev}:newsroom/social_writer.py"], cwd=ROOT, check=True,
                             capture_output=True, text=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        sys.exit(f"Cannot load the old social_writer from git ({rev}): {exc}")
    module = types.ModuleType(f"social_writer_old_{rev.replace('-', '_')}")
    module.__file__ = f"<git {rev}:newsroom/social_writer.py>"
    exec(compile(src, module.__file__, "exec"), module.__dict__)
    # Historical prompt source only (not a Gemini call route): the old write_post rewrite path uses bare
    # `types.Content` without importing it, so supply the Go transport's `google.genai.types` shim there.
    try:
        from google.genai import types as genai_types
        module.types = genai_types
    except Exception:                                  # google-genai is optional at prompt-build time
        pass
    return module


def _savepoint(cur, name, fn, default):
    """Run a helper inside a savepoint: a missing table/column in an archive database rolls back and returns
    `default` instead of leaving the read-only transaction aborted."""
    cur.execute(f"SAVEPOINT {name}")
    try:
        out = fn()
    except Exception:
        cur.execute(f"ROLLBACK TO SAVEPOINT {name}")
        out = default
    else:
        cur.execute(f"RELEASE SAVEPOINT {name}")
    return out


def side_key(side: str, model: str, prompts: str) -> str:
    """`by_model` key: bare model for the default/new-only layout, `side:model` for old/both."""
    return model if prompts == "new" else f"{side}:{model}"


def build_prompt(writer, assignment, account, persona, team_name, memory_block="", parent=None):
    """One (system, prompt) pair with the given writer version. Old and new signatures share the first six args."""
    return writer.build_post_prompt(assignment, account, persona, team_name, memory_block, parent)


def _seed_tag(season: int, week: int, seed=None) -> str:
    """The layout seed's label: a given seed, else the season and week (so a rerun of a week matches)."""
    return str(seed) if seed is not None else f"{season}-{week}"


def blind_layout(season: int, week: int, n: int, seed=None) -> dict:
    """`{post number: {"A": side, "B": side}}` — each post's two readings in a random order.

    The same seed always draws the same layout, so a sheet can be regenerated and a saved read still scores; the
    season and week are part of the draw so two weeks do not share one pattern."""
    tag = _seed_tag(season, week, seed)
    rng = random.Random(f"social-blind:{tag}:{season}:{week}:{n}")
    return {i: ({"A": "old", "B": "new"} if rng.random() < 0.5 else {"A": "new", "B": "old"})
            for i in range(1, n + 1)}


def key_path_for(sheet_path: str) -> str:
    """`…_blind.md` -> `…_blind_key.json`: the answer key kept beside the sheet."""
    return os.path.splitext(sheet_path)[0] + "_key.json"


def _sheet_cell(text: str) -> str:
    """A post inside a Markdown table cell: pipes escaped, line breaks kept visible."""
    return (text or "").replace("|", "\\|").replace("\r", "").replace("\n", "<br>").strip()


SCORE_WINNERS = {"a": "A", "b": "B", "tie": "tie"}


def _table_row(line: str) -> list:
    """The cells of one Markdown table row, honouring an escaped pipe (`\\|`) inside a cell."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells, buf, i = [], [], 0
    while i < len(body):
        if body[i] == "\\" and i + 1 < len(body) and body[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if body[i] == "|":
            cells.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(body[i])
        i += 1
    cells.append("".join(buf).strip())
    return cells


def parse_score_table(text: str) -> dict:
    """`{post number: "A" | "B" | "tie"}` from a sheet's filled-in Scores table (blank means unread).

    A row is respected with an escaped pipe (`| 1 | A | left \\| right |`) and with a raw one (`| 1 | A | a | b |`):
    the first cell is the post number, the second the winner, and the rest is the note, so a valid vote never reads
    as unread because of what its note holds. Reading-table rows fall out because their second cell is the
    `model · kind` label, not a winner."""
    reads = {}
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = _table_row(line)
        if len(cells) < 2 or not cells[0].isdigit():
            continue                      # header/separator rows; the Scores table is the one scored
        winner = SCORE_WINNERS.get(cells[1].lower())
        if winner:
            reads[int(cells[0])] = winner
    return reads


def _complete_pair(post: dict, model: str, prompts: str) -> bool:
    """True when a post has BOTH readings for this model and neither is an error entry."""
    by_model = post.get("by_model") or {}
    for side in ("old", "new"):
        entry = by_model.get(side_key(side, model, prompts)) if model else {}
        if not entry or entry.get("error") or not (entry.get("text") or "").strip():
            return False
    return True


def save_blind_markdown(path: str, results: dict, season: int, week: int, prompts: str, seed=None,
                        key_path: str = None, model: str = None) -> dict:
    """Write the blind scoring sheet and its answer key (`…_key.json`, never shown in the sheet).

    Each post's two readings sit in one row, columns A and B in a per-post random order drawn from the seed; the
    Scores table at the end is what `--score` reads. One model per sheet (the run's first unless `model` names
    another), so a score row is never a vote between two models at once. Only a COMPLETE pair is written — both
    sides read, neither an error; an incomplete pair gets no reading row, no Scores row, no key entry and no
    layout, and the sheet says how many were omitted. A saved `--dry-run` has no readings at all and is refused.
    Returns the two paths, the layout, and the pair counts."""
    if results.get("dry_run"):
        sys.exit(f"{path} would be written from a --dry-run result; a blind sheet needs readings from a real run "
                 f"(run the comparison for real first, not --dry-run)")
    posts = results.get("posts") or []
    known = results.get("models") or []
    if model and model not in known:
        sys.exit(f"--sheet-model {model} is not one of this run's models ({', '.join(map(str, known)) or 'none'}); "
                 f"a model with no readings cannot be scored")
    models = [model] if model else (known or [None])[:1]
    sheet_model = models[0]
    complete = [post for post in posts if _complete_pair(post, sheet_model, prompts)]
    if not complete:
        sys.exit(f"no complete pair for {sheet_model or 'this run'}: every post has a missing reading or an "
                 f"error, so there is nothing to score")
    count = max(post["n"] for post in posts)
    full_layout = blind_layout(season, week, count, seed=seed)
    layout = {post["n"]: full_layout[post["n"]] for post in complete}
    key_path = key_path or key_path_for(path)
    lines = [f"# Agent Wire prompt A/B, {season} Week {week} (blind)", "",
             "The same assignment written with each prompt version. Each post's two readings are in a random "
             "order, drawn per post from the sheet's seed, so the order itself gives nothing away. Read A against "
             "B; the answer key is kept aside in `" + os.path.basename(key_path) + "` and is not shown here.", "",
             "| # | model · kind | A | B |", "|---|---|---|---|"]
    key_posts = {}
    for post in complete:
        n = post["n"]
        key_posts[str(n)] = {"kind": post.get("kind"), "subject": post.get("subject")}
        by_model = post.get("by_model") or {}
        cells = []
        for label in ("A", "B"):
            side = layout[n][label]
            entry = by_model.get(side_key(side, sheet_model, prompts), {}) if sheet_model else {}
            cells.append(_sheet_cell(entry.get("text") or ""))
        kind = f"{post.get('kind')}" + (f" · {sheet_model}" if sheet_model else "")
        lines.append(f"| {n} | {kind} | {cells[0]} | {cells[1]} |")
    omitted = len(posts) - len(complete)
    if omitted:
        lines += ["", f"{omitted} pair(s) omitted: no reading on one side"]
    lines += ["", "## Scores", "",
              "Read each pair, then write `A`, `B` or `tie` in the winner column; leave it blank to skip the pair. "
              "Then tally the sheet:", "",
              f"    python3 -m tools.social_model_compare --score {path}", "",
              "| # | winner | note |", "|---|---|---|"]
    for post in complete:
        lines.append(f"| {post['n']} |  |  |")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    key = {"season": season, "week": week, "seed": _seed_tag(season, week, seed), "prompts": prompts,
           "models": models, "sheet": os.path.abspath(path),
           "layout": {str(n): sides for n, sides in layout.items()}, "posts": key_posts}
    with open(key_path, "w") as f:
        json.dump(key, f, indent=1, ensure_ascii=False)
    return {"sheet": path, "key": key_path, "layout": layout,
            "pairs": len(complete), "incomplete": omitted}


def score_sheet(sheet_path: str, key_path: str = None) -> dict:
    """Tally a filled-in blind sheet against its answer key: old vs new, ties, unread, and per kind."""
    key_path = key_path or key_path_for(sheet_path)
    if not os.path.exists(key_path):
        raise FileNotFoundError(f"no answer key at {key_path}; pass --key, or regenerate the sheet with --seed")
    with open(key_path) as f:
        key = json.load(f)
    with open(sheet_path) as f:
        reads = parse_score_table(f.read())
    layout = {int(n): sides for n, sides in (key.get("layout") or {}).items()}
    posts = key.get("posts") or {}
    counts = {"old": 0, "new": 0, "tie": 0, "unread": 0}
    by_kind, detail = {}, {}
    for n, sides in sorted(layout.items()):
        kind = (posts.get(str(n)) or {}).get("kind") or "UNKNOWN"
        winner = reads.get(n)
        if winner in ("A", "B"):
            version = sides.get(winner) or "unread"
        elif winner == "tie":
            version = "tie"
        else:
            version = "unread"
        counts[version] = counts.get(version, 0) + 1
        row = by_kind.setdefault(kind, {"old": 0, "new": 0, "tie": 0, "unread": 0})
        row[version] += 1
        detail[n] = {"winner": winner, "version": version, "kind": kind}
    decided = counts["old"] + counts["new"]
    return {"sheet": os.path.abspath(sheet_path), "key": os.path.abspath(key_path),
            "season": key.get("season"), "week": key.get("week"), "seed": key.get("seed"),
            "prompts": key.get("prompts"), "pairs": len(layout), "counts": counts, "decided": decided,
            "new_share_of_decided": round(counts["new"] / decided, 4) if decided else None,
            "by_kind": by_kind, "unknown_numbers": sorted(n for n in reads if n not in layout), "reads": detail}


def print_scores(result: dict, out=None):
    out = out or sys.stdout
    season = result.get("season")
    week = result.get("week")
    print(f"Blind read — season {season if season is not None else '?'} "
          f"week {week if week is not None else '?'}, {result['pairs']} pairs "
          f"(seed {result.get('seed')})", file=out)
    counts = result["counts"]
    print(f"  old {counts['old']}, new {counts['new']}, tie {counts['tie']}, unread {counts['unread']}", file=out)
    share = result.get("new_share_of_decided")
    print(f"  new share of the {result['decided']} decided reads: "
          f"{share * 100:.1f}%" if share is not None else "  no pair read yet", file=out)
    for kind, row in sorted(result["by_kind"].items()):
        print(f"  {kind:<22} new {row['new']}, old {row['old']}, tie {row['tie']}, unread {row['unread']}", file=out)
    if result.get("unknown_numbers"):
        print(f"  score rows with no pair in the key: {result['unknown_numbers']}", file=out)
    print(f"  key: {result['key']}", file=out)


def sheet_from_results(results_path: str, out_path: str = None, seed=None, key_path: str = None,
                       model: str = None) -> dict:
    """A blind sheet and key rebuilt from a saved comparison JSON, with no database and no model call."""
    with open(results_path) as f:
        results = json.load(f)
    if results.get("dry_run"):
        sys.exit(f"{results_path} was written with --dry-run; a blind sheet needs readings from a real run "
                 f"(run the comparison for real first, not --dry-run)")
    if results.get("prompts") != "both":
        sys.exit(f"{results_path} was written with --prompts {results.get('prompts')}; a blind sheet needs 'both'")
    if not results.get("posts"):
        sys.exit(f"{results_path} holds no posts; run the comparison for real first (not --dry-run)")
    out_path = out_path or os.path.splitext(results_path)[0] + "_blind.md"
    directory = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(directory, exist_ok=True)
    return save_blind_markdown(out_path, results, results.get("season"), results.get("week"),
                               results.get("prompts"), seed=seed, key_path=key_path, model=model)


def estimate_usage(system: str, prompt: str) -> dict:
    """The tokens one post request is projected to use, from the text the run has already built.

    Only a projection for the spend guard, never a measurement: ~4 characters a token in, and the writer's own
    post limit (`MAX_CHARS`) out."""
    return {"input": math.ceil(len(system or "") / CHARS_PER_TOKEN) + math.ceil(len(prompt or "") / CHARS_PER_TOKEN),
            "cached": 0, "output": math.ceil(new_writer.MAX_CHARS / CHARS_PER_TOKEN), "thinking": 0}


def projected_cost(model: str, pairs) -> float:
    """One model's projected USD over its requests: each prompt once plus the writer's one possible rewrite.

    The prices come from the tool's own table (`newsroom.social_writer.cost_usd`): after the Gemini paid rows are
    gone it holds no paid per-token price, so Go allowance and unpriced models project $0."""
    total = 0.0
    for system, prompt in pairs:
        usage = estimate_usage(system, prompt)
        total += new_writer.cost_usd(model, usage)
        rewrite = {"input": usage["input"] + usage["output"] + REWRITE_TAIL_TOKENS, "cached": 0,
                   "output": usage["output"], "thinking": 0}
        total += new_writer.cost_usd(model, rewrite)
    return total


def project_spend(models, pairs_by_side: dict) -> dict:
    """The live run's projected USD by model and in all, before any call (JR, 2026-11-19)."""
    by_model = {model: round(sum(projected_cost(model, pairs_by_side[side]) for side in pairs_by_side), 6)
                for model in models}
    return {"by_model": by_model, "total": round(sum(by_model.values()), 6),
            "calls": sum(len(pairs) for pairs in pairs_by_side.values()) * len(models)}


def check_spend(projection: dict, ceiling: float) -> None:
    """Refuse a live run whose projection is over its ceiling, before any model call is made.

    `--dry-run` calls nothing and skips this; a live run stops here with the projected cost named, so a price
    mistake never turns into a bill (JR, 2026-11-19: $1 a run)."""
    if projection["total"] <= ceiling + 1e-9:
        return
    by_model = ", ".join(f"{model} ${cost:.4f}" for model, cost in projection["by_model"].items())
    sys.exit(f"projected cost ${projection['total']:.4f} for {projection['calls']} calls ({by_model}) exceeds "
             f"--max-spend-usd ${ceiling:.2f}: no model call was made (raise --max-spend-usd or use --dry-run)")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Write the same 20 Agent Wire posts with each model, for review.")
    ap.add_argument("--season", type=int, default=2035)
    ap.add_argument("--week", type=int, default=9)
    ap.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS),
                    help=f"OpenCode Go model ids to compare (default: {' '.join(DEFAULT_MODELS)})")
    ap.add_argument("--no-memory", action="store_true", help="leave out each agent's memory block")
    ap.add_argument("--prompts", choices=("old", "new", "both"), default="new",
                    help="write with the pre-U2 prompt (old), the current prompt (new), or both")
    ap.add_argument("--db", help="Postgres DSN to read (default: the DatabaseHandler connection)")
    ap.add_argument("--dry-run", action="store_true", help="build and save the prompt pairs; make no model calls")
    ap.add_argument("--max-spend-usd", type=float, default=DEFAULT_MAX_SPEND_USD, metavar="USD",
                    help=f"refuse a live run whose projected cost is over this (default {DEFAULT_MAX_SPEND_USD:.2f}); "
                         f"--dry-run is unchanged")
    ap.add_argument("--out", help="output JSON (default: captures/social_compare/<season>_w<week>_<time>.json); "
                                  "with --sheet-from, the sheet path")
    ap.add_argument("--seed", help="seed for the blind sheet's per-post A/B order (default: season-week)")
    ap.add_argument("--sheet-model", help="model the blind sheet compares (default: the run's first model)")
    ap.add_argument("--sheet-from", metavar="RESULTS_JSON",
                    help="write a blind scoring sheet and its key from a saved comparison JSON; no DB, no model call")
    ap.add_argument("--score", metavar="SHEET", help="tally a filled-in blind sheet against its _key.json")
    ap.add_argument("--key", help="answer key for --score (default: the sheet's _key.json)")
    ap.add_argument("--score-out", help="write the --score tally to this JSON file")
    args = ap.parse_args(argv)

    if args.score:
        try:
            result = score_sheet(args.score, args.key)
        except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
            sys.exit(str(exc))
        print_scores(result)
        if args.score_out:
            os.makedirs(os.path.dirname(os.path.abspath(args.score_out)), exist_ok=True)
            with open(args.score_out, "w") as f:
                json.dump(result, f, indent=1, ensure_ascii=False)
            print(f"Reads: {args.score_out}")
        return
    if args.sheet_from:
        written = sheet_from_results(args.sheet_from, out_path=args.out, seed=args.seed, model=args.sheet_model)
        print(f"Blind sheet: {written['sheet']}")
        print(f"Answer key: {written['key']}")
        return

    from engines.llm_provider import resolve_provider
    for model in args.models:
        if not (model or "").strip():
            sys.exit("--models needs an OpenCode Go model id (an empty id has no provider)")
        try:
            provider = resolve_provider(label="agent_wire", model=model)
        except ValueError as exc:
            sys.exit(str(exc))
        if provider != "go":
            sys.exit(f"{model!r} is not an OpenCode Go model: this comparison runs Go models only")

    import psycopg
    if args.db:
        conn_info = args.db
    else:
        from db.db_handler import DatabaseHandler
        conn_info = DatabaseHandler().db_conn_info
    from newsroom import agent_memory
    from newsroom.personas import build_persona_block, load_personas

    personas = load_personas()
    sides = ["new"] if args.prompts == "new" else ["old"] if args.prompts == "old" else ["old", "new"]
    writers = {"new": new_writer}
    if "old" in sides:
        writers["old"] = load_old_writer()

    conn = psycopg.connect(conn_info)
    # One read-only transaction: the planner's savepoint-guarded optional tables work, and nothing can write.
    try:
        conn.read_only = True
    except Exception:
        pass
    with conn, conn.cursor() as cur:
        ctx = load_week_context(cur, args.season, args.week)
        cur.execute("SELECT agent_id, archetype, assigned_team_id, persistent_memory, handle, display_name FROM agent_memories")
        accounts = [dict(zip(("agent_id", "archetype", "team_id", "persistent_memory", "handle", "display_name"), r))
                    for r in cur.fetchall()]
        by_id = {a["agent_id"]: a for a in accounts}
        plan = plan_social_week(ctx)
        picks = sample(plan)

        def memory(agent_id, team_id):
            if args.no_memory:
                return ""
            return _savepoint(cur, "sc_memory",
                              lambda: agent_memory.build_memory_block(cur, agent_id, args.season, args.week, team_id), "")

        def base_prompt(writer, a, parent=None):
            acct = by_id[a["agent_id"]]
            team = ctx["teams"].get(acct.get("team_id") or -1, {}).get("name")
            persona = _savepoint(
                cur, "sc_persona",
                lambda: build_persona_block(cur, personas.get(acct["archetype"], ""), agent_id=acct["agent_id"],
                                            season=args.season, week=args.week, fmt="POST", post_kind=writer.kind_key(a),
                                            position=(a.get("facts") or {}).get("position"), team_id=a.get("team_id")),
                personas.get(acct["archetype"], ""))
            return build_prompt(writer, a, acct, persona, team,
                                memory(acct["agent_id"], a.get("team_id")), parent)

        prompts_by_side = {side: [base_prompt(writers[side], a) for a in picks] for side in sides}

        # Reply authors are fixed up front so every model and both prompt versions reply as the same accounts.
        used = {a["agent_id"] for a in picks}
        reply_pairs = []
        for parent in picks[:REPLIES * 3]:
            if len(reply_pairs) == REPLIES:
                break
            author = reply_author(parent, ctx, accounts, used)
            if author:
                used.add(author["agent_id"])
                reply_pairs.append((picks.index(parent), author))
        reply_assignments = [{"kind": "REPLY", "agent_id": au["agent_id"], "handle": au["handle"], "archetype": au["archetype"],
                              "team_id": au["team_id"], "subject": {"type": "post", "id": None, "label": f"reply to #{i + 1}"},
                              "window": "", "facts": picks[i]["facts"]} for i, au in reply_pairs]

    results = {"season": args.season, "week": args.week, "models": args.models, "memory": not args.no_memory,
               "prompts": args.prompts, "dry_run": args.dry_run,
               "created": datetime.datetime.now().isoformat(timespec="seconds"), "posts": []}
    for i, a in enumerate(picks + reply_assignments):
        acct = by_id[a["agent_id"]]
        results["posts"].append({"n": i + 1, "kind": a["kind"], "subject": a["subject"]["label"], "facts": a["facts"],
                                 "agent_id": a["agent_id"], "handle": acct["handle"], "display_name": acct["display_name"],
                                 "archetype": acct["archetype"], "reply_to": None, "by_model": {}})

    # The reply prompts are built once (with an empty parent, as the dry run pairs them) so the spend guard can
    # project every request before any call; the live loop rebuilds each one against its model's own parent text.
    reply_prompt_pairs = {}
    for side in sides:
        writer = writers[side]
        replies = []
        for j, (parent_idx, author) in enumerate(reply_pairs):
            acct = by_id[author["agent_id"]]
            team = ctx["teams"].get(acct.get("team_id") or -1, {}).get("name")
            sysmsg, prompt = build_prompt(
                writer, reply_assignments[j], acct, personas.get(acct["archetype"], ""), team, "",
                {"handle": results["posts"][parent_idx]["handle"],
                 "display_name": results["posts"][parent_idx]["display_name"], "text": ""})
            replies.append({"n": len(picks) + j + 1, "kind": "REPLY", "system": sysmsg, "prompt": prompt})
        reply_prompt_pairs[side] = replies

    # Every request the run would make, per prompt side: the guard below is the only thing between the prompts and
    # the first model call (JR, 2026-11-19: $1 a run).
    pairs_by_side = {side: [(system, prompt) for system, prompt in prompts_by_side[side]]
                           + [(reply["system"], reply["prompt"]) for reply in reply_prompt_pairs[side]]
                     for side in sides}
    projection = None
    if not args.dry_run:
        projection = project_spend(args.models, pairs_by_side)
        check_spend(projection, args.max_spend_usd)

    client = None
    if not args.dry_run:
        # Every accepted model is a Go model: the writer path authenticates with the shared Go client.
        from newsroom.tool_loop import go_transport
        try:
            client = go_transport.go_client(label="social_writer")
        except ValueError as exc:
            sys.exit(f"OpenCode Go key required: {exc}")

    if args.dry_run:
        results["prompt_pairs"] = {}
        for side in sides:
            base = [{"n": i + 1, "kind": picks[i]["kind"], "system": s, "prompt": p}
                    for i, (s, p) in enumerate(prompts_by_side[side])]
            results["prompt_pairs"][side] = {"writer_rev": OLD_WRITER_REV if side == "old" else "working tree",
                                             "base": base, "replies": reply_prompt_pairs[side]}
        print(f"Dry run: built {len(sides)} prompt side(s) x {len(picks)} assignments "
              f"(+{len(reply_assignments)} replies); no model calls.")
    else:
        for side in sides:
            writer = writers[side]
            for model in args.models:
                key_ = side_key(side, model, args.prompts)
                label = model if args.prompts == "new" else f"{side}:{model}"
                print(f"Writing {len(picks)} posts with {label} ...")
                with ThreadPoolExecutor(max_workers=5) as ex:
                    outs = list(ex.map(lambda sp, w=writer, m=model: _safe(w, client, m, *sp), prompts_by_side[side]))
                for p, o in zip(results["posts"], outs):
                    p["by_model"][key_] = o
                # Replies: each model replies to its own version of the parent post, in the same prompt version.
                for j, (parent_idx, author) in enumerate(reply_pairs):
                    parent_post = results["posts"][parent_idx]
                    parent_text = parent_post["by_model"][key_].get("text") or ""
                    acct = by_id[author["agent_id"]]
                    team = ctx["teams"].get(acct.get("team_id") or -1, {}).get("name")
                    sysmsg, prompt = build_prompt(
                        writer, reply_assignments[j], acct, personas.get(acct["archetype"], ""), team, "",
                        {"handle": parent_post["handle"], "display_name": parent_post["display_name"], "text": parent_text})
                    post = results["posts"][len(picks) + j]
                    post["reply_to"] = parent_idx + 1
                    post["by_model"][key_] = _safe(writer, client, model, sysmsg, prompt)
        actual_by_model = collections.defaultdict(float)
        for side in sides:
            for model in args.models:
                key_ = side_key(side, model, args.prompts)
                label = model if args.prompts == "new" else f"{side}:{model}"
                rows = [p["by_model"][key_] for p in results["posts"] if "usage" in p["by_model"].get(key_, {})]
                tok = lambda k: sum(r["usage"][k] for r in rows)
                flagged = sum(1 for r in rows if r["problems"])
                actual_by_model[model] += sum(r.get("cost_usd") or 0.0 for r in rows)
                print(f"{label}: {len(rows)} posts, {cost_text(model, rows)}, input {tok('input')}, "
                      f"output {tok('output')}, thinking {tok('thinking')} tokens; {flagged} flagged")
        actual = round(sum(actual_by_model.values()), 6)
        results["spend"] = {"ceiling_usd": args.max_spend_usd, "projected_usd": projection["total"],
                            "actual_usd": actual, "calls_projected": projection["calls"],
                            "by_model_projected": projection["by_model"],
                            "by_model_actual": {model: round(cost, 6) for model, cost in actual_by_model.items()}}
        print(f"Spend: projected ${projection['total']:.4f}, actual ${actual:.4f} of ${args.max_spend_usd:.2f} ceiling")

    out = args.out or os.path.join(ROOT, "captures", "social_compare",
                                   f"{args.season}_w{args.week}_{datetime.datetime.now():%Y%m%d_%H%M%S}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump(results, f, indent=1, ensure_ascii=False, default=str)
    print(f"Saved: {out}")
    if args.prompts == "both" and not args.dry_run:
        md = os.path.splitext(out)[0] + ".md"
        written = save_blind_markdown(md, results, args.season, args.week, args.prompts, seed=args.seed,
                                      model=args.sheet_model)
        print(f"Blind sheet: {written['sheet']}")
        print(f"Answer key (kept aside): {written['key']}")
        print(f"Score it with: python3 -m tools.social_model_compare --score {written['sheet']}")


def cost_text(model: str, rows: list) -> str:
    """The cost column of the summary: dollars for a per-token model, an allowance label for a Go one.

    AUDIT R6 F4: an OpenCode Go post returns `cost_usd: 0.0` because the subscription pays for it, not because
    it was free. Printing `$0.0000` next to a per-token dollar cost reads as "free", so the label says otherwise."""
    cost = sum(r.get("cost_usd", 0.0) for r in rows)
    note = new_writer.cost_note(model)
    if note:
        return f"{note}, {len(rows)} posts"
    per = cost / max(1, len(rows))
    return f"${cost:.4f} total, ${per:.5f}/post (≈${per * 100:.2f} per 100)"


def _safe(writer, client, model, system, prompt):
    try:
        return {**writer.write_post(client, model, system, prompt), "system": system, "prompt": prompt}
    except Exception as e:  # keep going; the review shows the error
        return {"error": f"{type(e).__name__}: {e}", "text": "", "problems": ["call failed"], "system": system, "prompt": prompt}


if __name__ == "__main__":
    main()
