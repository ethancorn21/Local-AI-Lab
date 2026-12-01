#!/bin/bash
cd /opt/llm/sweep
exec >> results/chain.log 2>&1
[ -n "$1" ] || { echo "chain-next6: no pid to wait on"; exit 1; }
while kill -0 "$1" 2>/dev/null; do sleep 30; done
echo "=== $(date -Is) chain-next6: a3b-awq's swarm again (stopped by the collision above), and q9b-bf16's"
./bench-phase.sh swarm a3b-awq q9b-bf16
echo "=== $(date -Is) chain-next6: 8 scouts of the 4-bit 27B at 96k, against the swarms of small ones"
./bench-phase.sh few w4-27b-tp2 8 96000
echo "=== $(date -Is) chain-next6: the 4-bit 27B without MTP, and with one draft"
LEVELS=1,3,6,8,12,16 ./bench-phase.sh speed w4-27b-tp2n:vllm w4-27b-tp2m1:vllm
echo "=== $(date -Is) chain-next6: IQ3_S with 4 batch slots"
sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null
LEVELS=1,3,6,8 ./bench-phase.sh speed fn-iq3s-2-b4:strata
echo "=== $(date -Is) chain-next6: DONE"
