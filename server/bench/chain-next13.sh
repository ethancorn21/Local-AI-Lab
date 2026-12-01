#!/bin/bash
cd /opt/llm/sweep
exec >> results/chain.log 2>&1
[ -n "$2" ] || { echo "chain-next13: needs chain-next7's pid and the pid of the bench-phase it runs"; exit 1; }
kill -STOP "$1"
while ps -o stat= -p "$2" | grep -qv Z; do sleep 30; done
echo "=== $(date -Is) chain-next13: main's fix at 40k conversations (chain-next7 paused)"
./bench-arms.sh stop
cp results/w4-27b-tp2m1r4080.engine.log results/w4-27b-tp2m1r4080-128k.engine.log
SINGLE=0 LEVELS=1,3,6,8,12,16 ./bench-phase.sh speed w4-27b-tp2m1r4080:vllm
echo "=== $(date -Is) chain-next13: DONE, chain-next7 goes on"
kill -CONT "$1"
