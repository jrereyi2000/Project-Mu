"""Consistency checks between the Editorial Desk's writer names and the persona/curatorial configs. No database required.

Run: python3 -m unittest tests.test_writer_config
"""
import ast
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(ROOT, "newsroom", "config")


def load(name, key=None):
    with open(os.path.join(CONFIG_DIR, name)) as f:
        data = json.load(f)
    return data[key] if key else data


def dispatcher_literal(name):
    """Reads a module-level literal from swarm_dispatcher.py without importing it (no psycopg needed)."""
    with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise KeyError(name)


def persona_text(p: dict) -> str:
    """A persona's prose (voice, views, signatures, want, fear, format habits), one line each."""
    lines = [p.get("voice", ""), p.get("want", ""), p.get("fear", "")]
    lines += [v["text"] for v in p.get("views", [])] + [s["text"] for s in p.get("signatures", [])]
    lines += list(p.get("formats", {}).values())
    return "\n".join(lines)


class WriterConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.personas = load("agent_personas.json", "archetypes")
        cls.curatorial = load("curatorial_autonomy_directives.json")
        cls.writer_structures = load("article_structure_directives.json")
        cls.article_types = load("article_types.json", "article_types")
        cls.pools = dispatcher_literal("REGULAR_SEASON_FEATURE_POOLS")
        cls.aliases = dispatcher_literal("WRITER_ARCHETYPE_ALIASES")

    def columnists(self):
        return {c for phase in self.pools.values() for c in phase["columnists"]}

    def test_every_article_writer_has_a_persona(self):
        for at_id, info in self.article_types.items():
            for writer in info.get("allowed_writers", []):
                self.assertIn(writer, self.personas, f"{at_id} allows {writer}, which has no persona")

    def test_article_writers_have_article_habits(self):
        """A national writer who writes articles has ARTICLE habits in its persona's formats
        (FANTASY_* articles use fantasy_writers.json instead)."""
        writers = {w for at_id, info in self.article_types.items() if not at_id.startswith("FANTASY_")
                   for w in info.get("allowed_writers", [])} | self.columnists()
        for w in sorted(writers - {"LOCAL_BEAT_REPORTER"}):
            self.assertIn("ARTICLE", self.personas.get(w, {}).get("formats", {}), f"{w} writes articles but has no ARTICLE habits")

    def test_every_rotating_columnist_has_a_persona_and_curatorial_directive(self):
        for writer in self.columnists():
            self.assertIn(writer, self.personas, f"columnist {writer} has no persona")
            self.assertIn(writer, self.curatorial, f"columnist {writer} has no curatorial directive")

    def test_rotating_columnists_can_write_opinion_columns(self):
        allowed = set(self.article_types["NATIONAL_OPINION_COLUMN"]["allowed_writers"])
        self.assertLessEqual(self.columnists(), allowed)

    def test_no_aliases_in_config(self):
        used = self.columnists() | {w for i in self.article_types.values() for w in i.get("allowed_writers", [])}
        self.assertFalse(used & set(self.aliases), f"use canonical archetypes, not aliases: {used & set(self.aliases)}")

    def test_aliases_point_at_real_personas(self):
        for alias, canonical in self.aliases.items():
            self.assertIn(canonical, self.personas, alias)

    def test_types_without_their_own_structure_have_one_per_writer(self):
        # Article types with no structure_directive fall back to the writer's column format.
        for at_id, info in self.article_types.items():
            if info.get("structure_directive"):
                continue
            for writer in info.get("allowed_writers", []):
                self.assertTrue(self.writer_structures.get(writer, "").strip(),
                                f"{at_id} has no structure of its own and {writer} has no column format")

    def test_no_injury_asks_in_beat_or_preview_configs(self):
        # The league has no injury data; these prompts must not ask for it.
        for at_id in ("LOCAL_POSTGAME_REPORT_CARD", "LOCAL_MATCHUP_PRIMER", "LOCAL_PLAYER_SPOTLIGHT",
                      "LOCAL_SEASON_PROGRESS_REPORT", "SLATE_LOOKAHEAD_PREDICTIONS"):
            info = self.article_types[at_id]
            text = " ".join(str(info.get(f) or "") for f in ("directive", "curatorial_autonomy", "structure_directive",
                                                              "example_prompt_hook", "data_queried"))
            self.assertNotIn("injur", text.lower(), at_id)

    def test_power_rankings_header_matches_continuity_block(self):
        st = self.article_types["POWER_RANKINGS"]["structure_directive"]
        self.assertIn("## [Rank]. [City] [Team] ([W-L]) (Previous: N | Change: ±N)", st)
        self.assertNotIn("Rise:", st)

    def test_awards_cover_offensive_and_defensive_races(self):
        """MVP, OPOY, OROY, DPOY and DROY in the weekly tracker and both postseason overrides (JR, Oct 14)."""
        info = self.article_types["AWARDS_TRACKER"]
        overrides = {o["override_name"]: o for o in load("playoff_overrides.json", "playoff_overrides")["AWARDS_TRACKER"]}
        texts = {"TRACKER": info["structure_directive"] + info["curatorial_autonomy"],
                 "FINALISTS": overrides["AWARDS_FINALISTS"]["structure_directive_override"]
                              + overrides["AWARDS_FINALISTS"]["curatorial_autonomy_override"],
                 "WINNERS": overrides["AWARDS_WINNERS"]["structure_directive_override"]
                            + overrides["AWARDS_WINNERS"]["curatorial_autonomy_override"]}
        for name, text in texts.items():
            for phrase in ("Offensive Rookie", "Defensive Player of the Year", "Defensive Rookie",
                           "get_defense_special_teams_leaders", "rookies_only=True", "not zeros"):
                self.assertIn(phrase, text, f"{name}: {phrase}")
        self.assertNotIn("after the defensive breakdown", info["structure_directive"])  # the old contradiction
        self.assertIn("six winners", overrides["AWARDS_WINNERS"]["structure_directive_override"])  # + Coach of the Year

    def test_awards_tracker_covers_coach_of_the_year(self):
        info = self.article_types["AWARDS_TRACKER"]
        for key in ("focus", "structure_directive", "curatorial_autonomy", "directive", "example_prompt_hook"):
            self.assertIn("Coach of the Year", info[key], key)
        self.assertIn("get_coach_of_the_year_race", info["structure_directive"])
        overrides = {o["override_name"]: o for o in load("playoff_overrides.json", "playoff_overrides")["AWARDS_TRACKER"]}
        for name in ("AWARDS_FINALISTS", "AWARDS_WINNERS"):
            o = overrides[name]
            for key in ("directive_override", "curatorial_autonomy_override", "structure_directive_override"):
                self.assertIn("Coach of the Year", o[key], f"{name} {key}")
            self.assertIn("get_coach_of_the_year_race", o["curatorial_autonomy_override"], name)

    def test_coach_profile_is_registered_and_hooked_up(self):
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            src = f.read()
        self.assertGreaterEqual(src.count("get_coach_profile"), 5)  # import, tool list, both research blocks
        self.assertEqual(src.count("COACHING TENDENCIES:"), 2)       # national and beat research blocks
        self.assertIn("Never turn a tier into a percentage", src)
        self.assertEqual(src.count("Man coverage is the staff's real-world philosophy"), 2)
        self.assertEqual(src.count("There is no blitz data"), 2)
        self.assertIn("measured from this league's results", src)
        self.assertNotIn("Scheme talk (coverage shells, fronts, blitz looks) is your read of the numbers", src)
        for name in ("PLAYOFF_AUTOPSY", "FRANCHISE_STATE_OF_THE_UNION", "LOCAL_SEASON_PROGRESS_REPORT",
                     "SINGLE_GAME_SCHEMATIC_AUTOPSY", "QUARTERBACK_DUEL_TAPE_BREAKDOWN",
                     "SUPER_BOWL_COMPREHENSIVE_PREVIEW", "SLATE_LOOKAHEAD_PREDICTIONS", "LOCAL_MATCHUP_PRIMER",
                     "SUPER_BOWL_HISTORICAL_STAKES"):
            text = self.article_types[name]["curatorial_autonomy"]
            self.assertIn("COACHING DATA:", text, name)
            self.assertIn("never turn them into percentages", text, name)
        overrides = load("playoff_overrides.json", "playoff_overrides")
        for name in ("SINGLE_GAME_SCHEMATIC_AUTOPSY", "SLATE_LOOKAHEAD_PREDICTIONS"):
            for o in overrides[name]:
                self.assertIn("coaching_matchup", o["curatorial_autonomy_override"], o["override_name"])

    def test_contract_tools_are_registered_and_hooked_up(self):
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            src = f.read()
        for name in ("get_team_cap_sheet", "get_player_contract", "get_league_transactions"):
            self.assertIn(f"            {name},", src)       # registered as a writer tool
            self.assertGreaterEqual(src.count(f"`{name}`"), 2, name)  # named in both research blocks
        self.assertEqual(src.count("CONTRACT FACTS RULE:"), 2)
        self.assertEqual(src.count("most articles carry no cap numbers"), 2)
        self.assertEqual(src.count("hedge it in prose"), 2)

    def test_cap_and_move_lines_name_their_tools(self):
        cap = {"FRANCHISE_STATE_OF_THE_UNION": "get_team_cap_sheet", "SEASON_PROGRESS_AUDIT": "get_team_cap_sheet",
               "PLAYOFF_AUTOPSY": "get_team_cap_sheet", "SUPER_BOWL_RUNNER_UP_POSTMORTEM": "get_team_cap_sheet",
               "FRANCHISE_ARCHITECTURE_BLUEPRINT": "get_team_cap_sheet", "DRAFT_BLUEPRINT_ROSTER_AUDIT": "get_team_cap_sheet",
               "PLAYER_DEEP_PROFILE": "get_player_contract", "LOCAL_SEASON_PROGRESS_REPORT": "get_team_cap_sheet",
               "LOCAL_PLAYER_SPOTLIGHT": "get_player_contract"}
        for name, tool in cap.items():
            info = self.article_types[name]
            self.assertIn("CAP DATA:", info["curatorial_autonomy"], name)
            self.assertIn(tool, info["curatorial_autonomy"], name)
            self.assertIn(tool, " ".join(info["data_queried"]), name)
            self.assertIn("Only when it bears on the story", info["curatorial_autonomy"], name)
        for name in ("POWER_RANKINGS", "SEASON_PROGRESS_AUDIT", "LOCAL_MATCHUP_PRIMER", "LOCAL_POSTGAME_REPORT_CARD"):
            info = self.article_types[name]
            self.assertIn("ROSTER MOVES:", info["curatorial_autonomy"], name)
            self.assertIn("get_league_transactions", " ".join(info["data_queried"]), name)
            self.assertIn("Never invent a move", info["curatorial_autonomy"], name)
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            src = f.read()
        self.assertIn('brief["league_transactions"]', src)
        self.assertIn('brief_for_agent["team_transactions"]', src)

    def test_playoff_autopsy_audits_the_coaching_staff(self):
        """The format brief keeps the coaching-staff accountability audit without a mandated numbered skeleton."""
        entry = self.article_types["PLAYOFF_AUTOPSY"]
        autonomy = entry["curatorial_autonomy"]
        for phrase in ("get_coach_profile", "Tenure:", "Playoff record with the team:", "Game management:",
                       "fourth-down", "red-zone", "third-down"):
            self.assertIn(phrase, autonomy)
        structure = entry["structure_directive"]
        self.assertIn("get_coach_profile", structure)
        self.assertIn("get_team_efficiency_profile", structure)
        self.assertIn("no fixed numbered template", structure)
        self.assertNotIn("4. Coaching Staff Accountability & Seat Temperature:", structure)
        self.assertNotIn("1. The Scene of the Crash", structure)

    def test_player_splits_are_registered_and_hooked_up(self):
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            src = f.read()
        self.assertGreaterEqual(src.count("get_player_scheme_splits"), 4)  # import, tool list, both research blocks
        self.assertEqual(src.count("don't cite splits for that player"), 2)
        for name in ("LOCAL_PLAYER_SPOTLIGHT", "PLAYER_PROGRESS_REPORT", "QUARTERBACK_DUEL_TAPE_BREAKDOWN",
                     "LOCAL_MATCHUP_PRIMER", "FANTASY_START_SIT", "FANTASY_MATCHUP_EXPLOITS", "FANTASY_PLAYOFF_STREAMERS"):
            text = self.article_types[name]["curatorial_autonomy"]
            self.assertIn("SPLITS DATA:", text, name)
            self.assertIn("get_player_scheme_splits", text, name)

    def test_coach_of_the_year_tool_is_registered(self):
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            self.assertGreaterEqual(f.read().count("get_coach_of_the_year_race"), 3)  # import, tool list, guideline

    def test_hot_seat_audit_runs_week_19_slot_6(self):
        week_19 = dict(dispatcher_literal("POSTSEASON_EDITORIAL_SLATES")[19])
        self.assertEqual(week_19["Slot 6"], "COACHING_HOT_SEAT_AUDIT")
        self.assertEqual(week_19["Slot 7"], "FRANCHISE_STATE_OF_THE_UNION")
        info = self.article_types["COACHING_HOT_SEAT_AUDIT"]
        self.assertEqual(info["allowed_writers"], ["SANDO", "BARNWELL"])
        self.assertEqual(info["structure_source"], "article")
        queried = " ".join(info["data_queried"])
        for tool in ("Picks 1-18", "get_coach_of_the_year_race", "get_coach_profile"):
            self.assertIn(tool, queried)
        st = info["structure_directive"]
        self.assertIn("FORMAT BRIEF", st)
        self.assertNotIn("using these exact headers", st)
        self.assertNotIn("# The Black Monday Verdicts", st)
        for phrase in ("Firing Line", "On the Bubble", "Safe Seats", "descriptive headings of your own choosing"):
            self.assertIn(phrase, st)
        cur = info["curatorial_autonomy"]
        for phrase in ("get_draft_order", "get_coach_of_the_year_race", "COACHING DATA:", "never turn them into percentages"):
            self.assertIn(phrase, cur)
        self.assertNotIn("-1.5", cur)

    def test_roundtable_is_always_the_panel(self):
        self.assertEqual(self.article_types["SUPER_BOWL_ROUNDTABLE_CONSENSUS"]["allowed_writers"], ["ROUNDTABLE_PANEL"])

    def test_tweet_pool_excludes_article_only_voices(self):
        excluded = set(dispatcher_literal("TWEET_EXCLUDED_ARCHETYPES"))
        self.assertTrue({"ROUNDTABLE_PANEL", "SKIP_BAYLESS", "LOCAL_BEAT_REPORTER"} <= excluded)
        self.assertNotIn("SKIP_TWEET", excluded)  # Skip still tweets, once, through his tweet account

    def test_contract_asks_name_the_cap_tools(self):
        """Contracts and the cap are modelled (team management step 5, JR's R14): a type may ask for cap or contract
        content only if its data_queried or curatorial_autonomy names get_team_cap_sheet or get_player_contract.
        Personas still may not ask."""
        asks = ("contract-year", "contract year", "analyzing the salary cap", "salary cap", "cap space",
                "cap investment", "extension value", "to their contract", "cap pressures", "dead money",
                "cap figures", "cap numbers", "salary figures", "rookie reserve")
        for at_id, info in self.article_types.items():
            text = " ".join(str(v) for v in info.values()).lower()
            hits = [phrase for phrase in asks if phrase in text]
            if hits:
                named = " ".join(map(str, info.get("data_queried", []))) + info.get("curatorial_autonomy", "")
                self.assertTrue("get_team_cap_sheet" in named or "get_player_contract" in named,
                                f"{at_id} asks about {hits} without naming the cap tools")
        for name, persona in self.personas.items():
            text = persona_text(persona)
            for phrase in asks:
                self.assertNotIn(phrase, text.lower(), f"persona {name} asks about '{phrase}'")

    def test_rumor_and_trade_wording(self):
        """No directive lets a trade be reported unless it was executed; anything else is a rumor."""
        import re
        texts = {f"type {k}": " ".join(str(v) for v in info.values()) for k, info in self.article_types.items()}
        texts.update({f"persona {k}": persona_text(v) for k, v in self.personas.items()})
        social_matrix = ("docs", "done", "SOCIAL_MATRIX.md") if os.path.exists(os.path.join(ROOT, "docs", "done", "SOCIAL_MATRIX.md")) else ("docs", "SOCIAL_MATRIX.md")
        for rel in (("newsroom", "swarm_dispatcher.py"), ("newsroom", "social_writer.py"), ("docs", "EDITORIAL_MATRIX.md"),
                    social_matrix):
            with open(os.path.join(ROOT, *rel)) as f:
                texts[rel[-1]] = f.read()
        for name, text in texts.items():
            for sentence in re.split(r"(?<=[.!?])\s+|\n|;", text):
                if re.search(r"\btrades?\b", sentence, re.I) and re.search(
                        r"\b(report(ed)?|as fact|done|completed|confirmed)\b", sentence, re.I):
                    self.assertRegex(sentence, r"(?i)executed|never|rumou?r|\bnot\b|\bno\b",
                                     f"{name}: {sentence.strip()[:160]}")
        with open(os.path.join(ROOT, "docs", "EDITORIAL_MATRIX.md")) as f:
            self.assertIn("a trade is reported as done only when it was executed", f.read())

    def test_historical_comparisons_are_optional(self):
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            src = f.read()
        self.assertIn("HISTORICAL COMPARISONS (OPTIONAL)", src)
        self.assertNotIn("State the historical comparison explicitly", src)

    def test_top_100_counts_down_and_ends_on_number_one(self):
        info = self.article_types["NFL_TOP_100_HIERARCHY"]
        text = " ".join(str(info[f]) for f in ("directive", "structure_directive", "example_prompt_hook")).lower()
        self.assertIn("no. 100 to no. 1", text)
        self.assertIn("end the article with the no. 1 entry", text)
        self.assertNotIn("### the snub", text)
        self.assertNotIn("dissect controversial snubs", text)

    def test_top_100_pool_is_rated_not_popular(self):
        cur = self.article_types["NFL_TOP_100_HIERARCHY"]["curatorial_autonomy"]
        self.assertIn("get_top_rated_players", cur)
        self.assertNotIn("get_top_popular_players", cur)
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            self.assertIn("            get_top_rated_players,", f.read())  # registered as a writer tool

    def test_week19_directives_use_defense_data_not_untracked_metrics(self):
        """Defense and special-teams stats are captured, but pressures, snaps and targets aren't (JR, Oct 14)."""
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            src = f.read()
        self.assertIn("            get_defense_special_teams_leaders,", src)  # registered as a writer tool
        self.assertIn("DEFENSIVE DATA", src)
        overrides = load("playoff_overrides.json", "playoff_overrides")
        texts = {
            "ALL_PRO": self.article_types["OFFICIAL_AP_ALL_PRO_ROSTER"]["curatorial_autonomy"],
            "PRIMER": self.article_types["LOCAL_MATCHUP_PRIMER"]["curatorial_autonomy"],
            "LOOKAHEAD": overrides["SLATE_LOOKAHEAD_PREDICTIONS"][0]["curatorial_autonomy_override"],
        }
        for name, text in texts.items():
            self.assertIn("get_defense_special_teams_leaders", text, name)
        self.assertNotIn("Third-down stop percentage", self.article_types["LOCAL_MATCHUP_PRIMER"]["structure_directive"])
        self.assertNotIn("2026 AP All-Pro", self.article_types["OFFICIAL_AP_ALL_PRO_ROSTER"]["structure_directive"])

    def test_situational_directives_use_recorded_team_stats(self):
        """Third downs, red zone and penalties come from the team stats; no down-and-distance or blitz splits."""
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            self.assertIn("team_situational", f.read())
        overrides = load("playoff_overrides.json", "playoff_overrides")
        texts = {k: self.article_types[k]["structure_directive"] for k in
                 ("SLATE_LOOKAHEAD_PREDICTIONS", "LOCAL_SEASON_PROGRESS_REPORT", "SUPER_BOWL_CONTENDER_BLUEPRINT",
                  "PLAYOFF_AUTOPSY", "QUARTERBACK_DUEL_TAPE_BREAKDOWN", "SUPER_BOWL_COMPREHENSIVE_PREVIEW")}
        texts["POSTGAME"] = self.article_types["LOCAL_POSTGAME_REPORT_CARD"]["curatorial_autonomy"]
        texts["AUTOPSY"] = self.article_types["SINGLE_GAME_SCHEMATIC_AUTOPSY"]["curatorial_autonomy"]
        texts["PRIMER"] = self.article_types["LOCAL_MATCHUP_PRIMER"]["curatorial_autonomy"]
        for key, i in (("SINGLE_GAME_SCHEMATIC_AUTOPSY", 0), ("SINGLE_GAME_SCHEMATIC_AUTOPSY", 1),
                       ("SLATE_LOOKAHEAD_PREDICTIONS", 0), ("SLATE_LOOKAHEAD_PREDICTIONS", 1)):
            texts[f"{key}[{i}]"] = overrides[key][i]["structure_directive_override"]
        for name, text in texts.items():
            self.assertIn("get_team_efficiency_profile", text, name)
        self.assertNotIn("conversion rates against blitz packages",
                         self.article_types["QUARTERBACK_DUEL_TAPE_BREAKDOWN"]["structure_directive"])

    def test_research_blocks_keep_playoff_stats_out_of_season_totals(self):
        """Season Stats are regular season only (JR, Oct 14): playoff numbers come from playoff box scores."""
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            src = f.read()
        self.assertEqual(src.count("cover the regular season only; playoff numbers come only from playoff box scores"), 2)
        self.assertIn("postseason_stats", src)

    def test_player_selection_directives_include_defense(self):
        """Spotlight, progress report and X-Factor can pick defenders and specialists from recorded stats (JR, Oct 14)."""
        for key in ("LOCAL_PLAYER_SPOTLIGHT", "PLAYER_PROGRESS_REPORT", "X_FACTOR_VOLATILITY_SPOTLIGHT"):
            info = self.article_types[key]
            text = info["curatorial_autonomy"] + info["structure_directive"]
            self.assertIn("get_defense_special_teams_leaders", info["curatorial_autonomy"], key)
            self.assertIn("not zeros", info["curatorial_autonomy"], key)
            for untracked in ("pressure rate creates", "target volume", "snap rate", "situational snap counts"):
                self.assertNotIn(untracked, text, f"{key}: {untracked}")
        curatorial = load("curatorial_autonomy_directives.json")
        structure = load("article_structure_directives.json")
        for writer in ("KIMES", "ACHO", "JOYNER"):
            self.assertIn("get_defense_special_teams_leaders", curatorial[writer], writer)
        self.assertIn("get_defense_special_teams_leaders", structure["ACHO"])

    def test_bayless_columns_use_his_article_persona(self):
        self.assertEqual(self.aliases.get("BAYLESS"), "SKIP_BAYLESS")
        self.assertIn("SKIP_BAYLESS", self.article_types["NATIONAL_OPINION_COLUMN"]["allowed_writers"])

    def test_mel_kiper_mock_draft_config(self):
        """Mel Kiper Jr. is configured for OFFSEASON_MOCK_DRAFT with a persona that has ARTICLE habits."""
        self.assertIn("MEL_KIPER", self.personas)
        self.assertIn("ARTICLE", self.personas["MEL_KIPER"]["formats"])
        mock_config = self.article_types["OFFSEASON_MOCK_DRAFT"]
        self.assertIn("MEL_KIPER", mock_config["allowed_writers"])
        self.assertIn("Round 1", mock_config["directive"])
        self.assertIn("get_mock_draft", mock_config["directive"])

    def test_mock_draft_is_picks_1_to_24_on_the_scouted_board(self):
        """Week 20's mock draft covers the 24 picks locked after the Wild Card round (handoff, Agent 3)."""
        mock_config = self.article_types["OFFSEASON_MOCK_DRAFT"]
        queried = " ".join(mock_config["data_queried"])
        for tool in ("get_draft_order", "get_mock_draft", "get_scouted_draft_board", "get_team_draft_needs"):
            self.assertIn(tool, queried)
            self.assertIn(tool, mock_config["curatorial_autonomy"])
        self.assertIn("1\u201324", mock_config["name"])
        self.assertIn("Picks 1\u201324", mock_config["structure_directive"])
        self.assertNotIn("1\u201332", mock_config["structure_directive"])
        self.assertIn("## [Pick Number]. [Team Name]: [Prospect Name], [Position], [School]", mock_config["structure_directive"])
        self.assertNotIn("get_draft_prospects", json.dumps(self.article_types))

    def test_draft_blueprint_uses_locked_picks_needs_and_the_scouted_board(self):
        """Week 21's roster audit cites locked picks 1-28, top needs and only real prospects (handoff, Agent 4)."""
        blueprint = self.article_types["DRAFT_BLUEPRINT_ROSTER_AUDIT"]
        queried = " ".join(blueprint["data_queried"])
        autonomy = blueprint["curatorial_autonomy"]
        for tool in ("get_draft_order", "get_team_draft_needs", "get_scouted_draft_board"):
            self.assertIn(tool, queried)
            self.assertIn(tool, autonomy)
        self.assertIn("picks 1–28", autonomy)
        for field in ("`locked`", "`selection_status`", "`position` filter"):
            self.assertIn(field, autonomy)
        # Internal selection thresholds stay in the desk/brief, not the prose instructions.
        for old_threshold in ("0.35", "Purgatory Penalty", "picks 12–20"):
            self.assertNotIn(old_threshold, autonomy)
        self.assertIn("Never invent a prospect", autonomy)
        self.assertIn("null", autonomy)
        structure = blueprint["structure_directive"]
        self.assertIn("exact locked pick number", structure)
        self.assertIn("top 3 positional needs", structure)
        self.assertIn("3–4 Featured Franchises", structure)

    def test_super_bowl_media_interview_audit_coach_milestones(self):
        """The media notebook is quote-led and uses ledger/press-transcript quotes only, with coach profiles."""
        info = self.article_types["SUPER_BOWL_MEDIA_INTERVIEW_AUDIT"]
        queried = " ".join(info.get("data_queried", []))
        self.assertIn("Career Postseason & Super Bowl Coaching Records (get_coach_profile)", queried)
        self.assertIn("get_coach_profile", queried)

        curatorial = info.get("curatorial_autonomy", "")
        self.assertIn("get_coach_profile", curatorial)
        for phrase in ("both head coaches", "career postseason records", "Super Bowl wins/losses", "tenure length"):
            self.assertIn(phrase.lower(), curatorial.lower())
        self.assertIn("quote-led", curatorial.lower())
        self.assertIn("no invented named or anonymous quotes", curatorial.lower())

        structure = info.get("structure_directive", "")
        self.assertIn("FORMAT BRIEF", structure)
        self.assertIn("verbatim quotes", structure.lower())
        self.assertIn("do not score who won the media week", structure.lower())
        self.assertNotIn("1. The Temperature Check", structure)
        self.assertNotIn("body-language psychology", structure)
        self.assertNotIn("psychological and narrative audit", structure.lower())

    def test_franchise_state_of_the_union_rookie_coach_alignment(self):
        """FRANCHISE_STATE_OF_THE_UNION includes draft order and mock draft tools in data_queried and Coach-Rookie Alignment Test."""
        config = self.article_types["FRANCHISE_STATE_OF_THE_UNION"]
        queried = " ".join(config["data_queried"])
        self.assertIn("Round 1 Draft Order (get_draft_order)", config["data_queried"])
        self.assertIn("Round 1 Mock Draft Simulation (get_mock_draft)", config["data_queried"])
        self.assertIn("get_draft_order", queried)
        self.assertIn("get_mock_draft", queried)

        curatorial = config["curatorial_autonomy"]
        self.assertIn("Coach-Rookie Alignment Test", curatorial)
        self.assertIn("get_draft_order", curatorial)
        self.assertIn("get_mock_draft", curatorial)
        self.assertIn("get_team_draft_needs", curatorial)
        self.assertIn("get_coach_profile", curatorial)
        self.assertIn("When analyzing early-lottery teams (Picks 1–5)", curatorial)
        self.assertIn("clean coaching break", curatorial)

    def test_super_bowl_comprehensive_preview_coaching_and_efficiency(self):
        """The Super Bowl preview brief covers coaching tendencies and situational efficiency without a mega-template."""
        sb_config = self.article_types["SUPER_BOWL_COMPREHENSIVE_PREVIEW"]
        queried = " ".join(sb_config["data_queried"])
        self.assertIn("get_matchup_edges", queried)
        self.assertIn("get_team_efficiency_profile", queried)

        curatorial = sb_config["curatorial_autonomy"]
        self.assertIn("coaching_matchup", curatorial)
        self.assertIn("get_matchup_edges", curatorial)
        self.assertIn("pass lean", curatorial)
        self.assertIn("fourth-down aggressiveness", curatorial)
        self.assertIn("defensive front", curatorial)
        self.assertIn("coverage tendency", curatorial)
        self.assertIn("get_team_efficiency_profile", curatorial)

        structure = sb_config["structure_directive"]
        self.assertIn("FORMAT BRIEF", structure)
        self.assertIn("pass lean", structure)
        self.assertIn("fourth-down aggressiveness", structure)
        self.assertIn("defensive front", structure)
        self.assertIn("coverage philosophy", structure)
        self.assertIn("red-zone touchdown conversion rates", structure)
        self.assertIn("third-down ranks", structure)
        self.assertIn("get_team_efficiency_profile", structure)
        self.assertNotIn("4. The Chess Match", structure)
        self.assertNotIn("mega-preview", structure.lower())

    def test_super_bowl_historical_stakes_config(self):
        """Week 22 Slot 8 legacy column: HC + QB legacy stakes (CHADIHA & SIMMONS), no metric names or #1 section."""
        self.assertIn("SUPER_BOWL_HISTORICAL_STAKES", self.article_types)
        info = self.article_types["SUPER_BOWL_HISTORICAL_STAKES"]
        self.assertEqual(sorted(info["allowed_writers"]), ["CHADIHA", "SIMMONS"])
        self.assertIn("Head-Coach Profile (get_coach_profile)", info["data_queried"])
        self.assertNotIn("S_all-time", " ".join(info["data_queried"]))
        self.assertNotIn("A_awards", " ".join(info["data_queried"]))
        self.assertNotIn("S_playoff", " ".join(info["data_queried"]))

        st = info["structure_directive"]
        self.assertIn("FORMAT BRIEF", st)
        self.assertIn("coach-quarterback tandems", st)
        self.assertIn("never use a top-level # section header", st)
        self.assertNotIn("# 1. The Historical Crucible", st)
        self.assertNotIn("## 2. Tandem A", st)
        self.assertNotIn("### 4. Hall of Fame", st)

        self.assertIn("get_coach_profile", info["curatorial_autonomy"])
        self.assertIn("COACHING DATA:", info["curatorial_autonomy"])
        self.assertIn("never turn them into percentages", info["curatorial_autonomy"])

        postseason_slates = dispatcher_literal("POSTSEASON_EDITORIAL_SLATES")
        w22_slots = dict(postseason_slates[22])
        self.assertEqual(w22_slots["Slot 8"], "SUPER_BOWL_HISTORICAL_STAKES")

    def test_progress_reports_query_draft_order_and_weigh_draft_capital(self):
        """LOCAL_SEASON_PROGRESS_REPORT and SEASON_PROGRESS_AUDIT query get_draft_order
        and weigh remaining schedule against projected draft capital in plain terms."""
        for key in ("LOCAL_SEASON_PROGRESS_REPORT", "SEASON_PROGRESS_AUDIT"):
            config = self.article_types[key]
            queried = " ".join(config["data_queried"])
            self.assertIn("get_draft_order", queried, f"{key} missing get_draft_order in data_queried")
            curatorial = config["curatorial_autonomy"]
            self.assertNotIn("Purgatory Penalty", curatorial, f"{key} still names an internal selection metric")
            self.assertIn("draft capital", curatorial, f"{key} missing draft capital weighing in curatorial_autonomy")


class PromptRealismTests(unittest.TestCase):
    """Track A prompt/config realism pass (HANDOFF M-5939): style guard, quotes/canon, no skeletons, quotas, metrics, cliches."""

    @classmethod
    def setUpClass(cls):
        cls.article_types = load("article_types.json", "article_types")
        cls.writer_structures = load("article_structure_directives.json")
        cls.curatorial = load("curatorial_autonomy_directives.json")
        cls.fantasy_writers = load("fantasy_writers.json")
        cls.overrides = load("playoff_overrides.json", "playoff_overrides")
        with open(os.path.join(ROOT, "newsroom", "swarm_dispatcher.py")) as f:
            cls.dispatcher_src = f.read()
        cls.config_files = ["article_types.json", "article_structure_directives.json",
                            "curatorial_autonomy_directives.json", "fantasy_writers.json",
                            "playoff_overrides.json"]
        cls.config_texts = {}
        for name in cls.config_files:
            with open(os.path.join(CONFIG_DIR, name)) as f:
                raw = f.read()
            if name.endswith(".json") and name != "article_types.json":
                data = json.loads(raw)
                texts = []

                def collect(x):
                    if isinstance(x, str):
                        texts.append(x)
                    elif isinstance(x, list):
                        for i in x:
                            collect(i)
                    elif isinstance(x, dict):
                        for i in x.values():
                            collect(i)
                collect(data)
                cls.config_texts[name] = "\n".join(texts)
            elif name == "article_types.json":
                texts = []
                for info in cls.article_types.values():
                    for k, v in info.items():
                        if k in ("allowed_writers", "writer_display_names", "structure_source"):
                            continue
                        if isinstance(v, str):
                            texts.append(v)
                        elif isinstance(v, list):
                            texts.extend(str(i) for i in v)
                cls.config_texts[name] = "\n".join(texts)
            else:
                cls.config_texts[name] = raw

    def _structure_directives(self):
        return [(k, v["structure_directive"]) for k, v in self.article_types.items() if v.get("structure_directive")]

    def _override_texts(self):
        return [(o["override_name"], f, o.get(f) or "")
                for entries in self.overrides.values() for o in entries
                for f in ("directive_override", "curatorial_autonomy_override", "structure_directive_override")]

    def test_jr_anti_ai_style_guard_is_in_the_shared_prompt(self):
        src = self.dispatcher_src
        self.assertIn("ANTI-AI STYLE GUARD:", src)
        self.assertIn("Do not overuse hyphens or em dashes", src)
        self.assertIn("No em-dash chains, no stacked hyphenated compounds; default to commas and periods", src)
        self.assertIn('Do not use the "It\'s not X, it\'s Y" or "not just X but Y" antithesis construction', src)
        self.assertIn('No boilerplate openings ("In a league where...", "Let\'s dive in")', src)
        self.assertIn('no generic summary endings ("At the end of the day", "In conclusion")', src)
        self.assertIn("no rule-of-three padding", src)
        self.assertIn('no "more than just"', src)
        self.assertIn("Vary sentence length and sentence openings", src)
        self.assertIn("use concrete verbs", src)

    def test_d54_quote_and_canon_rule_replaces_invented_texture(self):
        src = self.dispatcher_src
        self.assertIn("CANON, QUOTES & TEXTURE (D54):", src)
        self.assertIn("canonical quote ledger or press transcript", src)
        self.assertIn("`get_quotes`, `quote_ledger`, `press_conference`", src)
        self.assertIn("No invented named quotes", src)
        self.assertIn("Do not invent anonymous sources", src)
        self.assertIn("Do not invent snaps, play calls, pressures, coverages", src)
        self.assertIn("The game script and box score are the complete record", src)
        for old in ("invent the texture", "Anonymous colour", "free to invent",
                    "may be quoted as before", "Coordinators, players and team captains",
                    "GAME SCRIPTS ARE CANON", "QUOTE PROVENANCE & GROUNDEDNESS RULE",
                    "invent an anonymous quote", "must invent an anonymous"):
            self.assertNotIn(old, src)
            for name, text in self.config_texts.items():
                self.assertNotIn(old, text, f"{old} still in {name}")

    def test_film_and_tape_claims_are_removed(self):
        for name, text in self.config_texts.items():
            low = text.lower()
            for old in ("film room", "cover 3 match", "quarters, cover 1 robber",
                        "footwork, release point", "interior pass rush vs. center/guard",
                        "psychological and narrative audit", "film-charting observations"):
                self.assertNotIn(old, low, f"{old} still in {name}")
            if name != "article_structure_directives.json":
                pass
        self.assertIn("never claim to have charted coverages, pressures or mechanics", self.dispatcher_src)
        self.assertIn("Never say \"on film\" or \"the tape shows\"", self.dispatcher_src)
        self.assertIn("Never claim charted footwork", self.writer_structures["JOYNER"])

    def test_forced_numbered_skeletons_removed_across_types(self):
        for tid, st in self._structure_directives():
            self.assertNotRegex(st, r"(?m)^\s*1\.\s", f"{tid} still has a numbered section skeleton")
            self.assertIn("FORMAT BRIEF", st, tid)
        for name, text in self.writer_structures.items():
            self.assertNotRegex(text, r"(?m)^\s*1\.\s", f"{name} writer directive still has a numbered skeleton")
            self.assertIn("OPTIONAL FORMAT DEVICES", text, name)
        for oname, field, text in self._override_texts():
            self.assertNotRegex(text, r"(?m)^\s*1\.\s", f"{oname} {field} still has a numbered skeleton")

    def test_word_quotas_are_target_ranges_and_contradictions_fixed(self):
        for tid, st in self._structure_directives():
            self.assertNotIn("approx.", st, tid)
            self.assertNotRegex(st.lower(), r"at least \d[\d,]* words", f"{tid} still has a word floor")
        slate = self.article_types["SLATE_LOOKAHEAD_PREDICTIONS"]["structure_directive"]
        self.assertIn("900–1,400 words", slate)
        self.assertNotIn("2,000–2,500", slate)
        self.assertIn("15–45 word reason", slate)
        power = self.article_types["POWER_RANKINGS"]["structure_directive"]
        self.assertIn("1,200–1,800 words", power)
        self.assertNotIn("1,800–2,400", power)
        self.assertNotIn("exactly 3 to 4", power)
        for tid in ("FANTASY_START_SIT", "FANTASY_RANKINGS_TIERS", "FANTASY_WAIVER_WIRE"):
            st = self.article_types[tid]["structure_directive"]
            self.assertIn("table", st.lower(), tid)
        self.assertIn("compact table", self.article_types["FANTASY_START_SIT"]["structure_directive"].lower())
        self.assertIn("500–600 words of prose", self.article_types["FANTASY_RANKINGS_TIERS"]["structure_directive"])

    def test_internal_metrics_and_translation_table_removed_from_prompts(self):
        src = self.dispatcher_src
        for old in ("Instead of \"Offensive Pace (P)\"", "national cultural footprint",
                    "media gravity", "perennial All-Pro pedigree", "championship pedigree",
                    "Empty Calories Suppressor", "PROHIBITED INTERNAL METRIC SYMBOLS",
                    "tactical mandates"):
            self.assertNotIn(old.lower(), src.lower(), old)
        metrics = ("Pop_player", "Awards Equity", "Legacy Floor", "Base Market Gravity",
                   "Market Gravity", "SpikeIndex", "Purgatory Penalty", "Blue-Chip Pedigree",
                   "Under-25 Production", "Y_prod", "P_draft", "R_rating", "M_pos",
                   "Upset Leverage", "Playoff Clout", "Empty Calories", "Trajectory Multiplier",
                   "Opponent-Adjusted Game Credit", "S_all-time", "A_awards", "S_playoff",
                   "T_success")
        for name, text in self.config_texts.items():
            for metric in metrics:
                self.assertNotIn(metric, text, f"{metric} still in {name}")
        self.assertIn("Use a number only when it changes the point", src)
        self.assertIn("Never force a metric callout", src)

    def test_banned_cliche_contradictions_and_hype_words_removed_from_configs(self):
        clichés = ("paper tiger", "championship pedigree", "existential", "litmus test",
                   "house of cards", "blueprint to victory", "look no further than",
                   "smoke and mirrors", "fool's gold", "silver lining", "ticking time bomb",
                   "in the crucible of", "the mood inside the locker room", "That's the list.")
        hype = ("definitive", "comprehensive", "authoritative", "exhaustive", "rigid",
                "epic", "pantheon", "immortal", "mega", "prestige")
        for name, text in self.config_texts.items():
            low = text.lower()
            for phrase in clichés:
                self.assertNotIn(phrase.lower(), low, f"{phrase} still in {name}")
            for word in hype:
                self.assertNotRegex(low, r"\b" + re.escape(word) + r"\b", f"{word} still in {name}")
        self.assertIn("Plain, specific prose: use concrete verbs", self.dispatcher_src)
        self.assertIn("Short list of stock phrases to avoid", self.dispatcher_src)

    def test_selection_thresholds_removed_from_prose_instructions(self):
        text = "\n".join(self.config_texts.values())
        for threshold in ("0.35", "-1.5", "90+", "picks 12–20"):
            self.assertNotIn(threshold, text, threshold)
        for phrase in ("must adopt one of", "Do not select a stable", "Do not pick the star Quarterback"):
            self.assertNotIn(phrase, text, phrase)
        self.assertIn("Choose the most newsworthy", self.dispatcher_src +
                      "\n".join(self.config_texts.values()))

    def test_headline_lead_and_ending_rules_are_natural(self):
        src = self.dispatcher_src
        self.assertIn("ARTICLE TITLE & EXCERPT PUBLISHING FORMAT", src)
        self.assertIn("# [Headline]", src)
        self.assertIn("> **EXCERPT:**", src)
        self.assertIn("news-first for recaps, news, picks, grades, rankings and beat reports", src)
        self.assertIn("Plain declaratives, questions and colons are all fine", src)
        self.assertIn("ENDINGS: end when the last supported point is made", src)
        for old in ("Anti-Colon Rule", "Bold Declarative Statement", "Provocative Question",
                    "Narrative Hook", "Quote / Soundbite", "Analytical Thesis",
                    "no more than 1 in 4"):
            self.assertNotIn(old, src)
        for name, text in self.config_texts.items():
            low = text.lower()
            for old in ("walk-off conclusion", "poetic outro", "the final whistle",
                        "the bad beat", "the sunday mandate", "five-template headline"):
                self.assertNotIn(old, low, f"{old} still in {name}")
        cur = self.article_types["LOCAL_POSTGAME_REPORT_CARD"]["structure_directive"].lower()
        self.assertIn("do not force a composite grade", cur)
        self.assertIn("unit grades", cur)
        self.assertIn("stock report", cur)

    def test_sourcing_and_uncertainty_block_present(self):
        src = self.dispatcher_src
        self.assertIn("SOURCING & UNCERTAINTY:", src)
        self.assertIn("Attribute recorded facts in plain words", src)
        self.assertIn("Label predictions and projections as predictions", src)
        self.assertIn("Keep separate what the data shows from what it suggests", src)

    def test_parse_required_machine_lines_still_specified(self):
        self.assertIn("Projected Final: [Winner] [Score], [Loser] [Score]",
                      self.article_types["SLATE_LOOKAHEAD_PREDICTIONS"]["structure_directive"])
        self.assertIn("Projected Final: [Team Name] [Score], [Opponent Name] [Score]",
                      self.article_types["LOCAL_MATCHUP_PRIMER"]["structure_directive"])
        self.assertIn("## Super Bowl MVP: [Player Full Name], [Position], [Team Name]",
                      self.article_types["SUPER_BOWL_GAME_RECAP"]["structure_directive"])
        self.assertIn("## [Rank]. [City] [Team] ([W-L]) (Previous: N | Change: ±N)",
                      self.article_types["POWER_RANKINGS"]["structure_directive"])
        self.assertIn("## [Pick Number]. [Team Name]: [Prospect Name], [Position], [School]",
                      self.article_types["OFFSEASON_MOCK_DRAFT"]["structure_directive"])
        self.assertIn("- **[Slot]**: [Player Full Name], [City Team Name or Abbreviation] — [1-sentence rationale]",
                      self.article_types["OFFICIAL_AP_ALL_PRO_ROSTER"]["structure_directive"])
        self.assertIn("[Analyst Name]: [Winning Team] [Score], [Losing Team] [Score]",
                      self.article_types["SUPER_BOWL_ROUNDTABLE_CONSENSUS"]["structure_directive"])
        winners = [o for o in self.overrides["AWARDS_TRACKER"] if o["override_name"] == "AWARDS_WINNERS"][0]
        for header in ("## MVP: [Player Full Name], [Position], [Team Name]",
                       "## OPOY: [Player Full Name], [Position], [Team Name]",
                       "## OROY: [Player Full Name], [Position], [Team Name]",
                       "## DPOY: [Player Full Name], [Position], [Team Name]",
                       "## DROY: [Player Full Name], [Position], [Team Name]",
                       "## Coach of the Year: [Coach Full Name], [Team Name]"):
            self.assertIn(header, winners["structure_directive_override"])

    def test_track_a2_positive_voice_examples_and_encouraged_devices(self):
        """Track A-2 (M-6234): every writer has concrete voice, tone-only examples and optional devices."""
        for name, text in self.writer_structures.items():
            self.assertIn("Voice:", text, name)
            self.assertIn("Encouraged devices (optional", text, name)
            self.assertIn("Style examples (tone samples only, not facts or quotes):", text, name)
            examples = text.split("Style examples (tone samples only, not facts or quotes):", 1)[1].split("\n", 1)[0]
            self.assertGreaterEqual(examples.count("|"), 2, f"{name} needs at least three short style examples")
            for old in ("must use", "you must structure", "exact skeleton"):
                self.assertNotIn(old, text.lower(), f"{name}: {old}")
            self.assertNotRegex(text, r"(?m)^\s*\d+\.\s", f"{name} reintroduced a numbered skeleton")
            quote_rule = text.lower()
            self.assertIn("canonical quote ledger", quote_rule, name)
            self.assertIn("never invent", quote_rule, name)

    def test_track_a2_rosenthal_voice_restored_without_fabricated_film_room(self):
        text = self.writer_structures["ROSENTHAL"]
        low = text.lower()
        for word in ("brash", "contrarian", "hipster", "watches the whole slate", "lively", "watchability"):
            self.assertIn(word, low)
        for device in ("Weekend Notebook", "Vibe-Check-style opening", "4–6 short observations", "most fun teams"):
            self.assertIn(device, text)
        self.assertIn("scheme reads come from recorded data only", text)
        self.assertIn("never claim to have charted film, coverages or pressures", text)
        self.assertIn("aesthetic judgments are clearly yours, never presented as fact", text)

    def test_track_a2_signature_devices_are_encouraged_not_mandated(self):
        expectations = {
            "SANDO": "Pick Six-style numbered notes",
            "SIMMONS": "cold open built on a specific cultural comparison",
            "ACHO": "belief-test shape",
            "BARNWELL": "compact stat table",
            "JOYNER": "compact Markdown table",
            "YATES": "compact Markdown table",
            "KIMES": "occasional concise analogy",
            "ORLOVSKY": "2–3 short sections",
            "CHADIHA": "most newsworthy fact",
            "SKIP_BAYLESS": "one-sentence take up front",
            "CLARK": "most newsworthy fact",
        }
        for name, phrase in expectations.items():
            self.assertIn(phrase, self.writer_structures[name], name)
        # articles types with writer-owned formats point at voices/devices while staying optional
        for tid in ("MACRO_SLATE_RECAP", "FRANCHISE_STATE_OF_THE_UNION",
                    "SINGLE_GAME_SCHEMATIC_AUTOPSY", "NATIONAL_OPINION_COLUMN"):
            self.assertIn("encouraged signature devices", self.article_types[tid]["directive"], tid)
        # every playoff override keeps its format brief and adds the voice/device pointer
        for oname, field, text in self._override_texts():
            if field == "structure_directive_override":
                self.assertIn("Bring your own writer voice", text, oname)
                self.assertIn("FORMAT BRIEF", text, oname)

    def test_track_a2_fantasy_voices_have_devices_and_examples(self):
        for name, info in self.fantasy_writers["writers"].items():
            persona = info["persona"]
            self.assertIn(f"fantasy football column in the style of", persona, name)
            self.assertIn("Signature devices (optional", persona, name)
            self.assertIn("Style examples (tone samples only, not facts or quotes):", persona, name)
            self.assertIn("Never invent quotes", persona, name)

    def test_track_a2_research_depth_nudge_and_balanced_anti_ai_guard(self):
        src = self.dispatcher_src
        self.assertIn("RESEARCH DEPTH: Query division standings", src)
        self.assertIn("4–6 games that support a cross-game thesis", src)
        self.assertIn("do not stop at the opening brief after a couple of calls", src)
        self.assertIn("The guard targets filler and boilerplate, not voice", src)
        self.assertIn("strong opinions, wit, specific grounded analogies, varied sentence rhythm and your assigned writer's personality are encouraged", src)
        self.assertIn("Voice never licenses invented facts, quotes or texture.", src)
        # prohibited-slop list still intact alongside the positive line
        for kept in ("No em-dash chains, no stacked hyphenated compounds",
                     'Do not use the "It\'s not X, it\'s Y" or "not just X but Y" antithesis construction',
                     "no rule-of-three padding", 'no "more than just"'):
            self.assertIn(kept, src)
        from newsroom.tool_loop.evidence_prompt import HOUSE_RULES
        for desk in ("national", "beat"):
            self.assertIn("RESEARCH DEPTH:", HOUSE_RULES[desk], desk)

    def test_track_a2_writer_voice_block_appended_to_format_brief_prompts(self):
        from unittest.mock import patch
        from newsroom.swarm_dispatcher import SwarmDispatcher
        d = SwarmDispatcher(api_key="test", debug_mode=False)
        brief = {"season": 2036, "publication_week": 18, "recap_week": 17}
        with patch("newsroom.swarm_dispatcher.psycopg.connect", side_effect=RuntimeError("offline")):
            power = d.compile_agent_prompt("s", "SANDO", "", "@Sando", "Sando", None, brief, 2036, 18,
                                           "ARTICLE", article_type="POWER_RANKINGS")
            combined = power["system_instruction"] + power["task_instruction"]
            self.assertIn("FORMAT BRIEF", combined)
            self.assertIn("WRITER VOICE FOR Sando", combined)
            self.assertIn("Style examples (tone samples only, not facts or quotes):", combined)
            self.assertIn("## [Rank]. [City] [Team] ([W-L]) (Previous: N | Change: ±N)", combined)
            fantasy = d.compile_agent_prompt("y", "YATES", "", "@Yates", "Yates", None,
                                             {"desk": "Mu Fantasy", "publication_week": 10}, 2035, 10,
                                             "ARTICLE", article_type="FANTASY_WAIVER_WIRE")
            self.assertIn("Signature devices (optional", fantasy["system_instruction"])
            self.assertNotIn("WRITER VOICE FOR Yates", fantasy["system_instruction"] + fantasy["task_instruction"])

    def test_track_a2_model_default_and_slate_unchanged(self):
        from newsroom import model_default
        self.assertEqual(model_default.DEFAULT_WRITER_MODEL, "muse-ember-1.1")
        for name in ("MACRO_SLATE_RECAP", "POWER_RANKINGS", "NATIONAL_OPINION_COLUMN"):
            self.assertIn(name, self.article_types)


if __name__ == "__main__":
    unittest.main()
