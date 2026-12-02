#!/usr/bin/env bash
#
# install-antigravity.sh — Manage the Antigravity (AGY / Gemini CLI) install of the mazer plugin
#
# Usage:
#   ./tools/install-antigravity.sh --global [mazer]
#   ./tools/install-antigravity.sh --workspace <dir> [mazer]
#   ./tools/install-antigravity.sh --list
#   ./tools/install-antigravity.sh --uninstall-global [name]
#   ./tools/install-antigravity.sh --help
#
# The plugin was called mazer-core before 2.0.0. The old name is accepted as an
# argument, and installing removes a mazer-core link that points to this clone.
#

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLUGIN_NAME="mazer"
PLUGIN_SRC="$REPO_ROOT/mazer"
LEGACY_NAME="mazer-core"
LEGACY_SRC="$REPO_ROOT/plugins/mazer-core"
GEMINI_CONFIG_DIR="${GEMINI_CONFIG_DIR:-$HOME/.gemini}"
GLOBAL_PLUGINS_DIR="$GEMINI_CONFIG_DIR/config/plugins"

print_usage() {
    cat <<EOF
Usage: $0 [options]

Options:
  --global [mazer]                Install the plugin globally.
                                  Creates symlink in ~/.gemini/config/plugins/mazer.
  --workspace <dir> [mazer]       Install the plugin into a project workspace.
                                  Creates symlink in <dir>/.agents/plugins/mazer.
  --list                          Show the global install status.
  --uninstall-global [name]       Remove a global symlink (defaults to 'mazer').
  --help                          Show this help message.

The plugin was called mazer-core before 2.0.0: --global and --workspace remove
a mazer-core link that points to this clone and create the mazer one.

Examples:
  $0 --global
  $0 --workspace ~/Workspaces/my-app
  $0 --list
EOF
}

# Accepts an empty name, "mazer" or the legacy "mazer-core"; exits 1 otherwise.
check_plugin_name() {
    local name="${1:-$PLUGIN_NAME}"
    if [ "$name" != "$PLUGIN_NAME" ] && [ "$name" != "$LEGACY_NAME" ]; then
        echo "Error: unknown plugin '$name'. This repository has one plugin: '$PLUGIN_NAME'." >&2
        exit 1
    fi
}

# Removes <plugins-dir>/mazer-core when it is a symlink to this clone's old path;
# warns and keeps it when it points anywhere else.
remove_legacy_link() {
    local plugins_dir="$1"
    local legacy="$plugins_dir/$LEGACY_NAME"

    if [ -L "$legacy" ]; then
        if [ "$(readlink "$legacy")" = "$LEGACY_SRC" ]; then
            rm -f "$legacy"
            echo "Removed legacy link $legacy ($LEGACY_NAME was renamed to $PLUGIN_NAME)."
        else
            echo "Warning: $legacy points to $(readlink "$legacy"), not to this clone. Left in place; remove it if it is an old copy of this plugin." >&2
        fi
    elif [ -e "$legacy" ]; then
        echo "Warning: $legacy exists and is not a symlink. Left in place; remove it if it is an old copy of this plugin." >&2
    fi
}

# Links <plugins-dir>/mazer to the plugin folder, backing up a non-symlink in the way.
link_plugin() {
    local plugins_dir="$1"
    local dest="$plugins_dir/$PLUGIN_NAME"

    mkdir -p "$plugins_dir"
    remove_legacy_link "$plugins_dir"

    if [ -L "$dest" ]; then
        if [ "$(readlink "$dest")" = "$PLUGIN_SRC" ]; then
            echo "Plugin '$PLUGIN_NAME' is already installed at $dest"
            return 0
        fi
        echo "Updating symlink for '$PLUGIN_NAME' -> $PLUGIN_SRC"
        rm -f "$dest"
    elif [ -e "$dest" ]; then
        echo "Warning: '$dest' already exists and is not a symlink. Backing up to '$dest.bak'..."
        mv "$dest" "$dest.bak"
    fi

    ln -s "$PLUGIN_SRC" "$dest"
    echo "Successfully installed '$PLUGIN_NAME':"
    echo "  $dest -> $PLUGIN_SRC"
}

cmd_list() {
    local dest="$GLOBAL_PLUGINS_DIR/$PLUGIN_NAME"
    local status="Not installed"

    if [ -L "$dest" ]; then
        if [ "$(readlink "$dest")" = "$PLUGIN_SRC" ]; then
            status="Active (linked)"
        else
            status="Other link"
        fi
    elif [ -e "$dest" ]; then
        status="Direct dir"
    fi

    local desc
    desc="$(jq -r '.description // empty' "$PLUGIN_SRC/plugin.json" 2>/dev/null || echo "No description")"

    printf "%-25s %-15s %s\n" "Plugin" "Global Status" "Description"
    printf "%-25s %-15s %s\n" "------" "-------------" "-----------"
    printf "%-25s %-15s %s\n" "$PLUGIN_NAME" "$status" "$desc"

    if [ -L "$GLOBAL_PLUGINS_DIR/$LEGACY_NAME" ] || [ -e "$GLOBAL_PLUGINS_DIR/$LEGACY_NAME" ]; then
        echo
        echo "Note: $GLOBAL_PLUGINS_DIR/$LEGACY_NAME is still there. Run $0 --global to replace it."
    fi
}

cmd_uninstall_global() {
    local name="${1:-$PLUGIN_NAME}"
    local dest="$GLOBAL_PLUGINS_DIR/$name"

    if [ -L "$dest" ]; then
        rm -f "$dest"
        echo "Uninstalled global plugin '$name' (removed symlink $dest)."
    elif [ -e "$dest" ]; then
        echo "Error: '$dest' is a real directory/file, not a symlink. Not removing automatically." >&2
        exit 1
    else
        echo "Plugin '$name' is not globally installed at $dest."
    fi
}

cmd_install_workspace() {
    local target_ws="$1"

    if [ ! -d "$target_ws" ]; then
        echo "Error: Target workspace directory does not exist: $target_ws" >&2
        exit 1
    fi

    link_plugin "$target_ws/.agents/plugins"
}

[ -d "$PLUGIN_SRC" ] || { echo "Error: plugin folder not found: $PLUGIN_SRC" >&2; exit 1; }

ACTION="${1:---help}"
case "$ACTION" in
    --global)
        check_plugin_name "${2:-}"
        link_plugin "$GLOBAL_PLUGINS_DIR"
        ;;
    --workspace)
        if [ $# -lt 2 ]; then
            echo "Error: --workspace requires <dir>" >&2
            print_usage
            exit 1
        fi
        check_plugin_name "${3:-}"
        cmd_install_workspace "$2"
        ;;
    --list)
        cmd_list
        ;;
    --uninstall-global)
        cmd_uninstall_global "${2:-}"
        ;;
    --help|-h)
        print_usage
        ;;
    *)
        echo "Unknown option: $ACTION" >&2
        print_usage
        exit 1
        ;;
esac
