#!/usr/bin/env bash
# Source with PROJECT_DIR set. Resolve the repository's shared prefix identically
# from master and from a worktree under .worktrees/; never escape master via ../...
if [ -d "$PROJECT_DIR/.git" ]; then
    PROJECT_ROOT="$PROJECT_DIR"
elif [ -f "$PROJECT_DIR/.git" ] && [ "$(basename "$(dirname "$PROJECT_DIR")")" = .worktrees ]; then
    PROJECT_ROOT="$(cd "$PROJECT_DIR/../.." && pwd)"
else
    PROJECT_ROOT="$PROJECT_DIR" # isolated fixture or non-worktree checkout
fi
SHARED_TOOLCHAIN="$PROJECT_ROOT/.toolchain"
TOOLCHAIN="${TOOLCHAIN:-$SHARED_TOOLCHAIN}"
TOOLCHAIN="${TOOLCHAIN%/bin}"
if [ ! -x "$TOOLCHAIN/bin/python" ] && [ -x "$PROJECT_DIR/.toolchain/bin/python" ]; then
    TOOLCHAIN="$PROJECT_DIR/.toolchain"
fi
case "$TOOLCHAIN" in
    "$SHARED_TOOLCHAIN"|"$PROJECT_DIR/.toolchain") ;;
    *) echo 'FAIL: TOOLCHAIN must be the shared or local project prefix' >&2; return 2 ;;
esac
export TOOLCHAIN
# The scripts import each other by plain name from every step folder.
PYTHONPATH=""
for folder in core write voice images video release; do
    PYTHONPATH="$PYTHONPATH${PYTHONPATH:+:}$PROJECT_DIR/scripts/$folder"
done
export PYTHONPATH
