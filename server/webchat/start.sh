#!/usr/bin/env bash
set -euo pipefail
DIR=/opt/llm/webchat
D=docker; docker ps -q >/dev/null 2>&1 || D="sudo docker"
LCD=/opt/llm/localcompute/lcd.py

if [ "${1:-}" = stop ]; then $D rm -f webchat-ui webchat-searxng >/dev/null; exit 0; fi

sudo mkdir -p "$DIR/searxng"
if ! sudo test -s "$DIR/lc-token"; then
  sudo -u claude python3 "$LCD" token add webchat --scopes chat | sudo tee "$DIR/lc-token" >/dev/null
  sudo -u claude python3 "$LCD" token set webchat --visibility hidden >/dev/null
  sudo chmod 600 "$DIR/lc-token"
fi
if ! sudo test -s "$DIR/searxng/settings.yml"; then
  sed "s|__SECRET__|$(openssl rand -hex 32)|" "$(dirname "$0")/searxng-settings.yml" | sudo tee "$DIR/searxng/settings.yml" >/dev/null
fi

$D rm -f webchat-searxng webchat-ui >/dev/null 2>&1 || true
$D run -d --name webchat-searxng --restart unless-stopped -p 127.0.0.1:8107:8080 \
  -v "$DIR/searxng:/etc/searxng" searxng/searxng:latest >/dev/null

ENV=$(mktemp); trap 'rm -f "$ENV"' EXIT
{
  echo "OPENAI_API_KEY=$(sudo cat "$DIR/lc-token")"
  cat <<'EOF'
HOST=127.0.0.1
PORT=8106
OPENAI_API_BASE_URL=http://127.0.0.1:8080/v1
ENABLE_OLLAMA_API=false
DEFAULT_MODELS=uncensored
WEBUI_NAME=webchat
ENABLE_WEB_SEARCH=true
WEB_SEARCH_ENGINE=searxng
SEARXNG_QUERY_URL=http://127.0.0.1:8107/search?q=<query>
WEB_SEARCH_RESULT_COUNT=6
BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL=true
ENABLE_TAGS_GENERATION=false
ENABLE_FOLLOW_UP_GENERATION=false
ENABLE_AUTOCOMPLETE_GENERATION=false
DEFAULT_USER_ROLE=pending
ANONYMIZED_TELEMETRY=false
OFFLINE_MODE=true
DO_NOT_TRACK=true
SCARF_NO_ANALYTICS=true
EOF
} > "$ENV"
$D run -d --name webchat-ui --restart unless-stopped --network host --env-file "$ENV" \
  -v webchat-data:/app/backend/data ghcr.io/open-webui/open-webui:main >/dev/null

sudo tailscale serve --bg --tcp 8106 tcp://localhost:8106 >/dev/null
echo "webchat: starting on 127.0.0.1:8106 (tailnet :8106); the first account made there is the admin"
