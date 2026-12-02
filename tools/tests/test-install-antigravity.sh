#!/usr/bin/env bash
# test-install-antigravity.sh — unit tests for tools/install-antigravity.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$REPO_ROOT/tools/install-antigravity.sh"
TMPDIR_TEST="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_TEST"' EXIT

PASS=0
FAIL=0

# Fresh Gemini config dir for one test. Prints its path.
make_config() {
    mktemp -d "$TMPDIR_TEST/gemini.XXXXXX"
}

# Run the installer with GEMINI_CONFIG_DIR set; sets RC and OUT.
run_install() {
    local config="$1"
    shift
    set +e
    OUT=$(GEMINI_CONFIG_DIR="$config" "$SCRIPT" "$@" 2>&1)
    RC=$?
    set -e
}

pass() {
    echo "  PASS: $1"
    PASS=$((PASS+1))
}

fail() {
    echo "  FAIL: $1"
    echo "$OUT" | sed 's/^/    | /'
    FAIL=$((FAIL+1))
}

# Succeeds when <link> is a symlink pointing to <target>.
links_to() {
    [ -L "$1" ] && [ "$(readlink "$1")" = "$2" ]
}

echo "install-antigravity.sh"

config=$(make_config)
run_install "$config" --global
if [ "$RC" -eq 0 ] && links_to "$config/config/plugins/mazer" "$REPO_ROOT/mazer"; then
    pass "--global links config/plugins/mazer to the mazer folder"
else
    fail "--global links config/plugins/mazer to the mazer folder"
fi

config=$(make_config)
mkdir -p "$config/config/plugins"
ln -s "$REPO_ROOT/plugins/mazer-core" "$config/config/plugins/mazer-core"
run_install "$config" --global
if [ "$RC" -eq 0 ] && [ ! -L "$config/config/plugins/mazer-core" ] \
    && links_to "$config/config/plugins/mazer" "$REPO_ROOT/mazer" \
    && grep -qF "mazer-core" <<<"$OUT" && grep -qF "renamed to mazer" <<<"$OUT"; then
    pass "--global removes the legacy mazer-core link of this clone and says why"
else
    fail "--global removes the legacy mazer-core link of this clone and says why"
fi

config=$(make_config)
mkdir -p "$config/config/plugins" "$TMPDIR_TEST/other-clone"
ln -s "$TMPDIR_TEST/other-clone" "$config/config/plugins/mazer-core"
run_install "$config" --global
if [ "$RC" -eq 0 ] && links_to "$config/config/plugins/mazer-core" "$TMPDIR_TEST/other-clone" \
    && grep -qF "$config/config/plugins/mazer-core" <<<"$OUT"; then
    pass "--global keeps a mazer-core link to another folder and warns with its path"
else
    fail "--global keeps a mazer-core link to another folder and warns with its path"
fi

config=$(make_config)
run_install "$config" --global mazer-core
if [ "$RC" -eq 0 ] && links_to "$config/config/plugins/mazer" "$REPO_ROOT/mazer"; then
    pass "--global mazer-core installs mazer"
else
    fail "--global mazer-core installs mazer"
fi

config=$(make_config)
run_install "$config" --global other-plugin
if [ "$RC" -eq 1 ] && [ ! -e "$config/config/plugins/other-plugin" ]; then
    pass "--global with an unknown name exits 1"
else
    fail "--global with an unknown name exits 1"
fi

config=$(make_config)
workspace=$(mktemp -d "$TMPDIR_TEST/workspace.XXXXXX")
run_install "$config" --workspace "$workspace" mazer-core
if [ "$RC" -eq 0 ] && links_to "$workspace/.agents/plugins/mazer" "$REPO_ROOT/mazer" \
    && [ ! -e "$workspace/.agents/plugins/mazer-core" ]; then
    pass "--workspace <dir> mazer-core links <dir>/.agents/plugins/mazer"
else
    fail "--workspace <dir> mazer-core links <dir>/.agents/plugins/mazer"
fi

config=$(make_config)
run_install "$config" --global
installed_first=$(links_to "$config/config/plugins/mazer" "$REPO_ROOT/mazer" && echo yes || echo no)
run_install "$config" --uninstall-global
removed_default=$([ ! -e "$config/config/plugins/mazer" ] && [ "$RC" -eq 0 ] && echo yes || echo no)
mkdir -p "$config/config/plugins"
ln -s "$REPO_ROOT/plugins/mazer-core" "$config/config/plugins/mazer-core"
run_install "$config" --uninstall-global mazer-core
if [ "$installed_first" = yes ] && [ "$removed_default" = yes ] && [ "$RC" -eq 0 ] && [ ! -L "$config/config/plugins/mazer-core" ]; then
    pass "--uninstall-global removes mazer, and the named legacy link when asked"
else
    fail "--uninstall-global removes mazer, and the named legacy link when asked"
fi

config=$(make_config)
run_install "$config" --global
run_install "$config" --list
if [ "$RC" -eq 0 ] && grep -qE '^mazer +Active \(linked\)' <<<"$OUT"; then
    pass "--list shows mazer as Active (linked)"
else
    fail "--list shows mazer as Active (linked)"
fi

echo
echo "Results: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
