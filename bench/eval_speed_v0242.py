#!/usr/bin/env python3
"""Measure Prefill & Decode throughput for both Qwen4 35B (strata) and Mistral 5 Nano (strata-nemochonk).

Usage:
  python3 bench/eval_speed_v0242.py --model qwen4-35b-a3b-ud-q6_k_xl --api-key "$KEY" --out bench/speed_v0242_qwen4.json
  python3 bench/eval_speed_v0242.py --model nemochonk-nano-95b-mxfp4 --out bench/speed_v0242_mistral.json --with-64k
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_JA_BLOCK = (
    "以下は組み込みRTOSにおける割り込み遅延・タスク切り替え・優先度継承・メモリプール設計の技術解説メモです。"
    "ハードウェアタイマー割り込みのハンドラでは、動的なヒープ確保やブロッキング同期を避け、固定長リングバッファまたは"
    "ロックフリーSPSCキューへイベントを積んでからISR終了後に遅延プロシージャや高優先度ワーカースレッドを起動します。"
    "優先度逆転が発生する状況では、低優先度タスクがミューテックスを保持している間に中優先度タスクがCPUを占有するため、"
    "優先度継承プロトコルまたは優先度天井プロトコルでブロッキング時間の上界を保証します。"
    "キャッシュライン境界の偽共有を避けるには、スレッドローカルカウンタを64バイト境界に整列させ、"
    "集計時だけアトミックロードやrelaxed加算を用いて帯域競合を抑えます。\n"
)

def make_prompts(with_64k: bool) -> list[dict]:
    prompts = [
        {
            "id": "short_ja",
            "max_tokens": 256,
            "prompt": "C++20のConceptsとrequires節を使って、STLコンテナとそれ以外をコンパイル時に識別する利点を3点、簡潔に説明してください。",
        },
        {
            "id": "code_lru",
            "max_tokens": 512,
            "prompt": (
                "C++20でスレッドセーフなLRUキャッシュ（テンプレートクラス LRUCache<K, V>、get/put/erase、O(1)操作、"
                "std::listとstd::unordered_map、std::mutex使用、例外安全に配慮）を実装してください。コードと簡潔な解説のみ。"
            ),
        },
        {
            "id": "prefill_4k_ja",
            "max_tokens": 256,
            "prompt": (BASE_JA_BLOCK * 32)
            + "\n上記のメモを踏まえ、割り込みハンドラからワーカースレッドへ安全にイベントを渡す際の設計上の注意点を3点だけ簡潔に要約してください。",
        },
        {
            "id": "prefill_16k_ja",
            "max_tokens": 256,
            "prompt": (BASE_JA_BLOCK * 128)
            + "\n上記のメモの途中にあった偽共有（false sharing）対策の要点と、優先度逆転対策の違いをそれぞれ2文以内で簡潔にまとめてください。",
        },
    ]
    if with_64k:
        prompts.append({
            "id": "prefill_64k_ja",
            "max_tokens": 256,
            "prompt": (BASE_JA_BLOCK * 480)
            + "\n上記の大量のメモを読み終えました。ISR内で避けるべき操作と、優先度逆転対策のプロトコル名を2つ、簡潔に挙げてください。",
        })
    return prompts


def run_one(url: str, model: str, api_key: str, item: dict, timeout: int) -> dict:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": item["prompt"]}],
        "max_tokens": item["max_tokens"],
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "reasoning_effort": "none",
    }
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    t0 = time.perf_counter()
    t_first = None
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    usage = None
    timings = None
    finish_reason = None
    error_msg = None

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if body == "[DONE]":
                    break
                try:
                    obj = json.loads(body)
                except json.JSONDecodeError:
                    continue
                if "usage" in obj and obj["usage"]:
                    usage = obj["usage"]
                if "timings" in obj and obj["timings"]:
                    timings = obj["timings"]
                choices = obj.get("choices") or []
                if choices:
                    c0 = choices[0]
                    if c0.get("finish_reason"):
                        finish_reason = c0["finish_reason"]
                    delta = c0.get("delta") or {}
                    txt = delta.get("content") or ""
                    rtxt = delta.get("reasoning_content") or delta.get("reasoning") or ""
                    if (txt or rtxt) and t_first is None:
                        t_first = time.perf_counter()
                    if txt:
                        content_parts.append(txt)
                    if rtxt:
                        reasoning_parts.append(rtxt)
    except Exception as e:
        error_msg = f"{type(e).__name__}: {e}"

    t_end = time.perf_counter()
    total_s = t_end - t0
    ttft_s = (t_first - t0) if t_first is not None else None
    gen_s = (t_end - t_first) if t_first is not None else None

    prompt_tokens = (usage or {}).get("prompt_tokens")
    comp_tokens = (usage or {}).get("completion_tokens")

    pp_tps = None
    tg_tps = None
    if timings:
        pp_tps = timings.get("prompt_per_second")
        tg_tps = timings.get("predicted_per_second")
    if pp_tps is None and prompt_tokens and ttft_s and ttft_s > 0:
        pp_tps = prompt_tokens / ttft_s
    if tg_tps is None and comp_tokens and gen_s and gen_s > 0 and comp_tokens > 1:
        tg_tps = (comp_tokens - 1) / gen_s

    return {
        "id": item["id"],
        "error": error_msg,
        "finish_reason": finish_reason,
        "prompt_chars": len(item["prompt"]),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": comp_tokens,
        "ttft_s": round(ttft_s, 4) if ttft_s is not None else None,
        "gen_s": round(gen_s, 4) if gen_s is not None else None,
        "total_s": round(total_s, 4),
        "prefill_tps": round(pp_tps, 2) if pp_tps is not None else None,
        "decode_tps": round(tg_tps, 2) if tg_tps is not None else None,
        "timings": timings,
        "usage": usage,
        "output_preview": "".join(content_parts)[:240],
        "reasoning_len": sum(len(x) for x in reasoning_parts),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:18080/v1")
    ap.add_argument("--model", required=True)
    ap.add_argument("--api-key", default="dummy")
    ap.add_argument("--with-64k", action="store_true")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    url = args.base_url.rstrip("/") + "/chat/completions"
    prompts = make_prompts(args.with_64k)
    results = []
    for item in prompts:
        r = run_one(url, args.model, args.api_key, item, args.timeout)
        results.append(r)
        print(
            f"[{r['id']}] pt={r['prompt_tokens']} ct={r['completion_tokens']} "
            f"ttft={r['ttft_s']}s pp={r['prefill_tps']} tok/s tg={r['decode_tps']} tok/s "
            f"total={r['total_s']}s err={r['error']}",
            flush=True,
        )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps({"model": args.model, "base_url": args.base_url, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0 if all(r["error"] is None for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
