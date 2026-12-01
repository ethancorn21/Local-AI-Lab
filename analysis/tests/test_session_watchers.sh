#!/usr/bin/env bash
set -u
D=${1:-$(cd "$(dirname "$0")/../../harness/driver" && pwd)}
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0; ok() { echo "ok   $*"; }; bad() { echo "FAIL $*"; fail=1; }
fns() {
  awk -v n="$1" '!p && $0 ~ "^"n"\\(\\) *\\{" { print; if ($0 ~ /; }[[:space:]]*(#.*)?$/) exit; p = 1; next } p { print } p && /^}/ { exit }' "$D/agent-loop"
}
mkdir -p "$T/bin" "$T/p/.agent/sessions" "$T/p/tasks/prep"
printf '#!/bin/sh\nsleep 1\necho "{}"\n' > "$T/bin/pi"; chmod +x "$T/bin/pi"
cd "$T/p" && git init -q && git config user.email t@t && git config user.name t && git commit -q --allow-empty -m init
alive() { local n0 n1; n0=$(wc -l < "$T/$1.log"); sleep 3; n1=$(wc -l < "$T/$1.log"); [ "$n1" -gt "$n0" ]; }
(
  export PATH="$T/bin:$PATH"; VIEWER=json AGENT_CMD=pi ITER_TIMEOUT=30 THINKING=low LEDGER=$T/ledger i=1 P=$T/p
  eval "$(for f in run_session prep_iteration carve_iteration; do fns $f; done)"
  log() { :; }; tev() { :; }; harness_stamp() { HARNESS_ID=x HARNESS='{}'; }; codemap_sync() { :; }; pitfalls_sync() { :; }
  archive_sync() { :; }; prep_file() { echo tasks/prep/101.md; }; stall_watch() { while sleep 1; do :; done; }
  team_prep_basis() { echo "1 step(s) before it could start"; }; team_prep_prompt() { echo prompt; }; team_prep_finish() { :; }
  team_carve_prompt() { echo prompt; }; team_carve_finish() { CARVE_RESULT=none; }
  team_prep_watch() { while sleep 1; do echo beat >> "$T/prep.log"; done; }
  team_carve_watch() { while sleep 1; do echo beat >> "$T/carve.log"; done; }
  : > "$T/prep.log"; : > "$T/carve.log"
  prep_iteration tasks/101-leaf.md
  if alive prep; then echo "FAIL the prep session's watcher still runs after the session"; else echo "ok   the prep session's watcher ended with it"; fi
  CARVE_KEY=102 CARVE_HOLDER=b CARVE_FILE=$T/p/tasks/102-root.md carve_iteration
  if alive carve; then echo "FAIL the carve session's watcher still runs after the session"; else echo "ok   the carve session's watcher ended with it"; fi
  kill $(jobs -p) 2>/dev/null
) > "$T/out" 2>&1
grep -E '^(ok|FAIL) ' "$T/out"
grep -q '^FAIL' "$T/out" && fail=1
grep -c '^ok ' "$T/out" | grep -qx 2 || { [ $fail = 1 ] || { echo "FAIL the test did not run both sessions: $(tail -3 "$T/out")"; fail=1; }; }
exit $fail
