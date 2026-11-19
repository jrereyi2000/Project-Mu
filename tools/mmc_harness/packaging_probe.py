"""Build the three offline packaging-boundary probes (dynamic presentation research).

The recipe (``tools/mmc_harness/recipes/dynamic_presentation_packaging_probe.json``) isolates the
three packaging edges the combined night-mod work cannot answer offline:

* **A** — a cloned shared AssetLibrary icon (TextureAsset + its own 0x6BDE20BA RES + chunk) placed
  only in ``win32/levels/maddengame/maddengame`` and referenced from a cloned ScoreHud consumer.
* **B** — a cloned ``broadcast_banners_brt`` banner texture referenced from a cloned banner widget.
* **C** — a namespaced ``RimeTtfAsset`` + a new 0x063994C5 Font RES (no chunk) + a cloned
  ``RimeFontStyle`` + ``RimeFontConfiguration`` registration.

Each probe is built in its own folder under ``data/mod_builds/packaging_probe_<a|b|c>/`` from a
**fresh, empty** project (never a v41 project: see REPORT.md — the 3468304 projects do not survive
the 3487906 update), exported to a ``.fbmod`` with ``export-mod``, checked with
``python3 -m tools.fbmod_inspect`` and written to ``export_receipt.json`` with a SHA-256.

    python3 -m tools.mmc_harness.packaging_probe --probe a
    python3 -m tools.mmc_harness.packaging_probe --probe b c --variant fallback

This runner never touches the PC, a pack, a save or the database: it drives MmcHarness, which reads
the game install read-only into a project under ``data/``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from tools.mod_builder.harness import HarnessError, run

ROOT = Path(__file__).resolve().parents[2]
BUILD_ROOT = ROOT / "data" / "mod_builds"
PREFIX = "mu/research/packaging_probe"

MADDENGAME = "win32/levels/maddengame/maddengame"
BRT_ICONS = ("win32/content/ui/imageassetlibraries/global/icons/assets/logos/"
             "logos_icon_logos_eas_madden_nfl_logo_color_assetlibrary_icons_brt")
# The recipe names a per-texture BRT bundle (`.../textures/gamescoresmall/logo_eamaddennfl_mh_
# broadcast_banners_brt`) that does not exist in the 3487906 bundle table: a shared banner texture
# is a member of the banner *widget* BRT bundles. The MH GameScoreSmall widget's bundle is the
# primary one, so the fallback adds that (`bundles gamescoresmall` on the harness lists them).
BRT_BANNERS = "win32/presentation/banners/screens/maddenhero/gamescoresmallbannerwidget_mh_broadcast_banners_brt"
FONT_BUNDLE = "win32/global/rime/rimefontconfig_languageformat_english"

# Mod-header bundle numbers the packaging inventory records (a mod header numbers bundles itself; the
# asset manager has its own index for the same names).
HEADER_BUNDLES = {
    "maddengame": 1513049150,
    "rimefontconfig": 1904190826,
    "assetlibrary_icons_brt": 923487901,
    "broadcast_banners_brt": None,   # not the texture's own bundle; B's fallback uses BRT_BANNERS
}

ICON_SRC = "content/ui/ImageAssetLibraries/global/Icons/assets/logos/logos_icon_logos_EAS_Madden_NFL_logo_COLOR"
ICON_DST = f"{PREFIX}/logos_icon_logos_EAS_Madden_NFL_logo_COLOR"
BANNER_SRC = "Presentation/Banners/Screens/MaddenHero/Textures/GameScoreSmall/Logo_EAMaddenNFL_MH"
BANNER_DST = f"{PREFIX}/Logo_EAMaddenNFL_ProbeB"
BANNER_WIDGET_SRC = "Presentation/Banners/Screens/MaddenHero/GameScoreSmallBannerWidget_MH"
BANNER_WIDGET_DST = f"{PREFIX}/GameScoreSmallBannerWidget_ProbeB"
HUD_SRC = "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH"
WRAPPER = "UI/Screen/InGame/ScoreHud/ScoreHudWrapper"
CLOCK_SRC = "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_QuarterAndClock_MH"
FONT_SRC = "content/ui/Fonts/Tungsten-Bold"
FONT_DST = f"{PREFIX}/Fonts/TungstenBold_ProbeC"
STYLE_SRC = "content/ui/ArtStyleGuide/FontStyles/BroadCastPackages/NordtRegular_MH_FS"
STYLE_DST = f"{PREFIX}/nordtregular_mh_fs_probec"

AUTHOR = "Project Mu"
VERSION = "0.1"


class Probe:
    """One probe build: a folder, a project and the list of harness calls it made."""

    def __init__(self, key: str, title: str, variant: str):
        self.key = key
        self.title = title
        self.variant = variant
        suffix = "" if variant == "primary" else f"_{variant}"
        self.dir = BUILD_ROOT / f"packaging_probe_{key}{suffix}"
        self.project = self.dir / f"probe_{key}{suffix}.fbproject"
        self.mod = self.dir / f"packaging_probe_{key}{suffix}.fbmod"
        self.steps: list[dict] = []

    def work(self, name: str) -> Path:
        path = self.dir / "work" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def call(self, command: list, what: str) -> dict:
        print(f"  [{self.key}] {what} …", flush=True)
        result = run(command, timeout=1800)
        self.steps.append({"step": what, "command": command, "result": result})
        return result


def bundles(*names: str) -> str:
    return ",".join(names)


def inspect_mod(path: Path) -> dict:
    """The .fbmod's own header and resource table, through the shared inspector."""
    proc = subprocess.run([sys.executable, "-m", "tools.fbmod_inspect", str(path), "--json"],
                          cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"fbmod_inspect failed: {proc.stderr.strip()[-800:]}")
    return json.loads(proc.stdout)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ------------------------------------------------------------------ TGA marker recolour
#
# A cyan marker on the cloned texture's own pixels is what tells the live screen "the mod's clone
# loaded", not a vanilla asset that happened to be layered on top. `export-texture` writes the
# texture's own pixel format; a .tga round-trip through the harness's own dxtex path gives us the
# pixels without a Python image library.

def _read_tga(path: Path):
    data = path.read_bytes()
    if len(data) < 18:
        raise ValueError(f"{path} is not a TGA")
    id_len, cmap, image_type = data[0], data[1], data[2]
    width = int.from_bytes(data[12:14], "little")
    height = int.from_bytes(data[14:16], "little")
    depth = data[16]
    descriptor = data[17]
    if cmap or image_type not in (2, 10) or depth not in (24, 32):
        raise ValueError(f"unsupported TGA: cmap={cmap} type={image_type} depth={depth}")
    pos = 18 + id_len
    stride = depth // 8
    count = width * height
    pixels = bytearray(count * stride)
    if image_type == 2:
        pixels[:] = data[pos:pos + len(pixels)]
    else:
        out = 0
        while out < count * stride:
            header = data[pos]
            pos += 1
            run = (header & 0x7F) + 1
            if header & 0x80:
                chunk = data[pos:pos + stride]
                pos += stride
                for _ in range(run):
                    pixels[out:out + stride] = chunk
                    out += stride
            else:
                take = run * stride
                pixels[out:out + take] = data[pos:pos + take]
                pos += take
                out += take
    return {"width": width, "height": height, "depth": depth, "descriptor": descriptor,
            "pixels": pixels}


def _write_tga(path: Path, image: dict, blend: float = 0.75, colour=(0, 255, 255)) -> None:
    """Blend every pixel toward a bright colour, keeping shape and alpha, and write a type-2 TGA."""
    pixels = image["pixels"]
    stride = image["depth"] // 8
    cr, cg, cb = colour
    for i in range(0, len(pixels), stride):
        pixels[i] = int(pixels[i] * (1 - blend) + cb * blend)       # TGA is BGR(A)
        pixels[i + 1] = int(pixels[i + 1] * (1 - blend) + cg * blend)
        pixels[i + 2] = int(pixels[i + 2] * (1 - blend) + cr * blend)
    header = bytearray(18)
    header[2] = 2
    header[12:14] = image["width"].to_bytes(2, "little")
    header[14:16] = image["height"].to_bytes(2, "little")
    header[16] = image["depth"]
    header[17] = image["descriptor"]
    path.write_bytes(bytes(header) + bytes(pixels))


def recolor_clone(probe: Probe, asset: str, out_name: str) -> dict:
    """Export the clone, tint its pixels cyan, import them back into the same clone."""
    source = probe.work(out_name + ".tga")
    tinted = probe.work(out_name + "_cyan.tga")
    probe.call(["export-texture", asset, str(source), "--project", str(probe.project)],
               f"export {asset} for the cyan marker")
    image = _read_tga(source)
    _write_tga(tinted, image)
    result = probe.call(["import-texture", str(probe.project), asset, str(tinted)],
                        f"import the cyan-marked pixels into {asset}")
    return {"tga": {"width": image["width"], "height": image["height"], "depth": image["depth"]},
            "imported": result}


# ------------------------------------------------------------------ probes

def build_a(variant: str) -> Probe:
    """The icon clone's own packaging half.

    The consumer half is blocked at this game build: `ScoreHud_MH` and `ScoreHudWrapper` cannot be
    written (EbxWriterRiff.GetClass throws on a class GUID the 2026-11-18 update introduced), so the
    clone cannot be referenced from a cloned consumer yet. See REPORT.md.
    """
    probe = Probe("a", "Mu Packaging Probe A — shared AssetLibrary icon clone (packaging half)", variant)
    probe.dir.mkdir(parents=True, exist_ok=True)
    if probe.project.exists():
        probe.project.unlink()
    place = MADDENGAME if variant == "primary" else bundles(MADDENGAME, BRT_ICONS)
    probe.call(["texture-clone", str(probe.project), ICON_SRC, ICON_DST, "--bundle", place],
               "clone the shared icon texture RES + chunk")
    recolor_clone(probe, ICON_DST, "probe_a_icon")
    return probe


def build_b(variant: str) -> Probe:
    probe = Probe("b", "Mu Packaging Probe B — broadcast_banners_brt banner texture clone", variant)
    probe.dir.mkdir(parents=True, exist_ok=True)
    if probe.project.exists():
        probe.project.unlink()
    place = MADDENGAME if variant == "primary" else bundles(MADDENGAME, BRT_BANNERS)
    probe.call(["texture-clone", str(probe.project), BANNER_SRC, BANNER_DST, "--bundle", place],
               "clone the banner texture RES + chunk")
    recolor_clone(probe, BANNER_DST, "probe_b_banner")
    return probe


def build_c(variant: str) -> Probe:
    """The font chain, end to end and live-checkable without an unwritable asset.

    The clock widget and the team-score widget are written to **in place** (they are writable at
    3487906) instead of being cloned: `ScoreHud_QuarterAndClock_MH` is mounted by `ScoreHud_MH`, and
    the mount does not change when its own font style pointer does. So the clock in Quick Play
    renders the cloned face, and no asset the update made unwritable is touched.
    """
    probe = Probe("c", "Mu Packaging Probe C — cloned TTF + Font RES + font style chain", variant)
    probe.dir.mkdir(parents=True, exist_ok=True)
    if probe.project.exists():
        probe.project.unlink()
    probe.call(["res-clone", str(probe.project), FONT_SRC, FONT_DST, "--zero-meta",
                "--register-font", "--bundle", FONT_BUNDLE],
               "clone the TTF asset + its 0x063994C5 Font RES and register it")
    probe.call(["ebx-clone", str(probe.project), STYLE_SRC, STYLE_DST], "clone the RimeFontStyle")
    probe.call(["ebx-set", str(probe.project), STYLE_DST, "FontLookup[0].FontAssetPath", FONT_DST],
               "point the cloned font style at the cloned TTF")
    probe.call(["ebx-rewire", str(probe.project), CLOCK_SRC, STYLE_SRC, STYLE_DST],
               "point the clock widget's font style at the cloned style (in place)")
    return probe


BUILDERS = {"a": build_a, "b": build_b, "c": build_c}


def export_and_receipt(probe: Probe) -> dict:
    probe.call(["export-mod", str(probe.project), str(probe.mod), "--title", probe.title,
                "--author", AUTHOR, "--version", VERSION, "--category", "Graphic"],
               "export the probe .fbmod")
    header = inspect_mod(probe.mod)
    bundles_used: dict[str, int] = {}
    res_types: dict[str, int] = {}
    chunk_hashes = []
    for resource in header["resources"]:
        res_types[resource["type"]] = res_types.get(resource["type"], 0) + 1
        for bundle in resource.get("bundles") or []:
            bundles_used[str(bundle)] = bundles_used.get(str(bundle), 0) + 1
        if resource["type"] == "chunk":
            chunk_hashes.append({k: resource.get(k) for k in ("name", "sha1", "size", "bundles")})
    receipt = {
        "probe": probe.key,
        "title": probe.title,
        "variant": probe.variant,
        "project": str(probe.project.relative_to(ROOT)),
        "fbmod": str(probe.mod.relative_to(ROOT)),
        "fbmod_sha256": sha256(probe.mod),
        "header": {k: header.get(k) for k in
                   ("format", "profile", "game_version", "header_hash", "title", "author",
                    "version", "category", "data_count", "file_size")},
        "counts": {"resources": len(header["resources"]), "by_type": res_types},
        "bundles": bundles_used,
        "chunk_records": chunk_hashes,
        "steps": probe.steps,
    }
    expected = {HEADER_BUNDLES["maddengame"]}
    if probe.key == "a" and probe.variant != "primary":
        expected.add(HEADER_BUNDLES["assetlibrary_icons_brt"])
    if probe.key == "c":
        expected.add(HEADER_BUNDLES["rimefontconfig"])
    missing = sorted(b for b in expected if b is not None and str(b) not in bundles_used)
    if missing:
        raise RuntimeError(f"probe {probe.key}: the mod header is missing bundle(s) {missing}; it has {bundles_used}")
    receipt["expected_bundles_present"] = sorted(str(b) for b in expected if b is not None)
    (probe.dir / "export_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def report(probe: Probe, receipt: dict, notes: list[str]) -> None:
    lines = [f"# {probe.title}", ""]
    lines += ["Built offline by `python3 -m tools.mmc_harness.packaging_probe "
              f"--probe {probe.key} --variant {probe.variant}`; no PC, pack, save or database was touched.", ""]
    lines += ["## The build", "",
              f"- project: `{receipt['project']}`",
              f"- mod: `{receipt['fbmod']}` — sha256 `{receipt['fbmod_sha256']}`",
              f"- header: build **{receipt['header']['game_version']}**, fingerprint "
              f"`{receipt['header']['header_hash']}`, {receipt['counts']['resources']} resources "
              f"{receipt['counts']['by_type']}",
              f"- bundle ids → records: {receipt['bundles']}", ""]
    lines += ["## Harness steps", ""]
    for step in receipt["steps"]:
        lines.append(f"- **{step['step']}** — `{step['command'][0]}` → "
                     f"`ok`; {json.dumps({k: v for k, v in step['result'].items() if k in
                                          ('destination', 'dest_res', 'dest_res_rid', 'dest_chunk',
                                           'pointers_replaced', 'font_registered', 'file_guid')})}")
    lines += ["", "## Offline checks", ""]
    lines += [f"- {note}" for note in notes]
    lines += ["", "## Live brief (not run here)", "",
              "Install this `.fbmod` alone in a test pack, launch Madden 27 and reach Quick Play; "
              "the acceptance criteria are the recipe's `live_pass_criteria`. PC work needs its own "
              "`CLAIM · Madden PC` session.", ""]
    (probe.dir / "REPORT.md").write_text("\n".join(lines) + "\n")


def notes_for(probe: Probe, receipt: dict) -> list[str]:
    steps = {s["step"]: s["result"] for s in receipt["steps"]}
    notes: list[str] = []
    if probe.key in ("a", "b"):
        first = "clone the shared icon" if probe.key == "a" else "clone the banner texture"
        clone = next(r for st, r in steps.items() if st.startswith(first))
        notes.append(f"texture RES cloned as `{clone['dest_res']}`, chunk id `{clone['dest_chunk']}`, "
                     f"resource id `{clone['dest_res_rid']}`, AssetNameHash `{clone['asset_name_hash_new']}` "
                     f"(= HashString64(dest_res, lowercase) read back from the project), chunk H32 "
                     f"{clone['chunk_h32']}, H64 {clone['chunk_h64']} (Frosty's own LinkAsset value).")
        notes.append(f"resource payload {clone['res_bytes']} bytes, sha256 `{clone['res_sha256']}`; "
                     f"chunk payload {clone['chunk_bytes']} bytes, sha256 `{clone['chunk_sha256']}`; "
                     f"res meta `{clone['res_meta_hex']}`.")
        notes.append(f"bundle placement resolved to {clone['bundle_names']} (ids {clone['bundle_ids']}) "
                     "for the ebx, the RES and the chunk.")
        notes.append("the clone's pixels are blended 75% toward #00FFFF, so the 00FFFF marker is in the "
                     "mod's own payload, not a vanilla texture.")
        notes.append("**Packaging half only.** The recipe's consumer reference is not built: the "
                     "consumers (`ScoreHud_MH` for A, `GameScoreSmallBannerWidget_MH` for B) cannot be "
                     "written at build 3487906 — `EbxWriterRiff.GetClass` throws `Nullable object must "
                     "have a value` on a class GUID the 2026-11-18 update introduced, so neither a "
                     "clone nor an in-place edit of those assets can be saved. The .fbmod therefore "
                     "adds the cloned asset to `maddengame` with no consumer, which still answers the "
                     "startup-safety half: if the game reaches the title screen, the placement is safe.")
    if probe.key == "c":
        font = next(r for st, r in steps.items() if st.startswith("clone the TTF"))
        notes.append(f"Font RES cloned as `{font['dest_res']}` (0x{0x063994C5:08X}), resource id "
                     f"`{font['dest_res_rid']}`, meta `{font['res_meta_hex']}` (16 zero bytes), "
                     f"{font['res_bytes']} bytes, sha256 `{font['res_sha256']}`, **0 chunks**.")
        notes.append(f"RimeFontConfiguration registration: `font_registered` = {font['font_registered']}; "
                     f"the TTF and RES are in {font['bundle_names']} ({font['bundle_ids']}).")
        style = next(r for st, r in steps.items() if st.startswith("point the clock"))
        notes.append(f"the cloned RimeFontStyle (`{STYLE_DST}`) points its `FontLookup[0].FontAssetPath` "
                     f"at the cloned TTF, and the clock widget's {style['pointers_replaced']} style "
                     "pointer(s) now resolve to it — edited in place, so the HUD's mount of the clock "
                     "is unchanged.")
        notes.append("this is a live-checkable chain: the Quick Play clock must render the cloned face "
                     "(`Tungsten-Bold`) instead of Nordt Regular, with no blank boxes and no fallback text.")
    notes.append("payloads inside the exported `.fbmod` are `FMENC001`-encrypted by MMC's own write "
                 "path, so these checks read the values back from the project (the harness prints them) "
                 "and from the mod's header and resource table (fbmod_inspect).")
    return notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--probe", nargs="+", default=["a", "b", "c"], choices=["a", "b", "c"])
    parser.add_argument("--variant", default="primary", choices=["primary", "fallback"],
                        help="primary = the recipe's bundles_primary; fallback adds the vanilla BRT bundle")
    args = parser.parse_args(argv)
    receipts = []
    for key in args.probe:
        print(f"== probe {key.upper()} ({args.variant})", flush=True)
        try:
            probe = BUILDERS[key](args.variant)
            receipt = export_and_receipt(probe)
            report(probe, receipt, notes_for(probe, receipt))
            receipts.append(receipt)
            print(f"   built {receipt['fbmod']} ({receipt['header']['file_size']} bytes)")
        except HarnessError as error:
            print(f"   FAILED: {error}", file=sys.stderr)
            return 2
    summary = BUILD_ROOT / "packaging_probe_receipts.json"
    if len(receipts) > 1:
        summary.write_text(json.dumps(receipts, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
