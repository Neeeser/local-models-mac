# Maintainer guide

This repo serves local models on a Mac through Splash, with Claude Code, Codex and a browser chat page in front. The README covers using it. This file covers adding or changing a model, so each new model gets the same checks the current ones got.

## How the pieces fit

- `models.toml` lists the models. Each `weights` folder holds a two-file GGUF. The router starts one `splash serve` per model, on `backend_port` plus the model's position in the list.
- `lib/router.py` is the one address clients use. It keeps `max_loaded` models in memory and swaps when a request names another model. It refuses requests whose Host or Origin is not this Mac, because a website using DNS rebinding could otherwise drive the models. `tests/test_router_access.py` covers that check; keep it passing.
- `bin/local-llm` starts the router and launches each client with the settings it needs.
- Model files live in `models/`, which git ignores. The README's download steps must produce exactly the layout `models.toml` points at, and the folders on this Mac must match those steps, so what you test is what other people get.

## Finding a model

The goal is the build closest to the original weights that runs in Splash and fits in memory at the context you want.

- Search Hugging Face by name, sorted by downloads (`hf models ls --search "<name>" --sort downloads`). Read the model cards, and list each candidate's files with `curl https://huggingface.co/api/models/<owner>/<repo>/tree/main?recursive=1`. Read r/LocalLLaMA threads for reports of the build running in Splash or on a Mac. Speed numbers from other people are leads to test, not results.
- Prefer Unsloth's UD quants. Splash's maintainers test against them, and their two-file layout lets you swap the n-gram table.
- Pick the largest quant that fits at your target context. macOS lets the GPU use only part of the RAM (37.44 GiB of 48 GB on this Mac), and that limit decides what fits.
- For an uncensored (abliterated or Heretic) build, rank candidates by KL divergence (KLD) from the original model, then refusal rate, then benchmark retention. Makers measure KLD on different prompt sets, and run conditions alone move it by about 0.015, so small gaps don't separate builds. Prefer a build whose files match the base quant's layout: compare the `lfs.oid` hashes in the tree listing, and download only the files that differ. Look for weaknesses beyond refusals too; the README's warning about injected instructions came from a third-party test on the model's discussion page.
- Check the license, and skip repos with unresolved safety reports.

## Installing into Splash

- `--model` must be an `owner/name` ID; a bare name is refused. The router passes `local/<name>`.
- A model loaded from a local folder has no image input unless `--mmproj` points at the vision projector (`vision` in `models.toml`).
- The DFlash2 draft (`draft`) speeds up generation. The Splash log's "tok/cycle" above 1 shows it working.
- Keep `--strict-thinking` for Qwen4. Without it, the model sometimes ends a turn inside its thinking, with no answer or tool call.
- Leave the KV cache at Splash's int8 default. People reported 4-bit KV caches looping at long context.
- The router always passes `--offline`, so every file must be on disk before a model starts.
- The second GGUF file holds only the n-gram table, which Splash streams from the SSD. Unsloth's quants ship a 4-bit table (about 7.6% error per row against the original); the 8-bit table has about 0.5%. Both models use the 8-bit table because it measured the same speed and costs only disk and about 140 MB of RAM. Stamp a swapped table with Unsloth's `set_split.py <file> 2 2` before linking it as file 2.

## Testing a new model

Run each test on the new model and on the model it replaces, back to back. Generation speed varies by about 20% between runs, and other work on the Mac changes results, so numbers from different days don't compare. Before starting, check memory (`memory_pressure`, `sysctl vm.swapusage`) and load only one model at a time.

1. Load it and ask one question through the router: `local-llm load <name>`.
2. Speed and long context: `python3 -I bench/bench.py http://127.0.0.1:8000/v1 <name> <folder of source code> short long`. It plants a fact in 32K, 128K and 250K-token prompts and checks it comes back. Keep the planted fact harmless; a fake password or secret makes the model refuse, which tests refusal instead of recall.
3. Past the configured context: raise `context`, then run `bench/longctx.py` with larger sizes and watch memory while it runs.
4. Knowledge: `bench/trivia.py` asks 300 TriviaQA questions with thinking off. Build the question file once:

   ```bash
   hf download mandarjoshi/trivia_qa rc.nocontext/validation-00000-of-00001.parquet --repo-type dataset --local-dir bench/triviaqa
   uv run --with pyarrow python -I -c "
   import pyarrow.parquet as pq, json, random
   t = pq.read_table('bench/triviaqa/rc.nocontext/validation-00000-of-00001.parquet').to_pylist()
   random.seed(7)
   with open('bench/trivia300.jsonl', 'w') as f:
       for r in random.sample(t, 300):
           a = r['answer']
           f.write(json.dumps({'q': r['question'], 'aliases': sorted(set(a['normalized_aliases'] + [a['normalized_value']]))}) + '\n')
   "
   ```

   Run it twice per model. At 300 questions, a gap of a few points is noise, so this test catches large regressions and nothing finer. When a test can't detect a difference, report "no difference detected", not "no gain", and don't use it to turn down a change that has a known benefit, such as a more precise table.
5. Images: send a screenshot with known text through the router and check the answer.
6. Real work: run Claude Code and Codex on a few small coding tasks and check the results work.
7. Uncensored builds: one answered prompt is a spot check, not a refusal rate. Give it a large `max_tokens`, because thinking can use up a small one before any answer.
8. After real use, read speeds from `logs/<name>.log`: each "Done" line has the output tokens and tok/s.

Then update the models table in the README with the measured generation speed, prompt reading speed, context and RAM used on this Mac. Write only numbers measured here.

## Settings and why

- `effort = "xhigh"`: quality matters more than speed here. Check a new model's efforts at `/v1/models` on its backend port; Qwen4 has low, high and xhigh, and Splash maps medium to high and max to xhigh.
- `idle_release = "5m"`: a loaded model holds memory that macOS can't swap out, so it frees it after a short pause. The first reply after that waits several seconds while the model reloads.
- `max_loaded = 1`: two 35B models don't fit in 48 GB. In `[claude]`, sonnet and haiku always follow the running model, because Claude Code sends small background requests to haiku constantly and a different model there would swap on every one.
- `context`: 256K by default. The model accepts up to 1M, but long prompts take minutes to read and use more memory.
- Claude Code runs with `CLAUDE_CODE_AUTO_MODE_SERVER=0` (otherwise its permission classifier would run on the local model for every tool call) and with background traffic, telemetry and error reports off. `--offline` also removes MCP servers, which were the only outside connections measured, and web tools. Bash can still reach the network.
- Codex needs the Responses API (`wire_api = "responses"`). Without a model catalog, it caps context at 272K.

## Working on this repo

- Run `python3 -m unittest discover -s tests`. Tests must never load a real model; stub the load call, because a second model server can push the Mac into heavy swap.
- Don't restart the router while a local Claude Code or Codex session is open. A restart unloads the model and drops that session's connection. Settings in `models.toml` take effect when the router next starts.
- Keep the repo small. Leave out test output, personal paths, usernames and machine-specific values.
