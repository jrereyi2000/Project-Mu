"""E1/E2 case builder for the liveliness experiments (docs/reference/AGENT_LIVELINESS_BRAINSTORM.md §5).

Read-only: every connection is `conn.read_only = True`, every process carries PGOPTIONS
default_transaction_read_only. No product code is imported for writing; the prompts are built by the
production functions themselves so the arms differ only where this file says they do.

Case sources (all substitutions are stated in the results section of the doc):
  * E1 coach (3): real completed pressers in madden_mu2026 (2026 weeks 1-2), because madden_2036 has no
    press_conferences table at all and no coach in any database has two completed pressers.
  * E1 GM (3): real gm_trade_proposals in madden_2036. madden_2036 predates the voice-card columns and
    cannot run gm_trade_engine.read_books (schema drift), so the sheet is assembled here in the exact
    shape engines/gm_rationale.build_fact_sheet produces and fed to engines/gm_writer._line_prompt.
  * E2 inbox (9): hand-built production-shaped cases over the real voice.prompt() of each inbox kind,
    reconstructed from the nine case names in GLM_UNIFICATION_MEASUREMENTS.md §8 (the originals were not
    saved to the repo).
  * E2 coach (3): real reporter questions from real presser transcripts (Hafley, Canales, Macdonald).
"""
import json
import os

os.environ.setdefault("PGOPTIONS", "-c default_transaction_read_only=on")

import psycopg

DB36 = "host=localhost dbname=madden_2036 user=postgres password=postgres"
DB26 = "host=localhost dbname=madden_mu2026 user=postgres password=postgres"
DBPS = "host=localhost dbname=madden_press_scratch user=postgres password=postgres"


def conn(dsn):
    c = psycopg.connect(dsn, connect_timeout=10)
    c.read_only = True
    return c


def money(v):
    if v is None:
        return None
    return f"${float(v) / 1e6:.2f}M"


# --------------------------------------------------------------------------- E1 coach
def _presser(dsn, conf_id):
    c = conn(dsn)
    cur = c.cursor()
    cur.execute("SELECT id, season, week, team_id, subject_name, facts FROM press_conferences WHERE id = %s",
                (conf_id,))
    row = cur.fetchone()
    cur.execute("SELECT seq, speaker, kind, text FROM press_turns WHERE conference_id = %s ORDER BY seq", (conf_id,))
    turns = [{"seq": r[0], "speaker": r[1], "kind": r[2], "text": r[3]} for r in cur.fetchall()]
    c.close()
    return {"id": row[0], "season": row[1], "week": row[2], "team_id": row[3], "name": row[4],
            "sheet": row[5] or {}, "turns": turns}


def _team_in(sheet, team_id):
    for t in sheet.get("teams") or []:
        if t.get("team_id") == team_id or (t.get("coach") or {}).get("id") == team_id:
            return t
    for t in sheet.get("teams") or []:
        if t.get("team_id") == team_id:
            return t
    return None


def _team_by_id(sheet, team_id):
    for t in sheet.get("teams") or []:
        if t.get("team_id") == team_id:
            return t
    return None


def coach_cases():
    """Three week-2 OPENING turns, each with the coach's own week-1 words as the history arm.

    Canales' week-1 presser was played for real (two answers); Campbell's and Stefanski's were scheduled
    and never played, so their week-1 opener is produced by the same production prompt on the real
    week-1 fact sheet (a `history_seed` entry, generated once and cached in the packet).
    """
    from newsroom import press_agents as pa

    cases = []
    specs = [
        # (case id, week-1 conference, week-2 conference, dsn, needs a generated week-1 opener?)
        ("coach_campbell_w2", 39, 66, DB26, True),
        ("coach_stefanski_w2", 46, 67, DB26, True),
        ("coach_canales_w2", 47, 68, DB26, False),
    ]
    for cid, c1, c2, dsn, need_seed in specs:
        w1, w2 = _presser(dsn, c1), _presser(dsn, c2)
        subject = {"name": w2["name"], "team_id": w2["team_id"]}
        own = _team_by_id(w2["sheet"], w2["team_id"]) or {}
        opp = next((t for t in (w2["sheet"].get("teams") or []) if t.get("team_id") != w2["team_id"]), {})
        state_a = {"sheet": w2["sheet"], "subject": subject, "transcript": [], "mood": 3,
                   "conference_id": w2["id"]}
        prompt_a = pa._coach_prompt(subject, state_a, "OPENING")

        # --- the history block, assembled from the week-1 presser
        w1_opp = next((t for t in (w1["sheet"].get("teams") or []) if t.get("team_id") != w1["team_id"]), {})
        final = (w1["sheet"].get("game") or {}).get("final") or {}
        home = bool((_team_by_id(w1["sheet"], w1["team_id"]) or {}).get("home"))
        mine = final.get("home") if home else final.get("away")
        theirs = final.get("away") if home else final.get("home")
        result = f"{'W' if (mine or 0) > (theirs or 0) else 'L'} {mine}-{theirs}"
        real_quotes = [t["text"] for t in w1["turns"] if t["speaker"] == "SUBJECT"]
        case = {
            "id": cid,
            "title": f"Presser opening: {w2['name']} ({own.get('abbr','?')}) week {w2['week']} vs "
                     f"{opp.get('abbr') or '?'}",
            "prompt_a": prompt_a,
            "quotes_w1": real_quotes,
            "result_w1": result,
            "w1": w1,
            "w2": w2,
            "subject": subject,
            "kind": "OPENING",
            "state_a": state_a,
            "needs_seed": need_seed,
            "week1_opp": w1_opp.get("abbr"),
            "week2_opp": opp.get("abbr"),
            "team": own.get("abbr"),
        }
        cases.append(case)
    return cases


def coach_seed_prompt(case):
    """The week-1 OPENING prompt for the same coach, on the real week-1 fact sheet.

    Used only where the week-1 presser was scheduled and never played (Campbell, Stefanski): the history
    arm then quotes the same production prompt's opener for that week. Canales' week-1 presser was played.
    """
    from newsroom import press_agents as pa

    w1 = case["w1"]
    subject = {"name": w1["name"], "team_id": w1["team_id"]}
    state = {"sheet": w1["sheet"], "subject": subject, "transcript": [], "mood": 3, "conference_id": w1["id"]}
    return pa._coach_prompt(subject, state, "OPENING"), subject, state


def coach_history_arm(case, quotes):
    """The history arm: one inserted section plus the matching sheet keys. Returns (prompt_b, sheet_b)."""
    from newsroom import press_agents as pa

    sheet = json.loads(json.dumps(case["w2"]["sheet"], default=str))
    w1 = case["w1"]
    w1_own = _team_by_id(w1["sheet"], w1["team_id"]) or {}
    final = (w1["sheet"].get("game") or {}).get("final") or {}
    home = bool(w1_own.get("home"))
    mine = final.get("home") if home else final.get("away")
    theirs = final.get("away") if home else final.get("home")
    margins = [abs((mine or 0) - (theirs or 0)), mine, theirs]
    sheet["last_presser"] = {
        "week": w1["week"], "opponent": case["week1_opp"], "result": case["result_w1"], "quotes": list(quotes),
    }
    # matching sheet keys: the week-1 numbers and names a callback may legitimately use
    nums = list(sheet.get("numbers") or [])
    for v in margins:
        if v is not None:
            nums.append(["last_presser", "number", v])
    sheet["numbers"] = nums
    names = list(sheet.get("names") or [])
    for n in (w1["sheet"].get("names") or []):
        if n not in names:
            names.append(n)
    sheet["names"] = names
    # the prompt: production prompt for the same state, with the block inserted before the transcript
    state_b = dict(case["state_a"], sheet=sheet)
    base = pa._coach_prompt(case["subject"], state_b, "OPENING")
    block = "\n\nLAST WEEK AT THE PODIUM (week %s, after the %s game):\n%s\nThe result then: %s %s.\n" % (
        w1["week"], case["week1_opp"],
        "\n".join(f'- "{q.strip()}"' for q in quotes if q),
        (w1_own.get("abbr") or "your team"), case["result_w1"])
    marker = "THE TRANSCRIPT SO FAR:"
    if marker in base:
        prompt_b = base.replace(marker, block.strip() + "\n\n" + marker, 1)
    else:
        prompt_b = base + "\n\n" + block
    return prompt_b, sheet


# --------------------------------------------------------------------------- E1 GM
def _proposal(dsn, pid):
    c = conn(dsn)
    cur = c.cursor()
    cur.execute("""
        SELECT p.id, p.season, p.week, p.trigger_kind, p.status, p.team_a_id, p.team_b_id,
               p.cap_space_before_a, p.cap_space_after_a, p.cap_space_before_b, p.cap_space_after_b
        FROM gm_trade_proposals p WHERE p.id = %s""", (pid,))
    p = cur.fetchone()
    cur.execute("""
        SELECT a.asset_type, a.from_team_id, a.to_team_id, a.player_id, a.pick_draft_season, a.pick_round,
               a.cap_hit_now
        FROM gm_trade_assets a WHERE a.proposal_id = %s ORDER BY a.id""", (pid,))
    assets = cur.fetchall()
    cur.execute("SELECT id, abbreviation, city, name FROM teams")
    teams = {r[0]: {"id": r[0], "abbr": r[1], "city": r[2], "name": r[3]} for r in cur.fetchall()}
    cur.execute("""SELECT team_id, gm_name, voice, aggressiveness, risk_appetite, pick_affinity, youth_bias
                   FROM gm_profiles WHERE end_season IS NULL""")
    gms = {r[0]: {"gm_name": r[1], "voice": r[2], "aggressiveness": float(r[3]), "risk_appetite": float(r[4]),
                  "pick_affinity": float(r[5]), "youth_bias": float(r[6])} for r in cur.fetchall()}
    pids = [a[3] for a in assets if a[3]]
    players = {}
    if pids:
        cur.execute("""
            SELECT p.id, p.full_name, ps.position, ps.overall_rating, ps.age, ps.dev_trait
            FROM players p LEFT JOIN player_seasons ps
              ON ps.player_id = p.id AND ps.season = %s
            WHERE p.id = ANY(%s)""", (p[1], pids))
        for r in cur.fetchall():
            players[r[0]] = {"name": r[1], "pos": r[2], "ovr": r[3], "age": r[4], "dev": r[5]}
    cur.execute("SELECT id, full_name FROM players WHERE id = ANY(%s)",
                (list({a[3] for a in assets if a[3]}),))
    for pid_, nm in cur.fetchall():
        players.setdefault(pid_, {"name": nm})
    c.close()
    return {"p": p, "assets": assets, "teams": teams, "gms": gms, "players": players}


def _gm_sheet(pr, user_side="a"):
    (pid, season, week, trigger, status, a_id, b_id, cap_a0, cap_a1, cap_b0, cap_b1) = pr["p"]
    teams, gms, players = pr["teams"], pr["gms"], pr["players"]
    gm = lambda tid: gms.get(tid, {})

    def side(tid, before, after):
        t = teams[tid]
        return {"team_id": tid, "abbr": t["abbr"], "team": f"{t['city']} {t['name']}", "nickname": t["name"],
                "gm": gm(tid).get("gm_name"), "voice": gm(tid).get("voice"),
                "cap_before": money(before), "cap_after": money(after), "record": None,
                "needs": [], "direction": None}

    assets = []
    for atype, f_id, to_id, pl_id, p_season, p_round, cap_now in pr["assets"]:
        if atype == "PLAYER":
            pl = players.get(pl_id, {"name": f"Player #{pl_id}", "pos": "?", "ovr": None, "age": None,
                                     "dev": "Normal"})
            assets.append({"kind": "player", "name": pl.get("name"), "pos": pl.get("pos") or "?",
                           "group": pl.get("pos") or "?", "ovr": pl.get("ovr"), "age": pl.get("age"),
                           "dev": pl.get("dev") or "Normal", "cap_hit": money(cap_now), "years_left": 2,
                           "from": teams[f_id]["abbr"], "to": teams[to_id]["abbr"]})
        else:
            assets.append({"kind": "pick", "name": f"{p_season} R{p_round} ({teams[f_id]['abbr']})",
                           "from": teams[f_id]["abbr"], "to": teams[to_id]["abbr"]})
    return {"season": season, "week": week, "window": "IN_SEASON", "trigger": trigger,
            "teams": {"a": side(a_id, cap_a0, cap_a1), "b": side(b_id, cap_b0, cap_b1)}, "assets": assets}


def _asset_labels(sheet, to_abbr):
    out = []
    for a in sheet["assets"]:
        if a["to"] == to_abbr:
            out.append(a["name"] if a["kind"] == "player" else f"the {a['name']}")
    return out


def gm_cases():
    """Three GM replies from real 2036 proposals. Two are a second meeting with the same GM (CAR-KC7 after
    CAR-KC4; SF-LAR8 after SF-LAR8 earlier talk); the third is a team that had already dealt twice that
    fortnight (PHI, after DEN and BAL) meeting LV for the first time."""
    from engines.gm_voices import render_card, template_card
    from engines import gm_writer

    specs = [
        {"id": "gm_car_kc_w7", "pid": 18,
         "history": {"pid": 3, "week": 4, "outcome": "went nowhere",
                     "note": "the last time you two talked (week 4) nothing got done"}},
        {"id": "gm_sf_lar_w8", "pid": 21,
         "history": {"pid": 24, "week": 8, "outcome": "collapsed",
                     "note": "you had already gone back and forth with him earlier this week and it collapsed"}},
        {"id": "gm_phi_lv_w8", "pid": 22,
         "history": {"executed": [10, 15], "note": "you have already dealt twice this fortnight (Denver, then Baltimore)"}},
    ]
    cases = []
    cache = {}

    def load(pid):
        if pid not in cache:
            cache[pid] = _proposal(DB36, pid)
        return cache[pid]

    for spec in specs:
        pr = load(spec["pid"])
        sheet = _gm_sheet(pr)
        (pid, season, week, trigger, status, a_id, b_id, *_caps) = pr["p"]
        jr_abbr, gm_abbr = sheet["teams"]["a"]["abbr"], sheet["teams"]["b"]["abbr"]
        gm_tid = b_id
        traits = pr["gms"].get(gm_tid, {})
        card = render_card(template_card(traits))
        action = "REJECT" if status == "REJECTED" else "WALK_AWAY"
        move = {"action": action, "posture": "HOLD",
                "gets": _asset_labels(sheet, gm_abbr), "gives": _asset_labels(sheet, jr_abbr)}
        scene = {"week": week, "who_called": f"{jr_abbr} called", "mood": "APART",
                 "relationship": "a rival GM you deal with now and then",
                 "stakes": "the deadline is close"}
        prompt_a = gm_writer._line_prompt(card, sheet, [], move, scene, 45)

        # ---- the history block and the matching sheet keys
        history = spec["history"]
        hist_lines = [history["note"]]
        hist_assets = []
        if "pid" in history:
            old = load(history["pid"])
            osheet = _gm_sheet(old)
            for a in osheet["assets"]:
                hist_assets.append(a)
                hist_lines.append("On the table: " + a["name"] + f" ({a['from']} to {a['to']})")
        else:
            for opid in history["executed"]:
                old = load(opid)
                osheet = _gm_sheet(old)
                for a in osheet["assets"]:
                    hist_assets.append(a)
                other = osheet["teams"]["a"]["abbr"] if osheet["teams"]["b"]["abbr"] == gm_abbr \
                    else osheet["teams"]["b"]["abbr"]
                hist_lines.append(f"Week {osheet['week']} with {other}: " + "; ".join(
                    a["name"] for a in osheet["assets"]))
        sheet_b = json.loads(json.dumps(sheet, default=str))
        sheet_b["history"] = {"with_team": gm_abbr, "lines": hist_lines}
        # the earlier assets go on the sheet too, so a callback naming them is gate-legal
        for a in hist_assets:
            if a not in sheet_b["assets"]:
                sheet_b["assets"].append(dict(a, earlier=True))
        if "pid" in history:
            header = "WHAT YOU TOLD HIM BEFORE (this is your history with him, use it if it fits):\n"
        else:
            header = ("WHAT YOU KNOW ABOUT THEM (their recent deals, which everybody in the building "
                      "read about; only the man on the other end is the one on the phone):\n")
        block = header + "\n".join(f"- {line}" for line in hist_lines)
        marker = "FACT SHEET (JSON; the only facts you may state):"
        prompt_b = prompt_a.replace(marker, block + "\n\n" + marker, 1)
        cases.append({"id": spec["id"], "title": f"GM reply: {pr['gms'].get(gm_tid,{}).get('gm_name')} "
                                                 f"({gm_abbr}) to {jr_abbr}, week {week}",
                      "prompt_a": prompt_a, "prompt_b": prompt_b, "sheet_a": sheet, "sheet_b": sheet_b,
                      "move": move, "scene": scene, "action": action})
    return cases


def gm_league(dsn=DB36):
    """Every rostered player's name and every team's abbr/city/name, the validator's league."""
    c = conn(dsn)
    cur = c.cursor()
    cur.execute("SELECT full_name FROM players WHERE full_name IS NOT NULL")
    players = {r[0].upper() for r in cur.fetchall()}
    cur.execute("SELECT abbreviation, city, name FROM teams")
    teams = set()
    for a, ci, n in cur.fetchall():
        teams |= {str(a).upper(), str(ci).upper(), str(n).upper()}
    c.close()
    return {"players": players, "teams": teams}


# --------------------------------------------------------------------------- E2 inbox
def _view(role, sliders, traits):
    return {"status": "legacy", "role": role, "origin": "legacy", "sliders": sliders, "traits": traits}


def _thread(kind, counterpart_type, name, role="GM", team_id=5, subject="", season=2026, week=8, cid=4812):
    return {"kind": kind, "counterpart_type": counterpart_type, "counterpart_id": cid, "counterpart_name": name,
            "actor_role": role, "team_id": team_id, "subject": subject, "season": season, "week": week}


def inbox_cases():
    """The nine §8 case names, rebuilt as production-shaped voice.prompt() calls over real players/teams.

    The `(Gemini's win)` / `(GLM's win)` comments are historical labels from the original side-by-side
    experiment (which arm won that fixture then), not an active model route; the cases are static prompts.
    """
    from engines.inbox import voice
    from engines.inbox.kinds import contract, gm_talk, reporter, owner, role_talk

    player_view = _view("player", {"temperament": 5, "sociability": 6, "confidence": 8, "openness": 5,
                                   "warmth": 6, "drive": 9}, ["proud", "direct"])
    gm_view = _view("gm", {"temperament": 6, "sociability": 5, "confidence": 9, "openness": 4,
                           "warmth": 4, "drive": 8}, ["competitive", "guarded"])
    writer_view = _view("writer", {"temperament": 6, "sociability": 8, "confidence": 6, "openness": 7,
                                   "warmth": 6, "drive": 7}, ["curious", "persistent"])
    owner_view = _view("owner", {"temperament": 4, "sociability": 5, "confidence": 9, "openness": 3,
                                 "warmth": 4, "drive": 9}, ["demanding", "protective"])

    out = []

    def add(cid, title, kind, intent, facts, history, view, ask, thread, note=None):
        prompt = voice.prompt(thread, intent, facts, history, note, view, ask, kind=kind)
        out.append({"id": cid, "title": title, "prompt": prompt, "facts": facts, "intent": intent,
                    "kind_mod": kind, "ask": ask})

    # 1. LB rejection (GLM's win)
    add("inbox_lb_reject", "Inbox CONTRACT: LB Dre Okonkwo rejects a 2-year offer (CAR)", contract, "REJECTED",
        {"player": "Dre Okonkwo", "team": "CAR", "position": "LB", "age": 30, "overall": 78, "years_left": 1,
         "eligible_reason": "Final contract year", "contract_kind": "EXTENSION", "decision": "REJECT",
         "offer_id": 92, "years": 2, "total_value": 14000000, "bonus": 4000000, "guaranteed": 3000000},
        [{"author": "COUNTERPART", "body": "I still start on this defense. Let's talk about my deal."},
         {"author": "JR", "body": "Two years, $14M total, $3M guaranteed."}],
        player_view, True, _thread("CONTRACT", "player", "Dre Okonkwo", subject="Dre Okonkwo's contract"))

    # 2. accepted extension (GLM's win)
    add("inbox_ext_accept", "Inbox CONTRACT: WR Marcus Hale accepts a 3-year extension (CAR)", contract, "ACCEPTED",
        {"player": "Marcus Hale", "team": "CAR", "position": "WR", "age": 26, "overall": 84, "years_left": 1,
         "eligible_reason": "Final contract year", "contract_kind": "EXTENSION", "decision": "ACCEPT",
         "offer_id": 91, "years": 3, "total_value": 63000000, "bonus": 12000000, "guaranteed": 28000000},
        [{"author": "COUNTERPART", "body": "I've been the guy on third down all year. Pay me like a starter."},
         {"author": "JR", "body": "Three years, $63M total, $28M guaranteed. That's a starter's deal here."}],
        player_view, True, _thread("CONTRACT", "player", "Marcus Hale", subject="Marcus Hale's contract"))

    # 3. WR counter (Gemini's win)
    add("inbox_wr_counter", "Inbox CONTRACT: WR Marcus Hale counters a 3-year extension (CAR)", contract, "COUNTER",
        {"player": "Marcus Hale", "team": "CAR", "position": "WR", "age": 26, "overall": 84, "years_left": 1,
         "eligible_reason": "Final contract year", "contract_kind": "EXTENSION", "decision": "COUNTER",
         "offer_id": 91, "years": 3, "total_value": 63000000, "bonus": 12000000, "guaranteed": 28000000,
         "counter": {"years": 4, "total_value": 88000000, "guaranteed": 42000000}},
        [{"author": "COUNTERPART", "body": "I've been the guy on third down all year. Pay me like a starter."},
         {"author": "JR", "body": "Three years, $63M total, $28M guaranteed."}],
        player_view, True, _thread("CONTRACT", "player", "Marcus Hale", subject="Marcus Hale's contract"))

    # 4. the talk turn (GLM's win): nothing is being decided
    add("inbox_contract_talk", "Inbox CONTRACT: TALK turn with CB Nate Wiggins (CAR)", contract, "TALK",
        {"player": "Nate Wiggins", "team": "CAR", "position": "CB", "age": 27, "overall": 81, "years_left": 2,
         "contract_kind": "EXTENSION", "decision": "TALK"},
        [{"author": "COUNTERPART", "body": "I'm not asking for a new deal today. I want to know where I stand."}],
        player_view, True, _thread("CONTRACT", "player", "Nate Wiggins", subject="Nate Wiggins's standing"),
        note="You're a big part of what we're building. Where do you want this to go?")

    # 5. GM counter (Gemini's win)
    gm_facts = {"season": 2026, "week": 8, "trigger": "USER",
                "teams": {"a": {"team": "Carolina Panthers", "nickname": "Panthers", "abbr": "CAR", "gm": "JR",
                                "cap_before": "$35.00M", "cap_after": "$27.50M"},
                          "b": {"team": "Seattle Seahawks", "nickname": "Seahawks", "abbr": "SEA",
                                "gm": "Vera Abernathy", "cap_before": "$18.00M", "cap_after": "$25.50M"}},
                "assets": [{"kind": "player", "name": "Tariq Woolen", "pos": "CB", "group": "CB", "ovr": 86,
                            "age": 28, "dev": "Superstar", "cap_hit": "$12.00M", "years_left": 2,
                            "from": "SEA", "to": "CAR"},
                           {"kind": "pick", "name": "2027 R2 (CAR)", "from": "CAR", "to": "SEA"},
                           {"kind": "pick", "name": "2027 R4 (CAR)", "from": "CAR", "to": "SEA"}]}
    add("inbox_gm_counter", "Inbox GM_TALK: SEA counters JR's offer for CB Tariq Woolen", gm_talk, "COUNTER",
        gm_facts,
        [{"author": "JR", "body": "Tariq for our second. That's a fair price for a corner with two years left."}],
        gm_view, True, _thread("GM_TALK", "gm", "Vera Abernathy", subject="CB Tariq Woolen", cid=13),
        note="Add a fourth and we can talk today.")

    # 6. GM rejection (Gemini's win)
    rej_facts = {"season": 2026, "week": 8, "trigger": "USER",
                 "teams": {"a": {"team": "Carolina Panthers", "nickname": "Panthers", "abbr": "CAR", "gm": "JR",
                                 "cap_before": "$35.00M", "cap_after": "$30.00M"},
                           "b": {"team": "Dallas Cowboys", "nickname": "Cowboys", "abbr": "DAL",
                                 "gm": "Gage Calloway", "cap_before": "$12.00M", "cap_after": "$17.00M"}},
                 "assets": [{"kind": "player", "name": "Micah Parsons", "pos": "EDGE", "group": "EDGE", "ovr": 96,
                             "age": 29, "dev": "X-Factor", "cap_hit": "$24.00M", "years_left": 3,
                             "from": "DAL", "to": "CAR"},
                            {"kind": "pick", "name": "2027 R3 (CAR)", "from": "CAR", "to": "DAL"}]}
    add("inbox_gm_reject", "Inbox GM_TALK: DAL rejects JR's offer for EDGE Micah Parsons", gm_talk, "REJECT",
        rej_facts, [{"author": "JR", "body": "A third for Micah. Take it before I come to my senses."}],
        gm_view, True, _thread("GM_TALK", "gm", "Gage Calloway", subject="EDGE Micah Parsons", cid=5),
        note="Not close. Don't call back about him this season.")

    # 7. the beat question (GLM's win, and the case JR flagged as off-brief)
    rep_facts = {"team": "CAR", "player": "Jaelan Phillips", "slot": "RE", "move": "demotion",
                 "season": 2026, "week": 2, "record": "1-1", "position": "EDGE", "overall": 79}
    add("inbox_beat_question", "Inbox REPORTER: the beat writer asks about Jaelan Phillips losing the RE job",
        reporter, "ROLE", rep_facts,
        [{"author": "COUNTERPART", "body": "You moved Jaelan Phillips out of the starting job at RE. How did you "
                                           "explain it to him?"}],
        writer_view, True, _thread("REPORTER", "writer", "Alicia Gallagher", subject="Jaelan Phillips loses his job"),
        note="He's still going to play. We're rotating more than people think.")

    # 8. the owner expectation (GLM's win)
    own_facts = {"owner": "Harlan Briggs", "team": "Panthers", "expectation": "build it the right way; steady "
                 "progress matters more than one season", "season": 2026, "week": 1, "record": "0-0",
                 "trait": "PATIENT_BUILDER"}
    add("inbox_owner_expectation", "Inbox OWNER: the owner sets the season's expectation (CAR)", owner, "EXPECTATION",
        own_facts, [], owner_view, True,
        _thread("OWNER", "owner", "Harlan Briggs", subject="2026 expectation", week=1, cid=9001))

    # 9. role talk (Gemini's win)
    role_facts = {"player": "Xavier Legette", "team": "CAR", "slot": "WR", "position": "WR", "age": 26,
                  "overall": 76, "depth_before": 1, "depth_after": 3, "season": 2026, "week": 4}
    add("inbox_role_talk", "Inbox ROLE_TALK: X Legette asks why he lost the starting WR job (CAR)", role_talk,
        "LOST_STARTING_JOB", role_facts,
        [{"author": "COUNTERPART", "body": "Coach, I was starting at WR last week and I'm not now. What changed? "
                                           "I want to know where I stand."}],
        player_view, True, _thread("ROLE_TALK", "player", "Xavier Legette", role="COACH",
                                   subject="Xavier Legette's role"),
        note="We're asking you to do a different job this week. It's not a demotion.")

    return out


def inbox_gate(case, text):
    """(ok, why) from the production gate: JSON message + voice.check against the case's own kind."""
    from engines.inbox import voice

    from engines.inbox.voice import parse_json
    data = parse_json(text)
    if not isinstance(data, dict):
        return False, "no JSON object"
    msg = str(data.get("message") or "").strip()
    if not msg:
        return False, "no message"
    ok, why = voice.check(msg, case["facts"], case["intent"], case["kind_mod"], league=None)
    if ok and case["ask"]:
        from engines.inbox import appraisal as ap
        if ap.normalize(data.get("appraisal")) is None:
            return False, "no usable appraisal"
    return ok, why


# --------------------------------------------------------------------------- E2 coach answers
def coach_answer_cases():
    """Three real ANSWER turns: a real reporter question from a real transcript, the sheet it was asked against."""
    from newsroom import press_agents as pa

    specs = [
        # (id, dsn, conference, question seq)
        ("coach_answer_hafley", DB26, 54, 4),
        ("coach_answer_canales", DB26, 47, 1),
        ("coach_answer_macdonald", DBPS, 1, 2),
    ]
    out = []
    for cid, dsn, conf, qseq in specs:
        p = _presser(dsn, conf)
        turns = [t for t in p["turns"] if t["seq"] <= qseq]
        subject = {"name": p["name"], "team_id": p["team_id"]}
        state = {"sheet": p["sheet"], "subject": subject, "transcript": turns, "mood": 3, "conference_id": p["id"]}
        prompt = pa._coach_prompt(subject, state, "ANSWER")
        out.append({"id": cid, "title": f"Coach answer: {p['name']} week {p['week']} (question {qseq})",
                    "prompt": prompt, "subject": subject, "state": state, "kind": "ANSWER"})
    return out


def coach_gate(case, text):
    """(ok, why) from the production coach validator."""
    from newsroom import press_agents as pa

    raw = pa._reply_dict(text)
    # the kind carries the word budget: an opener runs 220 words, an answer 120 (coach_turn passes it too)
    reply, problems = pa._validate_coach_reply(raw, case["subject"], case["state"], case.get("kind") or "ANSWER")
    return (not problems), "; ".join(problems)


if __name__ == "__main__":
    c = coach_cases()
    for x in c:
        print(x["id"], len(x["prompt_a"]), "quotes", len(x["quotes_w1"]))
    g = gm_cases()
    for x in g:
        print(x["id"], len(x["prompt_a"]), len(x["prompt_b"]))
    i = inbox_cases()
    for x in i:
        print(x["id"], len(x["prompt"]))
    a = coach_answer_cases()
    for x in a:
        print(x["id"], len(x["prompt"]))
