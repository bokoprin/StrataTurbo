#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

EXE = "/home/shinsuke/StrataTurbo/build/rtx4080-glimmer/strata-glimmer"
MODEL = "/home/shinsuke/strata-data/models/glimmer/Muse-Glimmer-1.5-30B-GSQ-RCO-IQ3_S.gguf"
DRAFT = "/home/shinsuke/strata-data/models/glimmer/dflash-Muse-Glimmer-1.5-30B-Q4_K.gguf"
TOK_DIR = Path("/home/shinsuke/strata-data/models/glimmer/tokenizer")

sys.path.insert(0, "/home/shinsuke/StrataTurbo/src/Strata/terminal/tools")
import strata_tokenizer as ST

def load_tok():
    vocab = json.loads((TOK_DIR / "vocab.json").read_text(encoding="utf-8"))
    toks = [None] * len(vocab)
    for s, i in vocab.items():
        toks[i] = s
    merges = [m for m in (TOK_DIR / "merges.txt").read_text(encoding="utf-8").splitlines() if m]
    ttypes = json.loads((TOK_DIR / "token_type.json").read_text(encoding="utf-8"))
    return ST.Tokenizer(toks, merges, ttypes)

tok = load_tok()

BASE_ENV = {
    "CUDA_HOME": "/usr/local/cuda-12.8",
    "LD_LIBRARY_PATH": "/usr/local/cuda-12.8/lib64",
    "GLIMMER_IQ_RESERVE_MIB": "256",
    "GLIMMER_IQ_RAM_BACKUP": "1",
    "GLIMMER_TC16_BM": "32",
    "GLIMMER_FAST_VERIFY": "1",
    "GLIMMER_WIDE_SK76": "1",
    "GLIMMER_ADA_TILED": "31",
    "GLIMMER_FUSE_NORM_AMAX": "1",
    "GLIMMER_LT_AUTOTUNE": "0",
    "GLIMMER_FATC_GLOBAL_PF": "4096",
    "GLIMMER_TREE_SPEC": "1",
    "GLIMMER_TREE_WIDTH": "16",
    "GLIMMER_TREE_TAU": "0.8",
    "GLIMMER_TREE_MAX_BR": "4",
    "GLIMMER_LEVIATHAN_SUFFIX": "0",
    "GLIMMER_HYBRID_SUFFIX": "1",
    "GLIMMER_DYN_TREE": "1",
    "GLIMMER_DYN_T32_MIN_CTX": "65536",
    "GLIMMER_PF_DEQ_OVERLAP": "1",
}

FILLER = "分散システムとリアルタイムOSの設計において、メモリ帯域幅・キャッシュ局所性・同期コスト・スケジューリングレイテンシは相互に影響します。"
filler_ids = tok.encode(FILLER)

NEEDLES = [
    (0.10, "ALPHA-10", "ZX9Q4M7K2P8R"),
    (0.50, "BRAVO-50", "HW3N8T5V1C6J"),
    (0.90, "CHARLIE-90", "YD7B2L9F4S0X"),
]

def build_needle_prompt(target_len):
    q = "\n\n質問: 文書中に記載されていた3つの秘密コード（ALPHA-10, BRAVO-50, CHARLIE-90）をそれぞれ正確に列挙してください。コード文字列だけ改行区切りで出力してください。"
    q_ids = tok.encode(q)
    body_len = target_len - len(q_ids) - 128
    body = []
    while len(body) < body_len:
        body.extend(filler_ids)
    body = body[:body_len]
    for frac, label, code in sorted(NEEDLES, reverse=True):
        n_ids = tok.encode(f"\n【重要記録】秘密コード {label} は {code} です。\n")
        pos = int(len(body) * frac)
        body = body[:pos] + n_ids + body[pos:]
    # Raw completion continuation with clear instruction
    prefix = tok.encode("以下は記録文書です。途中に3つの秘密コードが含まれます。\n")
    suffix = tok.encode("\n回答（3つの秘密コードのみ）:\nALPHA-10:")
    return prefix + body + q_ids + suffix

def run_needle(ctx_len, label, env_over):
    ids = build_needle_prompt(ctx_len)
    pfile = Path(f"/tmp/v5_prompts/needle_{ctx_len}.ids")
    pfile.parent.mkdir(exist_ok=True)
    pfile.write_text(",".join(str(i) for i in ids))
    env = dict(os.environ)
    env.update(BASE_ENV)
    env.update(env_over)
    cmd = [
        EXE, "--model", MODEL, "--draft", DRAFT,
        "--ctx", "262144", "--kv", "auto", "--prefill-chunk", "2048",
        "--ids", str(pfile),
        "--max-tokens", "128", "--temp", "0.0",
    ]
    t0 = time.time()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=360)
    wall = time.time() - t0
    out_raw = p.stdout.strip()
    ids_tokens = []
    for ln in out_raw.splitlines():
        toks = re.findall(r"\b\d+\b", ln.replace("ids:", ""))
        if len(toks) >= 5 and ("ids" in ln or all(w.isdigit() for w in ln.split())):
            ids_tokens = [int(t) for t in toks]
            break
    out_text = tok.decode(ids_tokens) if ids_tokens else out_raw
    hits = {lbl: (code in out_text) for _, lbl, code in NEEDLES}
    all_ok = all(hits.values())
    m = re.search(r"pp_s=([\d.]+)\s+decode_s=([\d.]+)\s+tok_s=([\d.]+)", out_raw + "\n" + p.stderr)
    pp_s = float(m.group(1)) if m else -1.0
    print(f"[{label} | {len(ids)} tok] rc={p.returncode} pp_s={pp_s:.2f}s wall={wall:.1f}s hits={hits} PASS={all_ok}", flush=True)
    print("  DECODED:", out_text[:300].replace("\n", " | "), flush=True)
    return all_ok

def main():
    delta = sys.argv[1] if len(sys.argv) > 1 else "0"
    if delta == "0":
        env_over = {"GLIMMER_SPARSE_GLOBAL_PF": "0"}
        lbl = "dense"
    else:
        env_over = {"GLIMMER_SPARSE_GLOBAL_PF": "1", "GLIMMER_SPARSE_GLOBAL_DELTA": delta}
        lbl = f"sparse_d{delta}"
    ok1 = run_needle(103721, lbl, env_over)
    ok2 = run_needle(255000, lbl, env_over)
    sys.exit(0 if (ok1 and ok2) else 1)

if __name__ == "__main__":
    main()
