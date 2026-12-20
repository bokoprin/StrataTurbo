#!/usr/bin/env bash
# Launch Mistral 5 NemoChonk-Nano-95B (Official BF16 + MXFP4 + MTP + Pixtral Vision) on RTX 4080 16GB
# Usage:
#   bash scripts/run_nemochonk_mxfp4.sh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CUDA_HOME="${CUDA_HOME:-/usr/local/cuda-12.8}"
export LD_LIBRARY_PATH="${CUDA_HOME}/lib64:${LD_LIBRARY_PATH:-}"

EXE="${STRATA_NEMOCHONK_EXE:-${ROOT_DIR}/build/rtx4080-nemochonk/strata-nemochonk}"
MODEL_DIR="${STRATA_NEMOCHONK_MODEL_DIR:-${HOME}/strata-data/models/nemochonk-nano-95b-mxfp4}"
MMPROJ="${STRATA_NEMOCHONK_MMPROJ:-${MODEL_DIR}/mmproj-NemoChonk-Nano-95B-A7B-Preview-BF16.gguf}"
HOST="${STRATA_NEMOCHONK_HOST:-127.0.0.1}"
PORT="${STRATA_NEMOCHONK_PORT:-18080}"
CTX="${STRATA_NEMOCHONK_CTX:-262144}"
# Layer-Major prefill enabled with 256 MiB VRAM safety margin in v0.2.35 patch (JA 32K PASS at 1,736 tok/s).
export STRATA_LAYER_MAJOR_PF="${STRATA_LAYER_MAJOR_PF:-1}"
MTP_DEPTH="${STRATA_NEMOCHONK_MTP_DEPTH:-2}"
PROMOTE="${STRATA_NEMOCHONK_PROMOTE:-8}"
CHUNK="${STRATA_NEMOCHONK_CHUNK:-1024}"
ELASTIC="${STRATA_NEMOCHONK_ELASTIC:-1}"
EXPERT_PROFILE="${STRATA_NEMOCHONK_EXPERT_PROFILE:-auto}"
SERVED_NAME="${STRATA_NEMOCHONK_SERVED_NAME:-nemochonk-nano-95b-mxfp4}"

for kv in "PORT:$PORT" "CTX:$CTX" "MTP_DEPTH:$MTP_DEPTH" "PROMOTE:$PROMOTE" "CHUNK:$CHUNK" "ELASTIC:$ELASTIC"; do
  k="${kv%%:*}"; v="${kv#*:}"
  if ! [[ "$v" =~ ^[0-9]+$ ]]; then
    echo "ERROR: STRATA_NEMOCHONK_${k} must be a non-negative integer (got: ${v})" >&2
    exit 1
  fi
done
if (( PORT < 1 || PORT > 65535 )); then
  echo "ERROR: PORT out of range (1..65535): ${PORT}" >&2
  exit 1
fi
if [[ "$HOST" != "127.0.0.1" && "$HOST" != "localhost" && "$HOST" != "::1" ]]; then
  echo "[StrataTurbo] WARNING: Binding to non-loopback host (${HOST}); ensure firewall/auth protection." >&2
fi

if [[ ! -x "$EXE" ]]; then
  echo "ERROR: strata-nemochonk executable not found: $EXE" >&2
  exit 1
fi
for req in params.json tekken.json consolidated.safetensors.index.json; do
  if [[ ! -r "${MODEL_DIR}/${req}" ]]; then
    echo "ERROR: Required model file missing or unreadable: ${MODEL_DIR}/${req}" >&2
    exit 1
  fi
done

if pgrep -f "/strata --serve" >/dev/null 2>&1 || pgrep -f '(^|/)strata-nemochonk([[:space:]]|$)' >/dev/null 2>&1; then
  echo "ERROR: Another Strata engine process (strata or strata-nemochonk) is already running. Stop strata-llm.service / strata-nemochonk.service first to avoid VRAM/RAM OOM." >&2
  exit 1
fi

ARGS=(
  --model "$MODEL_DIR"
  --gpus 1
  --ctx "$CTX"
  --elastic "$ELASTIC"
  --promote "$PROMOTE"
  --chunk "$CHUNK"
  --expert-profile "$EXPERT_PROFILE"
  --mtp 1
  --mtp-depth "$MTP_DEPTH"
  --port "$PORT"
  --host "$HOST"
  --served-model-name "$SERVED_NAME"
)

if [[ -f "$MMPROJ" ]]; then
  ARGS+=(--mmproj "$MMPROJ")
else
  echo "[StrataTurbo] WARNING: mmproj not found at ${MMPROJ}; starting without vision encoder." >&2
fi

echo "[StrataTurbo] Starting ${EXE} (${SERVED_NAME}, ctx=${CTX}, chunk=${CHUNK}, mtp_depth=${MTP_DEPTH}, elastic=${ELASTIC}, promote=${PROMOTE}, eprof=${EXPERT_PROFILE}) on ${HOST}:${PORT}"
exec "$EXE" "${ARGS[@]}"
