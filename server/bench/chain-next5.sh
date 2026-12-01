#!/bin/bash
cd /opt/llm/sweep
exec >> results/chain.log 2>&1
while kill -0 "$1" 2>/dev/null; do sleep 30; done
keep_v1() {
  python3 - "results/$1.load.jsonl" "${2:-}" <<'EOF'
import json, os, sys
f, every = sys.argv[1], sys.argv[2] == "all"
if os.path.exists(f):
    rows = [json.loads(l) for l in open(f)]
    old = [r for r in rows if every or r["test"] == "load"]
    open(f.replace(".load.jsonl", ".load-v1.jsonl"), "a").writelines(json.dumps(r) + "\n" for r in old)
    open(f, "w").writelines(json.dumps(r) + "\n" for r in rows if r not in old)
EOF
}
cold() { sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null; }
echo "=== $(date -Is) chain-next5: IQ3_S with the 5060 Ti as a helper, cards in the right order"
sudo systemctl stop matcher-5060ti matcher-roma-5060ti
cold
./bench-phase.sh speed fn-iq3s-2h:strata
echo "=== $(date -Is) chain-next5: Strata's agents again, with requests cut at the window's end"
for a in fn-iq3s-2 fn-q4kxl-2; do keep_v1 $a all; cold; ./bench-phase.sh speed $a:strata; done
keep_v1 fn-q4kxl-2h
SINGLE=0 ./bench-phase.sh speed fn-q4kxl-2h:strata
echo "=== $(date -Is) chain-next5: the 8-bit 27B's agents again, steady state"
for a in fp8-27b fp8-27b-mtp; do keep_v1 $a; done
SINGLE=0 LEVELS=1,3,6,8,12,16 ./bench-phase.sh speed fp8-27b:vllm fp8-27b-mtp:vllm
echo "=== $(date -Is) chain-next5: the 8-bit 27B as a pipeline, two cards at 131k and three"
LEVELS=1,3,6,8,12,16 ./bench-phase.sh speed fp8-27b-pp:vllm
keep_v1 fp8-27b-pp3
SINGLE=0 LEVELS=1,3,6,8,12,16 ./bench-phase.sh speed fp8-27b-pp3:vllm
sudo systemctl start matcher-5060ti matcher-roma-5060ti
echo "=== $(date -Is) chain-next5: DONE"
