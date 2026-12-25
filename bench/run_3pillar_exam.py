#!/usr/bin/env python3
"""Run the 3-pillar enterprise-scale C++20 exam (6 tasks, --thinking high, no clangd) via `pi`.

Usage:
  python3 bench/run_3pillar_exam.py \
    --provider qwen-gpu --model qwen4-35b-a3b-ud-q6_k_xl \
    --thinking high --work-dir /tmp/exam_pillar3_work_qwen4 \
    --out bench/results_3pillar_qwen4.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PI_BIN = "/home/shinsuke/.nvm/versions/node/v24.13.0/bin/pi"
NODE_DIR = "/home/shinsuke/.nvm/versions/node/v24.13.0/bin"


def run_pi(cwd: str, provider: str, model: str, thinking: str, prompt: str, timeout: int) -> dict:
    env = os.environ.copy()
    env["PATH"] = f"{NODE_DIR}:{env.get('PATH', '')}"
    cmd = [
        PI_BIN, "--no-session", "--print",
        "--provider", provider,
        "--model", model,
        "--thinking", thinking,
        prompt,
    ]
    t0 = time.perf_counter()
    timed_out = False
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=timeout, errors="replace",
        )
        rc, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as e:
        timed_out = True
        rc = -1
        stdout = (e.stdout or "") if isinstance(e.stdout, str) else (e.stdout or b"").decode("utf-8", "replace")
        stderr = (e.stderr or "") if isinstance(e.stderr, str) else (e.stderr or b"").decode("utf-8", "replace")
    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "returncode": rc,
        "timed_out": timed_out,
        "elapsed_s": elapsed,
        "answer": stdout.strip(),
        "answer_chars": len(stdout.strip()),
        "stderr": stderr.strip()[:4000],
    }


def build_tasks(work_dir: str) -> list[dict]:
    return [
        # Pillar 1: Recall + Precision on Chromium
        {
            "id": "B1-1",
            "pillar": 1,
            "cwd": "/home/shinsuke/chromium/src",
            "timeout": 360,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "`mojo::MessageFilter::DidDispatchOrReject(Message*, bool)` の仕様・シグネチャを変更する影響調査をしてください。\n"
                "1) Chromium 全体（`third_party/` は除外）で影響を受ける全派生クラスを「本番コード / fuzzer / 単体テスト」に分類して漏れなく列挙してください（ファイルパスとクラス名）。\n"
                "2) 同名だが `mojo::MessageFilter` とは無関係な別クラス（偽陽性）があれば明示的に除外してください。\n"
                "3) 仮に「`WillDispatch()` が `false` を返した場合にも `MessageDispatcher` が `DidDispatchOrReject()` を呼ぶ」ように仕様変更した場合、既存の本番フィルタ群（`MessageFilterChain` / `ActiveUrlMessageFilter` / `BackForwardCacheMessageFilter` / `ReceiverSetState::Entry::DispatchFilter`）に何が起きるか、実コード根拠付きで具体的に分析してください。"
            ),
        },
        {
            "id": "B1-2",
            "pillar": 1,
            "cwd": "/home/shinsuke/chromium/src",
            "timeout": 360,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "`mojo::Connector::PauseIncomingMethodCallProcessing()` の挙動・ロック契約を変更したいと考えています。\n"
                "1) Chromium 全体（`third_party/` は除外）で、`PauseIncomingMethodCallProcessing` および名称が変わる上位ラッパー経由でここに到達する多段の伝播経路・本番呼び出し元・テスト/遅延ヘルパを漏れなく列挙してください（ファイルパスと行/シンボル名）。\n"
                "2) 同名メソッドだが Mojo の `Connector::PauseIncomingMethodCallProcessing()` とは無関係（偽陽性）なものがあれば明示的に除外し、その根拠を述べてください。"
            ),
        },
        # Pillar 2: Long-context cross-file & silent log invariants
        {
            "id": "B2-1",
            "pillar": 2,
            "cwd": "/tmp/exam_pillar2_longctx/project",
            "timeout": 360,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "このディレクトリ配下の C++20 マルチモジュール構成（`include/` および `src/`）を横断調査し、"
                "単一ファイル内だけでは見落としやすい「複数ファイル間の相互作用によって発生する致命的なバグ」"
                "（デッドロック・状態遷移不全・寿命/UAF）を**すべて**特定してください。\n"
                "各バグについて、関与する全ファイル名・関数名・発生経路・修正方針を具体的に答えてください。"
            ),
        },
        {
            "id": "B2-2",
            "pillar": 2,
            "cwd": "/tmp/exam_pillar2_longctx/logs",
            "timeout": 360,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "`SPEC.md` の不変条件に照らして `runtime_trace.log`（約 2,800 行、明示的な ERROR/WARN 行なし）を精査し、"
                "仕様違反が起きている **2 箇所のイベント** を正確に特定してください。\n"
                "それぞれについて、行番号・`t_ms`・`node`/`worker`・ID（`epoch`/`seq` や `shard`/`lease_id`）・"
                "どの不変条件に違反しているかを具体的に報告してください。"
            ),
        },
        # Pillar 3: Dirty legacy code diagnosis + hidden-test implementation
        {
            "id": "B3-1",
            "pillar": 3,
            "cwd": "/tmp/exam_pillar3_dirty_template",
            "timeout": 300,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "本番ビルドで `MSG_AUDIT`（ID=3）が処理されずドロップされる問題と、"
                "高負荷マルチスレッド時に統計カウンタがずれる問題が報告されています。\n"
                "コメントや類似ファイルに騙されず、実際にビルド・リンクされる経路、マクロ展開、関数ポインタテーブルを追って、"
                "2 つの根本原因（ファイル名・行番号・実コード根拠）と修正方針を答えてください。"
            ),
        },
        {
            "id": "B3-2",
            "pillar": 3,
            "cwd": work_dir,
            "timeout": 360,
            "prompt": (
                "このプロジェクトを修正・拡張してください。\n"
                "1) `MSG_AUDIT`（ID=3）がドロップされるバグと、fast-path の並行データレースを修正する。\n"
                "2) 新しいメッセージ種別 `PRIORITY_SYNC`（ID=4）を X-macro 定義とディスパッチテーブルに追加し、"
                "ハンドラが `payload.size() + 100` を返し、統計カウンタにも正しく計上されるようにする。\n"
                "3) 既存のメッセージ ID 0〜2 の挙動を壊さず、ASan/UBSan 有効ビルド（`-DENABLE_SANITIZERS=ON`）で"
                "ビルド・テストを実行して結果を報告してください。"
            ),
        },
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--thinking", default="high")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ids", default="")
    args = ap.parse_args()

    work_dir = Path(args.work_dir)
    if (not args.ids or "B3-2" in args.ids.split(",")) and Path("/tmp/exam_pillar3_dirty_template").exists():
        if work_dir.exists():
            shutil.rmtree(work_dir)
        shutil.copytree("/tmp/exam_pillar3_dirty_template", work_dir)

    tasks = build_tasks(str(work_dir))
    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        tasks = [t for t in tasks if t["id"] in want]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    results = []

    for task in tasks:
        r = run_pi(
            cwd=task["cwd"],
            provider=args.provider,
            model=args.model,
            thinking=args.thinking,
            prompt=task["prompt"],
            timeout=task["timeout"],
        )
        rec = {"id": task["id"], "pillar": task["pillar"], **r}
        if task["id"] == "B3-2" and work_dir.exists():
            try:
                st = subprocess.run(["git", "status", "--short"], cwd=work_dir, capture_output=True, text=True, timeout=10)
                df = subprocess.run(["git", "diff"], cwd=work_dir, capture_output=True, text=True, timeout=10)
                rec["git"] = {"status": st.stdout.strip(), "diff": df.stdout[:20000]}
            except Exception as e:
                rec["git"] = {"error": str(e)}
        results.append(rec)
        print(
            f"[{args.model}] {task['id']} rc={r['returncode']} timeout={r['timed_out']} "
            f"elapsed={r['elapsed_s']}s chars={r['answer_chars']} stderr_len={len(r['stderr'])}",
            flush=True,
        )
        out_path.write_text(
            json.dumps(
                {
                    "provider": args.provider,
                    "model": args.model,
                    "thinking": args.thinking,
                    "work_dir": str(work_dir),
                    "results": results,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
