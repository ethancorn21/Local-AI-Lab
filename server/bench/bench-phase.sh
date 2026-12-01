#!/usr/bin/env bash
set -uo pipefail
cd "$(dirname "$0")"
URL=${BENCH_URL:-http://127.0.0.1:8093/v1}
exec >> "results/phase-$1.log" 2>&1

run_arm() {
  local arm=$1 engine=$2 nolong=${3:-} model=bench
  [ "$engine" = strata ] && model=x
  local grow=--pregrow
  echo "=== $(date -Is) $arm: start"
  ./bench-arms.sh start "$arm" 8093 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  [ "${SINGLE:-1}" = 0 ] || python3 bench-load.py single --url $URL --model $model --label "$arm" --reps 2 --max-tokens 1500
  python3 bench-load.py load --url $URL --model $model --label "$arm" --levels "${LEVELS:-1,3,6}" --cap "${CAP:-40000}" \
    --window 180 --warmup 45 $grow
  [ -n "$nolong" ] || python3 longctx.py run --set longctx-frontpage.json --url $URL --model $model --engine "$engine" --label "$arm"
  echo "=== $(date -Is) $arm: done"
}

swarm_load() {
  [ "${3:-}" = 64k ] || python3 bench-load.py load --url "$2" --model bench --label "$1" --think off --max-tokens 800 \
    --cap 32000 --shared 3000 --own 4000 --levels 1,4,16,32,48,64,96,128 --window 120 --warmup 30 --stop-below 10
  python3 bench-load.py load --url "$2" --model bench --label "$1" --think off --max-tokens 800 --cap 64000 --pregrow \
    --shared 3000 --own 4000 --levels 1,4,8,16,24,32,48,64 --window 120 --warmup 30 --stop-below 10
}

swarm_arm() {
  local arm=$1 mode=${2:-}
  echo "=== $(date -Is) $arm: start"
  ./bench-arms.sh start "$arm" 8082 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  local U=${SWARM_URL:-http://127.0.0.1:8082/v1}
  swarm_load "$arm" "$U" "$mode"
  [ -n "$mode" ] && { echo "=== $(date -Is) $arm: done"; return; }
  python3 longctx.py run --set longhard-frontpage.json --url $U --model bench --engine vllm --label "$arm" --only-depth 32000,56000
  echo "=== $(date -Is) $arm: done"
}

capped() {
  [ -f "$1" ] && python3 -c 'import json, sys
sys.exit(0 if any(r["finish"] == "length" and r.get("max_tokens", 24000) < 32768 for r in map(json.loads, open(sys.argv[1]))) else 1)' "$1"
}

realwork_arm() {
  local arm=$1 engine=$2 model=bench field=thinking_token_budget
  [ "$engine" = strata ] && { model=x; field=reasoning_budget_tokens; }
  echo "=== $(date -Is) $arm: realwork start"
  ./bench-arms.sh stop
  sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null
  ./bench-arms.sh start "$arm" 8093 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  local r0 w0 r1; r0=$(nvme_read); w0=$(swap_ins)
  echo "=== $(date -Is) $arm: started with $(mem_now)"
  LCB_DATA=lcb/heldout-real.jsonl LCB_TIMEOUT=20 python3 lcb-quick.py gen --url $URL --model $model --label "$arm-real" \
    --attempts 1 --parallel 1 --budget-field $field
  LCB_DATA=lcb/heldout-real.jsonl LCB_TIMEOUT=20 python3 lcb-quick.py grade --label "$arm-real"
  echo "=== $(date -Is) $arm: the drive read $(( ($(nvme_read) - r0) / 1000000000 )) GB during the answers;" \
    "$(( ($(swap_ins) - w0) * 4096 / 1000000 )) MB came back from swap; now $(mem_now)"
  r1=$(nvme_read)
  python3 bench-load.py single --url $URL --model $model --label "$arm-real" --reps 1 --max-tokens 800 --sizes 50000
  echo "=== $(date -Is) $arm: the drive read $(( ($(nvme_read) - r1) / 1000000000 )) GB during the short and 50k prompts"
  ./bench-arms.sh stop
  python3 expert-profile.py io "results/$arm.engine.log"
  echo "=== $(date -Is) $arm: realwork done"
}
nvme_read() { awk '$3 == "nvme0n1" { printf "%.0f\n", $6 * 512 }' /proc/diskstats; }
swap_ins() { awk '$1 == "pswpin" { print $2 }' /proc/vmstat; }
mem_now() { awk '/^MemAvailable:/ { a = $2 } /^SwapTotal:/ { t = $2 } /^SwapFree:/ { f = $2 }
  END { printf "%.1f GiB available, %.1f GiB in swap", a / 1048576, (t - f) / 1048576 }' /proc/meminfo; }

codeprofile_arm() {
  local arm=${1:-fn-q4kxl-2z-kds} pf=${2:-expert-profile-code.bin} U=http://127.0.0.1:8093/v1 t_end saved
  local img; img=$(sed -n 's/^STRATA=//p' bench-arms.sh)
  echo "=== $(date -Is) $arm: codeprofile start"
  rm -f results/codeprofile.ok
  ./bench-arms.sh stop
  sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null
  ./bench-arms.sh start "$arm" 8093 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  [ -f profile/code-corpus.json ] || python3 expert-profile.py corpus --out profile/code-corpus.json
  python3 expert-profile.py warm --url $U --corpus profile/code-corpus.json
  t_end=$(date +%s)
  sleep 330
  curl -s -m 600 $U/chat/completions -H 'Content-Type: application/json' \
    -d '{"model": "x", "messages": [{"role": "user", "content": "Say ok."}], "max_tokens": 8, "reasoning_effort": "none"}' >/dev/null
  sleep 90
  saved=$(sudo docker run --rm --entrypoint stat -v bench-strata-data:/data "$img" -c %Y "/data/$pf" 2>/dev/null)
  sudo docker run --rm --entrypoint sh -e PF="$pf" -v bench-strata-data:/data -v "$PWD:/work" "$img" -c \
    'cp "/data/$PF" "/work/results/$PF" && python3 /work/expert-profile.py compare /opt/strata/data/expert-profile.bin "/data/$PF" && python3 /work/expert-profile.py compare /opt/strata/data/expert-profile-sycl.bin "/data/$PF"'
  if [ -n "$saved" ] && [ "$saved" -gt "$t_end" ]; then
    touch results/codeprofile.ok; echo "=== $(date -Is) $arm: profile saved $(( saved - t_end )) s after the prompts"
  else
    echo "=== $(date -Is) $arm: FAILED: no profile saved after the prompts (saved=${saved:-none}, prompts ended $t_end)"
  fi
  echo "=== $(date -Is) $arm: codeprofile done"
}

redo_capped() {
  local label=$1 model=$2 field=$3; shift 3
  capped "results/$label.gen.jsonl" || return 0
  env "$@" python3 lcb-quick.py gen --redo-length --max-tokens 32768 --url $URL --model $model --label "$label" --budget-field $field
  env "$@" python3 lcb-quick.py grade --label "$label"
}

redo_arm() {
  local arm=$1 engine=$2 model=bench field=thinking_token_budget
  [ "$engine" = strata ] && { model=x; field=reasoning_budget_tokens; }
  capped "results/$arm.gen.jsonl" || capped "results/$arm-lcbhard.gen.jsonl" || return 0
  echo "=== $(date -Is) $arm: redo start"
  ./bench-arms.sh start "$arm" 8093 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  redo_capped "$arm" $model $field LCB_DATA=lcb/heldout.jsonl LCB_TIMEOUT=20
  redo_capped "$arm-lcbhard" $model $field LCB_DATA=lcb/test6.jsonl LCB_N_HARD=24 LCB_N_MED=0
  echo "=== $(date -Is) $arm: redo done"
}

quality_arm() {
  local arm=$1 engine=$2 model=bench field=thinking_token_budget
  [ "$engine" = strata ] && { model=x; field=reasoning_budget_tokens; }
  echo "=== $(date -Is) $arm: quality start"
  ./bench-arms.sh start "$arm" 8093 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  LCB_DATA=lcb/heldout.jsonl LCB_TIMEOUT=20 python3 lcb-quick.py gen --url $URL --model $model --label "$arm" \
    --attempts 3 --parallel 3 --budget-field $field
  LCB_DATA=lcb/heldout.jsonl LCB_TIMEOUT=20 python3 lcb-quick.py grade --label "$arm"
  redo_capped "$arm" $model $field LCB_DATA=lcb/heldout.jsonl LCB_TIMEOUT=20
  python3 longctx.py run --set longhard-frontpage.json --url $URL --model $model --engine "$engine" --label "$arm"
  echo "=== $(date -Is) $arm: quality done"
}

hard_arm() {
  local arm=$1 engine=$2 model=bench field=thinking_token_budget
  [ "$engine" = strata ] && { model=x; field=reasoning_budget_tokens; }
  echo "=== $(date -Is) $arm: hard start"
  ./bench-arms.sh start "$arm" 8093 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  LCB_DATA=lcb/test6.jsonl LCB_N_HARD=24 LCB_N_MED=0 python3 lcb-quick.py gen --url $URL --model $model --label "$arm-lcbhard" \
    --attempts "${HARD_ATTEMPTS:-1}" --parallel 3 --budget-field $field
  LCB_DATA=lcb/test6.jsonl LCB_N_HARD=24 LCB_N_MED=0 python3 lcb-quick.py grade --label "$arm-lcbhard"
  redo_capped "$arm-lcbhard" $model $field LCB_DATA=lcb/test6.jsonl LCB_N_HARD=24 LCB_N_MED=0
  echo "=== $(date -Is) $arm: hard done"
}

pool_fit() {
  local u p pool=0
  for u in ${1//,/ }; do
    p=$(curl -s --max-time 10 "${u%/v1}/metrics" | python3 -c 'import re, sys
print(sum(int(float(v)) for v in re.findall(r"^vllm:cache_config_info\{[^}]*kv_cache_size_tokens=\"([0-9.]+)\"", sys.stdin.read(), re.M)))')
    pool=$((pool + ${p:-0}))
  done
  if [ "$pool" -le 0 ]; then echo "pool_fit: no KV pool size from $1, running all $2 at once" >&2; echo "$2"; return; fi
  p=$(python3 -c "print(max(2, min($2, int(0.85 * $pool / 40000))))")
  echo "pool_fit: $pool tokens of KV pool, $p scouts at once" >&2; echo "$p"
}

scouts_arm() {
  local arm=$1 spec n cap roll think turns reps at i out; shift
  echo "=== $(date -Is) $arm: start"
  ./bench-arms.sh start "$arm" 8082 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  local U=${SWARM_URL:-http://127.0.0.1:8082/v1}
  for spec in "$@"; do
    IFS=: read -r n cap roll think turns reps at <<< "$spec"
    at=${at:-$n}; [ "$at" = auto ] && at=$(pool_fit "$U" "$n")
    [ -f "scout/assign/a$n.json" ] || python3 scout.py split --target scout/target --agents "$n" --out "scout/assign/a$n.json"
    for i in $(seq "${reps%-*}" "${reps#*-}"); do
      out="results/$arm.scout-$n-$((cap / 1000))k-v2"
      [ "$at" != "$n" ] && out="$out-at$at"
      [ "$roll" != 0 ] && out="$out-roll$roll"
      [ "$think" = on ] && out="$out-think"
      [ "$i" != 1 ] && out="$out-r$i"
      python3 scout.py run --url $U --target scout/target --assign "scout/assign/a$n.json" --agents "$at" --cap "$cap" \
        --rolling "$roll" --max-turns "$turns" --thinking "$think" --rules 2 --out "$out.json" > "$out.log" 2>&1
      python3 scout.py grade --run "$out.json" --manifest scout/manifest.json
    done
  done
  echo "=== $(date -Is) $arm: done"
}

few_arm() {
  scouts_arm "$1" "$2:$3:0:off:100:1-1" "$2:$3:0:on:100:1-1"
}

combo_arm() {
  local arm=$1 n A=http://127.0.0.1:8093/v1 B=http://127.0.0.1:8094/v1
  echo "=== $(date -Is) $arm: start"
  ./bench-arms.sh start "$arm" 8093 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  for n in 8 16; do
    python3 bench-load.py load --url $A --model bench --label "$arm-main" --levels 8 --cap 128000 --window 180 --warmup 45 \
      --pregrow &
    python3 bench-load.py load --url $B --model bench --label "$arm-swarm" --think off --max-tokens 800 --cap 64000 \
      --pregrow --shared 3000 --own 4000 --levels $n --window 600 --warmup 30 &
    wait
  done
  local at sp out; at=$(pool_fit $B 100); out="results/$arm.scout-100-64k-v2-at$at"
  python3 scout.py run --url $B --target scout/target --assign scout/assign/a100.json --agents "$at" --cap 64000 \
    --rolling 0 --max-turns 40 --rules 2 --out "$out.json" > "$out.log" 2>&1 &
  sp=$!
  while kill -0 $sp 2>/dev/null; do
    python3 bench-load.py load --url $A --model bench --label "$arm-main-scouts" --levels 8 --cap 128000 --window 600 \
      --warmup 45 --pregrow
  done
  wait $sp
  python3 scout.py grade --run "$out.json" --manifest scout/manifest.json
  echo "=== $(date -Is) $arm: done"
}

verify_all() {
  local arm=$1 f
  echo "=== $(date -Is) $arm: start"
  ./bench-arms.sh start "$arm" 8082 || { echo "=== $(date -Is) $arm: FAILED to start, skipped"; return; }
  for f in results/*.scout-*.json; do
    case $f in *.verified.json|*.grade.json) continue ;; esac
    python3 scout.py match --run "$f" --manifest scout/manifest.json --url http://127.0.0.1:8082/v1 \
      --cache results/match-cache.json --thinking on --parallel 16
    python3 scout.py grade --run "$f" --manifest scout/manifest.json --match results/match-cache.json
    [ -f "${f%.json}.verified.json" ] || python3 scout.py verify --run "$f" --url http://127.0.0.1:8082/v1 \
      --out "${f%.json}.verified.json" --cache results/verify-cache.json --thinking on --parallel 16 --label "$arm"
    python3 scout.py grade --run "${f%.json}.verified.json" --manifest scout/manifest.json --match results/match-cache.json
  done
  echo "=== $(date -Is) $arm: done"
}

case ${1:-} in
  few) shift; few_arm "$@"
     set -- few ;;
  scouts) shift; scouts_arm "$@"
     set -- scouts ;;
  combo) shift; combo_arm "$1"
     set -- combo ;;
  verify) shift; verify_all "$1"
     set -- verify ;;
  arms) shift; for spec in "$@"; do run_arm "${spec%%:*}" "${spec##*:}"; done
     set -- arms ;;
  swarm) shift; for arm in "$@"; do swarm_arm "$arm"; done
     set -- swarm ;;
  swarmload) shift; for arm in "$@"; do swarm_arm "$arm" loadonly; done
     set -- swarmload ;;
  load64) shift; for arm in "$@"; do swarm_arm "$arm" 64k; done
     set -- load64 ;;
  speed) shift; for spec in "$@"; do run_arm "${spec%%:*}" "${spec##*:}" nolong; done
     set -- speed ;;
  redo) shift; for spec in "$@"; do redo_arm "${spec%%:*}" "${spec##*:}"; done
     set -- redo ;;
  hard) shift; for spec in "$@"; do hard_arm "${spec%%:*}" "${spec##*:}"; done
     set -- hard ;;
  realwork) shift; for spec in "$@"; do realwork_arm "${spec%%:*}" "${spec##*:}"; done
     set -- realwork ;;
  codeprofile) codeprofile_arm "${2:-}" "${3:-}" ;;
  3) shift; for spec in "$@"; do quality_arm "${spec%%:*}" "${spec##*:}"; done
     set -- 3 ;;
  4) swarm_arm a3b-awq
     swarm_arm q9b-bf16
     swarm_arm q4b-bf16-dp
     swarm_arm a3b-fp8 ;;
  1) run_arm fp8-27b vllm
     run_arm fn-iq2xs-2 strata
     run_arm fn-iq3s-2 strata
     run_arm fn-q4kxl-2 strata ;;
  2) sudo systemctl stop matcher-5060ti matcher-roma-5060ti
     run_arm fn-q4kxl-3 strata
     run_arm fn-iq3s-3 strata
     ./bench-arms.sh stop
     sudo systemctl start matcher-5060ti matcher-roma-5060ti ;;
  *) sed -n 2,33p "$0"; exit 1 ;;
esac
./bench-arms.sh stop
echo "=== $(date -Is) phase $1 finished"
