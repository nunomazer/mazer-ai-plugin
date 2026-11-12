#!/usr/bin/env bash
# check-public-terms.sh — confirms that the files of a repository carry no term
# from a private list (client and company names, hosts, repositories, workspace
# paths, ticket keys, excerpts of client code) and no credential.
#
# The list lives outside the repository, because it names what must not be
# published: $MAZER_PUBLIC_DENYLIST, or
# ${XDG_CONFIG_HOME:-$HOME/.config}/mazer-ai-plugin/denylist.txt by default.
# One term per line; blank lines and lines starting with # are ignored.
#
# Matching: case-insensitive; a term must not be preceded or followed by a
# letter or digit, so "cat" does not match "concatenate" but matches "cat_api".
# Inside a term, a space, "-" or "_" matches any run of those characters or
# none, so "acme corp" also matches "acme-corp", "acme_corp" and "acmecorp".
# A term split across two lines is not found.
#
# Scope: the working tree (tracked and untracked files, minus ignored ones)
# and the staged version of each file, in content and in file names.
#
# Usage: tools/check-public-terms.sh [repo-dir]
# Exit: 0 nothing found; 1 something found; 2 list missing or empty, repo-dir
# not a git repository, or git failed.
set -euo pipefail

REPO_DIR="${1:-.}"
LIST="${MAZER_PUBLIC_DENYLIST:-${XDG_CONFIG_HOME:-$HOME/.config}/mazer-ai-plugin/denylist.txt}"

if [ ! -f "$LIST" ]; then
    echo "check-public-terms: term list not found: $LIST" >&2
    exit 2
fi

if ! TOP=$(git -C "$REPO_DIR" rev-parse --show-toplevel 2>/dev/null); then
    echo "check-public-terms: not a git repository: $REPO_DIR" >&2
    exit 2
fi

PATTERNS="$(mktemp)"
trap 'rm -f "$PATTERNS"' EXIT

# One extended regex per term: regex characters escaped, separators made
# interchangeable, and letter-or-digit boundaries on both sides.
tr -d '\r' < "$LIST" \
    | grep -v -E '^[[:space:]]*(#|$)' \
    | sed -E \
        -e 's/[[\.*^$+?(){|]/\\&/g' \
        -e 's/[-_[:space:]]+/[-_[:space:]]*/g' \
        -e 's/^(.*)$/(^|[^[:alnum:]])(\1)([^[:alnum:]]|$)/' \
    > "$PATTERNS" || true

if [ ! -s "$PATTERNS" ]; then
    echo "check-public-terms: term list has no terms: $LIST" >&2
    exit 2
fi

# Runs a command whose exit 1 means "nothing found"; any higher exit is an
# error and ends the check with exit 2.
search() {
    local rc=0
    "$@" || rc=$?
    if [ "$rc" -gt 1 ]; then
        echo "check-public-terms: command failed (exit $rc): $*" >&2
        return 2
    fi
    return 0
}

# Searches the working tree (with untracked files) and the index. Prints the
# working-tree matches, then the index matches that differ from them, marked
# "(staged)": text a commit would carry although the working copy no longer has it.
grep_tree_and_index() {
    local worktree index
    worktree=$(search git -C "$TOP" grep --untracked "$@") || return 2
    index=$(search git -C "$TOP" grep --cached "$@") || return 2
    printf '%s\n' "$worktree" | grep -v '^$' || true
    printf '%s\n' "$index" | grep -v '^$' | grep -vxF -f <(printf '%s\n' "$worktree") | sed 's/^/(staged) /' || true
}

CREDENTIAL_PATTERNS=(
    'ghp_[A-Za-z0-9]{36}'
    'github_pat_[A-Za-z0-9_]{22,}'
    'gh[ousr]_[A-Za-z0-9]{36}'
    'AKIA[0-9A-Z]{16}'
    'xox[abprs]-[A-Za-z0-9-]{10,}'
    '-----BEGIN [A-Z ]*PRIVATE KEY-----'
    '[a-z2-7]{52}'
    '[A-Za-z0-9]{76}AZDO[A-Za-z0-9]{4}'
)
ASSIGNMENT_PATTERN="(password|passwd|pwd|secret|token)[[:space:]]*[:=][[:space:]]*['\"][^'\"]{4,}"
NOT_TESTS=(-- . ':!tests/*' ':!*/tests/*')

pattern_args=()
for pattern in "${CREDENTIAL_PATTERNS[@]}"; do
    pattern_args+=(-e "$pattern")
done

content=$(grep_tree_and_index -I -n -i -E -f "$PATTERNS") || exit 2
file_list=$(search git -C "$TOP" -c core.quotePath=false ls-files --cached --others --exclude-standard) || exit 2
names=$(printf '%s\n' "$file_list" | sort -u | search grep -i -E -f "$PATTERNS") || exit 2
token_hits=$(grep_tree_and_index -I -n -E "${pattern_args[@]}" "${NOT_TESTS[@]}") || exit 2
assignment_hits=$(grep_tree_and_index -I -n -i -E -e "$ASSIGNMENT_PATTERN" "${NOT_TESTS[@]}") || exit 2
credentials=$(printf '%s\n%s\n' "$token_hits" "$assignment_hits" | grep -v '^$' | sort -u || true)

found=0
report() {
    local title="$1" lines="$2"
    if [ -n "$lines" ]; then
        echo "$title"
        echo "$lines" | sed 's/^/  /'
        found=1
    fi
}

report "Terms in content:" "$content"
report "Terms in file names:" "$names"
report "Credential patterns:" "$credentials"
echo "Note: paths under tests/ are not scanned for credential patterns; test fixtures carry fake credentials on purpose."

if [ "$found" -eq 0 ]; then
    echo "No listed term and no credential pattern found."
fi
exit "$found"
