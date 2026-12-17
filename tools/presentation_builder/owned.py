"""Mu-owned presentation replacements for the D52 P8-13 residual 50 specs (D52, 2026-12-17).

JR's D52 decision ("generate Mu owned replacements for all 50") replaces the last 50
D51-unmapped recovered-baseline presentation specs with Mu-owned assets:

- 15 owned EBX specs (`source_origin == "owned"`, kind `ebx_clone`): structural clones of a
  proven vanilla 3495249 RimeWidgetBlueprint / LogicPrefabBlueprint template.  No recovered
  baseline payload is read, staged or imported.  Where vanilla has no exact graph/template
  (CBS custom HUD sub-widgets, TNF/SNF quarter-and-clock, BottomlineTicker SuperSimObserver /
  GameWidget), the closest compatible vanilla asset is the structural base and the recipe
  records the exact PC MmcHarness readback / authored-graph evidence still needed.
- 35 owned textures (`source_origin == "owned"`, kind `texture_clone`): deterministic,
  procedurally generated Mu-owned BC7_UNORM / mip-1 DX10 DDS art whose width, height and
  pixel format preserve the recovered role's expectations (the 24 custom HUD/quarter-card
  texture rows' 184-byte RES descriptors, and the 11 recovered TextureAsset EBX rows that
  were miscategorised as `ebx_clone` — 10 PlayoffWM2 corner EBXs + CBS TickerScoreBox — whose
  EBXD width/height fields and matching recovered RES descriptors are 960x220 / 276x224
  BC7_UNORM mip 1).  Each is imported onto a structural clone of a real vanilla 3495249
  TextureAsset template that is BC7_UNORM (RenderFormat 66).  No recovered pixels are staged
  or imported.

The generator is pure Python and deterministic; `tests/fixtures/dynamic_presentation/
owned_replacements_3495249.json` pins the per-key recipe, template, expected dimensions /
format / mips and generated DDS SHA-256.
"""

from __future__ import annotations

import hashlib
import struct
from typing import Any

from .texture import build_dds_data, texture_mip_chain_bytes

OWNED_SCHEMA_VERSION = 1

# Real vanilla 3495249 TextureAsset templates whose recovered RES descriptors are
# RenderFormat 66 (BC7_UNORM), verified against data/mod_builds/_index/madden27_assets.sqlite.
# They are structural clone bases only; the imported pixels are the generated Mu-owned art.
OWNED_TEXTURE_TEMPLATES: tuple[str, ...] = (
    "presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1",
    "content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_mondaynightlogo",
    "presentation/banners/screens/maddenhero/textures/watermark/mnp_logo_secondary1",
    "ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/texture/scorehud_mn_mnp_140",
    "ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/texture/scorehud_mn_mnp_glow_140",
    "content/broadcastgraphics/textures/logos/gametype/logo_mn_short",
    "content/ui/texture/presentation/banners/halftime/aroundtheleage/mnp_logo_secondary",
    "content/broadcastgraphics/textures/logos/gametype/logo_mn_long",
    "content/broadcastgraphics/textures/logos/gametype/logo_mn_stacked",
    "content/broadcastgraphics/textures/logos/gametype/logo_mn_short_black",
    "content/ui/texture/presentation/banners/gamescoresmall/gss_mnp_logo",
    "presentation/banners/screens/mondaynight/textures/playerbanner/mnp",
    "content/broadcastgraphics/textures/logos/gametype/logo_mn_short_white",
    "content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_sundaynightlogo",
    "content/ui/widgets/scorehud/sundaynight/snplogo_sn",
    "presentation/banners/screens/maddenhero/textures/watermark/snp_logo_secondary1",
    "content/broadcastgraphics/textures/logos/gametype/logo_sn_short",
    "content/ui/texture/presentation/banners/halftime/aroundtheleage/snp_logo_secondary",
    "content/broadcastgraphics/textures/logos/gametype/logo_sn_short_outline",
    "content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_thursdaynightlogo",
    "ui/screen/ingame/scorehud/eatheme/customhud/thursdaynight/scorehud_shield_tn",
    "presentation/banners/screens/maddenhero/textures/watermark/tnp_logo_secondaryb1",
    "content/ui/texture/presentation/banners/halftime/aroundtheleage/tnp_logo_secondary1",
    "content/broadcastgraphics/textures/logos/gametype/logo_tn_short",
    "content/ui/texture/presentation/banners/thursdaynight/endofquarter/tnp_logo_short",
    "content/ui/texture/presentation/banners/thursdaynight/endofquarter/tnp_logo",
    "content/ui/texture/presentation/banners/thursdaynight/endofquarter/tnp_logo_shield",
    "content/broadcastgraphics/textures/logos/gametype/logo_generic",
    "content/broadcastgraphics/textures/logos/general/logo_eas",
    "content/broadcastgraphics/textures/logos/general/logo_eas_madden_black",
    "content/broadcastgraphics/textures/logos/general/logo_eas_madden_white",
)

# Index-verified EBX type of each structural TextureAsset template (all in the 3495249 index).
OWNED_TEXTURE_TEMPLATE_TYPES: dict[str, str] = {
    "content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_mondaynightlogo": "ImageLibraryTexture",
    "content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_sundaynightlogo": "ImageLibraryTexture",
    "content/ui/imageassetlibraries/global/icons/assets/logos/icon_logos_thursdaynightlogo": "ImageLibraryTexture",
}

# Palettes (RGBA, 8-bit).  BC7 mode 6 uses one shared p-bit for all four channels of an
# endpoint, so every palette colour keeps all four channels the same parity (all even or
# all odd) and is encoded exactly with no rounding.
PALETTES: dict[str, tuple[tuple[int, int, int, int], ...]] = {
    "cbs_dark": ((10, 22, 46, 254), (22, 86, 178, 254), (6, 12, 26, 254)),
    "cbs_glow": ((22, 86, 178, 254), (246, 202, 80, 254)),
    "cbs_plate": ((236, 240, 244, 254), (10, 22, 46, 254), (22, 86, 178, 254)),
    "cbs_wordmark": ((10, 22, 46, 254), (246, 202, 80, 254), (236, 240, 244, 254)),
    "cbs_eye_neg": ((0, 0, 0, 0), (10, 22, 46, 254)),
    "cbs_eye_pos": ((0, 0, 0, 0), (246, 202, 80, 254)),
    "cbs_panel": ((10, 22, 46, 254), (22, 86, 178, 254), (236, 240, 244, 254)),
    "fox_dark": ((18, 26, 42, 254), (24, 68, 132, 254), (6, 10, 20, 254)),
    "fox_blue": ((24, 68, 132, 254), (72, 152, 224, 254)),
    "fox_pip": ((0, 0, 0, 0), (150, 158, 170, 254)),
    "fox_pip_used": ((0, 0, 0, 0), (72, 152, 224, 254)),
    "corner_cbs": ((0, 0, 0, 0), (236, 240, 244, 254), (22, 86, 178, 254)),
    "corner_fox": ((0, 0, 0, 0), (250, 252, 254, 254), (24, 68, 132, 254)),
    "corner_tnf": ((0, 0, 0, 0), (250, 252, 254, 254), (72, 152, 224, 254)),
    "corner_snf": ((0, 0, 0, 0), (250, 252, 254, 254), (24, 68, 132, 254)),
    "corner_mnf": ((0, 0, 0, 0), (250, 252, 254, 254), (220, 52, 44, 254)),
    "ticker_box": ((18, 26, 42, 254), (236, 240, 244, 254), (22, 86, 178, 254)),
}

# Recovered baseline asset type / derivation note shared by the 10 corner EBX specs and
# CBS TickerScoreBox: the recovered payload is a TextureAsset EBX (EBXD carries width/height
# at 0x54/0x58, matching recovered 960x220 / 276x224 BC7_UNORM mip-1 RES descriptors), not a
# RimeWidgetBlueprint.  They enter the owned model as generated-texture recipes.
_RECLASSIFIED_TEXTURE_NOTE = (
    "recovered payload is a TextureAsset EBX (not a RimeWidgetBlueprint): EBXD width/height "
    "fields at 0x54/0x58 match recovered baseline BC7_UNORM mip-1 RES descriptors, so this "
    "D52 row is reclassified to an owned generated-texture recipe"
)

_TEXTURE_TEMPLATE_INDEX = {
    "cbs.hud_selective.tex.scorehud_mh_darktab_cbs": 0,
    "cbs.hud_selective.tex.scorehud_mh_flagbargloss_cbs": 1,
    "cbs.hud_selective.tex.scorehud_mh_flaggloweraser_cbs": 2,
    "cbs.hud_selective.tex.scorehud_mh_flagglowhexagon_cbs": 3,
    "cbs.hud_selective.tex.scorehud_mh_flatwhiteplate_cbs": 4,
    "cbs.hud_selective.tex.scorehud_mh_kickoffentryeyenegative_cbs": 5,
    "cbs.hud_selective.tex.scorehud_mh_kickoffentryeyepositive_cbs": 6,
    "cbs.hud_selective.tex.scorehud_mh_nodowndistancewordmark_cbs": 7,
    "cbs.hud_selective.tex.scorehud_mh_playclockbox_cbs": 8,
    "cbs.hud_selective.tex.scorehud_mh_playerstatspanel_cbs": 9,
    "cbs.hud_selective.tex.scorehud_mh_scorebargloss_cbs": 10,
    "cbs.hud_selective.tex.scorehud_mh_teamtab_cbs": 11,
    "fox.scorebug.scorehud_mh_bottomfade_fox": 12,
    "fox.scorebug.scorehud_mh_downbackgroundunused_fox": 13,
    "fox.scorebug.scorehud_mh_flagbox_fox": 14,
    "fox.scorebug.scorehud_mh_flagchevronleft_fox": 15,
    "fox.scorebug.scorehud_mh_flagchevronright_fox": 16,
    "fox.scorebug.scorehud_mh_flaghexagon_fox": 17,
    "fox.scorebug.scorehud_mh_scoredigitgradient_fox": 18,
    "fox.scorebug.scorehud_mh_timeoutpip_fox": 19,
    "fox.scorebug.scorehud_mh_timeoutpipused_fox": 20,
    "fox.quarter_card.championship_corner_fox": 21,
    "fox.quarter_card.divisional_corner_fox": 22,
    "fox.quarter_card.wildcard_corner_fox": 23,
    "cbs.omission.championship_corner_cbs": 24,
    "cbs.omission.divisional_corner_cbs": 25,
    "cbs.omission.wildcard_corner_cbs": 26,
    "cbs.omission.scorehud_mh_tickerscorebox_cbs": 27,
    "tnf.quarter_card.wildcard_corner_primevideo": 28,
    "snf.quarter_card.wildcard_corner_nbc": 29,
    "snf.quarter_card.divisional_corner_nbc": 30,
    "snf.quarter_card.championship_corner_nbc": 0,
    "mnf.quarter_card.wildcard_corner_espn": 1,
    "mnf.quarter_card.divisional_corner_espn": 2,
    "mnf.quarter_card.championship_corner_espn": 3,
}

# key: (group, width, height, style, palette, pc_readback_required, derivation, notes)
_TEXTURE_ROWS: dict[str, tuple[str, int, int, str, str, bool, str, str]] = {
    # 12 CBS HUD scorebug textures (184-byte recovered RES descriptors, RenderFormat 66)
    "cbs.hud_selective.tex.scorehud_mh_darktab_cbs": (
        "scorebug_texture_cbs", 776, 104, "horizontal_bands", "cbs_dark", False,
        "recovered RES descriptor r5/cbs/decoded/33beb84200eab88e36488ba9c201f027f18d8be0.bin: 776x104 BC7_UNORM mip1",
        "CBS dark tab plate owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_flagbargloss_cbs": (
        "scorebug_texture_cbs", 580, 116, "gradient_v", "cbs_glow", False,
        "recovered RES descriptor r5/cbs/decoded/a5747f29bf39ee2de9594a1fd60d889eb5e86497.bin: 580x116 BC7_UNORM mip1",
        "CBS flag bar gloss owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_flaggloweraser_cbs": (
        "scorebug_texture_cbs", 512, 128, "fade_h", "cbs_glow", False,
        "recovered RES descriptor r5/cbs/decoded/56be725fcec0a3ba6050b84e9d64f282f0daaeb2.bin: 512x128 BC7_UNORM mip1",
        "CBS flag glow eraser owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_flagglowhexagon_cbs": (
        "scorebug_texture_cbs", 512, 128, "hex", "cbs_glow", False,
        "recovered RES descriptor r5/cbs/decoded/9fda024995541863123cff4ef3a26d01b1f00fd0.bin: 512x128 BC7_UNORM mip1",
        "CBS flag glow hexagon owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_flatwhiteplate_cbs": (
        "scorebug_texture_cbs", 64, 64, "solid", "cbs_plate", False,
        "recovered RES descriptor r5/cbs/decoded/390d4977b698a349e3383095b6edd52065a19ca9.bin: 64x64 BC7_UNORM mip1",
        "CBS flat white plate owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_kickoffentryeyenegative_cbs": (
        "scorebug_texture_cbs", 64, 64, "pip", "cbs_eye_neg", False,
        "recovered RES descriptor r5/cbs/decoded/abb34de71ffeec7c0600d05664c3c43b6c863255.bin: 64x64 BC7_UNORM mip1",
        "CBS kickoff entry eye (negative) owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_kickoffentryeyepositive_cbs": (
        "scorebug_texture_cbs", 64, 64, "pip", "cbs_eye_pos", False,
        "recovered RES descriptor r5/cbs/decoded/7ad0bea501784f370960c1d53cbdbe81dfcf3deb.bin: 64x64 BC7_UNORM mip1",
        "CBS kickoff entry eye (positive) owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_nodowndistancewordmark_cbs": (
        "scorebug_texture_cbs", 580, 116, "wordmark", "cbs_wordmark", False,
        "recovered RES descriptor r5/cbs/decoded/a97529eb8a065ed360b71bbb33769893580fd205.bin: 580x116 BC7_UNORM mip1",
        "CBS no-down-distance wordmark plate owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_playclockbox_cbs": (
        "scorebug_texture_cbs", 188, 200, "frame", "cbs_dark", False,
        "recovered RES descriptor r5/cbs/decoded/4062307579a38ee36ef362de00bf33c630b8c4cd.bin: 188x200 BC7_UNORM mip1",
        "CBS play clock box owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_playerstatspanel_cbs": (
        "scorebug_texture_cbs", 924, 340, "bars", "cbs_panel", False,
        "recovered RES descriptor r5/cbs/decoded/f65449c89378d514d50ae4a9d597be3044a7d357.bin: 924x340 BC7_UNORM mip1",
        "CBS player stats panel owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_scorebargloss_cbs": (
        "scorebug_texture_cbs", 816, 116, "gradient_v", "cbs_glow", False,
        "recovered RES descriptor r5/cbs/decoded/e9dd0ceb267a742ef1caeb5f3697d46f5121f36b.bin: 816x116 BC7_UNORM mip1",
        "CBS score bar gloss owned procedural art",
    ),
    "cbs.hud_selective.tex.scorehud_mh_teamtab_cbs": (
        "scorebug_texture_cbs", 776, 104, "horizontal_bands", "cbs_dark", False,
        "recovered RES descriptor r5/cbs/decoded/518e518e36a9c95d9f11195ea5593ca248583a34.bin: 776x104 BC7_UNORM mip1",
        "CBS team tab owned procedural art",
    ),
    # 9 FOX HUD scorebug textures
    "fox.scorebug.scorehud_mh_bottomfade_fox": (
        "scorebug_texture_fox", 512, 128, "fade_v", "fox_blue", False,
        "recovered RES descriptor r5/fox/decoded/7d207a6615aea699d4f43d2fd23ca64ad368597f.bin: 512x128 BC7_UNORM mip1",
        "FOX bottom fade owned procedural art",
    ),
    "fox.scorebug.scorehud_mh_downbackgroundunused_fox": (
        "scorebug_texture_fox", 448, 80, "horizontal_bands", "fox_dark", False,
        "recovered RES descriptor r5/fox/decoded/2cf09dac5feb90ac158f00b69c2b84536a058879.bin: 448x80 BC7_UNORM mip1",
        "FOX down background owned procedural art",
    ),
    "fox.scorebug.scorehud_mh_flagbox_fox": (
        "scorebug_texture_fox", 476, 92, "frame", "fox_dark", False,
        "recovered RES descriptor r5/fox/decoded/bfc3e4bbce8fe80cd8e2803b8f811e790fa28c6c.bin: 476x92 BC7_UNORM mip1",
        "FOX flag box owned procedural art",
    ),
    "fox.scorebug.scorehud_mh_flagchevronleft_fox": (
        "scorebug_texture_fox", 120, 92, "chevron_left", "fox_blue", False,
        "recovered RES descriptor r5/fox/decoded/40ccf74e80db822ed2e96d82818385c1ece8b2fa.bin: 120x92 BC7_UNORM mip1",
        "FOX flag chevron left owned procedural art",
    ),
    "fox.scorebug.scorehud_mh_flagchevronright_fox": (
        "scorebug_texture_fox", 120, 92, "chevron_right", "fox_blue", False,
        "recovered RES descriptor r5/fox/decoded/15920779c50dcee2fb019042767378e6d2c986d5.bin: 120x92 BC7_UNORM mip1",
        "FOX flag chevron right owned procedural art",
    ),
    "fox.scorebug.scorehud_mh_flaghexagon_fox": (
        "scorebug_texture_fox", 264, 92, "hex", "fox_dark", False,
        "recovered RES descriptor r5/fox/decoded/7be039c135716eb0cbd53513674f99c6956a3071.bin: 264x92 BC7_UNORM mip1",
        "FOX flag hexagon owned procedural art",
    ),
    "fox.scorebug.scorehud_mh_scoredigitgradient_fox": (
        "scorebug_texture_fox", 16, 256, "gradient_v", "fox_blue", False,
        "recovered RES descriptor r5/fox/decoded/c5fdbdd0bd61f20a020c5c333da437b2f2242095.bin: 16x256 BC7_UNORM mip1",
        "FOX score digit gradient owned procedural art",
    ),
    "fox.scorebug.scorehud_mh_timeoutpip_fox": (
        "scorebug_texture_fox", 120, 64, "pip", "fox_pip", False,
        "recovered RES descriptor r5/fox/decoded/7155385a84104098c0e24f9c0d5a8e8ee7d48a06.bin: 120x64 BC7_UNORM mip1",
        "FOX timeout pip (available) owned procedural art",
    ),
    "fox.scorebug.scorehud_mh_timeoutpipused_fox": (
        "scorebug_texture_fox", 120, 64, "pip", "fox_pip_used", False,
        "recovered RES descriptor r5/fox/decoded/3f1f73e25a22f2b693a10243e7ce9837a9fadaf1.bin: 120x64 BC7_UNORM mip1",
        "FOX timeout pip (used) owned procedural art",
    ),
    # 3 FOX quarter-card corner textures
    "fox.quarter_card.championship_corner_fox": (
        "quarter_card_texture", 960, 168, "frame", "corner_fox", False,
        "recovered RES descriptor r5/fox/decoded/78d9ffd98643a5bd79f6fc86d5172b47c7b330c1.bin: 960x168 BC7_UNORM mip1",
        "FOX championship corner owned procedural art",
    ),
    "fox.quarter_card.divisional_corner_fox": (
        "quarter_card_texture", 960, 168, "frame", "corner_fox", False,
        "recovered RES descriptor r5/fox/decoded/505cf71a394a1f7e772b2f1e20e2a1a853283535.bin: 960x168 BC7_UNORM mip1",
        "FOX divisional corner owned procedural art",
    ),
    "fox.quarter_card.wildcard_corner_fox": (
        "quarter_card_texture", 960, 168, "frame", "corner_fox", False,
        "recovered RES descriptor r5/fox/decoded/b2130c66f1bfda8bc35e47dce0041ea3340b0a7c.bin: 960x168 BC7_UNORM mip1",
        "FOX wildcard corner owned procedural art",
    ),
    # 10 PlayoffWM2 corner EBX rows (recovered payload is a TextureAsset EBX; see note)
    "cbs.omission.championship_corner_cbs": (
        "quarter_card_texture", 960, 220, "frame", "corner_cbs", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "CBS championship corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "cbs.omission.divisional_corner_cbs": (
        "quarter_card_texture", 960, 220, "frame", "corner_cbs", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "CBS divisional corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "cbs.omission.wildcard_corner_cbs": (
        "quarter_card_texture", 960, 220, "frame", "corner_cbs", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "CBS wildcard corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "tnf.quarter_card.wildcard_corner_primevideo": (
        "quarter_card_texture", 960, 220, "frame", "corner_tnf", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "TNF wildcard corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "snf.quarter_card.wildcard_corner_nbc": (
        "quarter_card_texture", 960, 220, "frame", "corner_snf", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "SNF wildcard corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "snf.quarter_card.divisional_corner_nbc": (
        "quarter_card_texture", 960, 220, "frame", "corner_snf", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "SNF divisional corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "snf.quarter_card.championship_corner_nbc": (
        "quarter_card_texture", 960, 220, "frame", "corner_snf", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "SNF championship corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "mnf.quarter_card.wildcard_corner_espn": (
        "quarter_card_texture", 960, 220, "frame", "corner_mnf", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "MNF wildcard corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "mnf.quarter_card.divisional_corner_espn": (
        "quarter_card_texture", 960, 220, "frame", "corner_mnf", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "MNF divisional corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    "mnf.quarter_card.championship_corner_espn": (
        "quarter_card_texture", 960, 220, "frame", "corner_mnf", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 960x220, recovered 960x220 RES descriptors are BC7_UNORM mip1",
        "MNF championship corner owned procedural art (reclassified TextureAsset EBX)",
    ),
    # 1 CBS ticker TickerScoreBox (recovered payload is a TextureAsset EBX; see note)
    "cbs.omission.scorehud_mh_tickerscorebox_cbs": (
        "ticker_texture", 276, 224, "frame", "ticker_box", False,
        _RECLASSIFIED_TEXTURE_NOTE + "; EBXD fields 276x224, recovered 276x224 RES descriptor is BC7_UNORM mip1",
        "CBS TickerScoreBox owned procedural art (reclassified TextureAsset EBX)",
    ),
}

# 15 owned EBX structural clone recipes.
OWNED_EBX_RECIPES: dict[str, dict[str, Any]] = {
    "cbs.hud_selective.cloned.scorehud_mh_darktabplate_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/DiamondGridBg_MH",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla MaddenHero RimeWidgetBlueprint structural template (CBS custom HUD dark tab plate; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback of the owned clone plus authored CBS root HUD graph wiring/live acceptance; vanilla has no custom dark-tab-plate widget",
        "notes": "owned structural clone; root HUD does not reference this custom name, so PC graph authoring or acceptance is needed to wire/confirm its role",
    },
    "cbs.hud_selective.cloned.scorehud_mh_fieldgoaltab_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_FieldPosition_MH",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla MaddenHero RimeWidgetBlueprint structural template (CBS field-goal tab; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom field-goal tab",
        "notes": "owned structural clone of the closest vanilla FieldPosition MH widget; custom field-goal tab graph not replicated",
    },
    "cbs.hud_selective.cloned.scorehud_mh_fieldgoaltabbackground_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_PrePlayHints_MH",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla MaddenHero RimeWidgetBlueprint structural template (CBS field-goal tab background; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom field-goal tab background",
        "notes": "owned structural clone of the closest vanilla PrePlayHints MH widget; custom background graph not replicated",
    },
    "cbs.hud_selective.cloned.scorehud_mh_flagbarplate_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_ScoreMessage_MH",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla MaddenHero RimeWidgetBlueprint structural template (CBS flag bar plate; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom flag bar plate",
        "notes": "owned structural clone of the closest vanilla ScoreMessage MH widget; custom flag bar plate graph not replicated",
    },
    "cbs.hud_selective.cloned.scorehud_mh_nodowndistancebarplate_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/ScoreHud_GenericMessage_MN",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla RimeWidgetBlueprint structural template (CBS no-down-distance bar plate; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom no-down-distance bar plate",
        "notes": "owned structural clone using the vanilla MondayNight GenericMessage widget as closest compatible template",
    },
    "cbs.hud_selective.cloned.scorehud_mh_playerheadshots_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/ThursdayNight/ScoreHud_PlayerStats_TN",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla RimeWidgetBlueprint structural template (CBS player headshots container; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom player-headshots widget",
        "notes": "owned structural clone using the vanilla ThursdayNight PlayerStats widget as closest compatible template",
    },
    "cbs.hud_selective.cloned.scorehud_mh_playerstatssideplate_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/ThursdayNight/ScoreHud_TeamDownStats_TN",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla RimeWidgetBlueprint structural template (CBS player-stats side plate; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom player-stats side plate",
        "notes": "owned structural clone using the vanilla ThursdayNight TeamDownStats widget as closest compatible template",
    },
    "cbs.hud_selective.cloned.scorehud_mh_teamtabplate_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/SundayNight/ScoreHud_TeamScore_SN",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla RimeWidgetBlueprint structural template (CBS team tab plate; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom team tab plate",
        "notes": "owned structural clone using the vanilla SundayNight TeamScore widget as closest compatible template",
    },
    "cbs.hud_selective.cloned.scorehud_mh_teamvsteamtabplate_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/ScoreHud_TeamVsTeamStats_MN",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla RimeWidgetBlueprint structural template (CBS team-vs-team tab plate; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom team-vs-team tab plate",
        "notes": "owned structural clone using the vanilla MondayNight TeamVsTeamStats widget as closest compatible template",
    },
    "cbs.hud_selective.cloned.scorehud_mh_tickerbridge_cbs": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/ThursdayNight/ScoreHud_Timeout_Widget_TN",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla RimeWidgetBlueprint structural template (CBS ticker bridge; no vanilla counterpart)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the custom ticker bridge",
        "notes": "owned structural clone using the vanilla ThursdayNight Timeout widget as closest compatible template",
    },
    "cbs.hud_selective.cloned.scorehud_playerstats_mh_home": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/ScoreHud_PlayerStats_MN",
        "template_type": "RimeWidgetBlueprint",
        "rule": "owned home-variant player-stats structural template (vanilla has only ScoreHud_PlayerStats_MH, already mapped, so use the MondayNight PlayerStats widget as a distinct owned recipe without double-rewiring)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored CBS root HUD graph wiring/live acceptance for the home player-stats variant",
        "notes": "owned structural clone; avoids double-rewiring the already-mapped CBS ScoreHud_PlayerStats_MH clone",
    },
    "tnf.scorebug.scorehud_quarterandclock_tn_primevideo": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_QuarterAndClock_MH",
        "template_type": "RimeWidgetBlueprint",
        "rule": "owned TNF quarter-and-clock structural recipe from the closest vanilla QuarterAndClock template (vanilla 3495249 has only MH/MN, no ScoreHud_QuarterAndClock_TN)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback of ScoreHud_TN and the owned clone plus the vanilla ThursdayNight HUD graph to author/verify TN quarter-clock binding and theming; live TNF acceptance",
        "notes": "owned structural clone of ScoreHud_QuarterAndClock_MH; exact TNF graph/theme binding is a PC-evidence item",
    },
    "snf.scorebug.scorehud_quarterandclock_sn_nbc": {
        "group": "scorebug_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_QuarterAndClock_MH",
        "template_type": "RimeWidgetBlueprint",
        "rule": "owned SNF quarter-and-clock structural recipe from the closest vanilla QuarterAndClock template (vanilla 3495249 has only MH/MN, no ScoreHud_QuarterAndClock_SN)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback of ScoreHud_SN and the owned clone plus the vanilla SundayNight HUD graph to author/verify SN quarter-clock binding and theming; live SNF acceptance",
        "notes": "owned structural clone of ScoreHud_QuarterAndClock_MH; exact SNF graph/theme binding is a PC-evidence item",
    },
    "cbs.omission.bottomlineticker_supersimobserver_shared": {
        "group": "ticker_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "content/ui/BottomlineTicker/BottomlineTickerController",
        "template_type": "LogicPrefabBlueprint",
        "rule": "closest compatible vanilla BottomlineTicker LogicPrefabBlueprint structural template (vanilla Logic has only StudioUpdateDelay/StudioUpdateLock, no SuperSimObserver)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback of the owned logic clone and authored SuperSimObserver behavior/live ticker acceptance; vanilla has no SuperSimObserver logic graph",
        "notes": "owned structural clone of the vanilla BottomlineTickerController logic; custom SuperSimObserver behavior is not replicated and needs PC authoring/readback",
    },
    "cbs.omission.bottomlineticker_gamewidget_cbs": {
        "group": "ticker_ebx",
        "recipe": "owned_vanilla_template_clone_v1",
        "template": "content/ui/BottomlineTicker/Widgets/BottomlineTicker_NewsWidget",
        "template_type": "RimeWidgetBlueprint",
        "rule": "closest compatible vanilla BottomlineTicker widget structural template (vanilla widget set has Alert/Goal*/News/Team/Time/Week, no GameWidget)",
        "pc_readback_required": True,
        "pc_evidence": "PC MmcHarness ebx-dump readback + authored ticker GameWidget wiring/live ticker acceptance; vanilla has no GameWidget widget graph",
        "notes": "owned structural clone of the vanilla BottomlineTicker NewsWidget; custom GameWidget layout/behavior needs PC graph authoring or readback",
    },
}

RECLASSIFIED_TEXTURE_KEYS: frozenset[str] = frozenset(
    key for key in _TEXTURE_ROWS if key not in {
        "cbs.hud_selective.tex.scorehud_mh_darktab_cbs",
        "cbs.hud_selective.tex.scorehud_mh_flagbargloss_cbs",
        "cbs.hud_selective.tex.scorehud_mh_flaggloweraser_cbs",
        "cbs.hud_selective.tex.scorehud_mh_flagglowhexagon_cbs",
        "cbs.hud_selective.tex.scorehud_mh_flatwhiteplate_cbs",
        "cbs.hud_selective.tex.scorehud_mh_kickoffentryeyenegative_cbs",
        "cbs.hud_selective.tex.scorehud_mh_kickoffentryeyepositive_cbs",
        "cbs.hud_selective.tex.scorehud_mh_nodowndistancewordmark_cbs",
        "cbs.hud_selective.tex.scorehud_mh_playclockbox_cbs",
        "cbs.hud_selective.tex.scorehud_mh_playerstatspanel_cbs",
        "cbs.hud_selective.tex.scorehud_mh_scorebargloss_cbs",
        "cbs.hud_selective.tex.scorehud_mh_teamtab_cbs",
        "fox.scorebug.scorehud_mh_bottomfade_fox",
        "fox.scorebug.scorehud_mh_downbackgroundunused_fox",
        "fox.scorebug.scorehud_mh_flagbox_fox",
        "fox.scorebug.scorehud_mh_flagchevronleft_fox",
        "fox.scorebug.scorehud_mh_flagchevronright_fox",
        "fox.scorebug.scorehud_mh_flaghexagon_fox",
        "fox.scorebug.scorehud_mh_scoredigitgradient_fox",
        "fox.scorebug.scorehud_mh_timeoutpip_fox",
        "fox.scorebug.scorehud_mh_timeoutpipused_fox",
        "fox.quarter_card.championship_corner_fox",
        "fox.quarter_card.divisional_corner_fox",
        "fox.quarter_card.wildcard_corner_fox",
    }
)


def _build_texture_recipes() -> dict[str, dict[str, Any]]:
    recipes: dict[str, dict[str, Any]] = {}
    for key, (group, width, height, style, palette_name, pc_readback, derivation, notes) in _TEXTURE_ROWS.items():
        recipe: dict[str, Any] = {
            "group": group,
            "recipe": "procedural_bc7_v1",
            "template": OWNED_TEXTURE_TEMPLATES[_TEXTURE_TEMPLATE_INDEX[key]],
            "template_type": OWNED_TEXTURE_TEMPLATE_TYPES.get(
                OWNED_TEXTURE_TEMPLATES[_TEXTURE_TEMPLATE_INDEX[key]], "TextureAsset"
            ),
            "rule": (
                "Mu-owned deterministic procedural BC7_UNORM mip-1 art imported onto a structural "
                "clone of a real vanilla 3495249 BC7_UNORM TextureAsset template; no recovered pixels"
            ),
            "width": int(width),
            "height": int(height),
            "pixel_format": 66,
            "pixel_format_name": "BC7_UNORM",
            "dxgi_format": 98,
            "mip_count": 1,
            "art": {
                "style": style,
                "palette": [list(colour) for colour in PALETTES[palette_name]],
                "palette_name": palette_name,
                "seed": hashlib.sha256(key.encode("utf-8")).hexdigest()[:16],
                "block_grid": 4,
            },
            "source_derivation": derivation,
            "pc_readback_required": bool(pc_readback),
            "pc_evidence": (
                "live P1 PC build + in-game P2 visual acceptance (procedural owned art; no structural blocker)"
            ),
            "notes": notes,
            "reclassified_from_kind": "ebx_clone" if key in RECLASSIFIED_TEXTURE_KEYS else None,
        }
        recipes[key] = recipe
    return recipes


OWNED_TEXTURE_RECIPES: dict[str, dict[str, Any]] = _build_texture_recipes()

# Filled by tools/presentation_builder/owned.py generator and pinned by the fixture; values are
# the SHA-256 of the complete generated DX10 DDS bytes for each owned texture.
OWNED_TEXTURE_SHA256: dict[str, str] = {
    'cbs.hud_selective.tex.scorehud_mh_darktab_cbs': '94b06823cb0de0722b2f68b9b4d8d9c14aa72478410b1ab7e218a3d5fec50657',
    'cbs.hud_selective.tex.scorehud_mh_flagbargloss_cbs': 'af700b618d5277368d4df3f8212990fd2a91c603fdaae60c2d7820a0e2206e8c',
    'cbs.hud_selective.tex.scorehud_mh_flaggloweraser_cbs': 'a7d436ab6e07e8d6b8b61259ed25e15c1d13c6262c8650d2f2b2e2900a8291f6',
    'cbs.hud_selective.tex.scorehud_mh_flagglowhexagon_cbs': '31779f148c4d8480c900e1cea82395a6fc906c6824845bf925c91552b5f075f8',
    'cbs.hud_selective.tex.scorehud_mh_flatwhiteplate_cbs': '36d31719fcc18fb2a2b40ac898bedea586398d9a24ea849ba5f949752d644e74',
    'cbs.hud_selective.tex.scorehud_mh_kickoffentryeyenegative_cbs': 'a254ae8ed9f57993594f32069411404a2b7a2a408baad33f9ac41f113fa99305',
    'cbs.hud_selective.tex.scorehud_mh_kickoffentryeyepositive_cbs': '519ac8078ed8914aad8e7a7cc439a2919e829502320fe46c5d6a6fccd3cf4eec',
    'cbs.hud_selective.tex.scorehud_mh_nodowndistancewordmark_cbs': 'c6a2f4482b7aac27e8e6c06804ca5e572fe4dff5f5ff392624abe333fd5e459c',
    'cbs.hud_selective.tex.scorehud_mh_playclockbox_cbs': '2e52723b2596ca9a998dd49aa4e460b96e9cfa1819bf3f8d026a0be38d48b252',
    'cbs.hud_selective.tex.scorehud_mh_playerstatspanel_cbs': '23a40474d34568b6617bfee8169cdadce8fb0f76da8494b58ad53ac3b60844b2',
    'cbs.hud_selective.tex.scorehud_mh_scorebargloss_cbs': 'b77229e02e7c994fc6a0db32a95b31ed523258cb5de03960ad8c30d8d508b156',
    'cbs.hud_selective.tex.scorehud_mh_teamtab_cbs': '94b06823cb0de0722b2f68b9b4d8d9c14aa72478410b1ab7e218a3d5fec50657',
    'fox.scorebug.scorehud_mh_bottomfade_fox': 'b196dc7aecd3f00e2c9d39399b57ea8bf69443fa70c6935823d9e371281aa39d',
    'fox.scorebug.scorehud_mh_downbackgroundunused_fox': '2b905f653aa63fb85239918e7772a136a067351343cf58ce1a1f73d6ebe9370c',
    'fox.scorebug.scorehud_mh_flagbox_fox': '0a42e0baa0af5ab7a0ffa5fd0c2d40ba4ab32c8045eaa00fd83292120ecc54dc',
    'fox.scorebug.scorehud_mh_flagchevronleft_fox': '57d6e14a69bdf92ca69ec708e775227b0ae32ea28af72eeeafc5c1c7f0538820',
    'fox.scorebug.scorehud_mh_flagchevronright_fox': '6a04ee80a1a872a018aab9a1a27bffc0742d4f804237825ad03a96122ef96d63',
    'fox.scorebug.scorehud_mh_flaghexagon_fox': '4f4f9a12ac280b6a6a819a5eb105d23f032ac993016bd134835a3d87012864c2',
    'fox.scorebug.scorehud_mh_scoredigitgradient_fox': '0d3691c22dd8a4dd0f50e79ecf6f7ae38b03c01872c16ba45a0598aa15f22c06',
    'fox.scorebug.scorehud_mh_timeoutpip_fox': '295640a228aad33f77ec939957d24f45879d80f0b4b09e0e319dcf1cc7255420',
    'fox.scorebug.scorehud_mh_timeoutpipused_fox': 'fb541c9b7a6558e66ffff93d1100ae5a8f392f9719729cb26965fef868232cee',
    'fox.quarter_card.championship_corner_fox': '9359c3030da336032c53bc0b134309c2d393452bd00fb8bb05b3b9365bf0bd40',
    'fox.quarter_card.divisional_corner_fox': '9359c3030da336032c53bc0b134309c2d393452bd00fb8bb05b3b9365bf0bd40',
    'fox.quarter_card.wildcard_corner_fox': '9359c3030da336032c53bc0b134309c2d393452bd00fb8bb05b3b9365bf0bd40',
    'cbs.omission.championship_corner_cbs': '1941e2192a293da8b1d81be0d295e694be3c982d94791be11a68c6e431f63a2b',
    'cbs.omission.divisional_corner_cbs': '1941e2192a293da8b1d81be0d295e694be3c982d94791be11a68c6e431f63a2b',
    'cbs.omission.wildcard_corner_cbs': '1941e2192a293da8b1d81be0d295e694be3c982d94791be11a68c6e431f63a2b',
    'tnf.quarter_card.wildcard_corner_primevideo': 'a4d333df5f442fdaf17b745a3713bfed10b87095d44010fa44716b7661398225',
    'snf.quarter_card.wildcard_corner_nbc': 'ae3fa643f9e8c4452a80defe789e7644ffe4c0b298f4bcdb7784381ce2560767',
    'snf.quarter_card.divisional_corner_nbc': 'ae3fa643f9e8c4452a80defe789e7644ffe4c0b298f4bcdb7784381ce2560767',
    'snf.quarter_card.championship_corner_nbc': 'ae3fa643f9e8c4452a80defe789e7644ffe4c0b298f4bcdb7784381ce2560767',
    'mnf.quarter_card.wildcard_corner_espn': '3736ddb4848edee51468aa7c61566b38c69150656146b9f37d87b878b90d820f',
    'mnf.quarter_card.divisional_corner_espn': '3736ddb4848edee51468aa7c61566b38c69150656146b9f37d87b878b90d820f',
    'mnf.quarter_card.championship_corner_espn': '3736ddb4848edee51468aa7c61566b38c69150656146b9f37d87b878b90d820f',
    'cbs.omission.scorehud_mh_tickerscorebox_cbs': '0fbf3e4195f84da9485efd0a826ad86d6d25256f9842c525f09d732c9c133507',
}

OWNED_GROUPS: tuple[str, ...] = (
    "scorebug_ebx",
    "ticker_ebx",
    "scorebug_texture_cbs",
    "scorebug_texture_fox",
    "quarter_card_texture",
    "ticker_texture",
)


def _lerp_even(a: int, b: int, t: float) -> int:
    """Interpolate two even channel values, returning an even 8-bit value."""
    value = int(round(a + (b - a) * t))
    value = max(0, min(254, value))
    return value & ~1


def _blend(c0: tuple[int, int, int, int], c1: tuple[int, int, int, int], t: float) -> tuple[int, int, int, int]:
    return tuple(_lerp_even(c0[i], c1[i], t) for i in range(4))  # type: ignore[return-value]


def _block_colour(
    style: str,
    palette: list[tuple[int, int, int, int]],
    bx: int,
    by: int,
    nx: int,
    ny: int,
) -> tuple[int, int, int, int]:
    tx = (bx / max(1, nx - 1)) if nx > 1 else 0.0
    ty = (by / max(1, ny - 1)) if ny > 1 else 0.0
    if style == "solid":
        return palette[0]
    if style == "horizontal_bands":
        idx = min(len(palette) - 1, int(ty * len(palette)))
        return palette[idx]
    if style == "bars":
        idx = min(len(palette) - 1, int(tx * len(palette)))
        return palette[idx]
    if style == "gradient_v":
        return _blend(palette[0], palette[1], ty)
    if style == "gradient_h":
        return _blend(palette[0], palette[1], tx)
    if style == "fade_v":
        return _blend(palette[0], palette[1], ty)
    if style == "fade_h":
        return _blend(palette[0], palette[1], tx)
    if style == "diagonal_stripes":
        stripe = max(1, nx // 8)
        return palette[((bx + by) // stripe) % len(palette)]
    if style == "frame":
        edge = bx in (0, nx - 1) or by in (0, ny - 1)
        if edge:
            return palette[1] if len(palette) > 1 else palette[0]
        inner_edge = bx in (1, nx - 2) or by in (1, ny - 2)
        if inner_edge and len(palette) > 2:
            return palette[2]
        return palette[0]
    if style == "hex":
        cx, cy = (nx - 1) / 2.0, (ny - 1) / 2.0
        dx = abs(bx - cx) / max(1.0, cx)
        dy = abs(by - cy) / max(1.0, cy)
        d = dx + dy
        if d > 0.95:
            return palette[0]
        if d > 0.78 and len(palette) > 1:
            return palette[1]
        return palette[0] if len(palette) < 2 else (palette[1] if d < 0.55 else palette[0])
    if style == "pip":
        cx, cy = (nx - 1) / 2.0, (ny - 1) / 2.0
        rx, ry = max(1.0, cx * 0.78), max(1.0, cy * 0.78)
        inside = ((bx - cx) / rx) ** 2 + ((by - cy) / ry) ** 2 <= 1.0
        return palette[1] if inside and len(palette) > 1 else palette[0]
    if style == "wordmark":
        # dark plate with a centred wordmark-like band of bars in the accent/ink colours
        if len(palette) > 2 and 0.30 <= ty <= 0.70 and 0.12 <= tx <= 0.88:
            if bx % 4 < 2:
                return palette[2]
            return palette[1]
        return palette[0]
    if style == "chevron_left":
        stripe = max(1, nx // 6)
        idx = ((by + (nx - 1 - bx)) // stripe) % len(palette)
        return palette[idx]
    if style == "chevron_right":
        stripe = max(1, nx // 6)
        idx = ((by + bx) // stripe) % len(palette)
        return palette[idx]
    if style == "checker":
        return palette[(bx + by) % len(palette)]
    return palette[0]


def encode_bc7_mode6_solid_block(colour: tuple[int, int, int, int]) -> bytes:
    """Encode one 4x4 BC7 block (mode 6) as a solid colour.

    Mode 6 bit layout, LSB-first: 7-bit mode (bit 6 set = 0x40), endpoint pairs
    R0,R1,G0,G1,B0,B1,A0,A1 (7 bits each), two p-bits, then 63 index bits (the anchor
    pixel's MSB is implied zero).  Both endpoints are identical and all indices are 0,
    so the remaining bits stay zero.  Palette colours keep all channels the same parity,
    so the shared p-bit encodes every 8-bit channel exactly.
    """
    channels = [max(0, min(255, int(c))) for c in colour]
    parities = {c & 1 for c in channels}
    if len(parities) != 1:
        raise ValueError(f"BC7 mode 6 shared p-bit requires equal-parity channels, got {colour!r}")
    p_bit = channels[0] & 1
    endpoints = [c >> 1 for c in channels]
    block = bytearray(16)
    bitpos = 0

    def write_bits(value: int, width: int) -> None:
        nonlocal bitpos
        for i in range(width):
            if (value >> i) & 1:
                block[bitpos // 8] |= 1 << (bitpos % 8)
            bitpos += 1

    write_bits(0x40, 7)  # mode 6 (0b1000000 LSB-first within 7 bits)
    for endpoint in endpoints:  # R0,R1 -> R then G, B, A pairs: endpoint value repeats twice
        write_bits(endpoint, 7)
        write_bits(endpoint, 7)
    write_bits(p_bit, 1)
    write_bits(p_bit, 1)
    # 63 index bits remain zero; verify the fixed fields fit the 128-bit block.
    if bitpos > 128:
        raise AssertionError("BC7 mode 6 header overflow")
    return bytes(block)


def generate_owned_texture_chunk(key: str) -> bytes:
    """Return the deterministic BC7_UNORM mip-0 chunk bytes for an owned texture recipe."""
    recipe = OWNED_TEXTURE_RECIPES[key]
    width = int(recipe["width"])
    height = int(recipe["height"])
    if width % 4 or height % 4:
        raise ValueError(f"owned BC7 texture {key} dims {width}x{height} must be multiples of 4")
    palette = [tuple(int(v) for v in colour) for colour in recipe["art"]["palette"]]
    style = str(recipe["art"]["style"])
    nx = width // 4
    ny = height // 4
    blocks = bytearray()
    for by in range(ny):
        for bx in range(nx):
            colour = _block_colour(style, palette, bx, by, nx, ny)
            blocks.extend(encode_bc7_mode6_solid_block(colour))
    expected = texture_mip_chain_bytes(width, height, 1, int(recipe["pixel_format"]))
    if len(blocks) != expected:
        raise AssertionError(f"owned BC7 chunk size {len(blocks)} != {expected}")
    return bytes(blocks)


def generate_owned_texture_dds(key: str) -> bytes:
    """Return the deterministic DX10 DDS for an owned texture recipe."""
    recipe = OWNED_TEXTURE_RECIPES[key]
    chunk = generate_owned_texture_chunk(key)
    return build_dds_data(
        int(recipe["width"]),
        int(recipe["height"]),
        1,
        int(recipe["pixel_format"]),
        chunk,
    )


def owned_texture_sha256(key: str) -> str:
    return hashlib.sha256(generate_owned_texture_dds(key)).hexdigest()
