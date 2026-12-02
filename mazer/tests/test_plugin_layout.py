#!/usr/bin/env python3
import json
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_DIR.parent
MODEL_FACING_SUFFIXES = {".md", ".sh", ".py", ".json"}
EXCLUDED_DIRS = {"tests", "video", "__pycache__"}


def model_facing_files():
    """Arquivos do plugin que o modelo ou o harness leem; os READMEs são para pessoas."""
    files = []
    for path in sorted(PLUGIN_DIR.rglob("*")):
        relative = path.relative_to(PLUGIN_DIR)
        if not path.is_file() or path.suffix not in MODEL_FACING_SUFFIXES:
            continue
        if relative.parts[0] in EXCLUDED_DIRS or path.name == "README.md":
            continue
        files.append(path)
    return files


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestPluginLayout(unittest.TestCase):
    def test_plugin_lives_in_mazer_folder(self):
        self.assertEqual(PLUGIN_DIR.name, "mazer")
        self.assertFalse((REPO_ROOT / "plugins").exists())

    def test_manifests_name_and_version(self):
        for relative in (".claude-plugin/plugin.json", "plugin.json"):
            with self.subTest(path=relative):
                manifest = read_json(PLUGIN_DIR / relative)
                self.assertEqual(manifest["name"], "mazer")
                self.assertEqual(manifest["version"], "2.0.0")

    def test_marketplace_entry_and_rename(self):
        marketplace = read_json(REPO_ROOT / ".claude-plugin" / "marketplace.json")
        self.assertEqual(marketplace["plugins"], [{"name": "mazer", "source": "./mazer"}])
        self.assertEqual(marketplace["renames"], {"mazer-core": "mazer"})

    def test_no_legacy_names(self):
        files = model_facing_files()
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=str(path.relative_to(PLUGIN_DIR))):
                self.assertNotIn("mazer-core", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
