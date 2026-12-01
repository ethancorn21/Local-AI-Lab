#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
M=/opt/llm/engines/models/bench
G3090=GPU-0f9757bb-934e-8f17-6839-ccc72e99f1cb
G3090TI=GPU-56122485-2e24-e358-a731-574234bbc100
G5060=GPU-ccdfa1bc-3062-ad1c-36ad-77e6bcdb7f3a
HQ=ghcr.io/syv-ai/hyperqwen:latest
STRATA=strata:477ac13-built
WRAP='{"reasoning_end_str":"\n\nI have thought about this long enough; time to give my answer.\n</think>\n\n"}'
WRAP_HQ='{"reasoning_end_str":"\n\nI\u0020have\u0020thought\u0020about\u0020this\u0020long\u0020enough;\u0020time\u0020to\u0020give\u0020my\u0020answer.\n</think>\n\n"}'

ARMS="fp8-27b  fp8-27b-mtp  fp8-27b-pp  fp8-27b-pp-mtp  fp8-27b-pp3  fp8-27b-pp3-mtp  w4-27b-tp2  w4-27b-tp2n  w4-27b-tp2m1  w4-27b-tp2r<n>  w4-27b-tp2m1r<n>  w4-27b-x2  w4-27b-tp2b  w4-27b-x2b  fn-iq3s-2-p2  fn-iq3s-2-bm  fn-iq3s-2-b4  fn-iq3s-2s  fn-iq3s-2t  fn-iq3s-2h  fn-q4kxl-2t  fn-q4kxl-2h  fn-q4kxl-2hr  fn-q4kxl-2hrp  fn-q4kxl-2hrpk  fn-q4kxl-2hrpks  fn-q4kxl-2hrpkc  fn-q4kxl-2hrpkcd  fn-q4kxl-2z-<kqdpsc>  fn-iq3s-2z-<hsc><n>  fn-iq2xs-2  fn-iq3s-2  fn-q4kxl-2  fn-q4kxl-3  fn-iq3s-3  a3b-fp8  a3b-awq  q9b-bf16  q9b-bf16-dp  q4b-bf16-dp  q4b-5060  q9b-5060  combo-main-q4b"

vllm_run() {
  local name=$1 port=$2 gpus=$3 model=$4 len=$5; shift 5
  sudo docker run -d --name "bench-$name" --gpus "\"device=$gpus\"" --ipc host --shm-size 16g \
    -p "127.0.0.1:$port:8000" -v "$M:/models:ro" -v bench-vllm-cache:/cache -e HOME=/cache \
    -e CUDA_DEVICE_ORDER=PCI_BUS_ID ${VLLM_ENV:+-e $VLLM_ENV} \
    -e PYTORCH_CUDA_ALLOC_CONF=expandable_segments:False -e FLASHINFER_DISABLE_VERSION_CHECK=1 \
    -e PATH=/app/venv/bin:/usr/local/nvidia/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    --entrypoint /app/venv/bin/vllm "$HQ" serve "/models/$model" --served-model-name bench \
    --host 0.0.0.0 --port 8000 --max-model-len "$len" --gpu-memory-utilization "${GPU_UTIL:-0.92}" \
    --kv-cache-dtype fp8 --enable-prefix-caching --reasoning-parser qwen3 --reasoning-config "$WRAP" \
    --enable-auto-tool-choice --tool-call-parser qwen3_coder "$@" ${MAX_SEQS:+--max-num-seqs $MAX_SEQS} >/dev/null
}

hq_run() {
  local name=$1 port=$2 gpus=$3 mode=$4 cache=$5 kv e=(); shift 5
  local src=hyperqwen_qwen-cache; [ "$cache" = b ] && src=hyperqwen-c_qwen-cache
  sudo docker volume inspect "bench-hq-cache-$cache" >/dev/null 2>&1 || sudo docker run --rm --entrypoint bash \
    -v "$src:/src:ro" -v "bench-hq-cache-$cache:/dst" "$HQ" -c 'cp -a /src/. /dst/' || return 1
  for kv in "$@"; do e+=(-e "$kv"); done
  sudo docker run -d --name "bench-$name" --gpus "\"device=$gpus\"" --ipc host --shm-size 16g \
    -p "127.0.0.1:$port:8080" -v /opt/llm/engines/models/hyperqwen:/app/models -v "bench-hq-cache-$cache:/cache" \
    -e PORT=8080 -e CTX=long -e SPEC=mtp -e PREFIX_CACHE=1 -e VISION=0 -e PREPARE=0 "${e[@]}" \
    -e EXTRA_ARGS="--served-model-name bench --reasoning-config $WRAP_HQ ${XARGS:-}" "$HQ" "$mode" >/dev/null
}

strata_run() {
  local name=$1 port=$2 gpus=$3 family=$4 model=$5 gguf=$6 ctx=$7 n
  n=$(tr ',' '\n' <<< "$gpus" | wc -l)
  sudo docker run -d --name "bench-$name" --gpus "\"device=$gpus\"" --ulimit memlock=-1 --stop-timeout 60 \
    -p "127.0.0.1:$port:8080" -v "$gguf:/gguf" -v bench-strata-data:/data \
    -e FAMILY="$family" -e MODEL="$model" -e GGUF_DIR=/gguf -e CONTEXT="$ctx" -e VISION=no ${CONFIG:+-e CONFIG=$CONFIG} \
    -e GPUS="${GPUS_ORDER:-$(seq -s, 0 $((n - 1)))}" "$STRATA" >/dev/null
}

strata_cfg() {
  sudo docker run --rm --entrypoint python3 -v bench-strata-data:/data "$STRATA" -c "import json
c = json.load(open('/data/config/$1.json'))
$3
json.dump(c, open('/data/config/$2.json', 'w'), indent=1)"
}

start() {
  local arm=$1 port=${2:-8093}
  if ! start_once "$arm" "$port"; then
    local n; n=$(grep -oE "max_num_seqs to at most [0-9]+" "results/$arm.start.log" 2>/dev/null | grep -oE "[0-9]+$" | head -1)
    [ -n "$n" ] || exit 1
    echo "retrying $arm with --max-num-seqs $n"
    MAX_SEQS=$n start_once "$arm" "$port" || exit 1
  fi
}

start_once() {
  local arm=$1 port=${2:-8093} second=""
  stop_all
  local t0; t0=$(date +%s)
  case $arm in
    fp8-27b)     vllm_run "$arm" "$port" "$G3090,$G3090TI" Qwen3.8-27B-FP8 262144 --tensor-parallel-size 2 --max-num-seqs 16 ;;
    fn-iq2xs-2)  strata_run "$arm" "$port" "$G3090,$G3090TI" qwen IQ2_XS "$M/flash/IQ2_XS/IQ2_XS" 262144 ;;
    fn-iq3s-2)   strata_run "$arm" "$port" "$G3090,$G3090TI" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 262144 ;;
    fn-q4kxl-2)  strata_run "$arm" "$port" "$G3090,$G3090TI" unsloth UD-Q4_K_XL "$M/flash/UD-Q4_K_XL/UD-Q4_K_XL" 262144 ;;
    fp8-27b-mtp) vllm_run "$arm" "$port" "$G3090,$G3090TI" Qwen3.8-27B-FP8 262144 --tensor-parallel-size 2 --max-num-seqs 16 \
                   --speculative-config '{"method":"mtp","num_speculative_tokens":3}' ;;
    fp8-27b-pp)  vllm_run "$arm" "$port" "$G3090,$G3090TI" Qwen3.8-27B-FP8 131072 --pipeline-parallel-size 2 --max-num-seqs 16 ;;
    fp8-27b-pp-mtp) vllm_run "$arm" "$port" "$G3090,$G3090TI" Qwen3.8-27B-FP8 262144 --pipeline-parallel-size 2 --max-num-seqs 16 \
                   --speculative-config '{"method":"mtp","num_speculative_tokens":3}' ;;
    fp8-27b-pp3) VLLM_ENV=VLLM_PP_LAYER_PARTITION=26,12,26 vllm_run "$arm" "$port" "$G3090,$G3090TI,$G5060" Qwen3.8-27B-FP8 262144 \
                   --pipeline-parallel-size 3 --max-num-seqs 16 ;;
    fp8-27b-pp3-mtp) VLLM_ENV=VLLM_PP_LAYER_PARTITION=26,12,26 vllm_run "$arm" "$port" "$G3090,$G3090TI,$G5060" Qwen3.8-27B-FP8 262144 \
                   --pipeline-parallel-size 3 --max-num-seqs 16 --speculative-config '{"method":"mtp","num_speculative_tokens":3}' ;;
    w4-27b-tp2)  XARGS="--tensor-parallel-size 2" hq_run "$arm" "$port" "$G3090,$G3090TI" single a MAX_LEN=262144 MAX_SEQS=16 \
                   CG=64 ;;
    w4-27b-tp2n) XARGS="--tensor-parallel-size 2" hq_run "$arm" "$port" "$G3090,$G3090TI" single a MAX_LEN=262144 MAX_SEQS=16 \
                   SPEC=off ;;
    w4-27b-tp2m1) XARGS="--tensor-parallel-size 2" hq_run "$arm" "$port" "$G3090,$G3090TI" single a MAX_LEN=262144 MAX_SEQS=16 \
                   DRAFT_TOKENS=1 ;;
    w4-27b-tp2r*) XARGS="--tensor-parallel-size 2 --prefix-cache-retention-interval ${arm#w4-27b-tp2r}" hq_run "$arm" "$port" \
                   "$G3090,$G3090TI" single a MAX_LEN=262144 MAX_SEQS=16 CG=64 ;;
    w4-27b-tp2m1r*) XARGS="--tensor-parallel-size 2 --prefix-cache-retention-interval ${arm#w4-27b-tp2m1r}" hq_run "$arm" \
                   "$port" "$G3090,$G3090TI" single a MAX_LEN=262144 MAX_SEQS=16 DRAFT_TOKENS=1 ;;
    w4-27b-x2)   hq_run "$arm" "$port" "$G3090TI" single a && hq_run "$arm-b" "$((port + 1))" "$G3090" single b
                 second=$((port + 1)) ;;
    w4-27b-tp2b) XARGS="--tensor-parallel-size 2" hq_run "$arm" "$port" "$G3090,$G3090TI" batch a MAX_LEN=65536 MAX_SEQS=128 \
                   GPU_UTIL=0.90 ;;
    w4-27b-x2b)  hq_run "$arm" "$port" "$G3090TI" batch a MAX_LEN=65536 MAX_SEQS=64 && \
                 hq_run "$arm-b" "$((port + 1))" "$G3090" batch b MAX_LEN=65536 MAX_SEQS=64
                 second=$((port + 1)) ;;
    fn-iq3s-2-p2) strata_cfg strata-iq3_s strata-iq3_s-p2 'c["parallel"] = 2' || return 1
                  CONFIG=/data/config/strata-iq3_s-p2.json strata_run "$arm" "$port" "$G3090,$G3090TI" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 262144 ;;
    fn-iq3s-2-bm) strata_cfg strata-iq3_s strata-iq3_s-bm 'c["parallel"] = 2; c["args"] += ["--batch-mtp"]
c.setdefault("env", {})["STRATA_BATCH_MTP_SERIAL"] = "1"' || return 1
                  CONFIG=/data/config/strata-iq3_s-bm.json strata_run "$arm" "$port" "$G3090,$G3090TI" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 262144 ;;
    fn-iq3s-2-b4) strata_cfg strata-iq3_s strata-iq3_s-b4 'c["parallel"] = 4; c["args"] += ["--layer-split", "27", "--trim-stage-weights"]
i = c["args"].index("--max-context"); c["args"][i + 1] = "65536"' || return 1
                  CONFIG=/data/config/strata-iq3_s-b4.json strata_run "$arm" "$port" "$G3090,$G3090TI" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 65536 ;;
    fn-iq3s-2s)   strata_cfg strata-iq3_s strata-iq3_s-s 'c["args"] += ["--layer-split", "27", "--trim-stage-weights"]' || return 1
                  CONFIG=/data/config/strata-iq3_s-s.json strata_run "$arm" "$port" "$G3090,$G3090TI" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 262144 ;;
    fn-iq3s-2h)   strata_cfg strata-iq3_s strata-iq3_s-h 'c["args"] += ["--layer-split", "27", "--trim-stage-weights", "--expert-cache-device1", "auto", "--remote-expert-opt"]; c["gpu"] = [0, 2, 1]' || return 1
                  GPUS_ORDER=0,2,1 CONFIG=/data/config/strata-iq3_s-h.json strata_run "$arm" "$port" "$G3090,$G3090TI,$G5060" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 262144 ;;
    fn-iq3s-2t)   strata_cfg strata-iq3_s strata-iq3_s-t 'c["args"] += ["--layer-split", "27", "--trim-stage-weights", "--adapt-async", "1", "--pipeline-windows", "2"]
c.setdefault("env", {}).update(STRATA_ADAPT_LAG="2", STRATA_EXCHANGE_ROTATE="1", STRATA_PF_FUSED="1")' || return 1
                  CONFIG=/data/config/strata-iq3_s-t.json strata_run "$arm" "$port" "$G3090,$G3090TI" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 262144 ;;
    fn-q4kxl-2t)  strata_cfg strata-unsloth-ud-q4_k_xl strata-q4kxl-t 'c["args"] += ["--layer-split", "27", "--trim-stage-weights"]; c["gpu"] = [0, 1]' || return 1
                  CONFIG=/data/config/strata-q4kxl-t.json strata_run "$arm" "$port" "$G3090,$G3090TI" unsloth UD-Q4_K_XL "$M/flash/UD-Q4_K_XL/UD-Q4_K_XL" 262144 ;;
    fn-q4kxl-2h)  strata_cfg strata-unsloth-ud-q4_k_xl strata-q4kxl-h 'c["args"] += ["--layer-split", "27", "--trim-stage-weights", "--expert-cache-device1", "auto", "--remote-expert-opt"]; c["gpu"] = [0, 2, 1]' || return 1
                  GPUS_ORDER=0,2,1 CONFIG=/data/config/strata-q4kxl-h.json strata_run "$arm" "$port" "$G3090,$G3090TI,$G5060" unsloth UD-Q4_K_XL "$M/flash/UD-Q4_K_XL/UD-Q4_K_XL" 262144 ;;
    fn-q4kxl-2hr*) local py='c["args"] += ["--layer-split", "27", "--trim-stage-weights", "--expert-cache-device1", "auto", "--remote-expert-opt"]; c["gpu"] = [0, 2, 1]
def put(flag, val):
    if flag in c["args"]: c["args"][c["args"].index(flag) + 1] = val
    else: c["args"] += [flag, val]
put("--resident-budget-gib", "23"); put("--vram-reserve-mib", "832")' ctx=262144
                  case $arm in fn-q4kxl-2hrp*) py="$py"'
put("--prefill", "2048")' ;; esac
                  case $arm in fn-q4kxl-2hrpk*) py="$py"'
put("--max-context", "131072")'; ctx=131072 ;; esac
                  case $arm in fn-q4kxl-2hrpks) py="$py"'
put("--expert-profile-save", "/data/expert-profile-code.bin"); put("--expert-profile-save-every", "5")' ;; esac
                  case $arm in fn-q4kxl-2hrpkc*) py="$py"'
put("--expert-profile", "/data/expert-profile-code.bin")' ;; esac
                  case $arm in fn-q4kxl-2hrpkcd) py="$py"'
c.setdefault("env", {}).update(STRATA_DISJOINT_ADAPT="1")' ;; esac
                  strata_cfg strata-unsloth-ud-q4_k_xl "strata-${arm#fn-}" "$py" || return 1
                  GPUS_ORDER=0,2,1 CONFIG="/data/config/strata-${arm#fn-}.json" strata_run "$arm" "$port" "$G3090,$G3090TI,$G5060" unsloth UD-Q4_K_XL "$M/flash/UD-Q4_K_XL/UD-Q4_K_XL" $ctx ;;
    fn-q4kxl-2z-*) local fl=${arm#fn-q4kxl-2z-} py='c["args"] += ["--layer-split", "27", "--trim-stage-weights", "--expert-cache-device1", "auto", "--remote-expert-opt"]; c["gpu"] = [0, 2, 1]
def put(flag, val):
    if flag in c["args"]: c["args"][c["args"].index(flag) + 1] = val
    else: c["args"] += [flag, val]
put("--resident-budget-gib", "23"); put("--vram-reserve-mib", "832")' ctx=262144
                  case $fl in *k*) py="$py"'
put("--max-context", "131072")'; ctx=131072 ;; esac
                  case $fl in *q*) py="$py"'
put("--max-context", "65536")'; ctx=65536 ;; esac
                  case $fl in *d*) py="$py"'
c.setdefault("env", {}).update(STRATA_DISJOINT_ADAPT="1")' ;; esac
                  case $fl in *p*) py="$py"'
put("--prefill", "4096")' ;; esac
                  case $fl in *s*) py="$py"'
put("--expert-profile-save", "/data/expert-profile-code.bin"); put("--expert-profile-save-every", "5")' ;; esac
                  case $fl in *c*) py="$py"'
put("--expert-profile", "/data/expert-profile-code.bin")' ;; esac
                  strata_cfg strata-unsloth-ud-q4_k_xl "strata-${arm#fn-}" "$py" || return 1
                  GPUS_ORDER=0,2,1 CONFIG="/data/config/strata-${arm#fn-}.json" strata_run "$arm" "$port" "$G3090,$G3090TI,$G5060" unsloth UD-Q4_K_XL "$M/flash/UD-Q4_K_XL/UD-Q4_K_XL" $ctx ;;
    fn-iq3s-2z-*) local fl=${arm#fn-iq3s-2z-} gpus="$G3090,$G3090TI" order= py='c["args"] += ["--layer-split", "27", "--trim-stage-weights"]
def put(flag, val):
    if flag in c["args"]: c["args"][c["args"].index(flag) + 1] = val
    else: c["args"] += [flag, val]'
                  case $fl in *h*) py="$py"'
c["args"] += ["--expert-cache-device1", "auto", "--remote-expert-opt"]; c["gpu"] = [0, 2, 1]'; gpus="$gpus,$G5060"; order=0,2,1 ;; esac
                  case $fl in *s*) py="$py"'
put("--expert-profile-save", "/data/expert-profile-code-iq3s.bin"); put("--expert-profile-save-every", "5")' ;; esac
                  case $fl in *c*) py="$py"'
put("--expert-profile", "/data/expert-profile-code-iq3s.bin")' ;; esac
                  strata_cfg strata-iq3_s "strata-${arm#fn-}" "$py" || return 1
                  GPUS_ORDER=$order CONFIG="/data/config/strata-${arm#fn-}.json" strata_run "$arm" "$port" "$gpus" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 262144 ;;
    fn-q4kxl-3)  strata_run "$arm" "$port" "$G3090,$G3090TI,$G5060" unsloth UD-Q4_K_XL "$M/flash/UD-Q4_K_XL/UD-Q4_K_XL" 262144 ;;
    fn-iq3s-3)   strata_run "$arm" "$port" "$G3090,$G3090TI,$G5060" qwen IQ3_S "$M/flash/IQ3_S/IQ3_S" 262144 ;;
    a3b-fp8)     GPU_UTIL=0.90 vllm_run "$arm" "$port" "$G3090,$G3090TI" swarm/Qwen3.6-35B-A3B-FP8 65536 --tensor-parallel-size 2 --max-num-seqs 128  --language-model-only ;;
    q9b-bf16)    GPU_UTIL=0.90 vllm_run "$arm" "$port" "$G3090,$G3090TI" swarm/Qwen3.5-9B 65536 --tensor-parallel-size 2 --max-num-seqs 128  --language-model-only ;;
    q9b-bf16-dp) vllm_run "$arm" "$port" "$G3090,$G3090TI" swarm/Qwen3.5-9B 65536 --data-parallel-size 2 --max-num-seqs 128  --language-model-only ;;
    a3b-awq)     GPU_UTIL=0.90 vllm_run "$arm" "$port" "$G3090,$G3090TI" swarm/Qwen3.6-35B-A3B-AWQ 65536 --tensor-parallel-size 2 --max-num-seqs 128  --language-model-only ;;
    q4b-5060)    vllm_run "$arm" "$port" "$G5060" swarm/Qwen3.5-4B 65536 --max-num-seqs 128 --language-model-only ;;
    q9b-5060)    vllm_run "$arm" "$port" "$G5060" swarm/Qwen3.5-9B-FP8-dynamic 65536 --kv-cache-dtype fp8 --max-num-seqs 64 \
                   --language-model-only ;;
    combo-main-q4b) XARGS="--tensor-parallel-size 2 --prefix-cache-retention-interval 4080" hq_run "$arm" "$port" \
                     "$G3090,$G3090TI" single a MAX_LEN=262144 MAX_SEQS=16 DRAFT_TOKENS=1 && \
                   vllm_run "$arm-b" "$((port + 1))" "$G5060" swarm/Qwen3.5-4B 65536 --max-num-seqs 128 --language-model-only
                   second=$((port + 1)) ;;
    q4b-bf16-dp) vllm_run "$arm" "$port" "$G3090,$G3090TI" swarm/Qwen3.5-4B 65536 --data-parallel-size 2 --max-num-seqs 128  --language-model-only ;;
    *) echo "unknown arm $arm (arms: $ARMS)" >&2; return 1 ;;
  esac
  local url="http://127.0.0.1:$port" up="" first=""
  for _ in $(seq 1 360); do
    if curl -sf -m 5 "$url/health" >/dev/null 2>&1; then up=$(( $(date +%s) - t0 )); break; fi
    if ! sudo docker ps -q --filter "name=^bench-$arm$" | grep -q .; then
      mkdir -p results; sudo docker logs "bench-$arm" > "results/$arm.start.log" 2>&1
      echo "bench-$arm exited (results/$arm.start.log):"
      grep -iE "error|exception|out of memory|not supported|unsupported" "results/$arm.start.log" | grep -v "^\s*File " | tail -15
      return 1
    fi
    sleep 10
  done
  [ -n "$up" ] || { echo "bench-$arm not up after 60 min"; sudo docker logs "bench-$arm" > "results/$arm.start.log" 2>&1; return 1; }
  if [ -n "$second" ]; then
    for _ in $(seq 1 120); do curl -sf -m 5 "http://127.0.0.1:$second/health" >/dev/null 2>&1 && break; sleep 5; done
    curl -sf -m 5 "http://127.0.0.1:$second/health" >/dev/null 2>&1 || { echo "bench-$arm-b not up"; sudo docker logs "bench-$arm-b" > "results/$arm-b.start.log" 2>&1; return 1; }
    sudo docker logs "bench-$arm-b" > "results/$arm-b.start.log" 2>&1
    up=$(( $(date +%s) - t0 ))
  fi
  curl -sf -m 600 "$url/v1/chat/completions" -H 'Content-Type: application/json' \
    -d '{"model":"bench","messages":[{"role":"user","content":"Say hi."}],"max_tokens":8,"chat_template_kwargs":{"enable_thinking":false},"reasoning_effort":"none"}' >/dev/null \
    && first=$(( $(date +%s) - t0 ))
  mkdir -p results; sudo docker logs "bench-$arm" > "results/$arm.start.log" 2>&1
  printf '{"arm":"%s","health_s":%s,"first_token_s":%s,"at":"%s"}\n' "$arm" "$up" "${first:-null}" "$(date -Is)" \
    | tee -a "results/$arm.switch.json"
}

stop_all() {
  local c n; c=$(sudo docker ps -aq --filter "name=^bench-")
  for n in $(sudo docker ps --format '{{.Names}}' --filter "name=^bench-fn-"); do
    sudo docker exec "$n" sh -c 'cat "$(ls -t /opt/strata/strata-*.log | head -1)"' > "results/${n#bench-}.engine.log" 2>&1 || true
  done
  for n in $(sudo docker ps --format '{{.Names}}' --filter "name=^bench-" | grep -v '^bench-fn-'); do
    sudo docker logs "$n" > "results/${n#bench-}.engine.log" 2>&1 || true
  done
  if [ -n "$c" ]; then sudo docker stop -t 60 $c >/dev/null; sudo docker rm $c >/dev/null; fi
}

case ${1:-} in
  start) start "${2:?arm}" "${3:-8093}" ;;
  stop)  stop_all ;;
  list)  echo "$ARMS" ;;
  *) sed -n 2,14p "$0"; exit 1 ;;
esac
