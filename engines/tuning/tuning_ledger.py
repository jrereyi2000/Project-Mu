"""The tuning ledger: every frozen constant with its value, its version and the receipt that set it.

CLOSE_OUT_CHECKLIST P6-03 (the record) and P6-05 (the freeze declaration that cites it). Tables from
`db/migrations/2027_03_01_tuning_ledger.sql`, mirrored in `db/init_db.sql`. Caller-owned transaction: an explicit
psycopg cursor on a NON-autocommit connection. Nothing here connects, commits, seeds or migrates.

The contract is **one row per (constant, version)**. Re-recording a pair is refused unless the caller asks to
replace it, and a version that has been frozen can never be replaced: P6-05's rule is "no constant changes without
a versioned, documented migration", so a correction goes to a new version. `populate` restores a whole snapshot —
the constants and, after them, the snapshot's own freeze declarations (`restore_freezes`) — so a rebuild from
`data/tuning/frozen.json` keeps the P6-05 freeze instead of dropping it on the next `export`.

A constant has to be **declared** before it can be recorded. `DECLARED` names each one with its type (int, float,
bool or enum, the four types P6-03's run needs) and, for an enum, the allowed members; the value is validated and
canonicalised against that declaration. Floats are stored canonically, so 0.60 and 0.6 are the same recorded
value and `diff` never reports a formatting change as a constant move. Adding the next frozen constant is one
`declare(...)` line here, or a `DECLARED` entry written out.

Nothing else is inferred: the report path and the run label are arguments. The actor (`set_by`) is the argument,
else `MU_SET_BY`, else `MU_AGENT_MODEL`, and there is no literal 'JR' fallback (the switchboard's rule, D5).

  record(cur, constant, value, version, *, unit=None, season=None, scope=None, report_path=None, run_label=None,
         note=None, set_by=None, replace=False) -> row
  record_many(cur, rows, version, *, ...) -> [row]        one batch under one version and receipt
  show(cur, *, constant=None, version=None) -> [row]      latest row per constant by default
  diff(cur, version_a, version_b) -> [{constant_name, status, before, after}]
  freeze(cur, version, *, set_by=None, report_path=None, run_label=None, note=None, replace=False) -> row
  restore_freezes(cur, freezes, *, replace=False) -> [row]  re-instate snapshot declarations verbatim
  frozen(cur, version) -> row | None, is_frozen(cur, version) -> bool
  installed(cur) -> bool, declaration(name) -> Declaration, canonical_value(name, value) -> str, actor(name=None)

Rollback: `DROP TABLE tuning_ledger_freezes, tuning_ledger`.
"""
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

TABLE = "tuning_ledger"
FREEZES = "tuning_ledger_freezes"
VALUE_TYPES = ("int", "float", "bool", "enum")
UNATTRIBUTED = "unattributed"

COLUMNS = ("id", "constant_name", "value", "value_type", "unit", "version", "season", "scope",
           "report_path", "run_label", "set_by", "set_at", "note")
FREEZE_COLUMNS = ("version", "frozen_by", "frozen_at", "report_path", "run_label", "note")

CONSTANT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\[\]]{0,127}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:+-]{0,63}$")
BOOL_WORDS = {"true": "true", "yes": "true", "1": "true",
              "false": "false", "no": "false", "0": "false"}


class LedgerError(RuntimeError):
    """Base class: bad input, an unknown constant or a value its declaration refuses."""


class NotInstalled(LedgerError):
    """The migration is not applied in this database."""


class UnknownConstant(LedgerError):
    """The constant is not declared, so its type cannot be validated."""


class InvalidValue(LedgerError):
    """The value, version or another field does not meet the declaration's rule."""


class DuplicateEntry(LedgerError):
    """(constant, version) already has a row and replace was not asked for."""


class FrozenVersion(LedgerError):
    """The version is frozen (P6-05): its rows are immutable and a change needs a new version."""


class MissingVersion(LedgerError):
    """No row of the ledger carries that version."""


@dataclass(frozen=True)
class Declaration:
    name: str
    value_type: str
    unit: str | None = None
    values: tuple = ()
    description: str = ""


DECLARED = {}


def _declaration(name, value_type, *, unit=None, values=(), description=""):
    if value_type not in VALUE_TYPES:
        raise LedgerError(f"{name}: value_type must be one of {', '.join(VALUE_TYPES)}, not {value_type!r}")
    if value_type == "enum" and not values:
        raise LedgerError(f"{name}: an enum declaration needs its allowed values")
    return Declaration(name=name, value_type=value_type, unit=unit, values=tuple(values),
                       description=description)


def declare(name, value_type, *, unit=None, values=(), description=""):
    """Declare a constant so it can be recorded. Returns the declaration."""
    if not CONSTANT_RE.fullmatch(name or ""):
        raise LedgerError(f"invalid constant name {name!r}")
    decl = _declaration(name, value_type, unit=unit, values=values, description=description)
    DECLARED[name] = decl
    return decl


def declaration(name):
    decl = DECLARED.get(name)
    if decl is None:
        raise UnknownConstant(
            f"{name} is not a declared tuning constant: add its declaration (name, value_type, unit) to "
            f"engines/tuning/tuning_ledger.py's DECLARED registry before it can be recorded")
    return decl


# The frozen constants P6-03 records. P3-08's receipt set TALK_STALL (docs/reference/TUNING_LEDGER.md); P6-03
# registers P4-06/P4-07 supersim, PROTORUNC's 20 clearances, RETIRE_ACTIVE guards, P5-12 FA sensitivities,
# trade-pacing limits, P7-01 roster limits, and P1-09/P1-10/P8-10 media/inbox budgets.
_BOOL_FEATURES = (
    "producers", "profiles", "evolution", "focus_refresh", "coach_loop", "player_loop",
    "owner_patience", "owner_hiring", "coaching_tree_hiring", "owner_spending",
    "owner_meddling", "scout_directors", "media_voters",
)
_RELATIONSHIP_DELTAS = (
    "interaction.mixed.meaningful", "interaction.mixed.routine",
    "interaction.negative.meaningful", "interaction.negative.routine",
    "interaction.positive.meaningful", "interaction.positive.routine",
    "promise.broken", "promise.kept",
    "treatment.consultation.mixed", "treatment.consultation.negative", "treatment.consultation.positive",
    "treatment.dismissal.mixed", "treatment.dismissal.negative", "treatment.dismissal.positive",
    "treatment.disrespect.mixed", "treatment.disrespect.negative", "treatment.disrespect.positive",
    "treatment.recognition.mixed", "treatment.recognition.negative", "treatment.recognition.positive",
    "treatment.support.mixed", "treatment.support.negative", "treatment.support.positive",
)
_REACTION_SEVERITIES = ("eager", "encouraged", "frustrated", "mixed", "neutral", "uncertain")
_ATTACHMENT_TIERS = ("weak", "established", "strong")
_CONTRACT_TIERS = ("none", "weak", "established", "strong")
_DEV_LEARNING_WEIGHTS = ("drive", "film", "technical_preparation", "coasting", "teaching", "qb_teaching", "mentor")
_DEV_OPP_WEIGHTS = ("youth_developer", "team_vision", "scheme_tendency")
_RETIRE_GROUPS = ("QB", "RB", "WR", "TE", "OL", "DL", "LB", "DB", "SPEC")
_RETIRE_ATTACH_TIERS = ("EARNED", "DEEP", "NONE", "WEAK", "ESTABLISHED", "STRONG")
_RETIRE_POLICY_KNOTS = {
    "QB": (24, 29, 34, 38, 42), "RB": (23, 27, 30, 33, 37), "WR": (23, 27, 30, 33, 37),
    "TE": (23, 29, 32, 35, 39), "OL": (23, 29, 32, 35, 39), "DL": (23, 29, 32, 35, 39),
    "LB": (23, 28, 31, 34, 38), "DB": (23, 28, 31, 34, 38), "SPEC": (24, 30, 37, 40, 44),
}
_RETIRE_ACTIVE_KNOTS = {
    "QB": (24, 28, 32, 36, 40), "RB": (24, 27, 30, 33, 36), "WR": (24, 27, 30, 33, 36),
    "TE": (24, 28, 31, 34, 38), "OL": (24, 28, 31, 34, 38), "DL": (24, 28, 31, 34, 38),
    "LB": (24, 27, 30, 33, 37), "DB": (24, 27, 30, 33, 37), "SPEC": (24, 29, 34, 39, 44),
}
_RETIRE_POLICY_POSITIONS = (
    "C", "CB", "DT", "FB", "FS", "HB", "K", "LE", "LEDG", "LG", "LOLB", "LS", "LT",
    "MIKE", "MLB", "P", "QB", "RE", "REDG", "RG", "ROLB", "RT", "SAM", "SS", "TE", "WILL", "WR",
)
_RETIRE_ACTIVE_POSITIONS = (
    "C", "CB", "DB", "DE", "DL", "DT", "FB", "FS", "G", "HB", "ILB", "K", "LB", "LE", "LEDG", "LG",
    "LOLB", "LS", "LT", "MIKE", "MLB", "NT", "OG", "OL", "OLB", "OT", "P", "QB", "RB", "RE", "REDG",
    "RG", "ROLB", "RT", "S", "SAF", "SAM", "SS", "T", "TE", "WILL", "WR",
)
_PROGRESSION_BANDS = ("<=23", "24-26", "27-29", "30-31", "32-33", "34+")
_P4_SUPERSIM_NAMES = frozenset({
    "supersim_pass_play.throwto_weight_playbook_odds",
    "supersim_pass_play.throwto_weight_matchup_odds",
    "supersim_pass_play.short_pass_yardage",
    "supersim_pass_play.openreceiver_maxinitialyac_distance",
    "supersim_receiver_routes.rb_flat_left.y",
    "supersim_receiver_routes.rb_flat_right.y",
    "supersim_receiver_routes.rb_angle.y",
    "supersim_receiver_routes.swing_left.y",
    "supersim_receiver_routes.swing_right.y",
    "supersim_fumble_offenserecover_chance.max_player1",
    "supersim_fumble_offenserecover_chance.min_player1",
    "supersim_receiver_routes.max_route_distance_variance_percent",
})


def _parse_recipe_ebx(raw_text, recipe_path):
    """Parse P4 recipe JSON text into {asset.field: value}, raising LedgerError on malformed input."""
    try:
        recipe = json.loads(raw_text)
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise LedgerError(f"cannot read P4 recipe {recipe_path}: {err}") from err
    if not isinstance(recipe, dict):
        raise LedgerError(f"cannot read P4 recipe {recipe_path}: expected a JSON object")
    ops = recipe.get("ops", [])
    if not isinstance(ops, list):
        raise LedgerError(f"cannot read P4 recipe {recipe_path}: expected 'ops' list")
    out = {}
    try:
        for op in ops:
            if not isinstance(op, dict):
                raise LedgerError(f"cannot read P4 recipe {recipe_path}: expected object in 'ops'")
            if op.get("op") != "ebx-set":
                continue
            asset = op["asset"].rsplit("/", 1)[-1]
            out[f"{asset}.{op['path']}"] = op["value"]
    except (KeyError, TypeError, AttributeError) as err:
        raise LedgerError(f"cannot read P4 recipe {recipe_path}: {err}") from err
    return out


def _load_recipe_ebx(recipe_path):
    try:
        raw_text = Path(recipe_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise LedgerError(f"cannot read P4 recipe {recipe_path}: {err}") from err
    return _parse_recipe_ebx(raw_text, recipe_path)


_GRADES = ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-", "F", "F-")
# 156 supersim assets with non-primary base_op constants (2,172 total); the 157th asset holds only primaries.
_P4_RECIPE_DECLARED = (
    ('supersim_blitz_left', ('deep_left_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_blitz_middle', ('deep_middle_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_blitz_right', ('deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_breaktackle_def_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_ballcarriervision', 'player1_carry', 'player1_change_of_direction', 'player1_fightforyards', 'player1_overallrating', 'player1_strength', 'player1_trucking', 'player1_weight', 'player2_awareness', 'player2_change_of_direction', 'player2_hitpower', 'player2_overallrating', 'player2_playaction', 'player2_pursuit', 'player2_strength', 'player2_tackle', 'player2_weight'), ()),
    ('supersim_breaktackle_kr_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_ballcarriervision', 'player1_change_of_direction', 'player1_kickreturn', 'player2_pursuit', 'player2_tackle'), ()),
    ('supersim_breaktackle_pr_chance', ('max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_jukemove', 'player1_kickreturn', 'player1_speed', 'player1_spinmove', 'player1_trucking', 'player2_agility', 'player2_awareness', 'player2_hitpower', 'player2_playrecognition', 'player2_pursuit', 'player2_strength', 'player2_tackle'), ()),
    ('supersim_breaktackle_qb_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaksack', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_devtrait', 'player1_fightforyards', 'player1_injury', 'player1_jukemove', 'player1_overallrating', 'player1_playrecognition', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_strength', 'player1_trucking', 'player1_tuckandrun', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_bighitter', 'player2_blockshedding', 'player2_change_of_direction', 'player2_devtrait', 'player2_finessemoves', 'player2_hitpower', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_weight'), ()),
    ('supersim_breaktackle_wr_chance', ('max_player1', 'max_player2', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_catchintraffic', 'player1_change_of_direction', 'player1_devtrait', 'player1_fightforyards', 'player1_injury', 'player1_jukemove', 'player1_overallrating', 'player1_playrecognition', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_strength', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_bighitter', 'player2_blockshedding', 'player2_carry', 'player2_change_of_direction', 'player2_devtrait', 'player2_hitpower', 'player2_jukemove', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_breaktdrun_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_breaktackle', 'player1_change_of_direction', 'player1_clutch', 'player1_overallrating', 'player1_speed', 'player2_acceleration', 'player2_awareness', 'player2_mancoverage', 'player2_overallrating', 'player2_speed', 'player2_tackle', 'player2_zonecoverage'), ()),
    ('supersim_breaktdrun_def_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2'), ()),
    ('supersim_breaktdrun_kr_chance', ('max_player1', 'min_player1', 'player1_acceleration', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_clutch', 'player1_kickreturn', 'player1_speed', 'player2_acceleration', 'player2_agility', 'player2_pursuit'), ()),
    ('supersim_breaktdrun_pr_chance', ('max_player1', 'min_player1', 'player1_acceleration', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_clutch', 'player1_kickreturn', 'player1_speed', 'player2_acceleration', 'player2_agility', 'player2_pursuit'), ()),
    ('supersim_breaktdrun_qb_chance', ('max_player1', 'max_player2', 'min_player1', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaksack', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_clutch', 'player1_confidence', 'player1_devtrait', 'player1_fightforyards', 'player1_jukemove', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_tuckandrun', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_overallrating', 'player2_playrecognition', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_tackle', 'player2_zonecoverage'), ()),
    ('supersim_breaktdrun_rb_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_clutch', 'player1_confidence', 'player1_consistency', 'player1_devtrait', 'player1_injury', 'player1_jukemove', 'player1_overallrating', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_strength', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_bighitter', 'player2_blockshedding', 'player2_carry', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_highmotor', 'player2_hitpower', 'player2_injury', 'player2_jukemove', 'player2_overallrating', 'player2_playrecognition', 'player2_pursuit', 'player2_speed', 'player2_spinmove', 'player2_stiffarm', 'player2_strength', 'player2_tackle', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_breaktdrun_wr_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_catch', 'player1_catchintraffic', 'player1_change_of_direction', 'player1_clutch', 'player1_confidence', 'player1_consistency', 'player1_devtrait', 'player1_fightforyards', 'player1_injury', 'player1_jukemove', 'player1_overallrating', 'player1_release', 'player1_routerunningdeep', 'player1_routerunningmedium', 'player1_routerunningshort', 'player1_spectacularcatch', 'player1_speed', 'player1_spinmove', 'player1_stiffarm', 'player1_strength', 'player1_toughness', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_confidence', 'player2_consistency', 'player2_highmotor', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_pursuit', 'player2_speed', 'player2_tackle', 'player2_toughness', 'player2_zonecoverage'), ()),
    ('supersim_elusivebreaktackle_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_devtrait', 'player1_fightforyards', 'player1_injury', 'player1_jukemove', 'player1_overallrating', 'player1_playrecognition', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_strength', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_bighitter', 'player2_blockshedding', 'player2_carry', 'player2_change_of_direction', 'player2_devtrait', 'player2_finessemoves', 'player2_hitpower', 'player2_jukemove', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_fatigue', ('MultiplierDefensiveCover', 'MultiplierWr', 'OLSubstitutionFatigueThreshold', 'QBSubstitutionFatigueThreshold'), ('HBSubstitutionFatigueThreshold', 'InsideRunFatigue', 'MultiplierDefensiveRush', 'MultiplierRb', 'PlayRunFatiguePerYard', 'PlayerTackleFatigue', 'RunBreakTackleFatigue', 'TESubstitutionFatigueThreshold', 'WRSubstitutionFatigueThreshold')),
    ('supersim_fieldgoal_block_chance', (), ('max_player1', 'max_player2')),
    ('supersim_fieldgoal_make_chance', ('min_player1', 'player1_awareness', 'player1_clutch', 'player1_factor', 'player1_kickaccuracy', 'player1_kickpower', 'player1_overallrating'), ('max_player1',)),
    ('supersim_fieldgoal_maxkick_yardage', ('max_player1', 'min_player1', 'player1_kickaccuracy', 'player1_kickpower', 'player1_overallrating'), ()),
    ('supersim_fieldgoal_minkick_yardage', ('max_player1', 'min_player1', 'player1_kickaccuracy', 'player1_kickpower', 'player1_overallrating'), ()),
    ('supersim_fieldgoal_play', ('fieldgoal_factor_max_distance', 'fieldgoal_factor_min_distance', 'fieldgoal_wind_effect', 'long_fieldgoal_block_boost', 'long_fieldgoal_distance'), ()),
    ('supersim_fumble_forcefumble_chance', ('max_player1', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_bighitter', 'player1_finessemoves', 'player1_hitpower', 'player1_overallrating', 'player1_powermoves', 'player1_pursuit', 'player1_strength', 'player1_tackle', 'player1_weight', 'player2_breaktackle', 'player2_carry', 'player2_catch', 'player2_catchintraffic', 'player2_change_of_direction', 'player2_playaction', 'player2_powermoves', 'player2_release', 'player2_routerunningmedium', 'player2_throwunderpressure', 'player2_trucking'), ('max_player2',)),
    ('supersim_injury', ('SeverityCareerEnding', 'SeverityCoupleGames', 'SeverityCouplePlays', 'SeverityCoupleQuarters', 'SeverityGameEnding', 'SeveritySeasonEnding', 'SeveritySeveralGames', 'SeverityWearModerate', 'SeverityWearSevere'), ()),
    ('supersim_injury_chance_def_cover', (), ('min_player1',)),
    ('supersim_injury_chance_def_tackle', ('min_player1',), ()),
    ('supersim_injury_chance_dline', (), ('min_player1',)),
    ('supersim_injury_chance_fumb_int_returner', ('min_player1',), ()),
    ('supersim_injury_chance_kick_returner', ('min_player1',), ()),
    ('supersim_injury_chance_kicker_fg_punt_blocked', ('min_player1',), ()),
    ('supersim_injury_chance_kicker_returner_fumble_td', ('min_player1',), ()),
    ('supersim_injury_chance_knockdown', ('min_player1',), ()),
    ('supersim_injury_chance_off_catch', ('min_player1', 'player1_weight'), ()),
    ('supersim_injury_chance_off_run', (), ('min_player1',)),
    ('supersim_injury_chance_off_tackle', ('min_player1',), ()),
    ('supersim_injury_chance_oline', (), ('min_player1',)),
    ('supersim_injury_chance_qb_sack', ('min_player1',), ()),
    ('supersim_kickoff_maxadditionalreturn_yardage', ('max_player1',), ()),
    ('supersim_kickoff_maxkick_yardage', ('max_player1', 'min_player1', 'player1_change_of_direction'), ()),
    ('supersim_kickoff_minadditionalreturn_yardage', ('max_player1', 'max_player2', 'min_player1', 'min_player2'), ()),
    ('supersim_kickoff_mininitialreturn_yardage', ('max_player1', 'min_player1'), ()),
    ('supersim_kickoff_minkick_yardage', ('min_player1',), ()),
    ('supersim_man_coverage_deep_middle', ('deep_left_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance'), ()),
    ('supersim_man_coverage_medium_left', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance'), ()),
    ('supersim_man_coverage_medium_middle', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_man_coverage_medium_right', ('deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_man_coverage_short_middle', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_man_coverage_short_right', ('short_left_zone_tackle_chance',), ()),
    ('supersim_pancakeblock_chance', ('max_player1', 'max_player2', 'player1_awareness', 'player1_leadblock', 'player1_passblockfinesse', 'player1_passblocking', 'player1_passblockpower', 'player1_runblockfinesse', 'player1_runblocking', 'player1_runblockpower', 'player1_strength', 'player2_awareness', 'player2_blockshedding', 'player2_overallrating', 'player2_playrecognition', 'player2_pursuit', 'player2_strength', 'player2_tackle'), ()),
    ('supersim_pass_avoidbrokenplayon1missedblock_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_breaksack', 'player1_devtrait', 'player1_playaction', 'player1_sensepressure_awareness', 'player1_sensepressure_poise', 'player1_throwontherun', 'player1_throwunderpressure', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_finessemoves', 'player2_highmotor', 'player2_overallrating', 'player2_powermoves', 'player2_pursuit'), ()),
    ('supersim_pass_avoidbrokenplayon2missedblocks_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_awareness', 'player1_breaksack', 'player1_overallrating', 'player1_sensepressure_awareness', 'player1_sensepressure_poise', 'player1_throwunderpressure', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_finessemoves', 'player2_overallrating'), ()),
    ('supersim_pass_avoidbrokenplayon3plusmissedblocks_chance', ('max_player1', 'min_player1', 'player1_awareness', 'player1_breaksack', 'player1_overallrating', 'player1_sensepressure_awareness', 'player1_sensepressure_poise', 'player1_throwunderpressure', 'player2_acceleration', 'player2_agility', 'player2_finessemoves', 'player2_overallrating'), ()),
    ('supersim_pass_avoidsack_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_breaksack', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_clutch', 'player1_confidence', 'player1_consistency', 'player1_devtrait', 'player1_injury', 'player1_jukemove', 'player1_overallrating', 'player1_playaction', 'player1_sensepressure_awareness', 'player1_sensepressure_poise', 'player1_strength', 'player1_throwontherun', 'player1_throwunderpressure', 'player1_toughness', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_blockshedding', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_dlbullrush', 'player2_dlspin', 'player2_dlswim', 'player2_finessemoves', 'player2_highmotor', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_strength', 'player2_tackle', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_pass_c_rushblocked_chance', ('max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_clutch', 'player1_confidence', 'player1_devtrait', 'player1_impactblock', 'player1_leadblock', 'player1_overallrating', 'player1_passblockfinesse', 'player1_passblocking', 'player1_passblockpower', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_devtrait', 'player2_finessemoves', 'player2_highmotor', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_weight'), ()),
    ('supersim_pass_catch_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_catch', 'player1_catchintraffic', 'player1_devtrait', 'player1_dropopenpass', 'player1_height', 'player1_jump', 'player1_overallrating', 'player1_release', 'player1_routerunningdeep', 'player1_routerunningmedium', 'player1_routerunningshort', 'player1_spectacularcatch', 'player1_speed', 'player1_strength', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_carry', 'player2_height', 'player2_highmotor', 'player2_hitpower', 'player2_jump', 'player2_mancoverage', 'player2_overallrating', 'player2_playball', 'player2_playrecognition', 'player2_press', 'player2_zonecoverage'), ()),
    ('supersim_pass_deep_catch_chance', ('max_player1', 'max_player2', 'min_player1', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_catch', 'player1_catchintraffic', 'player1_dropopenpass', 'player1_height', 'player1_jump', 'player1_overallrating', 'player1_release', 'player1_routerunningdeep', 'player1_routerunningmedium', 'player1_routerunningshort', 'player1_spectacularcatch', 'player1_speed', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_height', 'player2_jump', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_speed', 'player2_zonecoverage'), ()),
    ('supersim_pass_deflected_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_catch', 'player1_change_of_direction', 'player1_devtrait', 'player1_jump', 'player1_mancoverage', 'player1_overallrating', 'player1_playball', 'player1_playrecognition', 'player1_press', 'player1_speed', 'player1_tackle', 'player1_zonecoverage', 'player2_awareness', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_forcepass', 'player2_injury', 'player2_overallrating', 'player2_sensepressure_awareness', 'player2_sensepressure_poise', 'player2_throwaccuracy', 'player2_throwontherun', 'player2_toughness'), ()),
    ('supersim_pass_intercepted_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_carry', 'player1_catch', 'player1_change_of_direction', 'player1_clutch', 'player1_devtrait', 'player1_height', 'player1_jump', 'player1_mancoverage', 'player1_overallrating', 'player1_playball', 'player1_playrecognition', 'player1_press', 'player1_speed', 'player1_strength', 'player1_tackle', 'player1_zonecoverage', 'player2_awareness', 'player2_deepaccuracy', 'player2_forcepass', 'player2_mediumaccuracy', 'player2_overallrating', 'player2_shortaccuracy', 'player2_throwontherun', 'player2_throwpower', 'player2_throwunderpressure'), ()),
    ('supersim_pass_lg_rushblocked_chance', ('max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_clutch', 'player1_confidence', 'player1_devtrait', 'player1_impactblock', 'player1_leadblock', 'player1_overallrating', 'player1_passblockfinesse', 'player1_passblocking', 'player1_passblockpower', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_devtrait', 'player2_finessemoves', 'player2_height', 'player2_highmotor', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_weight'), ()),
    ('supersim_pass_lt_rushblocked_chance', ('max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_confidence', 'player1_devtrait', 'player1_impactblock', 'player1_overallrating', 'player1_passblockfinesse', 'player1_passblocking', 'player1_passblockpower', 'player1_stamina', 'player1_strength', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_devtrait', 'player2_dlbullrush', 'player2_dlspin', 'player2_dlswim', 'player2_finessemoves', 'player2_highmotor', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_weight'), ()),
    ('supersim_pass_maxrunaftercatch_yardage', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_catch', 'player1_catchintraffic', 'player1_change_of_direction', 'player1_devtrait', 'player1_impactblock', 'player1_injury', 'player1_jukemove', 'player1_jump', 'player1_overallrating', 'player1_passblocking', 'player1_release', 'player1_routerunningmedium', 'player1_routerunningshort', 'player1_runblocking', 'player1_spectacularcatch', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_strength', 'player1_throwunderpressure', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_highmotor', 'player2_hitpower', 'player2_injury', 'player2_jukemove', 'player2_mancoverage', 'player2_overallrating', 'player2_passblocking', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_runblocking', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_trucking', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_pass_maxrunafterinterception_yardage', ('max_player1', 'max_player2', 'min_player1'), ()),
    ('supersim_pass_minrunaftercatch_yardage', ('max_player1', 'max_player2', 'min_player1', 'min_player2'), ()),
    ('supersim_pass_minrunafterinterception_yardage', ('max_player1', 'max_player2'), ()),
    ('supersim_pass_missedblockthrowtouncoveredreceiver_chance', ('max_player1', 'min_player1', 'player1_awareness', 'player1_devtrait', 'player1_overallrating', 'player1_sensepressure_awareness', 'player1_sensepressure_poise', 'player1_throwaccuracy', 'player1_throwontherun', 'player1_throwpower', 'player1_throwunderpressure'), ()),
    ('supersim_pass_ontarget_chance', ('max_player1', 'max_player2', 'min_player1', 'player1_awareness', 'player1_deepaccuracy', 'player1_mediumaccuracy', 'player1_shortaccuracy', 'player1_throwontherun', 'player1_throwpower', 'player1_throwunderpressure', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_catch', 'player2_change_of_direction', 'player2_height', 'player2_jump', 'player2_overallrating', 'player2_routerunningdeep', 'player2_routerunningmedium', 'player2_routerunningshort', 'player2_speed'), ()),
    ('supersim_pass_play', ('backed_up_avoid_sack_boost', 'backed_up_yardline', 'defense_rush_advantage_boost', 'double_cover_pass_to_chance_reduction', 'lateral_sack_distance', 'max_sack_yardage', 'medium_pass_yardage', 'min_sack_yardage', 'no_cover_pass_to_chance_addition', 'offense_block_advantage_boost', 'pass_deflection_by_lineman_chance', 'passcatch_passontarget_boost', 'passcatch_receiveropen_boost', 'passdeflected_receivernotopen_boost', 'passintercepted_passofftarget_boost', 'passontarget_receiveropen_boost'), ()),
    ('supersim_pass_receiveropen_mancoverage_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_change_of_direction', 'player1_clutch', 'player1_confidence', 'player1_consistency', 'player1_devtrait', 'player1_fightforyards', 'player1_height', 'player1_highmotor', 'player1_injury', 'player1_jump', 'player1_overallrating', 'player1_release', 'player1_routerunningdeep', 'player1_routerunningmedium', 'player1_routerunningshort', 'player1_speed', 'player1_stamina', 'player1_trucking', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_height', 'player2_injury', 'player2_jump', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_press', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_pass_receiveropen_zonecoverage_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_breaktackle', 'player1_change_of_direction', 'player1_clutch', 'player1_confidence', 'player1_consistency', 'player1_devtrait', 'player1_height', 'player1_injury', 'player1_jump', 'player1_overallrating', 'player1_release', 'player1_routerunningdeep', 'player1_routerunningmedium', 'player1_routerunningshort', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_height', 'player2_injury', 'player2_jump', 'player2_overallrating', 'player2_playrecognition', 'player2_press', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_toughness', 'player2_zonecoverage'), ()),
    ('supersim_pass_receiverthrowto_chance', ('max_player2', 'min_player1', 'min_player2', 'player1_awareness', 'player1_ballcarriervision', 'player1_catch', 'player1_catchintraffic', 'player1_overallrating', 'player1_release', 'player1_routerunningdeep', 'player1_routerunningmedium', 'player1_routerunningshort', 'player1_spectacularcatch', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_bighitter', 'player2_carry', 'player2_catch', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_height', 'player2_hitpower', 'player2_injury', 'player2_jump', 'player2_mancoverage', 'player2_playrecognition', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_pass_rg_rushblocked_chance', ('max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_clutch', 'player1_confidence', 'player1_devtrait', 'player1_impactblock', 'player1_leadblock', 'player1_overallrating', 'player1_passblockfinesse', 'player1_passblocking', 'player1_passblockpower', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_devtrait', 'player2_dlbullrush', 'player2_dlspin', 'player2_dlswim', 'player2_finessemoves', 'player2_height', 'player2_highmotor', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_weight'), ()),
    ('supersim_pass_rt_rushblocked_chance', ('max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_confidence', 'player1_devtrait', 'player1_impactblock', 'player1_overallrating', 'player1_passblockfinesse', 'player1_passblocking', 'player1_passblockpower', 'player1_stamina', 'player1_strength', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_devtrait', 'player2_dlbullrush', 'player2_dlspin', 'player2_dlswim', 'player2_finessemoves', 'player2_highmotor', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_weight'), ()),
    ('supersim_pass_rush_left', ('medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_pass_rush_middle', ('medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_pass_rush_right', ('medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_pass_rushblocked_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_clutch', 'player1_confidence', 'player1_devtrait', 'player1_impactblock', 'player1_leadblock', 'player1_overallrating', 'player1_passblockfinesse', 'player1_passblocking', 'player1_passblockpower', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_devtrait', 'player2_finessemoves', 'player2_highmotor', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_weight'), ()),
    ('supersim_pass_scramble_chance', ('max_player1', 'min_player1', 'player1_acceleration', 'player1_agility', 'player1_ballcarriervision', 'player1_breaksack', 'player1_breaktackle', 'player1_jukemove', 'player1_speed', 'player1_toughness'), ()),
    ('supersim_pass_short_catch_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_catch', 'player1_catchintraffic', 'player1_clutch', 'player1_devtrait', 'player1_dropopenpass', 'player1_injury', 'player1_jump', 'player1_overallrating', 'player1_release', 'player1_routerunningdeep', 'player1_routerunningmedium', 'player1_routerunningshort', 'player1_spectacularcatch', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_toughness', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_catch', 'player2_devtrait', 'player2_highmotor', 'player2_hitpower', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_press', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_zonecoverage'), ()),
    ('supersim_pass_te_rushblocked_chance', ('player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_devtrait', 'player1_impactblock', 'player1_overallrating', 'player1_passblockfinesse', 'player1_passblocking', 'player1_passblockpower', 'player1_speed', 'player1_strength', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_blockshedding', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_dlbullrush', 'player2_dlspin', 'player2_dlswim', 'player2_finessemoves', 'player2_highmotor', 'player2_hitpower', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_pursuit', 'player2_speed', 'player2_strength', 'player2_tackle'), ()),
    ('supersim_pass_throwtocoverreceiver_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_change_of_direction', 'player1_clutch', 'player1_confidence', 'player1_consistency', 'player1_deepaccuracy', 'player1_devtrait', 'player1_height', 'player1_injury', 'player1_mediumaccuracy', 'player1_overallrating', 'player1_playaction', 'player1_playball', 'player1_shortaccuracy', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_throwaccuracy', 'player1_throwpower', 'player1_throwunderpressure', 'player1_toughness', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_carry', 'player2_catch', 'player2_catchintraffic', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_coverball', 'player2_devtrait', 'player2_height', 'player2_injury', 'player2_jukemove', 'player2_jump', 'player2_release', 'player2_routerunningdeep', 'player2_routerunningmedium', 'player2_routerunningshort', 'player2_spectacularcatch', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_stiffarm', 'player2_strength', 'player2_toughness', 'player2_trucking', 'player2_weight'), ()),
    ('supersim_pat_block_chance', (), ('max_player1', 'max_player2')),
    ('supersim_pat_make_chance', ('max_player1', 'min_player1', 'player1_factor', 'player1_kickaccuracy'), ()),
    ('supersim_penalty_downfield_offholding_chance', (), ('max_player1', 'min_player1')),
    ('supersim_penalty_kick_catchinterference_chance', (), ('max_player1', 'min_player1')),
    ('supersim_penalty_kick_roughkicker_chance', (), ('max_player1', 'min_player1')),
    ('supersim_penalty_kick_runintokicker_chance', (), ('max_player1', 'min_player1')),
    ('supersim_penalty_pass_defholding_chance', ('max_player2', 'min_player2'), ('max_player1', 'min_player1')),
    ('supersim_penalty_pass_defpassinterference_man_chance', ('max_player2', 'min_player2'), ('max_player1', 'min_player1')),
    ('supersim_penalty_pass_defpassinterference_zone_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2'), ()),
    ('supersim_penalty_pass_intentionalgrounding_chance', (), ('max_player1', 'min_player1')),
    ('supersim_penalty_pass_offholding_chance', ('max_player2',), ('max_player1', 'min_player1')),
    ('supersim_penalty_pass_offpassinterference_man_chance', ('max_player2', 'min_player2'), ('max_player1', 'min_player1')),
    ('supersim_penalty_pass_offpassinterference_zone_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2'), ()),
    ('supersim_penalty_pass_roughpasser_chance', (), ('max_player1', 'min_player1')),
    ('supersim_penalty_playstart_offside_chance', ('max_player2', 'min_player2'), ('max_player1', 'min_player1')),
    ('supersim_penalty_preplay_encroachment_chance', (), ('max_player1', 'min_player1')),
    ('supersim_penalty_preplay_falsestart_chance', ('max_player2',), ('max_player1', 'min_player1')),
    ('supersim_penalty_return_offholding_chance', ('max_player1', 'min_player1'), ()),
    ('supersim_penalty_rush_offholding_chance', ('max_player2', 'min_player2'), ('max_player1', 'min_player1')),
    ('supersim_penalty_tackle_facemask15yd_chance', (), ('min_player1',)),
    ('supersim_penalty_tackle_roughness_chance', (), ('max_player1', 'min_player1')),
    ('supersim_play_time', ('fieldgoal_base_max_time', 'fieldgoal_base_min_time', 'fumble_max_time', 'onside_kick_max_time', 'onside_kick_min_time', 'playcall_hurryup_max_time', 'playcall_hurryup_min_time', 'playcall_normal_min_time', 'rush_handoff_max_time', 'rush_handoff_min_time', 'rush_kneel_max_time', 'rush_kneel_min_time', 'spotball_hurryup_max_time', 'spotball_hurryup_min_time', 'spotball_normal_max_time', 'spotball_normal_min_time'), ('fieldgoal_per_yard_time', 'fumble_return_per_yard_time', 'interception_return_per_yard_time', 'kickoff_base_max_time', 'kickoff_base_min_time', 'kickoff_per_yard_time', 'kickoff_return_per_yard_time', 'pass_pocket_max_time', 'pass_spike_max_time', 'pass_spike_min_time', 'pass_thrown_per_yard_time', 'pass_yac_per_yard_time', 'punt_base_max_time', 'punt_base_min_time', 'punt_per_yard_time', 'punt_return_per_yard_time', 'rush_run_per_yard_time')),
    ('supersim_powerbreaktackle_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_devtrait', 'player1_fightforyards', 'player1_injury', 'player1_jukemove', 'player1_overallrating', 'player1_playrecognition', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_strength', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_bighitter', 'player2_carry', 'player2_change_of_direction', 'player2_devtrait', 'player2_dlbullrush', 'player2_hitpower', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_punt_block_chance', ('max_player2',), ('max_player1',)),
    ('supersim_punt_downed_chance', ('max_player1', 'min_player1'), ()),
    ('supersim_punt_faircatch_chance', ('max_player1', 'min_player1', 'player1_change_of_direction', 'player1_kickreturn', 'player1_mancoverage'), ()),
    ('supersim_punt_maxadditionalreturn_yardage', ('max_player1', 'player1_acceleration', 'player1_agility', 'player1_change_of_direction', 'player1_kickreturn', 'player1_speed'), ('min_player1',)),
    ('supersim_punt_maxbounce_yardage', ('player1_awareness',), ()),
    ('supersim_punt_maxinitialreturn_yardage', ('player1_acceleration', 'player1_agility', 'player1_change_of_direction', 'player1_kickreturn', 'player1_speed'), ('min_player1',)),
    ('supersim_punt_maxpunt_yardage', ('max_player1', 'min_player1', 'player1_awareness', 'player1_kickaccuracy', 'player1_kickpower'), ()),
    ('supersim_punt_minbounce_yardage', ('player1_awareness',), ()),
    ('supersim_punt_minpunt_yardage', ('max_player1', 'min_player1', 'player1_awareness', 'player1_kickaccuracy', 'player1_kickpower'), ()),
    ('supersim_punt_play', ('down_bounced_punt_boost', 'down_longpunt_distance', 'down_longpunt_penalty', 'faircatch_boost', 'faircatch_puntdistance', 'goodpunt_maxyardline', 'goodpunt_minyardline', 'max_blocked_punt_distance', 'max_bounces', 'punt_catch_yardline'), ()),
    ('supersim_receiver_routes', ('block_and_release.y', 'block_circle.y', 'block_hook_left.y', 'block_hook_middle.y', 'block_hook_right.y', 'block_te_cross.y', 'block_te_dump.y', 'block_te_out.y', 'curl_medium.y', 'drag.y', 'flat_left.y', 'flat_right.y', 'hitch.y', 'in_middle.y', 'min_route_distance_variance_percent', 'min_upfield_route_distance_variance_percent', 'post_deep.y', 'post_medium.y', 'rb_screen_left.y', 'rb_screen_right.y', 'slant.y', 'slant_hook.y', 'streak.y', 'whip_in.y', 'whip_out.y'), ()),
    ('supersim_run_c_rushblocked_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_awareness', 'player1_injury'), ()),
    ('supersim_run_lg_rushblocked_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_awareness'), ()),
    ('supersim_run_lt_rushblocked_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_awareness'), ()),
    ('supersim_run_maketheline_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaksack', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_jukemove', 'player1_leadblock', 'player1_runblockfinesse', 'player1_runblocking', 'player1_runblockpower', 'player1_speed', 'player1_stamina', 'player1_strength', 'player1_throwontherun', 'player1_throwunderpressure', 'player1_toughness', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_dlbullrush', 'player2_dlspin', 'player2_dlswim', 'player2_finessemoves', 'player2_highmotor', 'player2_hitpower', 'player2_injury', 'player2_jukemove', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_run_maxadditional_yardage', ('max_player1', 'player1_awareness'), ()),
    ('supersim_run_maxhorizontal_yardage', ('max_player1', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_change_of_direction', 'player1_overallrating', 'player1_speed', 'player1_stiffarm', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_bighitter', 'player2_blockshedding', 'player2_carry', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_injury', 'player2_mancoverage', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_run_maxinitial_yardage', ('max_player1', 'max_player2', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaksack', 'player1_breaktackle', 'player1_carry', 'player1_jukemove', 'player1_leadblock', 'player1_overallrating', 'player1_runblocking', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_throwontherun', 'player1_toughness', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_bighitter', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_dlbullrush', 'player2_dlspin', 'player2_dlswim', 'player2_finessemoves', 'player2_hitpower', 'player2_injury', 'player2_jukemove', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ('min_player1',)),
    ('supersim_run_maxrunafter_yardage', ('max_player1', 'max_player2', 'min_player1', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_overallrating', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_toughness', 'player1_trucking', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_bighitter', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_highmotor', 'player2_hitpower', 'player2_injury', 'player2_jukemove', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_run_minadditional_yardage', ('min_player1', 'player1_overallrating'), ()),
    ('supersim_run_minhorizontal_yardage', ('max_player2', 'min_player1'), ()),
    ('supersim_run_mininitial_yardage', ('max_player2', 'min_player2', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_devtrait', 'player1_fightforyards', 'player1_impactblock', 'player1_overallrating', 'player1_speed', 'player1_stiffarm', 'player1_toughness', 'player1_trucking', 'player1_tuckandrun', 'player1_weight', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_dlbullrush', 'player2_dlspin', 'player2_dlswim', 'player2_highmotor', 'player2_hitpower', 'player2_injury', 'player2_jukemove', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ('max_player1', 'min_player1')),
    ('supersim_run_minrunafter_yardage', ('max_player1', 'max_player2', 'min_player1', 'player1_agility', 'player1_carry', 'player1_change_of_direction', 'player1_overallrating', 'player1_stiffarm', 'player1_trucking', 'player2_acceleration', 'player2_agility', 'player2_awareness', 'player2_ballcarriervision', 'player2_bighitter', 'player2_blockshedding', 'player2_change_of_direction', 'player2_clutch', 'player2_confidence', 'player2_consistency', 'player2_devtrait', 'player2_finessemoves', 'player2_highmotor', 'player2_hitpower', 'player2_jukemove', 'player2_mancoverage', 'player2_overallrating', 'player2_playrecognition', 'player2_powermoves', 'player2_press', 'player2_pursuit', 'player2_speed', 'player2_spinmove', 'player2_stamina', 'player2_strength', 'player2_tackle', 'player2_toughness', 'player2_weight', 'player2_zonecoverage'), ()),
    ('supersim_run_play', ('maketheline_pancake_boost', 'qb_sneak_max_yards_0_blocks_failed', 'rpo_run_chance'), ('distance_lost_on_a_qb_kneel', 'qb_sneak_max_yards_1_block_failed', 'qb_sneak_max_yards_2_plus_blocks_failed', 'tackle_behind_los_max_yards', 'tackle_behind_los_min_yards')),
    ('supersim_run_rg_rushblocked_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_awareness'), ()),
    ('supersim_run_rt_rushblocked_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2', 'player1_awareness'), ()),
    ('supersim_run_rushblocked_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2'), ()),
    ('supersim_run_te_rushblocked_chance', ('max_player1', 'max_player2', 'min_player1', 'min_player2'), ()),
    ('supersim_strongimpact_chance', ('max_player1', 'player1_acceleration', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_bighitter', 'player1_change_of_direction', 'player1_hitpower', 'player1_jukemove', 'player1_overallrating', 'player1_pursuit', 'player1_speed', 'player1_spinmove', 'player1_strength', 'player1_tackle', 'player1_toughness', 'player1_weight'), ()),
    ('supersim_tackle_chance_modifier', ('min_player1', 'player1_agility', 'player1_awareness', 'player1_ballcarriervision', 'player1_bighitter', 'player1_blockshedding', 'player1_breaktackle', 'player1_carry', 'player1_change_of_direction', 'player1_devtrait', 'player1_hitpower', 'player1_injury', 'player1_jukemove', 'player1_kickreturn', 'player1_mancoverage', 'player1_overallrating', 'player1_playaction', 'player1_playrecognition', 'player1_powermoves', 'player1_press', 'player1_pursuit', 'player1_release', 'player1_speed', 'player1_spinmove', 'player1_stamina', 'player1_stiffarm', 'player1_strength', 'player1_tackle', 'player1_toughness', 'player1_trucking', 'player1_weight', 'player1_zonecoverage'), ()),
    ('supersim_trait_conversion', ('bighitter_true', 'clutch_true', 'dl_bull_rush_false', 'dl_bull_rush_true', 'dl_spin_false', 'dl_spin_true', 'dl_swim_false', 'dl_swim_true', 'drop_open_pass_false', 'drop_open_pass_true', 'fight_for_yards_false', 'fight_for_yards_true', 'force_pass_0_conservative', 'force_pass_1_ideal', 'force_pass_2_aggressive', 'high_motor_false', 'play_ball_0_conservative', 'play_ball_1_balanced', 'play_ball_2_aggressive', 'sense_pressure_awareness_2_ideal', 'sense_pressure_awareness_4_oblivious', 'sense_pressure_poise_0_paranoid', 'sense_pressure_poise_2_ideal', 'tuck_and_run_0_rarely', 'tuck_and_run_1_sometimes', 'tuck_and_run_2_often'), ()),
    ('supersim_zone_curl_flat_left', ('deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_curl_flat_right', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_deep2_left', ('deep_left_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance'), ()),
    ('supersim_zone_deep2_right', ('deep_left_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_deep3_left', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_deep3_middle', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_deep3_right', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_deep4_in_left', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_deep4_in_right', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_deep4_out_left', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance'), ()),
    ('supersim_zone_deep4_out_right', ('deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_flat_left', ('deep_left_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_flat_right', ('deep_right_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_hook_deep_left', ('deep_middle_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance'), ()),
    ('supersim_zone_hook_deep_middle', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_hook_deep_right', ('deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_hook_medium_left', ('deep_middle_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_hook_medium_middle', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_hook_medium_right', ('deep_middle_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance'), ()),
    ('supersim_zone_hook_short_left', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_hook_short_middle', ('deep_left_zone_tackle_chance', 'deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'medium_right_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
    ('supersim_zone_hook_short_right', ('deep_middle_zone_tackle_chance', 'deep_right_zone_tackle_chance', 'medium_left_zone_tackle_chance', 'medium_middle_zone_tackle_chance', 'short_left_zone_tackle_chance', 'short_middle_zone_tackle_chance', 'short_right_zone_tackle_chance'), ()),
)


def _register_defaults():
    specs = [
        # Trade flow (P3-08 + M-3766)
        ("TALK_STALL", "float", "share", (), "share of CPU-to-CPU trade talks that break down (engines/gm_trade_engine.py, planner only)"),
        ("IN_SEASON_TARGET", "int", "trades", (), "in-season CPU trade target (engines/gm_trade_engine.py, live; M-3766)"),
        ("IN_SEASON_TUNE_TARGET", "int", "trades", (), "in-season CPU trade target on tuning databases only (engines/gm_trade_engine.py, M-4718)"),
        ("MAX_NEW_PER_WEEK", "int", "talks", (), "max new CPU trade talks opened in a normal week (engines/gm_trade_engine.py)"),
        ("MAX_OPEN", "int", "talks", (), "max concurrent open CPU trade talks (engines/gm_trade_engine.py)"),
        ("IN_SEASON_MAX_OPEN", "int", "talks", (), "max concurrent in-season open trade talks (engines/gm_trade_engine.py)"),
        ("MAX_BLOCKBUSTERS", "int", "trades", (), "max in-season blockbuster trades per season (engines/gm_trade_engine.py)"),
        # Offseason generation, tuning databases only (A4_OFFSEASON_GENERATION.md §3/§7; JR 2026-12-11 M-4632 F1)
        ("OFFSEASON_TUNE_RANGE[0]", "int", "trades", (), "lower bound of the tuning offseason pacing target (engines/gm_trade_engine.py, madden_tune_* only)"),
        ("OFFSEASON_TUNE_RANGE[1]", "int", "trades", (), "upper bound of the tuning offseason pacing target (engines/gm_trade_engine.py, madden_tune_* only)"),
        ("OFFSEASON_TUNE_MAX_NEW", "int", "proposals", (), "new offseason proposals a tuning pass may open (engines/gm_trade_engine.py, madden_tune_* only)"),
        ("OFFSEASON_TUNE_MAX_OPEN", "int", "proposals", (), "concurrent open offseason proposals on a tuning database (engines/gm_trade_engine.py)"),
        ("OFFSEASON_PASSES", "int", "passes", (), "engine runs an offseason stage makes on a tuning database (engines/gm_trade_engine.py)"),
        ("OFFSEASON_TUNE_THETA_SCALE", "float", "scale", (), "acceptance-widening scale on the tuning offseason bar (engines/gm_trade_engine.py, shipped 0.0 = parent bar)"),
        ("draft_room.MAX_DRAFT_DAY_PROPOSALS", "int", "proposals", (), "live draft-day trade proposals a draft (engines/draft_room.py)"),
        ("draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS", "int", "proposals", (), "draft-day trade proposals a draft on a tuning database (engines/draft_room.py)"),
        # P4 Supersim (P4_06_SUPERSIM_TUNE.md §10 / Mu_MuSupersimP4Final.fbmod + P4-05 noise gate)
        ("supersim_pass_play.throwto_weight_playbook_odds", "int", "weight", (), "playbook weight in supersim pass target choice"),
        ("supersim_pass_play.throwto_weight_matchup_odds", "int", "weight", (), "matchup weight in supersim pass target choice"),
        ("supersim_pass_play.short_pass_yardage", "float", "yards", (), "short pass completion yardage parameter"),
        ("supersim_pass_play.openreceiver_maxinitialyac_distance", "float", "yards", (), "max initial YAC distance for open receivers"),
        ("supersim_receiver_routes.rb_flat_left.y", "float", "yards", (), "RB left flat route release depth"),
        ("supersim_receiver_routes.rb_flat_right.y", "float", "yards", (), "RB right flat route release depth"),
        ("supersim_receiver_routes.rb_angle.y", "float", "yards", (), "RB angle route release depth"),
        ("supersim_receiver_routes.swing_left.y", "float", "yards", (), "RB left swing route release depth"),
        ("supersim_receiver_routes.swing_right.y", "float", "yards", (), "RB right swing route release depth"),
        ("supersim_fumble_offenserecover_chance.max_player1", "int", "percent", (), "max offensive fumble recovery chance"),
        ("supersim_fumble_offenserecover_chance.min_player1", "int", "percent", (), "min offensive fumble recovery chance"),
        ("supersim_receiver_routes.max_route_distance_variance_percent", "int", "percent", (), "Sabos D48 route distance variance percent verified in Mu_MuSupersimP4Final.fbmod"),
        ("supersim_loop.NOISE_FLOOR", "float", "score", (), "P4-05 minimum score drop required to count as a supersim gain"),
        ("supersim_loop.GAIN", "float", "share", (), "relative supersim score gain threshold alongside NOISE_FLOOR"),
        # P5-12 Free-agency facility sensitivities (engines/free_agency_engine.py)
        ("free_agency.family_travel_weight", "float", "weight", (), "veteran/LOYAL weight for family_treatment and team_travel"),
        ("free_agency.ego_facility_penalty", "float", "utility", (), "high-ego utility penalty for D-or-worse locker/weight room"),
        ("free_agency.high_ego_threshold", "int", "score", (), "0-100 ego threshold for facility penalty and F refusal"),
        ("free_agency.facility_refusal_band", "enum", "grade", _GRADES, "facility composite letter grade refused outright by high-ego players"),
        ("free_agency.org_contention_weight", "float", "weight", (), "weight of contention in S_org blend"),
        ("free_agency.org_facility_weight", "float", "weight", (), "weight of facility_score in S_org blend"),
        ("free_agency.vet_age", "int", "years", (), "veteran age threshold for family_travel_weight (engines/free_agency_engine.py VET_AGE)"),
        ("free_agency.ego_room_worst", "enum", "grade", _GRADES, "worst locker/weight room grade triggering high-ego penalty (EGO_ROOM_WORST)"),
        # P7-01 Roster limits (engines/transactions_engine.py)
        ("transactions.roster_limit", "int", "players", (), "in-season/cutdown active roster cap (M27-Pre80Cut65 mod)"),
        ("transactions.offseason_roster_limit", "int", "players", (), "preseason/offseason roster cap before cutdown"),
        # P1-09 / P1-10 / P8-10 Media and inbox budgets
        ("inbox.INBOX_LLM_BUDGET_S", "float", "seconds", (), "per-reply LLM timeout before falling back to template"),
        ("press.BASE_PATIENCE", "int", "questions", (), "postgame press conference baseline reporter patience"),
        # Trade requests (PROTORUNC clearance)
        ("trade_requests.baseline_probability", "float", "probability", (), "baseline player trade request probability"),
        ("trade_requests.higher_probability", "float", "probability", (), "elevated player trade request probability"),
        ("trade_requests.lower_probability", "float", "probability", (), "reduced player trade request probability"),
        ("trade_requests.role_observations", "int", "ticks", (), "role observation window before trade request trigger"),
        ("trade_requests.breach_observations", "int", "ticks", (), "breach observation window for trade requests"),
        ("trade_requests.repair_observations", "int", "ticks", (), "repair observation window for trade requests"),
        ("trade_requests.reactivity_rule", "enum", None, ("trait-v1",), "trade request reactivity rule"),
        # Development learning & opportunity (PROTORUNC clearances)
        ("development_learning.max_annual_abs_points", "float", "points", (), "max annual absolute rating delta from personality"),
        ("development_learning.max_annual_ovr_difference", "float", "ovr", (), "max annual OVR difference from personality development"),
        ("development_learning.max_per_rating_annual_difference", "float", "points", (), "max annual single-rating difference from personality"),
        ("development_learning.max_relative_change", "float", "share", (), "max relative annual development change"),
        ("development_opportunity.close_score_window", "float", "ovr", (), "close-call depth chart OVR window"),
        ("development_opportunity.max_depth_score_shift", "float", "ovr", (), "max depth-chart score adjustment"),
        ("development_opportunity.max_scheme_score_shift", "float", "ovr", (), "max scheme-fit score adjustment"),
        # Relationships (PROTORUNC clearance)
        ("relationships.trust.cap", "float", "trust", (), "symmetric trust score bound (+/-cap)"),
        ("relationships.trust.positive_half_life_ticks", "int", "ticks", (), "positive trust decay half-life in relationship ticks"),
        ("relationships.trust.breach_floor.material", "float", "trust", (), "minimum negative trust floor on material breach"),
        ("relationships.trust.breach_floor.minor", "float", "trust", (), "minimum negative trust floor on minor breach"),
        ("relationships.trust.repair_step.acknowledgment", "float", "share", (), "repair fraction on acknowledgment"),
        ("relationships.trust.repair_step.commitment_met", "float", "share", (), "repair fraction on commitment met"),
        ("relationships.trust.repair_step.reconciliation", "float", "share", (), "repair fraction on reconciliation"),
        ("relationships.trust.repair_step.restitution", "float", "share", (), "repair fraction on restitution"),
        ("relationships.reactions.sustained_role_windows", "int", "windows", (), "consecutive role windows required for sustained reaction"),
        # Retirement versions & active guards (PROTORUNC clearance + RETIRE_ACTIVE_PLAN)
        ("retirement.policy_version", "enum", None, ("p3-05-calibrated-v1", "synthetic-review-v1"), "keep-only retirement policy version"),
        ("retirement.active_policy_version", "enum", None, ("p3-05-retire-active-v1", "p3-05-retire-active-v3"), "RETIRE_ACTIVE policy version"),
        ("retirement.active_guards.signed_ovr_min", "int", "ovr", (), "OVR floor protecting Signed/Expiring players under RETIRE_ACTIVE_SIGNED_MAX_AGE from RETIRE_ACTIVE"),
        ("retirement.active_guards.signed_max_age", "int", "years", (), "exclusive age ceiling (< age) protecting Signed/Expiring players from RETIRE_ACTIVE"),
    ]
    for idx, band in enumerate(_PROGRESSION_BANDS):
        specs.append((f"progression.AGE_BAND_OFFSET[{idx}]", "float", "ovr", (),
                      f"progression per-age-band OVR calibration offset ({band})"))
    for asset, int_fields, float_fields in _P4_RECIPE_DECLARED:
        for field in int_fields:
            specs.append((f"{asset}.{field}", "int", None, (),
                          "Sabos Franchise Mod / Mu_MuSupersimP4Final.fbmod recipe constant"))
        for field in float_fields:
            specs.append((f"{asset}.{field}", "float", None, (),
                          "Sabos Franchise Mod / Mu_MuSupersimP4Final.fbmod recipe constant"))
    for feat in _BOOL_FEATURES:
        specs.append((f"{feat}.enabled", "bool", None, (), f"PROTORUNC switchboard enable flag for {feat}"))
    for prefix in ("contracts_ambition", "contracts_relationships"):
        specs.extend([
            (f"{prefix}.aggregate_cap", "float", "utility", (), f"{prefix} max aggregate utility shift"),
            (f"{prefix}.coefficient", "float", "weight", (), f"{prefix} policy utility coefficient"),
            (f"{prefix}.contender_floor", "float", "score", (), f"{prefix} contender floor threshold"),
            (f"{prefix}.grudge_penalty", "float", "utility", (), f"{prefix} grudge utility penalty"),
            (f"{prefix}.home_bonus", "float", "utility", (), f"{prefix} hometown utility bonus"),
        ])
        for tier in _CONTRACT_TIERS:
            specs.append((f"{prefix}.attachment_bonus.{tier}", "float", "utility", (), f"{prefix} attachment bonus ({tier})"))
    for w in _DEV_LEARNING_WEIGHTS:
        specs.append((f"development_learning.weights.{w}", "float", "weight", (), f"development_learning weight ({w})"))
    for w in _DEV_OPP_WEIGHTS:
        specs.append((f"development_opportunity.weights.{w}", "float", "weight", (), f"development_opportunity weight ({w})"))
    for code in _RELATIONSHIP_DELTAS:
        specs.append((f"relationships.trust.deltas.{code}", "float", "trust", (), f"relationship trust delta ({code})"))
    for sev in _REACTION_SEVERITIES:
        specs.append((f"relationships.reactions.severity.{sev}", "float", "severity", (), f"reaction severity weight ({sev})"))
    for tier in _ATTACHMENT_TIERS:
        specs.extend([
            (f"relationships.attachment.tiers.{tier}.min_affirmative", "int", "count", (), f"min affirmative events for {tier} attachment"),
            (f"relationships.attachment.tiers.{tier}.min_connections", "int", "count", (), f"min distinct connections for {tier} attachment"),
            (f"relationships.attachment.tiers.{tier}.min_tenure_ticks", "int", "ticks", (), f"min tenure ticks for {tier} attachment"),
        ])
    for branch, knots_map, positions in (
        ("policy", _RETIRE_POLICY_KNOTS, _RETIRE_POLICY_POSITIONS),
        ("active_policy", _RETIRE_ACTIVE_KNOTS, _RETIRE_ACTIVE_POSITIONS),
    ):
        specs.extend([
            (f"retirement.{branch}.established_seasons", "int", "seasons", (), f"retirement {branch} established-season threshold"),
            (f"retirement.{branch}.min_review_age", "int", "years", (), f"retirement {branch} minimum review age"),
            (f"retirement.{branch}.modifier_bound", "float", "logit", (), f"retirement {branch} personality modifier bound"),
            (f"retirement.{branch}.review_only", "bool", None, (), f"retirement {branch} review-only flag"),
            (f"retirement.{branch}.seed_version", "int", "version", (), f"retirement {branch} PRNG seed version"),
            (f"retirement.{branch}.term_bound", "float", "logit", (), f"retirement {branch} individual term clamp"),
            (f"retirement.{branch}.modifier_coefficients.attachment", "float", "logit", (), f"retirement {branch} attachment modifier coefficient"),
            (f"retirement.{branch}.modifier_coefficients.legacy_builder", "float", "logit", (), f"retirement {branch} legacy_builder modifier coefficient"),
            (f"retirement.{branch}.modifier_coefficients.ring_chaser", "float", "logit", (), f"retirement {branch} ring_chaser modifier coefficient"),
            (f"retirement.{branch}.term_weights.ability", "float", "weight", (), f"retirement {branch} ability term weight"),
            (f"retirement.{branch}.term_weights.contract", "float", "weight", (), f"retirement {branch} contract term weight"),
            (f"retirement.{branch}.term_weights.health", "float", "weight", (), f"retirement {branch} health term weight"),
            (f"retirement.{branch}.term_weights.no_offer", "float", "weight", (), f"retirement {branch} no-offer term weight"),
            (f"retirement.{branch}.attachment_tiers[0]", "enum", None, _RETIRE_ATTACH_TIERS, f"retirement {branch} attachment tier 0"),
            (f"retirement.{branch}.attachment_tiers[1]", "enum", None, _RETIRE_ATTACH_TIERS, f"retirement {branch} attachment tier 1"),
        ])
        for grp, ages in knots_map.items():
            for age in ages:
                specs.append((f"retirement.{branch}.curves.{grp}[{age}]", "float", "logit", (), f"retirement {branch} curve logit ({grp} age {age})"))
        for pos in positions:
            specs.append((f"retirement.{branch}.position_groups.{pos}", "enum", None, _RETIRE_GROUPS, f"retirement {branch} group mapping ({pos})"))
    from engines.gm_direction import SLOTS as _gm_direction_slots
    for grp in _gm_direction_slots:
        specs.append((f"retirement.active_guards.position_floor[{grp}]", "int", "players", (), f"RETIRE_ACTIVE per-team positional floor ({grp})"))
    for name, vtype, unit, values, desc in specs:
        DECLARED[name] = _declaration(name, vtype, unit=unit, values=values, description=desc)


_register_defaults()


def canonical_value(name, value):
    """The value validated against the declaration's type, in its canonical text form."""
    decl = declaration(name)
    text = "" if value is None else str(value).strip()
    if not text:
        raise InvalidValue(f"{name}: a value is required")
    if decl.value_type == "float":
        try:
            number = float(text)
        except ValueError:
            raise InvalidValue(f"{name}: {text!r} is not a float") from None
        if not math.isfinite(number):
            raise InvalidValue(f"{name}: {text!r} is not a finite float")
        return format(number, ".12g")
    if decl.value_type == "int":
        if not re.fullmatch(r"[+-]?\d+", text):
            raise InvalidValue(f"{name}: {text!r} is not an int")
        return str(int(text))
    if decl.value_type == "bool":
        word = BOOL_WORDS.get(text.lower())
        if word is None:
            raise InvalidValue(f"{name}: {text!r} is not a bool (true/false)")
        return word
    if text not in decl.values:
        raise InvalidValue(f"{name}: {text!r} is not one of the enum's values ({', '.join(decl.values)})")
    return text


def actor(name=None):
    """Who made the write: the argument, else MU_SET_BY, else MU_AGENT_MODEL. Never a literal 'JR'."""
    if name is not None:
        text = str(name).strip()
        if not text:
            raise LedgerError("set_by is blank")
        return text
    for env in ("MU_SET_BY", "MU_AGENT_MODEL"):
        value = (os.environ.get(env) or "").strip()
        if value:
            return value
    raise LedgerError("set_by is not set: no identifiable actor (pass --set-by, or set MU_SET_BY or "
                      "MU_AGENT_MODEL); nothing writes itself as JR")


def _version(version):
    text = "" if version is None else str(version).strip()
    if not VERSION_RE.fullmatch(text):
        raise InvalidValue(f"version {version!r} is invalid: use letters, digits, '.', '_', ':', '+' or '-', "
                           f"up to 64 characters, starting with a letter or digit")
    return text


def _text(value, label, required=False):
    if value is None:
        if required:
            raise InvalidValue(f"{label} is required")
        return None
    text = str(value).strip()
    if required and not text:
        raise InvalidValue(f"{label} is required")
    return text or None


def _season(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidValue(f"season must be an integer, not {value!r}")
    return value


def installed(cur):
    try:
        cur.execute(f"SELECT to_regclass('{TABLE}') IS NOT NULL AND to_regclass('{FREEZES}') IS NOT NULL")
        row = cur.fetchone()
    except Exception:                       # noqa: BLE001 - a database without the tables says so, not a crash
        return False
    if row is None:
        return False
    value = row[0] if not isinstance(row, dict) else next(iter(row.values()))
    return bool(value) and value != "f"


def _require(cur):
    if not installed(cur):
        raise NotInstalled(
            "the tuning ledger is not installed in this database: apply "
            "db/migrations/2027_03_01_tuning_ledger.sql (python3 -m db.migrate apply --file "
            "2027_03_01_tuning_ledger.sql)")


def _row(row):
    if row is None:
        return None
    if isinstance(row, dict):
        return {column: row[column] for column in COLUMNS if column in row}
    return dict(zip(COLUMNS, row))


def _freeze_row(row):
    if row is None:
        return None
    if isinstance(row, dict):
        return {column: row[column] for column in FREEZE_COLUMNS if column in row}
    return dict(zip(FREEZE_COLUMNS, row))


def _fetch(cur, constant, version):
    columns = ", ".join(COLUMNS)
    cur.execute(f"SELECT {columns} FROM {TABLE} WHERE constant_name = %s AND version = %s", (constant, version))
    return _row(cur.fetchone())


def frozen(cur, version):
    columns = ", ".join(FREEZE_COLUMNS)
    cur.execute(f"SELECT {columns} FROM {FREEZES} WHERE version = %s", (version,))
    return _freeze_row(cur.fetchone())


def is_frozen(cur, version):
    return frozen(cur, version) is not None


# ----------------------------------------------------------------------------------------------- writing ---

def record(cur, constant, value, version, *, unit=None, season=None, scope=None, report_path=None,
           run_label=None, note=None, set_by=None, replace=False):
    """Record one constant's value under one version. Returns the stored row."""
    _require(cur)
    decl = declaration(constant)
    canonical = canonical_value(constant, value)
    version = _version(version)
    set_by = actor(set_by)
    season = _season(season)
    scope = _text(scope, "scope")
    report_path = _text(report_path, "report_path")
    run_label = _text(run_label, "run_label")
    note = _text(note, "note")
    unit = _text(unit, "unit") or decl.unit

    existing = _fetch(cur, constant, version)
    _refuse_if_frozen(cur, version)          # a frozen version is frozen whole: no replace and no new row
    if existing is not None:
        if not replace:
            raise DuplicateEntry(
                f"{constant} {version} is already recorded (id {existing['id']}, value {existing['value']}, "
                f"set_by {existing['set_by']}); pass --replace to overwrite it, or record a new version")
        cur.execute(f"""UPDATE {TABLE}
                           SET value = %s, value_type = %s, unit = %s, season = %s, scope = %s,
                               report_path = %s, run_label = %s, set_by = %s, note = %s, set_at = now()
                         WHERE id = %s""",
                    (canonical, decl.value_type, unit, season, scope, report_path, run_label, set_by, note,
                     existing["id"]))
        return _fetch(cur, constant, version)

    cur.execute(f"""INSERT INTO {TABLE}
                        (constant_name, value, value_type, unit, version, season, scope, report_path, run_label,
                         set_by, note)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (constant, canonical, decl.value_type, unit, version, season, scope, report_path, run_label,
                 set_by, note))
    return _fetch(cur, constant, version)


def _refuse_if_frozen(cur, version):
    declaration_row = frozen(cur, version)
    if declaration_row is not None:
        raise FrozenVersion(
            f"{version} is frozen (by {declaration_row['frozen_by']} at {declaration_row['frozen_at']}): its rows "
            f"are immutable; record a new version, which is what P6-05's change control requires")


def record_many(cur, rows, version, *, season=None, scope=None, report_path=None, run_label=None, note=None,
                set_by=None, replace=False):
    """Record a batch under one version and one receipt. Each entry: {constant|constant_name, value, unit?,
    season?, scope?, note?}. Returns the stored rows in order."""
    version = _version(version)
    actor_value = actor(set_by)
    out = []
    for entry in rows:
        constant = entry.get("constant") or entry.get("constant_name")
        if not constant:
            raise InvalidValue("every batch entry needs a constant")
        out.append(record(
            cur, constant, entry.get("value"), version,
            unit=entry.get("unit"), season=entry.get("season", season), scope=entry.get("scope", scope),
            report_path=report_path, run_label=run_label, note=entry.get("note", note), set_by=actor_value,
            replace=replace))
    return out


def freeze(cur, version, *, set_by=None, report_path=None, run_label=None, note=None, replace=False):
    """Mark a version as the frozen one (P6-05). The version must have rows in the ledger."""
    _require(cur)
    version = _version(version)
    set_by = actor(set_by)
    report_path = _text(report_path, "report_path")
    run_label = _text(run_label, "run_label")
    note = _text(note, "note")
    cur.execute(f"SELECT count(*) FROM {TABLE} WHERE version = %s", (version,))
    row = cur.fetchone()
    count = row[0] if not isinstance(row, dict) else next(iter(row.values()))
    if not count:
        raise MissingVersion(f"no row of the tuning ledger carries version {version}: nothing to freeze")
    existing = frozen(cur, version)
    if existing is not None:
        if not replace:
            raise FrozenVersion(
                f"{version} is already frozen (by {existing['frozen_by']} at {existing['frozen_at']}); "
                f"pass --replace to rewrite the declaration")
        cur.execute(f"""UPDATE {FREEZES}
                           SET frozen_by = %s, frozen_at = now(), report_path = %s, run_label = %s, note = %s
                         WHERE version = %s""",
                    (set_by, report_path, run_label, note, version))
        return frozen(cur, version)
    cur.execute(f"""INSERT INTO {FREEZES} (version, frozen_by, report_path, run_label, note)
                    VALUES (%s, %s, %s, %s, %s)""",
                (version, set_by, report_path, run_label, note))
    return frozen(cur, version)


def restore_freezes(cur, freezes, *, replace=False):
    """Re-instate the freeze declarations a snapshot carries, verbatim: the version, who declared it and the
    receipt it cites. P6-05's declaration lives in `data/tuning/frozen.json` as well as in the scratch table, so a
    rebuild from that file has to put the declaration back — without it (`export`) silently drops the freeze.

    This is a restore, not a declaration: `frozen_by` is the snapshot's own (never the caller's actor), and a
    version with no rows is refused. An identical declaration is left alone; a different one needs `replace`."""
    _require(cur)
    out = []
    for snapshot_row in freezes or ():
        version = _version(snapshot_row["version"])
        frozen_by = _text(snapshot_row.get("frozen_by"), "frozen_by", required=True)
        report_path = _text(snapshot_row.get("report_path"), "report_path")
        run_label = _text(snapshot_row.get("run_label"), "run_label")
        note = _text(snapshot_row.get("note"), "note")
        cur.execute(f"SELECT count(*) FROM {TABLE} WHERE version = %s", (version,))
        row = cur.fetchone()
        count = row[0] if not isinstance(row, dict) else next(iter(row.values()))
        if not count:
            raise MissingVersion(f"no row of the tuning ledger carries version {version}: nothing to freeze")
        existing = frozen(cur, version)
        if existing is not None:
            same = (existing["frozen_by"], existing["report_path"], existing["run_label"], existing["note"]) == (
                frozen_by, report_path, run_label, note)
            if same:
                out.append(existing)
                continue
            if not replace:
                raise FrozenVersion(
                    f"{version} is already frozen by {existing['frozen_by']}; the snapshot declares a different "
                    f"declaration ({frozen_by}): a rebuild does not re-declare a freeze (use `freeze --replace`)")
            cur.execute(f"""UPDATE {FREEZES}
                               SET frozen_by = %s, frozen_at = now(), report_path = %s, run_label = %s, note = %s
                             WHERE version = %s""",
                        (frozen_by, report_path, run_label, note, version))
        else:
            cur.execute(f"""INSERT INTO {FREEZES} (version, frozen_by, report_path, run_label, note)
                            VALUES (%s, %s, %s, %s, %s)""",
                        (version, frozen_by, report_path, run_label, note))
        out.append(frozen(cur, version))
    return out


# ----------------------------------------------------------------------------------------------- reading ---

def show(cur, *, constant=None, version=None):
    """The latest row per constant (the default), or one constant's, or one version's rows."""
    _require(cur)
    columns = ", ".join(COLUMNS)
    if version is not None:
        version = _version(version)
        if constant is not None:
            cur.execute(f"""SELECT {columns} FROM {TABLE} WHERE version = %s AND constant_name = %s
                            ORDER BY constant_name""", (version, constant))
        else:
            cur.execute(f"SELECT {columns} FROM {TABLE} WHERE version = %s ORDER BY constant_name", (version,))
        return [_row(row) for row in cur.fetchall()]

    where = "WHERE constant_name = %s" if constant is not None else ""
    params = (constant,) if constant is not None else ()
    # Plain SQL both PostgreSQL and SQLite understand: number the rows per constant, newest first.
    cur.execute(f"""SELECT {columns} FROM (
                        SELECT {columns}, row_number() OVER (
                                   PARTITION BY constant_name ORDER BY set_at DESC, id DESC) AS _rn
                          FROM {TABLE} {where}
                    ) latest WHERE _rn = 1 ORDER BY constant_name""", params)
    return [_row(row) for row in cur.fetchall()]


def diff(cur, version_a, version_b):
    """What changed between two versions. Each entry: {constant_name, status, before, after}; status is `changed`,
    `added` (only in version_b), `removed` (only in version_a) or `same`."""
    _require(cur)
    version_a, version_b = _version(version_a), _version(version_b)
    left, right = show(cur, version=version_a), show(cur, version=version_b)
    if not left:
        raise MissingVersion(f"no row of the tuning ledger carries version {version_a}")
    if not right:
        raise MissingVersion(f"no row of the tuning ledger carries version {version_b}")
    before = {row["constant_name"]: row for row in left}
    after = {row["constant_name"]: row for row in right}
    changes = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old is None:
            status = "added"
        elif new is None:
            status = "removed"
        elif (old["value"], old["value_type"], old["unit"]) == (new["value"], new["value_type"], new["unit"]):
            status = "same"
        else:
            status = "changed"
        changes.append({"constant_name": name, "status": status, "before": old, "after": new})
    return changes


def all_rows(cur):
    """Every row in the tuning ledger, ordered deterministically for export."""
    _require(cur)
    columns = ", ".join(COLUMNS)
    cur.execute(f"SELECT {columns} FROM {TABLE} ORDER BY scope, constant_name, version, id")
    return [_row(row) for row in cur.fetchall()]


def list_freezes(cur):
    """Every frozen-version declaration, ordered by version."""
    _require(cur)
    columns = ", ".join(FREEZE_COLUMNS)
    cur.execute(f"SELECT {columns} FROM {FREEZES} ORDER BY version")
    return [_freeze_row(row) for row in cur.fetchall()]


# ------------------------------------------------------------------------------------ clearances & export ---

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_CLEARANCES = _REPO_ROOT / "data" / "tuning" / "seasons" / "PROTORUNC" / "clearances"
_DEFAULT_RECIPE = _REPO_ROOT / "data" / "mod_builds" / "mu_supersim_p4_final" / "recipe.json"
_PROTORUNC_SHA256 = "7e79cbb404fe55443e5f37564c699563c3216fdb21384ff4a7c6f65f94065183"
_P4_RECIPE_SHA256 = "6f0c9d46cc59ad8eb1a4fc51d14f8d4a1a37a7908200968c847851fac3cd6b42"
_PROTORUNC_CLEARANCE_MANIFEST = {
    "coach_loop": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "coaching_tree_hiring": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "contracts_ambition": (9, "3bfec9238304a6626d4f2156b69e379dd595bdefa7a7461a9ce15ed0c497cf10"),
    "contracts_relationships": (9, "3bfec9238304a6626d4f2156b69e379dd595bdefa7a7461a9ce15ed0c497cf10"),
    "development_learning": (11, "750c5f051820acaa1b18aa9aebf3925e20101cfb684347c61fbdaa0704f34338"),
    "development_opportunity": (6, "b420551313132b9a5ab40a1d36318cf22c6a117ea2ccef689237eec972d572d1"),
    "evolution": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "focus_refresh": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "media_voters": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "owner_hiring": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "owner_meddling": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "owner_patience": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "owner_spending": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "player_loop": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "producers": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "profiles": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "relationships": (47, "61656f0cdb9db7492cc2dacc9e9e6d01f95111e76155833901b1932bb75fe16e"),
    "retirement": (189, "5462af543a8f5ed7e2b2fb9a42c09d3d1bd3acb4b330e5c52d62091172bdf28d"),
    "scout_directors": (1, "26b3426b2593763c96d0890b4a77a0bbf66d13fc512b0c6b138a23c290f30a2a"),
    "trade_requests": (7, "784c14406229a156b86420e4562ce9b52a1d78f868fa7173291cb64ce5ba9c37"),
}


def _repo_rel(path_value):
    text = str(path_value or "").strip().replace("\\", "/")
    if not text:
        return None
    root_prefix = str(_REPO_ROOT).replace("\\", "/").rstrip("/") + "/"
    if text.startswith(root_prefix):
        return text[len(root_prefix):]
    idx = text.rfind("/data/")
    if idx != -1:
        return text[idx + 1:]
    return text


def _config_sha256(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _flatten_config(obj, prefix):
    """Flatten a nested clearance config dict/list/tuple into (constant_name, value) pairs."""
    if isinstance(obj, dict):
        for key in sorted(obj):
            yield from _flatten_config(obj[key], f"{prefix}.{key}")
    elif isinstance(obj, (list, tuple)):
        if obj and all(isinstance(item, (list, tuple)) and len(item) == 2 for item in obj):
            for age, val in obj:
                yield f"{prefix}[{age}]", val
        else:
            for idx, item in enumerate(obj):
                yield f"{prefix}[{idx}]", item
    else:
        yield prefix, obj


def _verify_clearance_report(doc, clearance_path, *, expected_sha256=None):
    report_sha = str(doc.get("report_sha256") or "").strip()
    if not report_sha:
        raise LedgerError(f"{clearance_path.name}: missing report_sha256")
    report_path = doc.get("report_path")
    candidates = []
    in_repo = clearance_path.resolve().is_relative_to(_REPO_ROOT.resolve())
    if report_path:
        rel = _repo_rel(report_path)
        if in_repo and rel:
            candidates.append(_REPO_ROOT / rel)
        candidates.append(Path(report_path))
    candidates.append(clearance_path.parent.parent / "features_2026.md")
    seen = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_file():
            actual = hashlib.sha256(candidate.read_bytes()).hexdigest()
            if actual != report_sha:
                raise LedgerError(
                    f"{clearance_path.name}: report_sha256 {report_sha} does not match {candidate} ({actual})")
            if expected_sha256 is not None and actual != expected_sha256:
                raise LedgerError(
                    f"{clearance_path.name}: report_sha256 {actual} does not match expected {expected_sha256}")
            return actual
    raise LedgerError(f"{clearance_path.name}: report file not found (report_path={report_path!r})")


def clearance_entries(clearances_dir=None, *, expected_protorunc_sha256=_PROTORUNC_SHA256,
                      require_all_protorunc=None):
    """Load and validate PROTORUNC-style clearance JSON files into ledger entry dicts."""
    if require_all_protorunc is None:
        require_all_protorunc = clearances_dir is None
    cdir = Path(clearances_dir) if clearances_dir is not None else _DEFAULT_CLEARANCES
    if not cdir.is_dir():
        raise LedgerError(f"clearances directory not found: {cdir}")
    files = sorted(cdir.glob("*.json"))
    if not files:
        raise LedgerError(f"no clearance JSON files found in {cdir}")
    entries = []
    seen_features = set()
    for path in files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("schema") != "personality-feature-clearance-v1":
            raise LedgerError(f"{path.name}: unexpected clearance schema {doc.get('schema')!r}")
        feature = doc.get("feature")
        version = doc.get("version")
        if not feature or not version:
            raise LedgerError(f"{path.name}: clearance missing feature or version")
        config = doc.get("config")
        if not isinstance(config, dict) or not config:
            raise LedgerError(f"{path.name}: clearance config must be a non-empty object")
        flat = list(_flatten_config(config, feature))
        if not flat:
            raise LedgerError(f"{path.name}: clearance config produced 0 entries")
        config_sha = _config_sha256(config)
        if feature in _PROTORUNC_CLEARANCE_MANIFEST:
            if version != "protorunc-1":
                raise LedgerError(
                    f"{path.name}: PROTORUNC manifest feature {feature!r} must have version 'protorunc-1', got {version!r}")
            verified_sha = _verify_clearance_report(doc, path, expected_sha256=expected_protorunc_sha256)
            exp_count, exp_csha = _PROTORUNC_CLEARANCE_MANIFEST[feature]
            if len(flat) != exp_count:
                raise LedgerError(
                    f"{path.name}: expected {exp_count} entries for {feature}, got {len(flat)}")
            if config_sha != exp_csha:
                raise LedgerError(
                    f"{path.name}: config_sha256 {config_sha} does not match expected {exp_csha} for {feature}")
        else:
            if version == "protorunc-1":
                raise LedgerError(f"{path.name}: unexpected protorunc-1 feature {feature!r}")
            verified_sha = _verify_clearance_report(doc, path)
        seen_features.add(feature)
        season = int((doc.get("shadow_from") or {}).get("season") or 2026)
        report_rel = _repo_rel(doc.get("report_path"))
        run_label = doc.get("source_label")
        note = (f"clearance {path.name}; source_db={doc.get('source_db')}; "
                f"league={doc.get('source_league_id')}; report_sha256={verified_sha}; "
                f"config_sha256={config_sha}")
        for name, raw_val in flat:
            decl = declaration(name)
            entries.append({
                "constant_name": name,
                "value": canonical_value(name, raw_val),
                "value_type": decl.value_type,
                "unit": decl.unit,
                "version": version,
                "season": season,
                "scope": feature,
                "report_path": report_rel,
                "run_label": run_label,
                "note": note,
            })
    if require_all_protorunc:
        missing = sorted(set(_PROTORUNC_CLEARANCE_MANIFEST) - seen_features)
        if missing:
            raise LedgerError(f"{cdir}: missing PROTORUNC clearances: {', '.join(missing)}")
    return entries


_P4_SUPERSIM_CONSTANTS = (
    ("supersim_pass_play.throwto_weight_playbook_odds", "40", "Sabos 0, vanilla 85"),
    ("supersim_pass_play.throwto_weight_matchup_odds", "60", "Sabos 100, vanilla 15"),
    ("supersim_pass_play.short_pass_yardage", "4.5", "Sabos 3, vanilla 5"),
    ("supersim_pass_play.openreceiver_maxinitialyac_distance", "5.5", "Sabos 4, vanilla 7"),
    ("supersim_receiver_routes.rb_flat_left.y", "-1", "Sabos -4, vanilla 1"),
    ("supersim_receiver_routes.rb_flat_right.y", "-1", "Sabos -4, vanilla 1"),
    ("supersim_receiver_routes.rb_angle.y", "0", "Sabos -4, vanilla 3"),
    ("supersim_receiver_routes.swing_left.y", "-1", "Sabos -4, vanilla 1"),
    ("supersim_receiver_routes.swing_right.y", "-1", "Sabos -4, vanilla 1"),
    ("supersim_fumble_offenserecover_chance.max_player1", "55", "Sabos 82, vanilla 55"),
    ("supersim_fumble_offenserecover_chance.min_player1", "45", "Sabos 82, vanilla 45"),
    ("supersim_receiver_routes.max_route_distance_variance_percent", "60",
     "Sabos D48 60 (vanilla 0); verified clean in Mu_MuSupersimP4Final.fbmod (audit-cp M-3187/M-3196)"),
)


def _verify_p4_recipe(recipe_path, *, verify_recipe=True, expected_sha256=_P4_RECIPE_SHA256):
    if not verify_recipe:
        return {"recipe_verified": False, "recipe_path": _repo_rel(recipe_path), "recipe_sha256": None,
                "recipe_map": None}
    if not recipe_path or not Path(recipe_path).is_file():
        raise LedgerError(
            f"P4 supersim recipe not found: {recipe_path} (pass --recipe PATH or --no-recipe-check)")
    try:
        raw_bytes = Path(recipe_path).read_bytes()
        raw_text = raw_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise LedgerError(f"cannot read P4 recipe {recipe_path}: {err}") from err
    recipe_sha = hashlib.sha256(raw_bytes).hexdigest()
    recipe_map = _parse_recipe_ebx(raw_text, recipe_path)
    for name, expected, _note in _P4_SUPERSIM_CONSTANTS:
        if name not in recipe_map:
            raise LedgerError(f"{recipe_path}: missing {name}")
        actual = canonical_value(name, recipe_map[name])
        if actual != canonical_value(name, expected):
            raise LedgerError(f"{recipe_path}: {name} is {actual}, expected {expected}")
    if expected_sha256 is not None and recipe_sha != expected_sha256:
        raise LedgerError(
            f"{recipe_path}: recipe_sha256 {recipe_sha} does not match expected {expected_sha256}")
    return {
        "recipe_verified": True,
        "recipe_path": _repo_rel(recipe_path),
        "recipe_sha256": recipe_sha,
        "recipe_map": recipe_map,
    }


def _make_entry(name, raw_val, version, *, season=2026, scope=None, report_path=None, run_label=None, note=None,
                set_by=None):
    decl = declaration(name)
    return {
        "constant_name": name,
        "value": canonical_value(name, raw_val),
        "value_type": decl.value_type,
        "unit": decl.unit,
        "version": _version(version),
        "season": season,
        "scope": scope,
        "report_path": report_path,
        "run_label": run_label,
        "set_by": set_by,
        "note": note,
    }


def canonical_entries(clearances_dir=None, *, recipe_path=None, verify_recipe=True):
    """Build the complete P6-03 ledger entries from PROTORUNC clearances and live engine/receipt sources."""
    from engines import free_agency_engine, gm_trade_engine, progression, retirement_policy, transactions_engine
    from engines.gm_direction import SLOTS as gm_direction_slots
    from engines.inbox import voice as inbox_voice
    from engines.tuning import supersim_loop
    from newsroom import press_agents
    from pipeline import league_office

    cdir = Path(clearances_dir) if clearances_dir is not None else _DEFAULT_CLEARANCES
    rpath = Path(recipe_path) if recipe_path is not None else _DEFAULT_RECIPE
    recipe_info = _verify_p4_recipe(rpath, verify_recipe=verify_recipe)
    if recipe_info["recipe_map"] is not None:
        recipe_values = recipe_info["recipe_map"]
    else:
        if not rpath.is_file():
            raise LedgerError(f"P4 supersim recipe not found: {rpath}")
        recipe_values = _load_recipe_ebx(rpath)

    entries = [
        # Trade flow (P3-08 + M-3766)
        _make_entry("TALK_STALL", gm_trade_engine.TALK_STALL, "v3", season=2036, scope="planner",
                    report_path="docs/reference/TUNING_LEDGER.md", run_label="p3-08-remeasure",
                    note="JR 2026-11-13: deterministic 2036 w4-8 replay 15/25 stalled = 60.0%"),
        _make_entry("IN_SEASON_TARGET", gm_trade_engine.IN_SEASON_TARGET, "m-3766", season=2026, scope="trade_pacing",
                    report_path="data/tuning/seasons/PROTORUNC/decisions_2026.md", run_label="CAREER-TUNE-PROTORUNC",
                    note="JR 2026-12-05 M-3766 (1.5x 20->30, fce58549); PROTORUNC A4=16 in 5-21 band"),
        _make_entry("IN_SEASON_TUNE_TARGET", gm_trade_engine.IN_SEASON_TUNE_TARGET, "m-4718", season=2026,
                    scope="trade_pacing", report_path="docs/reference/A4_OFFSEASON_GENERATION.md", run_label="builder-216",
                    set_by="builder-216",
                    note="JR 2026-12-12 M-4718 N1: tuning databases only, live keeps 30; ART-0012 16 seeds max 23 (gate 3-25, mean <=21)"),
        _make_entry("MAX_NEW_PER_WEEK", gm_trade_engine.MAX_NEW_PER_WEEK, "m-3766", season=2026, scope="trade_pacing",
                    report_path="data/tuning/seasons/PROTORUNC/decisions_2026.md", run_label="CAREER-TUNE-PROTORUNC",
                    note="JR 2026-12-05 M-3766 (4->6, fce58549)"),
        _make_entry("MAX_OPEN", gm_trade_engine.MAX_OPEN, "m-3766", season=2026, scope="trade_pacing",
                    report_path="data/tuning/seasons/PROTORUNC/decisions_2026.md", run_label="CAREER-TUNE-PROTORUNC",
                    note="JR 2026-12-05 M-3766 (6->9, fce58549)"),
        _make_entry("IN_SEASON_MAX_OPEN", gm_trade_engine.IN_SEASON_MAX_OPEN, "m-3766", season=2026, scope="trade_pacing",
                    report_path="data/tuning/seasons/PROTORUNC/decisions_2026.md", run_label="CAREER-TUNE-PROTORUNC",
                    note="JR 2026-12-05 M-3766 (16->24, fce58549)"),
        _make_entry("MAX_BLOCKBUSTERS", gm_trade_engine.MAX_BLOCKBUSTERS, "v1", season=2026, scope="trade_pacing",
                    report_path="docs/reference/TUNING_LEDGER.md", run_label="2026-10-20-spotrac",
                    note="JR 2026-10-20 Spotrac call: seasonal blockbuster cap (engines/gm_trade_engine.py)"),
        # P4-05 supersim loop gate
        _make_entry("supersim_loop.NOISE_FLOOR", supersim_loop.NOISE_FLOOR, "p4-05", season=2026, scope="supersim_loop",
                    report_path="docs/reference/P4_05_NOISE_FLOOR.md", run_label="p4-05-noise-floor-2",
                    note="15.0% baseline spread (0.213 vs 0.245) -> --repeats 3 and 0.03 noise floor"),
        _make_entry("supersim_loop.GAIN", supersim_loop.GAIN, "p4-05", season=2026, scope="supersim_loop",
                    report_path="docs/reference/P4_06_SUPERSIM_TUNE.md", run_label="p4-06-tune",
                    note="relative supersim acceptance threshold max(0.02*best, 0.03)"),
    ]
    # Offseason generation, tuning databases only (A4_OFFSEASON_GENERATION.md §3/§7; recorded 2026-12-13
    # builder-221 under M-4773/M-4772 F3 at the values main ships, so P6-05's freeze covers them)
    from engines import draft_room
    gene_note = "shipped value on main 2026-12-13; tuning gate OFFSEASON_LIVE_* / madden_tune_* only, live keeps the parent"
    entries.extend([
        _make_entry("OFFSEASON_TUNE_RANGE[0]", gm_trade_engine.OFFSEASON_TUNE_RANGE[0], "genscale-1", season=2026,
                    scope="offseason_generation", report_path="docs/reference/A4_OFFSEASON_GENERATION.md",
                    run_label="M-4773", set_by="builder-221",
                    note=f"tuning offseason pacing target 95-110 (§5.8, M-4695/M-4705); {gene_note}"),
        _make_entry("OFFSEASON_TUNE_RANGE[1]", gm_trade_engine.OFFSEASON_TUNE_RANGE[1], "genscale-1", season=2026,
                    scope="offseason_generation", report_path="docs/reference/A4_OFFSEASON_GENERATION.md",
                    run_label="M-4773", set_by="builder-221",
                    note=f"tuning offseason pacing target 95-110 (§5.8, M-4695/M-4705); {gene_note}"),
        _make_entry("OFFSEASON_TUNE_MAX_NEW", gm_trade_engine.OFFSEASON_TUNE_MAX_NEW, "genscale-1", season=2026,
                    scope="offseason_generation", report_path="docs/reference/A4_OFFSEASON_GENERATION.md",
                    run_label="M-4773", set_by="builder-221",
                    note=f"new offseason proposals a tuning pass (§3, M-4632; live keeps the in-season 6); {gene_note}"),
        _make_entry("OFFSEASON_TUNE_MAX_OPEN", gm_trade_engine.OFFSEASON_TUNE_MAX_OPEN, "genscale-1", season=2026,
                    scope="offseason_generation", report_path="docs/reference/A4_OFFSEASON_GENERATION.md",
                    run_label="M-4773", set_by="builder-221",
                    note=f"concurrent open offseason proposals on a tuning database (§3; live keeps 9); {gene_note}"),
        _make_entry("OFFSEASON_PASSES", gm_trade_engine.OFFSEASON_PASSES, "genscale-1", season=2026,
                    scope="offseason_generation", report_path="docs/reference/A4_OFFSEASON_GENERATION.md",
                    run_label="M-4773", set_by="builder-221",
                    note=f"engine runs an offseason stage on a tuning database (§5.5, M-4632 F4; live always 1); {gene_note}"),
        _make_entry("OFFSEASON_TUNE_THETA_SCALE", gm_trade_engine.OFFSEASON_TUNE_THETA_SCALE, "genscale-1", season=2026,
                    scope="offseason_generation", report_path="docs/reference/A4_OFFSEASON_GENERATION.md",
                    run_label="M-4773", set_by="builder-221",
                    note=f"acceptance-widening scale on the tuning offseason bar, shipped 0.0 = parent bar (§5.7, M-4679); {gene_note}"),
        _make_entry("draft_room.MAX_DRAFT_DAY_PROPOSALS", draft_room.MAX_DRAFT_DAY_PROPOSALS, "genscale-1", season=2026,
                    scope="offseason_generation", report_path="docs/reference/A4_OFFSEASON_GENERATION.md",
                    run_label="M-4773", set_by="builder-221",
                    note=f"live draft-day trade proposals a draft, the parent's cap (Q8); {gene_note}"),
        _make_entry("draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS", draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS, "genscale-1",
                    season=2026, scope="offseason_generation",
                    report_path="docs/reference/A4_OFFSEASON_GENERATION.md", run_label="M-4773", set_by="builder-221",
                    note=f"draft-day proposals a draft on a tuning database (§5.8; 16 measured +2 a season over 10); {gene_note}"),
    ])
    # P4-06 / P4-07 supersim constants (12 primary + 2,172 Sabos base_op constants in recipe.json)
    recipe_suffix = "" if verify_recipe else "; recipe_verified=false"
    for name, _val, note in _P4_SUPERSIM_CONSTANTS:
        entries.append(_make_entry(
            name, recipe_values[name], "p4-final", season=2026, scope="supersim",
            report_path="docs/reference/P4_06_SUPERSIM_TUNE.md", run_label="mu-base-verify",
            note=f"{note}; Mu_MuSupersimP4Final.fbmod (Mu Tune 0.1707, Mu Base 0.1730, PROTORUNC 0.163){recipe_suffix}"))
    for name in sorted(recipe_values):
        if name in _P4_SUPERSIM_NAMES:
            continue
        entries.append(_make_entry(
            name, recipe_values[name], "p4-final", season=2026, scope="supersim",
            report_path="docs/reference/P4_06_SUPERSIM_TUNE.md", run_label="mu-base-verify",
            note=f"Sabos Franchise Mod / Mu_MuSupersimP4Final.fbmod base_op{recipe_suffix}"))
    # P7 / fatrot-1 supersim fatigue rotation overlay (M-4911/M-4912, FATIGUE_ROTATION_PROBE_PLAN U6):
    # the two values JR accepted on 2026-12-14 for Mu_FatigueRotation1.fbmod, recorded beside the unedited
    # p4-final rows (a new post-freeze version, 2,530 constants across 15 versions).
    entries.extend([
        _make_entry("supersim_fatigue.HBSubstitutionFatigueThreshold", 0.4, "fatrot-1", season=2026,
                    scope="supersim", report_path="docs/reference/FATIGUE_ROTATION_PROBE.md",
                    run_label="fatigue-rotation-1", set_by="builder-231",
                    note="P7 (fatigue-comb) accepted by JR 2026-12-14 (M-4911): HBSubstitutionFatigueThreshold 0.4 "
                         "with MultiplierRb 2.3; 13-op overlay Mu_FatigueRotation1.fbmod"),
        _make_entry("supersim_fatigue.MultiplierRb", 2.3, "fatrot-1", season=2026,
                    scope="supersim", report_path="docs/reference/FATIGUE_ROTATION_PROBE.md",
                    run_label="fatigue-rotation-1", set_by="builder-231",
                    note="P7 (fatigue-comb) accepted by JR 2026-12-14 (M-4911): MultiplierRb 2.3 with "
                         "HBSubstitutionFatigueThreshold 0.4; 13-op overlay Mu_FatigueRotation1.fbmod"),
    ])

    # P3-02 / P3-04a progression calibration (engines/progression.py AGE_BAND_OFFSET)
    for idx, band in enumerate(_PROGRESSION_BANDS):
        entries.append(_make_entry(
            f"progression.AGE_BAND_OFFSET[{idx}]", progression.AGE_BAND_OFFSET[idx], "p3-04a",
            season=2036, scope="progression", report_path="docs/reference/PROGRESSION_FIT_2026-11-12.md",
            run_label="2035-2036-backtest",
            note=f"band {band}; 2035->2036 Madden backtest (1,385 players), baseline kept per PROGRESSION_FIT_2026-11-12.md §9"))

    # P5 PROTORUNC 20 feature clearances
    entries.extend(clearance_entries(cdir, require_all_protorunc=True))

    # RETIRE_ACTIVE policy versions & guards (RETIRE_ACTIVE_PLAN.md, cf1debc4, a99ad4df)
    entries.extend([
        _make_entry("retirement.policy_version", retirement_policy.CALIBRATED_POLICY_VERSION, "protorunc-1",
                    season=2026, scope="retirement", report_path="docs/done/RETIRE_ACTIVE_PLAN.md",
                    run_label="CAREER-TUNE-PROTORUNC",
                    note="keep-only retirement policy version (engines/retirement_policy.py)"),
        _make_entry("retirement.active_policy_version", retirement_policy.CALIBRATED_ACTIVE_POLICY_VERSION,
                    "protorunc-1", season=2026, scope="retirement", report_path="docs/done/RETIRE_ACTIVE_PLAN.md",
                    run_label="CAREER-TUNE-PROTORUNC",
                    note="RETIRE_ACTIVE policy version; 236 counterfactual retirements in 180-260 band"),
        _make_entry("retirement.active_guards.signed_ovr_min", league_office.RETIRE_ACTIVE_SIGNED_OVR_MIN,
                    "signed_ovr_75", season=2026, scope="retirement", report_path="docs/done/RETIRE_ACTIVE_PLAN.md",
                    run_label="CAREER-TUNE-PROTORUNC",
                    note=(f"JR-C / cf1debc4: Signed/Expiring players with OVR >= "
                          f"{league_office.RETIRE_ACTIVE_SIGNED_OVR_MIN} and age < "
                          f"{league_office.RETIRE_ACTIVE_SIGNED_MAX_AGE} protected")),
        _make_entry("retirement.active_guards.signed_max_age", league_office.RETIRE_ACTIVE_SIGNED_MAX_AGE,
                    "signed_ovr_75", season=2026, scope="retirement", report_path="docs/done/RETIRE_ACTIVE_PLAN.md",
                    run_label="CAREER-TUNE-PROTORUNC",
                    note=(f"JR-C / cf1debc4: exclusive upper age bound (< {league_office.RETIRE_ACTIVE_SIGNED_MAX_AGE}) "
                          f"for RETIRE_ACTIVE signed protection")),
    ])
    for grp, floor in gm_direction_slots.items():
        entries.append(_make_entry(
            f"retirement.active_guards.position_floor[{grp}]", floor, "protorunc-1", season=2026,
            scope="retirement", report_path="docs/done/RETIRE_ACTIVE_PLAN.md",
            run_label="CAREER-TUNE-PROTORUNC",
            note="ActiveRetirementGuards per-team positional floor from engines.gm_direction.SLOTS (IR excluded)"))

    # P5-12 Free agency facility sensitivities (engines/free_agency_engine.py, M-3902 / 53a627d2)
    entries.extend([
        _make_entry("free_agency.family_travel_weight", free_agency_engine.FAMILY_TRAVEL_W, "p5-12", season=2026,
                    scope="free_agency", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="M-3902",
                    note="P5-12 veteran (age >= 30) or LOYAL weight on family_treatment and team_travel"),
        _make_entry("free_agency.ego_facility_penalty", free_agency_engine.EGO_PENALTY, "p5-12", season=2026,
                    scope="free_agency", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="M-3902",
                    note="P5-12 flat -0.05 utility penalty when ego >= 85 and locker_room or weight_room <= D+"),
        _make_entry("free_agency.high_ego_threshold", free_agency_engine.HIGH_EGO, "p5-12", season=2026,
                    scope="free_agency", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="M-3902",
                    note="P5-12 high-ego threshold on 0-100 scale (slider >= 8.5)"),
        _make_entry("free_agency.facility_refusal_band", free_agency_engine.REFUSAL_BAND, "p5-12", season=2026,
                    scope="free_agency", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="M-3902",
                    note="P5-12 Q2: high-ego player refuses F-graded facility team outright"),
        _make_entry("free_agency.org_contention_weight", free_agency_engine.ORG_CONTENTION_W, "p5-12", season=2026,
                    scope="free_agency", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="M-3902",
                    note="S_org = 0.70 S_contention + 0.30 facility_score (engines/free_agency_engine.py)"),
        _make_entry("free_agency.org_facility_weight", free_agency_engine.ORG_FACILITY_W, "p5-12", season=2026,
                    scope="free_agency", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="M-3902",
                    note="S_org = 0.70 S_contention + 0.30 facility_score (engines/free_agency_engine.py)"),
        _make_entry("free_agency.vet_age", free_agency_engine.VET_AGE, "p5-12", season=2026,
                    scope="free_agency", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="M-3902",
                    note="P5-12 veteran age threshold (>= 30) for family_travel_weight (engines/free_agency_engine.py VET_AGE)"),
        _make_entry("free_agency.ego_room_worst", free_agency_engine.EGO_ROOM_WORST, "p5-12", season=2026,
                    scope="free_agency", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="M-3902",
                    note="P5-12 worst locker/weight room grade (<= D+) triggering high-ego penalty (EGO_ROOM_WORST)"),
    ])

    # P7-01 Roster limits & P1-09/P1-10/P8-10 operational budgets
    entries.extend([
        _make_entry("transactions.roster_limit", transactions_engine.ROSTER_LIMIT, "p7-01", season=2026,
                    scope="roster", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="CAREER-MUBASE",
                    note="M27-Pre80Cut65SalaryCapADD40Pr3yVer1-1 active cut-day roster limit (JR verified)"),
        _make_entry("transactions.offseason_roster_limit", transactions_engine.OFFSEASON_ROSTER_LIMIT, "p7-01",
                    season=2026, scope="roster", report_path="docs/CLOSE_OUT_CHECKLIST.md", run_label="CAREER-MUBASE",
                    note="M27-Pre80Cut65SalaryCapADD40Pr3yVer1-1 preseason/offseason roster cap"),
        _make_entry("inbox.INBOX_LLM_BUDGET_S", inbox_voice.INBOX_LLM_BUDGET_S, "p8-10", season=2026,
                    scope="inbox", report_path="docs/reference/P8_PAGE_CHECKS_2026-11-12.md", run_label="p8-09-presser",
                    note="raised 4.0 -> 10.0 s in dc961851 after P8-10 live GM_TALK latency"),
        _make_entry("press.BASE_PATIENCE", press_agents.BASE_PATIENCE, "p1-10", season=2026,
                    scope="press", report_path="docs/reference/P1_LATENCY_AND_INBOX_GATE.md", run_label="p1-10",
                    note="corpus re-check over 175 transcripts (mean 11.95 questions/presser)"),
    ])
    names = {entry["constant_name"] for entry in entries}
    if names != set(DECLARED):
        missing = sorted(set(DECLARED) - names)[:5]
        extra = sorted(names - set(DECLARED))[:5]
        raise LedgerError(f"canonical_entries constants {len(names)} != DECLARED {len(DECLARED)} "
                          f"(missing {missing}, extra {extra})")
    return entries


def _restate_frozen(cur, entry, version):
    """Re-state one row of an ALREADY frozen version from a snapshot: the stored row must already say the same.
    A snapshot may rebuild a frozen version, never edit one (P6-05's change-control rule)."""
    name = entry["constant_name"]
    existing = _fetch(cur, name, version)
    if existing is None:
        raise FrozenVersion(
            f"{version} is frozen: the snapshot adds {name} under it, which a frozen version refuses; "
            f"record a new version")
    decl = declaration(name)
    canonical = canonical_value(name, entry["value"])
    unit = _text(entry.get("unit"), "unit") or decl.unit
    if (existing["value"], existing["value_type"], existing["unit"]) != (canonical, decl.value_type, unit):
        raise FrozenVersion(
            f"{version} is frozen: the snapshot would change {name} from {existing['value']} "
            f"({existing['value_type']}) to {canonical} ({decl.value_type}); a change after the freeze needs a "
            f"new version")
    return existing


def populate_entries(cur, entries, *, set_by=None, replace=False, freezes=None):
    """Record a list of ledger entries (each carrying its own version and receipt) and, given `freezes`, re-instate
    the snapshot's freeze declarations after the constants are written (a declaration needs rows to declare).

    A frozen version is immutable here too: its constants are only re-stated from the snapshot when the stored row
    already says the same, and the declaration is restored verbatim — `frozen_by` included — so
    `populate` → `export` reproduces `data/tuning/frozen.json` byte for byte. A declaration that differs from the
    stored one is refused even under `replace`: `populate` is a rebuild, not a place to re-declare a freeze (that
    is `freeze --replace`, an explicit act), so a snapshot cannot silently rewrite who froze a version
    (M-4787 F2). Returns the stored rows."""
    actor_value = actor(set_by)
    frozen_now = {row["version"] for row in list_freezes(cur)}
    out = []
    for entry in entries:
        version = _version(entry["version"])
        if version in frozen_now:
            out.append(_restate_frozen(cur, entry, version))
            continue
        out.append(record(
            cur,
            entry["constant_name"],
            entry["value"],
            version,
            unit=entry.get("unit"),
            season=entry.get("season"),
            scope=entry.get("scope"),
            report_path=entry.get("report_path"),
            run_label=entry.get("run_label"),
            note=entry.get("note"),
            set_by=entry.get("set_by") or actor_value,
            replace=replace,
        ))
    if freezes:
        restore_freezes(cur, freezes, replace=False)
    return out


def _resolve_recipe_path(recipe_path):
    if recipe_path is None:
        return _DEFAULT_RECIPE
    p = Path(recipe_path)
    if not p.is_absolute():
        return _REPO_ROOT / p
    return p


def verify_p4_rows_against_recipe(rows, recipe_path=None, *, recipe_map=None):
    """Verify that DB p4-final rows match the P4 recipe's 2,184 keys and canonical values."""
    if recipe_map is None:
        recipe_map = _load_recipe_ebx(_resolve_recipe_path(recipe_path))
    p4_rows = {}
    for row in rows:
        if row.get("version") != "p4-final":
            continue
        name = row["constant_name"]
        val = canonical_value(name, row["value"])
        if name in p4_rows:
            raise LedgerError(f"duplicate p4-final row for {name}")
        p4_rows[name] = val
    recipe_keys = set(recipe_map)
    db_keys = set(p4_rows)
    missing = sorted(recipe_keys - db_keys)
    if missing:
        raise LedgerError(f"DB p4-final missing {len(missing)} recipe constant(s), e.g. {missing[0]}")
    extra = sorted(db_keys - recipe_keys)
    if extra:
        raise LedgerError(f"DB p4-final has {len(extra)} extra constant(s) not in recipe, e.g. {extra[0]}")
    for name in sorted(recipe_keys):
        expected = canonical_value(name, recipe_map[name])
        actual = p4_rows[name]
        if actual != expected:
            raise LedgerError(f"DB p4-final {name}={actual} != recipe {expected}")


def export_snapshot(cur=None, *, entries=None, freezes=None, include_db_meta=False,
                    recipe_verified=False, recipe_path=None, recipe_sha256=None, recipe_map=None):
    """Export the tuning ledger as a deterministic JSON-serializable snapshot dict."""
    if cur is not None:
        rows = all_rows(cur)
        freeze_rows = list_freezes(cur)
    else:
        rows = list(entries or [])
        freeze_rows = list(freezes or [])

    constants_out = []
    for row in sorted(rows, key=lambda r: (r.get("scope") or "", r["constant_name"], r["version"])):
        item = {
            "constant_name": row["constant_name"],
            "value": canonical_value(row["constant_name"], row["value"]),
            "value_type": row["value_type"],
            "unit": row.get("unit"),
            "version": row["version"],
            "season": row.get("season"),
            "scope": row.get("scope"),
            "report_path": _repo_rel(row.get("report_path")),
            "run_label": row.get("run_label"),
            "set_by": row.get("set_by"),
            "note": row.get("note"),
        }
        if include_db_meta:
            if row.get("id") is not None:
                item["id"] = row["id"]
            if row.get("set_at") is not None:
                sa = row["set_at"]
                item["set_at"] = sa.isoformat() if hasattr(sa, "isoformat") else str(sa)
        constants_out.append(item)

    freezes_out = []
    for f in freeze_rows:
        fitem = {
            "version": f["version"],
            "frozen_by": f["frozen_by"],
            "report_path": _repo_rel(f.get("report_path")),
            "run_label": f.get("run_label"),
            "note": f.get("note"),
        }
        if include_db_meta and f.get("frozen_at") is not None:
            fa = f["frozen_at"]
            fitem["frozen_at"] = fa.isoformat() if hasattr(fa, "isoformat") else str(fa)
        freezes_out.append(fitem)

    unverified_db_p4 = any(
        row.get("version") == "p4-final" and "recipe_verified=false" in str(row.get("note") or "")
        for row in rows
    )
    effective_recipe_verified = bool(recipe_verified) and not unverified_db_p4
    resolved_recipe_path = _repo_rel(recipe_path) if recipe_path else _repo_rel(_DEFAULT_RECIPE)
    if effective_recipe_verified:
        if not recipe_sha256:
            raise LedgerError("export_snapshot(recipe_verified=True) requires recipe_sha256")
        if cur is not None:
            verify_p4_rows_against_recipe(rows, recipe_path, recipe_map=recipe_map)
        resolved_recipe_sha = recipe_sha256
    else:
        resolved_recipe_sha = None

    return {
        "schema": "mu-tuning-ledger-v1",
        "generated_by": "tools.tuning_ledger",
        "sources": {
            "protorunc": {
                "run_label": "CAREER-TUNE-PROTORUNC",
                "source_db": "madden_tune_protorunc",
                "source_league_id": 1287775425,
                "version": "protorunc-1",
                "report_path": "data/tuning/seasons/PROTORUNC/features_2026.md",
                "report_sha256": _PROTORUNC_SHA256,
                "season_report_path": "data/tuning/seasons/PROTORUNC/season_2026.md",
                "season_score": 0.163,
                "decisions_report_path": "data/tuning/seasons/PROTORUNC/decisions_2026.md",
                "clearances_count": len(_PROTORUNC_CLEARANCE_MANIFEST),
                "clearance_config_sha256s": {
                    feat: sha for feat, (_cnt, sha) in _PROTORUNC_CLEARANCE_MANIFEST.items()
                },
            },
            "p4_supersim": {
                "version": "p4-final",
                "report_path": "docs/reference/P4_06_SUPERSIM_TUNE.md",
                "run_label": "mu-base-verify",
                "mod_name": "Mu_MuSupersimP4Final.fbmod",
                "recipe_path": resolved_recipe_path,
                "recipe_sha256": resolved_recipe_sha,
                "recipe_verified": effective_recipe_verified,
                "mu_tune_score": 0.1707,
                "mu_base_score": 0.1730,
            },
            "retire_active": {
                "plan_path": "docs/done/RETIRE_ACTIVE_PLAN.md",
                "policy_version": "p3-05-calibrated-v1",
                "active_policy_version": "p3-05-retire-active-v3",
                "guard_version": "signed_ovr_75",
            },
            "trade_flow": {
                "report_path": "docs/reference/TUNING_LEDGER.md",
                "talk_stall_version": "v3",
                "talk_stall_run": "p3-08-remeasure",
                "pacing_version": "m-3766",
                "pacing_run": "CAREER-TUNE-PROTORUNC",
                "blockbusters_version": "v1",
                "blockbusters_run": "2026-10-20-spotrac",
            },
            "free_agency_p5_12": {
                "version": "p5-12",
                "report_path": "docs/CLOSE_OUT_CHECKLIST.md",
                "run_label": "M-3902",
            },
            "roster_limits_p7_01": {
                "version": "p7-01",
                "report_path": "docs/CLOSE_OUT_CHECKLIST.md",
                "run_label": "CAREER-MUBASE",
            },
            "progression_p3_04a": {
                "version": "p3-04a",
                "report_path": "docs/reference/PROGRESSION_FIT_2026-11-12.md",
                "run_label": "2035-2036-backtest",
            },
        },
        "constant_count": len(constants_out),
        "constants": constants_out,
        "freezes": freezes_out,
    }
