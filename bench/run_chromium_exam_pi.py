#!/usr/bin/env python3
"""Run the 20-question Chromium C++ exam via `pi` (with pi-harness enabled).

Usage (from WSL):
  python3 /home/shinsuke_main/StrataTurbo/bench/run_chromium_exam_pi.py \
    --provider qwen-gpu --model qwen4-35b-a3b-ud-q6_k_xl \
    --thinking low --out /home/shinsuke_main/StrataTurbo/bench/results_qwen4_chromium20.json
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exam", default="/home/shinsuke_main/StrataTurbo/bench/chromium_cpp20_exam.json")
    ap.add_argument("--provider", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--thinking", default="low")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--limit", type=int, default=0, help="0 = all questions")
    ap.add_argument("--ids", default="", help="comma-separated subset of IDs e.g. Q01,Q02")
    ap.add_argument("--out", required=True)
    ap.add_argument("--extra-env", action="append", default=[], help="KEY=VAL passed to pi")
    args = ap.parse_args()

    exam = json.loads(Path(args.exam).read_text(encoding="utf-8"))
    cwd = exam["repo_path"]
    questions = exam["questions"]
    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        questions = [q for q in questions if q["id"] in want]
    if args.limit > 0:
        questions = questions[: args.limit]

    env = os.environ.copy()
    env["PATH"] = f"{NODE_DIR}:{env.get('PATH', '')}"
    for kv in args.extra_env:
        if "=" in kv:
            k, v = kv.split("=", 1)
            env[k] = v

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, dict] = {}
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
            for r in old.get("results", []):
                existing[r["id"]] = r
        except Exception:
            pass

    results: list[dict] = []
    for q in questions:
        qid = q["id"]
        prompt = (
            "あなたは読み取り専用のソースコード解析モードです。ファイルの編集は一切行わないでください。\n"
            "必要なファイルをツールで実際に確認し、根拠となるファイルパス・シンボル名・正確な挙動を簡潔かつ網羅的に日本語で回答してください。\n\n"
            f"【{qid} ({q['difficulty']} / {q['category']})】{q['title']}\n"
            f"{q['prompt']}"
        )
        cmd = [
            PI_BIN,
            "--no-session",
            "--print",
            "--provider",
            args.provider,
            "--model",
            args.model,
            "--thinking",
            args.thinking,
            prompt,
        ]
        t0 = time.perf_counter()
        timed_out = False
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=args.timeout,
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
        rec = {
            "id": qid,
            "difficulty": q["difficulty"],
            "category": q["category"],
            "title": q["title"],
            "returncode": rc,
            "timed_out": timed_out,
            "elapsed_s": elapsed,
            "answer": stdout.strip(),
            "answer_chars": len(stdout.strip()),
            "stderr": stderr.strip()[:4000],
        }
        results.append(rec)
        print(
            f"[{args.model}] {qid} rc={rc} timeout={timed_out} elapsed={elapsed}s chars={rec['answer_chars']} "
            f"stderr_len={len(rec['stderr'])}",
            flush=True,
        )
        # Incremental save after every question
        payload = {
            "exam_id": exam["exam_id"],
            "provider": args.provider,
            "model": args.model,
            "thinking": args.thinking,
            "results": results,
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return 0


if __name__ == "__main__":
    sys.exit(main())
