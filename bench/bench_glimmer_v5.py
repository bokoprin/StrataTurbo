#!/usr/bin/env python3
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

EXE = "/home/shinsuke/StrataTurbo/build/rtx4080-glimmer/strata-glimmer"
MODEL = "/home/shinsuke/strata-data/models/glimmer/Muse-Glimmer-1.5-30B-GSQ-RCO-IQ3_S.gguf"
DRAFT = "/home/shinsuke/strata-data/models/glimmer/dflash-Muse-Glimmer-1.5-30B-Q4_K.gguf"
TOK_DIR = Path("/home/shinsuke/strata-data/models/glimmer/tokenizer")
OUT_JSON = Path("/home/shinsuke/StrataTurbo/bench/glimmer_turbo_v5_results.json")

sys.path.insert(0, "/home/shinsuke/StrataTurbo/src/Strata/terminal/tools")
sys.path.insert(0, "/home/shinsuke/StrataTurbo/src/Strata/terminal")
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
}

V4_OFF = {
    "GLIMMER_HYBRID_SUFFIX": "0",
    "GLIMMER_DYN_TREE": "0",
    "GLIMMER_DYN_T32_MIN_CTX": "0",
    "GLIMMER_PF_DEQ_OVERLAP": "0",
    "GLIMMER_SPARSE_GLOBAL_PF": "0",
}

PDIR = Path("/tmp/v5_prompts")
PDIR.mkdir(exist_ok=True)

def save_ids(name, ids):
    p = PDIR / f"{name}.ids"
    p.write_text(",".join(str(i) for i in ids))
    return p, len(ids)

SHORT_JA_TEXT = "日本の四季がソフトウェア開発チームの生産性や開発リズムに与える影響について、簡潔に3つの観点で説明してください。"
CODE_LRU_TEXT = "C++20でスレッドセーフなLRUキャッシュクラス LruCache<K, V> を実装してください。shared_mutex を使い、get / put / erase / size を提供してください。"
CODE_EDIT_TEXT = """以下のC++20コードをそのまま維持しつつ、1) capacity==0 のガード追加、2) erase_if(Pred) メソッドの追加、3) すべてのメソッドを [[nodiscard]] や const 修飾で整理した完全版を出力してください。

#include <list>
#include <unordered_map>
#include <shared_mutex>
#include <optional>
#include <utility>

template <typename K, typename V>
class ThreadSafeLruCache {
public:
    explicit ThreadSafeLruCache(size_t capacity) : capacity_(capacity) {}

    std::optional<V> get(const K& key) {
        std::unique_lock lock(mutex_);
        auto it = map_.find(key);
        if (it == map_.end()) return std::nullopt;
        items_.splice(items_.begin(), items_, it->second);
        return it->second->second;
    }

    void put(const K& key, V value) {
        std::unique_lock lock(mutex_);
        auto it = map_.find(key);
        if (it != map_.end()) {
            it->second->second = std::move(value);
            items_.splice(items_.begin(), items_, it->second);
            return;
        }
        if (items_.size() >= capacity_) {
            map_.erase(items_.back().first);
            items_.pop_back();
        }
        items_.emplace_front(key, std::move(value));
        map_[key] = items_.begin();
    }

    bool erase(const K& key) {
        std::unique_lock lock(mutex_);
        auto it = map_.find(key);
        if (it == map_.end()) return false;
        items_.erase(it->second);
        map_.erase(it);
        return true;
    }

    size_t size() const {
        std::shared_lock lock(mutex_);
        return items_.size();
    }

private:
    size_t capacity_;
    std::list<std::pair<K, V>> items_;
    std::unordered_map<K, typename std::list<std::pair<K, V>>::iterator> map_;
    mutable std::shared_mutex mutex_;
};"""

def enc_raw(text):
    return tok.encode(text)

FILLER = "分散システムとリアルタイムOSの設計において、メモリ帯域幅・キャッシュ局所性・同期コスト・スケジューリングレイテンシは相互に影響します。"
filler_ids = enc_raw(FILLER)

def make_long(target_len, suffix_q="\n以上の文書全体の要点を簡潔に3点でまとめてください。"):
    q_ids = enc_raw(suffix_q)
    body = []
    while len(body) < target_len - len(q_ids):
        body.extend(filler_ids)
    body = body[:target_len - len(q_ids)]
    return body + q_ids

PROMPTS = {
    "short_ja": (save_ids("short_ja", enc_raw(SHORT_JA_TEXT)), 256),
    "code_lru": (save_ids("code_lru", enc_raw(CODE_LRU_TEXT)), 512),
    "code_edit": (save_ids("code_edit", enc_raw(CODE_EDIT_TEXT)), 512),
    "pf_7k": (save_ids("pf_7k", make_long(6954)), 256),
    "pf_28k": (save_ids("pf_28k", make_long(27686)), 128),
    "pf_104k": (save_ids("pf_104k", make_long(103721)), 64),
    "pf_260k": (save_ids("pf_260k", make_long(260000)), 64),
}

def run_one(prompt_key, env_over, pf_chunk=2048, temp=1.0, seed=42, timeout_s=360):
    (pfile, plen), n_gen = PROMPTS[prompt_key]
    env = dict(os.environ)
    env.update(BASE_ENV)
    env.update(env_over)
    cmd = [
        EXE,
        "--model", MODEL,
        "--draft", DRAFT,
        "--ctx", "262144",
        "--kv", "auto",
        "--prefill-chunk", str(pf_chunk),
        "--ids", str(pfile),
        "--max-tokens", str(n_gen),
        "--temp", str(temp),
        "--top-p", "0.95",
        "--top-k", "64",
        "--seed", str(seed),
        "--profile",
    ]
    t0 = time.time()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout_s)
    wall = time.time() - t0
    out = p.stdout + "\n" + p.stderr
    parsed = {}
    m = re.search(r"prompt=(\d+)\s+generated=(\d+)\s+pp_s=([\d.]+)\s+decode_s=([\d.]+)\s+tok_s=([\d.]+)", out)
    if m:
        parsed["prompt"] = int(m.group(1))
        parsed["generated"] = int(m.group(2))
        parsed["pp_s"] = float(m.group(3))
        parsed["pp_tok_s"] = round(parsed["prompt"] / max(1e-6, parsed["pp_s"]), 1)
        parsed["decode_s"] = float(m.group(4))
        parsed["tok_s"] = float(m.group(5))
    mp = re.search(r"\[PROFILE\]\s+rounds=(\d+)\s+avg_draft=([\d.]+)ms\s+avg_target=([\d.]+)ms\s+avg_taps=([\d.]+)ms", out)
    if mp:
        parsed["rounds"] = int(mp.group(1))
        parsed["avg_draft_ms"] = float(mp.group(2))
        parsed["avg_target_ms"] = float(mp.group(3))
        parsed["avg_taps_ms"] = float(mp.group(4))
        parsed["round_ms"] = round(parsed["avg_draft_ms"] + parsed["avg_target_ms"] + parsed["avg_taps_ms"], 2)
        if "generated" in parsed and parsed["rounds"] > 0:
            parsed["tok_per_round"] = round(parsed["generated"] / parsed["rounds"], 3)
    stat_lines = [ln for ln in out.splitlines() if any(k in ln for k in ("prompt=", "sm86_r4_tiled", "evicted", "[PROFILE]", "error", "Error", "CUDA"))]
    return {
        "rc": p.returncode,
        "wall_s": round(wall, 3),
        "pf_chunk": pf_chunk,
        "env_over": env_over,
        "parsed": parsed,
        "stat_lines": stat_lines[-10:],
        "stderr_tail": p.stderr.splitlines()[-10:],
    }

def run_cfg(name, prompt_key, env_over, reps=1, pf_chunk=2048):
    runs = []
    for r in range(reps):
        res = run_one(prompt_key, env_over, pf_chunk=pf_chunk, seed=42 + r)
        runs.append(res)
        p = res["parsed"]
        print(
            f"[{name} | {prompt_key} #{r+1}] rc={res['rc']} "
            f"pp={p.get('pp_tok_s')} tok/s ({p.get('pp_s')}s) "
            f"dec={p.get('tok_s')} tok/s t/r={p.get('tok_per_round')} "
            f"tgt={p.get('avg_target_ms')}ms dft={p.get('avg_draft_ms')}ms",
            flush=True,
        )
        if res["rc"] != 0:
            print("  ERR:", res["stderr_tail"][-3:], flush=True)
    toks = [x["parsed"]["tok_s"] for x in runs if "tok_s" in x["parsed"]]
    pps = [x["parsed"]["pp_tok_s"] for x in runs if "pp_tok_s" in x["parsed"]]
    return {
        "runs": runs,
        "median_tok_s": round(statistics.median(toks), 2) if toks else None,
        "median_pp_tok_s": round(statistics.median(pps), 1) if pps else None,
    }

def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    results = {
        "version": "v5",
        "prompts": {k: v[0][1] for k, v in PROMPTS.items()},
        "decode_ab": {},
        "prefill_ab": {},
        "long_ab": {},
    }
    if mode in ("all", "decode"):
        decode_cfgs = {
            "v4_base": {**V4_OFF},
            "d1_hybrid_suffix": {**V4_OFF, "GLIMMER_HYBRID_SUFFIX": "1", "GLIMMER_SUFFIX_MERGE_MAX": "4", "GLIMMER_SUFFIX_SKIP_MIN_CTX": "12"},
            "d1_d2_dyn": {**V4_OFF, "GLIMMER_HYBRID_SUFFIX": "1", "GLIMMER_SUFFIX_MERGE_MAX": "4", "GLIMMER_SUFFIX_SKIP_MIN_CTX": "12", "GLIMMER_DYN_TREE": "1", "GLIMMER_DYN_T32_MIN_CTX": "65536"},
        }
        for cname, cenv in decode_cfgs.items():
            results["decode_ab"][cname] = {}
            for pk in ("short_ja", "code_lru", "code_edit"):
                results["decode_ab"][cname][pk] = run_cfg(cname, pk, cenv, reps=3)

    if mode in ("all", "prefill"):
        prefill_cfgs = {
            "v4_base": ({**V4_OFF}, 2048),
            "p1_deq_ov": ({**V4_OFF, "GLIMMER_PF_DEQ_OVERLAP": "1"}, 2048),
            "p1_p2_c3072": ({**V4_OFF, "GLIMMER_PF_DEQ_OVERLAP": "1"}, 3072),
            "p1_p2_c4096": ({**V4_OFF, "GLIMMER_PF_DEQ_OVERLAP": "1"}, 4096),
        }
        for cname, (cenv, chunk) in prefill_cfgs.items():
            results["prefill_ab"][cname] = {}
            for pk in ("short_ja", "pf_7k", "pf_28k"):
                results["prefill_ab"][cname][pk] = run_cfg(cname, pk, cenv, reps=1, pf_chunk=chunk)

    if mode in ("all", "long"):
        long_cfgs = {
            "v4_base": ({**V4_OFF}, 2048),
            "p1_d1_d2": ({**V4_OFF, "GLIMMER_HYBRID_SUFFIX": "1", "GLIMMER_DYN_TREE": "1", "GLIMMER_DYN_T32_MIN_CTX": "65536", "GLIMMER_PF_DEQ_OVERLAP": "1"}, 2048),
            "p1_p3_d6": ({**V4_OFF, "GLIMMER_HYBRID_SUFFIX": "1", "GLIMMER_DYN_TREE": "1", "GLIMMER_DYN_T32_MIN_CTX": "65536", "GLIMMER_PF_DEQ_OVERLAP": "1", "GLIMMER_SPARSE_GLOBAL_PF": "1", "GLIMMER_SPARSE_GLOBAL_DELTA": "6.0"}, 2048),
            "p1_p3_d8": ({**V4_OFF, "GLIMMER_HYBRID_SUFFIX": "1", "GLIMMER_DYN_TREE": "1", "GLIMMER_DYN_T32_MIN_CTX": "65536", "GLIMMER_PF_DEQ_OVERLAP": "1", "GLIMMER_SPARSE_GLOBAL_PF": "1", "GLIMMER_SPARSE_GLOBAL_DELTA": "8.0"}, 2048),
            "p1_p3_d10": ({**V4_OFF, "GLIMMER_HYBRID_SUFFIX": "1", "GLIMMER_DYN_TREE": "1", "GLIMMER_DYN_T32_MIN_CTX": "65536", "GLIMMER_PF_DEQ_OVERLAP": "1", "GLIMMER_SPARSE_GLOBAL_PF": "1", "GLIMMER_SPARSE_GLOBAL_DELTA": "10.0"}, 2048),
        }
        for cname, (cenv, chunk) in long_cfgs.items():
            results["long_ab"][cname] = {}
            for pk in ("pf_104k", "pf_260k"):
                results["long_ab"][cname][pk] = run_cfg(cname, pk, cenv, reps=1, pf_chunk=chunk)

    OUT_JSON.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print("SAVED:", OUT_JSON)

if __name__ == "__main__":
    main()
