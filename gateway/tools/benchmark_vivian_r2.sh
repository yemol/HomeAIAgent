#!/bin/zsh
set -euo pipefail
cd "$(dirname "$0")/.."
source ./homeai_env.sh
source ./homeai_runtime.sh
homeai_require_config
homeai_activate_runtime './requirements.txt'
homeai_source_config
python tools/benchmark_vivian_r2.py "$@"
