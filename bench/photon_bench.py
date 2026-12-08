import json
import os
import sys
import time
import urllib.request

API_URL = os.environ.get("STRATA_API_URL", "http://127.0.0.1:18080/v1/chat/completions")
API_KEY = os.environ.get("STRATA_API_KEY", "")
MODEL = os.environ.get("STRATA_MODEL", "qwen4-35b-a3b-ud-q6_k_xl")
NEEDLE = "STRATA_XYZZY_4080_9472"

CHUNK = """def compute_block_score_{i}(keys, query, scale=0.125):
    acc = 0.0
    for idx in range(len(keys)):
        val = keys[idx] * query[idx % len(query)] * scale
        if val > 0.0:
            acc += val
    return acc
"""


def make_prompt(target_tokens: int, tag: str = "") -> str:
    n_chunks = max(10, target_tokens // 50)
    needle_pos = n_chunks // 3
    parts = [f"Here is a codebase excerpt ({tag}). Read all functions carefully.\n\n```python\n"]
    for i in range(n_chunks):
        if i == needle_pos:
            parts.append(f'PHOTON_NEEDLE_TOKEN = "{NEEDLE}"  # critical config key\n')
        parts.append(CHUNK.format(i=i))
    parts.append(
        "```\n\nQuestion: What is the exact string value of PHOTON_NEEDLE_TOKEN in the code above? "
        "Reply with the exact string only."
    )
    return "".join(parts)


def run_case(target_tokens: int, tag: str = "") -> None:
    prompt = make_prompt(target_tokens, tag)
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 512,
        "temperature": 0.0,
        "reasoning_effort": "low",
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        API_URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_KEY}",
        },
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=600) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    wall = time.perf_counter() - t0
    usage = data.get("usage", {})
    timings = data.get("timings", {})
    msg = data["choices"][0]["message"]
    text = (msg.get("content") or "") + "\n" + (msg.get("reasoning_content") or "")
    hit = NEEDLE in text
    p_tok = usage.get("prompt_tokens", 0)
    c_tok = usage.get("completion_tokens", 0)
    p_ms = timings.get("prompt_ms", 0.0)
    c_ms = timings.get("predicted_ms", 0.0)
    p_tps = timings.get("prompt_per_second", (p_tok / (p_ms / 1000.0)) if p_ms > 0 else 0.0)
    c_tps = timings.get("predicted_per_second", (c_tok / (c_ms / 1000.0)) if c_ms > 0 else 0.0)
    print(
        f"target={target_tokens} prompt_tok={p_tok} gen_tok={c_tok} wall={wall:.2f}s "
        f"prefill={p_tps:.2f} tok/s decode={c_tps:.2f} tok/s needle_hit={hit}",
        flush=True,
    )
    if not hit:
        print("  [MISS] output:", repr(text[:200]), flush=True)


def wait_ready(timeout_s: int = 120) -> None:
    req = urllib.request.Request(
        "http://127.0.0.1:18080/v1/models",
        headers={"Authorization": f"Bearer {API_KEY}"},
    )
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise RuntimeError("Server did not become ready in time")


if __name__ == "__main__":
    wait_ready(150)
    targets = [int(x) for x in sys.argv[1:]] if len(sys.argv) > 1 else [6000, 32000, 64000]
    run_id = int(time.time())
    for idx, t in enumerate(targets):
        run_case(t, f"run_{run_id}_{idx}")
