#!/usr/bin/env bash
# Build Strata Muse Glimmer 1.5 engine (strata-glimmer) natively for RTX 4080 (sm_89) + Raptor Lake
# Usage:
#   bash scripts/build_glimmer_rtx4080.sh [--test] [--no-patch]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="${STRATA_SRC_DIR:-${ROOT_DIR}/src/Strata}"
BUILD_DIR="${STRATA_GLIMMER_BUILD_DIR:-${ROOT_DIR}/build/rtx4080-glimmer}"
PATCH_FILE="${STRATA_GLIMMER_PATCH:-${ROOT_DIR}/patches/v0.2.42-glimmer-rtx4080-turbo.patch}"
CUDA_HOME="${CUDA_HOME:-/usr/local/cuda-12.8}"
BUILD_JOBS="${STRATA_BUILD_JOBS:-$(nproc)}"
RUN_TEST=0
APPLY_PATCH=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --test) RUN_TEST=1; shift ;;
    --no-patch) APPLY_PATCH=0; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

export PATH="${CUDA_HOME}/bin:${PATH}"
export LD_LIBRARY_PATH="${CUDA_HOME}/lib64:${LD_LIBRARY_PATH:-}"

if [[ ! -d "${REPO_DIR}/engine/src/glimmer" ]]; then
  echo "ERROR: engine/src/glimmer not found in ${REPO_DIR}. Checkout Strata v0.2.42+ first." >&2
  exit 1
fi

SRC_DESC="$(git -C "$REPO_DIR" describe --tags --always --dirty 2>/dev/null || echo unknown)"
SRC_SHA="$(git -C "$REPO_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
EXPECT_TAG="${STRATA_GLIMMER_EXPECT_TAG:-v0.2.42}"
echo "[StrataTurbo] Building strata-glimmer from ${REPO_DIR} (${SRC_DESC}, ${SRC_SHA})"
if [[ -n "$EXPECT_TAG" && "$SRC_DESC" != "${EXPECT_TAG}"* ]]; then
  echo "[StrataTurbo] NOTE: source (${SRC_DESC}) differs from expected tag (${EXPECT_TAG})." >&2
fi

if [[ "$APPLY_PATCH" -eq 1 && -f "$PATCH_FILE" ]]; then
  echo "[StrataTurbo] Checking patch: $PATCH_FILE"
  if git -C "$REPO_DIR" apply --reverse --check "$PATCH_FILE" 2>/dev/null; then
    echo "[StrataTurbo] Patch already applied (skipped)."
  elif git -C "$REPO_DIR" apply --check "$PATCH_FILE"; then
    git -C "$REPO_DIR" apply "$PATCH_FILE"
    echo "[StrataTurbo] Applied patch cleanly."
  else
    echo "ERROR: Patch does not apply cleanly to $REPO_DIR: $PATCH_FILE" >&2
    exit 1
  fi
fi

CXX_FLAGS="-O3 -march=raptorlake -mtune=raptorlake -fno-semantic-interposition -fomit-frame-pointer"
CUDA_FLAGS="-Xptxas -O3 --extra-device-vectorization -Xcompiler=-O3,-march=raptorlake,-mtune=raptorlake,-fno-semantic-interposition,-fomit-frame-pointer"

cmake -G Ninja \
  -S "${REPO_DIR}/engine/src/glimmer" \
  -B "$BUILD_DIR" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER="${CUDA_HOME}/bin/nvcc" \
  -DCMAKE_CUDA_ARCHITECTURES="89-real" \
  -DCMAKE_CUDA_FLAGS="${CUDA_FLAGS}" \
  -DCMAKE_CXX_FLAGS="${CXX_FLAGS}"

cmake --build "$BUILD_DIR" -j "${BUILD_JOBS}"
ls -lh "${BUILD_DIR}/strata-glimmer"

if [[ "$RUN_TEST" -eq 1 ]]; then
  echo "[StrataTurbo] Verifying strata-glimmer --version..."
  "${BUILD_DIR}/strata-glimmer" --version
fi
