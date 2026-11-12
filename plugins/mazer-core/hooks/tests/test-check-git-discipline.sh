#!/usr/bin/env bash
# test-check-git-discipline.sh — unit tests for check-git-discipline.sh
set -euo pipefail

SCRIPT="$(cd "$(dirname "$0")/.." && pwd)/check-git-discipline.sh"
TMPDIR_TEST="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_TEST"' EXIT

PASS=0
FAIL=0

# Run the hook with a given command; capture exit code in $RC.
run_hook() {
    local cmd="$1"
    local payload
    payload=$(jq -n --arg cmd "$cmd" '{tool_input: {command: $cmd}}')
    set +e
    printf '%s' "$payload" | "$SCRIPT" >/dev/null 2>&1
    RC=$?
    set -e
}

assert_exit() {
    local desc="$1"
    local expected="$2"
    if [ "$RC" -eq "$expected" ]; then
        echo "  PASS: $desc (exit $RC)"
        PASS=$((PASS+1))
    else
        echo "  FAIL: $desc — expected exit $expected, got $RC"
        FAIL=$((FAIL+1))
    fi
}

echo "Testing check-git-discipline.sh..."

# === The hook no longer gates add/commit, but git push is blocked ===
run_hook "git add ."                       ; assert_exit "allow: git add ."                    0
run_hook "git push origin main"            ; assert_exit "block: git push origin"              2
run_hook "cd foo && git push origin main"  ; assert_exit "block: compound with git push"       2
run_hook 'bash -c "git push"'              ; assert_exit "block: bash -c with git push"        2
run_hook "git  add ."                      ; assert_exit "allow: extra spaces git  add"        0

# === Unrelated and read-only commands ===
run_hook "git log --oneline"               ; assert_exit "allow: git log"                      0
run_hook "git status"                      ; assert_exit "allow: git status"                   0
run_hook "git diff"                        ; assert_exit "allow: git diff"                     0
run_hook "ls -la"                          ; assert_exit "allow: ls -la"                       0

# === False-positive guards: git verbs appearing as data, not as a command ===
run_hook 'grep -rn "git add" .'            ; assert_exit "allow: grep pattern contains git add"     0
run_hook 'echo "remember to git push"'     ; assert_exit "block: echo mentioning git push (accepted substring false positive)" 2
run_hook "git commit-tree HEAD^{tree} -m x"; assert_exit "allow: git commit-tree"                   0
run_hook "git addons --list"               ; assert_exit "allow: git addons (subword)"              0
run_hook "echo gitaddstuff"                ; assert_exit "allow: echo gitaddstuff"                  0

# === git commit with a clean message ===
run_hook 'git commit -m "feat: do stuff"'  ; assert_exit "allow: clean commit msg"             0

# === git commit carrying an AI-authorship mark ===
run_hook 'git commit -m "feat: x\n\nCo-Authored-By: Claude <noreply@anthropic.com>"'; assert_exit "block: Co-Authored-By Claude" 2
run_hook 'git commit -m "🤖 Generated with [Claude Code]"'; assert_exit "block: robot emoji + Generated"  2
run_hook 'git commit -m "Generated with Claude Code"';      assert_exit "block: Generated with Claude"    2
run_hook 'git commit -m "fix: typo in co-authored-by Claude line"'; assert_exit "block: lowercase co-authored-by claude" 2

# === Session-link attribution (Remote Control / cloud harness attachment) ===
run_hook 'git commit -m "feat: x

Claude-Session: https://claude.ai/code/session_01Mywc4SBfpq7ogPnjuwWdTy"'; assert_exit "block: Claude-Session trailer" 2
run_hook 'git commit -q -F - <<MSG
refactor: consolida o portao

Claude-Session: https://claude.ai/code/session_01Mywc4SBfpq7ogPnjuwWdTy
MSG'; assert_exit "block: Claude-Session via heredoc" 2
run_hook 'git commit -m "chore: bump

https://claude.ai/code/session_01Mywc4SBfpq7ogPnjuwWdTy"'; assert_exit "block: bare session URL" 2

# === Session-link guards must not fire on innocent wording ===
run_hook 'git commit -m "feat: add session handling to the auth guard"'; assert_exit "allow: word session in message" 0
run_hook 'git commit -m "docs: link to claude.ai landing page"';        assert_exit "allow: claude.ai without session path" 0

# === Signature text outside a git commit is not the hook's business ===
run_hook 'grep -rn "Co-Authored-By: Claude" .'; assert_exit "allow: grep for the signature string" 0

# === jq absent: fail closed only for git commit ===
JQLESS_BIN="$TMPDIR_TEST/jqless-bin"
mkdir -p "$JQLESS_BIN"
# bash and env are needed by the "#!/usr/bin/env bash" shebang itself;
# without them the exec fails with 127 and the assertion tests nothing.
for b in bash env cat grep printf mkdir rm; do
    src="$(command -v "$b" 2>/dev/null || true)"
    [ -n "$src" ] && ln -sf "$src" "$JQLESS_BIN/$b"
done

run_hook_without_jq() {
    local cmd="$1"
    local payload
    payload=$(jq -n --arg cmd "$cmd" '{tool_input: {command: $cmd}}')
    set +e
    printf '%s' "$payload" | env PATH="$JQLESS_BIN" "$SCRIPT" >/dev/null 2>&1
    RC=$?
    set -e
}

command -v jq >/dev/null && ! PATH="$JQLESS_BIN" command -v jq >/dev/null \
    && echo "  (jq-less PATH prepared)" \
    || echo "  WARNING: could not build a jq-less PATH; next assertions are weak"

run_hook_without_jq "ls -la";                 assert_exit "without jq: innocuous command allowed" 0
run_hook_without_jq "git push origin main";   assert_exit "without jq: git push fails closed"     2
run_hook_without_jq 'git commit -m "feat: x"'; assert_exit "without jq: git commit fails closed"  2

run_hook_without_jq_raw() {
    local raw="$1"
    set +e
    printf '%s' "$raw" | env PATH="$JQLESS_BIN" "$SCRIPT" >/dev/null 2>&1
    RC=$?
    set -e
}
run_hook_without_jq_raw '{"tool_input": {"command": "git push origin main"}}'
assert_exit "without jq: raw payload containing git push origin main" 2

# === Empty / missing command ===
echo '{}' | "$SCRIPT" >/dev/null 2>&1; RC=$?
assert_exit "allow: empty tool_input" 0

echo
echo "Results: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
