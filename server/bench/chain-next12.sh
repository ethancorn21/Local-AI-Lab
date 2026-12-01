#!/bin/bash
cd /opt/llm/sweep
exec >> results/chain.log 2>&1
[ -n "$2" ] || { echo "chain-next12: needs chain-next7's pid and the pid of the bench-phase it runs"; exit 1; }
kill -STOP "$1"
while ps -o stat= -p "$2" | grep -qv Z; do sleep 30; done
echo "=== $(date -Is) chain-next12: main at 128k, MTP with sparse prefix-cache checkpoints (chain-next7 paused)"
./bench-arms.sh stop
cp results/w4-27b-tp2m1.engine.log results/w4-27b-tp2m1-128k-1.engine.log
run() { CAP=128000 SINGLE=0 LEVELS=1,2,4,6,8,12 ./bench-phase.sh speed "$1:vllm"; }
run w4-27b-tp2m1r4080
run w4-27b-tp2m1
run w4-27b-tp2r4160
echo "=== $(date -Is) chain-next12: DONE, chain-next7 goes on"
kill -CONT "$1"
