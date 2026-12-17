"""
tests/test_body_schema.py: the body profile schema and the HeadManifest contract.

Schema: a fresh profile round-trips, unknown top-level blocks and enum values
fail closed, ranges and age bands are enforced, migrations are explicit and a
newer version is refused. Manifest: required fields, sha256, alpha and the
read/write/verify surface. All temp files live in a temp directory.
"""
import json
import struct
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

from headshots.body import constraints, latents, manifest, schema


def png(width=64, height=96, colour_type=6) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    channels = 4 if colour_type == 6 else 1
    raw = b"".join(b"\x00" + bytes([0] * (width * channels)) for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, colour_type, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def head_manifest(**overrides) -> dict:
    data = {
        "id": "head_01",
        "head_png": "data/headshots/x/head_01.png",
        "sha256": "0" * 64,
        "face": {key: "average" for key in manifest.FACE_REQUIRED},
        "skin": {"tone": "medium tan", "undertone": "warm", "texture": "clear"},
        "hair": {"colour": "dark brown", "texture": "wavy", "length": "medium", "style": "a wavy lob"},
        "ancestry": "black-american,white-american",
        "age": 20,
        "identity": ["mole under the left eye"],
        "light": {"key": "soft 45 camera-left"},
        "camera": {"focal_mm": 85, "height": "eye", "angle": "straight"},
        "schema_version": 1,
    }
    data.update(overrides)
    return data


class SchemaCase(unittest.TestCase):
    def test_new_profile_round_trips(self):
        profile = schema.new_profile("female", 20, "seed")
        self.assertEqual(schema.validate(profile), [])
        again = json.loads(json.dumps(profile))
        self.assertEqual(schema.validate(again), [])
        self.assertEqual(again["meta"]["id"], "seed_01")

    def test_new_profile_age_cues(self):
        self.assertEqual(schema.new_profile("female", 14, "s")["meta"]["development"], "Tanner 3-4")
        self.assertEqual(schema.new_profile("female", 80, "s")["meta"]["menopause"], "post")
        self.assertEqual(constraints.age_band_menopause(45), "peri")

    def test_sex_and_age_refused(self):
        with self.assertRaises(ValueError):
            schema.new_profile("intersex", 20, "s")
        with self.assertRaises(ValueError):
            schema.new_profile("female", 13, "s")

    def test_unknown_block_fails_closed(self):
        profile = schema.new_profile("female", 20, "s")
        profile["tail"] = {}
        self.assertIn("unknown top-level block 'tail'", schema.validate(profile))

    def test_missing_block_fails_closed(self):
        profile = schema.new_profile("female", 20, "s")
        del profile["posture"]
        self.assertIn("missing top-level block 'posture'", schema.validate(profile))

    def test_unknown_enum_and_region_axis(self):
        profile = schema.new_profile("female", 20, "s")
        profile["meta"]["sex"] = "female-ish"
        profile["regions"]["tail_length"] = "long"
        problems = schema.validate(profile)
        self.assertTrue(any("meta.sex" in p for p in problems))
        self.assertTrue(any("tail_length" in p for p in problems))

    def test_region_values_are_checked(self):
        profile = schema.new_profile("female", 20, "s")
        profile["regions"]["waist_width"] = "narrowish"
        self.assertTrue(any("regions.waist_width" in p for p in schema.validate(profile)))

    def test_age_band_and_menopause_must_match_age(self):
        profile = schema.new_profile("female", 20, "s")
        profile["meta"]["age_band"] = "55-80"
        profile["meta"]["menopause"] = "post"
        problems = schema.validate(profile)
        self.assertTrue(any("age_band" in p for p in problems))
        self.assertTrue(any("menopause" in p for p in problems))

    def test_mirror_disagreement(self):
        profile = schema.new_profile("female", 20, "s")
        profile["sex"] = "male"
        self.assertTrue(any("disagrees with meta.sex" in p for p in schema.validate(profile)))

    def test_newer_version_refused(self):
        profile = schema.new_profile("female", 20, "s")
        profile["meta"]["schema_version"] = 99
        with self.assertRaises(ValueError):
            schema.migrate(profile)
        self.assertTrue(any("not supported" in p for p in schema.validate(profile)))

    def test_v0_migration(self):
        profile = {"meta": {"schema_version": 0, "id": "old_01"}, "sex": "female", "age": 30}
        migrated = schema.migrate(profile)
        self.assertEqual(migrated["meta"]["schema_version"], 1)
        self.assertEqual(migrated["meta"]["age_band"], "25-39")
        self.assertEqual(schema.validate(migrated), [])

    def test_drawn_profile_validates(self):
        profile = latents.draw("schema-check", "female", 20, "anime_max")
        self.assertEqual(schema.validate(profile), [])


class ManifestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def write_head(self, name="head.png", data=None):
        path = self.dir / name
        path.write_bytes(png() if data is None else data)
        return path

    def test_build_write_read_verify(self):
        head = self.write_head()
        built = manifest.build(
            manifest_id="head_01", head_png=head,
            face={key: "average" for key in manifest.FACE_REQUIRED},
            skin={"tone": "medium tan", "undertone": "warm", "texture": "clear"},
            hair={"colour": "dark brown", "texture": "wavy", "length": "medium", "style": "a wavy lob"},
            ancestry="black-american", age=20, identity=["mole under the left eye"],
            light={"key": "soft 45 camera-left"},
            camera={"focal_mm": 85, "height": "eye", "angle": "straight"})
        path = manifest.write(self.dir / "head.json", built)
        loaded = manifest.read(path)
        self.assertEqual(manifest.verify(loaded, head), [])

    def test_missing_field_refused(self):
        data = head_manifest()
        del data["skin"]
        with self.assertRaises(ValueError):
            manifest.structural(data)

    def test_empty_identity_refused(self):
        with self.assertRaises(ValueError):
            manifest.structural(head_manifest(identity=[]))

    def test_sha_mismatch_reported(self):
        head = self.write_head()
        data = head_manifest(head_png=str(head))
        self.assertTrue(any("sha256 mismatch" in p for p in manifest.verify(data, head)))

    def test_missing_png_reported(self):
        data = head_manifest(head_png=str(self.dir / "gone.png"))
        self.assertTrue(any("no head PNG" in p for p in manifest.verify(data, self.dir / "gone.png")))

    def test_opaque_png_reported(self):
        head = self.write_head("flat.png", png(colour_type=2))
        data = head_manifest(head_png=str(head))
        problems = manifest.verify(data, head)
        self.assertTrue(any("no alpha" in p for p in problems))

    def test_not_a_png_reported(self):
        head = self.write_head("bad.png", b"not a png")
        data = head_manifest(head_png=str(head))
        self.assertTrue(any("not a PNG" in p for p in manifest.verify(data, head)))

    def test_malformed_json_refused(self):
        path = self.dir / "head.json"
        path.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            manifest.read(path)


if __name__ == "__main__":
    unittest.main()
