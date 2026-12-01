#!/usr/bin/env bash
until grep -q "start $1:" /opt/llm/type1/logs/queue.log; do sleep 20; done
for pid in $(pgrep -f "run_queue[.]sh"); do kill "$pid"; done
echo "$(date -u +%T) runner stopped; $1 runs to the end, nothing after it" >> /opt/llm/type1/logs/queue.log
