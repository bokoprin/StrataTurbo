#!/usr/bin/env bash
# Build Strata v0.2.34 engine natively for RTX 4080 (sm_89) + Intel Raptor Lake (i9-14900KF)
# Usage:
#   bash scripts/build_rtx4080.sh [--apply-patch] [--pgo-gen <dir> | --pgo-use <dir>]
# Key env vars:
#   STRATA_GEOMETRY       : q4_lite (default) | flash_next
#   STRATA_BUILD_DIR      : override output dir (default: build/rtx4080-v0234-<geometry>)
#   STRATA_PATCH_FILE     : override patch (default: patches/v0.2.21-pe-guided-pool.patch)
#   STRATA_ENABLE_RUST    : 0 (default) | 1 (opt-in only when CMake integrates STRATA_RAPTORLAKE_RS_LIB)
#   STRATA_CUDA_FAST_MATH : 0 (default, safe) | 1
#   STRATA_BUILD_JOBS     : parallel build jobs (default: nproc)
#   STRATA_EXPECT_TAG     : expected Strata git tag (default: v0.2.34); STRATA_STRICT_TAG=1 fails on mismatch
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="${STRATA_SRC_DIR:-${ROOT_DIR}/src/Strata}"
GEOMETRY="${STRATA_GEOMETRY:-q4_lite}"
BUILD_DIR="${STRATA_BUILD_DIR:-${ROOT_DIR}/build/rtx4080-v0234-${GEOMETRY}}"
PATCH_FILE="${STRATA_PATCH_FILE:-${ROOT_DIR}/patches/v0.2.21-pe-guided-pool.patch}"
RUST_DIR="${STRATA_RUST_DIR:-${ROOT_DIR}/rust/strata_raptorlake_rs}"
ENABLE_RUST="${STRATA_ENABLE_RUST:-0}"
CUDA_HOME="${CUDA_HOME:-/usr/local/cuda-12.8}"
PGO_GEN_DIR="${STRATA_PGO_GEN_DIR:-}"
PGO_USE_DIR="${STRATA_PGO_USE_DIR:-}"
# Keep global --use_fast_math OFF by default to preserve FP8 NaN guards and long-context softmax/GDN stability.
CUDA_FAST_MATH="${STRATA_CUDA_FAST_MATH:-0}"
BUILD_JOBS="${STRATA_BUILD_JOBS:-$(nproc)}"
EXPECT_TAG="${STRATA_EXPECT_TAG:-v0.2.34}"
STRICT_TAG="${STRATA_STRICT_TAG:-0}"
APPLY_PATCH=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply-patch) APPLY_PATCH=1; shift ;;
    --pgo-gen) PGO_GEN_DIR="${2:?missing dir for --pgo-gen}"; shift 2 ;;
    --pgo-use) PGO_USE_DIR="${2:?missing dir for --pgo-use}"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

case "$CUDA_FAST_MATH" in
  0|1) ;;
  *) echo "ERROR: STRATA_CUDA_FAST_MATH must be 0 or 1 (got: $CUDA_FAST_MATH)" >&2; exit 1 ;;
esac

case "$ENABLE_RUST" in
  0|1) ;;
  *) echo "ERROR: STRATA_ENABLE_RUST must be 0 or 1 (got: $ENABLE_RUST)" >&2; exit 1 ;;
esac

case "$STRICT_TAG" in
  0|1) ;;
  *) echo "ERROR: STRATA_STRICT_TAG must be 0 or 1 (got: $STRICT_TAG)" >&2; exit 1 ;;
esac

case "$GEOMETRY" in
  q4_lite|flash_next) ;;
  *) echo "ERROR: STRATA_GEOMETRY must be q4_lite or flash_next (got: $GEOMETRY)" >&2; exit 1 ;;
esac

if [[ -n "$PGO_GEN_DIR" && -n "$PGO_USE_DIR" ]]; then
  echo "ERROR: --pgo-gen and --pgo-use are mutually exclusive." >&2
  exit 1
fi

export PATH="${HOME}/.cargo/bin:${CUDA_HOME}/bin:${PATH}"
export LD_LIBRARY_PATH="${CUDA_HOME}/lib64:${LD_LIBRARY_PATH:-}"

if [[ ! -d "$REPO_DIR" ]]; then
  echo "ERROR: Strata source directory not found: $REPO_DIR" >&2
  exit 1
fi

SRC_DESC="$(git -C "$REPO_DIR" describe --tags --always --dirty 2>/dev/null || echo unknown)"
SRC_SHA="$(git -C "$REPO_DIR" rev-parse HEAD 2>/dev/null || echo unknown)"
echo "[StrataTurbo] Source: ${REPO_DIR} (${SRC_DESC}, commit ${SRC_SHA:0:12})"
if [[ -n "$EXPECT_TAG" ]]; then
  if git -C "$REPO_DIR" rev-parse -q --verify "refs/tags/${EXPECT_TAG}" >/dev/null 2>&1; then
    EXP_SHA="$(git -C "$REPO_DIR" rev-parse "refs/tags/${EXPECT_TAG}^{commit}")"
    if [[ "$SRC_SHA" != "$EXP_SHA" ]]; then
      echo "[StrataTurbo] WARNING: HEAD (${SRC_SHA:0:12}) does not match tag ${EXPECT_TAG} (${EXP_SHA:0:12})." >&2
      if [[ "$STRICT_TAG" == "1" ]]; then
        echo "ERROR: STRATA_STRICT_TAG=1 set; aborting." >&2
        exit 1
      fi
    fi
  else
    echo "[StrataTurbo] WARNING: Expected tag '${EXPECT_TAG}' not found in ${REPO_DIR}." >&2
    if [[ "$STRICT_TAG" == "1" ]]; then
      echo "ERROR: STRATA_STRICT_TAG=1 set and tag '${EXPECT_TAG}' is missing; aborting." >&2
      exit 1
    fi
  fi
fi

if [[ "$APPLY_PATCH" -eq 1 ]]; then
  if [[ ! -f "$PATCH_FILE" ]]; then
    echo "ERROR: Patch file not found: $PATCH_FILE" >&2
    exit 1
  fi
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

RUST_LIB=""
if [[ "$ENABLE_RUST" == "1" ]]; then
  if [[ ! -d "$RUST_DIR" ]] || [[ ! -d "${RUST_DIR}/src" ]]; then
    echo "ERROR: STRATA_ENABLE_RUST=1 but Rust source directory (${RUST_DIR}/src) not found (uncommitted/missing)." >&2
    exit 1
  fi
  if ! grep -rq "STRATA_RAPTORLAKE_RS_LIB" "${REPO_DIR}/engine/CMakeLists.txt" "${REPO_DIR}/engine/cmake" 2>/dev/null; then
    echo "ERROR: STRATA_ENABLE_RUST=1 but engine CMake does not reference STRATA_RAPTORLAKE_RS_LIB." >&2
    exit 1
  fi
  echo "[StrataTurbo] Building strata_raptorlake_rs (target-cpu=raptorlake)..."
  (
    cd "$RUST_DIR"
    CARGO_ARGS=(build --release)
    if [[ -f Cargo.lock ]]; then CARGO_ARGS+=(--locked); fi
    RUSTFLAGS="-C target-cpu=raptorlake" cargo "${CARGO_ARGS[@]}"
  )
  CARGO_TARGET="${CARGO_TARGET_DIR:-${RUST_DIR}/target}"
  RUST_LIB="${CARGO_TARGET}/release/libstrata_raptorlake_rs.a"
  if [[ ! -f "$RUST_LIB" ]]; then
    echo "ERROR: Expected static library not found: $RUST_LIB" >&2
    exit 1
  fi
fi

CXX_FLAGS="-O3 -march=raptorlake -mtune=raptorlake -fno-semantic-interposition -fomit-frame-pointer"
C_FLAGS="-O3 -march=raptorlake -mtune=raptorlake"
if [[ -n "$PGO_GEN_DIR" ]]; then
  mkdir -p "$PGO_GEN_DIR"
  PGO_GEN_DIR="$(cd "$PGO_GEN_DIR" && pwd)"
  CXX_FLAGS="${CXX_FLAGS} -fprofile-generate=${PGO_GEN_DIR}"
  C_FLAGS="${C_FLAGS} -fprofile-generate=${PGO_GEN_DIR}"
  echo "[StrataTurbo] PGO generate mode -> ${PGO_GEN_DIR}"
elif [[ -n "$PGO_USE_DIR" ]]; then
  if [[ ! -d "$PGO_USE_DIR" ]]; then
    echo "ERROR: PGO profile directory not found: $PGO_USE_DIR" >&2
    exit 1
  fi
  PGO_USE_DIR="$(cd "$PGO_USE_DIR" && pwd)"
  if ! find "$PGO_USE_DIR" -name '*.gcda' -print -quit | grep -q .; then
    echo "ERROR: No .gcda profile files found in: $PGO_USE_DIR" >&2
    exit 1
  fi
  CXX_FLAGS="${CXX_FLAGS} -fprofile-use=${PGO_USE_DIR} -fprofile-correction -Werror=missing-profile"
  C_FLAGS="${C_FLAGS} -fprofile-use=${PGO_USE_DIR} -fprofile-correction -Werror=missing-profile"
  echo "[StrataTurbo] PGO use mode <- ${PGO_USE_DIR}"
fi

CUDA_FLAGS="-Xptxas -O3 --extra-device-vectorization"
if [[ "$CUDA_FAST_MATH" == "1" ]]; then
  echo "[StrataTurbo] WARNING: Global --use_fast_math enabled (verify Needle/quality tests)."
  CUDA_FLAGS="${CUDA_FLAGS} --use_fast_math"
fi

CMAKE_ARGS=(
  -G Ninja
  -S "${REPO_DIR}/engine"
  -B "$BUILD_DIR"
  -DCMAKE_BUILD_TYPE=Release
  -DSTRATA_ENABLE_CUDA=ON
  -DSTRATA_BUILD_TESTS=OFF
  -DSTRATA_NATIVE_EXPERTS=ON
  -DSTRATA_PORTABLE=OFF
  -DSTRATA_Q6K_EXPERTS=ON
  -DSTRATA_GEOMETRY="${GEOMETRY}"
  -DSTRATA_WINDOW_MAX_T="${STRATA_WINDOW_MAX_T:-8}"
  -DCMAKE_CUDA_ARCHITECTURES="89-real"
  -DCMAKE_CUDA_FLAGS="${CUDA_FLAGS}"
  -DCMAKE_CXX_FLAGS="${CXX_FLAGS}"
  -DCMAKE_C_FLAGS="${C_FLAGS}"
)

if [[ -n "$RUST_LIB" ]]; then
  CMAKE_ARGS+=(-DSTRATA_RAPTORLAKE_RS_LIB="${RUST_LIB}")
else
  CMAKE_ARGS+=(-USTRATA_RAPTORLAKE_RS_LIB)
fi

echo "[StrataTurbo] Configuring geometry=${GEOMETRY} -> ${BUILD_DIR} (jobs=${BUILD_JOBS})"
cmake "${CMAKE_ARGS[@]}"
if [[ -n "$RUST_LIB" ]] && ! grep -q "libstrata_raptorlake_rs\.a" "${BUILD_DIR}/build.ninja" 2>/dev/null; then
  echo "ERROR: STRATA_ENABLE_RUST=1 but libstrata_raptorlake_rs.a was not wired into ${BUILD_DIR}/build.ninja." >&2
  exit 1
fi
cmake --build "$BUILD_DIR" --target strata -j "${BUILD_JOBS}"
echo "[StrataTurbo] Built: ${BUILD_DIR}/strata"
ls -lh "${BUILD_DIR}/strata"
"${BUILD_DIR}/strata" --version
