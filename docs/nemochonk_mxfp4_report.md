# Mistral 5 NemoChonk-Nano-95B (Official BF16+MXFP4 + MTP + Vision) 対応レポート

- **実施日**: 2026-12-18
- **取り込み元**: [Niko1221/Strata PR #10138](https://github.com/Niko1221/Strata/pull/10138) (`feat/nemochonk-nano-95b`, HEAD `baf8bbfc0`, `v0.2.34` ベースへコンフリクトゼロでマージ)
- **対象環境**: `gwol-target` (`192.168.10.20`) / NVIDIA GeForce RTX 4080 16GB (`sm_89`, CUDA 12.8) / Intel Core i9-14900KF / 64 GiB DDR5-4000
- **モデル**:
  - 本体: `mistralai/NemoChonk-Nano-95B-A7B-Preview`（公式 BF16 + MXFP4 safetensors, 63.33 GB）
  - Vision: `ggml-org/NemoChonk-Nano-95B-A7B-Preview-GGUF` (`mmproj-NemoChonk-Nano-95B-A7B-Preview-BF16.gguf`, 3.2 GB)
  - 投機的デコード: 内蔵 MTP (`--mtp 1 --mtp-depth 2`)

---

## 1. ビルド & ユニットテスト検証

専用スクリプト [scripts/build_nemochonk_rtx4080.sh](../scripts/build_nemochonk_rtx4080.sh)（`-DCMAKE_CUDA_ARCHITECTURES="89-real"` + `-O3 -march=raptorlake -mtune=raptorlake`）でスタンドアロンビルド（所要約 24 秒）。既存の Qwen 用 `strata` バイナリとは独立して共存します。

- **`nc_unit_test` (RTX 4080 `sm_89`)**: **ALL UNIT TESTS PASS**
  - `MXFP4 Grouped WMMA TC`: `cos=1.0000000` (`3.84x` speedup)
  - `DSA Indexer WMMA TC`: `mismatch=0` (`2.75x` speedup)
  - `Elastic CUDA VMM`: borrow/return OK
  - ライブ `mmproj` テスト (`STRATA_TEST_MMPROJ`): `56x56 -> 5 vision tokens, dim=3072, nans=0` PASS
- **Python テスト (`tests.test_setup_nemochonk`)**: **23/23 PASS**

---

## 2. 実機起動・メモリ配置・スモークテスト

[scripts/run_nemochonk_mxfp4.sh](../scripts/run_nemochonk_mxfp4.sh) および [configs/final/strata-nemochonk.service](../configs/final/strata-nemochonk.service)（`Conflicts=strata-llm.service` で既存 Qwen サービスと排他運用）で起動：

- **起動時間**: 44 秒（`/health` `status=ok`, `mtp=true`, `mtp_depth=2`, `max_ctx=32768`）
- **VRAM 配置 (`nvidia-smi`: `used=15,505 / free=439 / total=16,376 MiB`；差分約 `432 MiB` はドライバ/GPU 予約領域)**:
  - Dense: `8.45 GiB` / KV+scratch: `0.11 GiB` / MoE Experts: `6.32 GiB`（`2,030 / 14,848` スロット = `13.7%`）
- **Host RAM**: MoE バッキングストア `46.22 GiB` / システム全体 `used=50 GiB`, `available=11〜12 GiB`
- **初回スモークテスト**:
  - テキスト推論: **`47.69 tok/s`**（`vram_hit=53.0%`, `mtp_accept=74.4%`）
  - Vision 画像入力 (`data:image/png;base64,...`): **`45.75 tok/s`**（OOM なし、`mmproj` 正常動作）

---

## 3. 16問厳密品質＆ソースコード解析テスト（`eval_quality.py`）

Qwen と同一の 16 問厳密スイート（C++ コンパイル＆実行 4問 / Python 単体テスト 4問 / 数学・論理 4問 / JSON・日本語8K針探し 4問）を実施しました（結果: [bench/results/nemochonk_mxfp4_qual.json](../bench/results/nemochonk_mxfp4_qual.json)）。

- **総合結果**: **15/16 PASS (93.8%)**, **中央値 Decode `58.97 tok/s`**（最大 **`66.6 tok/s`**）
- **カテゴリ別内訳**:
  - **C++ (4/4 PASS)**: `A1_cpp_lru` 55.6 / `A2_cpp_intervals` **66.6** / `A3_cpp_queue` **65.7** / `A4_cpp_parse` 59.2 tok/s
  - **Python (3/4 PASS)**: `B1_py_dijkstra` 63.0 / `B2_py_toposort` 64.9 / `B3_py_wildcard` 60.6 / `B4_py_expr` FAIL (`assert eval_expr(" (1+(4+5+2)-3)+(6+8) ") == 23`, 66.2 tok/s)
  - **数学・論理 (4/4 PASS)**: `C1_math_mod` 55.9 / `C2_math_bayes` 52.9 / `C3_logic_puzzle` 54.1 / `C4_trace_code` 55.6 tok/s
  - **JSON・日本語8K (4/4 PASS)**: `D1_json_schema` 43.4 / `D2_json_log_extract` 61.5 / `D3_ja_needle_8k` 58.7 / `D4_ja_constrained_summary` 40.0 tok/s
- **テスト後リソース・温度**: VRAM 空き `439 MiB`、RAM 空き `11 GiB`、GPU `38℃`、CPU `74℃`

---

## 4. 運用・切替・再現テストコマンド

```bash
# systemd ユニット配置・反映
cp configs/final/strata-nemochonk.service ~/.config/systemd/user/
systemctl --user daemon-reload

# Mistral 5 NemoChonk へ切替（Conflicts + After により strata-llm.service 停止完了後に起動）
systemctl --user start strata-nemochonk.service

# 既存の Qwen4 へ戻す場合
systemctl --user stop strata-nemochonk.service && systemctl --user start strata-llm.service

# ライブ Vision ユニットテスト & Python テスト再実行
STRATA_TEST_MMPROJ=~/strata-data/models/nemochonk-nano-95b-mxfp4/mmproj-NemoChonk-Nano-95B-A7B-Preview-BF16.gguf \
  ./build/rtx4080-nemochonk/nc_unit_test
PYTHONPATH=src/Strata/terminal python3 -m unittest tests.test_setup_nemochonk -v
```
