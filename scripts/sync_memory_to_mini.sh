#!/bin/bash
# Push Claude Code memory from MacBook to Mac Mini.
# Run after every spec is written or memory is updated.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

set -a
source "$REPO_ROOT/.env"
set +a

MACMINI_USER="${MACMINI_USER:-rmac}"
MACMINI_HOST="${MACMINI_HOST:-rmac2}"

MACBOOK_MEMORY="$HOME/.claude/projects/-Users-$(whoami)-Documents-business-ai-agentos-core-agent-os/memory/"
MINI_MEMORY="$MACMINI_USER@$MACMINI_HOST:/Users/$MACMINI_USER/.claude/projects/-Users-$MACMINI_USER-agentos-core-agent-os/memory/"

echo "[sync_memory] $(date '+%Y-%m-%d %H:%M:%S') Pushing memory to Mac Mini..."
rsync -av "$MACBOOK_MEMORY" "$MINI_MEMORY"
echo "[sync_memory] $(date '+%Y-%m-%d %H:%M:%S') Done."
