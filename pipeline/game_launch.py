"""Launch JR's next game through the MMC Mod Manager (docs/done/V2_CORE_BUILD_PLAN.md §2.7, U14).

    launch(team, season, week, dry_run=False, cur=None) -> {"pack", "command", "started", "refused", "game"}

Order of checks, each refusing with a reason (refused = the reason, started false, nothing written or run):
  1. the team has PENDING franchise_pending_moves: they must be written into the save first (league office);
  2. Madden 27 is already running (pipeline/gpu_queue/process_check.is_madden_running);
  3. the team has exactly one game that week (games; season / week default to league_state's);
  4. the Mod Manager config and its `Mu Base` pack exist (pipeline/mod_packs.config_path, base_pack).
Then the game's pack is built with mod_packs (load_games -> choose -> build_pack). A dry run stops here and returns
the pack name and the command it would run. A real run also refuses while MMCModManager.exe is open (its UI saves its
own copy of the packs over the file), writes and selects the pack (mod_packs.write_pack), and starts

    cmd.exe /c start "" "<C:\\...\\MMCModManager.exe>" -launch "<pack>"

from WSL (cwd /mnt/c; `start` detaches it; the exe runs as Administrator, so Windows may ask for consent).

With **MU_LAUNCH_TASK** set, the game is started through that saved Task Scheduler task instead
(`schtasks /run /tn "<task>"`), because the manager needs elevation to re-point the game's `Data`
link for a pack switch and an unattended run loses that to the UAC prompt. `schtasks /run` cannot
pass arguments, so the task's own `-launch "<pack>"` is read back from its XML
(`schtasks /query /tn <task> /xml`) and the launch is **refused** (`TaskPackError`) when the task
launches another pack or its pack cannot be read; the result's `launch_task` records what the task
will actually apply (audit-h5 F1, 2026-11-13).

The manager's path: MMC_MOD_MANAGER_EXE (a WSL or Windows path to MMCModManager.exe) when set, else
mod_packs' MMC_MANAGER_DIR (default mod_packs.DEFAULT_MANAGER_DIR) + MMCModManager.exe. WSL paths under /mnt/<drive>/
become <DRIVE>:\\... for cmd.exe. The config: MMC_CONFIG, else mod_packs' search of the Windows user profiles.

    python3 -m pipeline.game_launch --team CAR [--season S --week W] [--dry-run]

Reads DATABASE_URL (default: the active franchise, db.franchises). Never writes the save.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

from pipeline import mod_packs
from pipeline.gpu_queue import process_check

MANAGER_EXE = "MMCModManager.exe"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# One detached process after Play Game (PRESS_CONFERENCE_PLAN §2.2): the reporters' judgments for the pressers
# just declined or approved, then the team's beat wakeup. Read-only-with-respect-to-the-save, and never inside a
# request JR waits on.
PRESS_WAKEUP_CODE = r"""
import json, sys
from newsroom import press_room

ids = json.loads(sys.argv[1])
team_id, season, week = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
conn_info = press_room._conn_info()
for conference_id in ids:
    try:
        press_room.close_effects(conn_info, conference_id, None)
    except Exception as e:
        print("press effects failed for %s: %s" % (conference_id, e))
try:
    from newsroom.swarm_dispatcher import SwarmDispatcher, build_weekly_assignment_brief
    dispatcher = SwarmDispatcher(debug_mode=False)
    brief = build_weekly_assignment_brief(conn_info, season=season, week=week)
    dispatcher.dispatch_team_local(team_id=team_id, brief=brief, season=season, week=week,
                                   live=True, save_to_db=True, max_workers=5)
except Exception as e:
    print("press wakeup failed for team %s: %s" % (team_id, e))
"""


def manager_exe() -> str:
    """The MMCModManager.exe path (WSL or Windows form) per the module docstring."""
    env = os.environ.get("MMC_MOD_MANAGER_EXE")
    if env:
        return env
    return os.path.join(os.environ.get("MMC_MANAGER_DIR", mod_packs.DEFAULT_MANAGER_DIR), MANAGER_EXE)


def windows_path(path: str) -> str:
    """/mnt/c/a/b -> C:\\a\\b; a path already in Windows form is kept."""
    m = re.match(r"^/mnt/([a-zA-Z])(/.*)?$", path)
    if m:
        return f"{m.group(1).upper()}:" + (m.group(2) or "/").replace("/", "\\")
    return path


def mod_packs_dir() -> str:
    """The Mod Manager's own folder, the working directory `-launch` needs: started from anywhere
    else, Frosty's executor fails to load the pack and the game never starts (2026-11-12,
    docs/reference/MUSE_EMBER_EVALUATION.md §2.2)."""
    exe = manager_exe()
    m = re.match(r"^([a-zA-Z]):[\\/](.*)$", exe)
    if m:                                   # a Windows path for the exe -> WSL form of its folder
        return "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/").rsplit("/", 1)[0]
    return os.path.dirname(exe) or mod_packs.DEFAULT_MANAGER_DIR


def cmd_exe() -> str:
    """The `cmd.exe` to run, resolved for the M-1331 trap (M-1349 F1): it is not on WSL's default
    PATH on JR's PC, so a bare name raised FileNotFoundError before the manager started. Falls
    back to the Windows System32 path when PATH has none, and to the bare name on a machine with
    neither (where the call itself will fail and say so)."""
    found = shutil.which("cmd.exe")
    if found:
        return found
    fallback = "/mnt/c/Windows/System32/cmd.exe"
    return fallback if os.path.exists(fallback) else "cmd.exe"


class TaskPackError(RuntimeError):
    """MU_LAUNCH_TASK is set but the task's own pack cannot be proven to be the requested one.

    `schtasks /run` cannot pass arguments, so the task always launches the pack hardcoded in its
    XML. Launching through it while asking for a different pack used to report the *requested* pack
    as applied while the game loaded the task's (audit-h5 F1, 2026-11-13). Nothing is started then.
    """


def launch_task() -> str:
    """MU_LAUNCH_TASK, stripped: the saved Task Scheduler task to launch through, or "" when unset.

    A blank value ("   ") is unset, not a task name: it used to reach `schtasks /run /tn "   "`
    (audit-h5 F4).
    """
    return (os.environ.get("MU_LAUNCH_TASK") or "").strip()


def task_xml(task: str, run=None) -> str:
    """The task's own XML as text, or "" when it cannot be read.

    `schtasks /query /tn <task> /xml` writes UTF-16 (with or without a BOM on the WSL side); the
    bytes are decoded here so the `-launch` argument can be read. Read-only, and injectable.
    """
    runner = run or subprocess.run
    try:
        res = runner([schtasks_exe(), "/query", "/tn", task, "/xml"], capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    if getattr(res, "returncode", 1) != 0:
        return ""
    out = getattr(res, "stdout", "") or ""
    if isinstance(out, bytes):
        if out[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return out.decode("utf-16", "replace")
        return out.decode("utf-16-le", "replace") if b"\x00" in out else out.decode("utf-8", "replace")
    return str(out)


def task_pack(task: str, run=None, xml=None) -> str:
    """The pack named by the saved task's own `-launch` argument, or "" when it cannot be verified."""
    text = task_xml(task, run=run) if xml is None else xml
    m = re.search(r'-launch\s+(?:(?:&quot;|&#34;|"|\')\s*)?([^"<\'>&]+)', text or "", re.IGNORECASE)
    return (m.group(1).strip() if m else "")


def task_provenance(task: str, pack: str, run=None, xml=None) -> dict:
    """What the saved task will launch, checked against `pack`; raises TaskPackError when it can't be
    proven to be `pack`.

    `{"name": <task>, "pack": <the task's own -launch pack>, "verified": True}` is what a caller
    records as the launch's actual pack provenance — never the request (audit-h5 F1).
    """
    actual = task_pack(task, run=run, xml=xml)
    if not actual:
        raise TaskPackError(
            f"MU_LAUNCH_TASK={task!r} is set but its -launch pack cannot be read (schtasks /query /tn "
            f"{task!r} /xml): refusing to launch {pack!r} through it, because the task would start "
            f"whatever pack it was saved with")
    if actual.casefold() != (pack or "").casefold():
        raise TaskPackError(
            f"MU_LAUNCH_TASK={task!r} launches {actual!r}, not the requested {pack!r}: refusing, "
            f"because schtasks /run cannot pass a different pack to the task")
    return {"name": task, "pack": actual, "verified": True}


def command(exe: str, pack: str, run=None) -> list:
    """How the game is started with `pack`: the manager's own `-launch`, or — with MU_LAUNCH_TASK — a
    saved Task Scheduler task that runs the manager elevated.

    On JR's PC the manager needs elevation to re-point the game's `Data` link when the requested pack
    is not the applied one, and an unattended run loses that to the UAC prompt's ~2 min timeout
    ("The operation was canceled by the user", Frosty's crashlog; P4-06, 2026-11-13). A task with
    RunLevel HighestAvailable starts the same command with no prompt. The task's own arguments carry
    the pack (`-launch "<pack>"`), because `schtasks /run` cannot pass arguments of its own — so the
    task is only used when its own pack is the requested one (task_provenance), and TaskPackError
    refuses the launch otherwise. `run` is the schtasks runner (injectable; tests never touch Windows).
    """
    task = launch_task()
    if task:
        task_provenance(task, pack, run=run)
        return [schtasks_exe(), "/run", "/tn", task]
    return [cmd_exe(), "/c", "start", "", windows_path(exe), "-launch", pack]


def schtasks_exe() -> str:
    """The `schtasks.exe` to run; like cmd_exe(), it is not on WSL's PATH by default."""
    found = shutil.which("schtasks.exe")
    if found:
        return found
    fallback = "/mnt/c/Windows/System32/schtasks.exe"
    return fallback if os.path.exists(fallback) else "schtasks.exe"


def command_text(argv: list) -> str:
    """The command as one line: cmd.exe /c start "" "<exe>" -launch "<pack>", or schtasks /run /tn "<task>"."""
    if len(argv) >= 4 and argv[1] == "/run" and argv[2] == "/tn":
        return f'{argv[0]} /run /tn "{argv[3]}"'
    return f'{argv[0]} {argv[1]} {argv[2]} "" "{argv[4]}" {argv[5]} "{argv[6]}"'


def pending_moves(cur, team: str) -> int:
    cur.execute("""SELECT count(*) FROM franchise_pending_moves m JOIN teams t ON t.id = m.team_id
                   WHERE t.abbreviation = %s AND m.status = 'PENDING'""", (team,))
    row = cur.fetchone()
    return int(row[0] if row else 0)


def _result(pack=None, cmd=None, started=False, refused=None, game=None, launch_task_info=None) -> dict:
    return {"pack": pack, "command": cmd, "started": started, "refused": refused, "game": game,
            "launch_task": launch_task_info}


def task_record(pack: str):
    """The launch-task record for a result: what the task will launch, and whether it was verified.

    `verified` is False when the XML could not be read or names another pack — the receipt then
    says the request was never proven to be the applied pack (audit-h5 F1)."""
    task = launch_task()
    if not task:
        return None
    try:
        return task_provenance(task, pack)
    except TaskPackError:
        return {"name": task, "pack": task_pack(task) or None, "verified": False}


def _launch(cur, team: str, season, week, dry_run: bool) -> dict:
    team = (team or "").upper().strip()
    n = pending_moves(cur, team)
    if n:
        return _result(refused=f"{team} has {n} pending move{'s' if n != 1 else ''}: the league office must write "
                               f"them into the save first")
    if process_check.is_madden_running():
        return _result(refused="Madden 27 is already running")
    if season is None or week is None:
        s, w = mod_packs.current_week(cur)
        season = s if season is None else season
        week = w if week is None else week
    games = mod_packs.load_games(cur, season, week, team)
    if len(games) != 1:
        return _result(refused=f"{team} has {len(games)} games in {season} week {week} (need exactly one)")
    g = games[0]
    game = {"id": g.id, "season": g.season, "week": g.week, "home": g.home, "away": g.away,
            "game_time": g.game_time, "game_type": g.game_type}
    choice = mod_packs.choose(g)
    pack = choice.pack_name
    try:
        argv = command(manager_exe(), pack)
    except TaskPackError as e:
        return _result(pack, refused=str(e), game=game, launch_task_info=task_record(pack))
    text = command_text(argv)
    task_info = task_record(pack) if launch_task() else None
    try:
        path = mod_packs.config_path()
        entries = mod_packs.build_pack(mod_packs.base_pack(path), choice)
    except (SystemExit, OSError, KeyError, ValueError) as e:
        return _result(pack, text, refused=f"mod pack: {e}", game=game, launch_task_info=task_info)
    if dry_run:
        return _result(pack, text, game=game, launch_task_info=task_info)
    try:
        if mod_packs.manager_running():
            return _result(pack, text, refused="MMCModManager.exe is open; close it first (it saves its own copy "
                                               "of the packs)", game=game, launch_task_info=task_info)
    except SystemExit as e:
        return _result(pack, text, refused=str(e), game=game, launch_task_info=task_info)
    mod_packs.write_pack(path, pack, entries)
    subprocess.run(argv, check=True, cwd=mod_packs_dir())
    return _result(pack, text, started=True, game=game, launch_task_info=task_info)


def _commit(cur) -> None:
    conn = getattr(cur, "connection", None)
    if conn is not None:
        conn.commit()


def _press_payload(cur, team: str, result: dict):
    """Decline JR's unstarted presser (Play Game, §2.2) and return (conference ids, team id, season, week) for the
    detached judgments + beat wakeup, or None when nothing was open. Table missing -> no decline, no spawn."""
    from newsroom import press_room
    game = result.get("game") or {}
    season, week = int(game.get("season") or 0), int(game.get("week") or 0)
    if not season or not week:
        return None
    aliases = {"ARI": "AZ", "CRD": "AZ", "WSH": "WAS", "WTC": "WAS"}
    cur.execute("/* q:launch_team */ SELECT id FROM teams WHERE abbreviation IN (%s, %s)",
                (team, aliases.get(team, team)))
    row = cur.fetchone()
    if not row:
        return None
    team_id = int(row[0])
    ids = press_room.decline_open_for_launch(cur, team_id, season)
    return (ids, team_id, season, week) if ids else None


def _spawn_press_wakeup(payload) -> None:
    ids, team_id, season, week = payload
    subprocess.Popen(
        [sys.executable, "-c", PRESS_WAKEUP_CODE, json.dumps(ids), str(team_id), str(season), str(week)],
        cwd=ROOT, env={**os.environ}, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def launch(team, season=None, week=None, dry_run=False, cur=None) -> dict:
    """Writes the game's mod pack and starts Madden through the Mod Manager (see the module docstring). A real launch
    also counts JR's unstarted presser as declined and starts the judgments and the beat wakeup, detached."""
    team = (team or "").upper().strip()
    if cur is not None:
        out = _launch(cur, team, season, week, dry_run)
        payload = None
        if not dry_run and not out.get("refused"):
            try:
                payload = _press_payload(cur, team, out)
            except Exception as e:      # noqa: BLE001 - the press hook never stops Play Game
                print(f"⚠️  press conference not declined before launch: {e}")
        _commit(cur)
        if payload:
            _spawn_press_wakeup(payload)
        return out
    with mod_packs.connect() as conn, conn.cursor() as c:
        out = _launch(c, team, season, week, dry_run)
        payload = None
        if not dry_run and not out.get("refused"):
            try:
                payload = _press_payload(c, team, out)
            except Exception as e:      # noqa: BLE001
                print(f"⚠️  press conference not declined before launch: {e}")
    if payload:
        _spawn_press_wakeup(payload)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Launch JR's game through the MMC Mod Manager")
    ap.add_argument("--team", required=True, help="team abbreviation")
    ap.add_argument("--season", type=int)
    ap.add_argument("--week", type=int)
    ap.add_argument("--dry-run", action="store_true", help="build the pack and command; write and run nothing")
    args = ap.parse_args(argv)
    out = launch(args.team, args.season, args.week, dry_run=args.dry_run)
    print(json.dumps(out, indent=2))
    if out["refused"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
