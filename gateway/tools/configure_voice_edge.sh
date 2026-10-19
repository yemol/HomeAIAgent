#!/bin/zsh
set -euo pipefail
cd "$(dirname "$0")/.."
source ./homeai_env.sh
source ./homeai_runtime.sh
homeai_require_config
homeai_activate_runtime './requirements.txt'
exec python tools/configure_voice_edge.py "$@"
