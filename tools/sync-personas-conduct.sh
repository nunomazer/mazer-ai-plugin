#!/usr/bin/env bash
#
# Sync content between markers in the model-facing markdown of every plugin
# (plugins/*/commands, plugins/*/agents, plugins/*/skills, at any depth).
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
# makes commands self-contained at runtime.
#
# Usage:
#   tools/sync-personas-conduct.sh
#
# Run after editing any source file referenced by a marker, then commit.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLUGINS="$REPO_ROOT/plugins"

[[ -d "$PLUGINS" ]] || { echo "Plugins dir not found: $PLUGINS" >&2; exit 1; }

updated=0; unchanged=0; skipped=0

# Phase 1: Mirror commands to skills (so Antigravity can discover them natively)
python3 - "$REPO_ROOT" <<'PY'
import sys, re, pathlib

repo_root = pathlib.Path(sys.argv[1])
plugins_dir = repo_root / "plugins"

for plugin in plugins_dir.iterdir():
    if not plugin.is_dir():
        continue
    commands_dir = plugin / "commands"
    if not commands_dir.is_dir():
        continue
    skills_dir = plugin / "skills"
    skills_dir.mkdir(exist_ok=True)

    for cmd_file in sorted(commands_dir.glob("*.md")):
        cmd_name = cmd_file.stem
        skill_folder = skills_dir / cmd_name
        skill_folder.mkdir(exist_ok=True)
        skill_file = skill_folder / "SKILL.md"

        content = cmd_file.read_text()
        fm_match = re.match(r'^---\s*\n(.*?)\n---\s*\n(.*)$', content, re.DOTALL)
        if fm_match:
            fm_text = fm_match.group(1)
            body = fm_match.group(2)
            desc_match = re.search(r'^description:\s*(.+)$', fm_text, re.MULTILINE)
            description = desc_match.group(1).strip() if desc_match else f"Skill for {cmd_name}"
            new_content = f"---\nname: {cmd_name}\ndescription: {description}\n---\n{body}"
        else:
            new_content = f"---\nname: {cmd_name}\ndescription: Skill for {cmd_name}\n---\n\n{content}"

        if not skill_file.exists() or skill_file.read_text() != new_content:
            skill_file.write_text(new_content)
            print(f"mirrored skill: {skill_file.relative_to(repo_root)}")
PY

# Phase 2: Sync content between markers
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
done < <(find "$PLUGINS" -type d \( -name commands -o -name agents -o -name skills \) \
             -exec find {} -type f -name '*.md' \; | sort)

echo "---"
echo "Updated: $updated  Unchanged: $unchanged  Skipped (no markers): $skipped"
