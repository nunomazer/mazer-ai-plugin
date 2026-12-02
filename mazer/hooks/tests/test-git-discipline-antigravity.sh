#!/usr/bin/env bash
# test-git-discipline-antigravity.sh — unit tests for check-git-discipline-antigravity.sh
set -euo pipefail

SCRIPT="$(cd "$(dirname "$0")/.." && pwd)/check-git-discipline-antigravity.sh"
TMPDIR_TEST="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_TEST"' EXIT

PASS=0
FAIL=0

run_hook() {
    local cmd="$1"
    local payload
    payload=$(jq -n --arg cmd "$cmd" '{toolCall: {name: "run_command", args: {CommandLine: $cmd}}}')
    OUTPUT=$(printf '%s' "$payload" | "$SCRIPT")
    DECISION=$(printf '%s' "$OUTPUT" | jq -r '.decision // empty')
}

assert_decision() {
    local desc="$1"
    local expected="$2"
    if [ "$DECISION" = "$expected" ]; then
        echo "  PASS: $desc (decision: $DECISION)"
        PASS=$((PASS+1))
    else
        echo "  FAIL: $desc — expected decision '$expected', got '$DECISION' (Output: $OUTPUT)"
        FAIL=$((FAIL+1))
    fi
}

echo "Testing check-git-discipline-antigravity.sh..."

# === The hook no longer gates add/commit, but git push is blocked ===
run_hook "git add ."                      ; assert_decision "allow: git add ."                  "allow"
run_hook "git push origin main"           ; assert_decision "block: git push origin"            "deny"
run_hook "cd foo && git push origin main" ; assert_decision "block: compound with git push"     "deny"
run_hook "git  add ."                     ; assert_decision "allow: extra spaces git  add"      "allow"

# === Unrelated and read-only commands ===
run_hook "git log --oneline"              ; assert_decision "allow: git log"                    "allow"
run_hook "git status"                     ; assert_decision "allow: git status"                 "allow"
run_hook "ls -la"                         ; assert_decision "allow: ls -la"                     "allow"

# === False-positive guards ===
run_hook 'grep -rn "git add" .'           ; assert_decision "allow: grep pattern contains git add" "allow"
run_hook "git commit-tree HEAD^{tree} -m x"; assert_decision "allow: git commit-tree"              "allow"
run_hook "git addons --list"              ; assert_decision "allow: git addons (subword)"          "allow"

# === git commit with a clean message ===
run_hook 'git commit -m "feat: do stuff"' ; assert_decision "allow: clean commit msg"           "allow"

# === git commit carrying an AI-authorship mark ===
run_hook 'git commit -m "feat: x\n\nCo-Authored-By: Claude <noreply@anthropic.com>"'; assert_decision "block: Co-Authored-By Claude" "deny"
run_hook 'git commit -m "feat: x\n\nCo-Authored-By: Gemini"'; assert_decision "block: Co-Authored-By Gemini" "deny"
run_hook 'git commit -m "🤖 Generated with [Claude Code]"';   assert_decision "block: robot emoji + Generated" "deny"
run_hook 'git commit -m "Generated with Claude Code"';        assert_decision "block: Generated with Claude"   "deny"
run_hook 'git commit -m "Generated with Gemini"';             assert_decision "block: Generated with Gemini"   "deny"
run_hook 'git commit -m "chore: bump

https://claude.ai/code/session_01Mywc4SBfpq7ogPnjuwWdTy"';    assert_decision "block: bare session URL"        "deny"

# === Harmless phrases must pass ===
run_hook 'git commit -m "feat: add session handling to the auth guard"'; assert_decision "allow: word session in message" "allow"
run_hook 'git commit -m "docs: link to claude.ai landing page"';         assert_decision "allow: claude.ai without session path" "allow"

# === jq absent: fail closed only for git commit ===
JQLESS_BIN="$TMPDIR_TEST/jqless-bin"
mkdir -p "$JQLESS_BIN"
# bash and env are needed by the "#!/usr/bin/env bash" shebang itself;
# without them the exec fails and the assertion tests nothing.
for b in bash env cat grep printf mkdir rm; do
    src="$(command -v "$b" 2>/dev/null || true)"
    [ -n "$src" ] && ln -sf "$src" "$JQLESS_BIN/$b"
done

run_hook_without_jq() {
    local cmd="$1"
    local payload
    payload=$(jq -n --arg cmd "$cmd" '{toolCall: {name: "run_command", args: {CommandLine: $cmd}}}')
    OUTPUT=$(printf '%s' "$payload" | env PATH="$JQLESS_BIN" "$SCRIPT")
    DECISION=$(printf '%s' "$OUTPUT" | jq -r '.decision // empty')
}

run_hook_without_jq "ls -la";                  assert_decision "without jq: innocuous command allowed" "allow"
run_hook_without_jq "git push origin main";    assert_decision "without jq: git push fails closed"     "deny"
run_hook_without_jq 'git commit -m "feat: x"'; assert_decision "without jq: git commit fails closed"   "deny"

run_hook_without_jq_raw() {
    local raw="$1"
    OUTPUT=$(printf '%s' "$raw" | env PATH="$JQLESS_BIN" "$SCRIPT")
    DECISION=$(printf '%s' "$OUTPUT" | jq -r '.decision // empty')
}
run_hook_without_jq_raw '{"toolCall": {"name": "run_command", "args": {"CommandLine": "git push origin main"}}}'
assert_decision "without jq: raw payload containing git push origin main" "deny"

# === Empty payload ===
OUTPUT=$(echo '{}' | "$SCRIPT")
DECISION=$(printf '%s' "$OUTPUT" | jq -r '.decision // empty')
assert_decision "allow: empty payload" "allow"

echo
echo "Results: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
