"""Plant a fact in the middle of a very long prompt and ask for it back.

Usage: python3 -I longctx.py <base_url> <model> <filler_dir> <chars> [<chars>...]
Prints prompt size, time to first token, decode speed and whether the fact came back.
"""
import json, os, sys, time, urllib.request
BASE, MODEL, DIR = sys.argv[1:4]
def filler(n):
    out, total = [], 0
    for root, _, files in sorted(os.walk(DIR)):
        for f in sorted(files):
            if f.endswith(".py"):
                try: s = open(os.path.join(root, f), encoding="utf-8").read()
                except (UnicodeDecodeError, OSError): continue
                out.append(f"\n# FILE: {f}\n{s}"); total += len(s)
                if total >= n: return "".join(out)[:n]
    return "".join(out)[:n]
for n in map(int, sys.argv[4:]):
    body = filler(n); mid = len(body) // 2
    doc = body[:mid] + "\n# The project mascot is a grey heron named Pemberton-4417.\n" + body[mid:]
    req = {"model": MODEL, "max_tokens": 2000, "reasoning_effort": "low", "stream": True,
           "stream_options": {"include_usage": True},
           "messages": [{"role": "user", "content": doc + "\n\nWhat is the name of the project mascot, exactly as written?"}]}
    t0 = time.time(); first = None; text = []; usage = {}
    r = urllib.request.urlopen(urllib.request.Request(BASE + "/chat/completions", data=json.dumps(req).encode(),
                               headers={"Content-Type": "application/json"}), timeout=7200)
    for raw in r:
        line = raw.decode().strip()
        if not line.startswith("data:") or line == "data: [DONE]": continue
        ev = json.loads(line[5:])
        usage = ev.get("usage") or usage
        for ch in ev.get("choices", []):
            d = ch.get("delta", {}); piece = (d.get("content") or "") + (d.get("reasoning_content") or "")
            if piece and first is None: first = time.time()
            text.append(d.get("content") or "")
    t1 = time.time(); ans = "".join(text)
    pt, ct = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    print(f"prompt {pt:,} tokens | first token after {first - t0:.0f}s ({pt / (first - t0):,.0f} tok/s) | "
          f"decode {ct / max(t1 - first, 1e-6):.0f} tok/s | fact found: {'Pemberton-4417' in ans} | {ans.strip()[:80]!r}", flush=True)
