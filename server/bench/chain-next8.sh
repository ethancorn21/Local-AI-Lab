#!/bin/bash
cd /opt/llm/sweep
exec >> results/chain.log 2>&1
[ -n "$1" ] || { echo "chain-next8: no pid to wait on"; exit 1; }
while kill -0 "$1" 2>/dev/null; do sleep 30; done
sudo systemctl stop matcher-5060ti matcher-roma-5060ti
echo "=== $(date -Is) chain-next8: Flash-Next off the NVMe drive, real answers per placement"
./bench-phase.sh realwork fn-q4kxl-2h:strata fn-q4kxl-2hr:strata fn-q4kxl-2hrp:strata fn-q4kxl-2hrpk:strata fn-iq3s-2h:strata
echo "=== $(date -Is) chain-next8: a coding order for the tiers"
./bench-phase.sh codeprofile fn-q4kxl-2hrpks
if [ -f results/codeprofile.ok ]; then
  ./bench-phase.sh realwork fn-q4kxl-2hrpkc:strata fn-q4kxl-2hrpkcd:strata
else
  echo "=== $(date -Is) chain-next8: no coding order saved, its runs skipped"
fi
echo "=== $(date -Is) chain-next8: the 4-bit Flash-Next on the hard problems, on its fastest placement"
best=$(python3 - <<'EOF'
import glob, json, statistics
best = (0, "fn-q4kxl-2h")
for f in glob.glob("results/fn-q4kxl-*-real.gen.jsonl"):
    t = [json.loads(l).get("decode_tps") or 0 for l in open(f)]
    if len(t) == 4 and statistics.median(t) > best[0]:
        best = (statistics.median(t), f.split("/")[1].removesuffix("-real.gen.jsonl"))
print(best[1])
EOF
)
echo "=== $(date -Is) chain-next8: fastest Q4 placement on real answers: $best"
./bench-phase.sh hard "$best:strata"
sudo systemctl start matcher-5060ti matcher-roma-5060ti
echo "=== $(date -Is) chain-next8: DONE"
