#!/bin/bash
cd /opt/llm/sweep
while kill -0 "$1" 2>/dev/null; do
  for p in $(pgrep -f "scout.py run .*results/w4-27b-tp2b\.scout-(100-|32-32k-think)"); do
    out=$(tr '\0' ' ' < /proc/$p/cmdline | grep -o 'results/[^ ]*\.json')
    kill "$p" && echo "=== $(date -Is) skipped $out: rules 1 for the 27B, chain-next7 runs it under rules 2" >> results/phase-swarm.log
    sleep 2; rm -f "$out" "${out%.json}.log"
  done
  pgrep -f "longctx.py run .*w4-27b-tp2b" >/dev/null && { echo "=== $(date -Is) skip-tp2b: longhard started, done" >> results/phase-swarm.log; exit 0; }
  sleep 3
done
