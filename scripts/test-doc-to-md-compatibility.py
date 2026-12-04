#!/usr/bin/env python3
"""Exercise package validation without installing a YAML parser or book runtime."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parent
SOURCE = SCRIPTS.parent / "skills" / "doc-to-md"


class CompatibilityChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.skill = Path(tmp.name) / "doc-to-md"
        references = self.skill / "references"
        references.mkdir(parents=True)
        for name in ("support-matrix.md", "python-profiles.md", "compatibility.json"):
            shutil.copyfile(SOURCE / "references" / name, references / name)
        for lock in SOURCE.glob("requirements-*.hashes.txt"):
            (self.skill / lock.name).touch()
        self.markdown = self.skill / "SKILL.md"
        shutil.copyfile(SOURCE / "SKILL.md", self.markdown)
        self.manifest = references / "compatibility.json"
        self.data = json.loads(self.manifest.read_text(encoding="utf-8"))

    def validate(self, error=None):
        run = subprocess.run([sys.executable, "-B", str(SCRIPTS / "validate-doc-to-md-compatibility.py"),
                              str(self.skill)], text=True, capture_output=True)
        self.assertEqual(run.returncode, int(error is not None), run.stderr)
        if error:
            self.assertIn(error, run.stderr)

    def test_current_and_legacy_package(self):
        self.validate()
        legacy = ["---", "name: doc-to-md", "description: Historical package", "compatibility:"]
        for key, value in self.data.items():
            if isinstance(value, list):
                legacy.append(f"  {key}:")
                legacy.extend(f"    - {json.dumps(item)}" for item in value)
            else:
                legacy.append(f"  {key}: {json.dumps(value)}")
        self.markdown.write_text("\n".join(legacy + ["---", ""]), encoding="utf-8")
        self.validate("expected metadata.compatibility")
        self.manifest.unlink()
        self.validate()

    def test_missing_or_mistyped_summary_fields(self):
        for key in ("required_commands", "optional_commands", "supported_runtimes", "trust_boundary", "runtime_requirement"):
            for value in (None, 123):
                with self.subTest(key=key, value=value):
                    data = dict(self.data)
                    if value is None:
                        del data[key]
                    else:
                        data[key] = value
                    self.manifest.write_text(json.dumps(data), encoding="utf-8")
                    self.validate(f"compatibility.{key}")

    def test_repeating_primary_runtime_does_not_cover_another_supported_runtime(self):
        self.data["supported_runtimes"] = [self.data["primary_runtime"]]
        self.manifest.write_text(json.dumps(self.data), encoding="utf-8")
        self.validate("does not list support-matrix environment")

    def test_each_maintained_profile_and_component_is_required(self):
        profiles = self.data["hash_profiles"]
        for incomplete in (profiles[:1], [profiles[0].rsplit(",", 1)[0], *profiles[1:]]):
            with self.subTest(profiles=incomplete):
                self.manifest.write_text(json.dumps(dict(self.data, hash_profiles=incomplete)), encoding="utf-8")
                self.validate("must match all maintained profiles and components")

    def test_duplicate_metadata_cannot_shadow_a_valid_pointer(self):
        text = self.markdown.read_text(encoding="utf-8")
        self.markdown.write_text(text.replace("\n---\n", "\nmetadata: {}\n---\n", 1), encoding="utf-8")
        self.validate("duplicate metadata")

    def test_pointer_can_have_yaml_comments(self):
        text = self.markdown.read_text(encoding="utf-8").replace("metadata:\n", "metadata: # discovery data\n", 1)
        text = text.replace("references/compatibility.json\n", "references/compatibility.json # package relative\n", 1)
        self.markdown.write_text(text, encoding="utf-8")
        self.validate()


if __name__ == "__main__":
    unittest.main()
