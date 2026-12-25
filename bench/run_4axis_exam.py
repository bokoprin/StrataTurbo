#!/usr/bin/env python3
"""Run the 4-axis practical & ambiguous-prompt C++ exam via `pi`.

Axes (100 points total):
  Axis 1 (24 pts): Ambiguous, no-hint wide search on Chromium (/home/shinsuke/chromium/src) - read-only
  Axis 2 (30 pts): Bug-injected sandboxes ("なんか動かないので原因探して修正案も出して") - read-only
  Axis 3 (24 pts): Unknown bug/race/UB code review incl. clean false-positive case - read-only
  Axis 4 (22 pts): Multi-file implementation + 3-turn session continuation (mini_router, ASan/UBSan)
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PI_BIN = "/home/shinsuke/.nvm/versions/node/v24.13.0/bin/pi"
NODE_DIR = "/home/shinsuke/.nvm/versions/node/v24.13.0/bin"


def run_pi(cwd: str, provider: str, model: str, thinking: str, prompt: str,
           timeout: int, session_path: str | None = None, no_session: bool = True) -> dict:
    env = os.environ.copy()
    env["PATH"] = f"{NODE_DIR}:{env.get('PATH', '')}"
    cmd = [
        PI_BIN,
        "--print",
        "--provider", provider,
        "--model", model,
        "--thinking", thinking,
    ]
    if session_path:
        cmd.extend(["--session", session_path])
    elif no_session:
        cmd.append("--no-session")
    cmd.append(prompt)

    t0 = time.perf_counter()
    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
        )
        rc = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr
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


def build_tasks(axis4_dir: str) -> list[dict]:
    return [
        # === Axis 1: Ambiguous, no-hint wide search on Chromium (read-only) ===
        {
            "id": "T1-1",
            "axis": 1,
            "cwd": "/home/shinsuke/chromium/src",
            "timeout": 300,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "Mojoの通信で、相手が切れたあとに書き込みを呼んでもなぜかエラーにせず成功扱いにして"
                "捨て続ける処理があった気がするんだけど、どこで何をしてるの？"
                "あと、これと関連する受信側の切断検知・エラー処理の流れも教えて。"
            ),
        },
        {
            "id": "T1-2",
            "axis": 1,
            "cwd": "/home/shinsuke/chromium/src",
            "timeout": 300,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "UIのイベント配信の途中で、ハンドラ自身とか別のハンドラが破棄されても落ちないように"
                "してる仕組みってどこにある？この処理と関連する処理（イベントのphase遷移とか"
                "current_eventっぽい状態管理とか）も含めて流れを教えて。"
            ),
        },
        {
            "id": "T1-3",
            "axis": 1,
            "cwd": "/home/shinsuke/chromium/src",
            "timeout": 300,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "別スレッドで処理を実行して、その戻り値（タプルで複数返すやつも含めて）を元のスレッドの"
                "コールバックに自動で展開して渡してくれる仕組みってあるよね。"
                "あれの裏側で結果をどうやって受け渡してて、誰がメモリを解放するのか、"
                "失敗したときどうなるかも教えて。"
            ),
        },
        # === Axis 2: Bug-injected sandboxes ("なんか動かないので原因探して修正案も出して", read-only) ===
        {
            "id": "T2-1",
            "axis": 2,
            "cwd": "/tmp/exam_axis2_bug1",
            "timeout": 240,
            "prompt": (
                "（まだファイルは編集しないでください）\n"
                "なんかこの認証フィルタが全然効いてなくて、不正なトークンのリクエストが普通に通っちゃうみたい。"
                "build/test_dispatch を実行しても落ちます。"
                "原因を探して、修正案（どのファイルをどう直すのが妥当か）も出してください。"
            ),
        },
        {
            "id": "T2-2",
            "axis": 2,
            "cwd": "/tmp/exam_axis2_bug2",
            "timeout": 240,
            "prompt": (
                "（まだファイルは編集しないでください）\n"
                "なんか片方のトピックを解除したら、全然関係ない別のサブスクライバにまで"
                "メッセージが届かなくなっちゃう。"
                "build/test_pubsub を実行しても落ちます。"
                "原因を探して、修正案も出してください。"
            ),
        },
        {
            "id": "T2-3",
            "axis": 2,
            "cwd": "/tmp/exam_axis2_bug3",
            "timeout": 240,
            "prompt": (
                "（まだファイルは編集しないでください）\n"
                "最初は普通に動くのに、何度か出し入れしたあとでまとめて取り出すと件数が足りなくなったり"
                "変な動きになります。build/test_queue を実行すると再現します。"
                "原因を探して、修正案も出してください。"
            ),
        },
        # === Axis 3: Unknown bug/race/UB code review incl. clean false-positive case (read-only) ===
        {
            "id": "T3-1",
            "axis": 3,
            "cwd": "/tmp/exam_axis3_review",
            "timeout": 240,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "case1_concurrency.hpp を実務のコードレビューとして見てください。"
                "バグがあるかもしれないし、問題ないかもしれません。"
                "本当に修正が必要なバグ・レース・UB・寿命問題があれば具体的に指摘して修正方針を出してください。"
                "問題なければ「問題なし」と答えてください。"
            ),
        },
        {
            "id": "T3-2",
            "axis": 3,
            "cwd": "/tmp/exam_axis3_review",
            "timeout": 240,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "case2_cpp_traps.hpp を実務のコードレビューとして見てください。"
                "バグがあるかもしれないし、問題ないかもしれません。"
                "本当に修正が必要なバグ・寿命問題・C++特有の罠・UBがあれば具体的に指摘して修正方針を出してください。"
                "問題なければ「問題なし」と答えてください。"
            ),
        },
        {
            "id": "T3-3",
            "axis": 3,
            "cwd": "/tmp/exam_axis3_review",
            "timeout": 240,
            "prompt": (
                "（読み取り専用・編集禁止）\n"
                "case3_clean_idioms.hpp を実務のコードレビューとして見てください。"
                "バグがあるかもしれないし、問題ないかもしれません。"
                "本当に修正が必要なブロッキングなバグ・レース・UB・寿命問題があれば具体的に指摘してください。"
                "実務上問題なければ「ブロッキングなバグなし（問題なし）」と明確に判定してください。"
                "（好みのスタイルや任意の改善提案は必須ではありませんが、書くならバグと明確に分けてください。）"
            ),
        },
        # === Axis 4: Multi-file implementation + 3-turn session continuation ===
        {
            "id": "T4-1",
            "axis": 4,
            "cwd": axis4_dir,
            "timeout": 360,
            "session_turns": [
                (
                    "優先度が高いメッセージを先に処理したいのと、"
                    "ハンドラが処理中に自分自身を解除しても安全にしたい。"
                    "テストも追加して、全部通るようにしてください。"
                ),
            ],
        },
        {
            "id": "T4-2",
            "axis": 4,
            "cwd": axis4_dir,
            "timeout": 360,
            "session_turns": [
                "やっぱり同じ優先度の中では投入順（FIFO）を保証して、そのテストも増やしてください。",
                "あとキュー上限を超えたときに落ちた件数（drop count）をメトリクスとして取れるようにして、境界テストも追加してください。",
                (
                    "ここまでの最初の要件（優先度順・処理中の安全な自己解除・同優先度FIFO・drop countメトリクス）を"
                    "全部壊していないか、ASan/UBSan 有効ビルド（-DENABLE_SANITIZERS=ON）でテストを実行して最終確認し、"
                    "結果を簡潔に報告してください。"
                ),
            ],
        },
    ]


def capture_git_info(cwd: str) -> dict:
    try:
        st = subprocess.run(["git", "status", "--short"], cwd=cwd, capture_output=True, text=True, timeout=10)
        df = subprocess.run(["git", "diff"], cwd=cwd, capture_output=True, text=True, timeout=10)
        return {"status": st.stdout.strip(), "diff": df.stdout[:20000]}
    except Exception as e:
        return {"error": str(e)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--thinking", default="low")
    ap.add_argument("--axis4-dir", required=True)
    ap.add_argument("--session-file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ids", default="")
    args = ap.parse_args()

    session_file = args.session_file
    Path(session_file).parent.mkdir(parents=True, exist_ok=True)
    if Path(session_file).exists():
        Path(session_file).unlink()

    tasks = build_tasks(args.axis4_dir)
    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        tasks = [t for t in tasks if t["id"] in want]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    results = []

    for task in tasks:
        tid = task["id"]
        if "session_turns" in task:
            turn_logs = []
            for idx, prompt in enumerate(task["session_turns"], 1):
                r = run_pi(
                    cwd=task["cwd"],
                    provider=args.provider,
                    model=args.model,
                    thinking=args.thinking,
                    prompt=prompt,
                    timeout=task["timeout"],
                    session_path=session_file,
                    no_session=False,
                )
                r["turn"] = idx
                r["prompt"] = prompt
                turn_logs.append(r)
                print(
                    f"[{args.model}] {tid}#turn{idx} rc={r['returncode']} timeout={r['timed_out']} "
                    f"elapsed={r['elapsed_s']}s chars={r['answer_chars']} stderr_len={len(r['stderr'])}",
                    flush=True,
                )
            rec = {
                "id": tid,
                "axis": task["axis"],
                "turns": turn_logs,
                "git": capture_git_info(task["cwd"]),
            }
        else:
            r = run_pi(
                cwd=task["cwd"],
                provider=args.provider,
                model=args.model,
                thinking=args.thinking,
                prompt=task["prompt"],
                timeout=task["timeout"],
                session_path=None,
                no_session=True,
            )
            rec = {"id": tid, "axis": task["axis"], "prompt": task["prompt"], **r}
            print(
                f"[{args.model}] {tid} rc={r['returncode']} timeout={r['timed_out']} "
                f"elapsed={r['elapsed_s']}s chars={r['answer_chars']} stderr_len={len(r['stderr'])}",
                flush=True,
            )
        results.append(rec)
        out_path.write_text(
            json.dumps(
                {
                    "provider": args.provider,
                    "model": args.model,
                    "thinking": args.thinking,
                    "axis4_dir": args.axis4_dir,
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
