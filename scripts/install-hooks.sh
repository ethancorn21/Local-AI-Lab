#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
command -v gitleaks >/dev/null || { echo "gitleaks not found - install it first" >&2; exit 1; }
cat > .git/hooks/pre-commit <<'HOOK'
#!/usr/bin/env bash
# Blocks the commit if the staged changes contain anything that looks like a secret.
exec gitleaks git --pre-commit --staged --redact --no-banner
HOOK
chmod +x .git/hooks/pre-commit
echo "pre-commit secret scan installed"
