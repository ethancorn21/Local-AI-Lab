#!/usr/bin/env bash
export MAX_ITERS=12 AGENT_TMUX=main:ab-agent VIEWER=tui
echo "== arm A (PROGRESS.md) $(date '+%F %T')"; HANDOVER_MODE=progress ~/ab/bin/agent-loop ~/ab/A/hollowdeep
echo "== arm B (task-file hand-over) $(date '+%F %T')"; HANDOVER_MODE=task ~/ab/bin/agent-loop ~/ab/B/hollowdeep
echo "== A/B finished $(date '+%F %T')"; touch ~/ab/DONE
