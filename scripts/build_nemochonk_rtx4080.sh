#!/usr/bin/env bash
# Build Strata Mistral 5 NemoChonk engine (strata-nemochonk) natively for RTX 4080 (sm_89) + Raptor Lake
# Usage:
#   bash scripts/build_nemochonk_rtx4080.sh [--test] [--no-patch] [--pgo-gen DIR | --pgo-use DIR]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="${STRATA_SRC_DIR:-${ROOT_DIR}/src/Strata}"
BUILD_DIR="${STRATA_NEMOCHONK_BUILD_DIR:-${ROOT_DIR}/build/rtx4080-nemochonk}"
PATCH_FILE="${STRATA_NEMOCHONK_PATCH:-${ROOT_DIR}/patches/v0.2.35-nemochonk-rtx4080-turbo.patch}"
CUDA_HOME="${CUDA_HOME:-/usr/local/cuda-12.8}"
BUILD_JOBS="${STRATA_BUILD_JOBS:-$(nproc)}"
ENABLE_LTO="${STRATA_LTO:-0}"
PGO_GEN_DIR=""
PGO_USE_DIR=""
RUN_TEST=0
APPLY_PATCH=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --test) RUN_TEST=1; shift ;;
    --no-patch) APPLY_PATCH=0; shift ;;
    --pgo-gen) PGO_GEN_DIR="${2:-}"; shift 2 ;;
    --pgo-use) PGO_USE_DIR="${2:-}"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

export PATH="${CUDA_HOME}/bin:${PATH}"
export LD_LIBRARY_PATH="${CUDA_HOME}/lib64:${LD_LIBRARY_PATH:-}"

if [[ ! -d "${REPO_DIR}/engine/src/nemochonk" ]]; then
  echo "ERROR: engine/src/nemochonk not found in ${REPO_DIR}. Checkout Strata v0.2.35+ first." >&2
  exit 1
fi

SRC_DESC="$(git -C "$REPO_DIR" describe --tags --always --dirty 2>/dev/null || echo unknown)"
SRC_SHA="$(git -C "$REPO_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
EXPECT_TAG="${STRATA_NEMOCHONK_EXPECT_TAG:-v0.2.35}"
echo "[StrataTurbo] Building strata-nemochonk from ${REPO_DIR} (${SRC_DESC}, ${SRC_SHA})"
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
if [[ "$ENABLE_LTO" == "1" ]]; then
  CXX_FLAGS="${CXX_FLAGS} -flto=auto"
fi
if [[ -n "$PGO_GEN_DIR" ]]; then
  mkdir -p "$PGO_GEN_DIR"
  PGO_GEN_DIR="$(cd "$PGO_GEN_DIR" && pwd)"
  CXX_FLAGS="${CXX_FLAGS} -fprofile-generate=${PGO_GEN_DIR}"
elif [[ -n "$PGO_USE_DIR" ]]; then
  PGO_USE_DIR="$(cd "$PGO_USE_DIR" && pwd)"
  CXX_FLAGS="${CXX_FLAGS} -fprofile-use=${PGO_USE_DIR} -fprofile-correction -Werror=missing-profile"
fi
CUDA_FLAGS="-Xptxas -O3 --extra-device-vectorization"

cmake -G Ninja \
  -S "${REPO_DIR}/engine/src/nemochonk" \
  -B "$BUILD_DIR" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER="${CUDA_HOME}/bin/nvcc" \
  -DCMAKE_CUDA_ARCHITECTURES="89-real" \
  -DCMAKE_CUDA_FLAGS="${CUDA_FLAGS}" \
  -DCMAKE_CXX_FLAGS="${CXX_FLAGS}"

cmake --build "$BUILD_DIR" -j "${BUILD_JOBS}"
ls -lh "${BUILD_DIR}/strata-nemochonk" "${BUILD_DIR}/nc_unit_test"

if [[ "$RUN_TEST" -eq 1 ]]; then
  echo "[StrataTurbo] Running nc_unit_test..."
  "${BUILD_DIR}/nc_unit_test"
fi
