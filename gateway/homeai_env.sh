#!/bin/zsh
set -euo pipefail

export HOMEAI_CONFIG_DIR="${HOMEAI_CONFIG_DIR:-$HOME/.config/HomeAIAgent}"
export HOMEAI_CONFIG_FILE="${HOMEAI_CONFIG_FILE:-$HOMEAI_CONFIG_DIR/gateway.env}"

homeai_migrate_legacy_env() {
  local legacy="${1:-./.env}"
  if [ -f "$HOMEAI_CONFIG_FILE" ]; then
    return 0
  fi
  if [ -f "$legacy" ]; then
    mkdir -p "$HOMEAI_CONFIG_DIR"
    cp "$legacy" "$HOMEAI_CONFIG_FILE"
    chmod 600 "$HOMEAI_CONFIG_FILE"
    echo "[CONFIG] migrated $legacy -> $HOMEAI_CONFIG_FILE"
  fi
}

homeai_require_config() {
  if [ ! -f "$HOMEAI_CONFIG_FILE" ]; then
    echo "[FAIL] Persistent config missing:"
    echo "       $HOMEAI_CONFIG_FILE"
    echo "Run ./setup_mac.sh"
    exit 2
  fi
}

homeai_source_config() {
  homeai_require_config
  set -a
  source "$HOMEAI_CONFIG_FILE"
  set +a
}


homeai_config_get() {
  local key="$1"
  local cfg="${2:-$HOMEAI_CONFIG_FILE}"
  [ -f "$cfg" ] || return 0
  grep -E "^[[:space:]]*(export[[:space:]]+)?${key}=" "$cfg" 2>/dev/null \
    | tail -n 1 | cut -d= -f2- || true
}

homeai_upsert_config_value() {
  local key="$1"
  local value="$2"
  local cfg="${3:-$HOMEAI_CONFIG_FILE}"
  local tmp="${cfg}.tmp.$$"
  mkdir -p "$(dirname "$cfg")"
  [ -f "$cfg" ] || : > "$cfg"
  awk -v key="$key" -v value="$value" '
    BEGIN { done = 0 }
    $0 ~ "^[[:space:]]*(export[[:space:]]+)?" key "=" {
      if (!done) {
        print key "=" value
        done = 1
      }
      next
    }
    { print }
    END {
      if (!done) print key "=" value
    }
  ' "$cfg" > "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$cfg"
}


homeai_missing_required_config() {
  local missing=()
  local key value
  for key in \
    OPENCLAW_TOKEN \
    OPENCLAW_SSH_USER \
    OPENCLAW_SSH_HOST \
    VOICE_EDGE_TOKEN_FILE
  do
    value="$(homeai_config_get "$key")"
    if [ -z "$value" ]; then
      missing+=("$key")
    fi
  done
  if [ ${#missing[@]} -gt 0 ]; then
    printf '%s\n' "${missing[@]}"
    return 1
  fi
  return 0
}

homeai_require_complete_config() {
  local missing
  missing="$(homeai_missing_required_config || true)"
  if [ -n "$missing" ]; then
    echo "[FAIL] Persistent config is incomplete: $HOMEAI_CONFIG_FILE"
    echo "$missing" | while IFS= read -r key; do
      [ -n "$key" ] && echo "       missing: $key"
    done
    echo "Run ./configure_mac.sh once to repair the persistent config."
    echo "The values are written to $HOMEAI_CONFIG_FILE and survive reboot/project replacement."
    exit 2
  fi
}

homeai_require_local_speech_profile() {
  local cfg="$HOMEAI_CONFIG_FILE"
  [ -f "$cfg" ] || return 0

  local asr tts asr_fallback tts_fallback rate voice
  asr="$(homeai_config_get ASR_PROVIDER)"
  tts="$(homeai_config_get TTS_PROVIDER)"
  asr_fallback="$(homeai_config_get ASR_FALLBACK)"
  tts_fallback="$(homeai_config_get TTS_FALLBACK)"
  rate="$(homeai_config_get VOICE_EDGE_OUTPUT_SAMPLE_RATE)"
  voice="$(homeai_config_get VOICE_EDGE_VOICE)"
  voice="${voice:-vivian}"

  if [ "$asr" != "voice_edge" ] || [ "$tts" != "voice_edge" ] || \
     [ "${asr_fallback:-none}" != "none" ] || [ "${tts_fallback:-none}" != "none" ] || \
     [ "${rate:-24000}" != "24000" ]; then
    echo "[FAIL] Local speech profile is not active."
    echo "       ASR_PROVIDER=voice_edge"
    echo "       TTS_PROVIDER=voice_edge"
    echo "       ASR_FALLBACK=none"
    echo "       TTS_FALLBACK=none"
    echo "       VOICE_EDGE_OUTPUT_SAMPLE_RATE=24000"
    echo "Run: bash tools/configure_voice_edge.sh enable --remote-token-file <Air token path>"
    return 1
  fi
  case "$voice" in
    vivian|yue) ;;
    *) echo "[FAIL] VOICE_EDGE_VOICE must be vivian or yue"; return 1 ;;
  esac
  echo "[CONFIG-GUARD] local Voice Edge speech profile confirmed: SenseVoice + $voice 24k"
}
