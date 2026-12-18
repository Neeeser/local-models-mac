"""Closed-book TriviaQA check: same 300 questions, thinking off, greedy.

Usage: python3 -I trivia.py <base_url> <model> <questions.jsonl> <label>
Prints the score; writes every answer to trivia-<label>.jsonl.
"""
import json
import re
import string
import sys
import urllib.request

BASE, MODEL, QFILE, LABEL = sys.argv[1:5]


def norm(s: str) -> str:
    s = s.lower()
    s = "".join(ch for ch in s if ch not in set(string.punctuation))
    s = re.sub(r"\b(a|an|the)\b", " ", s)
    return " ".join(s.split())


def ask(q: str) -> str:
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "Answer the trivia question with only the answer, in a few words. No explanation."},
            {"role": "user", "content": q},
        ],
        "max_tokens": 32,
        "temperature": 0,
        "reasoning_effort": "off",
    }
    req = urllib.request.Request(BASE + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)["choices"][0]["message"].get("content") or ""


rows = [json.loads(l) for l in open(QFILE)]
correct = 0
with open(f"trivia-{LABEL}.jsonl", "w") as out:
    for i, r in enumerate(rows, 1):
        ans = ask(r["q"])
        na = f" {norm(ans)} "
        ok = any(f" {a} " in na for a in (norm(x) for x in r["aliases"]) if a)
        correct += ok
        out.write(json.dumps({"q": r["q"], "answer": ans, "ok": ok}) + "\n")
        if i % 50 == 0:
            print(f"{LABEL}: {i} done, {correct} correct", flush=True)
print(f"{LABEL}: {correct}/{len(rows)} = {100 * correct / len(rows):.1f}%")
