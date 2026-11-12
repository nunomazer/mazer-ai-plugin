#!/usr/bin/env bash
#
# install-antigravity.sh — Manage Antigravity (AGY / Gemini CLI) plugin installations
#
# Usage:
#   ./tools/install-antigravity.sh --global [plugin]
#   ./tools/install-antigravity.sh --workspace <path> <plugin>
#   ./tools/install-antigravity.sh --list
#   ./tools/install-antigravity.sh --uninstall-global [plugin]
#   ./tools/install-antigravity.sh --help
#

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLUGINS_DIR="$REPO_ROOT/plugins"
GEMINI_CONFIG_DIR="${GEMINI_CONFIG_DIR:-$HOME/.gemini}"
GLOBAL_PLUGINS_DIR="$GEMINI_CONFIG_DIR/config/plugins"

print_usage() {
    cat <<EOF
Usage: $0 [options]

Options:
  --global [plugin]               Install a plugin globally (defaults to 'mazer-core').
                                  Creates symlink in ~/.gemini/config/plugins/<plugin>.
  --workspace <dir> <plugin>      Install a plugin locally into a project workspace.
                                  Creates symlink in <dir>/.agents/plugins/<plugin>.
  --list                          List all available plugins and global install status.
  --uninstall-global [plugin]     Remove global symlink for a plugin (defaults to 'mazer-core').
  --help                          Show this help message.

Examples:
  $0 --global
  $0 --workspace ~/Workspaces/my-app mazer-core
  $0 --list
EOF
}

cmd_list() {
    echo "Available sub-plugins in $PLUGINS_DIR:"
    echo "---------------------------------------------------------"
    printf "%-25s %-15s %s\n" "Plugin" "Global Status" "Description"
    printf "%-25s %-15s %s\n" "------" "-------------" "-----------"

    for p in "$PLUGINS_DIR"/*; do
        if [ -d "$p" ]; then
            name="$(basename "$p")"
            status="Not installed"
            if [ -L "$GLOBAL_PLUGINS_DIR/$name" ]; then
                target="$(readlink "$GLOBAL_PLUGINS_DIR/$name")"
                if [ "$target" = "$p" ]; then
                    status="Active (linked)"
                else
                    status="Other link"
                fi
            elif [ -e "$GLOBAL_PLUGINS_DIR/$name" ]; then
                status="Direct dir"
            fi

            desc="No description"
            if [ -f "$p/plugin.json" ]; then
                desc="$(jq -r '.description // empty' "$p/plugin.json" 2>/dev/null || echo "No description")"
            fi
            printf "%-25s %-15s %s\n" "$name" "$status" "$desc"
        fi
    done
}

cmd_install_global() {
    local plugin="${1:-mazer-core}"
    local src="$PLUGINS_DIR/$plugin"

    if [ ! -d "$src" ]; then
        echo "Error: Plugin '$plugin' not found in $PLUGINS_DIR" >&2
        exit 1
    fi

    if [ ! -f "$src/plugin.json" ]; then
        echo "Error: Directory '$plugin' does not have an Antigravity plugin.json" >&2
        exit 1
    fi

    mkdir -p "$GLOBAL_PLUGINS_DIR"
    local dest="$GLOBAL_PLUGINS_DIR/$plugin"

    if [ -L "$dest" ]; then
        local cur_target
        cur_target="$(readlink "$dest")"
        if [ "$cur_target" = "$src" ]; then
            echo "Plugin '$plugin' is already installed globally at $dest"
            return 0
        else
            echo "Updating symlink for '$plugin' -> $src"
            rm -f "$dest"
        fi
    elif [ -e "$dest" ]; then
        echo "Warning: '$dest' already exists and is not a symlink. Backing up to '$dest.bak'..."
        mv "$dest" "$dest.bak"
    fi

    ln -s "$src" "$dest"
    echo "Successfully installed '$plugin' globally:"
    echo "  $dest -> $src"
}

cmd_uninstall_global() {
    local plugin="${1:-mazer-core}"
    local dest="$GLOBAL_PLUGINS_DIR/$plugin"

    if [ -L "$dest" ]; then
        rm -f "$dest"
        echo "Uninstalled global plugin '$plugin' (removed symlink $dest)."
    elif [ -e "$dest" ]; then
        echo "Error: '$dest' is a real directory/file, not a symlink. Not removing automatically." >&2
        exit 1
    else
        echo "Plugin '$plugin' is not globally installed at $dest."
    fi
}

cmd_install_workspace() {
    local target_ws="$1"
    local plugin="$2"

    if [ ! -d "$target_ws" ]; then
        echo "Error: Target workspace directory does not exist: $target_ws" >&2
        exit 1
    fi

    local src="$PLUGINS_DIR/$plugin"
    if [ ! -d "$src" ]; then
        echo "Error: Plugin '$plugin' not found in $PLUGINS_DIR" >&2
        exit 1
    fi

    local ws_plugins_dir="$target_ws/.agents/plugins"
    mkdir -p "$ws_plugins_dir"

    local dest="$ws_plugins_dir/$plugin"
    if [ -L "$dest" ]; then
        rm -f "$dest"
    elif [ -e "$dest" ]; then
        echo "Warning: '$dest' already exists and is not a symlink. Backing up to '$dest.bak'..."
        mv "$dest" "$dest.bak"
    fi

    ln -s "$src" "$dest"
    echo "Successfully installed '$plugin' in workspace '$target_ws':"
    echo "  $dest -> $src"
}

# CLI routing
ACTION="${1:---help}"
case "$ACTION" in
    --global)
        cmd_install_global "${2:-mazer-core}"
        ;;
    --workspace)
        if [ $# -lt 3 ]; then
            echo "Error: --workspace requires <dir> and <plugin>" >&2
            print_usage
            exit 1
        fi
        cmd_install_workspace "$2" "$3"
        ;;
    --list)
        cmd_list
        ;;
    --uninstall-global)
        cmd_uninstall_global "${2:-mazer-core}"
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
