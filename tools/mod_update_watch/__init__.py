"""Madden 27 update watcher + mod/SDK maintenance agent (offline-first).

Design and operating rules: ``docs/in_progress/MOD_UPDATE_WATCHER_PLAN.md``.
CLI: ``python3 -m tools.mod_update_watch <command> --help``.

Everything defaults to a **dry run**: detection reads local metadata only, the harness probe is
opt-in (``--probe-harness`` / an injected ``--info-json`` receipt), pack swaps write nothing without
``--apply``, and board/ntfy notifications are composed but not sent unless an explicit hook runs
them. Nothing here launches Madden, MMC, the pilot or a save/DB writer.
"""
import datetime as dt
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SCHEMA_VERSION = 1
PROJECT = "mu_mod_update_watch"

DEFAULT_STATE_PATH = os.path.join(ROOT, "data", "mod_update_watch", "state.json")
DEFAULT_REPORT_PATH = os.path.join(ROOT, "data", "mod_update_watch", "last_report.json")
DEFAULT_KNOWN_BUILDS = os.path.join(ROOT, "data", "mod_update_watch", "known_builds.json")
DEFAULT_BUILDS_DIR = os.path.join(ROOT, "data", "mod_builds")

# Windows-side defaults (read-only metadata only; never executed by this package).
DEFAULT_GAME_DIR = "/mnt/c/Program Files/EA Games/Madden NFL 27"
DEFAULT_EA_LOG_DIR = "/mnt/c/Users/jrere/AppData/Local/EADesktop/logs"
DEFAULT_MANAGER_DIR = "/mnt/c/Madden27Modding/MMC_Modding_Tools_v1.1.0.7/MMC_ModManager_v1.1.0.7"
DEFAULT_EDITOR_DIR = "/mnt/c/Madden27Modding/MMC_Modding_Tools_v1.1.0.7/MMC_Editor_v1.1.0.7"
DEFAULT_CONFIG_PATH = "/mnt/c/Users/jrere/AppData/Local/MMC/manager_config.json"
DEFAULT_COORD_DB = os.path.join(ROOT, "data", "coord", "mu_coord.db")

MODEL_ID = "deepseek-v4.1-flash"
WATCHER_LABEL = "mod-update-watcher"


def utc_now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def state_path():
    return os.environ.get("MU_MOD_UPDATE_WATCH_STATE") or DEFAULT_STATE_PATH


def env_path(name, default):
    return os.environ.get(name) or default
