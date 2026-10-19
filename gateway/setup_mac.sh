#!/bin/zsh
set -euo pipefail
cd "$(dirname "$0")"

source ./homeai_env.sh
source ./homeai_runtime.sh

echo
echo "========================================================"
echo " HomeAIAgent Gateway | Local Voice Edge + Persistent Runtime"
echo "========================================================"
echo " Config : $HOMEAI_CONFIG_FILE"
echo " Runtime: $HOMEAI_VENV"
echo

homeai_bootstrap_runtime "./requirements.txt"
homeai_migrate_legacy_env "./.env"

if [ -f "$HOMEAI_CONFIG_FILE" ]; then
  chmod 600 "$HOMEAI_CONFIG_FILE"
  echo "[OK] Existing persistent config retained."
  echo "[OK] Tokens were NOT overwritten."
else
  echo "[1/3] OpenClaw Gateway token"
  read -s "OPENCLAW_KEY?OPENCLAW_TOKEN: "
  echo
  [ -n "$OPENCLAW_KEY" ] || { echo "[FAIL] OPENCLAW_TOKEN cannot be empty."; exit 4; }

  echo "[2/3] OpenClaw SSH user"
  read "SSH_USER?SSH user: "
  [ -n "$SSH_USER" ] || { echo "[FAIL] OPENCLAW_SSH_USER cannot be empty."; exit 5; }

  echo "[3/3] OpenClaw SSH host"
  read "SSH_HOST?Tailscale IP / hostname: "
  [ -n "$SSH_HOST" ] || { echo "[FAIL] OPENCLAW_SSH_HOST cannot be empty."; exit 6; }

  mkdir -p "$HOMEAI_CONFIG_DIR"
  cp ./gateway.env.example "$HOMEAI_CONFIG_FILE"
  chmod 600 "$HOMEAI_CONFIG_FILE"
  homeai_upsert_config_value OPENCLAW_TOKEN "$OPENCLAW_KEY"
  homeai_upsert_config_value OPENCLAW_SSH_USER "$SSH_USER"
  homeai_upsert_config_value OPENCLAW_SSH_HOST "$SSH_HOST"
  unset OPENCLAW_KEY SSH_USER SSH_HOST
  echo "[OK] Persistent config created from gateway.env.example."
fi

homeai_activate_runtime "./requirements.txt"

echo
echo "[NEXT] Local speech must be enabled/tested before daily start:"
echo "       bash tools/configure_voice_edge.sh enable --remote-token-file '<Air .voice_token absolute path>'"
echo
echo "[READY]"
echo " Config persists at: $HOMEAI_CONFIG_FILE"
echo " Python runtime persists at: $HOMEAI_VENV"
echo " Daily start after Voice Edge setup: ./run_full.sh"
