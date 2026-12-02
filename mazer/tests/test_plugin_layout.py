#!/usr/bin/env python3
import json
import re
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_DIR.parent
MODEL_FACING_SUFFIXES = {".md", ".sh", ".py", ".json"}
EXCLUDED_DIRS = {"tests", "video", "__pycache__"}
SKILLS_DIR = PLUGIN_DIR / "skills"
USER_INVOKED = (
    "mazer-code-reviewer",
    "mazer-engineer",
    "mazer-explain",
    "mazer-language-review",
    "mazer-product-owner",
    "mazer-review-comments",
    "mazer-verify-git-config",
)
MODEL_ONLY = ("git-discipline", "writing-php-comments")
FIELD_ORDER = ("name", "description", "argument-hint", "allowed-tools", "disable-model-invocation")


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


def frontmatter_fields(skill):
    """Pares chave/valor do frontmatter da skill, com o valor em texto cru."""
    text = (SKILLS_DIR / skill / "SKILL.md").read_text(encoding="utf-8")
    block = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL).group(1)
    return dict(re.findall(r"(?m)^([A-Za-z][\w-]*): ?(.*)$", block))


def skill_body(skill):
    text = (SKILLS_DIR / skill / "SKILL.md").read_text(encoding="utf-8")
    return re.sub(r"^---\n.*?\n---\n", "", text, count=1, flags=re.DOTALL)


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
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("mazer-core", text)
                self.assertNotRegex(text, r"\bmazer-po\b")
                self.assertNotIn("po-toolkit", text)

    def test_commands_dir_is_gone(self):
        self.assertFalse((PLUGIN_DIR / "commands").exists())

    def test_skill_name_matches_folder(self):
        for folder in sorted(path for path in SKILLS_DIR.iterdir() if path.is_dir()):
            with self.subTest(skill=folder.name):
                self.assertEqual(frontmatter_fields(folder.name).get("name"), folder.name)

    def test_user_invoked_skills_carry_argument_hint(self):
        for skill in USER_INVOKED:
            with self.subTest(skill=skill):
                self.assertTrue(frontmatter_fields(skill).get("argument-hint", "").strip())

    def test_only_explain_is_model_invocable_among_user_invoked(self):
        for skill in USER_INVOKED:
            with self.subTest(skill=skill):
                fields = frontmatter_fields(skill)
                if skill == "mazer-explain":
                    self.assertNotIn("disable-model-invocation", fields)
                else:
                    self.assertEqual(fields.get("disable-model-invocation"), "true")

    def test_model_only_skills(self):
        for skill in MODEL_ONLY:
            with self.subTest(skill=skill):
                self.assertNotIn("disable-model-invocation", frontmatter_fields(skill))
                self.assertFalse(skill.startswith("mazer-"))

    def test_skills_invoked_by_other_skills_stay_model_invocable(self):
        invoked = set()
        for folder in sorted(path for path in SKILLS_DIR.iterdir() if path.is_dir()):
            invoked.update(re.findall(r"Invoke `/(mazer-[a-z-]+)`", skill_body(folder.name)))
        self.assertIn("mazer-explain", invoked)
        for skill in sorted(invoked):
            with self.subTest(skill=skill):
                self.assertNotIn("disable-model-invocation", frontmatter_fields(skill))

    def test_allowed_tools_carried_over(self):
        self.assertEqual(
            frontmatter_fields("mazer-language-review").get("allowed-tools"),
            '["Agent", "Read", "Edit", "Write", "AskUserQuestion"]',
        )
        self.assertEqual(frontmatter_fields("mazer-review-comments").get("allowed-tools"), '["Agent"]')

    def test_frontmatter_field_order(self):
        for skill in USER_INVOKED:
            with self.subTest(skill=skill):
                keys = [key for key in frontmatter_fields(skill) if key in FIELD_ORDER]
                self.assertEqual(keys, sorted(keys, key=FIELD_ORDER.index))

    def test_no_reference_to_removed_allow_git_command(self):
        for path in model_facing_files():
            with self.subTest(path=str(path.relative_to(PLUGIN_DIR))):
                self.assertNotIn("mazer-allow-git", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
