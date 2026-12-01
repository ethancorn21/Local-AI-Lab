#!/bin/bash
cd /opt/llm/sweep
exec >> results/chain.log 2>&1
[ -n "$1" ] || { echo "chain-next7: no pid to wait on"; exit 1; }
while kill -0 "$1" 2>/dev/null; do sleep 30; done
GRID="100:64000:2:off:80:1-3 32:64000:2:off:80:1-3 100:64000:0:off:40:1-1 32:64000:2:on:80:1-1"
echo "=== $(date -Is) chain-next7: main at 128k conversations"
CAP=128000 SINGLE=0 LEVELS=1,2,4,6,8,12 ./bench-phase.sh speed w4-27b-tp2:vllm w4-27b-tp2n:vllm w4-27b-tp2m1:vllm
CAP=128000 SINGLE=0 LEVELS=1,2,4,6,8 ./bench-phase.sh speed fp8-27b-mtp:vllm
CAP=128000 SINGLE=0 LEVELS=1,2,4,6,8 BENCH_URL=http://127.0.0.1:8093/v1,http://127.0.0.1:8094/v1 \
  ./bench-phase.sh speed w4-27b-x2:vllm
echo "=== $(date -Is) chain-next7: the small swarms on the grid at 64k"
for a in q4b-bf16-dp a3b-fp8 a3b-awq q9b-bf16; do
  case $a in q4b-bf16-dp|a3b-fp8) ./bench-phase.sh load64 $a ;; esac
  ./bench-phase.sh scouts $a $GRID
done
echo "=== $(date -Is) chain-next7: the 4-bit 27B as a swarm at 64k, 32 and 16 scouts, and 32 thinking"
./bench-phase.sh load64 w4-27b-tp2b
SWARM_URL=http://127.0.0.1:8082/v1,http://127.0.0.1:8083/v1 ./bench-phase.sh load64 w4-27b-x2b
./bench-phase.sh scouts w4-27b-tp2b 32:64000:2:off:80:1-3 16:64000:2:off:80:1-3 32:64000:2:on:80:1-1
echo "=== $(date -Is) chain-next7: 8 scouts of the 27B again, and with rolling context"
./bench-phase.sh scouts w4-27b-tp2 8:96000:0:off:100:2-3 8:64000:2:off:100:1-3 8:64000:2:on:100:1-1
echo "=== $(date -Is) chain-next7: the 5060 Ti's own swarm, the 4B and the 9B in 8 bits"
sudo systemctl stop matcher-5060ti matcher-roma-5060ti
./bench-phase.sh load64 q4b-5060
./bench-phase.sh scouts q4b-5060 16:64000:2:off:80:1-1
./bench-phase.sh swarmload q9b-5060
./bench-phase.sh scouts q9b-5060 16:64000:2:off:80:1-1
echo "=== $(date -Is) chain-next7: main and swarm at once"
./bench-phase.sh combo combo-tp2-q4b
sudo systemctl start matcher-5060ti matcher-roma-5060ti
echo "=== $(date -Is) chain-next7: the 27B checks every swarm's reports"
./bench-phase.sh verify w4-27b-tp2
echo "=== $(date -Is) chain-next7: DONE"
