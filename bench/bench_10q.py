import json
import os
import time
import urllib.request

API_URL = os.environ.get("STRATA_API_URL", "http://127.0.0.1:18080/v1/chat/completions")
API_KEY = os.environ.get("STRATA_API_KEY", "")
MODEL = os.environ.get("STRATA_MODEL", "qwen4-35b-a3b-ud-q6_k_xl")

CHUNK = """def process_tile_{i}(buf, weights, scale=0.125):
    total = 0.0
    for idx in range(len(buf)):
        v = buf[idx] * weights[idx % len(weights)] * scale
        if v > 0.0:
            total += v
    return total
"""


def make_long(target_tok: int, needle: str, tag: str) -> str:
    n = max(10, target_tok // 50)
    pos = n // 3
    parts = [f"Review this codebase ({tag}).\n\n```python\n"]
    for i in range(n):
        if i == pos:
            parts.append(f'CONFIG_SECRET_ID = "{needle}"  # important marker\n')
        parts.append(CHUNK.format(i=i))
    parts.append(
        "```\n\n1. State the exact value of CONFIG_SECRET_ID.\n"
        "2. Briefly explain what process_tile_0 does in Japanese (3-4 sentences)."
    )
    return "".join(parts)


CASES = [
    ("Q1  短文・Rust実装", "Rustで固定長のSPSCリングバッファをunsafe最小限で実装するコードと設計ポイントを簡潔に書いてください。", 280, None),
    ("Q2  短文・日本語解説", "CPUキャッシュのL1/L2/L3とTLBの違い、およびパフォーマンスに与える影響を日本語で簡潔に解説してください。", 280, None),
    ("Q3  短文・CUDA最適化", "CUDAのWarp Shuffle(__shfl_xor_sync)を使ったReductionの実装例と共有メモリ版との比較を簡潔に書いてください。", 280, None),
    ("Q4  短文・Python非同期", "Pythonのasyncioでよくあるイベントループをブロックしてしまうアンチパターン3つと修正例を挙げてください。", 280, None),
    ("Q5  短文・SQL設計", "PostgreSQLのB-Tree複合インデックスにおける列順の選び方とEXPLAIN ANALYZEで見るべき項目を簡潔に説明してください。", 280, None),
    ("Q6  中文・~4Kコード", make_long(3000, "NEEDLE_Q6_4080_A1", "q6"), 220, "NEEDLE_Q6_4080_A1"),
    ("Q7  中文・~12Kコード", make_long(8500, "NEEDLE_Q7_4080_B2", "q7"), 220, "NEEDLE_Q7_4080_B2"),
    ("Q8  長文・~32Kコード", make_long(22000, "NEEDLE_Q8_4080_C3", "q8"), 220, "NEEDLE_Q8_4080_C3"),
    ("Q9  長文・~64Kコード", make_long(44000, "NEEDLE_Q9_4080_D4", "q9"), 220, "NEEDLE_Q9_4080_D4"),
    ("Q10 超長文・~100K", make_long(68000, "NEEDLE_Q10_4080_E5", "q10"), 220, "NEEDLE_Q10_4080_E5"),
]


def main() -> None:
    results = []
    for name, prompt, max_tok, needle in CASES:
        body = json.dumps({
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tok,
            "temperature": 0.0,
            "reasoning_effort": "low",
            "stream": False,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if API_KEY:
            headers["Authorization"] = f"Bearer {API_KEY}"
        req = urllib.request.Request(API_URL, data=body, headers=headers)
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=600) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        wall = time.perf_counter() - t0
        u = data.get("usage", {})
        tm = data.get("timings", {})
        msg = data["choices"][0]["message"]
        text = (msg.get("content") or "") + "\n" + (msg.get("reasoning_content") or "")
        p_tok = u.get("prompt_tokens", 0)
        c_tok = u.get("completion_tokens", 0)
        p_tps = tm.get("prompt_per_second", 0.0)
        c_tps = tm.get("predicted_per_second", 0.0)
        ok = (needle in text) if needle else (len(text.strip()) > 30)
        results.append((name, p_tok, c_tok, wall, p_tps, c_tps, ok))
        print(
            f"{name:18s} | in={p_tok:6d} out={c_tok:3d} | wall={wall:5.2f}s | prefill={p_tps:7.1f} | decode={c_tps:6.1f} | ok={ok}",
            flush=True,
        )

    short_dec = [r[5] for r in results[:5]]
    long_dec = [r[5] for r in results[5:]]
    print(
        f"\nSUMMARY: short_decode_avg={sum(short_dec)/len(short_dec):.1f} tok/s, "
        f"long_decode_avg={sum(long_dec)/len(long_dec):.1f} tok/s, "
        f"all_decode_avg={sum(short_dec + long_dec)/len(results):.1f} tok/s, "
        f"pass={sum(r[6] for r in results)}/{len(results)}",
        flush=True,
    )


if __name__ == "__main__":
    main()
