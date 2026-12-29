#!/usr/bin/env bash
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
SETUP=$(realpath "${1:-$HERE/../../server/localcompute/lc-setup}")
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
FAILED=0
check() { if eval "$1"; then echo "ok   $2"; else echo "FAIL $2"; FAILED=1; fi; }

mkdir -p "$T/bin" "$T/log"
cat > "$T/bin/nvidia-smi" <<'S'
#!/usr/bin/env bash
printf 'NVIDIA GeForce RTX 3090, GPU-plain\nNVIDIA GeForce RTX 3090 Ti, GPU-ti\n'
S
cat > "$T/bin/docker" <<'S'
#!/usr/bin/env bash
UP="$(dirname "$0")/../up"
case "$1 $*" in
  "ps "*Names*) [ ! -e "$UP" ] || cat "$UP" ;;
  "ps "*) [ ! -e "$UP" ] || echo c0ffee ;;
  "run "*"-d --name "*) sed -E 's/.*--name ([^ ]+).*/\1/' <<< "$*" > "$UP" ;;
  "logs "*) echo "why the engine hung" ;;
  "rm "*) rm -f "$UP" ;;
esac
S
printf '#!/usr/bin/env bash\nexit 22\n' > "$T/bin/curl"
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/bin/sleep"
printf '#!/usr/bin/env bash\nexit 1\n' > "$T/bin/gpu"
chmod +x "$T"/bin/*

ERR=$(PATH="$T/bin:$PATH" LC_GPU="$T/bin/gpu" GPU_ROOT="$T" LC_LOG="$T/log" LC_HEALTH_TRIES=2 \
      bash "$SETUP" start main 8101 2>&1); CODE=$?
check '[ $CODE -eq 1 ] && grep -q "never answered" <<< "$ERR"' "a model that hangs while starting is reported as failed"
check '[ ! -e "$T/up" ]' "its container is gone, so the 3090s are free for the jobs in line"
check 'grep -qs "why the engine hung" "$T/log/lc-main.engine.log"' "what it printed is kept"

if [ -e /dev/nvidiactl ] && sudo -n docker info >/dev/null 2>&1; then
  SEEN=$(timeout 60 sudo -n docker run --rm --gpus all --entrypoint bash ghcr.io/syv-ai/hyperqwen:latest \
         -c 'head -c 4 /usr/bin/nvidia-smi | tail -c 3; timeout 10 nvidia-smi -L | grep -c ^GPU' 2>&1)
  check '[ "$SEEN" = "ELF3" ]' "a container gets the real nvidia-smi, not the sessions' wrapper: ${SEEN:0:60}"
fi
exit $FAILED
