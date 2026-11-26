"""Week 40: predict KV-cache memory from the model config, then compare with what Ollama loads;
measure TTFT (prefill) and TPOT (decode) separately from Ollama's own timings."""

import json
import os
import urllib.request

M = "qwen3:4b-instruct-2507-q4_K_M"
U = "http://127.0.0.1:11434"


def post(path, body):
    return json.load(urllib.request.urlopen(urllib.request.Request(
        U + path, json.dumps(body).encode()), timeout=300))


def main():
    info = post("/api/show", {"model": M})["model_info"]
    a = info["general.architecture"]
    layers, kv, emb, heads = (info[f"{a}.block_count"], info[f"{a}.attention.head_count_kv"],
                              info[f"{a}.embedding_length"], info[f"{a}.attention.head_count"])
    head_dim = info.get(f"{a}.attention.key_length", emb // heads)
    ps = json.load(urllib.request.urlopen(U + "/api/ps"))["models"]
    loaded = next((m for m in ps if m["name"] == M), None)
    ctx = loaded["context_length"] if loaded else 4096
    kv_bytes = 2 * layers * kv * head_dim * ctx * 2  # K and V, fp16
    blob = os.path.getsize if False else None
    rows = []
    for n_words in (10, 200, 800):
        r = post("/api/generate", {"model": M, "prompt": "xin chào " * n_words + "\nTóm tắt.",
                                   "stream": False, "options": {"temperature": 0, "seed": 1,
                                                                "num_predict": 64}})
        rows.append({"prompt_tokens": r["prompt_eval_count"],
                     "ttft_ms": round(r["prompt_eval_duration"] / 1e6, 1),
                     "prefill_tok_s": round(r["prompt_eval_count"] /
                                            (r["prompt_eval_duration"] / 1e9), 1),
                     "output_tokens": r["eval_count"],
                     "tpot_ms": round(r["eval_duration"] / 1e6 / max(1, r["eval_count"]), 2),
                     "load_ms": round(r["load_duration"] / 1e6, 1)})
    out = {"model": M, "layers": layers, "kv_heads": kv, "head_dim": head_dim, "ctx": ctx,
           "predicted_kv_mib": round(kv_bytes / 2**20, 1),
           "ollama_size_mib": round(loaded["size"] / 2**20, 1) if loaded else None,
           "ollama_vram_mib": round(loaded["size_vram"] / 2**20, 1) if loaded else None,
           "runs": rows}
    del blob
    json.dump(out, open("labs/inference.json", "w"), indent=1)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
