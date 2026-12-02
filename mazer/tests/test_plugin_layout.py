#!/usr/bin/env python3
import json
import os
import re
import shutil
import subprocess
import tempfile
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
README_FILES = (REPO_ROOT / "README.md", PLUGIN_DIR / "README.md")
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

    def test_readme_relative_links_resolve(self):
        for readme in README_FILES:
            for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", readme.read_text(encoding="utf-8")):
                if re.match(r"[a-z]+:", target):
                    continue
                with self.subTest(readme=str(readme.relative_to(REPO_ROOT)), target=target):
                    self.assertTrue((readme.parent / target).exists())

    def test_readme_antigravity_paths_include_the_plugins_folder(self):
        for readme in README_FILES:
            for path in re.findall(r"\.gemini/config/[^\s`)]*", readme.read_text(encoding="utf-8")):
                with self.subTest(readme=str(readme.relative_to(REPO_ROOT)), path=path):
                    self.assertTrue(path.startswith(".gemini/config/plugins/"))

    def test_upgrade_section_keeps_a_project_scope_install_in_project_scope(self):
        text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        section = text.split("## Upgrading from mazer-core", 1)[1].split("\n## ", 1)[0]
        self.assertIn("--scope project", section)

    def test_hook_asks_the_user_to_run_verify_git_config(self):
        for path in sorted((PLUGIN_DIR / "hooks").glob("*.sh")) + [PLUGIN_DIR / "README.md"]:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=str(path.relative_to(PLUGIN_DIR))):
                self.assertNotRegex(text, r"settings\.json — run /mazer-verify-git-config")
                if "Blocked: the commit message carries" in text and "/mazer-verify-git-config" in text:
                    self.assertIn("ask the user to run /mazer-verify-git-config", text)


CLAUDE_AGENTS_DIR = PLUGIN_DIR / "claude-agents"
ANTIGRAVITY_AGENTS_DIR = PLUGIN_DIR / "agents"
SYNC_SCRIPT = REPO_ROOT / "tools" / "sync-personas-conduct.sh"
AGENT_TOOLS = {
    "mazer-language-reviewer": ("Read, Grep, Glob", ["read_file"]),
    "mazer-php-comment-reviewer": ("Read, Grep, Glob, Bash", ["read_file", "run_command", "manage_task"]),
}


def split_frontmatter(path):
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", path.read_text(encoding="utf-8"), re.DOTALL)
    return dict(re.findall(r"(?m)^([A-Za-z][\w-]*): ?(.*)$", match.group(1))), match.group(2)


def antigravity_agent(source, tools):
    """O agente que o Antigravity lê: o texto da fonte do Claude Code, com o frontmatter no formato do Antigravity."""
    fields, body = split_frontmatter(source)
    lines = [
        f"# Generated from claude-agents/{source.name} by tools/sync-personas-conduct.sh. Edit the source, then run the script.",
        f"name: {fields['name']}",
        f"description: {fields['description']}",
        "tools:",
        *[f"  - {tool}" for tool in tools],
        "mainAgent: false",
        "subagent: true",
    ]
    return "---\n" + "\n".join(lines) + "\n---\n" + body


class TestAgents(unittest.TestCase):
    """Claude Code lê os agentes de claude-agents/, pelo manifesto; o Antigravity lê agents/, gerado a partir deles."""

    def test_claude_code_manifest_lists_the_claude_agents(self):
        manifest = read_json(PLUGIN_DIR / ".claude-plugin" / "plugin.json")
        self.assertEqual(manifest.get("agents"), [f"./claude-agents/{name}.md" for name in AGENT_TOOLS])
        for name in AGENT_TOOLS:
            self.assertTrue((CLAUDE_AGENTS_DIR / f"{name}.md").is_file(), name)

    def test_claude_code_agents_keep_their_tools_and_model(self):
        for name, (claude_tools, _) in AGENT_TOOLS.items():
            fields, _ = split_frontmatter(CLAUDE_AGENTS_DIR / f"{name}.md")
            with self.subTest(agent=name):
                self.assertEqual(fields.get("tools"), claude_tools)
                self.assertEqual(fields.get("model"), "sonnet")

    def test_antigravity_agents_are_generated_from_the_claude_code_agents(self):
        self.assertEqual(sorted(path.name for path in ANTIGRAVITY_AGENTS_DIR.glob("*.md")), sorted(f"{name}.md" for name in AGENT_TOOLS))
        for name, (_, native_tools) in AGENT_TOOLS.items():
            with self.subTest(agent=name):
                actual = (ANTIGRAVITY_AGENTS_DIR / f"{name}.md").read_text(encoding="utf-8")
                expected = antigravity_agent(CLAUDE_AGENTS_DIR / f"{name}.md", native_tools)
                self.assertTrue(actual == expected, f"agents/{name}.md is stale: run tools/sync-personas-conduct.sh")


class TestAgentGeneration(unittest.TestCase):
    """O script de sincronização, rodado numa cópia do repositório."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "tools").mkdir()
        shutil.copy2(SYNC_SCRIPT, self.tmp / "tools")
        shutil.copytree(PLUGIN_DIR, self.tmp / "mazer", ignore=shutil.ignore_patterns("video", "tests", "__pycache__"))
        self.source = self.tmp / "mazer" / "claude-agents" / "mazer-language-reviewer.md"
        self.generated = self.tmp / "mazer" / "agents" / "mazer-language-reviewer.md"

    def edit_source(self, old, new, extra=""):
        text = self.source.read_text(encoding="utf-8")
        self.assertIn(old, text)
        self.source.write_text(text.replace(old, new, 1) + extra, encoding="utf-8")

    def run_sync(self):
        script = self.tmp / "tools" / SYNC_SCRIPT.name
        return subprocess.run(["bash", str(script)], capture_output=True, text=True)

    def test_sync_regenerates_the_antigravity_agent_after_a_source_edit(self):
        self.edit_source("tools: Read, Grep, Glob", "tools: Read, Grep, Glob, WebFetch", extra="\nOne more line.\n")
        result = self.run_sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = self.generated.read_text(encoding="utf-8")
        self.assertIn("tools:\n  - read_file\n  - search_web\nmainAgent: false\n", generated)
        self.assertTrue(generated.endswith("\nOne more line.\n"))
        self.assertIn("generated: mazer/agents/mazer-language-reviewer.md", result.stdout)

    def test_sync_refuses_a_description_that_is_not_a_single_line(self):
        before = self.generated.read_text(encoding="utf-8")
        self.edit_source("description: Use to audit", "description: >-\n  Use to audit")
        result = self.run_sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("description", result.stderr)
        self.assertEqual(self.generated.read_text(encoding="utf-8"), before)

    def test_sync_refuses_a_tool_with_no_antigravity_equivalent(self):
        before = self.generated.read_text(encoding="utf-8")
        self.edit_source("tools: Read, Grep, Glob", "tools: Read, NotebookEdit")
        result = self.run_sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("NotebookEdit", result.stderr)
        self.assertEqual(self.generated.read_text(encoding="utf-8"), before)


SCRIPT_CALL = re.compile(r'(?:MAZER_ROOT="[^"\n]*"; )?python3 "[^"\n]*/scripts/([a-z_]+\.py)"')
SKILLS_WITH_SCRIPTS = {"mazer-code-reviewer", "mazer-explain"}


def resolve_script_call(call, home):
    """Caminho do script que o bash monta para a chamada, num ambiente sem CLAUDE_PLUGIN_ROOT, como o do modelo."""
    command = call.replace('python3 "', "printf '%s' \"", 1)
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    return subprocess.run(["bash", "-c", command], env=env, capture_output=True, text=True, check=True).stdout


class TestScriptPaths(unittest.TestCase):
    """Claude Code troca só o token exato ${CLAUDE_PLUGIN_ROOT} no texto da skill; o Antigravity não troca nada."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def script_calls(self):
        calls = {}
        for skill_dir in sorted(SKILLS_DIR.iterdir()):
            body = skill_body(skill_dir.name)
            found = [match for match in SCRIPT_CALL.finditer(body)]
            if found:
                calls[skill_dir.name] = (body, found)
            for line in body.splitlines():
                if re.search(r'python3 "[^"\n]*/scripts/', line):
                    with self.subTest(skill=skill_dir.name, line=line.strip()[:80]):
                        self.assertRegex(line, SCRIPT_CALL)
        self.assertEqual(set(calls), SKILLS_WITH_SCRIPTS)
        return calls

    def test_plugin_root_token_is_never_given_a_shell_default(self):
        for path in model_facing_files():
            with self.subTest(path=str(path.relative_to(PLUGIN_DIR))):
                count = path.read_text(encoding="utf-8").count("${CLAUDE_PLUGIN_ROOT:-")
                self.assertEqual(count, 0, "Claude Code substitutes only the exact ${CLAUDE_PLUGIN_ROOT} token")

    def test_script_calls_resolve_in_claude_code(self):
        root = self.tmp / "plugin root" / "mazer"
        root.parent.mkdir()
        root.symlink_to(PLUGIN_DIR)
        home = self.tmp / "home"
        home.mkdir()
        for skill, (body, _) in self.script_calls().items():
            loaded = body.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
            for match in SCRIPT_CALL.finditer(loaded):
                with self.subTest(skill=skill, call=match.group(0)[-60:]):
                    path = resolve_script_call(match.group(0), home)
                    self.assertEqual(path, f"{root}/scripts/{match.group(1)}")
                    self.assertTrue(Path(path).is_file())

    def test_script_calls_resolve_in_antigravity_global_install(self):
        home = self.tmp / "home"
        plugins = home / ".gemini" / "config" / "plugins"
        plugins.mkdir(parents=True)
        (plugins / "mazer").symlink_to(PLUGIN_DIR)
        for skill, (_, found) in self.script_calls().items():
            for match in found:
                with self.subTest(skill=skill, call=match.group(0)[-60:]):
                    path = resolve_script_call(match.group(0), home)
                    self.assertEqual(path, f"{plugins}/mazer/scripts/{match.group(1)}")
                    self.assertTrue(Path(path).is_file())


if __name__ == "__main__":
    unittest.main()
