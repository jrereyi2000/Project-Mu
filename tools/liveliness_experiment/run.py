"""Runner for E1 (memory ablation) and E2 (model ceiling) — AGENT_LIVELINESS_BRAINSTORM.md §5.

Model calls go through tools/llm_compare.run_evaluation (timing, tokens, cost, JSON+HTML report); the arm
gates are the production ones (engines/inbox/voice.check, engines/gm_writer + gm_rationale, and
newsroom/press_agents._validate_coach_reply), registered as llm_compare validators.

  PYTHONPATH=/home/jrereyi/Project-Mu python3 run.py e1 --models go:glm-5.3-flash
  PYTHONPATH=/home/jrereyi/Project-Mu python3 run.py e2 --models go:glm-5.3-flash go:muse-spark-1.3-contributor go:glm-5.3

Writes a new run directory `$OUT/<exp>_<YYYYmmdd_HHMMSS>/` holding `raw_<exp>_<modelslug>.json` and the
blind packet + key. **Artifacts are never overwritten:** every file is created exclusively (an existing
name fails the run) and left read-only, so the raw record a doc cites cannot be silently replaced
(audit-16 F-1: the first E1 run's raw file was overwritten by a later rerun). `--out DIR` names the run
directory explicitly and is refused when it already holds files.
"""
import argparse
import datetime
import json
import os
import random
import re
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.liveliness_experiment import cases  # noqa: E402
from tools import llm_compare as lc  # noqa: E402
from engines.llm_provider import generate_text, estimate_cost  # noqa: E402

OUT = os.environ.get("OUT", "/home/jrereyi/Project-Mu/verify_output/liveliness_e1e2")
GATES = {}


# --------------------------------------------------------------------------- gates
def gm_gate(case, text):
    from engines import gm_writer
    from engines.gm_rationale import validate_rationale
    sheet = case["sheet_b"] if case.get("_arm") == "B" else case["sheet_a"]
    msg = gm_writer._parse_message(text)
    if not msg:
        return False, "no JSON message"
    ok, why = validate_rationale(msg, sheet, LEAGUE)
    if not ok:
        return False, f"fact gate: {why}"
    ok, why = gm_writer.check_style(msg, [], 45)
    if not ok:
        return False, f"style: {why}"
    return True, None


def coach_gate_for(case, text):
    return cases.coach_gate(case, text)


LEAGUE = None


def register(task_name, gate_for_id):
    def validator(text, inp):
        gate = GATES.get(inp.id) or gate_for_id
        ok, why = gate(text)
        return ok, ([] if ok else [why or "failed"])[:3], {}
    lc.VALIDATORS[task_name] = validator


# --------------------------------------------------------------------------- E1
def build_e1(models, out_dir=None):
    """Returns inputs + the arm table. Seeds any missing week-1 opener with the first model."""
    global LEAGUE
    LEAGUE = cases.gm_league()
    model = models[0]
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    inputs, arms, seeds = [], [], {}

    for case in cases.coach_cases():
        quotes = list(case["quotes_w1"])
        if case["needs_seed"] and not quotes:
            prompt, subject, state = cases.coach_seed_prompt(case)
            text, usage = generate_text(prompt=prompt, model=model, source="llm_compare",
                                        label="liveliness_seed", return_usage=True, allow_fallback=False,
                                        log_tokens=False)
            from newsroom import press_agents as pa
            raw = pa._reply_dict(text) or {}
            opener = (raw.get("text") if isinstance(raw, dict) else "") or ""
            quotes = [opener] if opener else []
            seeds[case["id"]] = {"prompt": prompt, "raw": text, "usage": usage,
                                 "cost": estimate_cost(model.replace("go:", ""), usage)}
            print(f"[seed] {case['id']} week-1 opener generated ({len(opener)} chars)")
        prompt_b, sheet_b = cases.coach_history_arm(case, quotes)
        case["sheet_b"] = sheet_b
        at = {"sheet_a": case["state_a"]["sheet"], "sheet_b": sheet_b, "subject": case["subject"],
              "state_a": case["state_a"], "state_b": dict(case["state_a"], sheet=sheet_b)}
        for arm, prompt in (("A", case["prompt_a"]), ("B", prompt_b)):
            cid = f"{case['id']}__{arm}"
            case["_arm"] = arm

            def gate(text, case=case, arm=arm):
                st = dict(case["state_a"], sheet=case["sheet_b"] if arm == "B" else case["state_a"]["sheet"])
                return cases.coach_gate({"subject": case["subject"], "state": st,
                                         "kind": case.get("kind") or "OPENING"}, text)
            GATES[cid] = gate
            inputs.append(lc.TaskInput(id=cid, title=f"{case['title']} [arm {arm}]", task="e1_arm",
                                       prompt=prompt, facts={}, metadata={"case": case["id"], "arm": arm}))
            arms.append({"case": case["id"], "arm": arm, "kind": "coach"})

    for case in cases.gm_cases():
        for arm in ("A", "B"):
            cid = f"{case['id']}__{arm}"
            case["_arm"] = arm

            def gate(text, case=case, arm=arm):
                return gm_gate(case, text)
            GATES[cid] = gate
            inputs.append(lc.TaskInput(id=cid, title=f"{case['title']} [arm {arm}]", task="e1_arm",
                                       prompt=case[f"prompt_{arm.lower()}"], facts={},
                                       metadata={"case": case["id"], "arm": arm}))
            arms.append({"case": case["id"], "arm": arm, "kind": "gm"})

    return inputs, arms, seeds, stamp


# --------------------------------------------------------------------------- E2
def build_e2():
    inputs = []
    for case in cases.inbox_cases():
        GATES[case["id"]] = lambda text, c=case: cases.inbox_gate(c, text)
        inputs.append(lc.TaskInput(id=case["id"], title=case["title"], task="e2_case",
                                   prompt=case["prompt"], facts=case["facts"], metadata={"kind": "inbox"}))
    for case in cases.coach_answer_cases():
        GATES[case["id"]] = lambda text, c=case: cases.coach_gate(c, text)
        inputs.append(lc.TaskInput(id=case["id"], title=case["title"], task="e2_case",
                                   prompt=case["prompt"], facts={}, metadata={"kind": "coach"}))
    return inputs


# --------------------------------------------------------------------------- reporting
def price_of(model):
    from tools.article_model_compare import price_for
    return price_for(model.replace("go:", ""))


def p95(vals):
    if not vals:
        return None
    vals = sorted(vals)
    k = max(0, min(len(vals) - 1, int(round(0.95 * (len(vals) - 1)))))
    return vals[k]


def summarise(data):
    out = {}
    for m in data["models"]:
        s = data["summary"][m]
        secs = [it["results"][m]["seconds"] for it in data["items"]]
        priced = price_of(m)
        cash = None
        if priced:
            p_in, p_cache, p_out = priced
            tot = 0.0
            for it in data["items"]:
                r = it["results"][m]
                tot += ((r["input_tokens"] - r["cached_tokens"]) * p_in + r["cached_tokens"] * p_cache
                        + (r["output_tokens"] + r["thinking_tokens"]) * p_out) / 1e6
            cash = round(tot, 6)
        out[m] = {"calls": s["total_calls"], "passed": s["passed_calls"], "pass_rate": s["pass_rate"],
                  "failures": {it["id"]: it["results"][m]["failures"] for it in data["items"]
                               if not it["results"][m]["passed"]},
                  "p95_s": p95(secs), "max_s": max(secs) if secs else None,
                  "median_s": round(statistics.median(secs), 3) if secs else None,
                  "list_cost_usd": cash if cash is not None else s["total_cost_usd"],
                  "tokens": {"in": s["input_tokens"], "out": s["output_tokens"], "think": s["thinking_tokens"]}}
    return out


def extract_message(raw):
    """The answer a blind reader sees: the JSON message, or the coach's text."""
    try:
        from engines.inbox.voice import parse_json
        d = parse_json(raw)
        if isinstance(d, dict) and d.get("message"):
            return str(d["message"]).strip()
    except Exception:
        pass
    from newsroom import press_agents as pa
    d = pa._reply_dict(raw)
    if isinstance(d, dict) and d.get("text"):
        return str(d["text"]).strip()
    return str(raw).strip()


def write_packet(data, path, key_path, seed, arms_by_id):
    """Every arm of a case in one shuffled list with opaque labels; the key is a separate file."""
    rnd = random.Random(seed)
    items = data["items"]
    by_case = {}
    for it in items:
        meta = it["metadata"]
        base = meta.get("case") or it["id"]
        by_case.setdefault(base, []).append(it)

    packet, key = [], {}
    for case, group in by_case.items():
        entries = []
        for it in group:
            for m in data["models"]:
                entries.append((it, m))
        rnd.shuffle(entries)
        title = group[0]["title"].split(" [")[0]
        entry = {"case": case, "title": title, "versions": []}
        key[case] = {}
        for i, (it, m) in enumerate(entries, start=1):
            slot = f"Version {i}"
            res = it["results"][m]
            entry["versions"].append({"slot": slot, "text": extract_message(res["text"]),
                                      "seconds": res["seconds"], "gated": res["passed"]})
            key[case][slot] = {"item": it["id"], "arm": it["metadata"].get("arm"), "model": m,
                               "gated": res["passed"], "failures": res["failures"]}
        packet.append(entry)

    lines = ["# Liveliness blind packet", "",
             "Read each case and rank or pick the versions **without opening the key file**. For each case say "
             "which version reads more like a real person, and note any line that called back to an earlier "
             "meeting.", ""]
    for p in packet:
        lines += [f"## {p['title']}", ""]
        for v in p["versions"]:
            lines += [f"**{v['slot']}**", "", "> " + v["text"].replace("\n", "\n> "), ""]
        lines += ["Your call (rank / pick):", "", "---", ""]
    write_new(path, "\n".join(lines))
    write_new(key_path, json.dumps({"seed": seed, "key": key}, indent=2))


def write_new(path, text):
    """Create `path` exclusively, then leave it read-only: a run never overwrites an artifact.

    `open(..., "x")` refuses an existing name, so a second run cannot replace the raw file a doc
    cites (audit-16 F-1). The mode change protects it from an accidental in-place edit as well.
    """
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, 0o444)


def run_dir_for(exp, out_arg, stamp):
    """A fresh directory per run: an explicit `--out`, or `$OUT/<exp>_<stamp>`."""
    if out_arg:
        path = out_arg
        if os.path.isdir(path) and os.listdir(path):
            raise SystemExit(f"refusing to write into a non-empty output directory: {path}")
    else:
        path = os.path.join(OUT, f"{exp}_{stamp}")
    os.makedirs(path, exist_ok=True)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exp", choices=["e1", "e2"])
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--seed", type=int, default=20261113)
    ap.add_argument("--out", default=None,
                    help="run directory (a fresh one is made by default: $OUT/<exp>_<stamp>)")
    args = ap.parse_args()
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = run_dir_for(args.exp, args.out, stamp)
    lc.use_database_read_only(cases.DB36)
    register("e1_arm", None)
    register("e2_case", None)

    if args.exp == "e1":
        inputs, arms, seeds, _ = build_e1(args.models, out_dir)
    else:
        inputs, arms, seeds = build_e2(), [], {}

    data = lc.run_evaluation(f"{args.exp}_arm" if args.exp == "e1" else "e2_case", inputs, args.models)
    slug = re.sub(r"[^a-z0-9]+", "-", "-".join(m.replace("go:", "") for m in args.models))[:60]
    raw_path = os.path.join(out_dir, f"raw_{args.exp}_{slug}.json")
    write_new(raw_path, json.dumps({"data": data, "arms": arms, "seeds": seeds,
                                    "summary": summarise(data)}, indent=2, default=str))
    packet = os.path.join(out_dir, f"packet_{args.exp}.md")
    keyp = os.path.join(out_dir, f"KEY_{args.exp}.json")
    write_packet({"items": data["items"], "models": data["models"]}, packet, keyp, args.seed, arms)
    print(f"\nrun dir: {out_dir}\nraw    : {raw_path}\npacket : {packet}\nkey    : {keyp}")
    print(json.dumps(summarise(data), indent=1)[:4000])


if __name__ == "__main__":
    main()
