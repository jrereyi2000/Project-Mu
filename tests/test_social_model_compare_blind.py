"""The blind A/B sheet and its --score reader (AGENT_WIRE_VOICE_PLAN §2.6, social_model_compare).

No database and no model call: a saved comparison JSON stands in for a real run, exactly the artefact
`--prompts both` writes, and the sheet is generated from it with `--sheet-from`."""
import json

import pytest

from tools import social_model_compare as SMC


def results_json(season=2035, week=9, models=("m",), prompts="both", posts=4):
    """The shape a real `--prompts both` run saves: per post, one reading per side and model."""
    kinds = ["REACTION", "PICKS", "REACTION", "PREVIEW", "BEAT", "MEME", "SHARE", "STANDINGS"]
    out = []
    for n in range(1, posts + 1):
        by_model = {}
        for model in models:
            for side in ("old", "new"):
                by_model[f"{side}:{model}"] = {"text": f"{side} text {n}", "usage": {}}
        out.append({"n": n, "kind": kinds[(n - 1) % len(kinds)], "subject": f"subject {n}", "facts": {},
                    "agent_id": "A", "handle": "a", "display_name": "A", "archetype": "DIE_HARD_FAN",
                    "reply_to": None, "by_model": by_model})
    return {"season": season, "week": week, "models": list(models), "memory": True, "prompts": prompts,
            "dry_run": False, "created": "2026-11-18T00:00:00", "posts": out}


class TestBlindLayout:
    def test_each_post_has_both_sides_once(self):
        layout = SMC.blind_layout(2035, 9, 20, seed=7)
        assert sorted(layout) == list(range(1, 21))
        assert all(sorted(sides.values()) == ["new", "old"] for sides in layout.values())

    def test_the_same_seed_gives_the_same_layout(self):
        assert SMC.blind_layout(2035, 9, 20, seed=7) == SMC.blind_layout(2035, 9, 20, seed=7)

    def test_a_different_seed_gives_a_different_layout(self):
        assert SMC.blind_layout(2035, 9, 20, seed=7) != SMC.blind_layout(2035, 9, 20, seed=8)

    def test_the_default_seed_is_the_week(self):
        assert SMC.blind_layout(2035, 9, 20) == SMC.blind_layout(2035, 9, 20, seed="2035-9")
        assert SMC.blind_layout(2035, 9, 20) != SMC.blind_layout(2035, 10, 20)

    def test_the_order_actually_varies_across_posts(self):
        sides = {sides["A"] for sides in SMC.blind_layout(2035, 9, 20, seed=7).values()}
        assert sides == {"old", "new"}


class TestBlindSheet:
    def test_sheet_and_key_are_written_and_the_key_is_aside(self, tmp_path):
        path = tmp_path / "2035_w9_blind.md"
        written = SMC.save_blind_markdown(str(path), results_json(), 2035, 9, "both", seed=7)
        sheet = path.read_text()
        key = json.loads((tmp_path / "2035_w9_blind_key.json").read_text())
        assert written["key"] == str(tmp_path / "2035_w9_blind_key.json")
        assert "| # | model · kind | A | B |" in sheet
        assert "| 1 | REACTION · m | old text 1 | new text 1 |" in sheet \
            or "| 1 | REACTION · m | new text 1 | old text 1 |" in sheet
        assert "## Scores" in sheet and "| 1 |  |  |" in sheet
        assert "old text" in sheet and "new text" in sheet      # the readings are visible...
        assert key["layout"] == {str(n): sides for n, sides in written["layout"].items()}
        assert key["seed"] == "7" and key["prompts"] == "both"
        assert key["posts"]["1"]["kind"] == "REACTION"

    def test_the_same_seed_writes_the_same_sheet(self, tmp_path):
        one, two = tmp_path / "one.md", tmp_path / "two.md"
        SMC.save_blind_markdown(str(one), results_json(), 2035, 9, "both", seed=7)
        SMC.save_blind_markdown(str(two), results_json(), 2035, 9, "both", seed=7)
        # the prose names each sheet's own key and --score command, so compare the readings and scores
        rows = lambda text: [ln for ln in text.splitlines() if ln.startswith("|")]
        assert rows(one.read_text()) == rows(two.read_text())
        assert rows(one.read_text())[2:6] == [
            "| 1 | REACTION · m | new text 1 | old text 1 |",
            "| 2 | PICKS · m | old text 2 | new text 2 |",
            "| 3 | REACTION · m | new text 3 | old text 3 |",
            "| 4 | PREVIEW · m | old text 4 | new text 4 |",
        ]

    def test_a_line_break_and_a_pipe_stay_in_their_cell(self, tmp_path):
        results = results_json(posts=1)
        results["posts"][0]["by_model"]["old:m"]["text"] = "line one | line\ntwo"
        results["posts"][0]["by_model"]["new:m"]["text"] = "new"
        path = tmp_path / "sheet.md"
        SMC.save_blind_markdown(str(path), results, 2035, 9, "both", seed=7)
        row = next(line for line in path.read_text().splitlines() if line.startswith("| 1 | REACTION"))
        assert "\\| line<br>two" in row

    def test_one_model_per_sheet(self, tmp_path):
        results = results_json(models=("m1", "m2"))
        path = tmp_path / "sheet.md"
        SMC.save_blind_markdown(str(path), results, 2035, 9, "both", seed=7)
        rows = [ln for ln in path.read_text().splitlines() if ln.startswith("| 1 |")]
        assert any("m1" in row for row in rows) and not any("m2" in row for row in rows)
        other = tmp_path / "m2.md"
        SMC.save_blind_markdown(str(other), results, 2035, 9, "both", seed=7, model="m2")
        assert any("m2" in ln for ln in other.read_text().splitlines() if ln.startswith("| 1 |"))
        assert json.loads((tmp_path / "m2_key.json").read_text())["models"] == ["m2"]

    def test_sheet_from_a_saved_run_makes_no_call_and_no_db(self, tmp_path):
        saved = tmp_path / "2035_w9_20261118.json"
        saved.write_text(json.dumps(results_json()))
        written = SMC.sheet_from_results(str(saved), seed=7)
        assert written["sheet"] == str(tmp_path / "2035_w9_20261118_blind.md")
        assert (tmp_path / "2035_w9_20261118_blind.md").exists()
        assert (tmp_path / "2035_w9_20261118_blind_key.json").exists()

    def test_a_one_sided_run_is_refused(self, tmp_path):
        saved = tmp_path / "new_only.json"
        saved.write_text(json.dumps(results_json(prompts="new")))
        with pytest.raises(SystemExit, match="needs 'both'"):
            SMC.sheet_from_results(str(saved))

    def test_a_dry_run_json_has_no_posts_to_read(self, tmp_path):
        saved = tmp_path / "dry.json"
        data = results_json()
        data["posts"] = []
        data["dry_run"] = True
        saved.write_text(json.dumps(data))
        with pytest.raises(SystemExit, match="run the comparison for real"):
            SMC.sheet_from_results(str(saved))

    def test_a_dry_run_json_with_posts_and_no_readings_is_refused(self, tmp_path):
        """The audit's MED: a saved dry run has posts, so the posts check alone let it through with empty cells."""
        saved = tmp_path / "dry_posts.json"
        data = results_json()                       # posts ARE present...
        data["dry_run"] = True
        for post in data["posts"]:
            post["by_model"] = {}                   # ...but no side was ever read
        saved.write_text(json.dumps(data))
        with pytest.raises(SystemExit) as exc:
            SMC.sheet_from_results(str(saved))
        message = str(exc.value)
        assert "--dry-run" in message and "real run" in message

    def test_an_unknown_sheet_model_is_refused(self, tmp_path):
        saved = tmp_path / "run.json"
        saved.write_text(json.dumps(results_json(models=("m1",))))
        with pytest.raises(SystemExit, match="not one of this run's models"):
            SMC.sheet_from_results(str(saved), model="m2")


class TestIncompletePairs:
    """The audit's MED: an unread side produced a blank cell that could be voted on as if it were a pair."""

    def partial(self, posts=2):
        results = results_json(posts=posts)
        results["posts"][1]["by_model"]["new:m"] = {"error": "RuntimeError: boom", "text": ""}
        return results

    def test_an_incomplete_pair_gets_no_row_no_score_row_and_is_counted(self, tmp_path):
        path = tmp_path / "sheet.md"
        written = SMC.save_blind_markdown(str(path), self.partial(), 2035, 9, "both", seed=7)
        assert written["pairs"] == 1 and written["incomplete"] == 1
        sheet = path.read_text()
        assert "1 pair(s) omitted: no reading on one side" in sheet
        assert not any(line.startswith("| 2 |") for line in sheet.splitlines())
        key = json.loads((tmp_path / "sheet_key.json").read_text())
        assert sorted(key["layout"]) == ["1"] and sorted(key["posts"]) == ["1"]

    def test_a_hand_added_vote_for_an_omitted_pair_is_unknown_and_decides_nothing(self, tmp_path):
        path = tmp_path / "sheet.md"
        SMC.save_blind_markdown(str(path), self.partial(), 2035, 9, "both", seed=7)
        path.write_text(path.read_text() + "\n| 2 | A | read it anyway |\n")
        result = SMC.score_sheet(str(path))
        assert result["pairs"] == 1
        assert result["unknown_numbers"] == [2]
        assert result["decided"] == 0
        assert result["counts"]["unread"] == 1

    def test_a_sheet_with_no_complete_pair_is_refused_not_written(self, tmp_path):
        results = results_json(posts=2)
        for post in results["posts"]:
            post["by_model"] = {}
        path = tmp_path / "empty.md"
        with pytest.raises(SystemExit, match="no complete pair"):
            SMC.save_blind_markdown(str(path), results, 2035, 9, "both", seed=7)
        assert not path.exists()

    def test_a_vote_with_an_escaped_pipe_in_its_note_tallies_once(self, tmp_path):
        path = tmp_path / "sheet.md"
        written = SMC.save_blind_markdown(str(path), results_json(posts=1), 2035, 9, "both", seed=7)
        path.write_text(path.read_text().replace("| 1 |  |  |", r"| 1 | A | left \| right |"))
        result = SMC.score_sheet(str(path))
        expected = written["layout"][1]["A"]
        assert result["decided"] == 1
        assert result["counts"][expected] == 1
        assert result["counts"]["unread"] == 0


class TestScoreTablePipes:
    def test_parse_score_table_keeps_escaped_and_raw_pipe_notes(self):
        text = ("| # | winner | note |\n|---|---|---|\n"
                "| 1 | A | left \\| right |\n"          # escaped pipe in the note
                "| 2 | b | raw | pipe |\n"               # raw, unescaped pipes in the note
                "| 3 | tie | plain |\n"
                "| 4 |  | blank |\n")
        assert SMC.parse_score_table(text) == {1: "A", 2: "B", 3: "tie"}
        # a reading row has four cells and its second is the model label, never a winner
        assert SMC.parse_score_table("| # | model · kind | A | B |\n|---|---|---|---|\n"
                                     "| 1 | REACTION · a | some text | other text |\n") == {}


class TestScoreSheet:
    def fill(self, path, winners):
        text = path.read_text()
        for n, winner in winners.items():
            old = f"| {n} |  |  |"
            assert old in text
            text = text.replace(old, f"| {n} | {winner} |  |")
        path.write_text(text)

    def test_parse_score_table(self):
        text = ("| # | model · kind | A | B |\n|---|---|---|---|\n| 1 | REACTION | x | y |\n"
                "## Scores\n\n| # | winner | note |\n|---|---|---|\n| 1 | b | |\n| 2 | A | |\n"
                "| 3 | tie | |\n| 4 |  | |\n| 5 | skip | |\n")
        assert SMC.parse_score_table(text) == {1: "B", 2: "A", 3: "tie"}

    def test_the_tally_reads_the_key_both_ways(self, tmp_path):
        path = tmp_path / "sheet.md"
        written = SMC.save_blind_markdown(str(path), results_json(), 2035, 9, "both", seed=7)
        layout = written["layout"]
        # make A the winner everywhere: the tally must then follow the key's per-post mapping
        self.fill(path, {n: "A" for n in layout})
        result = SMC.score_sheet(str(path))
        a_versions = [sides["A"] for sides in layout.values()]
        assert result["counts"]["old"] == a_versions.count("old")
        assert result["counts"]["new"] == a_versions.count("new")
        assert result["decided"] == 4

    def test_ties_unread_and_by_kind(self, tmp_path):
        path = tmp_path / "sheet.md"
        written = SMC.save_blind_markdown(str(path), results_json(), 2035, 9, "both", seed=7)
        layout = written["layout"]
        winners = {1: "A", 2: "B", 3: "tie"}
        self.fill(path, winners)
        result = SMC.score_sheet(str(path))
        assert result["counts"] == {"old": sum(layout[n][winners[n]] == "old" for n in (1, 2)),
                                    "new": sum(layout[n][winners[n]] == "new" for n in (1, 2)),
                                    "tie": 1, "unread": 1}
        assert result["decided"] == 2
        assert result["by_kind"]["REACTION"]["tie"] == 1                       # post 3 (REACTION)
        assert result["by_kind"]["PREVIEW"]["unread"] == 1                     # post 4 (PREVIEW)
        assert result["new_share_of_decided"] == pytest.approx(
            sum(layout[n][winners[n]] == "new" for n in (1, 2)) / 2)

    def test_a_score_row_with_no_pair_in_the_key_is_named(self, tmp_path):
        path = tmp_path / "sheet.md"
        SMC.save_blind_markdown(str(path), results_json(), 2035, 9, "both", seed=7)
        path.write_text(path.read_text() + "\n| 99 | A | stray |\n")
        result = SMC.score_sheet(str(path))
        assert result["unknown_numbers"] == [99]

    def test_a_missing_key_is_an_error_not_a_guess(self, tmp_path):
        path = tmp_path / "lonely.md"
        path.write_text("| # | winner | note |\n|---|---|---|\n| 1 | A | |\n")
        with pytest.raises(FileNotFoundError, match="no answer key"):
            SMC.score_sheet(str(path))

    def test_the_cli_scores_without_a_database_or_a_model(self, tmp_path, capsys):
        path = tmp_path / "sheet.md"
        SMC.save_blind_markdown(str(path), results_json(), 2035, 9, "both", seed=7)
        self.fill(path, {1: "A", 2: "B", 3: "tie", 4: "A"})
        out = tmp_path / "reads.json"
        SMC.main(["--score", str(path), "--score-out", str(out)])
        text = capsys.readouterr().out
        assert "Blind read — season 2035 week 9, 4 pairs (seed 7)" in text
        assert "new share of the 3 decided reads" in text
        tally = json.loads(out.read_text())
        assert tally["pairs"] == 4 and tally["counts"]["tie"] == 1
