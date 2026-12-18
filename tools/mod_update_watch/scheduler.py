"""Reusable new-PC scheduler scaffolding for the mod-update watcher (no PC-1 task creation).

PC-1 is being migrated, so this module only **renders** a daily Windows Task Scheduler XML template
plus ``schtasks``/PowerShell/cron install commands; it never registers, edits or runs a task by
default. CLI ``install-scheduler --dry-run`` prints what would be created and refuses to write or
invoke anything; ``--apply`` is refused in this build (apply the printed template on the new PC,
see docs/in_progress/MOD_UPDATE_WATCHER_PLAN.md §7).
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from tools.mod_update_watch import WATCHER_LABEL
from tools.mod_update_watch.web_updates import DEFAULT_NEWS_URL

DEFAULT_TASK_NAME = "ProjectMu-ModUpdateWatch"
DEFAULT_DAILY_TIME = "09:00"
DEFAULT_REPO_PLACEHOLDER = r"C:\Users\<NEW_PC_USER>\Project-Mu"
DEFAULT_WSL_REPO_PLACEHOLDER = "/mnt/c/Users/<NEW_PC_USER>/Project-Mu"
DEFAULT_DISTRO_PLACEHOLDER = "<WSL_DISTRO>"
DEFAULT_COORD_DB_REL = "data/coord/mu_coord.db"
DEFAULT_STATE_REL = "data/mod_update_watch/state.json"
DEFAULT_REPORT_REL = "data/mod_update_watch/last_report.json"


def _normalise_time(value):
    text = str(value or DEFAULT_DAILY_TIME).strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"--time expects HH:MM (24-hour), got {value!r}")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(f"--time expects HH:MM (24-hour), got {value!r}") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"--time out of range (00:00..23:59): {value!r}")
    return f"{hour:02d}:{minute:02d}"


def _windows_to_wsl_path(path):
    text = str(path or "").strip()
    if len(text) >= 3 and text[1] == ":" and text[2] in ("\\", "/"):
        drive = text[0].lower()
        rest = text[3:].replace("\\", "/").strip("/")
        return f"/mnt/{drive}/{rest}" if rest else f"/mnt/{drive}"
    if text.startswith("/"):
        return text
    return None


def build_command_args(*, label=WATCHER_LABEL, box="pc1", lease_ttl=600, news_url=DEFAULT_NEWS_URL,
                       coord_db=DEFAULT_COORD_DB_REL, state=DEFAULT_STATE_REL,
                       report_path=DEFAULT_REPORT_REL, apply=True, post=True, rebuild=True):
    args = [
        "live",
        "--news-url", str(news_url),
        "--coord-db", str(coord_db),
        "--state", str(state),
        "--report-path", str(report_path),
        "--label", str(label),
        "--box", str(box),
        "--lease-ttl", str(int(lease_ttl)),
    ]
    if apply:
        args.append("--apply")
    if not post:
        args.append("--no-post")
    if not rebuild:
        args.append("--no-rebuild")
    args.append("--json")
    return args


def render_scheduler_template(
    *,
    task_name=DEFAULT_TASK_NAME,
    daily_time=DEFAULT_DAILY_TIME,
    repo_dir=DEFAULT_REPO_PLACEHOLDER,
    wsl_repo_dir=None,
    distro=DEFAULT_DISTRO_PLACEHOLDER,
    python="python3",
    label=WATCHER_LABEL,
    box="pc1",
    lease_ttl=600,
    news_url=DEFAULT_NEWS_URL,
    coord_db=DEFAULT_COORD_DB_REL,
    state=DEFAULT_STATE_REL,
    report_path=DEFAULT_REPORT_REL,
    apply=True,
    post=True,
    rebuild=True,
):
    """Render the XML + install command templates without creating or running anything."""
    time_text = _normalise_time(daily_time)
    repo_dir = str(repo_dir or DEFAULT_REPO_PLACEHOLDER)
    if wsl_repo_dir is None:
        converted = _windows_to_wsl_path(repo_dir)
        wsl_repo_dir = converted if converted else DEFAULT_WSL_REPO_PLACEHOLDER
    wsl_repo_dir = str(wsl_repo_dir)
    distro = str(distro or DEFAULT_DISTRO_PLACEHOLDER)
    live_args = build_command_args(
        label=label, box=box, lease_ttl=lease_ttl, news_url=news_url,
        coord_db=coord_db, state=state, report_path=report_path,
        apply=apply, post=post, rebuild=rebuild,
    )
    posix_live = " ".join([str(python), "-m", "tools.mod_update_watch"] + [str(a) for a in live_args])
    # Quote the bash -lc payload so the WSL invocation is one Windows command argument.
    wsl_payload = f"cd {wsl_repo_dir} && {posix_live}"
    wsl_exe = "wsl.exe"
    wsl_args = [wsl_exe]
    if distro and not distro.startswith("<"):
        wsl_args += ["-d", distro]
    wsl_args += ["--", "bash", "-lc", wsl_payload]
    # Task Scheduler <Arguments> is one string; quote each WSL argument so the bash payload stays one arg.
    arguments = " ".join('"' + str(a).replace('"', '\\"') + '"' for a in wsl_args[1:])
    working_dir = repo_dir
    start_boundary = f"2026-01-01T{time_text}:00"
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Project Mu daily Madden 27 Title Update watcher (EA official news page -> MmcHarness info -> audit/rebuild; no save/DB writes).</Description>
    <Author>Project Mu</Author>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{escape(start_boundary)}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>true</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(wsl_exe)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(working_dir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
    schtasks_create = (
        f'schtasks /Create /TN "{task_name}" /SC DAILY /ST {time_text} '
        f'/TR "{wsl_exe} {" ".join(wsl_args[1:])}" /RL LIMITED /F'
    )
    ps_command = (
        f"$action = New-ScheduledTaskAction -Execute '{wsl_exe}' "
        f"-Argument '{arguments.replace(chr(39), chr(39) * 2)}' -WorkingDirectory '{working_dir.replace(chr(39), chr(39) * 2)}'; "
        f"$trigger = New-ScheduledTaskTrigger -Daily -At '{time_text}'; "
        f"Register-ScheduledTask -TaskName '{task_name}' -Action $action -Trigger $trigger "
        "-RunLevel Limited -Description 'Project Mu daily Madden 27 mod-update watcher'"
    )
    cron_hour, cron_minute = (int(x) for x in time_text.split(":"))
    cron_line = f"{cron_minute} {cron_hour} * * * cd {wsl_repo_dir} && {posix_live}"
    return {
        "schema": 1,
        "kind": "mod_update_watch.scheduler_template",
        "task_name": task_name,
        "schedule": "daily",
        "daily_time": time_text,
        "start_boundary": start_boundary,
        "repo_dir": repo_dir,
        "wsl_repo_dir": wsl_repo_dir,
        "distro": distro,
        "python": python,
        "label": label,
        "box": box,
        "news_url": news_url,
        "coord_db": coord_db,
        "state": state,
        "report_path": report_path,
        "working_dir": working_dir,
        "live_args": live_args,
        "wsl_command": wsl_args,
        "task_xml": xml,
        "install_commands": {
            "schtasks": schtasks_create,
            "powershell": ps_command,
            "cron": cron_line,
            "taskscheduler_xml": "Import-ScheduledTask -TaskName '<task>' -Xml (Get-Content <rendered.xml> -Raw) "
                                 "# or Task Scheduler GUI: Import Task...",
        },
        "placeholders": {
            "NEW_PC_USER": "replace with the new PC's Windows user name",
            "WSL_DISTRO": "replace with the WSL distro name (e.g. Ubuntu) or omit to use the default distro",
        },
        "dry_run": True,
        "created": False,
        "writes": [],
        "notes": [
            "PC-1 is being migrated: no Task Scheduler task is created on PC-1 by this scaffolding.",
            "Rendered only: --apply/registration is refused in this build. On the new PC, replace the "
            "<NEW_PC_USER>/<WSL_DISTRO> placeholders and import the XML or run the schtasks/PowerShell "
            "command in that PC's own session (daily schedule).",
            "The live runner needs the coordination plane database/daemon and the repo's .venv python "
            "if different from python3; adjust --python/--repo-dir on the new PC.",
            "No paid API, no save/Postgres access; the watcher only reads EA's official news page, "
            "MmcHarness info (under a short pc:pc1/harness lease), and local metadata.",
        ],
    }


def install_scheduler(*, dry_run=True, allow_apply=False, **kwargs):
    """Render the template; never creates a task. Applying is refused in this build."""
    template = render_scheduler_template(**kwargs)
    if not dry_run or allow_apply:
        return {
            "ok": False,
            "refused": True,
            "dry_run": bool(dry_run),
            "created": False,
            "reason": ("refusing to register/edit a scheduled task: PC-1 is being migrated and this "
                       "build only renders reusable new-PC scaffolding; run with --dry-run (default) "
                       "and apply the printed template on the new PC"),
            "template": template,
        }
    return {
        "ok": True,
        "refused": False,
        "dry_run": True,
        "created": False,
        "writes": [],
        "message": "dry-run: nothing created; printed rendered Task Scheduler XML and install commands",
        "template": template,
    }
