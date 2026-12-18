#!/usr/bin/env bash
# Build Strata PR #10138 Mistral 5 NemoChonk engine (strata-nemochonk) natively for RTX 4080 (sm_89) + Raptor Lake
# Usage:
#   bash scripts/build_nemochonk_rtx4080.sh [--test]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="${STRATA_SRC_DIR:-${ROOT_DIR}/src/Strata}"
BUILD_DIR="${STRATA_NEMOCHONK_BUILD_DIR:-${ROOT_DIR}/build/rtx4080-nemochonk}"
CUDA_HOME="${CUDA_HOME:-/usr/local/cuda-12.8}"
BUILD_JOBS="${STRATA_BUILD_JOBS:-$(nproc)}"
RUN_TEST=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --test) RUN_TEST=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

export PATH="${CUDA_HOME}/bin:${PATH}"
export LD_LIBRARY_PATH="${CUDA_HOME}/lib64:${LD_LIBRARY_PATH:-}"

if [[ ! -d "${REPO_DIR}/engine/src/nemochonk" ]]; then
  echo "ERROR: engine/src/nemochonk not found in ${REPO_DIR}. Merge Strata PR #10138 first." >&2
  exit 1
fi

SRC_DESC="$(git -C "$REPO_DIR" describe --tags --always --dirty 2>/dev/null || echo unknown)"
SRC_SHA="$(git -C "$REPO_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
EXPECT_COMMIT="${STRATA_NEMOCHONK_EXPECT_COMMIT:-baf8bbfc0}"
echo "[StrataTurbo] Building strata-nemochonk from ${REPO_DIR} (${SRC_DESC}, ${SRC_SHA})"
if [[ -n "$EXPECT_COMMIT" && "$SRC_SHA" != "${EXPECT_COMMIT}"* ]]; then
  echo "[StrataTurbo] NOTE: HEAD (${SRC_SHA}) differs from verified PR #10138 commit (${EXPECT_COMMIT})." >&2
fi

cmake -G Ninja \
  -S "${REPO_DIR}/engine/src/nemochonk" \
  -B "$BUILD_DIR" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER="${CUDA_HOME}/bin/nvcc" \
  -DCMAKE_CUDA_ARCHITECTURES="89-real" \
  -DCMAKE_CXX_FLAGS="-O3 -march=raptorlake -mtune=raptorlake"

cmake --build "$BUILD_DIR" -j "${BUILD_JOBS}"
ls -lh "${BUILD_DIR}/strata-nemochonk" "${BUILD_DIR}/nc_unit_test"

if [[ "$RUN_TEST" -eq 1 ]]; then
  echo "[StrataTurbo] Running nc_unit_test..."
  "${BUILD_DIR}/nc_unit_test"
fi
