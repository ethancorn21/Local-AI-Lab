#!/usr/bin/env bash
set -u
until [ -f ~/ab/DONE ]; do sleep 60; done
echo "== queue start $(date '+%F %T')"
bash ~/ab/setup-arms.sh O:A A2:A B2:B
export MAX_ITERS=12
echo "== arm O (Oh My Pi, PROGRESS.md) $(date '+%F %T')";  AGENT_CMD=omp HANDOVER_MODE=progress ~/ab/bin/agent-loop ~/ab/O/hollowdeep
echo "== arm A2 (Pi, PROGRESS.md) $(date '+%F %T')";       AGENT_TMUX=main:ab-agent VIEWER=tui HANDOVER_MODE=progress ~/ab/bin/agent-loop ~/ab/A2/hollowdeep
echo "== arm B2 (Pi, task-file notes) $(date '+%F %T')";   AGENT_TMUX=main:ab-agent VIEWER=tui HANDOVER_MODE=task ~/ab/bin/agent-loop ~/ab/B2/hollowdeep
echo "== queue finished $(date '+%F %T')"; touch ~/ab/QUEUE_DONE
rm -f ~/projects/hollowdeep/.agent/PAUSE
tmux send-keys -t main:loop C-u "agent-loop ." Enter
echo "== live loop resumed $(date '+%F %T')"
