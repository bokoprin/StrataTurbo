#!/usr/bin/env bash
# Build Strata v0.2.29 engine + strata_raptorlake_rs natively for RTX 4080 (sm_89) + Raptor Lake
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="${STRATA_SRC_DIR:-${ROOT_DIR}/src/Strata}"
RUST_DIR="${STRATA_RUST_DIR:-${ROOT_DIR}/rust/strata_raptorlake_rs}"
BUILD_DIR="${STRATA_BUILD_DIR:-${ROOT_DIR}/build/rtx4080-v0229}"
CUDA_HOME="${CUDA_HOME:-/usr/local/cuda-12.8}"
PGO_USE_DIR="${STRATA_PGO_USE_DIR:-}"

export PATH="${HOME}/.cargo/bin:${CUDA_HOME}/bin:${PATH}"
export LD_LIBRARY_PATH="${CUDA_HOME}/lib64:${LD_LIBRARY_PATH:-}"

if [ -d "$RUST_DIR" ]; then
  echo "[StrataTurbo] Building strata_raptorlake_rs (target-cpu=raptorlake)..."
  (cd "$RUST_DIR" && RUSTFLAGS="-C target-cpu=raptorlake" cargo build --release)
fi

CXX_FLAGS="-O3 -march=raptorlake -mtune=raptorlake -fno-semantic-interposition -fomit-frame-pointer"
C_FLAGS="-O3 -march=raptorlake -mtune=raptorlake"
if [ -n "$PGO_USE_DIR" ]; then
  CXX_FLAGS="${CXX_FLAGS} -fprofile-use=${PGO_USE_DIR} -fprofile-correction"
  C_FLAGS="${C_FLAGS} -fprofile-use=${PGO_USE_DIR} -fprofile-correction"
fi

cd "$REPO_DIR"

cmake -G Ninja -S engine -B "$BUILD_DIR" \
  -DCMAKE_BUILD_TYPE=Release \
  -DSTRATA_ENABLE_CUDA=ON \
  -DSTRATA_BUILD_TESTS=OFF \
  -DSTRATA_NATIVE_EXPERTS=ON \
  -DSTRATA_PORTABLE=OFF \
  -DSTRATA_Q6K_EXPERTS=ON \
  -DSTRATA_GEOMETRY="${STRATA_GEOMETRY:-q4_lite}" \
  -DSTRATA_WINDOW_MAX_T="${STRATA_WINDOW_MAX_T:-8}" \
  -DCMAKE_CUDA_ARCHITECTURES="89-real" \
  -DCMAKE_CUDA_FLAGS="-Xptxas -O3 --extra-device-vectorization" \
  -DCMAKE_CXX_FLAGS="${CXX_FLAGS}" \
  -DCMAKE_C_FLAGS="${C_FLAGS}"

cmake --build "$BUILD_DIR" --target strata -j "$(nproc)"
echo "Built: $BUILD_DIR/strata"
ls -lh "$BUILD_DIR/strata"
