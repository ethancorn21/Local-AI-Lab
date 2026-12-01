#!/bin/bash
cd /opt/llm/sweep
exec >> results/chain.log 2>&1
[ -n "$1" ] || { echo "chain-next10: no pid to wait on"; exit 1; }
while kill -0 "$1" 2>/dev/null; do sleep 30; done
sudo systemctl stop matcher-5060ti matcher-roma-5060ti
fastest_q4() {
  python3 - <<'EOF'
import glob, json, statistics
best = (0, "fn-q4kxl-2hr")
for f in glob.glob("results/fn-q4kxl-*-real.gen.jsonl"):
    t = [json.loads(l).get("decode_tps") or 0 for l in open(f)]
    if len(t) == 4 and statistics.median(t) > best[0]:
        best = (statistics.median(t), f.split("/")[1].removesuffix("-real.gen.jsonl"))
print(best[1])
EOF
}
best=$(fastest_q4)
echo "=== $(date -Is) chain-next10: is Q4 worth it: the hard problems 3 tries each, Q4 on $best and IQ3_S"
HARD_ATTEMPTS=3 ./bench-phase.sh hard "$best:strata" fn-iq3s-2:strata
python3 lcb-quick.py compare "$best-lcbhard" fn-iq3s-2-lcbhard
python3 lcb-quick.py compare fn-q4kxl-3 fn-iq3s-2
echo "=== $(date -Is) chain-next10: Q4 with the room taken from VRAM: 131k, 64k, no duplicate experts, smaller prompt loans"
./bench-phase.sh realwork fn-q4kxl-2z-kd:strata fn-q4kxl-2z-qd:strata fn-q4kxl-2z-kdp:strata
base=$(python3 - <<'EOF'
import json, statistics
def dec(a):
    try:
        t = [json.loads(l).get("decode_tps") or 0 for l in open(f"results/fn-q4kxl-2z-{a}-real.gen.jsonl")]
    except OSError:
        return 0
    return statistics.median(t) if len(t) == 4 else 0
def ttft(a):
    try:
        for l in open(f"results/fn-q4kxl-2z-{a}-real.load.jsonl"):
            r = json.loads(l)
            if r.get("test") == "50k_cold" and "error" not in r and r.get("ttft_s"):
                return r["ttft_s"]
    except OSError:
        pass
    return 1e9
ctx = "q" if dec("qd") > 1.05 * dec("kd") else "k"
print(ctx + "d" + ("p" if ttft("kdp") < ttft("kd") else ""))
EOF
)
echo "=== $(date -Is) chain-next10: a coding order on fn-q4kxl-2z-$base"
./bench-phase.sh codeprofile "fn-q4kxl-2z-${base}s"
if [ -f results/codeprofile.ok ]; then
  ./bench-phase.sh realwork "fn-q4kxl-2z-${base}c:strata"
else
  echo "=== $(date -Is) chain-next10: no coding order saved, its run skipped"
fi
sudo systemctl start matcher-5060ti matcher-roma-5060ti
echo "=== $(date -Is) chain-next10: DONE"
