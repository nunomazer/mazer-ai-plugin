#!/usr/bin/env bash
# test-check-public-terms.sh — unit tests for tools/check-public-terms.sh
set -euo pipefail

SCRIPT="$(cd "$(dirname "$0")/.." && pwd)/check-public-terms.sh"
TMPDIR_TEST="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_TEST"' EXIT

PASS=0
FAIL=0

# Create a fresh git repository with the given files ("path=content" pairs).
# Prints the repository path.
make_repo() {
    local repo
    repo=$(mktemp -d "$TMPDIR_TEST/repo.XXXXXX")
    git -C "$repo" init -q
    local pair
    for pair in "$@"; do
        local path="${pair%%=*}"
        local content="${pair#*=}"
        mkdir -p "$repo/$(dirname "$path")"
        printf '%s\n' "$content" > "$repo/$path"
    done
    git -C "$repo" add -A
    printf '%s' "$repo"
}

# Write a term list with the given lines. Prints its path.
make_list() {
    local list
    list=$(mktemp "$TMPDIR_TEST/list.XXXXXX")
    printf '%s\n' "$@" > "$list"
    printf '%s' "$list"
}

# Run the script on a repository with a list; sets RC and OUT.
run_check() {
    local repo="$1" list="$2"
    set +e
    OUT=$(MAZER_PUBLIC_DENYLIST="$list" "$SCRIPT" "$repo" 2>&1)
    RC=$?
    set -e
}

check() {
    local desc="$1" expected_rc="$2" expected_text="${3:-}"
    if [ "$RC" -ne "$expected_rc" ]; then
        echo "  FAIL: $desc — expected exit $expected_rc, got $RC"
        echo "$OUT" | sed 's/^/    | /'
        FAIL=$((FAIL+1))
        return
    fi
    if [ -n "$expected_text" ] && ! grep -qF -- "$expected_text" <<<"$OUT"; then
        echo "  FAIL: $desc — output lacks '$expected_text'"
        echo "$OUT" | sed 's/^/    | /'
        FAIL=$((FAIL+1))
        return
    fi
    echo "  PASS: $desc"
    PASS=$((PASS+1))
}

echo "Testing check-public-terms.sh..."

repo=$(make_repo "README.md=hello"); list=$(make_list "acme")
run_check "$repo" "$list"; check "clean_repo_exits_0" 0

repo=$(make_repo "notes.md=Contract with ACME Corp"); list=$(make_list "acme")
run_check "$repo" "$list"; check "content_match_ignores_case" 1 "Terms in content:"
grep -qF "notes.md" <<<"$OUT" && { echo "  PASS: content_match_names_the_file"; PASS=$((PASS+1)); } \
    || { echo "  FAIL: content_match_names_the_file"; FAIL=$((FAIL+1)); }

repo=$(make_repo "notes.md=The tool can concatenate both files."); list=$(make_list "cat")
run_check "$repo" "$list"; check "whole_word_only" 0

repo=$(make_repo "plugins/acme-tools/README.md=x"); list=$(make_list "acme")
run_check "$repo" "$list"; check "file_name_match" 1 "Terms in file names:"

repo=$(make_repo "README.md=hello"); list=$(make_list "# acme" "")
run_check "$repo" "$list"; check "comments_and_blank_lines_ignored" 2

repo=$(make_repo "README.md=hello")
run_check "$repo" "$TMPDIR_TEST/does-not-exist.txt"; check "missing_list_exits_2" 2

repo=$(make_repo "src/config.php=\$password = 'hunter22';"); list=$(make_list "acme")
run_check "$repo" "$list"; check "credential_outside_tests" 1 "Credential patterns:"

repo=$(make_repo "tests/fixture.php=\$password = 'hunter22';"); list=$(make_list "acme")
run_check "$repo" "$list"; check "credential_inside_tests_ignored" 0

repo=$(make_repo "README.md=hello"); printf 'Contract with acme\n' > "$repo/new-spec.md"; list=$(make_list "acme")
run_check "$repo" "$list"; check "untracked_file_match" 1 "new-spec.md"

repo=$(make_repo "notes.md=Contract with acme"); printf 'hello\n' > "$repo/notes.md"; list=$(make_list "acme")
run_check "$repo" "$list"; check "staged_version_match" 1 "(staged) notes.md"

for variant in "acme-corp" "acme_corp" "acmecorp" "ACME Corp"; do
    repo=$(make_repo "notes.md=Signed by $variant today."); list=$(make_list "acme corp")
    run_check "$repo" "$list"; check "separator_variant_match ($variant)" 1 "Terms in content:"
done

repo=$(make_repo "notes.md=Run acme_tools first."); list=$(make_list "acme")
run_check "$repo" "$list"; check "underscore_suffix_match" 1 "Terms in content:"

repo=$(make_repo "docs/gestão.md=x"); list=$(make_list "gestão")
run_check "$repo" "$list"; check "accented_file_name_match" 1 "Terms in file names:"

repo=$(make_repo "README.md=hello"); printf 'garbage' > "$repo/.git/index"; list=$(make_list "acme")
run_check "$repo" "$list"; check "git_error_exits_2" 2

repo=$(make_repo "notes.md=price 1+1 (approx)"); list=$(make_list "1+1 (approx" "a.b")
run_check "$repo" "$list"; check "regex_characters_in_terms_are_literal" 1 "notes.md"

echo ""
echo "Results: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
