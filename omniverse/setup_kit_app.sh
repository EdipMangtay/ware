#!/usr/bin/env bash
set -euo pipefail

KIT_DIR="${1:-/opt/waretwin_ov}"
KIT_BRANCH="${2:-109.0.8}"

echo "=== WareTwin NVIDIA Omniverse Kit Setup (Linux RTX) ==="
if [[ "$(uname -s)" != "Linux" ]]; then
  echo "Error: Linux x86_64 with NVIDIA RTX GPU is required (macOS / Apple Silicon is not supported)." >&2
  exit 1
fi
command -v nvidia-smi >/dev/null 2>&1 || { echo "nvidia-smi not found." >&2; exit 1; }
nvidia-smi --query-gpu=name,driver_version,memory.total,compute_cap --format=csv

if [[ ! -d "$KIT_DIR" ]]; then
  git clone --depth 1 --branch "$KIT_BRANCH" https://github.com/NVIDIA-Omniverse/kit-app-template.git "$KIT_DIR"
fi

cd "$KIT_DIR"
./repo.sh build
echo "Ready. Launch via: WARETWIN_SESSION_ID=<id> bash deployment/rtx/start_rtx_linux.sh"
