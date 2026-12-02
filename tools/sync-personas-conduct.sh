#!/usr/bin/env bash
#
# Sync content between markers in the model-facing markdown of the plugin
# (mazer/claude-agents and mazer/skills, at any depth), then generate the
# Antigravity agents in mazer/agents from mazer/claude-agents.
#
# Markers are pairs of HTML comments declaring their own source file:
#   <!-- NAME BEGIN — synced from <repo-relative-path>[; ...optional text] -->
#   ...content...
#   <!-- NAME END -->
#
# The script:
#   - finds every BEGIN/END pair (regardless of NAME);
#   - reads the source file at <repo-root>/<repo-relative-path>;
#   - replaces the content between markers with the source content (trimmed).
#
# A path ending in #<anchor> copies one section only: the heading whose slug
# is <anchor> (lowercase, accents dropped, other characters as "-"), down to
# the next heading of the same or a higher level. Exactly one heading must
# match. Example: personas/explain-analysis.md#revisao-por-leitor-novo.
#
# A single file may have multiple distinct marker pairs (e.g. BASE-CONDUCT,
# LANGUAGE-REGISTER and TOOLKIT). Each is resolved independently from its own
# source-path declaration. Files without markers are skipped silently, so new
# surfaces need no curated list. READMEs and docs are deliberately outside the
# scan: they document the marker syntax with placeholder paths, which would
# otherwise be matched and fail to resolve.
#
# Why build-time (not runtime `!`cat``): Claude Code's "allowed working
# directories" policy blocks `!`bash`` reading files outside the session cwd,
# breaking plugins installed at marketplace paths. Inlining at build-time
# makes skills and agents self-contained at runtime.
#
# Usage:
#   tools/sync-personas-conduct.sh
#
# Run after editing any source file referenced by a marker, then commit.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLUGIN_DIR="$REPO_ROOT/mazer"

[[ -d "$PLUGIN_DIR" ]] || { echo "Plugin dir not found: $PLUGIN_DIR" >&2; exit 1; }

updated=0; unchanged=0; skipped=0

# Sync content between markers
while IFS= read -r cmd; do
    name="${cmd#"$REPO_ROOT/"}"
    set +e
    out=$(python3 - "$REPO_ROOT" "$cmd" <<'PY' 2>&1
import sys, re, pathlib, unicodedata
repo_root = pathlib.Path(sys.argv[1])
cmd_path  = pathlib.Path(sys.argv[2])
cmd_text  = cmd_path.read_text()

# Match: <!-- NAME BEGIN — synced from <src> [...trailing...] -->BODY<!-- NAME END -->
pattern = re.compile(
    r'(?P<begin><!-- (?P<name>[A-Z][\w-]*) BEGIN — synced from (?P<src>[^;\s]+)[^>]*-->)'
    r'(?P<body>.*?)'
    r'(?P<end><!-- (?P=name) END -->)',
    re.DOTALL,
)

def slug(heading: str) -> str:
    plain = unicodedata.normalize('NFKD', heading)
    plain = ''.join(c for c in plain if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', '-', plain.lower()).strip('-')

def section(text: str, anchor: str, marker: str) -> str:
    # The heading whose slug is the anchor, down to the next heading of the same
    # or a higher level. Headings inside fenced code blocks do not count.
    lines = text.splitlines()
    headings, fence = [], False
    for index, line in enumerate(lines):
        if line.startswith('```'):
            fence = not fence
            continue
        heading = None if fence else re.match(r'^(#{1,6}) (.+?)\s*$', line)
        if heading:
            headings.append((index, len(heading.group(1)), slug(heading.group(2))))
    found = [h for h in headings if h[2] == anchor]
    if len(found) != 1:
        raise SystemExit(f"[ERROR] marker '{marker}': {len(found)} headings match '#{anchor}'")
    start, level, _ = found[0]
    end = next((i for i, l, _ in headings if i > start and l <= level), len(lines))
    return '\n'.join(lines[start:end]).strip()

def replace_block(m: re.Match) -> str:
    begin_marker = m.group('begin')
    end_marker   = m.group('end')
    src_rel, _, anchor = m.group('src').partition('#')
    src_path     = repo_root / src_rel
    if not src_path.exists():
        raise SystemExit(f"[ERROR] source file not found for marker '{m.group('name')}': {src_path}")
    src_content = src_path.read_text().strip()
    if anchor:
        src_content = section(src_content, anchor, m.group('name'))
    return f"{begin_marker}\n\n{src_content}\n\n{end_marker}"

if not pattern.search(cmd_text):
    sys.exit(10)  # no markers — not a synced file

new = pattern.sub(replace_block, cmd_text)
if new != cmd_text:
    cmd_path.write_text(new)
    sys.exit(0)   # updated
sys.exit(11)      # already in sync
PY
)
    rc=$?
    set -e
    case $rc in
        0)  echo "synced:    $name"; updated=$((updated + 1)) ;;
        10) skipped=$((skipped + 1)) ;;
        11) echo "unchanged: $name"; unchanged=$((unchanged + 1)) ;;
        *)  echo "ERROR processing $name (exit $rc):" >&2; echo "$out" >&2; exit 2 ;;
    esac
done < <(find "$PLUGIN_DIR" -type d \( -name claude-agents -o -name skills \) \
             -exec find {} -type f -name '*.md' \; | sort)

# Generate the Antigravity agents. Claude Code reads its agents from
# claude-agents/, listed in .claude-plugin/plugin.json; Antigravity reads only
# agents/, with its own tool names and fields. Each agents/<name>.md is the
# body of claude-agents/<name>.md under an Antigravity frontmatter.
mkdir -p "$PLUGIN_DIR/agents"
while IFS= read -r source; do
    target="$PLUGIN_DIR/agents/$(basename "$source")"
    name="${target#"$REPO_ROOT/"}"
    set +e
    out=$(python3 - "$source" "$target" <<'PY' 2>&1
import sys, re, pathlib
source = pathlib.Path(sys.argv[1])
target = pathlib.Path(sys.argv[2])

# Claude Code tool -> Antigravity tools, as in Antigravity's guide for
# importing Claude Code subagents. An unmapped name may hang an Antigravity
# subagent, so an unknown tool stops the script.
TOOLS = {
    "Read": ["read_file"], "Glob": ["read_file"], "Grep": ["read_file"],
    "Edit": ["edit_file"], "MultiEdit": ["edit_file"], "Write": ["write_file"],
    "Bash": ["run_command", "manage_task"],
    "WebSearch": ["search_web"], "WebFetch": ["search_web"],
}

match = re.match(r"^---\n(.*?)\n---\n(.*)$", source.read_text(encoding="utf-8"), re.DOTALL)
if not match:
    raise SystemExit(f"[ERROR] {source.name}: no frontmatter")
fields = dict(re.findall(r"(?m)^([A-Za-z][\w-]*): ?(.*)$", match.group(1)))
for key in ("name", "description", "tools"):
    if not fields.get(key):
        raise SystemExit(f"[ERROR] {source.name}: frontmatter without '{key}'")
# The generated frontmatter copies the description line as is, so it must be
# a single-line plain value, not a block scalar or a value folded over lines.
if fields["description"][:1] in ">|" or re.search(r"(?m)^description: .*\n[ \t]", match.group(1)):
    raise SystemExit(f"[ERROR] {source.name}: description must be a single line")

tools = []
for tool in (t.strip() for t in fields["tools"].split(",")):
    if tool not in TOOLS:
        raise SystemExit(f"[ERROR] {source.name}: tool '{tool}' has no Antigravity equivalent in TOOLS")
    tools += [t for t in TOOLS[tool] if t not in tools]

lines = [
    f"# Generated from claude-agents/{source.name} by tools/sync-personas-conduct.sh. Edit the source, then run the script.",
    f"name: {fields['name']}",
    f"description: {fields['description']}",
    "tools:",
    *[f"  - {tool}" for tool in tools],
    "mainAgent: false",
    "subagent: true",
]
new = "---\n" + "\n".join(lines) + "\n---\n" + match.group(2)
if target.exists() and target.read_text(encoding="utf-8") == new:
    sys.exit(11)  # already generated
target.write_text(new, encoding="utf-8")
PY
)
    rc=$?
    set -e
    case $rc in
        0)  echo "generated: $name"; updated=$((updated + 1)) ;;
        11) echo "unchanged: $name"; unchanged=$((unchanged + 1)) ;;
        *)  echo "ERROR generating $name (exit $rc):" >&2; echo "$out" >&2; exit 2 ;;
    esac
done < <(find "$PLUGIN_DIR/claude-agents" -maxdepth 1 -type f -name '*.md' | sort)

echo "---"
echo "Updated: $updated  Unchanged: $unchanged  Skipped (no markers): $skipped"
