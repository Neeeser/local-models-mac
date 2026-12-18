"""Speed and long-context test for a local OpenAI-compatible server.

Prints a short table; writes every request's detail to results.jsonl.
Usage: python3 -I bench.py <base_url> <model> <filler_dir> [tests...]
tests: short, long (32K/128K/250K plus cached follow-up and a needle check)
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

BASE, MODEL, FILLER_DIR = sys.argv[1], sys.argv[2], sys.argv[3]
TESTS = sys.argv[4:] or ["short", "long"]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results.jsonl")


def mem_gb() -> str:
    try:
        out = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
        free = [l for l in out.splitlines() if "free percentage" in l][0].split(":")[1].strip()
        swap = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
        used = swap.split("used =")[1].split()[0]
        return f"free {free}, swap used {used}"
    except Exception as exc:  # memory readout is informational only
        return f"n/a ({exc})"


def chat(messages: list[dict], max_tokens: int, effort: str) -> dict:
    body = {
        "model": MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
        "reasoning_effort": effort,
    }
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    first = None
    usage: dict = {}
    text, reasoning = [], []
    with urllib.request.urlopen(req, timeout=3600) as resp:
        for raw in resp:
            line = raw.decode().strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            ev = json.loads(data)
            if ev.get("usage"):
                usage = ev["usage"]
            for ch in ev.get("choices", []):
                d = ch.get("delta", {})
                piece = (d.get("content") or "") + (d.get("reasoning_content") or d.get("reasoning") or "")
                if piece and first is None:
                    first = time.time()
                text.append(d.get("content") or "")
                reasoning.append(d.get("reasoning_content") or d.get("reasoning") or "")
    t1 = time.time()
    out_tok = usage.get("completion_tokens", 0)
    in_tok = usage.get("prompt_tokens", 0)
    ttft = (first or t1) - t0
    decode_s = max(t1 - (first or t1), 1e-6)
    return {
        "prompt_tokens": in_tok,
        "completion_tokens": out_tok,
        "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
        "ttft_s": round(ttft, 2),
        "prefill_tok_s": round(in_tok / ttft, 0) if ttft > 0 else None,
        "decode_tok_s": round(max(out_tok - 1, 0) / decode_s, 1),
        "total_s": round(t1 - t0, 2),
        "answer": "".join(text)[-400:],
    }


def filler(n_chars: int) -> str:
    chunks, total = [], 0
    for root, _, files in sorted(os.walk(FILLER_DIR)):
        for f in sorted(files):
            if not f.endswith(".py"):
                continue
            try:
                s = open(os.path.join(root, f), encoding="utf-8").read()
            except (UnicodeDecodeError, OSError):
                continue
            chunks.append(f"\n# FILE: {f}\n{s}")
            total += len(s)
            if total >= n_chars:
                return "".join(chunks)[:n_chars]
    return "".join(chunks)[:n_chars]


rows = []


def record(name: str, r: dict) -> None:
    r["test"], r["mem"] = name, mem_gb()
    rows.append(r)
    with open(OUT, "a") as fh:
        fh.write(json.dumps(r) + "\n")
    print(f"{name:28} in={r['prompt_tokens']:>7} cached={str(r['cached_tokens']):>7} "
          f"out={r['completion_tokens']:>5} ttft={r['ttft_s']:>7}s prefill={str(r['prefill_tok_s']):>7} "
          f"decode={r['decode_tok_s']:>6} tok/s  {r['mem']}", flush=True)


CODE_Q = "Write a Python function that parses an ISO-8601 duration string like P3DT4H5M into seconds, with tests."
PROSE_Q = "Write a 400-word essay about why lighthouses were built where they were."

if "short" in TESTS:
    chat([{"role": "user", "content": "Say hi."}], 16, "low")  # warm-up
    for effort in ("low", "xhigh"):
        record(f"code, effort {effort}", chat([{"role": "user", "content": CODE_Q}], 1024, effort))
    record("prose, effort low", chat([{"role": "user", "content": PROSE_Q}], 1024, "low"))

if "long" in TESTS:
    needle = "The project mascot is a grey heron named Pemberton-4417."
    for label, chars in (("32K", 110_000), ("128K", 440_000), ("250K", 860_000)):
        body = filler(chars)
        mid = len(body) // 2
        doc = body[:mid] + "\n# " + needle + "\n" + body[mid:]
        msgs = [
            {"role": "system", "content": "You are a code assistant. Answer briefly."},
            {"role": "user", "content": doc + "\n\nWhat is the name of the project mascot, exactly as written? Then name one function defined in the files."},
        ]
        r = chat(msgs, 512, "low")
        r["needle_found"] = "Pemberton-4417" in r["answer"]
        record(f"{label} cold, needle={r['needle_found']}", r)
        msgs2 = msgs + [
            {"role": "assistant", "content": r["answer"]},
            {"role": "user", "content": "Now write a one-line docstring for that function."},
        ]
        record(f"{label} follow-up (cache)", chat(msgs2, 256, "low"))
