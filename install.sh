#!/usr/bin/env bash
# Install the skills + checks for agents that do not use the Claude Code plugin system
# (or for Claude Code without the plugin). Never needs root; never touches files outside the
# chosen skills dir and the install dir. Re-running updates in place.
#
#   ./install.sh                      skills -> ~/.claude/skills        (Claude Code, user level)
#   ./install.sh --agents             skills -> ./.agents/skills        (cross-agent skills dir, project)
#   ./install.sh --project DIR        skills -> DIR/.claude/skills      (Claude Code, project level)
#   ./install.sh --agents --project DIR  skills -> DIR/.agents/skills
#   ./install.sh --dest DIR           skills -> DIR                     (any other agent)
#   --lib-dir DIR    where lib/ + mcp/ go (default: ${XDG_DATA_HOME:-~/.local/share}/<slug>)
#   --dry-run        print what would happen
#   --uninstall      remove the installed skills and lib dir
#
# Afterwards prints the MCP / rules snippets for Cursor and Codex.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null || { echo "error: python3 not found (need Python 3.10+)" >&2; exit 3; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || { echo "error: Python 3.10+ required ($("$PY" -V 2>&1))" >&2; exit 3; }

pj() { "$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$SRC/product.json" "$1"; }
SLUG="$(pj slug)"
NAME="$(pj product_name)"

MODE=claude; PROJECT=""; DEST=""; LIBDIR=""; DRY=0; UNINSTALL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --agents) MODE=agents ;;
    --claude) MODE=claude ;;
    --project) PROJECT="${2:?--project needs a directory}"; shift ;;
    --dest) DEST="${2:?--dest needs a directory}"; shift ;;
    --lib-dir) LIBDIR="${2:?--lib-dir needs a directory}"; shift ;;
    --dry-run) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "error: unknown option $1 (see --help)" >&2; exit 3 ;;
  esac
  shift
done

if [ -z "$DEST" ]; then
  if [ "$MODE" = agents ]; then
    DEST="${PROJECT:-$PWD}/.agents/skills"
  elif [ -n "$PROJECT" ]; then
    DEST="$PROJECT/.claude/skills"
  else
    DEST="$HOME/.claude/skills"
  fi
fi
LIBDIR="${LIBDIR:-${XDG_DATA_HOME:-$HOME/.local/share}/$SLUG}"
case "$LIBDIR" in /*) ;; *) LIBDIR="$PWD/$LIBDIR" ;; esac
case "$DEST" in /*) ;; *) DEST="$PWD/$DEST" ;; esac

run() { if [ "$DRY" = 1 ]; then echo "+ $*"; else "$@"; fi; }

SKILLS=()
for d in "$SRC"/skills/*/; do [ -f "$d/SKILL.md" ] && SKILLS+=("$(basename "$d")"); done

# The lib dir is ours only if we created it: a marker file, or (installs before the marker existed)
# our product.json next to lib/rpf.py. Never delete or overwrite anything in a directory we do not own
# (e.g. --lib-dir ~ would otherwise replace ~/lib on install and remove all of ~ on --uninstall).
MARK=".installed-by-$SLUG"
owned_libdir() {
  [ -f "$LIBDIR/$MARK" ] && return 0
  [ -f "$LIBDIR/lib/rpf.py" ] && [ -f "$LIBDIR/product.json" ] \
    && grep -q "\"slug\": *\"$SLUG\"" "$LIBDIR/product.json" 2>/dev/null
}

if [ "$UNINSTALL" = 1 ]; then
  for s in "${SKILLS[@]}"; do
    if [ -f "$DEST/$s/$MARK" ]; then run rm -rf "${DEST:?}/$s"; fi
  done
  if [ -d "$LIBDIR" ] && owned_libdir; then
    # remove only what we installed; the directory itself only if that leaves it empty
    run rm -rf "${LIBDIR:?}/lib" "${LIBDIR:?}/mcp" "${LIBDIR:?}/product.json" "${LIBDIR:?}/$MARK"
    run rmdir "$LIBDIR" 2>/dev/null || true
    echo "removed $NAME skills from $DEST and its checks from $LIBDIR"
  else
    echo "removed $NAME skills from $DEST; left $LIBDIR alone (not created by this installer)"
  fi
  exit 0
fi

if [ -d "$LIBDIR" ] && [ -n "$(ls -A "$LIBDIR" 2>/dev/null)" ] && ! owned_libdir; then
  echo "error: --lib-dir $LIBDIR already has other files and was not created by this installer;" >&2
  echo "       pick a dedicated directory, e.g. --lib-dir \"$LIBDIR/$SLUG\"" >&2
  exit 3
fi

echo "$NAME: installing checks into $LIBDIR and ${#SKILLS[@]} skills into $DEST"
run mkdir -p "$LIBDIR" "$DEST"
run rm -rf "${LIBDIR:?}/lib" "${LIBDIR:?}/mcp"
run cp -R "$SRC/lib" "$SRC/mcp" "$LIBDIR/"
run cp "$SRC/product.json" "$LIBDIR/"
[ "$DRY" = 1 ] || touch "$LIBDIR/$MARK"
for s in "${SKILLS[@]}"; do
  if [ -e "$DEST/$s" ] && [ ! -f "$DEST/$s/$MARK" ]; then
    echo "skip $s: $DEST/$s exists and was not installed by this script" >&2; continue
  fi
  run rm -rf "${DEST:?}/$s"
  run cp -R "$SRC/skills/$s" "$DEST/$s"
  if [ "$DRY" = 0 ]; then
    touch "$DEST/$s/$MARK"
    # skills call python3 "${CLAUDE_PLUGIN_ROOT}/lib/rpf.py": point them at the install dir
    find "$DEST/$s" -type f \( -name '*.md' -o -name '*.mdc' \) -print0 | while IFS= read -r -d '' f; do
      "$PY" - "$f" "$LIBDIR" "$SLUG" <<'PYEOF'
import sys
path, lib, slug = sys.argv[1:4]
t = open(path, encoding="utf-8").read()
n = t.replace("${CLAUDE_PLUGIN_ROOT}", lib).replace(f"<path-to-{slug}>", lib)
if n != t:
    open(path, "w", encoding="utf-8").write(n)
PYEOF
    done
  fi
done
[ "$DRY" = 1 ] || find "$LIBDIR/lib" "$LIBDIR/mcp" -name __pycache__ -prune -exec rm -rf {} +
[ "$DRY" = 1 ] || "$PY" "$LIBDIR/lib/rpf.py" list

cat <<EOF

Done. Checks: $PY "$LIBDIR/lib/rpf.py" <check> ...   (list: $PY "$LIBDIR/lib/rpf.py" list)

Claude Code: the plugin is the preferred install (skills + MCP server, updates):
  /plugin marketplace add <this directory or its git repo>   then   /plugin install <name>@<marketplace>
  Skills copied to ~/.claude/skills or <project>/.claude/skills also load without the plugin.

Cursor:
  rules: cp "$DEST/ros2-agent-rules/references/ros2.mdc" <repo>/.cursor/rules/ros2.mdc
  MCP:   add to <repo>/.cursor/mcp.json (or ~/.cursor/mcp.json):
    { "mcpServers": { "$SLUG": { "command": "$PY", "args": ["$LIBDIR/mcp/server.py", "--root", "<repo>"] } } }

Codex CLI (or any AGENTS.md reader):
  rules: merge "$DEST/ros2-agent-rules/references/AGENTS.md" into <repo>/AGENTS.md
  MCP:   add to ~/.codex/config.toml:
    [mcp_servers.$SLUG]
    command = "$PY"
    args = ["$LIBDIR/mcp/server.py", "--root", "<repo>"]
  Skills: if your Codex version reads skills from a skills directory, rerun with --dest <that dir>.

MCP server roots: path arguments must be inside --root (default: the server's working directory).
EOF
