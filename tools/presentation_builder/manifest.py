"""Owned presentation asset manifest schema, validation, and Build-1 generator (U2).

Implements OWNED_PRESENTATION_MOD_PLAN.md §2.1 & §2.2:
- AssetSpec schema covering Build-1 visual broadcast assets across CBS, FOX, TNF,
  SNF, MNF, and shared routing/font/flow targets (Team Logos and Broadcast Music /
  Audio are intentionally excluded per D2).
- validate_manifest(specs): enforces schema validity, unique non-colliding
  dest_asset / res_name across networks (except intentional shared targets),
  zero unnamespaced replacements of the 10 conflicting primetime logos (M-1956 F2)
  or 3 conflicting timeout flows, allowed Frostbite bundle placement, distinct
  cloned font family identity (M-2118 C1), and the **D35 write-target rule**: a
  clone may write only under `mu/presentation/` / `mu/research/`, or to one of the
  enumerated `ORIGINAL_IDENTITY_OVERWRITES` paths (the 17 CBS hud_selective
  original-identity destinations: 5 Font RES, 12 textures) declared by the spec as
  `identity_mode == "original_identity"`. Any in-place media `flow_res` /
  `movie_chunk` / raw `ebx_edit` spec must also name a path in
  `APPROVED_IN_PLACE_MEDIA_PATHS`, the exact 25 media owner paths JR's complete-mod
  requirement approved in place (Build 1B: 24 movie EBX owners + their 24 movie
  chunks + `shared.prg_sizzle_flow_p`; board M-6134/M-6135). The list stays an
  exact enumerated allow-list, never a prefix or wildcard.
  `original_identity_overwrites` returns the 17 D35 rows and `in_place_media_overwrites`
  the 25 in-place media owner rows; `build.run_build` records both sets in `qa.csv` (42
  rows). `in_place_media_destinations` enumerates the approved in-place media owner paths
  (`import-res`/`import-cas` flow and movie rows), `allow_list_paths` unions both
  sets for the `--allow-original-file` file `build.run_build` writes (42 exact paths),
  and `known_media_gaps` / `known_media_gap_paths` record only unapproved in-place
  baseline specs (none after Build 1B). `out_of_scope_media_gaps` lists explicitly
  what the retained research sources do not cover (low-quality lookups, primetime
  day/dusk variants, postgame flows, unrecovered TNF halftime flows, the intentionally
  untouched shared generic replay wipe, CBS/FOX afternoon media and MNF's missing
  matchup background).
- generate_default_manifest(out_path=None, assets_root=None): deterministic Build-1
  manifest derived from recovered r4/r5 artifacts (275 specs: verified CBS
  hud_selective closure 28 cloned + 17 original-identity EBX, 17 RES, 12 chunks,
  plus fonts/widgets/textures and the 49 approved in-place movie/flow media specs
  across 25 owner paths), runnable 100% offline with pinned SHA-256 digests verified
  against disk.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .owned import (
    OWNED_EBX_RECIPES,
    OWNED_GROUPS,
    OWNED_TEXTURE_RECIPES,
    OWNED_TEXTURE_SHA256,
    RECLASSIFIED_TEXTURE_KEYS,
)
from .texture import TEXTURE_FORMATS

MANIFEST_SCHEMA_VERSION = 1

VALID_NETWORKS: tuple[str, ...] = ("cbs", "fox", "tnf", "snf", "mnf", "shared")
VALID_ASSET_CLASSES: tuple[str, ...] = (
    "scorebug",
    "font_ttf",
    "font_style",
    "watermark",
    "quarter_card",
    "banner",
    "ticker",
    "movie",
    "flow",
)
VALID_KINDS: tuple[str, ...] = (
    "ebx_clone",
    "ebx_edit",
    "texture_import",
    "texture_clone",
    "res_clone",
    "flow_res",
    "movie_chunk",
)

MADDENGAME_BUNDLE = "win32/levels/maddengame/maddengame"
FONT_CONFIG_BUNDLE = "win32/global/rime/rimefontconfig_languageformat_english"
WATERMARK_BRT_BUNDLE = (
    "win32/presentation/banners/screens/maddenhero/"
    "networkbugwatermarkbannerwidget_mh_broadcast_banners_brt"
)

BUNDLE_IDS: dict[str, int] = {
    MADDENGAME_BUNDLE: 1513049150,
    FONT_CONFIG_BUNDLE: 1904190826,
    WATERMARK_BRT_BUNDLE: 948622605,
}

ALLOWED_EXACT_BUNDLES: frozenset[str] = frozenset({MADDENGAME_BUNDLE, FONT_CONFIG_BUNDLE})
ALLOWED_BRT_SUFFIXES: tuple[str, ...] = (
    "_broadcast_banners_brt",
    "_assetlibrary_icons_brt",
    "_high_movies_brt",
)

# Exact 10 conflicting shared primetime texture/icon names from
# tools/mmc_harness/research/packaging_boundary_inventory.json (M-1956 F2):
# 5 explicit RES conflicts + 5 header_identical RES owning conflicting DDS chunks.
CONFLICTING_SHARED_TEXTURES: tuple[str, ...] = (
    "content/broadcastgraphics/textures/logos/gametype/logo_generic",
    "content/broadcastgraphics/textures/logos/general/logo_eas",
    "content/broadcastgraphics/textures/logos/general/logo_eas_madden_black",
    "content/broadcastgraphics/textures/logos/general/logo_eas_madden_white",
    "content/broadcastgraphics/textures/logos/general/logo_nfl",
    "content/ui/imageassetlibraries/global/icons/assets/logos/logos_icon_logos_eas_madden_nfl_logo_bw",
    "content/ui/imageassetlibraries/global/icons/assets/logos/logos_icon_logos_eas_madden_nfl_logo_color",
    "content/ui/imageassetlibraries/global/icons/assets/logos/logos_icon_logos_eas_madden_nfl_logo_white",
    "content/ui/imageassetlibraries/global/icons/assets/logos/logos_icon_logos_eas_madden_nfl_logo_white_color",
    "presentation/banners/screens/maddenhero/textures/gamescoresmall/logo_eamaddennfl_mh",
)
_CONFLICTING_SHARED_TEXTURES_SET = frozenset(CONFLICTING_SHARED_TEXTURES)

# Exact 3 conflicting primetime timeout PresentationFlow RES names.
CONFLICTING_TIMEOUT_FLOWS: tuple[str, ...] = (
    "muse/broadcastpresentation/assets/packages/timeout/2min_music_p",
    "muse/broadcastpresentation/assets/packages/timeout/two_minute_offline_p",
    "muse/broadcastpresentation/assets/packages/timeout/two_minute_p",
)
_CONFLICTING_TIMEOUT_FLOWS_SET = frozenset(CONFLICTING_TIMEOUT_FLOWS)

INTENTIONAL_SHARED_PREFIX = "mu/presentation/shared/"
INTENTIONAL_SHARED_ASSETS: frozenset[str] = frozenset(
    {
        "global/rime/rimefontconfig",
        "ui/screen/ingame/scorehud/scorehudwrapper",
        "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p",
        "prg_sizzle_flow_p",
    }
)

# 5 vanilla/shared EBX reused without cloning in r5/hud_selective_plan.json.
HUD_SELECTIVE_REUSED: tuple[str, ...] = (
    "content/ui/widgets/scorehud/scorehud_teamscore_formatdataprefab",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_diamondteamplateflipped_shared",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teambackground_shared",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teambackgroundhome_shared",
    "ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/scorehud_alertdirectionarrow_mn",
)

# Vanilla font family stems that cloned owned fonts must never collide with (M-2118 C1).
VANILLA_FONT_FAMILIES: frozenset[str] = frozenset(
    {
        "nordt",
        "nordtmedium",
        "nordtbold",
        "nordtextrabold",
        "nordtregular",
        "nordtsemibold",
        "eason",
        "ea_sans",
        "madden_default",
        "arial",
        "roboto",
    }
)

# Asset prefixes deferred out of Build 1 per D2 (Team Logos & Broadcast Music/Audio).
DEFERRED_D2_PREFIXES: tuple[str, ...] = (
    "content/ui/imageassetlibraries/global/teamlogos/",
    "imageassetlibraries/global/teamlogos/",
    "sound/",
)

_BINARY_PAYLOAD_KINDS = frozenset(
    {"texture_import", "texture_clone", "res_clone", "flow_res", "movie_chunk"}
)

# D35 (JR, 2026-11-19): the exact original EA paths the harness may write, as an **enumerated
# allow-list**, never a prefix rule. These are the 17 CBS `hud_selective` `original_identity`
# destinations — 5 Font RES files and 12 CBS textures — which are shipped at their original
# paths rather than cloned under `mu/presentation/`. `build.run_build` writes exactly this set
# (taken from the manifest's own `identity_mode == "original_identity"` specs) to the build's
# allow-list file for `MmcHarness --allow-original-file`, and records every one in `qa.csv`.
# Every other write stays confined to `mu/presentation/` or `mu/research/`.
ORIGINAL_IDENTITY_OVERWRITES: tuple[str, ...] = (
    # 5 font RES destinations (asset and resource share the original path)
    "content/ui/fonts/cbsbold_cbs",
    "content/ui/fonts/cbsboldcaps_cbs",
    "content/ui/fonts/cbsclock_cbs",
    "content/ui/fonts/cbsmedium_cbs",
    "content/ui/fonts/cbssemibold_cbs",
    # 12 CBS texture destinations
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_darktab_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagbargloss_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flaggloweraser_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagglowhexagon_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flatwhiteplate_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyenegative_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyepositive_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_nodowndistancewordmark_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playclockbox_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerstatspanel_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_scorebargloss_cbs",
    "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamtab_cbs",
)
ORIGINAL_IDENTITY_OVERWRITES_SET: frozenset[str] = frozenset(ORIGINAL_IDENTITY_OVERWRITES)
OWNED_WRITE_PREFIXES: tuple[str, ...] = ("mu/presentation/", "mu/research/")
_RES_BEARING_KINDS = frozenset({"texture_import", "texture_clone", "res_clone", "flow_res"})
_CLONE_KINDS = frozenset({"ebx_clone", "texture_clone", "res_clone"})
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

# Source model (M-5581, extended by D52 M-5644): an AssetSpec source is one of
# - `vanilla`: a real vanilla game-Data asset (`source_vanilla`);
# - `recovered_mod`: an unmapped recovered baseline mod-added asset (`source_recovered`,
#   `source_vanilla` empty, pinned recovered payload); or
# - `owned`: a Mu-authored/generated D52 replacement (`source_vanilla` names the real vanilla
#   3495249 structural template, `source_recovered` stays provenance only, no recovered payload
#   is staged/imported, and `metadata["owned_replacement"]` records the recipe + pins).
# - `recovered_media`: the 49 Build 1B in-place movie/flow specs whose payloads are recovered
#   from Icicle22's MNF/SNF/TNF v2.3 mods (`payload_rel`/`payload_sha256` pinned, `source_vanilla`
#   empty, `source_recovered` records the prior applied-baseline name, `metadata[
#   "recovered_media_source"]` records the source mod title/version/author/capture build).
#   It is a distinct origin from `recovered_mod` so the D51/D52 mapping/deferral path does not
#   apply: these rows are raw in-place media imports, not rebuilt EBX graphs.
# The 50 font `res_clone` rows keep a real vanilla template (`content/ui/Fonts/Nordt-Medium`)
# and pin their recovered TTF bytes in `payload_rel`; the original baseline template name is
# recorded in `source_recovered` for provenance.
SOURCE_ORIGINS: tuple[str, ...] = ("vanilla", "recovered_mod", "owned", "recovered_media")
RECOVERED_FONT_SOURCE = "content/ui/fonts/nordtmedium"
VANILLA_FONT_TEMPLATE = "content/ui/Fonts/Nordt-Medium"

# The 18 `ebx_clone` rows whose source is a real vanilla asset (verified against build 3495249's
# `madden27_assets.sqlite` in data/mod_builds/mu_presentation_p0/manifest_source_check.json).
# Every other `ebx_clone` row is a recovered baseline mod-added EBX asset.
VANILLA_EBX_CLONE_KEYS: frozenset[str] = frozenset(
    {
        "cbs.hud_selective.cloned.scorehud_genericmessage_mh",
        "cbs.hud_selective.cloned.scorehud_mh",
        "cbs.hud_selective.cloned.scorehud_playerstats_mh",
        "cbs.hud_selective.cloned.scorehud_teamdownstats_mh",
        "cbs.hud_selective.cloned.scorehud_teamvsteamstats_mh",
        "cbs.omission.genericnflnameplatewidget_mh",
        "cbs.omission.mvpbannerwidget_mh",
        "cbs.omission.playerbannerwidget_mh",
        "cbs.omission.playerrecordbrokenbannerwidget_mh",
        "cbs.watermark.widget",
        "fox.scorebug.scorehud_mh_fox",
        "fox.watermark.widget",
        "snf.compact.gamescoresmallbannerwidget_sn",
        "snf.compact.playerbannerwidget_sn",
        "snf.scorebug.scorehud_sn",
        "tnf.compact.gamescoresmallbannerwidget_tn",
        "tnf.scorebug.scorehud_tn",
        "mnf.scorebug.scorehud_mn",
        "snf.consumer.scorehud_gameinfo_sn",
        "snf.consumer.endofquarterbanner_sn",
        "mnf.consumer.scorehud_mn_mnp",
        "mnf.consumer.scorehud_mn_mnp_glow",
    }
)

# D51 Option 2 (JR, 2026-12-17): the 122 recovered_mod specs use proven vanilla 3495249
# templates instead of importing recovered-baseline payloads. Every template below was
# verified against `data/mod_builds/_index/madden27_assets.sqlite` (build 3495249) as a
# real ebx asset of the expected class; mapped specs become source_origin="vanilla" with
# payload_rel/payload_sha256 cleared so their recovered bytes are never staged or imported.
# Kept columns: `source_recovered` stays the recovered baseline asset name for provenance;
# `metadata["vanilla_template_mapping"]` records group/rule/template_type + the recovered
# payload path/digest for audit (not an active payload).

VANILLA_BROADCAST_FONT_STYLE_PREFIX = (
    "content/ui/ArtStyleGuide/FontStyles/BroadCastPackages/"
)

# Recovered CBS/FOX styles use the vanilla MaddenHero (MH) afternoon theme, TNF uses the
# ThursdayNight (TN) theme, SNF SundayNight (SN) and MNF MondayNight (MN). Each maps to a
# real vanilla RimeFontStyle of the same theme and casing (uppercase vs mixed); the build
# clones that vanilla template and re-points FontLookup[0].FontAssetPath to Mu's cloned TTF.
VANILLA_FONT_STYLE_TEMPLATE_DEFAULTS: dict[str, dict[str, str]] = {
    "cbs": {
        "uppercase": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "NordtExtraBold_Uppercase_MH_FS",
        "mixed": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "NordtExtraBold_MH_FS",
    },
    "fox": {
        "uppercase": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "NordtExtraBold_Uppercase_MH_FS",
        "mixed": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "NordtExtraBold_MH_FS",
    },
    "tnf": {
        "uppercase": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "AthleticProBold_Uppercase_TN_FS",
        "mixed": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "AthleticProBold_TN_FS",
    },
    "snf": {
        "uppercase": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "TungstenBold_Uppercase_SN_FS",
        "mixed": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "TungstenBold_SN_FS",
    },
    "mnf": {
        "uppercase": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "GoodHeadProBold_Uppercase_MN_FS",
        "mixed": VANILLA_BROADCAST_FONT_STYLE_PREFIX + "GoodHeadProBold_MN_FS",
    },
}

# Explicit same-role vanilla template mappings for recovered scorebug/ticker EBX clones.
# Each source path exists verbatim (case-insensitively) in the 3495249 asset index with
# the same EBX type as the recovered baseline asset (RimeWidgetBlueprint).
RECOVERED_VANILLA_TEMPLATE_MAP: dict[str, dict[str, str]] = {
    "cbs.hud_selective.cloned.scorehud_downdistance_mh_cbs": {
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_DownDistance_MH",
        "template_type": "RimeWidgetBlueprint",
        "group": "scorebug_ebx",
        "rule": "vanilla MaddenHero child widget counterpart (same network/theme/role)",
    },
    "cbs.hud_selective.cloned.scorehud_flag_mh_cbs": {
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_Flag_MH",
        "template_type": "RimeWidgetBlueprint",
        "group": "scorebug_ebx",
        "rule": "vanilla MaddenHero child widget counterpart (same network/theme/role)",
    },
    "cbs.hud_selective.cloned.scorehud_playclock_mh_cbs": {
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_PlayClock_MH",
        "template_type": "RimeWidgetBlueprint",
        "group": "scorebug_ebx",
        "rule": "vanilla MaddenHero child widget counterpart (same network/theme/role)",
    },
    "cbs.hud_selective.cloned.scorehud_quarterandclock_mh_cbs": {
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_QuarterAndClock_MH",
        "template_type": "RimeWidgetBlueprint",
        "group": "scorebug_ebx",
        "rule": "vanilla MaddenHero child widget counterpart (same network/theme/role)",
    },
    "cbs.hud_selective.cloned.scorehud_teamscore_mh_cbs": {
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_TeamScore_MH",
        "template_type": "RimeWidgetBlueprint",
        "group": "scorebug_ebx",
        "rule": "vanilla MaddenHero child widget counterpart (same network/theme/role)",
    },
    "cbs.hud_selective.cloned.scorehud_timeout_widget_mh_cbs": {
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_Timeout_Widget_MH",
        "template_type": "RimeWidgetBlueprint",
        "group": "scorebug_ebx",
        "rule": "vanilla MaddenHero child widget counterpart (same network/theme/role)",
    },
    "fox.scorebug.scorehud_quarterandclock_mh_fox": {
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_QuarterAndClock_MH",
        "template_type": "RimeWidgetBlueprint",
        "group": "scorebug_ebx",
        "rule": "vanilla MaddenHero child widget counterpart (FOX afternoon uses the MH theme)",
    },
    "mnf.scorebug.scorehud_quarterandclock_mn_espn": {
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/ScoreHud_QuarterAndClock_MN",
        "template_type": "RimeWidgetBlueprint",
        "group": "scorebug_ebx",
        "rule": "vanilla MondayNight child widget counterpart (same network/theme/role)",
    },
    "cbs.omission.bottomlineticker_cbs": {
        "template": "content/ui/BottomlineTicker/BottomlineTicker",
        "template_type": "RimeWidgetBlueprint",
        "group": "ticker_ebx",
        "rule": "vanilla standard BottomlineTicker widget counterpart (CBS afternoon)",
    },
    "cbs.omission.bottomlineticker_alert_cbs": {
        "template": "content/ui/BottomlineTicker/Widgets/BottomlineTicker_Alert",
        "template_type": "RimeWidgetBlueprint",
        "group": "ticker_ebx",
        "rule": "vanilla BottomlineTicker Alert widget counterpart",
    },
    "cbs.omission.bottomlineticker_teamwidget_cbs": {
        "template": "content/ui/BottomlineTicker/Widgets/BottomlineTicker_TeamWidget",
        "template_type": "RimeWidgetBlueprint",
        "group": "ticker_ebx",
        "rule": "vanilla BottomlineTicker TeamWidget counterpart",
    },
    "cbs.omission.bottomlineticker_timewidget_cbs": {
        "template": "content/ui/BottomlineTicker/Widgets/BottomlineTicker_TimeWidget",
        "template_type": "RimeWidgetBlueprint",
        "group": "ticker_ebx",
        "rule": "vanilla BottomlineTicker TimeWidget counterpart",
    },
}

# The 5 isolated conflicting shared logo rows whose manifest payload is a 184-byte Texture RES
# descriptor, not pixel chunk bytes. The matching MNF source-graphic chunk/RES records exist in
# `r5/primetime_pregame/mnf_source_graphics/` (both Oodle `.casrecord` payloads); recorded here so
# the plan can name the precise gap and a future resolution can pair them without rediscovery.
ISOLATED_SHARED_LOGO_PAYLOADS: dict[str, dict[str, str]] = {
    "mnf.isolated_logo.logo_generic": {
        "mnf_res_casrecord": "r5/primetime_pregame/mnf_source_graphics/7c08179d8a0a115ef1637ad32f404512ae973e50.casrecord",
        "mnf_chunk_casrecord": "r5/primetime_pregame/mnf_source_graphics/3c2df0b97ca50c3640d669177c4a831565c3ab20.casrecord",
        "mnf_res_sha256": "46f41ff9249b61170cc652a6050a5d9db7e0b1abffbf580926fab17f9e4023a1",
        "mnf_chunk_sha256": "95cf8357474a24824ff3325c7f062a44f5fbd82970897f6c8b9433e7c6c1044e",
        "chunk_guid": "4ea6749a-badb-dca9-251d-7de73433a491",
    },
    "mnf.isolated_logo.logo_eas": {
        "mnf_res_casrecord": "r5/primetime_pregame/mnf_source_graphics/5b3574fd96f7ff8bdf15bf4830763795dd73dd2e.casrecord",
        "mnf_chunk_casrecord": "r5/primetime_pregame/mnf_source_graphics/6e6222819d30e1efc34b18acd309f249e489198b.casrecord",
        "mnf_res_sha256": "6c42df291180b7193e1d350d043aa1c758d7365c8b098d7eb1103a1607047c11",
        "mnf_chunk_sha256": "84be2993d7253f2724de47775448918c3aa75d2cd2bbafdb74b1fec2808368b4",
        "chunk_guid": "75692318-7297-132e-796d-9fbb03ffc8c5",
    },
    "mnf.isolated_logo.logo_eas_madden_black": {
        "mnf_res_casrecord": "r5/primetime_pregame/mnf_source_graphics/9de7778ae4b15b6da36254c7061311ef6fff4dba.casrecord",
        "mnf_chunk_casrecord": "r5/primetime_pregame/mnf_source_graphics/6e6222819d30e1efc34b18acd309f249e489198b.casrecord",
        "mnf_res_sha256": "f186cb5e33bac1e0e37ac618b63e2433f802de69612147979541bf921795d9d2",
        "mnf_chunk_sha256": "84be2993d7253f2724de47775448918c3aa75d2cd2bbafdb74b1fec2808368b4",
        "chunk_guid": "8eced891-56dc-99c5-26fe-c08873d37ef5",
    },
    "mnf.isolated_logo.logo_eas_madden_white": {
        "mnf_res_casrecord": "r5/primetime_pregame/mnf_source_graphics/1b8e9d5a5090dc41ee099f08f719f6f48b23487b.casrecord",
        "mnf_chunk_casrecord": "r5/primetime_pregame/mnf_source_graphics/3c2df0b97ca50c3640d669177c4a831565c3ab20.casrecord",
        "mnf_res_sha256": "c0bbba957b149b2596f9ca972b3af6f4a8e6e99519a5ec4eedea3173a22df2a7",
        "mnf_chunk_sha256": "95cf8357474a24824ff3325c7f062a44f5fbd82970897f6c8b9433e7c6c1044e",
        "chunk_guid": "02c365b3-e8cf-b248-15f4-72c50bbf8e8d",
    },
    "mnf.isolated_logo.logo_nfl": {
        "mnf_res_casrecord": "r5/primetime_pregame/mnf_source_graphics/8c0b268d341619e8d3f2f81b4277fdeb18207bbd.casrecord",
        "mnf_chunk_casrecord": "r5/primetime_pregame/mnf_source_graphics/85e41dc5bf5dcb9f7b55a971acd6cb6ce42f8858.casrecord",
        "mnf_res_sha256": "8830bf9aff1769dcdf9f6ac32d7b219ade47a70719e95a040f91c3c011b4e4e2",
        "mnf_chunk_sha256": "df98c78e18ede624b2421e7c529361610e53971e033e1e1a198388e2e283182f",
        "chunk_guid": "9f3d585b-7341-05dd-02a9-65d596d9c8f5",
    },
}

# M-5590: decoded texture chunks for the 27 vanilla `.casrecord` texture_clone rows and
# the 5 isolated shared-logo rows, decoded once with the game's own `oo2core_9_win64.dll`
# (`OodleLZ_Decompress`, 14-argument ABI, no decryption) into the git-ignored asset root
# beside each `.casrecord`. Each entry pins the decoded fixture's SHA-256 and is paired
# with the source `.casrecord` SHA-256 in the manifest; stage verifies both and wraps the
# bytes in a format-preserving DX10 DDS (the source record + descriptor are unchanged).
DECODED_TEXTURE_PAYLOADS: dict[str, dict[str, str]] = {
    "mnf.branding.icon_logos_mondaynightlogo": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/230317c051470295c489daa0207754b442fd894d.bin",
        "decoded_payload_sha256": "083eae7adc6a0c88e1e7847cc7cc504cff8cf70b91a775f7ebc41a5ad525cf5c",
    },
    "mnf.branding.mnp_logo_secondary1": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/66c482a49c324b7925e629b7fccf8525f6cd6490.bin",
        "decoded_payload_sha256": "16b3eec8ee72aa5f02d784cd147d9d254454dd876044d84b036b3e5c70e8132f",
    },
    "mnf.branding.scorehud_mn_mnp_140": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/5aacd2e8049aa519090462f3affbd0329bf9aa8f.bin",
        "decoded_payload_sha256": "d12a99027a9eafdc7361839d480190500e6832439f3ddaeb669b331786ba9afd",
    },
    "mnf.branding.scorehud_mn_mnp_glow_140": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/65ab629013fcc748ed18469840e847ca8800a1ca.bin",
        "decoded_payload_sha256": "21b2803a446283a90f2c7475d1a3ae06b659450b2928e6c49dd8730a39968115",
    },
    "mnf.branding.logo_mn_short": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/4a184c1dc6f31062e9caea98c9c0ed33d7a2c1e5.bin",
        "decoded_payload_sha256": "35049f1e63a6dd44e5504c75301ad9b34757ac6fcbed07fc8e50b18d2ebeb021",
    },
    "mnf.branding.mnp_logo_secondary": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/eb6a2dbf8937e2f593489aedee4f3ffbf21bf63d.bin",
        "decoded_payload_sha256": "1e164463824d3f0e36dbe0882af842ac3b9fbbe54e31ed1ba25aa3cc40750809",
    },
    "mnf.branding.logo_mn_long": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/58139c8969b6ce8273742429e302574ef49eeee2.bin",
        "decoded_payload_sha256": "6e9d3dbc04396a96331ada6f439e1989b5ddb82646d138903ff1486187846f4e",
    },
    "mnf.branding.logo_mn_stacked": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/5a2e817b9a681e384cb640c656e4d3a646b11203.bin",
        "decoded_payload_sha256": "7528a061d4a4c9652df9a15714e3d74ef5b547127d30b30c30c4d4b5a2c1ef1b",
    },
    "mnf.branding.logo_mn_short_black": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/7c6f40b9f465dd702840abe4ab3837d3ef53ed01.bin",
        "decoded_payload_sha256": "3dcffa10a8e37163f1fea14f0a6c068ccde895d5a7c157ae1ba69838aad328cf",
    },
    "mnf.branding.gss_mnp_logo": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/0da422b817e96fcf74005cf8f8a28a9d0a9787eb.bin",
        "decoded_payload_sha256": "a53b59009c4119dbe716121dfc99dcba6bcbfe6b20a33d6e366c7fbbf16474fe",
    },
    "mnf.branding.mnp": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/a07cf97c64088c2b2b0c50957242925d8af2b666.bin",
        "decoded_payload_sha256": "894c0c14fda065af5c6051585c63e3be3258681c8640418dfb4633ac3b2f6436",
    },
    "mnf.branding.logo_mn_short_white": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/c2470230c8d1269ddf14a2869887a6bd55a0b489.bin",
        "decoded_payload_sha256": "71637b622a4c2a99e7435b384df0ab044e75190d8745b70f6c6b0b008adf091d",
    },
    "snf.branding.icon_logos_sundaynightlogo": {
        "decoded_payload_rel": "r5/primetime_pregame/snf_source_graphics/decoded/9bd9d82297127c4816ec9bf4fc9bb5aa8325f05a.bin",
        "decoded_payload_sha256": "2cda217b67e130e56286f4bf5cf7e119a0ab5883dc2b30ddaeb8b207dd0f37b6",
    },
    "snf.branding.snplogo_sn": {
        "decoded_payload_rel": "r5/primetime_pregame/snf_source_graphics/decoded/8fce03d2cbf1d561ef0584c9d8bf59511933aa70.bin",
        "decoded_payload_sha256": "f5bd23f8bd7d96e8f14b14265baf8a96d051b0eb66b2abff83b245a0e03e9e15",
    },
    "snf.branding.snp_logo_secondary1": {
        "decoded_payload_rel": "r5/primetime_pregame/snf_source_graphics/decoded/23de659586da1ca00970be9b85cc93c289ab7651.bin",
        "decoded_payload_sha256": "0b8279726e88f2cb5b589408e01d168f06ca80ba24433b52f5d1dcda619fc56b",
    },
    "snf.branding.logo_sn_short": {
        "decoded_payload_rel": "r5/primetime_pregame/snf_source_graphics/decoded/17f3472532f48da4f01bcca315fe90b349569f23.bin",
        "decoded_payload_sha256": "1e618882034a9d9c6aa9d6a932bbf8eec41616e778e971e2d158a320c323bc0a",
    },
    "snf.branding.snp_logo_secondary": {
        "decoded_payload_rel": "r5/primetime_pregame/snf_source_graphics/decoded/8fce03d2cbf1d561ef0584c9d8bf59511933aa70.bin",
        "decoded_payload_sha256": "f5bd23f8bd7d96e8f14b14265baf8a96d051b0eb66b2abff83b245a0e03e9e15",
    },
    "snf.branding.logo_sn_short_outline": {
        "decoded_payload_rel": "r5/primetime_pregame/snf_source_graphics/decoded/d9adf8661a1fef15bd054a39173e8d2c05e0c26a.bin",
        "decoded_payload_sha256": "cc559ab8941805c3ed838db1fa6b0d8f86abbea782c0f16245d9b917fd6b495f",
    },
    "snf.branding.snp_logo": {
        "decoded_payload_rel": "r5/primetime_pregame/snf_source_graphics/decoded/13b42c72607fe371119ac77f7895910e8630de50.bin",
        "decoded_payload_sha256": "8ef76ba6838d02561b77a8bf69b9ae55e776a375f999bd63cef89222cd47f252",
    },
    "tnf.branding.icon_logos_thursdaynightlogo": {
        "decoded_payload_rel": "r5/primetime_pregame/tnf_source_graphics/decoded/9739a0cb1b8a71acac23ea3cb8799657df3a5d95.bin",
        "decoded_payload_sha256": "427f40e4b9b43fef1a68064dd4ede107a0b131bfc382d5592e48cef6be3b089b",
    },
    "tnf.branding.tnp_logo_secondaryb1": {
        "decoded_payload_rel": "r5/primetime_pregame/tnf_source_graphics/decoded/8dbe86298822cd979ad95f6e0d1628014adeead7.bin",
        "decoded_payload_sha256": "14a2054c58fafb77a19634416c8bc287a05ad263e01d732a310390052b178f71",
    },
    "tnf.branding.scorehud_shield_tn": {
        "decoded_payload_rel": "r5/primetime_pregame/tnf_source_graphics/decoded/5ce0ddaa1c7c1acd6ba5cb2c53fd76638b597115.bin",
        "decoded_payload_sha256": "61e7a7b0dd19afff4b4ff3bf750d10cde37c8de42b74f1f47a4679bde8aafb0e",
    },
    "tnf.branding.tnp_logo_secondary1": {
        "decoded_payload_rel": "r5/primetime_pregame/tnf_source_graphics/decoded/9093210740c00f28aae4b97d47ca9ac1baa20058.bin",
        "decoded_payload_sha256": "07bbeff6d48589c253a69f23f72c7bd5a8b44244fc307b454d18ef1dd013482f",
    },
    "tnf.branding.logo_tn_short": {
        "decoded_payload_rel": "r5/primetime_pregame/tnf_source_graphics/decoded/e61f0571d720963eb46f049eabb2a849effa60b1.bin",
        "decoded_payload_sha256": "d058743ed68331ee09def0fcad2a8dbb808efaada8bf7d04a70fce7175cfc778",
    },
    "tnf.branding.tnp_logo_short": {
        "decoded_payload_rel": "r5/primetime_pregame/tnf_source_graphics/decoded/ba37110412c731ae10cdb2f57526237fc8f8dfec.bin",
        "decoded_payload_sha256": "427ab0152b596db0ae3448c4b8d174c44b48cf825c1893351399d3e4ed8568e2",
    },
    "tnf.branding.tnp_logo": {
        "decoded_payload_rel": "r5/primetime_pregame/tnf_source_graphics/decoded/cd8822751e3a05782819cb251ebd3cbd11c8d1be.bin",
        "decoded_payload_sha256": "ea36e162aaccc820a638d1f38b69c9f7b37d4c414bf65acf924178bfc10a6425",
    },
    "tnf.branding.tnp_logo_shield": {
        "decoded_payload_rel": "r5/primetime_pregame/tnf_source_graphics/decoded/13f11d15a7d0a919f0c76b6b48342da4c80a53c1.bin",
        "decoded_payload_sha256": "e755e3b4a03e3c7fd3bc47a2fd247efbf307890dde7ada8488f577ef494ff9bb",
    },
    "mnf.isolated_logo.logo_generic": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/3c2df0b97ca50c3640d669177c4a831565c3ab20.bin",
        "decoded_payload_sha256": "7db9e26014e007714f1718c5d9875bf49e01244a5e2f08e36f4a14a339a43b54",
    },
    "mnf.isolated_logo.logo_eas": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/6e6222819d30e1efc34b18acd309f249e489198b.bin",
        "decoded_payload_sha256": "0f9fd1f4071a55edf1feffd36f62578d4baf2c0f818fb5284bbc7ca1a73365b7",
    },
    "mnf.isolated_logo.logo_eas_madden_black": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/6e6222819d30e1efc34b18acd309f249e489198b.bin",
        "decoded_payload_sha256": "0f9fd1f4071a55edf1feffd36f62578d4baf2c0f818fb5284bbc7ca1a73365b7",
    },
    "mnf.isolated_logo.logo_eas_madden_white": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/3c2df0b97ca50c3640d669177c4a831565c3ab20.bin",
        "decoded_payload_sha256": "7db9e26014e007714f1718c5d9875bf49e01244a5e2f08e36f4a14a339a43b54",
    },
    "mnf.isolated_logo.logo_nfl": {
        "decoded_payload_rel": "r5/primetime_pregame/mnf_source_graphics/decoded/85e41dc5bf5dcb9f7b55a971acd6cb6ce42f8858.bin",
        "decoded_payload_sha256": "61958c6cd4d2409fcb00d675f23dcaaeb13411a28cf33ac3e423740352545a57",
    },
}


@dataclass
class AssetSpec:
    """Declarative specification for one asset entering Mu_Presentation.fbmod."""

    key: str
    network: str
    asset_class: str
    kind: str
    source_vanilla: str
    dest_asset: str
    bundles: list[str]
    payload_rel: str
    payload_sha256: str
    swap_override: str | None = None
    res_name: str | None = None
    font_family: str | None = None
    identity_mode: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    source_origin: str = "vanilla"
    source_recovered: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "network": self.network,
            "asset_class": self.asset_class,
            "kind": self.kind,
            "source_origin": self.source_origin,
            "source_vanilla": self.source_vanilla,
            "dest_asset": self.dest_asset,
            "bundles": list(self.bundles),
            "payload_rel": self.payload_rel,
            "payload_sha256": self.payload_sha256,
            "swap_override": self.swap_override,
        }
        if self.source_recovered is not None:
            out["source_recovered"] = self.source_recovered
        if self.res_name is not None:
            out["res_name"] = self.res_name
        if self.font_family is not None:
            out["font_family"] = self.font_family
        if self.identity_mode is not None:
            out["identity_mode"] = self.identity_mode
        if self.metadata:
            out["metadata"] = dict(self.metadata)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AssetSpec:
        if not isinstance(data, dict):
            raise ValueError(f"AssetSpec entry must be a JSON object, got {type(data).__name__}")
        bundles_raw = data.get("bundles")
        bundles = list(bundles_raw) if isinstance(bundles_raw, list) else bundles_raw
        metadata_raw = data.get("metadata")
        metadata = dict(metadata_raw) if isinstance(metadata_raw, dict) else {}
        return cls(
            key=data.get("key", ""),
            network=data.get("network", ""),
            asset_class=data.get("asset_class", ""),
            kind=data.get("kind", ""),
            source_vanilla=data.get("source_vanilla", ""),
            dest_asset=data.get("dest_asset", ""),
            bundles=bundles,
            payload_rel=data.get("payload_rel", ""),
            payload_sha256=data.get("payload_sha256", ""),
            swap_override=data.get("swap_override"),
            res_name=data.get("res_name"),
            font_family=data.get("font_family"),
            identity_mode=data.get("identity_mode"),
            metadata=metadata,
            source_origin=data.get("source_origin", "vanilla"),
            source_recovered=data.get("source_recovered"),
        )


def is_allowed_bundle(bundle: str) -> bool:
    """Return True if bundle is maddengame, rimefontconfig_english, or a valid BRT bundle."""
    if not isinstance(bundle, str):
        return False
    norm = bundle.strip().lower()
    if not norm or any(ch.isspace() for ch in norm):
        return False
    if norm in ALLOWED_EXACT_BUNDLES:
        return True
    if norm.startswith("win32/"):
        for suffix in ALLOWED_BRT_SUFFIXES:
            if norm.endswith(suffix):
                stem = norm[len("win32/") : -len(suffix)]
                if stem and not stem.endswith("/"):
                    return True
    return False


def is_intentional_shared(asset_path: str) -> bool:
    """Return True if asset_path is an intentional shared presentation target."""
    if not isinstance(asset_path, str):
        return False
    norm = asset_path.strip().lower()
    return norm.startswith(INTENTIONAL_SHARED_PREFIX) or norm in INTENTIONAL_SHARED_ASSETS


def is_owned_write_path(asset_path: str) -> bool:
    """True for a path under ``mu/presentation/`` or ``mu/research/`` (the prefix rule)."""
    if not isinstance(asset_path, str):
        return False
    norm = asset_path.strip().lower()
    parts = norm.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    return any(norm.startswith(prefix) for prefix in OWNED_WRITE_PREFIXES)


def is_declared_original_identity(asset_path: str) -> bool:
    """True for one of D35's 17 enumerated original-identity overwrite paths."""
    if not isinstance(asset_path, str):
        return False
    return asset_path.strip().lower() in ORIGINAL_IDENTITY_OVERWRITES_SET


# In-place media specs (U3): flow_res/movie_chunk and raw media ebx_edit rows are imported
# over existing original EA records by import-res/import-cas. Their exact paths join the
# enumerated --allow-original-file set (never a wildcard or prefix).
IN_PLACE_MEDIA_KINDS: frozenset[str] = frozenset({"flow_res", "movie_chunk"})
HANDLED_IN_PLACE_EBX_EDITS: frozenset[str] = frozenset(
    {
        "ui/screen/ingame/scorehud/scorehudwrapper",
        "global/rime/rimefontconfig",
        "presentation/banners/rimebannerwidgetchooser",
    }
)
# Build 1B (board M-6134/M-6135, 2026-12-18): JR's complete-mod requirement approves
# in-place EA owner-path overwrite for the 25 retained primetime movie/flow media owner
# paths. The set is the exact 24 movie EBX owner paths (each also owns one movie chunk)
# plus the merged `prg_sizzle_flow_p` PresentationFlow RES; it stays an enumerated
# allow-list beside ORIGINAL_IDENTITY_OVERWRITES_SET, never a prefix or wildcard.
IN_PLACE_MEDIA_OWNER_PATHS: tuple[str, ...] = (
    "content/broadcastgraphics/videobg/high/id_player_mn_bg_high",
    "content/broadcastgraphics/videobg/high/l3_pregame_matchup_sn_bg_high",
    "content/broadcastgraphics/videobg/high/l3_pregame_matchup_tn_bg_high",
    "content/fmv/ig/high/bumper_halftimereport_mn_night01_intro_high",
    "content/fmv/ig/high/bumper_halftimereport_mn_night02_loop_high",
    "content/fmv/ig/high/bumper_halftimereport_mn_night03_outro_high",
    "content/fmv/ig/high/bumper_halftimereport_sn_night01_intro_high",
    "content/fmv/ig/high/bumper_halftimereport_sn_night02_loop_high",
    "content/fmv/ig/high/bumper_halftimereport_sn_night03_outro_high",
    "content/fmv/ig/high/bumper_halftimereport_tn_night01_intro_high",
    "content/fmv/ig/high/bumper_halftimereport_tn_night02_loop_high",
    "content/fmv/ig/high/bumper_halftimereport_tn_night03_outro_high",
    "content/fmv/ig/high/bumper_nfl_mn_high",
    "content/fmv/ig/high/bumper_nfl_sn_high",
    "content/fmv/ig/high/bumper_nfl_tn_high",
    "content/fmv/ig/high/logoid_mn_high",
    "content/fmv/ig/high/logoid_sn_high",
    "content/fmv/ig/high/logoid_tn_high",
    "content/fmv/ig/high/wipereplay_mn_in_high",
    "content/fmv/ig/high/wipereplay_mn_out_high",
    "content/fmv/ig/high/wipereplay_sn_in_high",
    "content/fmv/ig/high/wipereplay_sn_out_high",
    "content/fmv/ig/high/wipereplay_tn_in_high",
    "content/fmv/ig/high/wipereplay_tn_out_high",
    "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p",
)
APPROVED_IN_PLACE_MEDIA_PATHS: frozenset[str] = frozenset(IN_PLACE_MEDIA_OWNER_PATHS)

# JR's second exact-EA-path approval (M-6194, 2026-12-18 ~17:30 UTC; audit-cp M-6187 N1 /
# report §4.2a): the 12 exact EA paths approved for overwrite in the owned mod, added to the
# D35 exact-path allow-list and qa.csv **as used** (no wildcard, no prefix). U1R uses the
# first three (the Build 1 wrapper/font-config edits plus the banner chooser); the remaining
# paths are U2/U3/ticker work and are not emitted by this build.
M6194_APPROVED_EXACT_PATHS: tuple[str, ...] = (
    "UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
    "global/rime/rimefontconfig",
    "Presentation/Banners/RimeBannerWidgetChooser",
    "content/ui/BottomlineTicker/BottomlineTickerWrapper",
    "content/FMV/high_movies_brt",
    "content/broadcastgraphics/mograph/L3_PreGame_Matchup_MH/L3_PreGame_MatchUp_MH_Widget",
    "content/broadcastgraphics/mograph/WipeReplay_In/WipeReplay_In_MH_Widget",
    "content/broadcastgraphics/mograph/WipeReplay_Out/WipeReplay_Out_MH_Widget",
    "content/broadcastgraphics/mograph/Bumper_HalftimeReport/Bumper_HalftimeReport_Widget",
    "content/broadcastgraphics/mograph/LogoID/LogoID_MH_Widget",
    "muse/broadcastpresentation/assets/packages/quarter/halftime_p",
    "muse/broadcastpresentation/assets/packages/quarter/halftimeshow_p",
)
M6194_APPROVED_EXACT_PATHS_SET: frozenset[str] = frozenset(
    path.strip().lower() for path in M6194_APPROVED_EXACT_PATHS
)
# The exact M-6194 paths actually used by Build 1 / U1R. BottomlineTickerWrapper is only
# approved "if ticker is routed"; U1R records an explicit gap because no consumer is proven.
U1R_EXACT_PATH_OVERWRITES: tuple[str, ...] = (
    "UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
    "global/rime/rimefontconfig",
    "Presentation/Banners/RimeBannerWidgetChooser",
)
U1R_EXACT_PATH_OVERWRITES_SET: frozenset[str] = frozenset(
    path.strip().lower() for path in U1R_EXACT_PATH_OVERWRITES
)

# U1R routing contract (plan row U1R, report §4/N2/N3, M-6194). The single wrapper step
# publishes this owned channel with the resolved network value: 0=stock/unknown, 1=CBS,
# 2=FOX, 3=TNF, 4=SNF, 5=MNF. Holiday nights report ScoreHud_Standard, so the v0.25 night
# channel (raw values 93/185/277) is checked before the away-conference ID.
NETWORK_CHANNEL_ASSET = "mu/presentation/shared/network-channel"
NETWORK_CHANNEL_VALUES: dict[str, int] = {
    "stock": 0,
    "cbs": 1,
    "fox": 2,
    "tnf": 3,
    "snf": 4,
    "mnf": 5,
}
NIGHT_CHANNEL_RAW_VALUES: dict[str, int] = {"tnf": 93, "snf": 185, "mnf": 277}
U1R_AFC_TEAM_IDS: tuple[int, ...] = (
    2, 3, 4, 5, 8, 9, 10, 12, 17, 18, 22, 23, 25, 29, 30, 32,
)
U1R_SCOREBUG_CLONES: dict[str, str] = {
    "cbs": "mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh",
    "fox": "mu/presentation/fox/scorehud/scorehud_mh_fox",
    "tnf": "mu/presentation/tnf/scorebug/scorehud_tn",
    "snf": "mu/presentation/snf/scorebug/scorehud_sn",
    "mnf": "mu/presentation/mnf/scorebug/scorehud_mn",
}
U1R_WATERMARK_CLONES: dict[str, str] = {
    "cbs": "mu/presentation/cbs/watermark/networkbugwatermarkbannerwidget_cbs",
    "fox": "mu/presentation/fox/watermark/networkbugwatermarkbannerwidget_fox",
}
U1R_VANILLA_FALLBACK: dict[str, str] = {
    "scorebug": "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh",
    "watermark": "presentation/banners/screens/maddenhero/networkbugwatermarkbannerwidget_mh",
}
U1R_BANNER_CHOOSER = "Presentation/Banners/RimeBannerWidgetChooser"
U1R_CBS_BANNER_CLONES: tuple[str, ...] = (
    "mu/presentation/cbs/banners/genericnflnameplatewidget_mh",
    "mu/presentation/cbs/banners/mvpbannerwidget_mh",
    "mu/presentation/cbs/banners/playerbannerwidget_mh",
    "mu/presentation/cbs/banners/playerrecordbrokenbannerwidget_mh",
)
U1R_CBS_BANNER_CASES: dict[str, str] = {
    "GenericNFLNameplate": "Nameplate",
    "MVP": "Mvp",
    "PlayerCoachBanner": "Player",
    "Player Record Broken": "Record",
}
U1R_CBS_BANNER_OFFSETS: dict[str, tuple[int, int]] = {
    "mu/presentation/cbs/banners/genericnflnameplatewidget_mh": (220, -220),
    "mu/presentation/cbs/banners/mvpbannerwidget_mh": (220, -220),
    "mu/presentation/cbs/banners/playerbannerwidget_mh": (220, -220),
    "mu/presentation/cbs/banners/playerrecordbrokenbannerwidget_mh": (-225, 225),
}
U1R_COMPACT_CLONES: dict[str, str] = {
    "snf_gamescoresmallbannerwidget_sn": "mu/presentation/snf/banners/gamescoresmallbannerwidget_sn",
    "snf_playerbannerwidget_sn": "mu/presentation/snf/banners/playerbannerwidget_sn",
    "tnf_gamescoresmallbannerwidget_tn": "mu/presentation/tnf/banners/gamescoresmallbannerwidget_tn",
}
U1R_CONSUMER_CLONES: dict[str, str] = {
    "snf_consumer_scorehud_gameinfo_sn": "mu/presentation/snf/consumers/scorehud_gameinfo_sn",
    "snf_consumer_endofquarterbanner_sn": "mu/presentation/snf/consumers/endofquarterbanner_sn",
    "mnf_consumer_scorehud_mn_mnp": "mu/presentation/mnf/consumers/scorehud_mn_mnp",
    "mnf_consumer_scorehud_mn_mnp_glow": "mu/presentation/mnf/consumers/scorehud_mn_mnp_glow",
}
# Explicit U1R routing gaps: no silent pass. These are recorded in the receipt and
# acceptance brief; each entry names the clone/target and why no live consumer is wired.
U1R_ROUTING_GAPS: tuple[dict[str, str], ...] = (
    {
        "id": "cbs_playclock_consumer_not_found",
        "spec_key": "cbs.hud_selective.cloned.scorehud_playclock_mh_cbs",
        "asset": "mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_playclock_mh_cbs",
        "category": "find_first_no_consumer",
        "reason": "find-first on 3495249: the stock CBS/MaddenHero scorebug root has no pointer to ScoreHud_PlayClock_MH; drop the zero-pointer rewire instead of --allow-none",
    },
    {
        "id": "cbs_timeout_widget_consumer_not_found",
        "spec_key": "cbs.hud_selective.cloned.scorehud_timeout_widget_mh_cbs",
        "asset": "mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_timeout_widget_mh_cbs",
        "category": "find_first_no_consumer",
        "reason": "find-first on 3495249: the stock scorebug root has no pointer to ScoreHud_Timeout_Widget_MH; drop the zero-pointer rewire instead of --allow-none",
    },
    {
        "id": "tnf_quarterandclock_clone_not_connected",
        "spec_key": "tnf.scorebug.scorehud_quarterandclock_tn_primevideo",
        "asset": "mu/presentation/tnf/scorebug/scorehud_quarterandclock_tn_primevideo",
        "category": "find_first_no_consumer",
        "reason": "find-first on 3495249 found no consumer pointer to ScoreHud_QuarterAndClock_MH in the TNF root; owned replacement is not auto-rewired (D52), left as an explicit gap",
    },
    {
        "id": "snf_quarterandclock_clone_not_connected",
        "spec_key": "snf.scorebug.scorehud_quarterandclock_sn_nbc",
        "asset": "mu/presentation/snf/scorebug/scorehud_quarterandclock_sn_nbc",
        "category": "find_first_no_consumer",
        "reason": "find-first on 3495249 found no consumer pointer to ScoreHud_QuarterAndClock_MH in the SNF root; owned replacement is not auto-rewired (D52), left as an explicit gap",
    },
    {
        "id": "ticker_wrapper_consumer_unproven",
        "spec_key": "cbs.omission.bottomlineticker_cbs",
        "asset": "content/ui/BottomlineTicker/BottomlineTickerWrapper",
        "category": "unproven_consumer",
        "reason": "content/ui/BottomlineTicker/BottomlineTickerWrapper is only the likely ticker consumer and is not proven on 3495249; U1R does not route the ticker or add its M-6194 exact path to the allow-list",
    },
    {
        "id": "snf_endofquarterbanner_parent_not_repointed",
        "spec_key": "snf.consumer.endofquarterbanner_sn",
        "asset": "mu/presentation/snf/consumers/endofquarterbanner_sn",
        "category": "unapproved_stock_consumer",
        "reason": "the cloned consumer is rewired to the owned snplogo texture; the chooser still names the stock EndOfQuarterBanner_SN through a FootballMetaReferenceAsset and its stock path is not on the M-6194 allow-list",
    },
    {
        "id": "holiday_night_channel_senders_not_in_merged_sizzle_flow",
        "spec_key": "shared.prg_sizzle_flow_p",
        "asset": "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p",
        "category": "channel_sender_gap",
        "reason": "the v0.25 channel senders live in prg_custom_intros_p (retained research sender, not an approved overwrite path); the merged prg_sizzle_flow_p carry no 93/185/277 sender branches, so holiday nights resolve through away conference until JR approves that path or the flow carries senders",
    },
    {
        "id": "cbs_watermark_scorehudwrapper_unrouted",
        "spec_key": "cbs.watermark.widget",
        "asset": "mu/presentation/cbs/watermark/networkbugwatermarkbannerwidget_cbs",
        "category": "unproven_consumer",
        "reason": "ScoreHudWrapper holds NetworkBugWatermarkBannerWidget_MH as a static RimeWidgetReferenceElementData in Object.Layers[0].Elements[2] with zero watermark PropertyConnections; no live property binding was proven on 3495249, so U1R records the watermark clone as an explicit gap instead of adding a dead watermarkSelect node",
    },
    {
        "id": "fox_watermark_scorehudwrapper_unrouted",
        "spec_key": "fox.watermark.widget",
        "asset": "mu/presentation/fox/watermark/networkbugwatermarkbannerwidget_fox",
        "category": "unproven_consumer",
        "reason": "ScoreHudWrapper holds NetworkBugWatermarkBannerWidget_MH as a static RimeWidgetReferenceElementData in Object.Layers[0].Elements[2] with zero watermark PropertyConnections; no live property binding was proven on 3495249, so U1R records the watermark clone as an explicit gap instead of adding a dead watermarkSelect node",
    },
    {
        "id": "snf_compact_gamescoresmallbanner_chooser_unrouted",
        "spec_key": "snf.compact.gamescoresmallbannerwidget_sn",
        "asset": "mu/presentation/snf/banners/gamescoresmallbannerwidget_sn",
        "category": "unproven_consumer",
        "reason": "the native RimeBannerWidgetChooser names GameScoreSmallBannerWidget_SN through a FootballMetaReferenceAsset interface box feeding the SundayNight theme select (Objects[18]); no proven chooser output binding or boxed-meta replacement exists on 3495249, so the clone is an explicit gap instead of a dead compactSelect node",
    },
    {
        "id": "snf_compact_playerbanner_chooser_unrouted",
        "spec_key": "snf.compact.playerbannerwidget_sn",
        "asset": "mu/presentation/snf/banners/playerbannerwidget_sn",
        "category": "unproven_consumer",
        "reason": "the native RimeBannerWidgetChooser names PlayerBannerWidget_SN through a FootballMetaReferenceAsset interface box feeding the SundayNight theme select (Objects[18]); no proven chooser output binding or boxed-meta replacement exists on 3495249, so the clone is an explicit gap instead of a dead compactSelect node",
    },
    {
        "id": "tnf_compact_gamescoresmallbanner_chooser_unrouted",
        "spec_key": "tnf.compact.gamescoresmallbannerwidget_tn",
        "asset": "mu/presentation/tnf/banners/gamescoresmallbannerwidget_tn",
        "category": "unproven_consumer",
        "reason": "the native RimeBannerWidgetChooser names GameScoreSmallBannerWidget_TN through a FootballMetaReferenceAsset interface box feeding the ThursdayNight theme select (Objects[19]); no proven chooser output binding or boxed-meta replacement exists on 3495249, so the clone is an explicit gap instead of a dead compactSelect node",
    },
    {
        "id": "cbs_fox_corners_and_remaining_branding",
        "spec_key": "*",
        "asset": "corners_and_remaining_branding",
        "category": "find_first_no_consumer",
        "reason": "find-first on 3495249 found no consumer pointer for the corner textures or remaining branding textures; every such clone without a named consumer is listed individually in the generated gap rows below",
    },
)
_CBS_BANNER_CLONE_BY_KEY: dict[str, str] = {
    "cbs.omission.genericnflnameplatewidget_mh": "mu/presentation/cbs/banners/genericnflnameplatewidget_mh",
    "cbs.omission.mvpbannerwidget_mh": "mu/presentation/cbs/banners/mvpbannerwidget_mh",
    "cbs.omission.playerbannerwidget_mh": "mu/presentation/cbs/banners/playerbannerwidget_mh",
    "cbs.omission.playerrecordbrokenbannerwidget_mh": "mu/presentation/cbs/banners/playerrecordbrokenbannerwidget_mh",
}

# F2 (audit-cp M-6160): provenance of the Build 1B recovered media payloads. Each network's
# 16 movie `.casrecord` payloads match the SHA-1 declared in Icicle22's v2.3 mod header
# (`g0/mod_inventory.json`, captured on game build 3468304); `merged_primetime_candidate.bin`
# is Mu's merged pregame flow built from the same three mods' pregame flows.
RECOVERED_MEDIA_SOURCE_MODS: dict[str, dict[str, Any]] = {
    "mnf": {
        "title": "M27  ESPN MNF Presentation Mod",
        "version": "2.3",
        "author": "Icicle22",
        "game_build": 3468304,
    },
    "snf": {
        "title": "M27 NBC Sunday Night Football Presentation Mod",
        "version": "2.3",
        "author": "Icicle22",
        "game_build": 3468304,
    },
    "tnf": {
        "title": "M27 Prime TNF Presentation Mod",
        "version": "2.3",
        "author": "Icicle22",
        "game_build": 3468304,
    },
}

# Explicit out-of-scope media residuals (Build 1B): the retained primetime research
# payloads under r5/primetime_pregame cover only the 25 owner-path `_high` movie EBX/
# chunk/flow specs above. These rows document what is deliberately not in this build
# instead of implying silent coverage.
OUT_OF_SCOPE_MEDIA_GAPS: tuple[dict[str, str], ...] = (
    {
        "id": "low_quality_movie_lookup",
        "category": "movie_lookup",
        "reason": (
            "low-quality movie lookup paths are not in the default manifest; only the "
            "retained r5/primetime_pregame `_high` movie EBX/chunk payloads are staged"
        ),
    },
    {
        "id": "day_dusk_movie_variants",
        "category": "movie_variant",
        "reason": (
            "day/dusk movie variants are not in the default manifest; the retained "
            "primetime payloads cover only the high-quality night records listed here"
        ),
    },
    {
        "id": "postgame_flows",
        "category": "flow",
        "reason": (
            "postgame PresentationFlow overrides have no retained source payload in "
            "r5/primetime_pregame and remain an acceptance gap"
        ),
    },
    {
        "id": "tnf_halftime_flows",
        "category": "flow",
        "reason": (
            "TNF `halftime_p` / `halftimeshow_p` PresentationFlow overrides have no "
            "source-hash-named CAS record in the retained primetime recovery artifacts "
            "(separate halftime-routing track)"
        ),
    },
    {
        "id": "shared_generic_replay_wipe",
        "category": "movie",
        "reason": (
            "TNF `content/fmv/ig/high/wipereplay_generic_high` is intentionally not "
            "overwritten globally because other game contexts share it"
        ),
    },
    {
        "id": "afternoon_cbs_fox_media",
        "category": "movie",
        "reason": (
            "CBS/FOX afternoon Presentation media (14 high-quality movie/video-background "
            "identities per network, including day/dusk halftime clips, matchup/replay/player/"
            "team/touchdown media plus the existing-bundle alias registry and routing graphs) "
            "is not in Build 1B's 25 primetime owner paths; it is the separate complete-plan U2 unit"
        ),
    },
    {
        "id": "mnf_matchup_background",
        "category": "movie",
        "reason": (
            "the retained primetime sources have no MNF matchup background identity "
            "(`opening_media_scope.json` lists MNF matchup_background as empty)"
        ),
    },
)


def is_approved_in_place_media_path(asset_path: str) -> bool:
    """True only for an exact in-place media owner path approved by JR (Build 1B: 25)."""
    if not isinstance(asset_path, str):
        return False
    return asset_path.strip().lower() in APPROVED_IN_PLACE_MEDIA_PATHS


def original_identity_overwrites(specs: Sequence[AssetSpec]) -> list[dict[str, str]]:
    """The declared original-identity overwrites in ``specs``, one row per written path.

    D35's allow-list is taken from the manifest itself rather than hard-coded at the call
    site, so the set the harness is handed is exactly the set the manifest declares; each
    row carries the spec key, the file written and the original EA path it lands on. This
    keeps returning the 17 ``identity_mode == "original_identity"`` rows; the 25 in-place
    media owner paths are enumerated by :func:`in_place_media_overwrites` and both sets are
    recorded in ``qa.csv`` / unioned by :func:`allow_list_paths`.
    """
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for spec in specs:
        if not isinstance(spec, AssetSpec) or spec.identity_mode != "original_identity":
            continue
        paths = [spec.dest_asset]
        if spec.res_name:
            paths.append(spec.res_name)
        for path in paths:
            norm = path.strip().lower()
            if not norm or norm in seen:
                continue
            seen.add(norm)
            rows.append(
                {
                    "spec": spec.key,
                    "kind": spec.kind,
                    "file": path.strip(),
                    "original_path": path.strip(),
                }
            )
    return sorted(rows, key=lambda row: (row["spec"], row["file"]))


def is_in_place_media_spec(spec: AssetSpec) -> bool:
    """True for a manifest spec whose payload is imported in place by import-res/import-cas.

    The two handled in-place ``ebx_edit`` placeholders (ScoreHudWrapper and rimefontconfig)
    are edited by dedicated graph/register steps, not by the raw media import verbs.
    """
    if not isinstance(spec, AssetSpec) or spec.identity_mode != "in_place":
        return False
    if spec.kind in IN_PLACE_MEDIA_KINDS:
        return True
    if spec.kind == "ebx_edit":
        return spec.dest_asset.strip().lower() not in HANDLED_IN_PLACE_EBX_EDITS
    return False


def _in_place_media_owner_path(spec: AssetSpec) -> str:
    dest = spec.dest_asset.strip()
    if spec.kind == "movie_chunk":
        marker = dest.lower().find("#chunk:")
        if marker >= 0:
            return dest[:marker]
    return dest


def in_place_media_destinations(specs: Sequence[AssetSpec]) -> list[str]:
    """Exact original EA asset paths written in place by the new import-res/import-cas verbs.

    Derived from the manifest's in-place media specs (flow RES, movie EBX and movie chunk
    owners; a ``movie_chunk`` destination contributes its owner path before ``#chunk:``).
    Sorted, de-duplicated exact names only — no wildcard and no prefix rule.
    """
    by_norm: dict[str, str] = {}
    for spec in specs:
        if not is_in_place_media_spec(spec):
            continue
        path = _in_place_media_owner_path(spec)
        if not path or not is_approved_in_place_media_path(path):
            continue
        by_norm.setdefault(path.lower(), path)
    return sorted(by_norm.values(), key=str.lower)


def in_place_media_overwrites(specs: Sequence[AssetSpec]) -> list[dict[str, str]]:
    """One row per distinct in-place media destination path, for the receipt/allow-list audit.

    Rows carry the same shape as :func:`original_identity_overwrites` (spec, kind, file,
    original_path), but describe the 25 in-place media owner paths rather than the 17 D35
    clones; ``build.run_build`` records both sets in ``qa.csv`` (42 rows).
    """
    rows: dict[str, dict[str, str]] = {}
    for spec in specs:
        if not is_in_place_media_spec(spec):
            continue
        path = _in_place_media_owner_path(spec)
        if not path or not is_approved_in_place_media_path(path):
            continue
        norm = path.lower()
        if norm in rows:
            # A custom manifest may list a movie's chunk spec before its EBX spec; keep
            # the owner's canonical `ebx_edit` row so qa.csv still requires both halves.
            if rows[norm]["kind"] == "ebx_edit" or spec.kind != "ebx_edit":
                continue
        rows[norm] = {
            "spec": spec.key,
            "kind": spec.kind,
            "file": path,
            "original_path": path,
        }
    return sorted(rows.values(), key=lambda row: (row["file"].lower(), row["spec"]))


def in_place_media_export_requirements(specs: Sequence[AssetSpec]) -> dict[str, list[str]]:
    """Exact resource names/GUIDs an exported mod must contain for in-place media specs.

    Audit-cp M-6160 F6: ``verify_exported_fbmod`` checks the exported ``.fbmod`` against
    these exact names so an export missing a movie EBX, the flow RES or a movie chunk GUID
    is refused instead of reported as complete. Lists are sorted, lower-cased exact names
    (no wildcard/prefix):
    - ``ebx``: movie EBX owner paths (``kind == ebx_edit``);
    - ``res``: flow RES destination paths (``kind == flow_res``);
    - ``chunks``: the 24 movie chunk GUIDs (``metadata['chunk_guid']`` or ``#chunk:`` suffix).
    """
    ebx: set[str] = set()
    res: set[str] = set()
    chunks: set[str] = set()
    for spec in specs:
        if not is_in_place_media_spec(spec):
            continue
        owner = _in_place_media_owner_path(spec).strip()
        if not owner:
            continue
        if spec.kind == "flow_res":
            res.add((spec.res_name or owner).strip().lower())
        elif spec.kind == "ebx_edit":
            ebx.add(owner.lower())
        elif spec.kind == "movie_chunk":
            guid = str(spec.metadata.get("chunk_guid") or "").strip()
            if not guid:
                dest = spec.dest_asset.strip()
                marker = dest.lower().find("#chunk:")
                if marker >= 0:
                    guid = dest[marker + len("#chunk:") :].strip()
            if guid:
                chunks.add(guid.lower())
    return {
        "ebx": sorted(ebx),
        "res": sorted(res),
        "chunks": sorted(chunks),
    }


def exact_path_overwrites(specs: Sequence[AssetSpec]) -> list[dict[str, str]]:
    """The M-6194 exact-path overwrites actually used by Build 1 / U1R (3 rows).

    ``original_identity_overwrites`` stays the 17 D35 clone rows and
    ``in_place_media_overwrites`` stays the 25 Build 1B media owner rows; these are the
    additional JR-approved M-6194 exact paths this build edits in place (the wrapper, the
    font registry and the banner chooser). Each is emitted only when its manifest spec is
    present, and only from the enumerated used set (no wildcard/prefix).
    """
    rows: dict[str, dict[str, str]] = {}
    for spec in specs:
        if not isinstance(spec, AssetSpec):
            continue
        dest = spec.dest_asset.strip()
        norm = dest.lower()
        if (
            spec.kind != "ebx_edit"
            or spec.identity_mode != "in_place"
            or norm not in U1R_EXACT_PATH_OVERWRITES_SET
        ):
            continue
        if norm not in M6194_APPROVED_EXACT_PATHS_SET:
            raise ValueError(
                f"exact path {dest!r} is not approved by JR M-6194; add it to the approved set first"
            )
        rows[norm] = {
            "spec": spec.key,
            "kind": "ebx_edit",
            "file": dest,
            "original_path": dest,
        }
    return sorted(rows.values(), key=lambda row: (row["file"].lower(), row["spec"]))


def allow_list_paths(specs: Sequence[AssetSpec]) -> list[str]:
    """Sorted exact ``--allow-original-file`` paths: 17 D35 + 25 media + M-6194 used.

    Every entry is one exact original EA path, lower-cased and de-duplicated. There is no
    wildcard and no prefix rule, so the harness refuses anything not named here. The default
    manifest yields 45 exact paths (17 original-identity + 25 in-place media + the 3 M-6194
    paths U1R actually uses); the 12 M-6194 paths not used by this build are not written.
    """
    paths = {
        row["file"].strip().lower()
        for row in original_identity_overwrites(specs)
        if row["file"].strip()
    }
    paths.update(
        path.strip().lower()
        for path in in_place_media_destinations(specs)
        if path.strip()
    )
    paths.update(
        row["file"].strip().lower()
        for row in exact_path_overwrites(specs)
        if row["file"].strip()
    )
    for path in paths:
        if path not in ORIGINAL_IDENTITY_OVERWRITES_SET and not (
            path in APPROVED_IN_PLACE_MEDIA_PATHS or path in U1R_EXACT_PATH_OVERWRITES_SET
        ):
            raise ValueError(
                f"allow-list path {path!r} is not enumerated in D35/Build 1B/M-6194 approvals"
            )
    if any("*" in path or "?" in path for path in paths):
        raise ValueError("allow-list contains a wildcard; D35 names exact paths only")
    return sorted(paths)


def route_network(
    match_channel_value: int | None = None,
    away_team_id: int | None = None,
    *,
    afc_ids: Sequence[int] | None = None,
) -> str:
    """Resolve a broadcast network for the U1R routing table.

    Holiday-night precedence first: the v0.25 night channel raw values 93/185/277 select
    TNF/SNF/MNF before away conference. Otherwise a known away team ID in the AFC set
    selects CBS, any other known team ID (1..32) selects FOX, and an unknown/absent ID
    falls back to stock. Expected fixtures: Halloween TNF CAR at GB (93, CAR NFC) -> TNF;
    Thanksgiving MNF CAR at TB (277, CAR NFC) -> MNF; Thanksgiving afternoon CHI at DET
    (1, CHI NFC) -> FOX; unknown ID -> stock.
    """
    night = {93: "tnf", 185: "snf", 277: "mnf"}
    if match_channel_value in night:
        return night[match_channel_value]
    known = {int(v) for v in (afc_ids if afc_ids is not None else U1R_AFC_TEAM_IDS)}
    if away_team_id is None or not isinstance(away_team_id, int) or isinstance(away_team_id, bool):
        return "stock"
    if away_team_id < 1 or away_team_id > 32:
        return "stock"
    return "cbs" if away_team_id in known else "fox"


def routing_table_rows() -> list[dict[str, object]]:
    """The U1R routing table (night channel value, away ID, expected network, channel value)."""
    cases = (
        ("halloween_tnf_car_gb", 93, 7, "tnf"),
        ("thanksgiving_mnf_car_tb", 277, 7, "mnf"),
        ("thanksgiving_snf_ne_lac", 185, 24, "snf"),
        ("thanksgiving_afternoon_chi_det", 1, 6, "fox"),
        ("ordinary_afc_away", 1, 9, "cbs"),
        ("ordinary_nfc_away", 1, 7, "fox"),
        ("unknown_id", 1, 0, "stock"),
        ("missing_id", None, None, "stock"),
    )
    rows: list[dict[str, object]] = []
    for name, raw, away_id, expected in cases:
        resolved = route_network(raw, away_id)  # type: ignore[arg-type]
        if resolved != expected:
            raise ValueError(f"routing table mismatch for {name}: {resolved!r} != {expected!r}")
        rows.append(
            {
                "case": name,
                "match_channel": raw,
                "away_team_id": away_id,
                "network": resolved,
                "channel_value": NETWORK_CHANNEL_VALUES[resolved],
            }
        )
    return rows


def routing_clone_inventory(
    specs: Sequence[AssetSpec], steps: Sequence[dict[str, object]] | None = None
) -> dict[str, object]:
    """Named-consumer / gap-row coverage for every routing clone (no silent pass).

    A clone has a named consumer when a planned ``ebx-rewire`` points at it, or when the
    wrapper/banner routing step wires it live (the five scorebug clones, four CBS banner
    clones, cloned consumers, channel, chooser). The watermark widget clones and SNF/TNF
    compact clones are recorded as explicit gaps (no dead nodes in MmcHarness.cs) and are
    never counted as live consumers. Every other routing clone gets an explicit gap row:
    the curated U1R plan gaps where one is defined, else a generated ``unconsumed_clone``
    row naming the exact clone. This is what test 5 of U1R checks against the committed
    P1b fixture and the current plan.
    """
    step_list = list(steps or [])
    consumer_map: dict[str, str] = {}
    for step in step_list:
        if not isinstance(step, dict):
            continue
        verb = str(step.get("verb") or "")
        command = step.get("command") if isinstance(step.get("command"), list) else []
        extra = step.get("extra") if isinstance(step.get("extra"), dict) else step
        if verb == "ebx-rewire" and len(command) >= 5:
            target = str(command[4]).strip()
            consumer = str(command[2]).strip()
            if target:
                consumer_map.setdefault(target.lower(), consumer)
        elif verb == "presentation-network-route" and len(command) >= 10:
            wrapper = str(extra.get("dest_asset") or "UI/Screen/InGame/ScoreHud/ScoreHudWrapper")
            scorebugs = extra.get("scorebug_clones") if isinstance(extra.get("scorebug_clones"), dict) else {}
            # Only the five scorebug clones are wired live by the wrapper route; watermark
            # clones stay explicit gaps (no dead watermarkSelect node).
            for dest in scorebugs.values():
                if isinstance(dest, str) and dest:
                    consumer_map.setdefault(dest.lower(), wrapper)
            for idx in range(3, 8):
                if idx < len(command) and str(command[idx]).strip().lower().startswith("mu/"):
                    consumer_map.setdefault(str(command[idx]).strip().lower(), wrapper)
        elif verb == "banner-route" and len(command) >= 6:
            chooser = str(command[3]).strip()
            consumer_map.setdefault(chooser.lower(), chooser)
            for dest in str(command[4]).split(","):
                if dest.strip():
                    consumer_map.setdefault(dest.strip().lower(), chooser)
            # Compact pairs in command[5] are validated but recorded as explicit unrouted
            # gaps, not live chooser consumers (no dead compactSelect node).

    spec_by_key = {s.key: s for s in specs if isinstance(s, AssetSpec)}
    clone_assets = {
        s.dest_asset.strip().lower(): s.key
        for s in specs
        if isinstance(s, AssetSpec)
        and s.kind in ("ebx_clone", "texture_clone", "texture_import")
        and s.asset_class != "font_style"
        and s.network in ("cbs", "fox", "tnf", "snf", "mnf")
    }
    curated = {row["spec_key"]: row for row in U1R_ROUTING_GAPS if row.get("spec_key") != "*"}
    gap_rows: list[dict[str, str]] = []
    seen_gap_ids: set[str] = set()
    # Curated plan gaps are always reported (never hidden because a cloned consumer exists);
    # a spec-specific row is included when that spec/asset is present in the manifest.
    for row in U1R_ROUTING_GAPS:
        if row.get("spec_key") == "*":
            continue
        if (
            row["spec_key"] in spec_by_key
            or row["asset"].strip().lower() in clone_assets
        ):
            if row["id"] not in seen_gap_ids:
                gap_rows.append(dict(row))
                seen_gap_ids.add(row["id"])
    generated_specs: set[str] = set()
    for spec in specs:
        if not isinstance(spec, AssetSpec) or spec.kind not in ("ebx_clone", "texture_clone", "texture_import"):
            continue
        if spec.asset_class == "font_style" or spec.network not in ("cbs", "fox", "tnf", "snf", "mnf"):
            continue
        dest = spec.dest_asset.strip()
        if not dest or dest.lower() in consumer_map:
            continue
        if spec.key in curated:
            generated_specs.add(spec.key)
            continue
        gap_rows.append(
            {
                "id": f"gap_{spec.key}",
                "spec_key": spec.key,
                "asset": dest,
                "category": "unconsumed_clone",
                "reason": (
                    "no named consumer pointer in the U1R plan/readback on 3495249; recorded as "
                    "an explicit find-first gap instead of a silent pass"
                ),
            }
        )
        seen_gap_ids.add(f"gap_{spec.key}")
        generated_specs.add(spec.key)
    # Keep curated plan-level entries (including wildcard summary) visible too.
    for row in U1R_ROUTING_GAPS:
        if row.get("spec_key") == "*":
            if row["id"] not in seen_gap_ids:
                gap_rows.append(dict(row))
                seen_gap_ids.add(row["id"])
    return {
        "consumer_map": dict(sorted(consumer_map.items())),
        "gap_rows": gap_rows,
        "gap_count": len(gap_rows),
        "named_consumer_count": len(consumer_map),
        "complete": True,
    }


def routing_summary(specs: Sequence[AssetSpec]) -> dict[str, object]:
    """Receipt/dry-run summary of the U1R routing contract, consumers and explicit gaps."""
    dest_to_spec = {
        s.dest_asset.strip().lower(): s
        for s in specs
        if isinstance(s, AssetSpec) and isinstance(s.dest_asset, str)
    }
    scorebugs = {
        network: dest_to_spec[dest.lower()].dest_asset
        for network, dest in U1R_SCOREBUG_CLONES.items()
        if dest.lower() in dest_to_spec
    }
    watermarks = {
        network: dest_to_spec[dest.lower()].dest_asset
        for network, dest in U1R_WATERMARK_CLONES.items()
        if dest.lower() in dest_to_spec
    }
    return {
        "owner": "U1R",
        "wrapper": "UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        "channel": NETWORK_CHANNEL_ASSET,
        "channel_values": dict(NETWORK_CHANNEL_VALUES),
        "night_channel_raw_values": dict(NIGHT_CHANNEL_RAW_VALUES),
        "afc_team_ids": list(U1R_AFC_TEAM_IDS),
        "scorebug_clones": scorebugs,
        "watermark_clones": watermarks,
        "vanilla_fallback": dict(U1R_VANILLA_FALLBACK),
        "banner_chooser": U1R_BANNER_CHOOSER,
        "banner_clones": list(U1R_CBS_BANNER_CLONES),
        "banner_cases": dict(U1R_CBS_BANNER_CASES),
        "banner_offsets": {
            dest: {"offset_start": start, "offset_end": end}
            for dest, (start, end) in U1R_CBS_BANNER_OFFSETS.items()
        },
        "compact_clones": dict(U1R_COMPACT_CLONES),
        "consumer_clones": dict(U1R_CONSUMER_CLONES),
        "routing_table": routing_table_rows(),
        "exact_path_overwrites": exact_path_overwrites(specs),
        "gaps": [dict(row) for row in U1R_ROUTING_GAPS],
        "runtime_verified": False,
    }


def validate_manifest(specs: Sequence[AssetSpec]) -> list[str]:
    """Validate a manifest of AssetSpec entries and return human-readable error strings."""
    errors: list[str] = []
    if not isinstance(specs, (list, tuple)):
        return ["manifest must be a sequence of AssetSpec entries"]
    if not specs:
        return ["manifest is empty: at least one AssetSpec is required"]

    seen_keys: dict[str, int] = {}
    seen_dest: dict[str, list[AssetSpec]] = {}
    seen_res: dict[str, list[AssetSpec]] = {}
    seen_font_families: dict[str, AssetSpec] = {}

    for idx, spec in enumerate(specs):
        where = f"specs[{idx}]"
        if not isinstance(spec, AssetSpec):
            errors.append(f"{where}: expected AssetSpec, got {type(spec).__name__}")
            continue

        if not isinstance(spec.key, str) or not spec.key.strip():
            errors.append(f"{where}: missing required 'key'")
        else:
            key_norm = spec.key.strip()
            where = f"specs[{idx}] ({key_norm})"
            if key_norm in seen_keys:
                errors.append(
                    f"{where}: duplicate key {key_norm!r} (first seen at specs[{seen_keys[key_norm]}])"
                )
            else:
                seen_keys[key_norm] = idx

        if spec.network not in VALID_NETWORKS:
            errors.append(
                f"{where}: invalid network {spec.network!r} (expected one of {', '.join(VALID_NETWORKS)})"
            )
        if spec.asset_class not in VALID_ASSET_CLASSES:
            errors.append(
                f"{where}: invalid asset_class {spec.asset_class!r} "
                f"(expected one of {', '.join(VALID_ASSET_CLASSES)})"
            )
        if spec.kind not in VALID_KINDS:
            errors.append(
                f"{where}: invalid kind {spec.kind!r} (expected one of {', '.join(VALID_KINDS)})"
            )

        if spec.source_origin not in SOURCE_ORIGINS:
            errors.append(
                f"{where}: invalid source_origin {spec.source_origin!r} "
                f"(expected one of {', '.join(SOURCE_ORIGINS)})"
            )
        if spec.source_origin == "recovered_mod":
            if isinstance(spec.source_vanilla, str) and spec.source_vanilla.strip():
                errors.append(
                    f"{where}: source_origin 'recovered_mod' must not claim a vanilla asset "
                    f"(source_vanilla={spec.source_vanilla!r}); record it in source_recovered"
                )
            if not isinstance(spec.source_recovered, str) or not spec.source_recovered.strip():
                errors.append(
                    f"{where}: source_origin 'recovered_mod' requires a non-empty 'source_recovered'"
                )
            if not isinstance(spec.payload_rel, str) or not spec.payload_rel.strip():
                errors.append(
                    f"{where}: source_origin 'recovered_mod' requires a pinned recovered 'payload_rel'"
                )
            if not isinstance(spec.payload_sha256, str) or not spec.payload_sha256.strip():
                if not spec.swap_override:
                    errors.append(
                        f"{where}: source_origin 'recovered_mod' requires a pinned 'payload_sha256' "
                        "or a swap_override"
                    )
        elif spec.source_origin == "recovered_media":
            if isinstance(spec.source_vanilla, str) and spec.source_vanilla.strip():
                errors.append(
                    f"{where}: source_origin 'recovered_media' must not claim a vanilla asset "
                    f"(source_vanilla={spec.source_vanilla!r}); record provenance in source_recovered"
                )
            if not isinstance(spec.source_recovered, str) or not spec.source_recovered.strip():
                errors.append(
                    f"{where}: source_origin 'recovered_media' requires a non-empty 'source_recovered'"
                )
            if not isinstance(spec.payload_rel, str) or not spec.payload_rel.strip():
                errors.append(
                    f"{where}: source_origin 'recovered_media' requires a pinned 'payload_rel'"
                )
            if (
                not isinstance(spec.payload_sha256, str)
                or not _SHA256_RE.match(spec.payload_sha256 or "")
            ) and not spec.swap_override:
                errors.append(
                    f"{where}: source_origin 'recovered_media' requires a pinned 64-hex "
                    "'payload_sha256' or a swap_override"
                )
            source_meta = (
                spec.metadata.get("recovered_media_source")
                if isinstance(spec.metadata, dict)
                else None
            )
            if not isinstance(source_meta, dict):
                errors.append(
                    f"{where}: source_origin 'recovered_media' requires "
                    "metadata['recovered_media_source'] (source mod title/version/author)"
                )
            else:
                for field_name in ("title", "version", "author"):
                    if not isinstance(source_meta.get(field_name), str) or not source_meta[
                        field_name
                    ].strip():
                        errors.append(
                            f"{where}: 'recovered_media_source' requires a non-empty "
                            f"{field_name!r}"
                        )
        elif spec.source_origin == "owned":
            if not isinstance(spec.source_vanilla, str) or not spec.source_vanilla.strip():
                errors.append(
                    f"{where}: source_origin 'owned' requires a real vanilla structural 'source_vanilla'"
                )
            if not isinstance(spec.source_recovered, str) or not spec.source_recovered.strip():
                errors.append(
                    f"{where}: source_origin 'owned' requires a non-empty 'source_recovered' provenance"
                )
            elif (
                isinstance(spec.source_vanilla, str)
                and spec.source_vanilla.strip().lower() == spec.source_recovered.strip().lower()
            ):
                errors.append(
                    f"{where}: source_vanilla must not repeat the recovered baseline name "
                    f"{spec.source_recovered!r}; an owned spec names a real vanilla template"
                )
            if spec.payload_rel or spec.payload_sha256:
                errors.append(
                    f"{where}: source_origin 'owned' must not pin a recovered payload "
                    f"(payload_rel/payload_sha256 must be empty)"
                )
            owned = spec.metadata.get("owned_replacement")
            if not isinstance(owned, dict):
                errors.append(
                    f"{where}: source_origin 'owned' requires metadata['owned_replacement']"
                )
            else:
                for field_name in (
                    "group",
                    "recipe",
                    "template",
                    "template_type",
                    "rule",
                    "recovered_payload_rel",
                    "recovered_payload_sha256",
                ):
                    if not isinstance(owned.get(field_name), str) or not owned[field_name].strip():
                        errors.append(
                            f"{where}: 'owned_replacement' requires a non-empty {field_name!r}"
                        )
                if (
                    isinstance(owned.get("template"), str)
                    and isinstance(spec.source_vanilla, str)
                    and owned["template"].strip().lower() != spec.source_vanilla.strip().lower()
                ):
                    errors.append(
                        f"{where}: 'owned_replacement.template' must match source_vanilla"
                    )
                if owned.get("group") not in OWNED_GROUPS:
                    errors.append(
                        f"{where}: 'owned_replacement.group' {owned.get('group')!r} is not one of "
                        f"{', '.join(OWNED_GROUPS)}"
                    )
                if spec.kind == "texture_clone":
                    for num_field in ("width", "height", "mip_count", "pixel_format", "dxgi_format"):
                        value = owned.get(num_field)
                        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                            errors.append(
                                f"{where}: owned texture 'owned_replacement' requires positive int "
                                f"{num_field!r}"
                            )
                    pf = owned.get("pixel_format")
                    if isinstance(pf, int) and pf not in TEXTURE_FORMATS:
                        errors.append(
                            f"{where}: owned texture pixel_format {pf!r} is not a known RenderFormat"
                        )
                    pin = owned.get("asset_sha256")
                    if not isinstance(pin, str) or not _SHA256_RE.match(pin):
                        errors.append(
                            f"{where}: owned texture 'owned_replacement' requires a pinned "
                            "64-hex 'asset_sha256'"
                        )
                    art = owned.get("art")
                    if not isinstance(art, dict) or not isinstance(art.get("style"), str) or not art.get("style").strip():
                        errors.append(
                            f"{where}: owned texture 'owned_replacement' requires an art recipe style"
                        )
                    elif not isinstance(art.get("palette"), list) or not art.get("palette"):
                        errors.append(
                            f"{where}: owned texture 'owned_replacement' requires an art palette"
                        )
                if spec.kind == "ebx_clone":
                    if owned.get("recipe") != "owned_vanilla_template_clone_v1":
                        errors.append(
                            f"{where}: owned EBX replacement requires recipe "
                            "'owned_vanilla_template_clone_v1'"
                        )
                if spec.kind == "texture_clone" and owned.get("recipe") != "procedural_bc7_v1":
                    errors.append(
                        f"{where}: owned texture replacement requires recipe 'procedural_bc7_v1'"
                    )
        else:
            if not isinstance(spec.source_vanilla, str) or not spec.source_vanilla.strip():
                errors.append(f"{where}: missing required 'source_vanilla'")
            if spec.source_recovered is not None and not isinstance(spec.source_recovered, str):
                errors.append(f"{where}: 'source_recovered' must be None or a string")
            if (
                isinstance(spec.source_vanilla, str)
                and isinstance(spec.source_recovered, str)
                and spec.source_vanilla.strip().lower() == spec.source_recovered.strip().lower()
            ):
                errors.append(
                    f"{where}: source_vanilla must not repeat the recovered baseline name "
                    f"{spec.source_recovered!r}; map to a real vanilla template"
                )
        mapping = spec.metadata.get("vanilla_template_mapping")
        if mapping is not None:
            if not isinstance(mapping, dict):
                errors.append(f"{where}: 'vanilla_template_mapping' metadata must be an object")
            else:
                for field_name in ("group", "rule", "template_type"):
                    if not isinstance(mapping.get(field_name), str) or not mapping[field_name].strip():
                        errors.append(
                            f"{where}: 'vanilla_template_mapping' requires a non-empty "
                            f"{field_name!r}"
                        )
                if not isinstance(mapping.get("recovered_payload_rel"), str):
                    errors.append(
                        f"{where}: 'vanilla_template_mapping' requires a string "
                        "'recovered_payload_rel'"
                    )
        if not isinstance(spec.dest_asset, str) or not spec.dest_asset.strip():
            errors.append(f"{where}: missing required 'dest_asset'")

        if not isinstance(spec.payload_rel, str):
            errors.append(f"{where}: 'payload_rel' must be a string")
        elif spec.payload_rel:
            p_rel = Path(spec.payload_rel)
            if p_rel.is_absolute() or ".." in p_rel.parts:
                errors.append(
                    f"{where}: 'payload_rel' must be a safe relative path, got {spec.payload_rel!r}"
                )

        if not isinstance(spec.payload_sha256, str):
            errors.append(f"{where}: 'payload_sha256' must be a string")
        elif spec.payload_sha256 and not _SHA256_RE.match(spec.payload_sha256):
            errors.append(
                f"{where}: 'payload_sha256' must be a 64-character hex digest, got {spec.payload_sha256!r}"
            )

        if spec.swap_override is not None:
            if not isinstance(spec.swap_override, str) or not spec.swap_override.strip():
                errors.append(f"{where}: 'swap_override' must be None or a non-empty path string")

        if spec.res_name is not None and not isinstance(spec.res_name, str):
            errors.append(f"{where}: 'res_name' must be None or a string")

        owned_meta = spec.metadata.get("owned_replacement") if isinstance(spec.metadata, dict) else None
        owned_generated_texture = (
            spec.source_origin == "owned"
            and spec.kind == "texture_clone"
            and isinstance(owned_meta, dict)
            and isinstance(owned_meta.get("asset_sha256"), str)
            and bool(_SHA256_RE.match(owned_meta["asset_sha256"]))
        )
        if (
            spec.kind in _BINARY_PAYLOAD_KINDS
            and not spec.payload_rel
            and not spec.swap_override
            and not owned_generated_texture
        ):
            errors.append(
                f"{where}: kind {spec.kind!r} requires a non-empty 'payload_rel' or 'swap_override'"
            )

        dest_norm = spec.dest_asset.strip().lower() if isinstance(spec.dest_asset, str) else ""
        src_norm = (
            spec.source_vanilla.strip().lower() if isinstance(spec.source_vanilla, str) else ""
        )
        res_norm = (
            spec.res_name.strip().lower()
            if isinstance(spec.res_name, str) and spec.res_name.strip()
            else (dest_norm if spec.kind in _RES_BEARING_KINDS else "")
        )

        # D35 write-target rule (mirrors MmcHarness IsAllowedWriteTarget): a clone may only
        # write under mu/presentation/ or mu/research/, or to one of the 17 enumerated
        # original-identity paths, and only when the spec says identity_mode=original_identity.
        # This catches at manifest validation what used to abort at step 0 of a live build.
        if spec.kind in _CLONE_KINDS:
            for label, target in (("dest_asset", dest_norm), ("res_name", res_norm)):
                if not target:
                    continue
                if is_owned_write_path(target):
                    continue
                if target in ORIGINAL_IDENTITY_OVERWRITES_SET:
                    if spec.identity_mode != "original_identity":
                        errors.append(
                            f"{where}: {label} {target!r} is a D35 original-identity overwrite but "
                            f"identity_mode is {spec.identity_mode!r}, not 'original_identity'"
                        )
                    continue
                errors.append(
                    f"{where}: {label} {target!r} is outside mu/presentation/ or mu/research/ and "
                    "not one of D35's 17 enumerated original-identity paths "
                    "(tools/mmc_harness/MmcHarness.cs IsAllowedWriteTarget)"
                )
        if spec.identity_mode == "original_identity":
            if spec.kind not in _CLONE_KINDS:
                errors.append(
                    f"{where}: identity_mode 'original_identity' is only valid for a clone kind "
                    f"({', '.join(sorted(_CLONE_KINDS))}), not {spec.kind!r}"
                )
            for target in (dest_norm, res_norm):
                if target and target not in ORIGINAL_IDENTITY_OVERWRITES_SET:
                    errors.append(
                        f"{where}: identity_mode 'original_identity' target {target!r} is not one of "
                        "D35's 17 enumerated original-identity paths"
                    )
        # `import-texture` writes the destination asset/RES, so its targets obey the same D35
        # owned-prefix rule as the clone verbs (it never creates a new asset; the build clones the
        # vanilla template first). It is never an original-identity overwrite.
        if spec.kind == "texture_import":
            for label, target in (("dest_asset", dest_norm), ("res_name", res_norm)):
                if target and not is_owned_write_path(target):
                    errors.append(
                        f"{where}: texture_import {label} {target!r} must be under mu/presentation/ "
                        "or mu/research/ (D35 owned-prefix write rule)"
                    )
        # In-place media imports (flow RES, movie EBX/chunk and any other raw media ebx_edit) write
        # an original EA path in place. JR's D35 ruling enumerated the 17 paths above, and the
        # 2026-12-18 complete-mod requirement approved the exact 25 Build 1B media owner paths;
        # every other in-place media path is still refused.
        is_handled_in_place_ebx_edit = (
            spec.kind == "ebx_edit" and dest_norm in HANDLED_IN_PLACE_EBX_EDITS
        )
        if is_handled_in_place_ebx_edit:
            if spec.identity_mode != "in_place":
                errors.append(
                    f"{where}: handled in-place ebx_edit {dest_norm!r} must use identity_mode 'in_place'"
                )
            if dest_norm not in M6194_APPROVED_EXACT_PATHS_SET or dest_norm not in U1R_EXACT_PATH_OVERWRITES_SET:
                errors.append(
                    f"{where}: in-place ebx_edit {dest_norm!r} is not an M-6194 approved exact path used by "
                    "Build 1 / U1R (U1R_EXACT_PATH_OVERWRITES)"
                )
        is_raw_media_ebx_edit = (
            spec.kind == "ebx_edit" and dest_norm not in HANDLED_IN_PLACE_EBX_EDITS
        )
        if spec.kind in IN_PLACE_MEDIA_KINDS or is_raw_media_ebx_edit:
            if spec.identity_mode != "in_place":
                errors.append(
                    f"{where}: kind {spec.kind!r} writes an original EA asset in place and must use "
                    "identity_mode 'in_place'"
                )
            owner_path = _in_place_media_owner_path(spec)
            if not is_approved_in_place_media_path(owner_path):
                errors.append(
                    f"{where}: in-place media write to {owner_path!r} is not approved: D35 enumerates "
                    "its 17 original-identity paths plus Build 1B's exact 25 approved in-place "
                    "media owner paths (APPROVED_IN_PLACE_MEDIA_PATHS)"
                )
            # Audit-cp M-6160 F5: an in-place media spec must be pinned (payload_rel + valid
            # 64-hex SHA-256) or carry a swap_override; an empty payload/SHA must never
            # validate, dry-run complete or stage as a structural no-op.
            if not spec.swap_override:
                if not isinstance(spec.payload_rel, str) or not spec.payload_rel.strip():
                    errors.append(
                        f"{where}: in-place media spec requires a non-empty 'payload_rel' "
                        "or a swap_override"
                    )
                if not isinstance(spec.payload_sha256, str) or not _SHA256_RE.match(
                    spec.payload_sha256 or ""
                ):
                    errors.append(
                        f"{where}: in-place media spec requires a pinned 64-hex "
                        "'payload_sha256' or a swap_override"
                    )

        # Bundle validation
        if not isinstance(spec.bundles, list) or not all(isinstance(b, str) for b in spec.bundles):
            errors.append(f"{where}: 'bundles' must be a list of strings")
        else:
            for b in spec.bundles:
                if not is_allowed_bundle(b):
                    errors.append(
                        f"{where}: disallowed bundle {b!r} "
                        f"(allowed: {MADDENGAME_BUNDLE}, {FONT_CONFIG_BUNDLE}, "
                        f"or win32/*{'|'.join(ALLOWED_BRT_SUFFIXES)})"
                    )
            if dest_norm == "global/rime/rimefontconfig":
                if spec.bundles:
                    errors.append(
                        f"{where}: global/rime/rimefontconfig must use bundles=[] (edit in place)"
                    )
            elif spec.kind in _CLONE_KINDS and not spec.bundles:
                errors.append(f"{where}: cloned kind {spec.kind!r} must specify at least one bundle")

            bundles_lower = {b.strip().lower() for b in spec.bundles}
            if spec.asset_class == "font_ttf" and spec.kind in ("res_clone", "ebx_clone"):
                if FONT_CONFIG_BUNDLE not in bundles_lower:
                    errors.append(
                        f"{where}: cloned font_ttf must include bundle {FONT_CONFIG_BUNDLE!r}"
                    )
            if spec.asset_class == "font_style" and spec.kind == "ebx_clone":
                if MADDENGAME_BUNDLE not in bundles_lower:
                    errors.append(
                        f"{where}: cloned font_style must include bundle {MADDENGAME_BUNDLE!r}"
                    )

        # Reject unnamespaced replacement of the 10 conflicting primetime logos
        # or 3 conflicting timeout flows (M-1956 F2).
        if dest_norm in _CONFLICTING_SHARED_TEXTURES_SET:
            errors.append(
                f"{where}: unnamespaced replacement of conflicting shared primetime texture "
                f"{spec.dest_asset!r} is forbidden (clone under mu/presentation/<network>/...)"
            )
        elif res_norm and res_norm in _CONFLICTING_SHARED_TEXTURES_SET:
            errors.append(
                f"{where}: unnamespaced res_name {spec.res_name!r} targets conflicting shared "
                f"primetime texture (clone under mu/presentation/<network>/...)"
            )

        if dest_norm in _CONFLICTING_TIMEOUT_FLOWS_SET:
            errors.append(
                f"{where}: unnamespaced replacement of conflicting timeout flow "
                f"{spec.dest_asset!r} is forbidden"
            )
        elif res_norm and res_norm in _CONFLICTING_TIMEOUT_FLOWS_SET:
            errors.append(
                f"{where}: unnamespaced res_name {spec.res_name!r} targets conflicting timeout flow"
            )

        # Distinct cloned font identity check (M-2118 C1).
        if spec.asset_class == "font_ttf" and spec.kind in ("res_clone", "ebx_clone"):
            if dest_norm and src_norm and dest_norm == src_norm:
                errors.append(
                    f"{where}: cloned font_ttf dest_asset {spec.dest_asset!r} must be distinct "
                    f"from source_vanilla {spec.source_vanilla!r}"
                )
            if not isinstance(spec.font_family, str) or not spec.font_family.strip():
                errors.append(
                    f"{where}: cloned font_ttf must set a distinct non-empty 'font_family' "
                    "(prevents M-2118 C1 vanilla family-name collision)"
                )
            else:
                fam_norm = spec.font_family.strip().lower()
                src_stem = src_norm.rsplit("/", 1)[-1] if src_norm else ""
                vanilla_fam = str(spec.metadata.get("vanilla_font_family", "")).strip().lower()
                if fam_norm in VANILLA_FONT_FAMILIES or (src_stem and fam_norm == src_stem) or (
                    vanilla_fam and fam_norm == vanilla_fam
                ):
                    errors.append(
                        f"{where}: cloned font_ttf font_family {spec.font_family!r} collides with "
                        f"vanilla font family (M-2118 C1)"
                    )
                elif fam_norm in seen_font_families:
                    prev = seen_font_families[fam_norm]
                    errors.append(
                        f"{where}: duplicate cloned font_family {spec.font_family!r} "
                        f"(collides with {prev.key!r} [{prev.network}])"
                    )
                else:
                    seen_font_families[fam_norm] = spec

        # Unique non-colliding dest_asset check (with intentional shared exceptions).
        if dest_norm:
            if dest_norm in seen_dest:
                prior = seen_dest[dest_norm]
                if not is_intentional_shared(dest_norm):
                    prev = prior[0]
                    errors.append(
                        f"{where}: colliding dest_asset {spec.dest_asset!r} "
                        f"(already claimed by {prev.key!r} [{prev.network}])"
                    )
                else:
                    dup = next(
                        (p for p in prior if p.network == spec.network and p.kind == spec.kind),
                        None,
                    )
                    if dup is not None:
                        errors.append(
                            f"{where}: duplicate shared dest_asset {spec.dest_asset!r} "
                            f"for network={spec.network!r}, kind={spec.kind!r} "
                            f"(already claimed by {dup.key!r})"
                        )
                prior.append(spec)
            else:
                seen_dest[dest_norm] = [spec]

        # Unique non-colliding res_name check.
        if res_norm:
            if res_norm in seen_res:
                prior = seen_res[res_norm]
                if not is_intentional_shared(res_norm):
                    prev = prior[0]
                    errors.append(
                        f"{where}: colliding res_name {res_norm!r} "
                        f"(already claimed by {prev.key!r} [{prev.network}])"
                    )
                else:
                    dup = next(
                        (p for p in prior if p.network == spec.network and p.kind == spec.kind),
                        None,
                    )
                    if dup is not None:
                        errors.append(
                            f"{where}: duplicate shared res_name {res_norm!r} "
                            f"for network={spec.network!r}, kind={spec.kind!r} "
                            f"(already claimed by {dup.key!r})"
                        )
                prior.append(spec)
            else:
                seen_res[res_norm] = [spec]

    return errors


def hud_selective_summary(specs: Sequence[AssetSpec]) -> dict[str, int]:
    """Summarize CBS hud_selective closure counts from a manifest."""
    selective = [s for s in specs if s.metadata.get("closure") == "hud_selective"]
    cloned_ebx = sum(1 for s in selective if s.identity_mode == "cloned")
    original_identity_ebx = sum(1 for s in selective if s.identity_mode == "original_identity")
    res_count = sum(1 for s in selective if s.metadata.get("has_res") is True)
    chunk_count = sum(1 for s in selective if s.metadata.get("has_chunk") is True)
    return {
        "cloned_ebx": cloned_ebx,
        "original_identity_ebx": original_identity_ebx,
        "added_ebx": cloned_ebx + original_identity_ebx,
        "res": res_count,
        "chunks": chunk_count,
        "reused": len(HUD_SELECTIVE_REUSED),
    }


def save_manifest(specs: Sequence[AssetSpec], path: str | Path) -> Path:
    """Serialize a manifest of AssetSpec entries to deterministic JSON."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "asset_count": len(specs),
        "assets": [spec.to_dict() for spec in specs],
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out_path


def load_manifest(path: str | Path) -> list[AssetSpec]:
    """Load a manifest JSON file back into a list of AssetSpec objects."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("assets")
        if not isinstance(items, list):
            raise ValueError(f"{path}: manifest object must contain an 'assets' list")
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"{path}: manifest JSON must be an object or list")
    return [AssetSpec.from_dict(item) for item in items]


def generate_default_manifest(
    out_path: str | Path | None = None,
    assets_root: str | Path | None = None,
) -> list[AssetSpec]:
    """Build the deterministic Build-1 presentation manifest.

    Populates CBS (hud_selective 28 cloned + 17 original-identity EBX / 17 RES /
    12 chunks, plus v0.29 4 banner layouts / 7 ticker / 3 playoff corners / 2 font
    styles and CBS watermark), FOX, TNF, SNF, MNF visual assets, prg_sizzle_flow_p,
    and the 5-link font chain (leaving Team Logos and Music/Audio out per D2).

    Runs 100% offline using pinned SHA-256 digests verified against the recovered
    r4/r5 artifacts under verify_output/dynamic_presentation/2026-11-01/. When
    assets_root is supplied and contains r5/hud_selective_plan.json, its closure
    counts are cross-checked against the generated manifest.
    """
    all_specs = _all_baseline_specs()
    specs = [
        spec
        for spec in all_specs
        if not is_in_place_media_spec(spec)
        or is_approved_in_place_media_path(_in_place_media_owner_path(spec))
    ]

    if assets_root is not None:
        hsp_path = Path(assets_root) / "r5" / "hud_selective_plan.json"
        if hsp_path.is_file():
            hsp = json.loads(hsp_path.read_text(encoding="utf-8"))
            summary = hud_selective_summary(specs)
            expected_cloned = len(hsp.get("cloned_ebx", []))
            expected_orig = len(hsp.get("original_identity_ebx", []))
            if (
                summary["cloned_ebx"] != expected_cloned
                or summary["original_identity_ebx"] != expected_orig
            ):
                raise ValueError(
                    f"hud_selective_plan mismatch against {hsp_path}: "
                    f"manifest has {summary['cloned_ebx']}/{summary['original_identity_ebx']}, "
                    f"plan has {expected_cloned}/{expected_orig}"
                )

    errors = validate_manifest(specs)
    if errors:
        raise ValueError(f"Default manifest failed self-validation: {errors[:5]}")

    if out_path is not None:
        save_manifest(specs, out_path)
    return specs


def _all_baseline_specs() -> list[AssetSpec]:
    """Every baseline manifest spec, including the in-place media specs kept out of Build 1."""
    return [_spec_from_baseline_row(row) for row in _BASELINE_ROWS]


def known_media_gaps() -> list[dict[str, str]]:
    """Unapproved in-place media overwrites excluded from the default manifest.

    One row per distinct owner path (flow RES, movie EBX/chunk owners) with a representative
    spec key and kind. After Build 1B all 25 baseline primetime media owner paths are approved
    in ``APPROVED_IN_PLACE_MEDIA_PATHS``, so this returns ``[]`` (a baseline spec pointing at
    an unapproved path would still be reported here instead of silently entering the build).
    See :func:`out_of_scope_media_gaps` for the explicit media features that remain out of
    scope because the retained research sources do not support them.
    """
    rows: dict[str, dict[str, str]] = {}
    for spec in _all_baseline_specs():
        if not is_in_place_media_spec(spec):
            continue
        path = _in_place_media_owner_path(spec)
        if not path or is_approved_in_place_media_path(path):
            continue
        norm = path.lower()
        if norm not in rows:
            rows[norm] = {
                "spec": spec.key,
                "kind": spec.kind,
                "file": path,
                "original_path": path,
            }
    return sorted(rows.values(), key=lambda row: row["file"].lower())


def known_media_gap_paths() -> list[str]:
    """Sorted exact owner paths of unapproved in-place media gaps (empty after Build 1B)."""
    return [row["file"] for row in known_media_gaps()]


def out_of_scope_media_gaps() -> list[dict[str, str]]:
    """Explicit retained-source media scope residuals not covered by Build 1B."""
    return [dict(row) for row in OUT_OF_SCOPE_MEDIA_GAPS]


def template_mapping_group(spec: AssetSpec) -> str:
    """Stable group name for the D51 Option 2 mapping table/reports/list."""
    if spec.asset_class == "font_style":
        return "font_style"
    if spec.asset_class == "scorebug" and spec.kind == "ebx_clone":
        return "scorebug_ebx"
    if spec.asset_class == "scorebug" and spec.kind == "texture_clone":
        return f"scorebug_texture_{spec.network}"
    if spec.asset_class == "quarter_card" and spec.kind == "ebx_clone":
        return "quarter_card_ebx"
    if spec.asset_class == "quarter_card" and spec.kind == "texture_clone":
        return "quarter_card_texture"
    if spec.asset_class == "ticker" and spec.kind == "ebx_clone":
        return "ticker_ebx"
    return f"{spec.kind}_{spec.asset_class}"


def _recovered_font_style_template(spec: AssetSpec) -> tuple[str, str, str] | None:
    """Return (vanilla_template, rule, template_type) for a recovered RimeFontStyle.

    Rule: same vanilla broadcast theme (CBS/FOX -> MH, TNF -> TN, SNF -> SN, MNF -> MN)
    and same casing (the recovered name's ``_uppercase_`` vs ``_mixed_`` token). A name
    that already carries a vanilla MH Nordt weight (nordtmedium / nordtextrabold) uses
    that exact vanilla weight; all other custom faces use the theme's bold default.
    """
    if spec.kind != "ebx_clone" or spec.asset_class != "font_style":
        return None
    defaults = VANILLA_FONT_STYLE_TEMPLATE_DEFAULTS.get(spec.network)
    if defaults is None:
        return None
    src = (spec.source_recovered or "").strip().lower()
    stem = src.rsplit("/", 1)[-1]
    if "_uppercase_" in stem:
        casing = "uppercase"
    elif "_mixed_" in stem:
        casing = "mixed"
    else:
        return None
    theme = {"cbs": "MH", "fox": "MH", "tnf": "TN", "snf": "SN", "mnf": "MN"}[spec.network]
    if theme == "MH" and "nordtmedium" in stem:
        name = "NordtMedium_Uppercase_MH_FS" if casing == "uppercase" else "NordtMedium_MH_FS"
        return (
            VANILLA_BROADCAST_FONT_STYLE_PREFIX + name,
            f"font_style:theme=MH,casing={casing},weight=nordtmedium",
            "RimeFontStyle",
        )
    if theme == "MH" and "nordtextrabold" in stem:
        name = (
            "NordtExtraBold_Uppercase_MH_FS"
            if casing == "uppercase"
            else "NordtExtraBold_MH_FS"
        )
        return (
            VANILLA_BROADCAST_FONT_STYLE_PREFIX + name,
            f"font_style:theme=MH,casing={casing},weight=nordtextrabold",
            "RimeFontStyle",
        )
    return (
        defaults[casing],
        f"font_style:theme={theme},casing={casing},default",
        "RimeFontStyle",
    )


def _recovered_vanilla_template_mapping(spec: AssetSpec) -> dict[str, str] | None:
    """D51 Option 2 mapping for a recovered_mod spec, or None when it must stay deferred."""
    font_style = _recovered_font_style_template(spec)
    if font_style is not None:
        template, rule, template_type = font_style
        return {
            "template": template,
            "template_type": template_type,
            "group": "font_style",
            "rule": rule,
        }
    direct = RECOVERED_VANILLA_TEMPLATE_MAP.get(spec.key)
    if direct is not None:
        return dict(direct)
    return None


def _recovered_unmapped_blocker(spec: AssetSpec) -> str:
    """Exact D51 Option 2 remap blocker for a recovered_mod spec with no proven template."""
    src = spec.source_recovered or ""
    stem = src.rsplit("/", 1)[-1]
    if spec.asset_class == "quarter_card":
        kind_detail = (
            "TextureAsset EBX (manifest kind ebx_clone)"
            if spec.kind == "ebx_clone"
            else "TextureAsset texture_clone"
        )
        return (
            "D51 Option 2 vanilla-template mapping: recovered baseline mod-added quarter-card asset "
            f"(source_recovered={src!r}, {kind_detail}); the 3495249 vanilla asset index has no "
            "PlayoffWM2/corner widget or texture (zero assets contain 'playoffwm2'); needs an owned "
            "authored/generated asset or JR's explicit raw-payload import ruling; left deferred, no "
            "recovered payload imported"
        )
    if spec.kind == "texture_clone":
        return (
            "D51 Option 2 vanilla-template mapping: recovered baseline mod-added custom "
            f"{spec.asset_class} texture (source_recovered={src!r}); no vanilla 3495249 "
            f"TextureAsset/RES with this visual role or name stem {stem!r} exists in the asset index; "
            "the recovered DDS is not imported under Option 2 — needs an owned generated texture "
            "recipe or JR's explicit raw-texture import ruling; left deferred"
        )
    if spec.asset_class == "ticker":
        if "supersimobserver" in stem:
            detail = (
                "vanilla BottomlineTicker Logic contains only StudioUpdateDelay/StudioUpdateLock, "
                "no SuperSimObserver asset"
            )
        elif "gamewidget" in stem:
            detail = (
                "vanilla BottomlineTicker widget set has Alert/GoalProgress/GoalStat/Goal/News/"
                "Team/Time/Week, no GameWidget"
            )
        elif "tickerscorebox" in stem:
            detail = (
                "no vanilla 3495249 MaddenHero ticker score-box texture/widget exists (the recovered "
                "payload parses as a custom TextureAsset)"
            )
        else:
            detail = "no vanilla 3495249 counterpart exists in the asset index"
        return (
            "D51 Option 2 vanilla-template mapping: recovered baseline mod-added ticker asset "
            f"(source_recovered={src!r}); {detail}; needs an owned authored/edited EBX recipe or "
            "JR's explicit raw-EBX import ruling; left deferred, no recovered payload imported"
        )
    if spec.kind == "ebx_clone" and spec.asset_class == "scorebug":
        if stem.endswith("playerstats_mh_home"):
            return (
                "D51 Option 2 vanilla-template mapping: recovered baseline CBS home player-stats "
                f"variant (source_recovered={src!r}) has no distinct vanilla 3495249 home "
                "counterpart; vanilla has only ScoreHud_PlayerStats_MH, already mapped by the active "
                "cbs.hud_selective.cloned.scorehud_playerstats_mh spec, so a second clone would "
                "double-rewire the same root reference; needs an owned graph recipe or JR's raw-EBX "
                "import ruling; left deferred"
            )
        if spec.network == "cbs":
            return (
                "D51 Option 2 vanilla-template mapping: recovered baseline CBS custom HUD sub-widget "
                f"(source_recovered={src!r}) has no vanilla 3495249 MaddenHero RimeWidgetBlueprint "
                "counterpart in the asset index (vanilla MaddenHero has only DownDistance/FieldPosition/"
                "Flag/GenericMessage/MH/PlayClock/PlayerStats/PrePlayHints/QuarterAndClock/ScoreMessage/"
                "TeamDownStats/TeamScore/TeamVsTeamStats/Timeout_Widget/DiamondGridBg); needs an owned "
                "authored/edited EBX graph or JR's explicit raw-EBX import ruling; left deferred, no "
                "recovered payload imported"
            )
        if spec.network in ("tnf", "snf"):
            theme = "ThursdayNight" if spec.network == "tnf" else "SundayNight"
            suffix = "TN" if spec.network == "tnf" else "SN"
            return (
                f"D51 Option 2 vanilla-template mapping: recovered baseline mod-added {theme} "
                f"quarter-and-clock RimeWidgetBlueprint (source_recovered={src!r}); vanilla 3495249 "
                "has only ScoreHud_QuarterAndClock_MH and ScoreHud_QuarterAndClock_MN, no "
                f"ScoreHud_QuarterAndClock_{suffix}; needs vanilla {theme} HUD graph readback/PC "
                "evidence or an owned EBX recipe, or JR's raw-EBX import ruling; left deferred"
            )
    return (
        "D51 Option 2 vanilla-template mapping: recovered baseline asset "
        f"(kind={spec.kind}, source_recovered={src!r}) has no proven vanilla 3495249 template; "
        "left deferred"
    )


def spec_deferred_reason(spec: AssetSpec) -> str | None:
    """Return the precise reason a spec cannot be turned into a harness step today, else None.

    The default manifest deliberately keeps specs whose source/model or payload cannot be built
    offline as explicit deferred gaps instead of pretending a zero-deferred complete plan and
    failing at live step 0. The reasons name what is missing and what would resolve it.
    """
    if spec.source_origin == "recovered_mod":
        return _recovered_unmapped_blocker(spec)
    if spec.kind == "texture_clone":
        payload_l = spec.payload_rel.strip().lower()
        res_payload_l = str(spec.metadata.get("res_payload_rel") or "").strip().lower()
        if spec.key in ISOLATED_SHARED_LOGO_PAYLOADS:
            info = ISOLATED_SHARED_LOGO_PAYLOADS[spec.key]
            pair_ok = (
                payload_l == info["mnf_chunk_casrecord"].lower()
                and res_payload_l == info["mnf_res_casrecord"].lower()
            )
            decoded_pin = spec.metadata.get("decoded_payload_rel")
            if not pair_ok or not decoded_pin:
                return (
                    "isolated shared-logo row must pair the MNF chunk/RES CAS records "
                    f"({info['mnf_chunk_casrecord']} / {info['mnf_res_casrecord']}) with a "
                    "pinned decoded chunk fixture instead of the 184-byte RES descriptor"
                )
        if payload_l.endswith(".casrecord"):
            decoded_rel = str(spec.metadata.get("decoded_payload_rel") or "").strip()
            decoded_sha = str(spec.metadata.get("decoded_payload_sha256") or "").strip()
            if not decoded_rel or not _SHA256_RE.match(decoded_sha):
                return (
                    "Oodle-compressed .casrecord texture chunk payload has no pinned decoded "
                    "fixture (metadata decoded_payload_rel + decoded_payload_sha256 from the "
                    "game's oo2core_9_win64.dll); needs an oo2core decode or decoded staged fixture"
                )
            if not res_payload_l.endswith((".bin", ".casrecord")):
                return (
                    "texture_clone .casrecord chunk has no paired Texture RES descriptor "
                    "(metadata.res_payload_rel ending .casrecord or .bin) to derive format/dims"
                )
            return None
        if payload_l.endswith(".bin") and not res_payload_l.endswith((".bin", ".casrecord")):
            return (
                "texture_clone raw chunk .bin has no paired Texture RES descriptor "
                "(metadata.res_payload_rel ending .bin or .casrecord) to derive format/dims"
            )
    return None


def deferred_specs(specs: Sequence[AssetSpec]) -> list[AssetSpec]:
    """The manifest specs that currently plan as explicit deferred gaps, in manifest order."""
    return [spec for spec in specs if spec_deferred_reason(spec) is not None]


def template_mapping_summary(specs: Sequence[AssetSpec]) -> dict[str, object]:
    """Count D51 Option 2 template-mapped specs and still-unmapped recovered_mod specs by group."""
    mapped_by_group: Counter[str] = Counter()
    unmapped_by_group: Counter[str] = Counter()
    mapped_by_kind: Counter[str] = Counter()
    mapped_templates: set[str] = set()
    for spec in specs:
        mapping = spec.metadata.get("vanilla_template_mapping")
        if isinstance(mapping, dict):
            group = str(mapping.get("group") or template_mapping_group(spec))
            mapped_by_group[group] += 1
            mapped_by_kind[spec.kind] += 1
            if spec.source_vanilla:
                mapped_templates.add(spec.source_vanilla)
        elif spec.source_origin == "recovered_mod":
            unmapped_by_group[template_mapping_group(spec)] += 1
    return {
        "mapped": sum(mapped_by_group.values()),
        "mapped_by_group": dict(sorted(mapped_by_group.items())),
        "mapped_by_kind": dict(sorted(mapped_by_kind.items())),
        "distinct_vanilla_templates": len(mapped_templates),
        "unmapped": sum(unmapped_by_group.values()),
        "unmapped_by_group": dict(sorted(unmapped_by_group.items())),
    }


def source_summary(specs: Sequence[AssetSpec]) -> dict[str, object]:
    """Count source origins, D51 template mappings and explicit deferred gaps for receipts/tests."""
    origins = Counter(spec.source_origin for spec in specs)
    recovered_by_kind = Counter(
        spec.kind for spec in specs if spec.source_origin == "recovered_mod"
    )
    recovered_media_by_kind = Counter(
        spec.kind for spec in specs if spec.source_origin == "recovered_media"
    )
    deferred_by_kind: Counter[str] = Counter()
    for spec in specs:
        if spec_deferred_reason(spec) is not None:
            deferred_by_kind[spec.kind] += 1
    mapping = template_mapping_summary(specs)
    owned_by_kind: Counter[str] = Counter()
    owned_by_group: Counter[str] = Counter()
    owned_by_asset_class: Counter[str] = Counter()
    for spec in specs:
        if spec.source_origin != "owned":
            continue
        owned_by_kind[spec.kind] += 1
        owned_by_asset_class[spec.asset_class] += 1
        owned = spec.metadata.get("owned_replacement")
        if isinstance(owned, dict):
            owned_by_group[str(owned.get("group") or "other")] += 1
    return {
        "vanilla": int(origins.get("vanilla", 0)),
        "recovered_mod": int(origins.get("recovered_mod", 0)),
        "recovered_mod_by_kind": dict(sorted(recovered_by_kind.items())),
        "recovered_media": int(origins.get("recovered_media", 0)),
        "recovered_media_by_kind": dict(sorted(recovered_media_by_kind.items())),
        "owned": int(origins.get("owned", 0)),
        "owned_by_kind": dict(sorted(owned_by_kind.items())),
        "owned_by_group": dict(sorted(owned_by_group.items())),
        "owned_by_asset_class": dict(sorted(owned_by_asset_class.items())),
        "template_mapped": int(mapping["mapped"]),
        "template_mapped_by_kind": dict(mapping["mapped_by_kind"]),
        "template_mapped_by_group": dict(mapping["mapped_by_group"]),
        "unmapped_by_group": dict(mapping["unmapped_by_group"]),
        "deferred": sum(deferred_by_kind.values()),
        "deferred_by_kind": dict(sorted(deferred_by_kind.items())),
    }


_B_NONE: tuple[str, ...] = ()
_B_MG: tuple[str, ...] = (MADDENGAME_BUNDLE,)
_B_FC: tuple[str, ...] = (FONT_CONFIG_BUNDLE,)
_B_WM: tuple[str, ...] = (MADDENGAME_BUNDLE, WATERMARK_BRT_BUNDLE)


def _apply_source_model(spec: AssetSpec) -> AssetSpec:
    """Classify each baseline row's true source (vanilla game Data vs recovered baseline mod).

    The baseline catalog's `source_vanilla` column recorded the *applied baseline* asset names.
    Verified against build 3495249's asset index (`manifest_source_check.json`), 54/226 names are
    real vanilla assets and 172 are recovered mod-added names. This post-pass models that without
    rewriting every catalog row: vanilla names stay in `source_vanilla`; recovered mod-added names
    move to `source_recovered` with `source_vanilla` empty; the 50 font rows use the real vanilla
    `content/ui/Fonts/Nordt-Medium` RimeTtfAsset template and record the recovered baseline
    template name for provenance.
    """
    if is_in_place_media_spec(spec):
        # Audit-cp M-6160 F2: the 49 Build 1B in-place media specs carry third-party recovered
        # payloads (Icicle22 MNF/SNF/TNF v2.3 mods; flow merged from the three), never a vanilla
        # game asset. Classify them as their own `recovered_media` origin so they count beside
        # vanilla/owned and are not deferred like unmapped `recovered_mod` rows.
        source_mod = RECOVERED_MEDIA_SOURCE_MODS.get(spec.network)
        provenance: dict[str, Any]
        if spec.kind == "flow_res":
            provenance = {
                "title": "M27 ESPN MNF / NBC Sunday Night Football / Prime TNF Presentation Mods "
                "(merged pregame flow)",
                "version": "2.3",
                "author": "Icicle22",
                "game_build": 3468304,
                "source_mods": [
                    dict(RECOVERED_MEDIA_SOURCE_MODS[network])
                    for network in ("mnf", "snf", "tnf")
                ],
            }
        elif source_mod is not None:
            provenance = dict(source_mod)
        else:
            provenance = {
                "title": "unknown recovered primetime media source",
                "version": "",
                "author": "",
            }
        spec.source_recovered = spec.source_vanilla or spec.dest_asset
        spec.source_vanilla = ""
        spec.source_origin = "recovered_media"
        spec.metadata["recovered_media_source"] = provenance
        return spec
    if spec.kind == "res_clone" and spec.source_vanilla.strip().lower() == RECOVERED_FONT_SOURCE:
        spec.source_recovered = spec.source_vanilla
        spec.source_vanilla = VANILLA_FONT_TEMPLATE
        spec.source_origin = "vanilla"
        spec.metadata.setdefault("vanilla_template", VANILLA_FONT_TEMPLATE)
    elif spec.kind == "ebx_clone" and spec.key not in VANILLA_EBX_CLONE_KEYS:
        spec.source_origin = "recovered_mod"
        spec.source_recovered = spec.source_vanilla
        spec.source_vanilla = ""
    elif spec.kind == "texture_clone" and (
        spec.metadata.get("closure") == "hud_selective"
        or (spec.network == "fox" and spec.key.startswith("fox.scorebug."))
        or (spec.network == "fox" and spec.key.startswith("fox.quarter_card."))
    ):
        spec.source_origin = "recovered_mod"
        spec.source_recovered = spec.source_vanilla
        spec.source_vanilla = ""
    if spec.key in ISOLATED_SHARED_LOGO_PAYLOADS:
        info = ISOLATED_SHARED_LOGO_PAYLOADS[spec.key]
        legacy_rel = spec.payload_rel
        spec.metadata.update(info)
        if legacy_rel and legacy_rel.lower() != info["mnf_chunk_casrecord"].lower():
            spec.metadata["legacy_res_descriptor_rel"] = legacy_rel
        spec.metadata["payload_kind"] = "texture_chunk_casrecord"
        spec.payload_rel = info["mnf_chunk_casrecord"]
        spec.payload_sha256 = info["mnf_chunk_sha256"]
        spec.metadata["res_payload_rel"] = info["mnf_res_casrecord"]
        spec.metadata["res_payload_sha256"] = info["mnf_res_sha256"]
    pin = DECODED_TEXTURE_PAYLOADS.get(spec.key)
    if pin:
        spec.metadata.update(pin)
    # D51 Option 2: map a recovered_mod spec to a proven vanilla template only when one
    # exists; clear the recovered payload pins so neither stage nor build touches them.
    if spec.source_origin == "recovered_mod":
        mapping = _recovered_vanilla_template_mapping(spec)
        if mapping is not None:
            recovered_payload_rel = spec.payload_rel
            recovered_payload_sha256 = spec.payload_sha256
            spec.source_origin = "vanilla"
            spec.source_vanilla = mapping["template"]
            spec.payload_rel = ""
            spec.payload_sha256 = ""
            spec.metadata["vanilla_template_mapping"] = {
                "group": mapping["group"],
                "rule": mapping["rule"],
                "template_type": mapping["template_type"],
                "recovered_payload_rel": recovered_payload_rel,
                "recovered_payload_sha256": recovered_payload_sha256,
            }
        elif spec.key in OWNED_TEXTURE_RECIPES:
            # D52: Mu-owned generated texture replacement (no recovered pixels).
            recipe = OWNED_TEXTURE_RECIPES[spec.key]
            recovered_payload_rel = spec.payload_rel
            recovered_payload_sha256 = spec.payload_sha256
            recovered_kind = spec.kind
            recovered_res_rel = spec.metadata.get("res_payload_rel")
            recovered_res_sha = spec.metadata.get("res_payload_sha256")
            spec.source_origin = "owned"
            spec.source_vanilla = recipe["template"]
            if recovered_kind == "ebx_clone":
                spec.kind = "texture_clone"
                spec.res_name = spec.dest_asset
            spec.payload_rel = ""
            spec.payload_sha256 = ""
            owned: dict[str, Any] = {
                "group": recipe["group"],
                "recipe": recipe["recipe"],
                "template": recipe["template"],
                "template_type": recipe["template_type"],
                "rule": recipe["rule"],
                "recovered_payload_rel": recovered_payload_rel,
                "recovered_payload_sha256": recovered_payload_sha256,
                "width": recipe["width"],
                "height": recipe["height"],
                "pixel_format": recipe["pixel_format"],
                "pixel_format_name": recipe["pixel_format_name"],
                "dxgi_format": recipe["dxgi_format"],
                "mip_count": recipe["mip_count"],
                "art": dict(recipe["art"]),
                "source_derivation": recipe["source_derivation"],
                "asset_sha256": OWNED_TEXTURE_SHA256[spec.key],
                "pc_readback_required": bool(recipe["pc_readback_required"]),
                "pc_evidence": recipe["pc_evidence"],
                "notes": recipe["notes"],
            }
            if recovered_kind != "texture_clone":
                owned["reclassified_from_kind"] = recovered_kind
                owned["recovered_asset_type"] = "TextureAsset"
            if recovered_res_rel:
                owned["recovered_res_payload_rel"] = recovered_res_rel
            if recovered_res_sha:
                owned["recovered_res_payload_sha256"] = recovered_res_sha
            spec.metadata["owned_replacement"] = owned
        elif spec.key in OWNED_EBX_RECIPES:
            # D52: Mu-owned structural EBX recipe from a real vanilla template (no recovered payload).
            recipe = OWNED_EBX_RECIPES[spec.key]
            recovered_payload_rel = spec.payload_rel
            recovered_payload_sha256 = spec.payload_sha256
            spec.source_origin = "owned"
            spec.source_vanilla = recipe["template"]
            spec.payload_rel = ""
            spec.payload_sha256 = ""
            spec.metadata["owned_replacement"] = {
                "group": recipe["group"],
                "recipe": recipe["recipe"],
                "template": recipe["template"],
                "template_type": recipe["template_type"],
                "rule": recipe["rule"],
                "recovered_payload_rel": recovered_payload_rel,
                "recovered_payload_sha256": recovered_payload_sha256,
                "pc_readback_required": bool(recipe["pc_readback_required"]),
                "pc_evidence": recipe["pc_evidence"],
                "notes": recipe["notes"],
            }
    return spec


def _spec_from_baseline_row(row: tuple[Any, ...]) -> AssetSpec:
    (
        key,
        network,
        asset_class,
        kind,
        source_vanilla,
        dest_asset,
        bundles,
        payload_rel,
        payload_sha256,
        res_name,
        font_family,
        identity_mode,
        metadata,
    ) = row
    return _apply_source_model(
        AssetSpec(
            key=key,
            network=network,
            asset_class=asset_class,
            kind=kind,
            source_vanilla=source_vanilla,
            dest_asset=dest_asset,
            bundles=list(bundles),
            payload_rel=payload_rel,
            payload_sha256=payload_sha256,
            swap_override=None,
            res_name=res_name,
            font_family=font_family,
            identity_mode=identity_mode,
            metadata=dict(metadata) if metadata else {},
        )
    )


# Deterministic Build-1 baseline catalog verified against
# verify_output/dynamic_presentation/2026-11-01/ (r4/applied_assets & r5).
_BASELINE_ROWS: tuple[tuple[Any, ...], ...] = (
    ('shared.scorehud_wrapper', 'shared', 'scorebug', 'ebx_edit', 'UI/Screen/InGame/ScoreHud/ScoreHudWrapper', 'UI/Screen/InGame/ScoreHud/ScoreHudWrapper', _B_MG, '', '', None, None, 'in_place', {'role': 'u1r_network_router_25comp_3487906', 'approved_by': 'M-6194', 'channel': 'mu/presentation/shared/network-channel'}),
    ('shared.rimefontconfig', 'shared', 'font_ttf', 'ebx_edit', 'global/rime/rimefontconfig', 'global/rime/rimefontconfig', _B_NONE, '', '', None, None, 'in_place', {'role': 'font_registry_fontbundles_0', 'approved_by': 'M-6194'}),
    ('shared.rimebannerwidgetchooser', 'shared', 'banner', 'ebx_edit', 'Presentation/Banners/RimeBannerWidgetChooser', 'Presentation/Banners/RimeBannerWidgetChooser', _B_MG, '', '', None, None, 'in_place', {'role': 'u1r_banner_chooser', 'approved_by': 'M-6194', 'channel': 'mu/presentation/shared/network-channel'}),
    ('shared.prg_sizzle_flow_p', 'shared', 'flow', 'flow_res', 'muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p', 'muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p', _B_NONE, 'r5/primetime_pregame/merged_primetime_candidate.bin', '161d7c03b1bed52b9409428452e0b235fea6d183d8420834f58bd94a71905e8d', 'muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p', None, 'in_place', {'res_rid': 'e278ecd629eae539', 'res_type': 3776173233, 'string_table_names': 121}),
    ('cbs.hud_selective.cloned.cbsbold_mixed_mh_fs_cbs', 'cbs', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/cbsbold_mixed_mh_fs_cbs', 'mu/presentation/cbs/content/ui/artstyleguide/fontstyles/broadcastpackages/cbsbold_mixed_mh_fs_cbs', _B_MG, 'r5/cbs/decoded/d02df498dc3ce8e02405bebaf9ad404eac3e9883.ebx', 'e33b2f6d1972de898e0ce5a05a3a51b94c0e8d320b0539ce6473a58e788fe77f', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.cbsbold_uppercase_mh_fs_cbs', 'cbs', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/cbsbold_uppercase_mh_fs_cbs', 'mu/presentation/cbs/content/ui/artstyleguide/fontstyles/broadcastpackages/cbsbold_uppercase_mh_fs_cbs', _B_MG, 'r5/cbs/decoded/17ed4e266545371eb561aeec1a1307985a2be2c6.ebx', '903c05ec2c806efbda58bd5b5ed0c0c7f32b498035ffab32de967084d7153048', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.cbsboldcaps_uppercase_mh_fs_cbs', 'cbs', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/cbsboldcaps_uppercase_mh_fs_cbs', 'mu/presentation/cbs/content/ui/artstyleguide/fontstyles/broadcastpackages/cbsboldcaps_uppercase_mh_fs_cbs', _B_MG, 'r5/cbs/decoded/c8c72d4abdbf5cc1333499b4caf1e3e16df399c7.ebx', 'cc9afdecd367064975298ddef1bc7d868663e5107d0e480753ca56affd09be54', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.cbsclock_uppercase_mh_fs_cbs', 'cbs', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/cbsclock_uppercase_mh_fs_cbs', 'mu/presentation/cbs/content/ui/artstyleguide/fontstyles/broadcastpackages/cbsclock_uppercase_mh_fs_cbs', _B_MG, 'r5/cbs/decoded/130789b62d3774154f944f1a2cef1bd0aca11b6d.ebx', 'b7184133476368ccedda0fd3c1b72ee6e5843cbc624745e13e209f179dcb4443', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.cbsmedium_uppercase_mh_fs_cbs', 'cbs', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/cbsmedium_uppercase_mh_fs_cbs', 'mu/presentation/cbs/content/ui/artstyleguide/fontstyles/broadcastpackages/cbsmedium_uppercase_mh_fs_cbs', _B_MG, 'r5/cbs/decoded/b2740d9c5cdfa70e5a34a0ad7d47df2a222ee380.ebx', '36aa71e13a33c8ae36112fecb418c6489234f5a75df1d7e8627c8d98234d6c25', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.cbssemibold_uppercase_mh_fs_cbs', 'cbs', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/cbssemibold_uppercase_mh_fs_cbs', 'mu/presentation/cbs/content/ui/artstyleguide/fontstyles/broadcastpackages/cbssemibold_uppercase_mh_fs_cbs', _B_MG, 'r5/cbs/decoded/4ff26be980a8c9f848d69f610335c1f6dd8a7963.ebx', '33281c3775995fdf476d92127f40162805c6b765b18182fd245344601b4709fa', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_downdistance_mh_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_downdistance_mh_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_downdistance_mh_cbs', _B_MG, 'r5/cbs/decoded/0286230f508236aa6379400853a643d6545f1b73.ebx', '5d576153607e51adca22d7d95af5402867c6816dc5425d250621dcd362590b29', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_flag_mh_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_flag_mh_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_flag_mh_cbs', _B_MG, 'r5/cbs/decoded/bf79f97a571f4f44645f7f5098d6134195d9f5f4.ebx', 'c477304deff73b66bb3a5e656e8cf9cc1bb7e39235e330f231fec1679c45adce', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_genericmessage_mh', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_genericmessage_mh', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_genericmessage_mh', _B_MG, 'r5/cbs/decoded/b4e43442d2cd0c61a88696e36568b0b2bf798a19.ebx', '14b759f20938c448b4070e719edde8d864c232662f7d491a8472f77cfe714050', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh', _B_MG, 'r5/cbs/decoded/658f364f652105b442a0d5460f41945b16d1e077.ebx', '83d6ad33421f7b417e4a7d68c99e17f0751f428b02bc96a0c938cc8f3be91a2c', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_darktabplate_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_darktabplate_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_darktabplate_cbs', _B_MG, 'r5/cbs/decoded/4085845bc7d39fde39f52d1694b7c3ccb9c700e0.ebx', '371521009ec1b13301b107c028cc85f150f410649252a73830ef6e9d8758c85d', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_fieldgoaltab_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_fieldgoaltab_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_fieldgoaltab_cbs', _B_MG, 'r5/cbs/decoded/959cfe6d21f1a45d241d9cb47c50fbcd69775ca1.ebx', '99a6b6c75e962ab0d0be25ea810dd3a779265c7f9ac9d405a9b30f2ba565fcb4', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_fieldgoaltabbackground_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_fieldgoaltabbackground_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_fieldgoaltabbackground_cbs', _B_MG, 'r5/cbs/decoded/930f4e0fa1b29a6922a19ce306f499b3b57c7ebc.ebx', '223354bd0588ad59d13c9f9f8e4d089b99a9b1e791c1cbea57f82db0928fbd2e', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_flagbarplate_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagbarplate_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagbarplate_cbs', _B_MG, 'r5/cbs/decoded/e85c9f8a9788bd5dc09364716eaf87cbe3326d80.ebx', 'ab95221ecb692c0da0c92f3df9f31934ff5e0763cec098b0a3e527690d2a677a', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_nodowndistancebarplate_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_nodowndistancebarplate_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_nodowndistancebarplate_cbs', _B_MG, 'r5/cbs/decoded/62c4ea227b15f0187d1d580948f4850acdc89972.ebx', '9ff8bc49e6bf3088bf010790971d4828c8c93c2c250554baff17ae3e06953b03', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_playerheadshots_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerheadshots_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerheadshots_cbs', _B_MG, 'r5/cbs/decoded/094afe01cbef1c98f0bdbbf7356f228f29213dc7.ebx', '8be145dfeb439f04843544ce85f97308ad996b2ea2f33e9d5862a4546d9e46c9', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_playerstatssideplate_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerstatssideplate_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerstatssideplate_cbs', _B_MG, 'r5/cbs/decoded/5d9969ccbe5471ae026e6306a2cb0279053dd9a4.ebx', 'dc91d1015dfb7253e07a722b10668279b14f09bbf7cf897403190e25c18c4ca6', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_teamtabplate_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamtabplate_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamtabplate_cbs', _B_MG, 'r5/cbs/decoded/b59b3fef7c60b2227dbf27d3423f187b9f086aaf.ebx', '818f868c739d18ff9e10f76d05eb3ba6d51a555d50b32619960048242ef6f643', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_teamvsteamtabplate_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamvsteamtabplate_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamvsteamtabplate_cbs', _B_MG, 'r5/cbs/decoded/9f9e82ea7a3f83461cbb347eeed4051827062f95.ebx', '9007da61d60a6dea86c2c59aac36b6155c20cf9bb843cc010c903fddf8b79098', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_mh_tickerbridge_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_tickerbridge_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_tickerbridge_cbs', _B_MG, 'r5/cbs/decoded/955ee986afd193f74c182455a34480c69e6c9b52.ebx', '7c331104c1da458fdea3d961d5c13ffa17c2feb929fc5b750cd2c611aa2dd6b0', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_playclock_mh_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_playclock_mh_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_playclock_mh_cbs', _B_MG, 'r5/cbs/decoded/7f71554a6e278eb609ebc1e417467555a2f10fa5.ebx', '3838ecb7b91581c1a238a03e9ad08994f81a8601e46d972207db2dd8a3d19b96', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_playerstats_mh', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_playerstats_mh', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_playerstats_mh', _B_MG, 'r5/cbs/decoded/0e6f8344d4e12c15e809a45949653deaa59508c3.ebx', 'b9743353799dcc731cf62b652dd179de16cca841bfe1a82c9e4c6929afc609d1', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_playerstats_mh_home', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_playerstats_mh_home', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_playerstats_mh_home', _B_MG, 'r5/cbs/decoded/a084ff998b53206a3a2eb769c365023594b47ca1.ebx', '74757b78776f73561b87738780f1c519764541ef548dfb2d391d0f534efc9f90', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_quarterandclock_mh_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_quarterandclock_mh_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_quarterandclock_mh_cbs', _B_MG, 'r5/cbs/decoded/b4ebc1b7a5d3afbb5df1afee5f4b4999c7fd9840.ebx', '5a7ddfcd070bbc8ef0a735dacc6849e16717489e001bf75687b9aca50a81b0b7', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_teamdownstats_mh', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_teamdownstats_mh', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_teamdownstats_mh', _B_MG, 'r5/cbs/decoded/347b843ce0ca9c52e42ae8f747f4efaf896b0f0d.ebx', '0c79cdd1ab2abc34c7545341e9a3c702a9c1130b8717e2ff55ab7601a8692555', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_teamscore_mh_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_teamscore_mh_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_teamscore_mh_cbs', _B_MG, 'r5/cbs/decoded/5dcc557a315e62d6c2a26783b09e934cac14c069.ebx', 'cf2befca60ea3b0f132eab93079478362b3ce0a334f31ca652390cf0129d5f51', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_teamvsteamstats_mh', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_teamvsteamstats_mh', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_teamvsteamstats_mh', _B_MG, 'r5/cbs/decoded/27589f41c1751ea1ae76f5d64749d9e0186de53d.ebx', 'f13e0fb6fa3e57bf9da9770e049792b4a861af205dc8156b2d41588516064436', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.cloned.scorehud_timeout_widget_mh_cbs', 'cbs', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_timeout_widget_mh_cbs', 'mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_timeout_widget_mh_cbs', _B_MG, 'r5/cbs/decoded/41ae006276c84a9ecde52a10b7d461d5f777829c.ebx', '09e39774db11d020ae06082d9e5d7c4ff49921f620d62b473940b1a29f629a94', None, None, 'cloned', {'closure': 'hud_selective', 'has_res': False, 'has_chunk': False}),
    ('cbs.hud_selective.font.cbsbold_cbs', 'cbs', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'content/ui/fonts/cbsbold_cbs', _B_FC, 'r5/cbs/decoded/3b81024ca9a391ef28ca0a22e5691147ae946bdf.bin', '7529e49df38d29c9e17c376626157f9981c3d0800bf4ab15dbae985697da1781', 'content/ui/fonts/cbsbold_cbs', 'Mu_CBS_cbsbold_cbs', 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': False, 'res_type': 104436933, 'ebx_payload_rel': 'r5/cbs/decoded/0468e3f671255c6ced32d06f78adae69174a5e2b.ebx'}),
    ('cbs.hud_selective.font.cbsboldcaps_cbs', 'cbs', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'content/ui/fonts/cbsboldcaps_cbs', _B_FC, 'r5/cbs/decoded/c9d7ab19f2d951462c568fc6a38af6b5c5beef71.bin', '026ce17b6ea6d1cb845f3e4689978947acd59ce5a1138904636237cfaa769d79', 'content/ui/fonts/cbsboldcaps_cbs', 'Mu_CBS_cbsboldcaps_cbs', 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': False, 'res_type': 104436933, 'ebx_payload_rel': 'r5/cbs/decoded/117336814860679a34afee8270cd6ab9353d24c5.ebx'}),
    ('cbs.hud_selective.font.cbsclock_cbs', 'cbs', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'content/ui/fonts/cbsclock_cbs', _B_FC, 'r5/cbs/decoded/09499cf3607a9e02ce4cabea9d6cb4f5802946d5.bin', '32ab2c716a9bc6f8fe03a91afa613b09877f17a9cf86910e3898b9ae9bdff8c5', 'content/ui/fonts/cbsclock_cbs', 'Mu_CBS_cbsclock_cbs', 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': False, 'res_type': 104436933, 'ebx_payload_rel': 'r5/cbs/decoded/ff47e2511edf6f1a97b8fff9f1e2cacbe4e3b0b3.ebx'}),
    ('cbs.hud_selective.font.cbsmedium_cbs', 'cbs', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'content/ui/fonts/cbsmedium_cbs', _B_FC, 'r5/cbs/decoded/ac9e36d4ddc3f4ba0deac83b0b2b13850434a643.bin', '05f8405000502a4186cbba8c17672581720a7afbc272e45d3521be337afefa9c', 'content/ui/fonts/cbsmedium_cbs', 'Mu_CBS_cbsmedium_cbs', 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': False, 'res_type': 104436933, 'ebx_payload_rel': 'r5/cbs/decoded/ca54c6085649b08ea80ac4268ce4d9c9c4d6a9fb.ebx'}),
    ('cbs.hud_selective.font.cbssemibold_cbs', 'cbs', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'content/ui/fonts/cbssemibold_cbs', _B_FC, 'r5/cbs/decoded/46336bf167c1f9c6a636b7634036dd52a3723670.bin', '57ede19300004c08a7f30cadc1d0b74b9cc085503efc20d83ca2cc82be6aaf7c', 'content/ui/fonts/cbssemibold_cbs', 'Mu_CBS_cbssemibold_cbs', 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': False, 'res_type': 104436933, 'ebx_payload_rel': 'r5/cbs/decoded/a9abce7046c947a5d4a41da631c1ddca918512b2.ebx'}),
    ('cbs.hud_selective.tex.scorehud_mh_darktab_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_darktab_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_darktab_cbs', _B_MG, 'r5/cbs/decoded/3a8a01b73a4825a58159beb8bb7fa8edbfbb6c45.bin', '9a8acb3fc5f2f05f0860809b0166588ad481c33185f65c6d789964c86ac79f6f', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_darktab_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': '4db132e3-a929-4c27-841c-62d261a13e01', 'res_payload_rel': 'r5/cbs/decoded/33beb84200eab88e36488ba9c201f027f18d8be0.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_flagbargloss_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagbargloss_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagbargloss_cbs', _B_MG, 'r5/cbs/decoded/320f0cc94f01d66b74aa6472a17a66efdb066ca1.bin', '30f62322150681f606a75bacd39819ede54a1e5ba29f49ae31b25f86b6b5fb93', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagbargloss_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': '9fc8d673-9287-4077-abcb-11ab3af3d157', 'res_payload_rel': 'r5/cbs/decoded/a5747f29bf39ee2de9594a1fd60d889eb5e86497.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_flaggloweraser_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flaggloweraser_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flaggloweraser_cbs', _B_MG, 'r5/cbs/decoded/a35312eda33bd60dde71820d0b550cd8f229f114.bin', '1ddef2ccdb1f419cac1c675c709b47fcd0567c18ce06a89b0f2df07c2a530122', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flaggloweraser_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': 'ea40e28f-ea6f-4f5e-b744-d13e8bbca5e5', 'res_payload_rel': 'r5/cbs/decoded/56be725fcec0a3ba6050b84e9d64f282f0daaeb2.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_flagglowhexagon_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagglowhexagon_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagglowhexagon_cbs', _B_MG, 'r5/cbs/decoded/cad856acbf4dd057fe872aeb8e98790ee8c53d3e.bin', '4445d4ea4a7e781bd1b863e1b9e3adafc419eb100d297403b8ad8cd9390ddabf', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagglowhexagon_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': 'f749a1a6-5fd3-4380-85a5-04f3c4ee7975', 'res_payload_rel': 'r5/cbs/decoded/9fda024995541863123cff4ef3a26d01b1f00fd0.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_flatwhiteplate_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flatwhiteplate_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flatwhiteplate_cbs', _B_MG, 'r5/cbs/decoded/303cefa24cac3477f439fbbee435eb6c1eb922a6.bin', 'dd12c780e262677d4439279b85c6ade85bc1eefa11f8a2f7b5e2b956f9911635', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flatwhiteplate_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': '1564ab57-888e-4724-ab37-9f80cda60735', 'res_payload_rel': 'r5/cbs/decoded/390d4977b698a349e3383095b6edd52065a19ca9.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_kickoffentryeyenegative_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyenegative_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyenegative_cbs', _B_MG, 'r5/cbs/decoded/f0c132b429cefa12045168cab825adac4fb325a5.bin', '835b4bc56711765d092834e8510523f5e3ddc165cc02d35e1cb200e4e9fb510b', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyenegative_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': '4a0f2e31-d261-4e86-9c83-abc8daf8f319', 'res_payload_rel': 'r5/cbs/decoded/abb34de71ffeec7c0600d05664c3c43b6c863255.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_kickoffentryeyepositive_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyepositive_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyepositive_cbs', _B_MG, 'r5/cbs/decoded/00ec4742c8e57025cf4b79926030c6a3a026a263.bin', '654f2775213c8a24e4eb4af24865aedab5f8d3b147cb9ad1e1255c65add905ed', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyepositive_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': '11b73c8a-ecf0-49f6-b51a-7fddd4fa40d3', 'res_payload_rel': 'r5/cbs/decoded/7ad0bea501784f370960c1d53cbdbe81dfcf3deb.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_nodowndistancewordmark_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_nodowndistancewordmark_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_nodowndistancewordmark_cbs', _B_MG, 'r5/cbs/decoded/3eaeba51169c65bdf393e9f5fb93dfb5cafa39a6.bin', 'baf3461bfb210532062f41a0d66d2af2b05e6fe2519e3abceca224a65463108c', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_nodowndistancewordmark_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': 'ba4566d2-9b6f-4ec4-8895-808cd7a08f5b', 'res_payload_rel': 'r5/cbs/decoded/a97529eb8a065ed360b71bbb33769893580fd205.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_playclockbox_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playclockbox_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playclockbox_cbs', _B_MG, 'r5/cbs/decoded/ab434e92777ba1e4965bb2f4664d4eaec640e4b7.bin', '1778ac1cdc2b8542ce4cff0e097e5ca390253c521af77ae153c3247d5c445b8f', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playclockbox_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': '71b6ede7-6b8f-48e9-863b-8fe76b0afce3', 'res_payload_rel': 'r5/cbs/decoded/4062307579a38ee36ef362de00bf33c630b8c4cd.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_playerstatspanel_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerstatspanel_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerstatspanel_cbs', _B_MG, 'r5/cbs/decoded/64ad52a69634fe0fc4f064a13ff20131c1a441ba.bin', '3e8a7b24bbf41e2974e4b01fe190c13c0b78022d072e0bd22a49798fd2e061e7', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerstatspanel_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': '4d820028-640b-47ed-991e-eb11514ac49b', 'res_payload_rel': 'r5/cbs/decoded/f65449c89378d514d50ae4a9d597be3044a7d357.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_scorebargloss_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_scorebargloss_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_scorebargloss_cbs', _B_MG, 'r5/cbs/decoded/bd82b2ad9b86c497017feb9ea6475597c1e0f355.bin', '69f8e7b02d26166b111bfee8108b5b6b845771d6aa75ae4ae6b701cfc13197a8', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_scorebargloss_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': '6a3df78a-b160-47a9-9586-0c2d1b5e7dff', 'res_payload_rel': 'r5/cbs/decoded/e9dd0ceb267a742ef1caeb5f3697d46f5121f36b.bin'}),
    ('cbs.hud_selective.tex.scorehud_mh_teamtab_cbs', 'cbs', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamtab_cbs', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamtab_cbs', _B_MG, 'r5/cbs/decoded/966437215e1efe0600a067bf1a09672b3ca7d956.bin', '2f019cda638b46b207f50ff33b9a3552a959b2fc8270ae8368597b97d6b473c6', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamtab_cbs', None, 'original_identity', {'closure': 'hud_selective', 'has_res': True, 'has_chunk': True, 'res_type': 1809719482, 'chunk_guid': 'fe9fb51f-a1a8-41e4-9d2f-848203459ba5', 'res_payload_rel': 'r5/cbs/decoded/518e518e36a9c95d9f11195ea5593ca248583a34.bin'}),
    ('cbs.omission.nordtmedium_uppercase_mh_fs_cbs_downdistance', 'cbs', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nordtmedium_uppercase_mh_fs_cbs_downdistance', 'mu/presentation/cbs/fontstyles/nordtmedium_uppercase_mh_fs_cbs_downdistance', _B_MG, 'r5/cbs/decoded/a9ea1c9b53fb99cd60c34c19a64a3ea703e3eb22.ebx', 'e4e3fb72f4cf8c40289e97bf39df69bfd3624a5002ea7d9717a914a7af36bcea', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.nordtmedium_uppercase_mh_fs_cbs_quarter', 'cbs', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nordtmedium_uppercase_mh_fs_cbs_quarter', 'mu/presentation/cbs/fontstyles/nordtmedium_uppercase_mh_fs_cbs_quarter', _B_MG, 'r5/cbs/decoded/ab722d040c8e1ab567a8f2b13a5fb2788ea3f4ab.ebx', '31966a091504e19efa36f7c2c229b4d43fe2c7925fa9d250b2bdcb0e3d4d7a05', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.bottomlineticker_cbs', 'cbs', 'ticker', 'ebx_clone', 'content/ui/bottomlineticker/bottomlineticker_cbs', 'mu/presentation/cbs/ticker/bottomlineticker_cbs', _B_MG, 'r5/cbs/decoded/65d3d81bdd52380714ac483234dd1544ba19486a.ebx', '5f24dc6a749010e981daae6b573af483de1dc1c43b28ec3f6c1c8510993c6c4a', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.bottomlineticker_supersimobserver_shared', 'cbs', 'ticker', 'ebx_clone', 'content/ui/bottomlineticker/logic/bottomlineticker_supersimobserver_shared', 'mu/presentation/cbs/ticker/bottomlineticker_supersimobserver_shared', _B_MG, 'r5/cbs/decoded/6cf8b40e39248e84d5bbbacb9ce64123b9deaae0.ebx', '4658122aff53759ac74e0414372beab4a492e479124ba1943cd1b7aaa5c4ab5e', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.bottomlineticker_alert_cbs', 'cbs', 'ticker', 'ebx_clone', 'content/ui/bottomlineticker/widgets/bottomlineticker_alert_cbs', 'mu/presentation/cbs/ticker/bottomlineticker_alert_cbs', _B_MG, 'r5/cbs/decoded/db9fb7523092c65711c344eb53cc5b6f18deb82e.ebx', '4a631ed2e6c72067d836c01d9d584aca3bad6a97b1eed2b252657a06866db6ed', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.bottomlineticker_gamewidget_cbs', 'cbs', 'ticker', 'ebx_clone', 'content/ui/bottomlineticker/widgets/bottomlineticker_gamewidget_cbs', 'mu/presentation/cbs/ticker/bottomlineticker_gamewidget_cbs', _B_MG, 'r5/cbs/decoded/ee1cfbe52bacdf57073776ae35da0043a5d7e98e.ebx', 'b4aa0a9cca0b64c7dbbe2f2b1fc03eb04938898de9c6b24f64d55e367d7fc9f7', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.bottomlineticker_teamwidget_cbs', 'cbs', 'ticker', 'ebx_clone', 'content/ui/bottomlineticker/widgets/bottomlineticker_teamwidget_cbs', 'mu/presentation/cbs/ticker/bottomlineticker_teamwidget_cbs', _B_MG, 'r5/cbs/decoded/3e5484d58211f8d80c1bf648aea7553786e53ebe.ebx', 'fc26a1b55795cecde0e8ea11b9850c5cfe01bef6d0a65347bafb97c80e1b825c', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.bottomlineticker_timewidget_cbs', 'cbs', 'ticker', 'ebx_clone', 'content/ui/bottomlineticker/widgets/bottomlineticker_timewidget_cbs', 'mu/presentation/cbs/ticker/bottomlineticker_timewidget_cbs', _B_MG, 'r5/cbs/decoded/8d3f3146bdac2a822b7ceea5b3ea5c8eb5f918e0.ebx', '7fcd300c037893d12a7385c1abf176f2d76f8e99bf09f38a25c471f4c580a9a9', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.genericnflnameplatewidget_mh', 'cbs', 'banner', 'ebx_clone', 'presentation/banners/screens/maddenhero/genericnflnameplatewidget_mh', 'mu/presentation/cbs/banners/genericnflnameplatewidget_mh', _B_MG, 'r5/cbs/decoded/4f69405625a3f34eee58fba896b69c9212b8198e.ebx', 'f58f43f7a5982aff954c82edc9c3178727cfc6cce4c010aaa8cbd8bd0d741fbc', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.mvpbannerwidget_mh', 'cbs', 'banner', 'ebx_clone', 'presentation/banners/screens/maddenhero/mvpbannerwidget_mh', 'mu/presentation/cbs/banners/mvpbannerwidget_mh', _B_MG, 'r5/cbs/decoded/110bbf8092add77afb6b38d3ceaa15266a9dbf5c.ebx', '08fccd2542d2bbf713519058244fa5fb0b5328376a7ead49fcf5dcf278a7cdd0', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.playerbannerwidget_mh', 'cbs', 'banner', 'ebx_clone', 'presentation/banners/screens/maddenhero/playerbannerwidget_mh', 'mu/presentation/cbs/banners/playerbannerwidget_mh', _B_MG, 'r5/cbs/decoded/b5df9cb83d7695918607ac426728fdece872c7b3.ebx', '6a17db920d1a11252d76370e8022f70d46fd3bab25060bf09328c9090459df8f', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.playerrecordbrokenbannerwidget_mh', 'cbs', 'banner', 'ebx_clone', 'presentation/banners/screens/maddenhero/playerrecordbrokenbannerwidget_mh', 'mu/presentation/cbs/banners/playerrecordbrokenbannerwidget_mh', _B_MG, 'r5/cbs/decoded/9bb7da221e0b27d00a4ad457ba87278e41b826dc.ebx', '54252198ca76ace3da0b9a71dbb5b87c0a25bd9d45282f0704684ddd3cf63978', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.scorehud_mh_tickerscorebox_cbs', 'cbs', 'ticker', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_tickerscorebox_cbs', 'mu/presentation/cbs/ticker/scorehud_mh_tickerscorebox_cbs', _B_MG, 'r5/cbs/decoded/e5b9ab1002930d58afe1092d9fa8757ef4ca7590.ebx', 'b21a10f6e577c08151940611deacd2cb309dce8cd8c7a5ca8418b81a0a352ce8', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.championship_corner_cbs', 'cbs', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/championship_corner_cbs', 'mu/presentation/cbs/corners/championship_corner_cbs', _B_MG, 'r5/cbs/decoded/1681925e0b8eea2f7526af737a4dd91025a2f3b0.ebx', 'c0793fdae07849bb640dba4adc6adee74a6d9c35d6cfe2cb513e77744d5115d9', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.divisional_corner_cbs', 'cbs', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/divisional_corner_cbs', 'mu/presentation/cbs/corners/divisional_corner_cbs', _B_MG, 'r5/cbs/decoded/866162c15b87ecaf57548527bfe185209f662d27.ebx', '922e73916b0468b026364bf34bc26352ad463227ff1d6ec75d7f6bfaa160df8e', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.omission.wildcard_corner_cbs', 'cbs', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/wildcard_corner_cbs', 'mu/presentation/cbs/corners/wildcard_corner_cbs', _B_MG, 'r5/cbs/decoded/833db4b719cd64c371ace8a5d6336ed6c79fe915.ebx', '8b0bf9b1f6d440abf45bf7d96b002b085232b0ec59d972620563d67295b2560d', None, None, 'cloned', {'closure': 'cbs_v029_omissions'}),
    ('cbs.watermark.widget', 'cbs', 'watermark', 'ebx_clone', 'presentation/banners/screens/maddenhero/networkbugwatermarkbannerwidget_mh', 'mu/presentation/cbs/watermark/networkbugwatermarkbannerwidget_cbs', _B_WM, 'r5/cbs/decoded/f1de56c755a3b5f6df9129346123c0310557f867.ebx', '69db45794e10c1eb4d66ba44293cd40b9a9d8bb042b7af23e5f38a5645e0bb7a', None, None, 'cloned', None),
    ('cbs.watermark.logo', 'cbs', 'watermark', 'texture_clone', 'presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1', 'mu/presentation/cbs/watermark/easportslogo_cbs', _B_WM, 'r5/cbs/decoded/d22e6590a428945ecf01ab17cf784eb99b543f98.bin', '1fcb1ec87e75ac0eec5de84a9d8d57fd184ba016cf400af87b031db7c4a88ba1', 'mu/presentation/cbs/watermark/easportslogo_cbs', None, 'cloned', {'chunk_guid': '0aa3d747-4850-49eb-b261-f89a85efd6df', 'res_payload_rel': 'r5/cbs/decoded/6b165395ad44c4b133335cb3b6699f272526bbaf.bin'}),
    ('fox.scorebug.scorehud_mh_fox', 'fox', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh', 'mu/presentation/fox/scorehud/scorehud_mh_fox', _B_MG, 'r5/fox/decoded/00eeb1cf06619b37a26dc94aa3c9f29b630f5fff.ebx', 'c06385b42c661b5d0d53c2f4f554175bbd6dcb972b43d2e7e355480ffc2525fc', None, None, 'cloned', None),
    ('fox.scorebug.scorehud_quarterandclock_mh_fox', 'fox', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_quarterandclock_mh_fox', 'mu/presentation/fox/scorehud/scorehud_quarterandclock_mh_fox', _B_MG, 'r5/fox/decoded/688270f0e1784fc60e0710ce0c2ca82045bcc86d.ebx', '12ae6a65144c3dc581189a7aba59b27f2275fe7d11e2fb88630d45aa0e3c886a', None, None, 'cloned', None),
    ('fox.scorebug.scorehud_mh_bottomfade_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_bottomfade_fox', 'mu/presentation/fox/scorebug/scorehud_mh_bottomfade_fox', _B_MG, 'r5/fox/decoded/6b0e4b117b0595108cf69d9a5aa0d718aace7310.bin', '5ad4b0da0ea3db11e2582bcea452f51a9c8f26bcb536dc1db044f75476167aa7', 'mu/presentation/fox/scorebug/scorehud_mh_bottomfade_fox', None, 'cloned', {'chunk_guid': '58778016-0c75-4782-8c24-f8afaacace57', 'res_payload_rel': 'r5/fox/decoded/7d207a6615aea699d4f43d2fd23ca64ad368597f.bin'}),
    ('fox.scorebug.scorehud_mh_downbackgroundunused_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_downbackgroundunused_fox', 'mu/presentation/fox/scorebug/scorehud_mh_downbackgroundunused_fox', _B_MG, 'r5/fox/decoded/716c4a27c05727dff5e12a08676f170b4721ffb6.bin', 'c866d2912da6e9a0ad4c38d1613eabd601ffa351f65798fddd9987e992248ab2', 'mu/presentation/fox/scorebug/scorehud_mh_downbackgroundunused_fox', None, 'cloned', {'chunk_guid': '57ffd39f-34b6-4e89-572f-6f24da7aa3bf', 'res_payload_rel': 'r5/fox/decoded/2cf09dac5feb90ac158f00b69c2b84536a058879.bin'}),
    ('fox.scorebug.scorehud_mh_flagbox_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagbox_fox', 'mu/presentation/fox/scorebug/scorehud_mh_flagbox_fox', _B_MG, 'r5/fox/decoded/77ac0a8d14711f49cf9f9b3ae9982e536e69b9cf.bin', 'de52cddf0f9eacdd922c963b80e5399232b9780a8f333dc722d4195feff6441e', 'mu/presentation/fox/scorebug/scorehud_mh_flagbox_fox', None, 'cloned', {'chunk_guid': '8d67e639-3742-45cc-b24a-d55def922fd1', 'res_payload_rel': 'r5/fox/decoded/bfc3e4bbce8fe80cd8e2803b8f811e790fa28c6c.bin'}),
    ('fox.scorebug.scorehud_mh_flagchevronleft_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagchevronleft_fox', 'mu/presentation/fox/scorebug/scorehud_mh_flagchevronleft_fox', _B_MG, 'r5/fox/decoded/d14151bbe3e37a679c39655b40e6ca8e40435b22.bin', 'd007c1058646809cba03e3e8e1c87688e0a6987b978e484a89f470614f6b4d56', 'mu/presentation/fox/scorebug/scorehud_mh_flagchevronleft_fox', None, 'cloned', {'chunk_guid': '650dec97-8725-4d44-88b3-bb0dff7038c7', 'res_payload_rel': 'r5/fox/decoded/40ccf74e80db822ed2e96d82818385c1ece8b2fa.bin'}),
    ('fox.scorebug.scorehud_mh_flagchevronright_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagchevronright_fox', 'mu/presentation/fox/scorebug/scorehud_mh_flagchevronright_fox', _B_MG, 'r5/fox/decoded/2d9305244e4002022ab832c9892335779664c6ce.bin', '5afb051aa5912289594d38b8aecd9883fbd90a2acb0734ef66d094856be4e4a9', 'mu/presentation/fox/scorebug/scorehud_mh_flagchevronright_fox', None, 'cloned', {'chunk_guid': 'b635cb75-f8cd-4ee6-b4da-4a0e499a8a6b', 'res_payload_rel': 'r5/fox/decoded/15920779c50dcee2fb019042767378e6d2c986d5.bin'}),
    ('fox.scorebug.scorehud_mh_flaghexagon_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flaghexagon_fox', 'mu/presentation/fox/scorebug/scorehud_mh_flaghexagon_fox', _B_MG, 'r5/fox/decoded/0296c0b53a1b07f78fb63ffb8091b3135a09194c.bin', '9aa3363539c003fe44482f64fcf9fa54fc4ebaccb037d33447d9276241805fa6', 'mu/presentation/fox/scorebug/scorehud_mh_flaghexagon_fox', None, 'cloned', {'chunk_guid': '8068e85e-d39e-45ef-954c-f700d11c38eb', 'res_payload_rel': 'r5/fox/decoded/7be039c135716eb0cbd53513674f99c6956a3071.bin'}),
    ('fox.scorebug.scorehud_mh_scoredigitgradient_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_scoredigitgradient_fox', 'mu/presentation/fox/scorebug/scorehud_mh_scoredigitgradient_fox', _B_MG, 'r5/fox/decoded/58933517ef34ab741acc051d518b9d42a8d0e592.bin', '2a941ac0144929f0327e21f0bd23822d37c41339c7bd6d8d187861d1f92e73f0', 'mu/presentation/fox/scorebug/scorehud_mh_scoredigitgradient_fox', None, 'cloned', {'chunk_guid': '81ce6133-8d7d-4524-aeea-e8af934745c1', 'res_payload_rel': 'r5/fox/decoded/c5fdbdd0bd61f20a020c5c333da437b2f2242095.bin'}),
    ('fox.scorebug.scorehud_mh_timeoutpip_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_timeoutpip_fox', 'mu/presentation/fox/scorebug/scorehud_mh_timeoutpip_fox', _B_MG, 'r5/fox/decoded/30897339ac2156503ac3effff4abbb02faab8816.bin', '83aca327a4363a7f486a38ab96e47f6fed002eb7abf543b93ea3388c504175f4', 'mu/presentation/fox/scorebug/scorehud_mh_timeoutpip_fox', None, 'cloned', {'chunk_guid': '90ba698e-073f-474e-b76d-86ea44edf62b', 'res_payload_rel': 'r5/fox/decoded/7155385a84104098c0e24f9c0d5a8e8ee7d48a06.bin'}),
    ('fox.scorebug.scorehud_mh_timeoutpipused_fox', 'fox', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_timeoutpipused_fox', 'mu/presentation/fox/scorebug/scorehud_mh_timeoutpipused_fox', _B_MG, 'r5/fox/decoded/faa2dfd448a526f1c0d8ff9fca8a324dd64a170c.bin', '169e3946f212f46b06594d20f5cd9e4c2872495ec8d2c529adb390b0adb9f8fe', 'mu/presentation/fox/scorebug/scorehud_mh_timeoutpipused_fox', None, 'cloned', {'chunk_guid': '4aa66c90-3506-4f58-9810-6ef89cd4340b', 'res_payload_rel': 'r5/fox/decoded/3f1f73e25a22f2b693a10243e7ce9837a9fadaf1.bin'}),
    ('fox.quarter_card.championship_corner_fox', 'fox', 'quarter_card', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/championship_corner_fox', 'mu/presentation/fox/quarter_card/championship_corner_fox', _B_MG, 'r5/fox/decoded/22b6b61431fd0e3b42d3876e7bb843f091fef78f.bin', 'bc40d161d6980c33a8a4bd99e5fbdebd58b6338a4c79c2c869de88844025b4c8', 'mu/presentation/fox/quarter_card/championship_corner_fox', None, 'cloned', {'chunk_guid': 'a5d641c7-3820-4f5c-a14b-c833cdaebd7b', 'res_payload_rel': 'r5/fox/decoded/78d9ffd98643a5bd79f6fc86d5172b47c7b330c1.bin'}),
    ('fox.quarter_card.divisional_corner_fox', 'fox', 'quarter_card', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/divisional_corner_fox', 'mu/presentation/fox/quarter_card/divisional_corner_fox', _B_MG, 'r5/fox/decoded/11fb2120fce04f3efbd05e9cdd930b43b50f5ab6.bin', '935a0998f927175abe1e4eb0dc960e3363df5e2de63cd41558ff00bed3f793fa', 'mu/presentation/fox/quarter_card/divisional_corner_fox', None, 'cloned', {'chunk_guid': '3eab780e-0458-47d2-bc95-43e8d5b9d50f', 'res_payload_rel': 'r5/fox/decoded/505cf71a394a1f7e772b2f1e20e2a1a853283535.bin'}),
    ('fox.quarter_card.wildcard_corner_fox', 'fox', 'quarter_card', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/wildcard_corner_fox', 'mu/presentation/fox/quarter_card/wildcard_corner_fox', _B_MG, 'r5/fox/decoded/8b379c8a7bc8ec8a7ac52b679ca38a4fe5df39eb.bin', '5e4b38f77b2ee898767dbdbfe213a74867e499ff37fdd9ea54feb1deaccfb944', 'mu/presentation/fox/quarter_card/wildcard_corner_fox', None, 'cloned', {'chunk_guid': '3b0c2d89-7523-459c-a957-61d70cef7985', 'res_payload_rel': 'r5/fox/decoded/b2130c66f1bfda8bc35e47dce0041ea3340b0a7c.bin'}),
    ('fox.watermark.widget', 'fox', 'watermark', 'ebx_clone', 'presentation/banners/screens/maddenhero/networkbugwatermarkbannerwidget_mh', 'mu/presentation/fox/watermark/networkbugwatermarkbannerwidget_fox', _B_WM, 'r5/fox/decoded/f0529daec62532bcbde82997bde3009da7d586b6.ebx', 'c32c86bb4a80a8d16bc946d8bb54e80566d8b06807602b4fe43c0a3c1a51f21b', None, None, 'cloned', None),
    ('fox.watermark.logo', 'fox', 'watermark', 'texture_import', 'presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1', 'mu/presentation/fox/watermark/easportslogo_fox', _B_WM, 'r4/applied_assets/applied_fox_watermark.dds', '8b0fd5bd79a8de35379889f02aa7760a9d61b665b009279e5614d5e8ba7bc65e', 'mu/presentation/fox/watermark/easportslogo_fox', None, 'cloned', None),
    ('fox.font.a2recordgothicxb_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/a2recordgothicxb_fox', _B_FC, 'r5/fox/decoded/41ba56c82ceea742f79294e43138a5152b5217bd.bin', '71fa1694c13761160d15fb7999aa379e286f380a649d30b7f5576bdf851842e2', 'mu/presentation/fox/fonts/a2recordgothicxb_fox', 'Mu_FOX_a2recordgothicxb_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxbold629_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxbold629_fox', _B_FC, 'r5/fox/decoded/64efa41ee3498401075ef37a4a204a0fa7c2a3fb.bin', '70f7316586bbd41878ca13476b3cc0e5163716d86afa82bc53a480766fb62b31', 'mu/presentation/fox/fonts/foxbold629_fox', 'Mu_FOX_foxbold629_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxbold629clock_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxbold629clock_fox', _B_FC, 'r5/fox/decoded/badde7a64e93e6f4dbb3cd463f49ee23958ffefd.bin', '5ac2fa8cbf5dc8ff997907136426b2836fec38a2c4238ca061f3a958b90759df', 'mu/presentation/fox/fonts/foxbold629clock_fox', 'Mu_FOX_foxbold629clock_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxbold_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxbold_fox', _B_FC, 'r5/fox/decoded/1a29e5f8806a05f5a82e843ab501073ac90d8e2d.bin', '1099b8aaa2356abe91769e2509aa7eb43128ea64c8e353ea4ba56b0029d68259', 'mu/presentation/fox/fonts/foxbold_fox', 'Mu_FOX_foxbold_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxclock_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxclock_fox', _B_FC, 'r5/fox/decoded/c3844d0f3db0950b1812f9d8f392b46e786f2c4d.bin', 'e7a517141037fa06aae4a4bb174dcb1fcdc0dfcebfbf5649afe8c958643db2f4', 'mu/presentation/fox/fonts/foxclock_fox', 'Mu_FOX_foxclock_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxdown_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxdown_fox', _B_FC, 'r5/fox/decoded/f3e0d3f083460d884e5f9d6414785aa1e37a8be6.bin', '39818c08c02f5910148989930f1f763bcda1db55f6db655b11c5feb5b26a18f5', 'mu/presentation/fox/fonts/foxdown_fox', 'Mu_FOX_foxdown_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxheavy_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxheavy_fox', _B_FC, 'r5/fox/decoded/8cd49d3617736ecb31a4bc5e68aaffe8b2e3eb49.bin', 'ad554faed0aed72512a68cb7bbced1abdcd93e6b46f9515dfdce3613c30538e8', 'mu/presentation/fox/fonts/foxheavy_fox', 'Mu_FOX_foxheavy_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxitalic_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxitalic_fox', _B_FC, 'r5/fox/decoded/b953e533e136600ac4ced7c7096843f33c93fda2.bin', 'a11aa99e31fdfd4f0d4398aeb404068915236790e8f0fcb578510967a2576891', 'mu/presentation/fox/fonts/foxitalic_fox', 'Mu_FOX_foxitalic_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxquarter_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxquarter_fox', _B_FC, 'r5/fox/decoded/36d6e02c17eadb0a623fc9d52426164027a9e399.bin', '168b6e8093cb21b02c9d708e6cd391a40e8fc27ac20099d5bb3291c3eda141fe', 'mu/presentation/fox/fonts/foxquarter_fox', 'Mu_FOX_foxquarter_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxrecord_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxrecord_fox', _B_FC, 'r5/fox/decoded/89811e1412b7fca2caadd4c3d69ee35e00e46ad3.bin', '893f8b6fa206ea8bb17edf40312368408f3dea6932a90ef77e8e38f228bbfbc8', 'mu/presentation/fox/fonts/foxrecord_fox', 'Mu_FOX_foxrecord_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.foxscore_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/foxscore_fox', _B_FC, 'r5/fox/decoded/3733f270ea117427cf8123e0b3426dda754663ab.bin', '11531da1ade74d5429b489c1375827ff7ff7e97562123517dfa9435f169bd687', 'mu/presentation/fox/fonts/foxscore_fox', 'Mu_FOX_foxscore_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.font.hyperspaceracecondensedheavy_fox', 'fox', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/fox/fonts/hyperspaceracecondensedheavy_fox', _B_FC, 'r5/fox/decoded/32713a48529905fd48b4e349fdc342ac96e251bc.bin', 'c5d8c8da7de1e2cfe39a5fdf3f4e13b84a06e9fb3221eb2f1af2c57043555376', 'mu/presentation/fox/fonts/hyperspaceracecondensedheavy_fox', 'Mu_FOX_hyperspaceracecondensedheavy_fox', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('fox.fontstyle.a2recordgothicxb_uppercase_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/a2recordgothicxb_uppercase_mh_fs_fox', 'mu/presentation/fox/fontstyles/a2recordgothicxb_uppercase_mh_fs_fox', _B_MG, 'r5/fox/decoded/de48268981d256bc3ba24d8dbdf5af982e0d4afc.ebx', '4b315563f5bb9b5dd9571daf50fc1f02187ec9ccdd9e75df8f5c30e5f5d88266', None, None, 'cloned', None),
    ('fox.fontstyle.foxbold629_uppercase_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxbold629_uppercase_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxbold629_uppercase_mh_fs_fox', _B_MG, 'r5/fox/decoded/11ba99d6e34ec1eed87cf57a338d4ceb7d45afb0.ebx', '77d67bb06b2d76deb8a27225bb969e845f02b0c30c9a317cc26c2ebe150392f0', None, None, 'cloned', None),
    ('fox.fontstyle.foxbold629clock_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxbold629clock_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxbold629clock_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/e52e3044f5e6978db84363b37ea32b8a0d428471.ebx', '806731aeb973b66a9c00f63e8ae17a773c986a31553d0e7cf1fbfc28ae11b079', None, None, 'cloned', None),
    ('fox.fontstyle.foxbold_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxbold_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxbold_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/f581c9460ea7a354fd6397076429d6492e288e83.ebx', 'e746362011a89d3bb25740d52adae980c620722244c7948e6525d26b9e515ec5', None, None, 'cloned', None),
    ('fox.fontstyle.foxbold_uppercase_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxbold_uppercase_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxbold_uppercase_mh_fs_fox', _B_MG, 'r5/fox/decoded/7d7dfd4ed0e065272ed88ff2800defd65bc572c8.ebx', 'f028c3e24d1981e42311dfe07698c673e421efa41647777a88012eb6685d92ce', None, None, 'cloned', None),
    ('fox.fontstyle.foxclock_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxclock_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxclock_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/331275a33563cf45bd0ec66bae0e2543066986f0.ebx', '1e00fe02ef3753b455e01ceab4dd1566df88c9834a5bc0625650b8d068e8f83f', None, None, 'cloned', None),
    ('fox.fontstyle.foxdown_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxdown_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxdown_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/f31d514b4aa6a76b1068da2f72b9b79fe9c793cd.ebx', '046f20b521398831a401ff623fea85eee71756830eb89668b0d8de199442af92', None, None, 'cloned', None),
    ('fox.fontstyle.foxheavy_uppercase_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxheavy_uppercase_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxheavy_uppercase_mh_fs_fox', _B_MG, 'r5/fox/decoded/7f0442adf7c7848537ae1ce96a1ea7ebab71c763.ebx', '070ce0d49f9ff77ba15b623ce6b8934fc8da1ace122426a14a5c0aba4b575241', None, None, 'cloned', None),
    ('fox.fontstyle.foxitalic_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxitalic_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxitalic_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/970e0596f08432799cce754d6e631266b25d2d51.ebx', '3e3d1375a72ee5d945181200d0f82b9eb1c3aaf69bd093f364cf237d2bbb5340', None, None, 'cloned', None),
    ('fox.fontstyle.foxquarter_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxquarter_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxquarter_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/8765f698601808195bb6cc7d1d819e17b5c3f70b.ebx', 'f4550c573fc96863c4a2697d056f3eff914a62cddb1efc896816e83da018ba20', None, None, 'cloned', None),
    ('fox.fontstyle.foxrecord_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxrecord_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxrecord_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/4cadc1d7ca2f44e7e60bce5302668f886a8c9ef8.ebx', 'f54fdba7717bc8b087bbb1a64dbb3174896f330c2f6b9eaa9517d4f681a31046', None, None, 'cloned', None),
    ('fox.fontstyle.foxscore_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/foxscore_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/foxscore_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/ed596d2a2ea951e7ae7456264a27f9dfdf70eac6.ebx', '0b30ea0f7249a2bfc22c64646f7e06f42380067dbfb6a7cba8475071a795127d', None, None, 'cloned', None),
    ('fox.fontstyle.hyperspaceracecondensedheavy_mixed_mh_fs_fox', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/hyperspaceracecondensedheavy_mixed_mh_fs_fox', 'mu/presentation/fox/fontstyles/hyperspaceracecondensedheavy_mixed_mh_fs_fox', _B_MG, 'r5/fox/decoded/2ea1d3546440420b14547ad292dcefb1d82b2959.ebx', '5d503605774de752aeed03ad0269a9861a2bbd46588fbdcf9600523fb90943ce', None, None, 'cloned', None),
    ('fox.fontstyle.nordtextrabold_uppercase_mh_fs_fox_downdistance', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nordtextrabold_uppercase_mh_fs_fox_downdistance', 'mu/presentation/fox/fontstyles/nordtextrabold_uppercase_mh_fs_fox_downdistance', _B_MG, 'r5/fox/decoded/decdd5cd475a7056aa815a424a577a8ffcd50c60.ebx', '0a2aeecacaaad4331b3bb104a2d17ed15779ab705656a8801a072943a804a3c2', None, None, 'cloned', None),
    ('fox.fontstyle.nordtextrabold_uppercase_mh_fs_fox_quarter', 'fox', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nordtextrabold_uppercase_mh_fs_fox_quarter', 'mu/presentation/fox/fontstyles/nordtextrabold_uppercase_mh_fs_fox_quarter', _B_MG, 'r5/fox/decoded/b06f103b637831e58b61fd0715cc25df1b102397.ebx', 'c64b577f0923b16bb11baacd116586a26b9fc21e76c38c81e70d31cf7b4c05ba', None, None, 'cloned', None),
    ('tnf.font.tnfcell_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfcell_primevideo', _B_FC, 'r5/fox/decoded/c7b53687eb994e29c9cc75334cec22e0ad2a2ce9.bin', '83ff72560ec1930295addae800fdaab2ca29895ca5512eb81229570f4ab3dfa8', 'mu/presentation/tnf/fonts/tnfcell_primevideo', 'Mu_TNF_tnfcell_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneuealert_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneuealert_primevideo', _B_FC, 'r5/fox/decoded/75b20a8a3d65fd04086ca294bab141e7b9db4f45.bin', '0bac14d5ecf283dd16f8bde9defe84222ee4fbb4b0c66c712214b473db2c736b', 'mu/presentation/tnf/fonts/tnfneuealert_primevideo', 'Mu_TNF_tnfneuealert_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneueclock_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneueclock_primevideo', _B_FC, 'r5/fox/decoded/a89d4b6febdd7d90b46c84ae2f3deffbeae257ab.bin', 'a19003d2bf0fb99fef70bf2db140b30647beb4aaaecfb4577befcdb6d89e103c', 'mu/presentation/tnf/fonts/tnfneueclock_primevideo', 'Mu_TNF_tnfneueclock_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneuedown_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneuedown_primevideo', _B_FC, 'r5/fox/decoded/99591a86b78edabcc25b1dc32724eebed7e1a4d7.bin', '45b5fe9786ca18f95a8df33a55bfccc1c23ba24e11783b1103ec28114d4da1b3', 'mu/presentation/tnf/fonts/tnfneuedown_primevideo', 'Mu_TNF_tnfneuedown_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneueflag_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneueflag_primevideo', _B_FC, 'r5/fox/decoded/53979a1aea4c031efa277eb58bd15a6347d4d640.bin', '76eca28750bec7b1e7e8c4375370e57a16226d4a3431b0be705203b4f550a9b4', 'mu/presentation/tnf/fonts/tnfneueflag_primevideo', 'Mu_TNF_tnfneueflag_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneuelabel_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneuelabel_primevideo', _B_FC, 'r5/fox/decoded/d520eb5a53d9e7519fb9cc05e5b1d66274717537.bin', 'f80aff6266bfe5bc0c737f8672d2fb8f1f676db0da3e9e3b3dc05c7c65c44071', 'mu/presentation/tnf/fonts/tnfneuelabel_primevideo', 'Mu_TNF_tnfneuelabel_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneueplayclock_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneueplayclock_primevideo', _B_FC, 'r5/fox/decoded/a2c73c08855c320b689c34cea122329918f2948a.bin', 'efd167b9cf408af3639abf88d18795cf49772ca5b41d720311d1d98963de59ab', 'mu/presentation/tnf/fonts/tnfneueplayclock_primevideo', 'Mu_TNF_tnfneueplayclock_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneuequarter_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneuequarter_primevideo', _B_FC, 'r5/fox/decoded/5b68a1ff1be098e8cd93cd8c5b475207e106472e.bin', '7f8715de9ec324fe7a3cc643fd529ebdf19bf4bcbb1d2565953df0d564a7a8bb', 'mu/presentation/tnf/fonts/tnfneuequarter_primevideo', 'Mu_TNF_tnfneuequarter_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneuerecord_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneuerecord_primevideo', _B_FC, 'r5/fox/decoded/e09e24246fc584f4626718b8f741c0c81a853f83.bin', '453dfda063c4950b60251b55e69c40a0154f138e1fc775233b356d82b852faf7', 'mu/presentation/tnf/fonts/tnfneuerecord_primevideo', 'Mu_TNF_tnfneuerecord_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.font.tnfneuescore_primevideo', 'tnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/tnf/fonts/tnfneuescore_primevideo', _B_FC, 'r5/fox/decoded/c2cc36d9af3aba8c921fb72b2edfd74573b7cd67.bin', '0cbc313c710b5a9a82d93fbd4983a2959b1e8c390dc63bd18d551ea4c3798767', 'mu/presentation/tnf/fonts/tnfneuescore_primevideo', 'Mu_TNF_tnfneuescore_primevideo', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('tnf.fontstyle.nordtextrabold_mixed_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nordtextrabold_mixed_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/nordtextrabold_mixed_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/554e5ec39626e701ff5ae367a68cb98aebe75c5d.ebx', '4c2c3074bdeeb69f7ebb43c2e8557f024383e5564fc7b9e16e956d2024ce8de8', None, None, 'cloned', None),
    ('tnf.fontstyle.nordtextrabold_uppercase_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nordtextrabold_uppercase_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/nordtextrabold_uppercase_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/5d3065258032ec9cfa9d4b05a569d62c3728949d.ebx', 'aba459379e2ff53cae1c14685ba0a1e6490cfa51474251190684b504670b4e1f', None, None, 'cloned', None),
    ('tnf.fontstyle.nordtmedium_uppercase_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nordtmedium_uppercase_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/nordtmedium_uppercase_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/09ff18467b5926ed513f2291dc115ef2a8734bd1.ebx', '55c89ab54d957c7edd1cab1819a781dc3483757aa533321ed5eb3a7cf94ca94a', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfcell_mixed_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfcell_mixed_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfcell_mixed_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/2e26148bc69f7b4bc463692c7b7e778fdceab4f2.ebx', '5ca95b78e7f8e65d6f4617c705a505ea2b30114d6e1aab8a96f9fa267a6422da', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneuealert_uppercase_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneuealert_uppercase_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneuealert_uppercase_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/a9ab3da61634ed7d7ff008b2b4b63406d0714416.ebx', '2d02def731d3a0d7a15d4dbf9b0ae937573d45703cef88c52a8f2d85452e1b9b', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneueclock_mixed_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneueclock_mixed_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneueclock_mixed_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/7b1d2f3e3f403847cdbacc5ffd8b752d4e5bcdf7.ebx', '1b220d9884311a2c48b9f735025163d1ce9526a08e8274fde1acd21fe15d5829', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneuedown_mixed_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneuedown_mixed_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneuedown_mixed_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/799d0fd7d7c66ca3d7272905b852659f3030bc09.ebx', 'cfbbbd4ab29f4ec43c6b676031d0bbe60ef47cc0e3d4b1f0d2ff6c28465e36ab', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneueflag_uppercase_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneueflag_uppercase_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneueflag_uppercase_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/fb58182cc0403da3ac68da4b334cf5583054d462.ebx', '48f99a06bb9fe01e78d55658c712cc4e3709f4161535a6f1cef2a8d3fe58bcc3', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneuelabel_uppercase_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneuelabel_uppercase_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneuelabel_uppercase_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/f4ccad5948e4a97baa60f95a22bf5306d8364a92.ebx', 'ffd4cf43627d81f7964c8c7a5ef9a767af4ae523713acdd3f1538a2857de48e9', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneueplayclock_mixed_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneueplayclock_mixed_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneueplayclock_mixed_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/2e62c99ff4a9c4b3d1624beff51795455f2a68b4.ebx', '0f8104d78be09c949f6f223f231f047df9812fbf45427ec16b4a081419320b2f', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneuequarter_mixed_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneuequarter_mixed_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneuequarter_mixed_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/25e6c755ab4076989b52acdaf0331fee797926b9.ebx', '4b9f5812b887958fd527cc2af9cc6deacb660235b5f0326f42e0a6b53822221b', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneuerecord_uppercase_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneuerecord_uppercase_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneuerecord_uppercase_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/3e1215b1d4f6895632898a8a27140f044699b645.ebx', '972b174035aba9fbdb71c9b5279e656d887e542eba3348c43f2d116b649a3ad3', None, None, 'cloned', None),
    ('tnf.fontstyle.tnfneuescore_uppercase_tn_fs_primevideo', 'tnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/tnfneuescore_uppercase_tn_fs_primevideo', 'mu/presentation/tnf/fontstyles/tnfneuescore_uppercase_tn_fs_primevideo', _B_MG, 'r5/fox/decoded/5d1901e20506311e6337e0b970b013b498085f43.ebx', '75f713fd90b1649b4f8d40c52c82bf574087cf2c4795fba779d3fdf8c7d9bbb9', None, None, 'cloned', None),
    ('snf.font.nbcalert_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcalert_nbc', _B_FC, 'r5/fox/decoded/61b90a5de67c5a9e10fed640b8a269cf1f655d69.bin', 'dcf17cba0d910a6cbf1d2d9459de732ac4c489e4c7e797886f86479412f3e858', 'mu/presentation/snf/fonts/nbcalert_nbc', 'Mu_SNF_nbcalert_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbcblack_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcblack_nbc', _B_FC, 'r5/fox/decoded/44c9735b0243af73c83d974a188b4a5fae9aec9e.bin', '61b51403902e254b4f24592ccf2ed4206a098ecb57dc1fa4075e355bd281c3af', 'mu/presentation/snf/fonts/nbcblack_nbc', 'Mu_SNF_nbcblack_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbcbold_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcbold_nbc', _B_FC, 'r5/fox/decoded/8acc30de3a530712ac5af3a21d6c9d2a256ded22.bin', 'aa7774c9e173b14c9bc73e7ba61dea136769c439312cd9caff4ae69ff925b4ec', 'mu/presentation/snf/fonts/nbcbold_nbc', 'Mu_SNF_nbcbold_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbccell_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbccell_nbc', _B_FC, 'r5/fox/decoded/74398cb0f5baccba721194891816a889439a076f.bin', '81bd742856a831cf75e924f1a198e75120273647e51ebe68a3835841cb2786bf', 'mu/presentation/snf/fonts/nbccell_nbc', 'Mu_SNF_nbccell_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbcclock_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcclock_nbc', _B_FC, 'r5/fox/decoded/c9a2dea3e64c1dec9a3ebff14ebe2f7fa131b552.bin', '776457b24a0bf90c97ed666ae3e23e5fdb10661d9b1ff7c92033554ef5824fcb', 'mu/presentation/snf/fonts/nbcclock_nbc', 'Mu_SNF_nbcclock_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbcitalic_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcitalic_nbc', _B_FC, 'r5/fox/decoded/4042009339a92065c71b110d650c5c9c2f35fadc.bin', 'def08f5124b68c3a331fa63f523fe01ac23fc96f205b65fec45de922c1fde5b1', 'mu/presentation/snf/fonts/nbcitalic_nbc', 'Mu_SNF_nbcitalic_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbcplayclock_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcplayclock_nbc', _B_FC, 'r5/fox/decoded/5ff1b44e9bec7707dcf75e2db7e0ef52dd45384e.bin', '80f6ed6e42165b455760f0a97412dac0f058b66be2f1874cbcc4511f8d1bd44a', 'mu/presentation/snf/fonts/nbcplayclock_nbc', 'Mu_SNF_nbcplayclock_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbcrecord_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcrecord_nbc', _B_FC, 'r5/fox/decoded/83d1433e2c3c436a1caf21bec87b141073ab11f1.bin', 'fa00dd00509e18f92a992fab0f82cadfac59442453fd2463178011c591f1efe0', 'mu/presentation/snf/fonts/nbcrecord_nbc', 'Mu_SNF_nbcrecord_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbcscore_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcscore_nbc', _B_FC, 'r5/fox/decoded/d8f3ab94f104496dc076432c4c8266b493d221ac.bin', 'ff22c72f32eea543308ca1d5afd84c0cc1b024b3bb246908e972ee8724b0adf2', 'mu/presentation/snf/fonts/nbcscore_nbc', 'Mu_SNF_nbcscore_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.font.nbcwide_nbc', 'snf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/snf/fonts/nbcwide_nbc', _B_FC, 'r5/fox/decoded/06952cb65e42235472c12435873e903b24479a2f.bin', '574fdca9b57afb3d763b852d2b1a9cb66bade61525b995e3a52e0a1ea034713b', 'mu/presentation/snf/fonts/nbcwide_nbc', 'Mu_SNF_nbcwide_nbc', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('snf.fontstyle.nbcalert_uppercase_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcalert_uppercase_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcalert_uppercase_sn_fs_nbc', _B_MG, 'r5/fox/decoded/87266c3c0b037d61b6b5e90ece8419972d20cd23.ebx', 'adb317a4d6f919d18b49229b63e82454bb6fff4b290d89ffa4743ce46b8619b8', None, None, 'cloned', None),
    ('snf.fontstyle.nbcblack_uppercase_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcblack_uppercase_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcblack_uppercase_sn_fs_nbc', _B_MG, 'r5/fox/decoded/cc53c921afc3d7fe73470f570dbe608a39909d05.ebx', '7a230ce59b05ac8544cb6e3276d50d7c7c401723d3ac819397fda1898447659c', None, None, 'cloned', None),
    ('snf.fontstyle.nbcbold_mixed_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcbold_mixed_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcbold_mixed_sn_fs_nbc', _B_MG, 'r5/fox/decoded/1106d71cf3ecd7c599f18244cfa4fe84bf7709ea.ebx', 'b3d407ae09ec9ef4ed96174c17b9011f670fc5e56ef7ccea1fef1a094da88b4c', None, None, 'cloned', None),
    ('snf.fontstyle.nbccell_mixed_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbccell_mixed_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbccell_mixed_sn_fs_nbc', _B_MG, 'r5/fox/decoded/1b5a1efbd0d92bc76d69f664d4409a754f5399ff.ebx', '14e4e1d1e797a6a8585dc936d2b3a3ff72e8f9b7e4435864fa38c64dabd0c2e8', None, None, 'cloned', None),
    ('snf.fontstyle.nbcclock_uppercase_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcclock_uppercase_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcclock_uppercase_sn_fs_nbc', _B_MG, 'r5/fox/decoded/146d1f042a41dcacd37ebe549c18638146cb8517.ebx', '5dd7f9c7618f9de7800de781ecf67088f5e799d991d5355ffe8bc0df0e16bc1d', None, None, 'cloned', None),
    ('snf.fontstyle.nbcitalic_uppercase_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcitalic_uppercase_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcitalic_uppercase_sn_fs_nbc', _B_MG, 'r5/fox/decoded/e8b21c1b505c57cf2c2ee7d0264630f0048e5d3b.ebx', '73381f4edd14c4988c5769c89dea712cb9dd9c38ce5a5c737e3999535dcbea52', None, None, 'cloned', None),
    ('snf.fontstyle.nbcplayclock_uppercase_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcplayclock_uppercase_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcplayclock_uppercase_sn_fs_nbc', _B_MG, 'r5/fox/decoded/567aed99a8a706be3584b5c1e426cc0458b36b3d.ebx', 'd6d9bbbebfcc40badd8eb7a5bb5db13d377886d8bdde230c23c7dc28003b7116', None, None, 'cloned', None),
    ('snf.fontstyle.nbcrecord_uppercase_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcrecord_uppercase_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcrecord_uppercase_sn_fs_nbc', _B_MG, 'r5/fox/decoded/15434f626a360d89f38f47868ae113ea02d14470.ebx', 'dfa7d1a2cfe756ced3877528a1e8e2147c8709e171697d9a86009defa2c1db12', None, None, 'cloned', None),
    ('snf.fontstyle.nbcscore_uppercase_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcscore_uppercase_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcscore_uppercase_sn_fs_nbc', _B_MG, 'r5/fox/decoded/ea53ccccca42f0e81dc7d3b04c64b1b01446a464.ebx', '1cb7c2ac3306acbacc3e807a3f4ef530dde3ace88460a634ae6035c6828f8dfd', None, None, 'cloned', None),
    ('snf.fontstyle.nbcwide_uppercase_sn_fs_nbc', 'snf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/nbcwide_uppercase_sn_fs_nbc', 'mu/presentation/snf/fontstyles/nbcwide_uppercase_sn_fs_nbc', _B_MG, 'r5/fox/decoded/2f914a1ea30515fb13ec8bc2267de2e71a7fb2b2.ebx', 'e11d3a1387203d9f945d1c153433634d05161f640e6ca24610a424353709b5e6', None, None, 'cloned', None),
    ('mnf.font.espncell_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espncell_espn', _B_FC, 'r5/fox/decoded/1b48b0be1c6afd5f7a77ebe567aef3da9fd39f97.bin', 'fdd1c13dd0721bf03c02fb11eddda8688a192f3afeeda539f971815095263742', 'mu/presentation/mnf/fonts/espncell_espn', 'Mu_MNF_espncell_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espnclock_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espnclock_espn', _B_FC, 'r5/fox/decoded/f5ee20fa9194828ed1765e0ee565042d6bf62437.bin', '8e4cc5191ed0bd2909bcc2c8899d022a5d7949a9218b5a90d5fafa4e23af9780', 'mu/presentation/mnf/fonts/espnclock_espn', 'Mu_MNF_espnclock_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espndown_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espndown_espn', _B_FC, 'r5/fox/decoded/3bdc7053d38af263c0b9be6259dcf1f57e6725c4.bin', 'c16d9f25e438d562c17c1d53028e33bf525fca8048569a2450c0e316a8c1f099', 'mu/presentation/mnf/fonts/espndown_espn', 'Mu_MNF_espndown_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espnfirstquarter_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espnfirstquarter_espn', _B_FC, 'r5/fox/decoded/3a72ef0f769d38aef182ebe36114ed67a587bc83.bin', 'b25c6505218f71eabf87359bb5c40abeef3461d1b1671c6146a1bc1781847a2c', 'mu/presentation/mnf/fonts/espnfirstquarter_espn', 'Mu_MNF_espnfirstquarter_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espnmedium_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espnmedium_espn', _B_FC, 'r5/fox/decoded/f04f5ceb631e595f62277d19ec2cac183c822fc6.bin', '8c3af2798619282ea22aca417cec1b8911625661a3cea494e8c37808dfebc18c', 'mu/presentation/mnf/fonts/espnmedium_espn', 'Mu_MNF_espnmedium_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espnplayclock_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espnplayclock_espn', _B_FC, 'r5/fox/decoded/d75f4b8adb4a7d4d4839fdd337d17f56587326e5.bin', 'e3c66071df73a1be1416f948b5cf04415c5a1c690119207e4b55b6aa1456046f', 'mu/presentation/mnf/fonts/espnplayclock_espn', 'Mu_MNF_espnplayclock_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espnquarter_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espnquarter_espn', _B_FC, 'r5/fox/decoded/9eeee681a100fe923887f2990ffb4b3b2fcbede0.bin', '049635f4aa376192f537d23a735d91bd295896c3a1e318e21a32081d63212aa3', 'mu/presentation/mnf/fonts/espnquarter_espn', 'Mu_MNF_espnquarter_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espnscore_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espnscore_espn', _B_FC, 'r5/fox/decoded/67764585fb5d9466169093835839b844aae0ac43.bin', '34a7db21b28afa83e67c50638d6371c58b04358e7352dfac082a9d46b47ad585', 'mu/presentation/mnf/fonts/espnscore_espn', 'Mu_MNF_espnscore_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espntabbox_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espntabbox_espn', _B_FC, 'r5/fox/decoded/e4321313e555d0dc3e55046c14227eede6668eff.bin', 'e85dbb24361b3afc74e860fe93924ab951b1c23d7d21ddd9b56381e42a8a119f', 'mu/presentation/mnf/fonts/espntabbox_espn', 'Mu_MNF_espntabbox_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espntablabel_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espntablabel_espn', _B_FC, 'r5/fox/decoded/218715d4a50241a55a850678be974e93a8f1fffe.bin', '6a096e9e05bac641efed822cf7fce02d24d5ba0abb2132c0143345373a7f55f7', 'mu/presentation/mnf/fonts/espntablabel_espn', 'Mu_MNF_espntablabel_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espntabname_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espntabname_espn', _B_FC, 'r5/fox/decoded/3b813a6b2dc16be87424ba3be90b97712c899208.bin', '2fa841a3b7fc105518cb058278b467b1eb1432e08c25488a00c5758e268bcc60', 'mu/presentation/mnf/fonts/espntabname_espn', 'Mu_MNF_espntabname_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espntabtag_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espntabtag_espn', _B_FC, 'r5/fox/decoded/a2a8d1ccc3a427c7cc1374d27b2185eb74e739dc.bin', '46d87526a0b4b7aafdbfabcd6e0f86d3440a2ac38513e2a28686eb47dd68db6e', 'mu/presentation/mnf/fonts/espntabtag_espn', 'Mu_MNF_espntabtag_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.font.espntabvalue_espn', 'mnf', 'font_ttf', 'res_clone', 'content/ui/fonts/nordtmedium', 'mu/presentation/mnf/fonts/espntabvalue_espn', _B_FC, 'r5/fox/decoded/22b0edc6c0fd0120a165b663f62794eb42b3f8a9.bin', 'cbce03ea909fe836ff410a39fd3582f177d15bedd0b929de1ac1c04cadc3a8d0', 'mu/presentation/mnf/fonts/espntabvalue_espn', 'Mu_MNF_espntabvalue_espn', 'cloned', {'res_type': 104436933, 'has_chunk': False}),
    ('mnf.fontstyle.espncell_mixed_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espncell_mixed_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espncell_mixed_mn_fs_espn', _B_MG, 'r5/fox/decoded/682a69f5136601b0cc4f8f9bddfa53dd83aff939.ebx', '3db97b9c9bf775c60a6d0a4dbc20cefae509dd5df4268c6442aa282b51c5542d', None, None, 'cloned', None),
    ('mnf.fontstyle.espnclock_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espnclock_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espnclock_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/cb7d03d9d4546e114bc37cd2c57047d9497e6004.ebx', '12d1ae79c1d4ee6c946f593dcc63b0201ba70ea1c0f61dfff963022cdff7ac12', None, None, 'cloned', None),
    ('mnf.fontstyle.espndown_mixed_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espndown_mixed_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espndown_mixed_mn_fs_espn', _B_MG, 'r5/fox/decoded/8610adead35e157b1cb3f0c568fc5ddeecaeec34.ebx', 'd0668702f405a06d8fe3b4c3dc1bcf142ff244ba0cd24c13a6c9d3f2a4c1d826', None, None, 'cloned', None),
    ('mnf.fontstyle.espndown_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espndown_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espndown_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/639a60710ef592a4d73845b4a85315d47eb6acc9.ebx', '3651a9196ad4fc1e12df13619bdcb63f7967c228b0865b5404c0909939521c88', None, None, 'cloned', None),
    ('mnf.fontstyle.espnfirstquarter_mixed_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espnfirstquarter_mixed_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espnfirstquarter_mixed_mn_fs_espn', _B_MG, 'r5/fox/decoded/1eb03275ba0b5bdf7ea7599343297a76b1b78fd7.ebx', 'ab7e2ca8c69a34763f8afd2b4d8a4791ecc5cbf3727ce5387e832adca1fa2938', None, None, 'cloned', None),
    ('mnf.fontstyle.espnmedium_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espnmedium_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espnmedium_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/153ecf9c9595fe607a7bb7c733a0e9cd4df31db6.ebx', 'd56bf22e901b988e9c5e6110a60bb9a7a3cebc5fdcfe875eac1e8cec34a2ee7d', None, None, 'cloned', None),
    ('mnf.fontstyle.espnplayclock_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espnplayclock_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espnplayclock_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/57d47b3d2f207de9a9a4b6a2338d42d6cf6dee46.ebx', 'ca9085a9518a4e970fc64c59ae75322d13ce109709e6e2c582f37223879bf58e', None, None, 'cloned', None),
    ('mnf.fontstyle.espnquarter_mixed_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espnquarter_mixed_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espnquarter_mixed_mn_fs_espn', _B_MG, 'r5/fox/decoded/57a3efbf410c3371d9f2f3bd41edbb1a2c860499.ebx', 'b2ac6e576680c66605e7d77fba3d21c1c6edc8df3eee981bf3ba1e7b521cf2d7', None, None, 'cloned', None),
    ('mnf.fontstyle.espnscore_mixed_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espnscore_mixed_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espnscore_mixed_mn_fs_espn', _B_MG, 'r5/fox/decoded/3f010292fb7847aeef72b47e23dbdf50c6c3e2a6.ebx', '4733b70134b32a2a2c74e53ff18fb3c7d12c1656a37cdd4c2f84b906951cd8de', None, None, 'cloned', None),
    ('mnf.fontstyle.espntabbox_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espntabbox_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espntabbox_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/48869a5647287a356363c532bd6d0c40f3c43ee8.ebx', '0991e3d84fbff141df51fb4bb45a2e3e7cf37f79ebeae3d2067b1c734fd3f721', None, None, 'cloned', None),
    ('mnf.fontstyle.espntablabel_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espntablabel_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espntablabel_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/4793dceba10a10fe6463fc1483a9f786f6b6d602.ebx', '01894091cef121b1786c9a181e0b9ab347eb2516e4e215d1afebdc3671ee4a7e', None, None, 'cloned', None),
    ('mnf.fontstyle.espntabname_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espntabname_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espntabname_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/93544ac3e78cc4cd5f3c05bceee29d809ce13901.ebx', 'cba655d682f1f2f0ae0dc6a2b0baaa034c771cd3b981a71d54e141bae77cf464', None, None, 'cloned', None),
    ('mnf.fontstyle.espntabtag_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espntabtag_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espntabtag_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/a92c0517ced04f2bffb78b972c9e167ae181c5bb.ebx', '68d61b9994003d6182fa153bf16e900293089f180892bc6b8b043970195ba31b', None, None, 'cloned', None),
    ('mnf.fontstyle.espntabvalue_uppercase_mn_fs_espn', 'mnf', 'font_style', 'ebx_clone', 'content/ui/artstyleguide/fontstyles/broadcastpackages/espntabvalue_uppercase_mn_fs_espn', 'mu/presentation/mnf/fontstyles/espntabvalue_uppercase_mn_fs_espn', _B_MG, 'r5/fox/decoded/30b4a4c8e446a7fcb143c3611c7795781c6db00e.ebx', 'd139bcc1e630b894d7ddcb507280ce23d8f6a259f4e534e5677d18be9f77ddd7', None, None, 'cloned', None),
    ('tnf.scorebug.scorehud_tn', 'tnf', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/thursdaynight/scorehud_tn', 'mu/presentation/tnf/scorebug/scorehud_tn', _B_MG, 'r5/fox/decoded/04d7fd8ab642728ce137b4470a2dba2dd19092f7.ebx', 'f2b74b6d305e2217559fe9df744190af7eb05395f2927c6dfadf910237f65739', None, None, 'cloned', None),
    ('tnf.scorebug.scorehud_quarterandclock_tn_primevideo', 'tnf', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/thursdaynight/scorehud_quarterandclock_tn_primevideo', 'mu/presentation/tnf/scorebug/scorehud_quarterandclock_tn_primevideo', _B_MG, 'r5/fox/decoded/84c6aecd660c56c3623198b80d76fe79e555dd9e.ebx', 'bec35b5bcd6d8096393b104581094665450b1e524b5105c67792913df2897027', None, None, 'cloned', None),
    ('tnf.quarter_card.wildcard_corner_primevideo', 'tnf', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/wildcard_corner_primevideo', 'mu/presentation/tnf/quarter_card/wildcard_corner_primevideo', _B_MG, 'r5/fox/decoded/f4df8839f807de3fa4b033b59d144094218be8d3.ebx', '9c059bf59a6dabc36bb58c0c12a40df30d53b5448549c6ad6a017a6b38f1c883', None, None, 'cloned', None),
    ('snf.scorebug.scorehud_sn', 'snf', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/sundaynight/scorehud_sn', 'mu/presentation/snf/scorebug/scorehud_sn', _B_MG, 'r5/fox/decoded/62fb4e466123893ce4725216c90e5b4339cf69af.ebx', 'a598e8f1109627b865ad6084c452b5538b8e571c0ecd18fea4f309778e0174f6', None, None, 'cloned', None),
    ('snf.consumer.scorehud_gameinfo_sn', 'snf', 'scorebug', 'ebx_clone', 'UI/Screen/InGame/ScoreHud/EATheme/CustomHud/SundayNight/ScoreHud_GameInfo_SN', 'mu/presentation/snf/consumers/scorehud_gameinfo_sn', _B_MG, '', '', None, None, 'cloned', {'u1r_consumer': 'snf_snplogo', 'stock_parent': 'UI/Screen/InGame/ScoreHud/EATheme/CustomHud/SundayNight/ScoreHud_GameInfo_SN'}),
    ('snf.consumer.endofquarterbanner_sn', 'snf', 'banner', 'ebx_clone', 'Presentation/Banners/Screens/SundayNight/EndOfQuarterBanner_SN', 'mu/presentation/snf/consumers/endofquarterbanner_sn', _B_MG, '', '', None, None, 'cloned', {'u1r_consumer': 'snf_snplogo', 'stock_parent': 'Presentation/Banners/Screens/SundayNight/EndOfQuarterBanner_SN'}),
    ('snf.scorebug.scorehud_quarterandclock_sn_nbc', 'snf', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/sundaynight/scorehud_quarterandclock_sn_nbc', 'mu/presentation/snf/scorebug/scorehud_quarterandclock_sn_nbc', _B_MG, 'r5/fox/decoded/18bb8d89bc1cb8a2e2358a81d55f8396260ce089.ebx', '60ab56215acbdd6ac82fa3db7c313221b7fa2f285a10e43230ea362b2c8100af', None, None, 'cloned', None),
    ('snf.quarter_card.wildcard_corner_nbc', 'snf', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/wildcard_corner_nbc', 'mu/presentation/snf/quarter_card/wildcard_corner_nbc', _B_MG, 'r5/fox/decoded/b69ffe37b9e7f16b46c5d8723569e370398114f3.ebx', 'fbd18b9bfa22c4248b061310b2813971bf87607dfcf03a06991b81384aa093b8', None, None, 'cloned', None),
    ('snf.quarter_card.divisional_corner_nbc', 'snf', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/divisional_corner_nbc', 'mu/presentation/snf/quarter_card/divisional_corner_nbc', _B_MG, 'r5/fox/decoded/e75eff6565bef094558c569e5908b1020ca569dc.ebx', '440eb855abfe60909d17895962e9adbe2043cef108d051896d4dd24c5f24fac0', None, None, 'cloned', None),
    ('snf.quarter_card.championship_corner_nbc', 'snf', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/championship_corner_nbc', 'mu/presentation/snf/quarter_card/championship_corner_nbc', _B_MG, 'r5/fox/decoded/13c7efde7310e06bbf83aad80b67589d102a134e.ebx', '6e4e7091b1bc9d2bca782e0b5853720de191aeb0f52ced4a845b3dd5b7d54dca', None, None, 'cloned', None),
    ('mnf.scorebug.scorehud_mn', 'mnf', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/scorehud_mn', 'mu/presentation/mnf/scorebug/scorehud_mn', _B_MG, 'r5/fox/decoded/16f47a339f85211cc66072e333e5b1bed49a2815.ebx', '5e211608a762aafeb1049a4b86ef062db5cac981b4b9887cc1ba876af6e10f2b', None, None, 'cloned', None),
    ('mnf.consumer.scorehud_mn_mnp', 'mnf', 'scorebug', 'ebx_clone', 'UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/Texture/ScoreHud_MN_MNP', 'mu/presentation/mnf/consumers/scorehud_mn_mnp', _B_MG, '', '', None, None, 'cloned', {'u1r_consumer': 'mnf_mnp_140'}),
    ('mnf.consumer.scorehud_mn_mnp_glow', 'mnf', 'scorebug', 'ebx_clone', 'UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/Texture/ScoreHud_MN_MNP_Glow', 'mu/presentation/mnf/consumers/scorehud_mn_mnp_glow', _B_MG, '', '', None, None, 'cloned', {'u1r_consumer': 'mnf_mnp_glow_140'}),
    ('mnf.scorebug.scorehud_quarterandclock_mn_espn', 'mnf', 'scorebug', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/scorehud_quarterandclock_mn_espn', 'mu/presentation/mnf/scorebug/scorehud_quarterandclock_mn_espn', _B_MG, 'r5/fox/decoded/8c4776f74e054f18bccc6421975fe3e460fcb0e9.ebx', 'ec5f8778c88148e5c923c4de6d01c3208393709540791a925cc670119a4aee04', None, None, 'cloned', None),
    ('mnf.quarter_card.wildcard_corner_espn', 'mnf', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/wildcard_corner_espn', 'mu/presentation/mnf/quarter_card/wildcard_corner_espn', _B_MG, 'r5/fox/decoded/3364c5809f80b446d49b491bc81ff379bb3616e6.ebx', '4dddeeaf2bfc9a85700bf76935af2b4317cf2764a7023c445affe088057ad595', None, None, 'cloned', None),
    ('mnf.quarter_card.divisional_corner_espn', 'mnf', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/divisional_corner_espn', 'mu/presentation/mnf/quarter_card/divisional_corner_espn', _B_MG, 'r5/fox/decoded/fa0705f504cfe99cf2bc58b68b40f4a06fa76a2a.ebx', '33d3a94031d25543efa97cb6fb4a2ccb3559da8bda0dc359ec44bd95b749b558', None, None, 'cloned', None),
    ('mnf.quarter_card.championship_corner_espn', 'mnf', 'quarter_card', 'ebx_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/playoffwm2/championship_corner_espn', 'mu/presentation/mnf/quarter_card/championship_corner_espn', _B_MG, 'r5/fox/decoded/f661b2934135cbc6363ee36b50a24aabfd910e5e.ebx', '26d76308a6dcf5b2c83bd884c8ff4f0ace871a0b28f05986e3f54df4a0b04d11', None, None, 'cloned', None),
    ('snf.compact.gamescoresmallbannerwidget_sn', 'snf', 'quarter_card', 'ebx_clone', 'presentation/banners/screens/sundaynight/gamescoresmallbannerwidget_sn', 'mu/presentation/snf/banners/gamescoresmallbannerwidget_sn', _B_MG, '', '', None, None, 'cloned', {'source_receipt': 'r5/primetime_pregame/quarter_branding_receipt.json'}),
    ('snf.compact.playerbannerwidget_sn', 'snf', 'banner', 'ebx_clone', 'presentation/banners/screens/sundaynight/playerbannerwidget_sn', 'mu/presentation/snf/banners/playerbannerwidget_sn', _B_MG, '', '', None, None, 'cloned', {'source_receipt': 'r5/primetime_pregame/quarter_branding_receipt.json'}),
    ('tnf.compact.gamescoresmallbannerwidget_tn', 'tnf', 'quarter_card', 'ebx_clone', 'presentation/banners/screens/thursdaynight/gamescoresmallbannerwidget_tn', 'mu/presentation/tnf/banners/gamescoresmallbannerwidget_tn', _B_MG, '', '', None, None, 'cloned', {'source_receipt': 'r5/primetime_pregame/quarter_branding_receipt.json'}),
    ('mnf.branding.icon_logos_mondaynightlogo', 'mnf', 'banner', 'texture_clone', 'content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_mondaynightlogo', 'mu/presentation/mnf/branding/icon_logos_mondaynightlogo', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/230317c051470295c489daa0207754b442fd894d.casrecord', 'dea7bc183ff743d7c2a26cac9f858708f013370fa79fbca55191f88b28097c81', 'mu/presentation/mnf/branding/icon_logos_mondaynightlogo', None, 'cloned', {'chunk_guid': '03136f2a-b9cb-f631-d4b5-0b0f30693059', 'res_rid': 'f25e0ca5e7e93b2f', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/dcb663051f22d563de8e8b3cc63853ea066519ca.casrecord'}),
    ('mnf.branding.mnp_logo_secondary1', 'mnf', 'watermark', 'texture_clone', 'presentation/banners/screens/maddenhero/textures/watermark/mnp_logo_secondary1', 'mu/presentation/mnf/branding/mnp_logo_secondary1', _B_WM, 'r5/primetime_pregame/mnf_source_graphics/66c482a49c324b7925e629b7fccf8525f6cd6490.casrecord', '24f2c99de195de4593be6838bc19b6617c0dd4290e374f2679fa776893225712', 'mu/presentation/mnf/branding/mnp_logo_secondary1', None, 'cloned', {'chunk_guid': '6291ece2-3471-9482-c0ec-e06937bf7835', 'res_rid': '01912665db60deb7', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/e7c38a9d1a0a33e50e930605be8a28aa45131d04.casrecord'}),
    ('mnf.branding.scorehud_mn_mnp_140', 'mnf', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/texture/scorehud_mn_mnp_140', 'mu/presentation/mnf/branding/scorehud_mn_mnp_140', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/5aacd2e8049aa519090462f3affbd0329bf9aa8f.casrecord', 'e8daba5596bf611ebd879f1550ccb20ed8acd9bc16f938351deb3eef44fee6fb', 'mu/presentation/mnf/branding/scorehud_mn_mnp_140', None, 'cloned', {'chunk_guid': 'e40993c2-0ba0-30af-abcd-f82236d604e9', 'res_rid': '1357fda9440b70a5', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/3c3a5028990d1f14693e12666f452476fe409e22.casrecord'}),
    ('mnf.branding.scorehud_mn_mnp_glow_140', 'mnf', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/texture/scorehud_mn_mnp_glow_140', 'mu/presentation/mnf/branding/scorehud_mn_mnp_glow_140', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/65ab629013fcc748ed18469840e847ca8800a1ca.casrecord', 'c6ae3f2f1b9953dbe9a15eae3d314b42600c1061919abf612a753aac377aa3ad', 'mu/presentation/mnf/branding/scorehud_mn_mnp_glow_140', None, 'cloned', {'chunk_guid': 'b4405bd8-4959-a92e-5989-f6dc23737131', 'res_rid': '38d35410cb940d7d', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/1f5acfcbc2b3cfa1036870d7f652d595f9b102b5.casrecord'}),
    ('mnf.branding.logo_mn_short', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_mn_short', 'mu/presentation/mnf/branding/logo_mn_short', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/4a184c1dc6f31062e9caea98c9c0ed33d7a2c1e5.casrecord', 'bbb46b58c5b52b74f5c6736fa2dca0c1f8dba5dcac272e0e72348ea6376b475e', 'mu/presentation/mnf/branding/logo_mn_short', None, 'cloned', {'chunk_guid': '85ec4090-be33-44ce-4d08-d6c1faee0b9d', 'res_rid': 'd9973afe914db2cb', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/d0a529dd838beef402fa6276e5717dbcc6568aee.casrecord'}),
    ('mnf.branding.mnp_logo_secondary', 'mnf', 'banner', 'texture_clone', 'content/ui/texture/presentation/banners/halftime/aroundtheleage/mnp_logo_secondary', 'mu/presentation/mnf/branding/mnp_logo_secondary', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/eb6a2dbf8937e2f593489aedee4f3ffbf21bf63d.casrecord', '1ade9cd2fe6c3fc75166011442057ba2ceecf23b7936e2126dd367611b627bdf', 'mu/presentation/mnf/branding/mnp_logo_secondary', None, 'cloned', {'chunk_guid': '4ab8cbff-b0c4-be25-f4d0-f1d4de2b0eb9', 'res_rid': '77041b76e75b8e61', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/0d6f666513af4b8b43f9761d6d2ae1f9564fb39f.casrecord'}),
    ('mnf.branding.logo_mn_long', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_mn_long', 'mu/presentation/mnf/branding/logo_mn_long', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/58139c8969b6ce8273742429e302574ef49eeee2.casrecord', '0047992ce8e798ec6f90919362b0b9e7fbd90ebdb89cc55d3f0e24eae2ea4c1f', 'mu/presentation/mnf/branding/logo_mn_long', None, 'cloned', {'chunk_guid': 'a8b95b0a-cacb-49ee-4f0a-442e71c37e25', 'res_rid': 'c3513f0ad117438b', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/c1620cb9633292c7593caa2dbe5488b6b8330761.casrecord'}),
    ('mnf.branding.logo_mn_stacked', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_mn_stacked', 'mu/presentation/mnf/branding/logo_mn_stacked', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/5a2e817b9a681e384cb640c656e4d3a646b11203.casrecord', '72e50298a8f88d2249fc555f50d905e306e5b0aca89d7ba4a699273fb76d5c1a', 'mu/presentation/mnf/branding/logo_mn_stacked', None, 'cloned', {'chunk_guid': '1a60315e-0853-c3d9-bcfb-1550990bf955', 'res_rid': '50c7a5eea31e5f13', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/23465394c4d9b6048f036b8825b25aaca71ec2b4.casrecord'}),
    ('mnf.branding.logo_mn_short_black', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_mn_short_black', 'mu/presentation/mnf/branding/logo_mn_short_black', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/7c6f40b9f465dd702840abe4ab3837d3ef53ed01.casrecord', 'a55375c6cedf6e2ab174365f5dc6d2d17a750ece0acc26de007885acbc668fa4', 'mu/presentation/mnf/branding/logo_mn_short_black', None, 'cloned', {'chunk_guid': '9e44946e-aee0-0df6-602b-525346b8c8f5', 'res_rid': '8af91eef95ca2685', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/9e42153de232e6a1fc4c42f88ff45b25a16f15c3.casrecord'}),
    ('mnf.branding.gss_mnp_logo', 'mnf', 'banner', 'texture_clone', 'content/ui/texture/presentation/banners/gamescoresmall/gss_mnp_logo', 'mu/presentation/mnf/branding/gss_mnp_logo', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/0da422b817e96fcf74005cf8f8a28a9d0a9787eb.casrecord', '6512dc745804c68269dcbd9a0ca5050257b66381d58f82deb2d57c769de474cd', 'mu/presentation/mnf/branding/gss_mnp_logo', None, 'cloned', {'chunk_guid': '633ffa4b-2ce1-4284-3b0a-d48d7a00f6ad', 'res_rid': '59ca997402e5b425', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/91bc50a9bbad5be21904b5aced50f8297c2acb83.casrecord'}),
    ('mnf.branding.mnp', 'mnf', 'banner', 'texture_clone', 'presentation/banners/screens/mondaynight/textures/playerbanner/mnp', 'mu/presentation/mnf/branding/mnp', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/a07cf97c64088c2b2b0c50957242925d8af2b666.casrecord', '4e7e12a1571384ce5372234decb30efb04b899f7f1bc1d4b10cc02722e77f16b', 'mu/presentation/mnf/branding/mnp', None, 'cloned', {'chunk_guid': 'e1219621-372a-2127-e02b-a745cc8abbdd', 'res_rid': '26d7ca8ebe36f28b', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/ac3e6907a5b8baed58af93ef6269f3ae1b6bdfec.casrecord'}),
    ('mnf.branding.logo_mn_short_white', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_mn_short_white', 'mu/presentation/mnf/branding/logo_mn_short_white', _B_MG, 'r5/primetime_pregame/mnf_source_graphics/c2470230c8d1269ddf14a2869887a6bd55a0b489.casrecord', '2fc013b2313694109ed47bd4671433812581cb8dec5e76254d853c5c3d4d6b52', 'mu/presentation/mnf/branding/logo_mn_short_white', None, 'cloned', {'chunk_guid': '5cf34387-4319-bb04-d356-ff37d74a7799', 'res_rid': '6d642c57a6b78cab', 'res_payload_rel': 'r5/primetime_pregame/mnf_source_graphics/7ffaadf9cc940deca766814f8dca96c9ad12e2f1.casrecord'}),
    ('snf.branding.icon_logos_sundaynightlogo', 'snf', 'banner', 'texture_clone', 'content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_sundaynightlogo', 'mu/presentation/snf/branding/icon_logos_sundaynightlogo', _B_MG, 'r5/primetime_pregame/snf_source_graphics/9bd9d82297127c4816ec9bf4fc9bb5aa8325f05a.casrecord', 'b5a4eab0d476543404dedfbbaeb81802c489d337b6ddeb865cba08dfdb1b720f', 'mu/presentation/snf/branding/icon_logos_sundaynightlogo', None, 'cloned', {'chunk_guid': 'c3702494-608a-60c4-21b3-d37414f59bb1', 'res_rid': '0abbab999b48ef6d', 'res_payload_rel': 'r5/primetime_pregame/snf_source_graphics/e790fff1f6ac320ec9ed95f7a2a5e12c37504fe2.casrecord'}),
    ('snf.branding.snplogo_sn', 'snf', 'scorebug', 'texture_clone', 'content/ui/widgets/scorehud/sundaynight/snplogo_sn', 'mu/presentation/snf/branding/snplogo_sn', _B_MG, 'r5/primetime_pregame/snf_source_graphics/8fce03d2cbf1d561ef0584c9d8bf59511933aa70.casrecord', '35e043275a993317e55b5ae3f258460543d78fa6d56bb59c43302bc3d42f1cec', 'mu/presentation/snf/branding/snplogo_sn', None, 'cloned', {'chunk_guid': 'f4f50e4e-3b3c-2388-5582-6c5a431c4569', 'res_rid': '462c2024d3f9cec1', 'res_payload_rel': 'r5/primetime_pregame/snf_source_graphics/6e46f275740f6719011d84cd54135f0baf1cea99.casrecord'}),
    ('snf.branding.snp_logo_secondary1', 'snf', 'watermark', 'texture_clone', 'presentation/banners/screens/maddenhero/textures/watermark/snp_logo_secondary1', 'mu/presentation/snf/branding/snp_logo_secondary1', _B_WM, 'r5/primetime_pregame/snf_source_graphics/23de659586da1ca00970be9b85cc93c289ab7651.casrecord', '40bb0348a6e2e976e1721050aafa1ce7393327da9260d30676fc5944eed0fe20', 'mu/presentation/snf/branding/snp_logo_secondary1', None, 'cloned', {'chunk_guid': 'b3fb8934-8a76-086a-301e-1c7663d2b67d', 'res_rid': '683c930c27c98019', 'res_payload_rel': 'r5/primetime_pregame/snf_source_graphics/e3f7e636809487c377930e7d8263d97726c31367.casrecord'}),
    ('snf.branding.logo_sn_short', 'snf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_sn_short', 'mu/presentation/snf/branding/logo_sn_short', _B_MG, 'r5/primetime_pregame/snf_source_graphics/17f3472532f48da4f01bcca315fe90b349569f23.casrecord', '28e699600fd0edb9441d19ca5b1cea6c2de5d5a7079fe6d3a5970c1c4324af32', 'mu/presentation/snf/branding/logo_sn_short', None, 'cloned', {'chunk_guid': '78849972-34d1-8e80-37b8-19bfabb64e41', 'res_rid': '98affaaa1e9cdd19', 'res_payload_rel': 'r5/primetime_pregame/snf_source_graphics/cd853a834829c94376c55faecdbb2489704593f2.casrecord'}),
    ('snf.branding.snp_logo_secondary', 'snf', 'banner', 'texture_clone', 'content/ui/texture/presentation/banners/halftime/aroundtheleage/snp_logo_secondary', 'mu/presentation/snf/branding/snp_logo_secondary', _B_MG, 'r5/primetime_pregame/snf_source_graphics/8fce03d2cbf1d561ef0584c9d8bf59511933aa70.casrecord', '35e043275a993317e55b5ae3f258460543d78fa6d56bb59c43302bc3d42f1cec', 'mu/presentation/snf/branding/snp_logo_secondary', None, 'cloned', {'chunk_guid': '333046c5-8eb4-0e0c-c8bc-85967eeaf48d', 'res_rid': '5c9163f6f7a157c1', 'res_payload_rel': 'r5/primetime_pregame/snf_source_graphics/8dc5d64a760b0d1e7a6ad8cf576240bee2dfc9a5.casrecord'}),
    ('snf.branding.logo_sn_short_outline', 'snf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_sn_short_outline', 'mu/presentation/snf/branding/logo_sn_short_outline', _B_MG, 'r5/primetime_pregame/snf_source_graphics/d9adf8661a1fef15bd054a39173e8d2c05e0c26a.casrecord', 'e15f4c3cec8eb0dcbefb5a5a72d3f85a005cc2bcb462e636c82033d013e6f225', 'mu/presentation/snf/branding/logo_sn_short_outline', None, 'cloned', {'chunk_guid': 'f000e0e8-7676-7347-bd8d-957f3e263d01', 'res_rid': 'a907b55832bd8881', 'res_payload_rel': 'r5/primetime_pregame/snf_source_graphics/9cfd96dfd838b7fa0b8459ead151796f2f3fe686.casrecord'}),
    ('snf.branding.snp_logo', 'snf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/touchdown/sn/snp_logo', 'mu/presentation/snf/branding/snp_logo', _B_MG, 'r5/primetime_pregame/snf_source_graphics/13b42c72607fe371119ac77f7895910e8630de50.casrecord', '3697d190e8d62f80b0e9062cb40486fa8a79b5585acc1f2602d1284ce72ebeec', 'mu/presentation/snf/branding/snp_logo', None, 'cloned', {'chunk_guid': '951c6697-746d-2ab2-9147-f6be0e152f79', 'res_rid': 'e74b9fe2bbd426bb', 'res_payload_rel': 'r5/primetime_pregame/snf_source_graphics/2aa736a0c1efcc2bb9fa499cd52fb29adc0c60d5.casrecord'}),
    ('tnf.branding.icon_logos_thursdaynightlogo', 'tnf', 'banner', 'texture_clone', 'content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_thursdaynightlogo', 'mu/presentation/tnf/branding/icon_logos_thursdaynightlogo', _B_MG, 'r5/primetime_pregame/tnf_source_graphics/9739a0cb1b8a71acac23ea3cb8799657df3a5d95.casrecord', '262cdc3f39946afe14bcc99c15f47435eb552b306e9bd52e16fb950d28ddb4dd', 'mu/presentation/tnf/branding/icon_logos_thursdaynightlogo', None, 'cloned', {'chunk_guid': 'f247b9d6-d4f3-aa2c-71f7-c34ef25c0009', 'res_rid': '23f169a71b9cbb65', 'res_payload_rel': 'r5/primetime_pregame/tnf_source_graphics/82139c8593909d3b24981fe78766d9a809a35eed.casrecord'}),
    ('tnf.branding.tnp_logo_secondaryb1', 'tnf', 'watermark', 'texture_clone', 'presentation/banners/screens/maddenhero/textures/watermark/tnp_logo_secondaryb1', 'mu/presentation/tnf/branding/tnp_logo_secondaryb1', _B_WM, 'r5/primetime_pregame/tnf_source_graphics/8dbe86298822cd979ad95f6e0d1628014adeead7.casrecord', 'd7081d1120798febc0e16fd9031ae3a5a071d5be08f78cb302759693b9250aa2', 'mu/presentation/tnf/branding/tnp_logo_secondaryb1', None, 'cloned', {'chunk_guid': 'c98ab6d1-d292-720b-004d-b8bed075b685', 'res_rid': '987a84ef35025b71', 'res_payload_rel': 'r5/primetime_pregame/tnf_source_graphics/9090b37cb28ba148a7ca362864e4d750a41b7a0a.casrecord'}),
    ('tnf.branding.scorehud_shield_tn', 'tnf', 'scorebug', 'texture_clone', 'ui/screen/ingame/scorehud/eatheme/customhud/thursdaynight/scorehud_shield_tn', 'mu/presentation/tnf/branding/scorehud_shield_tn', _B_MG, 'r5/primetime_pregame/tnf_source_graphics/5ce0ddaa1c7c1acd6ba5cb2c53fd76638b597115.casrecord', '0c1cb4a9413c798bf8b45f5f1da012d68aa3037c30fead9ac4a2d153137fc937', 'mu/presentation/tnf/branding/scorehud_shield_tn', None, 'cloned', {'chunk_guid': '2c028b83-7ed3-91bc-fe07-7df95848df59', 'res_rid': '51916fcdc133abef', 'res_payload_rel': 'r5/primetime_pregame/tnf_source_graphics/5feb28a0daf36045d6e92fbdd3227d3f59926a7c.casrecord'}),
    ('tnf.branding.tnp_logo_secondary1', 'tnf', 'banner', 'texture_clone', 'content/ui/texture/presentation/banners/halftime/aroundtheleage/tnp_logo_secondary1', 'mu/presentation/tnf/branding/tnp_logo_secondary1', _B_MG, 'r5/primetime_pregame/tnf_source_graphics/9093210740c00f28aae4b97d47ca9ac1baa20058.casrecord', 'a866a171e0ab827e432e4ecaae82e96731a4486c8ff6dcc9317bf7ddba06a2e3', 'mu/presentation/tnf/branding/tnp_logo_secondary1', None, 'cloned', {'chunk_guid': '4f9c751b-a8ae-81c7-476f-1e9ba38f9091', 'res_rid': '74d18cf7c0f31dab', 'res_payload_rel': 'r5/primetime_pregame/tnf_source_graphics/80e63aa3b3875d339abf3566f3c894ff6372e77e.casrecord'}),
    ('tnf.branding.logo_tn_short', 'tnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_tn_short', 'mu/presentation/tnf/branding/logo_tn_short', _B_MG, 'r5/primetime_pregame/tnf_source_graphics/e61f0571d720963eb46f049eabb2a849effa60b1.casrecord', 'ad81dd3fcbbc9fc96b08b88813ef339216fe47228920f052204dad622c92a7e1', 'mu/presentation/tnf/branding/logo_tn_short', None, 'cloned', {'chunk_guid': 'a1e129c6-e823-aef6-9088-3432f0472fa9', 'res_rid': '35e133099c2cbc2f', 'res_payload_rel': 'r5/primetime_pregame/tnf_source_graphics/6171f1da77cfdf6b0dbe9e328b21af09801441ca.casrecord'}),
    ('tnf.branding.tnp_logo_short', 'tnf', 'quarter_card', 'texture_clone', 'content/ui/texture/presentation/banners/thursdaynight/endofquarter/tnp_logo_short', 'mu/presentation/tnf/branding/tnp_logo_short', _B_MG, 'r5/primetime_pregame/tnf_source_graphics/ba37110412c731ae10cdb2f57526237fc8f8dfec.casrecord', '1e354b6ced9097287cb161360c75285b0f8171eea9c0ecfea524e3acea09820d', 'mu/presentation/tnf/branding/tnp_logo_short', None, 'cloned', {'chunk_guid': 'dca3f3bb-5cd3-0949-ea34-54f19fedbca1', 'res_rid': '48d92a546d518967', 'res_payload_rel': 'r5/primetime_pregame/tnf_source_graphics/bfa6ddeffe6cd79578069af09b7e7f3cecea7ce1.casrecord'}),
    ('tnf.branding.tnp_logo', 'tnf', 'quarter_card', 'texture_clone', 'content/ui/texture/presentation/banners/thursdaynight/endofquarter/tnp_logo', 'mu/presentation/tnf/branding/tnp_logo', _B_MG, 'r5/primetime_pregame/tnf_source_graphics/cd8822751e3a05782819cb251ebd3cbd11c8d1be.casrecord', '66b84841f9c75a7694b3f8764bd87769b1251315326aef38dab13d641217cb28', 'mu/presentation/tnf/branding/tnp_logo', None, 'cloned', {'chunk_guid': '7030cc6a-44a4-bb8c-b88c-abca90069579', 'res_rid': 'b281cbf4980fd627', 'res_payload_rel': 'r5/primetime_pregame/tnf_source_graphics/a816faec210d11f889108cd17decc751e3d1dde2.casrecord'}),
    ('tnf.branding.tnp_logo_shield', 'tnf', 'quarter_card', 'texture_clone', 'content/ui/texture/presentation/banners/thursdaynight/endofquarter/tnp_logo_shield', 'mu/presentation/tnf/branding/tnp_logo_shield', _B_MG, 'r5/primetime_pregame/tnf_source_graphics/13f11d15a7d0a919f0c76b6b48342da4c80a53c1.casrecord', 'b6f950e256dc98c37b9e030f36329be50f9b219884f7f056b1c7e61531962576', 'mu/presentation/tnf/branding/tnp_logo_shield', None, 'cloned', {'chunk_guid': '7a743266-2c8a-bcdf-6d00-0eea3818fcf9', 'res_rid': '0c52ff072a7372dd', 'res_payload_rel': 'r5/primetime_pregame/tnf_source_graphics/45ad390cdd7fa162e546b654bbc8164cd0960279.casrecord'}),
    ('mnf.isolated_logo.logo_generic', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/gametype/logo_generic', 'mu/presentation/mnf/logos/logo_generic', _B_MG, 'r5/primetime_pregame/shared_timeout_logos/logo_generic.mnf.bin', '5a40355640aac071aa80035150bed6d993ccb8c9bdc02c871b460e58842b9146', 'mu/presentation/mnf/logos/logo_generic', None, 'cloned', {'isolated_from_conflicting_shared': True}),
    ('mnf.isolated_logo.logo_eas', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/general/logo_eas', 'mu/presentation/mnf/logos/logo_eas', _B_MG, 'r5/primetime_pregame/shared_timeout_logos/logo_eas.mnf.bin', '46771514ccbbab26c1e6ed5f5713377dcc41b3483008d7bb419dfa5a01ee420c', 'mu/presentation/mnf/logos/logo_eas', None, 'cloned', {'isolated_from_conflicting_shared': True}),
    ('mnf.isolated_logo.logo_eas_madden_black', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/general/logo_eas_madden_black', 'mu/presentation/mnf/logos/logo_eas_madden_black', _B_MG, 'r5/primetime_pregame/shared_timeout_logos/logo_eas_madden_black.mnf.bin', 'ed3b38f1908f6c945886c1d624fa73aaec14fa71f166c249c101d571eaf00d59', 'mu/presentation/mnf/logos/logo_eas_madden_black', None, 'cloned', {'isolated_from_conflicting_shared': True}),
    ('mnf.isolated_logo.logo_eas_madden_white', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/general/logo_eas_madden_white', 'mu/presentation/mnf/logos/logo_eas_madden_white', _B_MG, 'r5/primetime_pregame/shared_timeout_logos/logo_eas_madden_white.mnf.bin', '7723c0f00c0d69e29bb08dfd8c92442359994d8a0ef3776244394fb63ea5779f', 'mu/presentation/mnf/logos/logo_eas_madden_white', None, 'cloned', {'isolated_from_conflicting_shared': True}),
    ('mnf.isolated_logo.logo_nfl', 'mnf', 'banner', 'texture_clone', 'content/broadcastgraphics/textures/logos/general/logo_nfl', 'mu/presentation/mnf/logos/logo_nfl', _B_MG, 'r5/primetime_pregame/shared_timeout_logos/logo_nfl.mnf.bin', 'f143bcc565258c8adf44bb4a7e0fbf611978741aca80eb3e44da76ddee076f85', 'mu/presentation/mnf/logos/logo_nfl', None, 'cloned', {'isolated_from_conflicting_shared': True}),
    ('mnf.movie_ebx.id_player_mn_bg_high', 'mnf', 'movie', 'ebx_edit', 'content/broadcastgraphics/videobg/high/id_player_mn_bg_high', 'content/broadcastgraphics/videobg/high/id_player_mn_bg_high', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/ad89dbb9d78650038818d56ab07e9db36a7f204f.casrecord', 'f33c3d1f705adbed8a1c50cb17ff7b637a7f4a4b82b76051a24579b84dd811f4', None, None, 'in_place', {'media_category': 'other_background_candidates', 'chunk_guid': '27e10e92-c365-d511-54ae-b3d27f53cec4'}),
    ('mnf.movie_chunk.id_player_mn_bg_high', 'mnf', 'movie', 'movie_chunk', '27e10e92-c365-d511-54ae-b3d27f53cec4', 'content/broadcastgraphics/videobg/high/id_player_mn_bg_high#chunk:27e10e92-c365-d511-54ae-b3d27f53cec4', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/04a7fb221656e89980815449db6cd25822b2602d.casrecord', '201583b299d5faa1844eda4d0fe4298c936b535f27613c4fa84332ae0290bb95', None, None, 'in_place', {'media_category': 'other_background_candidates', 'owner_ebx': 'content/broadcastgraphics/videobg/high/id_player_mn_bg_high', 'chunk_guid': '27e10e92-c365-d511-54ae-b3d27f53cec4'}),
    ('mnf.movie_ebx.bumper_halftimereport_mn_night01_intro_high', 'mnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_mn_night01_intro_high', 'content/fmv/ig/high/bumper_halftimereport_mn_night01_intro_high', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/76f7f447a66974b12c4665daf7152a7b2d893459.casrecord', '4dc95bc505bb54d43ed70133b5de034685ff4d37adca8e209f885a64401802d6', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '1eab2fd6-c7d4-71eb-3903-54276e5973ec'}),
    ('mnf.movie_chunk.bumper_halftimereport_mn_night01_intro_high', 'mnf', 'movie', 'movie_chunk', '1eab2fd6-c7d4-71eb-3903-54276e5973ec', 'content/fmv/ig/high/bumper_halftimereport_mn_night01_intro_high#chunk:1eab2fd6-c7d4-71eb-3903-54276e5973ec', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/bdc698906383b585632e6e388ba5f193637ac089.casrecord', 'a8ca218ee3af93ce431e0859dff3a6e9ee0ecac1b91f3d1a4e7d7c2a35be2ca2', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_mn_night01_intro_high', 'chunk_guid': '1eab2fd6-c7d4-71eb-3903-54276e5973ec'}),
    ('mnf.movie_ebx.bumper_halftimereport_mn_night02_loop_high', 'mnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_mn_night02_loop_high', 'content/fmv/ig/high/bumper_halftimereport_mn_night02_loop_high', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/c186162f2634f6f9de90baa73a60c42ac8c5dfb7.casrecord', '0549569d3cbea0dd265168b04cd287f1564e86233e71f3cb9d715341b8c28cdd', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': 'aab6d964-e16e-571f-5df5-e12978963284'}),
    ('mnf.movie_chunk.bumper_halftimereport_mn_night02_loop_high', 'mnf', 'movie', 'movie_chunk', 'aab6d964-e16e-571f-5df5-e12978963284', 'content/fmv/ig/high/bumper_halftimereport_mn_night02_loop_high#chunk:aab6d964-e16e-571f-5df5-e12978963284', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/23a267f177ff466b8e4b108d76366984a6c221f6.casrecord', '67a6c13726a924ca3fee69279a17aa98a202c2857bda53aa2b1f3bbdf616a235', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_mn_night02_loop_high', 'chunk_guid': 'aab6d964-e16e-571f-5df5-e12978963284'}),
    ('mnf.movie_ebx.bumper_halftimereport_mn_night03_outro_high', 'mnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_mn_night03_outro_high', 'content/fmv/ig/high/bumper_halftimereport_mn_night03_outro_high', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/3ddbdef4688a1035496513d328f9b9bc4e69edcd.casrecord', 'd69bca1202b692c7cd0cc76c12f0368a843d93534c79f7c26b073d686ff11e25', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': 'bea7fe01-5788-30ef-7916-878aad37c348'}),
    ('mnf.movie_chunk.bumper_halftimereport_mn_night03_outro_high', 'mnf', 'movie', 'movie_chunk', 'bea7fe01-5788-30ef-7916-878aad37c348', 'content/fmv/ig/high/bumper_halftimereport_mn_night03_outro_high#chunk:bea7fe01-5788-30ef-7916-878aad37c348', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/23a267f177ff466b8e4b108d76366984a6c221f6.casrecord', '67a6c13726a924ca3fee69279a17aa98a202c2857bda53aa2b1f3bbdf616a235', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_mn_night03_outro_high', 'chunk_guid': 'bea7fe01-5788-30ef-7916-878aad37c348'}),
    ('mnf.movie_ebx.bumper_nfl_mn_high', 'mnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_nfl_mn_high', 'content/fmv/ig/high/bumper_nfl_mn_high', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/94829da9dc3a2c07bbf8d9ecdeec727240484c9a.casrecord', 'd8291bba876c2f16ec0c7d88bac67acd7c92aec4ed341a067a31078f832483ef', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'chunk_guid': '0743a3a0-b3bb-4147-4cf6-8e4c34d1e2c8'}),
    ('mnf.movie_chunk.bumper_nfl_mn_high', 'mnf', 'movie', 'movie_chunk', '0743a3a0-b3bb-4147-4cf6-8e4c34d1e2c8', 'content/fmv/ig/high/bumper_nfl_mn_high#chunk:0743a3a0-b3bb-4147-4cf6-8e4c34d1e2c8', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/961cb789cc794eb650d39ca846f5ffe0937ff8ff.casrecord', '7aaad9405f4a44ab23ac3d4dabfb626962607470ea22987885969eddf2ba3206', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'owner_ebx': 'content/fmv/ig/high/bumper_nfl_mn_high', 'chunk_guid': '0743a3a0-b3bb-4147-4cf6-8e4c34d1e2c8'}),
    ('mnf.movie_ebx.logoid_mn_high', 'mnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/logoid_mn_high', 'content/fmv/ig/high/logoid_mn_high', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/63a13c4505266faff3f89dcd15ba75f8d00b5f5e.casrecord', '3276389bf357a210fe4c1812b533866df0e7ed4518279cd25f2b8f24be392df1', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'chunk_guid': '344dbe23-2e4a-0184-b78d-9dfa493eed44'}),
    ('mnf.movie_chunk.logoid_mn_high', 'mnf', 'movie', 'movie_chunk', '344dbe23-2e4a-0184-b78d-9dfa493eed44', 'content/fmv/ig/high/logoid_mn_high#chunk:344dbe23-2e4a-0184-b78d-9dfa493eed44', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/8201c02e313e03db173751519387fa49d029cb04.casrecord', '3f95bbe20daa9934b8334eca3dca8d812c96fe9bc8d7b4d601188d49c1df7723', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'owner_ebx': 'content/fmv/ig/high/logoid_mn_high', 'chunk_guid': '344dbe23-2e4a-0184-b78d-9dfa493eed44'}),
    ('mnf.movie_ebx.wipereplay_mn_in_high', 'mnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/wipereplay_mn_in_high', 'content/fmv/ig/high/wipereplay_mn_in_high', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/2473770a38efcfc1098a50754d902a3aa675a54d.casrecord', 'd1c27699cf6f33bc9cd79e3477f3a9de13e870b9e2940ddadcbcab8ccc021ab6', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '827ce528-0bad-9e41-fdfe-08f34ed4a2d0'}),
    ('mnf.movie_chunk.wipereplay_mn_in_high', 'mnf', 'movie', 'movie_chunk', '827ce528-0bad-9e41-fdfe-08f34ed4a2d0', 'content/fmv/ig/high/wipereplay_mn_in_high#chunk:827ce528-0bad-9e41-fdfe-08f34ed4a2d0', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/c918f69cb5a124c07e598f4081d5aa0bbcc8ec4c.casrecord', '2ba470f6ed370021911505802d33ad40b6bbd13a00a416a212da19f21c39ca5a', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/wipereplay_mn_in_high', 'chunk_guid': '827ce528-0bad-9e41-fdfe-08f34ed4a2d0'}),
    ('mnf.movie_ebx.wipereplay_mn_out_high', 'mnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/wipereplay_mn_out_high', 'content/fmv/ig/high/wipereplay_mn_out_high', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/c14f87690cc1f56a74c5a409cd9e3dd741254789.casrecord', '8a1afad5d98c3dc5a4e6926d8bc7dd69ed5d9f3f9c834fc99c3360a1ddcbfecb', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '20991bff-4017-403d-660b-ee2e417873a0'}),
    ('mnf.movie_chunk.wipereplay_mn_out_high', 'mnf', 'movie', 'movie_chunk', '20991bff-4017-403d-660b-ee2e417873a0', 'content/fmv/ig/high/wipereplay_mn_out_high#chunk:20991bff-4017-403d-660b-ee2e417873a0', _B_NONE, 'r5/primetime_pregame/mnf_media_cas/80088a15c617d032ccbea24fa51caceeb2c514dc.casrecord', '62909cefbe51d77724611e670231b172ea0b370f4deb15ab20c49fce1db500c6', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/wipereplay_mn_out_high', 'chunk_guid': '20991bff-4017-403d-660b-ee2e417873a0'}),
    ('snf.movie_ebx.l3_pregame_matchup_sn_bg_high', 'snf', 'movie', 'ebx_edit', 'content/broadcastgraphics/videobg/high/l3_pregame_matchup_sn_bg_high', 'content/broadcastgraphics/videobg/high/l3_pregame_matchup_sn_bg_high', _B_NONE, 'r5/primetime_pregame/snf_media_cas/36d7812bd33d0a39f4ab90a2951db2c2f6c559a6.casrecord', '3294d12e350342e3a410e59de039cf6e8429e04a3b5cdfda319d0ddcae75dc60', None, None, 'in_place', {'media_category': 'matchup_background', 'chunk_guid': 'ce1d4fcb-b5f0-61e2-9f28-ca0641a9772c'}),
    ('snf.movie_chunk.l3_pregame_matchup_sn_bg_high', 'snf', 'movie', 'movie_chunk', 'ce1d4fcb-b5f0-61e2-9f28-ca0641a9772c', 'content/broadcastgraphics/videobg/high/l3_pregame_matchup_sn_bg_high#chunk:ce1d4fcb-b5f0-61e2-9f28-ca0641a9772c', _B_NONE, 'r5/primetime_pregame/snf_media_cas/7bb59e7fa40dd11e94abf2181a47c97951924fcf.casrecord', '14a70970048c898b11e5eea8ab3ab2c70a4ad0f856b6d6d37a340c91005f9622', None, None, 'in_place', {'media_category': 'matchup_background', 'owner_ebx': 'content/broadcastgraphics/videobg/high/l3_pregame_matchup_sn_bg_high', 'chunk_guid': 'ce1d4fcb-b5f0-61e2-9f28-ca0641a9772c'}),
    ('snf.movie_ebx.bumper_halftimereport_sn_night01_intro_high', 'snf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_sn_night01_intro_high', 'content/fmv/ig/high/bumper_halftimereport_sn_night01_intro_high', _B_NONE, 'r5/primetime_pregame/snf_media_cas/18ee1072e694e60b3088875218b02ab381484a7d.casrecord', '30015a2211c09176ad9b65d687e87ce4f8e0ed92c1b50001d343b651e202778c', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '0f9eca9f-17a3-227e-2a1a-479a1a145c70'}),
    ('snf.movie_chunk.bumper_halftimereport_sn_night01_intro_high', 'snf', 'movie', 'movie_chunk', '0f9eca9f-17a3-227e-2a1a-479a1a145c70', 'content/fmv/ig/high/bumper_halftimereport_sn_night01_intro_high#chunk:0f9eca9f-17a3-227e-2a1a-479a1a145c70', _B_NONE, 'r5/primetime_pregame/snf_media_cas/d19763f541053f7ddd1e529945a256b25cff123e.casrecord', 'b94d2aace8d44d5e1e50c72e287e77589c7ae0009e13e14fb0191f23ba82bc4e', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_sn_night01_intro_high', 'chunk_guid': '0f9eca9f-17a3-227e-2a1a-479a1a145c70'}),
    ('snf.movie_ebx.bumper_halftimereport_sn_night02_loop_high', 'snf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_sn_night02_loop_high', 'content/fmv/ig/high/bumper_halftimereport_sn_night02_loop_high', _B_NONE, 'r5/primetime_pregame/snf_media_cas/c5ce7958880b2d8618ec4ee4dcf243060d21f7ea.casrecord', '82de000ff59caa21ddca2325596318cec30e259e74d31eefbb3530d7a26776ea', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '6c7ab1ee-39ac-17a1-b5ec-08906dcc2c9c'}),
    ('snf.movie_chunk.bumper_halftimereport_sn_night02_loop_high', 'snf', 'movie', 'movie_chunk', '6c7ab1ee-39ac-17a1-b5ec-08906dcc2c9c', 'content/fmv/ig/high/bumper_halftimereport_sn_night02_loop_high#chunk:6c7ab1ee-39ac-17a1-b5ec-08906dcc2c9c', _B_NONE, 'r5/primetime_pregame/snf_media_cas/c0f6d9ceca550d129fba353dc2e4954974941eb8.casrecord', '3edf16bcd665ced04ceef37726ff1abe62e06d26f49d3b30d30189a3f7afe3c5', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_sn_night02_loop_high', 'chunk_guid': '6c7ab1ee-39ac-17a1-b5ec-08906dcc2c9c'}),
    ('snf.movie_ebx.bumper_halftimereport_sn_night03_outro_high', 'snf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_sn_night03_outro_high', 'content/fmv/ig/high/bumper_halftimereport_sn_night03_outro_high', _B_NONE, 'r5/primetime_pregame/snf_media_cas/9050344751c332c03bdf9b4c8398e56587b74b77.casrecord', '5a87a9be1eab8b3072f168b8e6dcfee9076838c9954c96c166611324736c1f3c', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': 'ecad4330-3e4c-2a4e-ca03-a5a82d2dbd40'}),
    ('snf.movie_chunk.bumper_halftimereport_sn_night03_outro_high', 'snf', 'movie', 'movie_chunk', 'ecad4330-3e4c-2a4e-ca03-a5a82d2dbd40', 'content/fmv/ig/high/bumper_halftimereport_sn_night03_outro_high#chunk:ecad4330-3e4c-2a4e-ca03-a5a82d2dbd40', _B_NONE, 'r5/primetime_pregame/snf_media_cas/b67f066e4fbcaa0cbde1b47fe91e5a7398acd36d.casrecord', 'a1cb680fa12141a238f4fec6744379043a12ce8cca46b626113784b45f8ba63a', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_sn_night03_outro_high', 'chunk_guid': 'ecad4330-3e4c-2a4e-ca03-a5a82d2dbd40'}),
    ('snf.movie_ebx.bumper_nfl_sn_high', 'snf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_nfl_sn_high', 'content/fmv/ig/high/bumper_nfl_sn_high', _B_NONE, 'r5/primetime_pregame/snf_media_cas/b074cb8116a735c98f6557371a310b9fdc7f0f77.casrecord', 'b6055dc659d8af1623a382df74612b59b95ae5967316f033f4ff87e4d9ba4d99', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'chunk_guid': 'be2012ca-3e43-e984-ef4d-a5d8147ccf3c'}),
    ('snf.movie_chunk.bumper_nfl_sn_high', 'snf', 'movie', 'movie_chunk', 'be2012ca-3e43-e984-ef4d-a5d8147ccf3c', 'content/fmv/ig/high/bumper_nfl_sn_high#chunk:be2012ca-3e43-e984-ef4d-a5d8147ccf3c', _B_NONE, 'r5/primetime_pregame/snf_media_cas/a39d5347ba326ee455a85f3943722b586ba6577f.casrecord', 'f4f10814962db0e15eb0ce1dc0997eaaa7e787fcfc83187f6f7a0ae85e97ce62', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'owner_ebx': 'content/fmv/ig/high/bumper_nfl_sn_high', 'chunk_guid': 'be2012ca-3e43-e984-ef4d-a5d8147ccf3c'}),
    ('snf.movie_ebx.logoid_sn_high', 'snf', 'movie', 'ebx_edit', 'content/fmv/ig/high/logoid_sn_high', 'content/fmv/ig/high/logoid_sn_high', _B_NONE, 'r5/primetime_pregame/snf_media_cas/1748e19a61828325cccc50faca5cbe62e605561f.casrecord', 'dea3e1e50c345109d58c634fb426162ca7a6225c3d4cc28e5fe561f2e42a0c9d', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'chunk_guid': '954311d4-016a-b762-45ae-fa74d2e29d2c'}),
    ('snf.movie_chunk.logoid_sn_high', 'snf', 'movie', 'movie_chunk', '954311d4-016a-b762-45ae-fa74d2e29d2c', 'content/fmv/ig/high/logoid_sn_high#chunk:954311d4-016a-b762-45ae-fa74d2e29d2c', _B_NONE, 'r5/primetime_pregame/snf_media_cas/531d11fec4418209136e08ac90a4137144b0d063.casrecord', 'c22394e53f3bd352ecd6446be250049297ee3fbc98865c18a46f07b28bbc1b51', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'owner_ebx': 'content/fmv/ig/high/logoid_sn_high', 'chunk_guid': '954311d4-016a-b762-45ae-fa74d2e29d2c'}),
    ('snf.movie_ebx.wipereplay_sn_in_high', 'snf', 'movie', 'ebx_edit', 'content/fmv/ig/high/wipereplay_sn_in_high', 'content/fmv/ig/high/wipereplay_sn_in_high', _B_NONE, 'r5/primetime_pregame/snf_media_cas/2bb575d6b6996ccef47b9be7bbeb6394a6b02bb5.casrecord', 'e711adb9b8eb202a1506f1814556605bc18f9bff2239ba5ecff91a57207b5609', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '67e15cc1-ba0a-374d-9b21-cec1b2ef6abc'}),
    ('snf.movie_chunk.wipereplay_sn_in_high', 'snf', 'movie', 'movie_chunk', '67e15cc1-ba0a-374d-9b21-cec1b2ef6abc', 'content/fmv/ig/high/wipereplay_sn_in_high#chunk:67e15cc1-ba0a-374d-9b21-cec1b2ef6abc', _B_NONE, 'r5/primetime_pregame/snf_media_cas/4db01c7192d99f2c3e089430aca56c6fd19a7616.casrecord', '044f85d80e37eafeaecbbd0616879d61a08dc483b96586032f31bf79a15469f5', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/wipereplay_sn_in_high', 'chunk_guid': '67e15cc1-ba0a-374d-9b21-cec1b2ef6abc'}),
    ('snf.movie_ebx.wipereplay_sn_out_high', 'snf', 'movie', 'ebx_edit', 'content/fmv/ig/high/wipereplay_sn_out_high', 'content/fmv/ig/high/wipereplay_sn_out_high', _B_NONE, 'r5/primetime_pregame/snf_media_cas/bb3048e57f1867480983e630a524093f7c4187b1.casrecord', '0771dd20d8c4bc1a2a2deff57f5a1d8d5322949cff64193a77b789e37f5e87b4', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '02ab0a42-4c2b-646c-68eb-95609f588cd8'}),
    ('snf.movie_chunk.wipereplay_sn_out_high', 'snf', 'movie', 'movie_chunk', '02ab0a42-4c2b-646c-68eb-95609f588cd8', 'content/fmv/ig/high/wipereplay_sn_out_high#chunk:02ab0a42-4c2b-646c-68eb-95609f588cd8', _B_NONE, 'r5/primetime_pregame/snf_media_cas/5804c3f45a3e768657c933dd2de542f0385bbd42.casrecord', 'dce3157299b250b3a34e33b993e55460e59f185da60537da9450ba299ac14de5', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/wipereplay_sn_out_high', 'chunk_guid': '02ab0a42-4c2b-646c-68eb-95609f588cd8'}),
    ('tnf.movie_ebx.l3_pregame_matchup_tn_bg_high', 'tnf', 'movie', 'ebx_edit', 'content/broadcastgraphics/videobg/high/l3_pregame_matchup_tn_bg_high', 'content/broadcastgraphics/videobg/high/l3_pregame_matchup_tn_bg_high', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/b5b3142b8bd6343fd545c58c129066a9fb671a74.casrecord', 'f12b7018062a7b611880aae3583fac3185d61f294eb43da159ab089a065eca50', None, None, 'in_place', {'media_category': 'matchup_background', 'chunk_guid': '14c67729-58dc-f6aa-f394-74c1bd3638f0'}),
    ('tnf.movie_chunk.l3_pregame_matchup_tn_bg_high', 'tnf', 'movie', 'movie_chunk', '14c67729-58dc-f6aa-f394-74c1bd3638f0', 'content/broadcastgraphics/videobg/high/l3_pregame_matchup_tn_bg_high#chunk:14c67729-58dc-f6aa-f394-74c1bd3638f0', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/d95a6cb5cc0145d1998bebb08d944a83eb6c3497.casrecord', '277671fbf65c05d0150ddcacebad0badd13f57fca8d13bd07331fb37cb36469a', None, None, 'in_place', {'media_category': 'matchup_background', 'owner_ebx': 'content/broadcastgraphics/videobg/high/l3_pregame_matchup_tn_bg_high', 'chunk_guid': '14c67729-58dc-f6aa-f394-74c1bd3638f0'}),
    ('tnf.movie_ebx.bumper_halftimereport_tn_night01_intro_high', 'tnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_tn_night01_intro_high', 'content/fmv/ig/high/bumper_halftimereport_tn_night01_intro_high', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/7e4b09d450b9762714f32c36fce5332917e1773c.casrecord', '6d67dc6615805c55789c5c1008bac8eb38d19a185d1e22bf09de1e07320d9273', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '82c647a1-6b9d-f6bb-d937-11cfe6676b1c'}),
    ('tnf.movie_chunk.bumper_halftimereport_tn_night01_intro_high', 'tnf', 'movie', 'movie_chunk', '82c647a1-6b9d-f6bb-d937-11cfe6676b1c', 'content/fmv/ig/high/bumper_halftimereport_tn_night01_intro_high#chunk:82c647a1-6b9d-f6bb-d937-11cfe6676b1c', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/ae35b28052d51bb3c0d53dee2753b8b2c1a9953c.casrecord', 'fdad846fc09dc90522653ddca0b1e2139c8a0f8e8f4050d4cd412c3b7818c623', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_tn_night01_intro_high', 'chunk_guid': '82c647a1-6b9d-f6bb-d937-11cfe6676b1c'}),
    ('tnf.movie_ebx.bumper_halftimereport_tn_night02_loop_high', 'tnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_tn_night02_loop_high', 'content/fmv/ig/high/bumper_halftimereport_tn_night02_loop_high', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/aa418d1d26355aae4cb4a28a8fece9d868165ffb.casrecord', '4c29974e3bb1c2e387b1b8b0da5d1669a9f32a8eda309370e30ac8907f0b5be2', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '929b3236-273c-77f3-057f-a8a7c2ec17d4'}),
    ('tnf.movie_chunk.bumper_halftimereport_tn_night02_loop_high', 'tnf', 'movie', 'movie_chunk', '929b3236-273c-77f3-057f-a8a7c2ec17d4', 'content/fmv/ig/high/bumper_halftimereport_tn_night02_loop_high#chunk:929b3236-273c-77f3-057f-a8a7c2ec17d4', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/3043c5dbfbf152eb0ddbf717fe367747eb49970c.casrecord', '0f503b031fc524ddbcf80cb9b850a614593e7f95d13cef52834fd347b98a0d51', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_tn_night02_loop_high', 'chunk_guid': '929b3236-273c-77f3-057f-a8a7c2ec17d4'}),
    ('tnf.movie_ebx.bumper_halftimereport_tn_night03_outro_high', 'tnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_halftimereport_tn_night03_outro_high', 'content/fmv/ig/high/bumper_halftimereport_tn_night03_outro_high', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/ad9ef0aad08ba3add4514bf9f691205ed28db877.casrecord', '9c1a205345b945768f6f8adaca1bb8bfe3335a5dd4bd3930c56a8408a7cbf832', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': 'e79a2204-c07d-cb1a-b313-ada84095e464'}),
    ('tnf.movie_chunk.bumper_halftimereport_tn_night03_outro_high', 'tnf', 'movie', 'movie_chunk', 'e79a2204-c07d-cb1a-b313-ada84095e464', 'content/fmv/ig/high/bumper_halftimereport_tn_night03_outro_high#chunk:e79a2204-c07d-cb1a-b313-ada84095e464', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/6d4560f556305f9a4bbc845a8cec88f1821776b3.casrecord', '3b570b3bf97bdbec0f7ce43ac7ad7370dba23c7138cca3725b82a9fa21135a21', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/bumper_halftimereport_tn_night03_outro_high', 'chunk_guid': 'e79a2204-c07d-cb1a-b313-ada84095e464'}),
    ('tnf.movie_ebx.bumper_nfl_tn_high', 'tnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/bumper_nfl_tn_high', 'content/fmv/ig/high/bumper_nfl_tn_high', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/5677f008a12fad7a451840cafed6b0390d4b5e9d.casrecord', 'fc20e83015a7d478837d78d4d8ee3c520910bc95273e1218f45d7aeae60c3c29', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'chunk_guid': '28963448-87b9-310c-fdbf-caab64015818'}),
    ('tnf.movie_chunk.bumper_nfl_tn_high', 'tnf', 'movie', 'movie_chunk', '28963448-87b9-310c-fdbf-caab64015818', 'content/fmv/ig/high/bumper_nfl_tn_high#chunk:28963448-87b9-310c-fdbf-caab64015818', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/b6778e7d2d2dac1927e4d198bf592cfb9ca8b2ac.casrecord', '4c3d813866d4764fb24bfe6b0795f5833464872b2b9c2afc50a0671e8e6f2816', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'owner_ebx': 'content/fmv/ig/high/bumper_nfl_tn_high', 'chunk_guid': '28963448-87b9-310c-fdbf-caab64015818'}),
    ('tnf.movie_ebx.logoid_tn_high', 'tnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/logoid_tn_high', 'content/fmv/ig/high/logoid_tn_high', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/fab665665cd1d766bcf48fd15fc84d9343de7476.casrecord', '4c639f01bcb24afca379a9bc1a741f7f7fbc12d36a54bc2cc73feeb886e4d140', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'chunk_guid': '275875d2-d14e-2926-3e2b-3c48af0acf20'}),
    ('tnf.movie_chunk.logoid_tn_high', 'tnf', 'movie', 'movie_chunk', '275875d2-d14e-2926-3e2b-3c48af0acf20', 'content/fmv/ig/high/logoid_tn_high#chunk:275875d2-d14e-2926-3e2b-3c48af0acf20', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/18643454bc935b2835ba9b23095fd2cb518dde72.casrecord', 'c141b49f2bd0b04a410712a4777f3701696ad5a40ff3c5f3301fdb0c4b3f09de', None, None, 'in_place', {'media_category': 'league_bumper_or_logo_candidates', 'owner_ebx': 'content/fmv/ig/high/logoid_tn_high', 'chunk_guid': '275875d2-d14e-2926-3e2b-3c48af0acf20'}),
    ('tnf.movie_ebx.wipereplay_tn_in_high', 'tnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/wipereplay_tn_in_high', 'content/fmv/ig/high/wipereplay_tn_in_high', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/cfb6ed02decf43d9a58e9d7180b5f2ef37c5013e.casrecord', '82ac3c765e73c3bd457d179f8456a4283ee933a309dfc202028b6295fa88dcc0', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': '9ab9284d-abd6-48ae-f4da-9c90419f34fc'}),
    ('tnf.movie_chunk.wipereplay_tn_in_high', 'tnf', 'movie', 'movie_chunk', '9ab9284d-abd6-48ae-f4da-9c90419f34fc', 'content/fmv/ig/high/wipereplay_tn_in_high#chunk:9ab9284d-abd6-48ae-f4da-9c90419f34fc', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/099a1fd5ef025c452842750607ee64c383834bc0.casrecord', '5629e5538db889bc58630ec3787760a4933fc796b13d7950c6c5f9f9f63c2f76', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/wipereplay_tn_in_high', 'chunk_guid': '9ab9284d-abd6-48ae-f4da-9c90419f34fc'}),
    ('tnf.movie_ebx.wipereplay_tn_out_high', 'tnf', 'movie', 'ebx_edit', 'content/fmv/ig/high/wipereplay_tn_out_high', 'content/fmv/ig/high/wipereplay_tn_out_high', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/80fe0f6d0c7816cf8a707be0007c9849c4e6e379.casrecord', '3eab1d0647da1dda135cd746565ec15a23c84b7a554807dc83dff675c5bea1e4', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'chunk_guid': 'fbb0e89b-3eff-0849-5202-446caf334ba8'}),
    ('tnf.movie_chunk.wipereplay_tn_out_high', 'tnf', 'movie', 'movie_chunk', 'fbb0e89b-3eff-0849-5202-446caf334ba8', 'content/fmv/ig/high/wipereplay_tn_out_high#chunk:fbb0e89b-3eff-0849-5202-446caf334ba8', _B_NONE, 'r5/primetime_pregame/tnf_media_cas/7cf15a854ec4bb57a715b7bf6284356f69ccf51e.casrecord', '4e215dc4c7ef027c6292344f5c0eb20cef526a6beffda66d530244eb56944168', None, None, 'in_place', {'media_category': 'halftime_or_replay', 'owner_ebx': 'content/fmv/ig/high/wipereplay_tn_out_high', 'chunk_guid': 'fbb0e89b-3eff-0849-5202-446caf334ba8'}),
)
