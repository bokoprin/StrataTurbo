# StrataTurbo

## Muse Glimmer 1.5 向け StrataTurbo V7

このブランチは Strata v0.2.42（64056e7d70b1a39ab2a69bb5bb33896e881a7bfd）用の累積パッチを提供します。V5やV6のパッチを重ねず、未変更のソースから [既存のビルドスクリプト](scripts/build_glimmer_rtx4080.sh) を実行してください。

```bash
git clone --depth 1 --branch v0.2.42 https://github.com/Niko1221/Strata.git src/Strata
bash scripts/build_glimmer_rtx4080.sh
```

- [V7 パッチ](patches/v0.2.42-glimmer-rtx4080-turbo.patch) は実機のエンジン eb37a1ec9 相当。適用後の engine/src/glimmer の Git ツリーは 0361e664f4d89ef27e55e98e91edf7f1ae877f67。
- [サービス設定例](configs/final/strata-glimmer.service) は RTX 4080・CUDA 12.8・i9-14900KF 向け。モデル、パス、Python 環境は実行先に合わせます。実測には実機固有の D1 校正テーブル glimmer_d1_calib.tbl を使いました。テーブルは同梱していません。GLIMMER_D1_CALIB_TABLE に既存ファイルを指定し、起動ログで読み込みを確認してください。未指定時は未校正の動作になります。
- 本番設定は GLIMMER_V7_ADAPT_BRANCH=0。IQ3 タイルのロードと FP8 変換を最適化し、投機木の分岐は従来どおりです。実験用の 1 は候補分布が広い場合に浅い枝を増やし、Suffix を保護します。生成系列は変わります。

### RTX 4080 の測定結果

Muse Glimmer 1.5 30B IQ3_S と DFlash Q4_K、ctx 262144、chunk 4096、1スロット、320 W での stdio 実測。8課題 × seed 42・43・44、温度1、top_k 64、top_p 0.95、上限384。各応答の先頭を除く生成数を decode 時間の合計で割りました。

|構成|Decode tok/s|V6と全ID一致|
|---|---:|---:|
|V6|103.72|24/24|
|V7 本番構成|106.51|24/24|
|V7 自動分岐|110.20|0/24|

固定正答8問は各構成で8問正解。自動分岐は seed 42 でV6をわずかに下回り、長文やコードの品質維持は未確認です。7K prefill は V6 3,021、V7 の FP8 変換追加版 3,028 tok/s、104K は V6 2,586、V7 2,587 tok/s でした。104K は各1回で、安定した prefill 改善は確認できていません。電力設定は測定用であり、本番では通常310 Wの温度制御を維持しています。

---

NVIDIA GeForce **RTX 4080 16GB (`sm_89`)** + **Intel Core i9-14900KF (Raptor Lake)** 環境向けに、[Niko1221/Strata](https://github.com/Niko1221/Strata) (`v0.2.34` / engine `0.1.84`) 上で **Qwen4-35B-A3B / Qwen3.8-Flash-Next** を限界まで高速化するための専用パッチ・Rust AVX-VNNI カーネル・PTX 最適化・ビルド＆ベンチマークキットです。

---

## 最新版（Strata `v0.2.29` ＋ Qwen4-35B-A3B UD-Q6_K_XL ＋ DFlash2）

### 主な最適化（`patches/v0.2.29-rtx4080-q4lite-turbo.patch` + `rust/strata_raptorlake_rs`）

1. **Strata `v0.2.29` 追従**: 公式の Qwen4-35B-A3B CUDA DFlash2、wide verify、`sm_89` 向け Tensor Core / GDN 最適化を統合。
2. **Rust + Raptor Lake インラインアセンブリカーネル (`rust/strata_raptorlake_rs`)**:
   - `strata::quant`（`dot_avx2.cpp`）に `Q4_K` / `Q5_K` / `Q6_K` / `Q8_0` の単一行および **4行共有活性化（`x4`）** カーネルを実装（これまで未実装だった `Q5_K` / `Q6_K` `x4` を追加）。
   - `Q8_0` / `Q5_1` には `{vex} vpdpbusd` + `prefetcht0`、スケール付き K-quant（`Q4_K`/`Q5_K`/`Q6_K`）には実測最速の `maddubs+maddwd` を採用し、CPU Expert ミス処理を **71 µs → 64 µs (40.2 GB/s, +11.0%)** へ高速化。
3. **PTX 非キャッシュ UVA ロード & Warp-Ballot CLOCK スイープ (`kv_stream.cu`)**:
   - Host Pinned RAM からの KV ページ転送に L1 非汚染 `ld.global.nc.v4.u32` を使用し、CLOCK スイープを `__ballot_sync` + `__popc` + 分岐なし剰余へ置換。
4. **P/E-Core ガイド CPU プール分割 (`pool.cpp`) & DFlash2 向け PGO 再最適化**:
   - `v0.2.29` + DFlash2 + Rust 構成で 67 個の `.gcda` を再収集し、`window warm-up` を **434 ms → 391 ms (-9.9%)** へ短縮。

### 実測ベンチマーク（`bench/photon_bench.py`, Needle-in-a-Haystack 100% PASS）

| コンテキスト長 | Prefill | Decode（定常） | 備考 |
|---|---:|---:|---|
| **8.7K tokens** | **6,046.8 tok/s** | 106.5 tok/s *(冷)* / **193.2** *(温)* | 初回は Expert Cache ウォームアップ中 |
| **46.7K tokens** | **6,960.4 tok/s** | **207.3 tok/s** | |
| **93.7K tokens** | **6,325.3 tok/s** | **220.3 tok/s** *(最大 321.8)* | Expert Hit ~95% / KV VRAM Hit ~90% |
| **132.2K tokens** | **4,397.5 tok/s** | **249.5 tok/s** | KV Hit **90.02%**（RAM 転送 107.4 MiB） |

### 10問実戦ベンチマーク（`bench/bench_10q.py`, 日本語解説・新規コード生成・長文 Needle 10/10 PASS）

| 問 | 種別 | 入力 tok | 出力 tok | Prefill | Decode |
|---|---|---:|---:|---:|---:|
| **Q1〜Q5** | 短文 5問平均（Rust / CUDA / Python / SQL / 日本語解説） | 47〜56 | 280 | 222.0 tok/s | **160.0 tok/s** *(Q3 CUDA: 196.6)* |
| **Q6〜Q10** | 中〜超長文 5問（4.3K〜98.3K, Needle + 日本語要約） | 4,340〜98,262 | 220 | **最大 7,036.2 tok/s** *(63.3K)* | **163.8 tok/s** *(全10問平均 161.9)* |

---

## 過去実績（Strata `v0.2.21` / Qwen3.8-Flash-Next-UD-IQ3_XXS）

### 最終ベンチマーク結果（Baseline `n=3` vs 最終構成 `n=5` 中央値）

| 指標 | Baseline | **最終構成 (`final_max_opt`)** | 改善率 | 備考 |
|---|---:|---:|---:|---|
| **Decode (`decode_code`)** | 90.40 tok/s | **136.70 tok/s** | **+51.2%** | 最大 **140.5 tok/s** |
| **Decode (`decode_ja`)** | 80.10 tok/s | **113.10 tok/s** | **+41.2%** | 最大 **115.3 tok/s** |
| **Decode (`prefill_mid` 4.2K)** | 73.70 tok/s | **103.10 tok/s** | **+39.9%** | |
| **Decode (`prefill_long` 13K)** | 67.50 tok/s | **103.60 tok/s** | **+53.5%** | |
| **Prefill (`prefill_long` 13K)** | 2,217.80 tok/s | **3,438.30 tok/s** | **+55.0%** | 17.6K時 **3,552.5 tok/s** |
| **Expert Cache (VRAM)** | 3,701 slots (7.08 GiB) | **4,770 slots (9.09 GiB)** | **+28.9%** | ヒット率 60–70% → **74–81%** |
| **16問厳密品質テスト** | — | **15/16〜16/16 PASS** | 劣化なし | 厳格版 (`tail_skip=0`) は 15/16 |
| **連続負荷後の温度** | — | **CPU 48℃ / GPU 54℃** | 安全 | `no_turbo=1` (3.2 GHz) 維持 |

詳細な測定データ・各施策の A/B 比較表は [docs/report.md](docs/report.md) を参照してください。

> **Strata v0.2.21 最終最適構成 (`v0221_final_turbo`, Phase 1 + Phase 2 `STRATA_TURBO_GUIDED=1` P/E Guided パッチ)**:
> 16問厳密品質テスト **16/16 PASS (`median_dec=160.65 tok/s`, 最大 183.5)**, 17.6K ストレス **PASS (`prefill=3593.80 tok/s`)**, `decode_code` **130.00 tok/s**, `decode_ja` **109.50 tok/s**, `prefill_mid` **102.30 / 1641.30 tok/s**, `prefill_long` **99.60 / 3426.30 tok/s** (温間 110.1), CPU **45.0℃** / GPU **52℃**。詳細は [docs/phase2_5_report.md](docs/phase2_5_report.md) を参照。

---

## 主な最適化ポイント

1. **VRAM 再配分 (`--vram-reserve-mib 192 --kv k8v4 --kv-resident 20480`)**
   - 空き VRAM と KV バッファを削減し、Expert Cache を 3,701 → 4,770 スロットへ拡張。
2. **RTX 4080 (`sm_89`) 未適用最適化スタックの有効化**
   - 本家 `engine/src/core/nv_defaults.cpp` で `sm_86`/`sm_120` にのみ適用されていた最適化環境変数（`STRATA_ADAPT_NOWAIT=1`, `STRATA_ADAPT_LAG=2`, `STRATA_L2_PF=1`, `STRATA_HC_UPMIX=1`, `STRATA_CPU_IQ_ALL_EXACT1=1` 等）を適用。
3. **長文 Prefill & CPU プール & ルーティング最適化**
   - `STRATA_NV_CHUNK=1`、`--pool-workers 23 --aux-cpus auto`、`STRATA_POOL_SPIN_US=2000`、`STRATA_ROUTE_TAIL_SKIP=7`（16問厳密品質テストで劣化ゼロを確認済み）。
4. **RTX 4080 + Raptor Lake 専用ネイティブビルド**
   - `CMAKE_CUDA_ARCHITECTURES="89-real"` + `-O3 -march=raptorlake -mtune=raptorlake`（AVX-VNNI 有効）。本家ソースコードは改変せず外部ビルドスクリプトで生成するため、本家アップデートへ容易に追従可能。

---

## ディレクトリ構成

```text
StrataTurbo/
├── bench/
│   ├── run_bench.py         # 自動速度ベンチマーク＋Quality Gate
│   ├── eval_quality.py      # 16問厳密品質テスト（C++/Python実行・推論・JSON・8K日本語）
│   └── results/             # 全検証条件の計測結果 JSON
├── configs/
│   ├── baseline/            # 最適化前のプロファイル・systemd unit バックアップ
│   └── final/               # 最終採用プロファイル・systemd unit（APIキーはマスク済み）
├── docs/
│   └── report.md            # 完全検証レポート
└── scripts/
    ├── build_rtx4080.sh     # RTX 4080 (sm_89) + Raptor Lake ネイティブビルド
    ├── update_from_upstream.sh # 本家 Strata アップデート追従＋再ビルド
    ├── apply_config.py      # プロファイル / systemd 設定の安全な切り替え
    ├── rollback_baseline.sh # ベースライン設定への一発ロールバック
    ├── apply_os_tuning.sh   # （任意・要sudo）GPU PL320W / performance governor / HugePages
    └── revert_os_tuning.sh  # OS チューニングの切り戻し
```

---

## 使い方

### 1. RTX 4080 専用ビルド & 本家追従
```bash
git clone --depth 50 https://github.com/Niko1221/Strata.git src/Strata
bash scripts/build_rtx4080.sh

# 本家 Strata のアップデートを取り込んで再ビルドする場合
bash scripts/update_from_upstream.sh
systemctl --user restart strata-llm.service
```

### 2. ベンチマーク・品質テストの実行
API キーは環境変数 `STRATA_API_KEY` で渡してください（コード内にハードコードしていません）：
```bash
export STRATA_API_KEY="your-strata-api-key"
python3 bench/run_bench.py --tag my_test --n 3
python3 bench/eval_quality.py --tag my_qual
```

### 3. 設定のロールバック
```bash
bash scripts/rollback_baseline.sh
```

---

## クレジット & ライセンス

- 本リポジトリは [Niko1221/Strata](https://github.com/Niko1221/Strata) (MIT License) を利用した最適化構成・検証スクリプト集です。
- 本リポジトリのスクリプト・ドキュメントは MIT License の下で公開します。

---

## `v0.2.34` ビルド手順 & パッチ運用メモ

- **標準ビルド（`q4_lite` / `flash_next` で出力ディレクトリを自動分離）**:
  ```bash
  # Qwen4 (q4_lite) -> build/rtx4080-v0234-q4_lite/strata
  bash scripts/build_rtx4080.sh --apply-patch

  # Qwen3.8-Flash (flash_next) -> build/rtx4080-v0234-flash_next/strata
  STRATA_GEOMETRY=flash_next bash scripts/build_rtx4080.sh --apply-patch
  ```
- **Guided タスク分割パッチ (`patches/v0.2.21-pe-guided-pool.patch`)**:
  - `v0.2.21` および `v0.2.34` でクリーン適用を確認済み（ファイル名は初出バージョンを維持）。
  - `STRATA_TURBO_GUIDED=1` は、`STRATA_POOL_DEP=1`（既定 ON）・非静的分割・非 NUMA 構成の `dep_task` においてタスク番号に応じた累積重み傾斜分割（序盤大きく・終盤細かく）を有効にします（P/E コアを直接識別して割り当てるものではありません）。
- **PGO ビルド（任意）**:
  - `--pgo-gen <dir>` で採取した実トラフィックの `.gcda` を `--pgo-use <dir>` に渡します（旧バージョンのプロファイル流用は不可）。

---

## Mistral 5 NemoChonk-Nano-95B（PR #10138 / 公式 BF16+MXFP4 + MTP + Vision）

Strata [PR #10138](https://github.com/Niko1221/Strata/pull/10138) を取り込み、RTX 4080 (16GB) + 64 GiB RAM 環境で公式 `mistralai/NemoChonk-Nano-95B-A7B-Preview`（BF16+MXFP4 + MTP `d=2` + Pixtral Vision）を動作させています。

- **ビルド & テスト**: `bash scripts/build_nemochonk_rtx4080.sh --test`（`nc_unit_test` 全件 PASS）
- **起動**: `bash scripts/run_nemochonk_mxfp4.sh`（または `systemctl --user start strata-nemochonk.service`）
- **実測結果**: 16問厳密品質テスト **15/16 PASS (93.8%)**, 中央値 **58.97 tok/s**（最大 **66.6 tok/s**）, VRAM 空き `439 MiB`, RAM 空き `11 GiB`。詳細は [docs/nemochonk_mxfp4_report.md](docs/nemochonk_mxfp4_report.md) を参照。
