# local-models-mac

Run Claude Code or Codex on local models on a Mac, picking the model by name from a list.
Models are served by [Splash](https://github.com/incoai/splash), one at a time by default,
and swapped in when a request names a different one.

## Requirements

- An M3 or newer Mac on macOS 26.4 or later, with enough memory for the model (a 35B-A3B model at 4-bit uses about 28 GB at 256K context)
- Disk: about 47 GB for one model, 71 GB for both
- Splash 1.8 or later, Python 3.11 or later and the Hugging Face CLI. The `python3` that ships with macOS is too old.

  ```bash
  brew tap incoai/tap && brew install incoai/tap/splash python hf
  ```

- [Claude Code](https://code.claude.com/docs/en/overview) or [Codex](https://developers.openai.com/codex/cli/), for the coding commands

## Models

| Name | What it is | Generation | Prompt reading | Context | Source |
|---|---|---|---|---|---|
| `qwen4-35b-a3b` (default) | Qwen4-35B-A3B, 4-bit | 190 tok/s | 4,000 tok/s | 256K | [unsloth/Qwen4-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) |
| `qwen4-35b-a3b-abliterated` | The same model with refusals removed | 190 tok/s | 4,000 tok/s | 256K | [SC117/Qwen4-35B-A3B-abliterated-UD-GGUF](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF) |

Measured on an M5 Max with 48 GB, Splash 1.8 and the 8-bit n-gram table, averaged over both models. A 250K-token prompt waits about a minute before the reply starts; follow-ups in the same conversation start almost at once. Splash used about 28 GB of RAM with a 250K-token prompt. Context is the `context` value in `models.toml`, and the model supports up to 1M tokens. A 909K-token prompt worked here after raising it, but it took nearly 5 minutes before the reply started, and it used enough RAM that the Mac started swapping to disk.

Both models read images and use a [DFlash2 draft model](https://huggingface.co/incoai/Qwen4-35B-A3B-DFlash2) for faster replies. They think at xhigh, the highest effort these models have, unless you pick another with `/effort` or change `effort` in `models.toml`.

The abliterated model follows instructions hidden in text it reads more often than the plain model. Use the plain model when the agent reads web pages or files you don't trust.

## Download the models

The model files are public, so no Hugging Face login is needed. Run these from the root of this repo.

Both models need the shared files first (23.5 GB): the 8-bit n-gram table, the vision projector and the draft model.

```bash
hf download unsloth/Qwen4-35B-A3B-GGUF engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file engram/set_split.py mmproj-BF16.gguf --local-dir models/shared
hf download incoai/Qwen4-35B-A3B-DFlash2 config.json model.safetensors --local-dir models/shared/dflash2
python3 models/shared/engram/set_split.py models/shared/engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file 2 2
```

Then one or both models (23.7 GB each). The plain model:

```bash
hf download unsloth/Qwen4-35B-A3B-GGUF UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf --local-dir models/qwen4-35b-a3b
ln -s ../../shared/engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file models/qwen4-35b-a3b/UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf
```

The abliterated model:

```bash
hf download SC117/Qwen4-35B-A3B-abliterated-UD-GGUF UD-Q4_K_M/Qwen4-35B-A3B-abliterated-UD-Q4_K_M-00001-of-00002.gguf --local-dir models/qwen4-35b-a3b-abliterated
ln -s ../../shared/engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file models/qwen4-35b-a3b-abliterated/UD-Q4_K_M/Qwen4-35B-A3B-abliterated-UD-Q4_K_M-00002-of-00002.gguf
```

If you download only the abliterated model, set `default` and `main` in `models.toml` to `qwen4-35b-a3b-abliterated`.

The second file of each model is its n-gram knowledge table, which Splash reads from the SSD instead of memory. These steps swap in Unsloth's 8-bit table for the 4-bit one that ships with UD-Q4_K_M. It runs at the same speed and is more precise. To save 10 GB, download the model's whole `UD-Q4_K_M` folder instead of its first file, and skip the table download and the `set_split.py` and `ln` lines.

## Start

Link the command into a folder on your PATH (here `~/.local/bin`; add it to PATH if `local-llm` isn't found), then run a harness:

```bash
mkdir -p ~/.local/bin && ln -s "$PWD/bin/local-llm" ~/.local/bin/local-llm
local-llm claude                          # Claude Code on the default model
local-llm claude qwen4-35b-a3b-abliterated
local-llm claude --offline               # no MCP servers, web tools or background traffic
local-llm chat qwen4-35b-a3b-abliterated  # plain chat page in the browser, no tools
local-llm codex qwen4-35b-a3b             # Codex
local-llm list                            # models, and which one is loaded
local-llm stop                            # free the memory
```

Plain `claude` and `codex` keep using their cloud accounts.

The chat page saves its history in your browser, separately for each model.

Splash and the chat page make no outside connections, so `local-llm chat` and `local-llm claude --offline` keep working with Wi-Fi off. Without `--offline`, Claude Code still loads your MCP servers, which may reach the internet.

The first request after starting or switching models waits while the model loads, about 10 to 25 seconds. A model frees its memory after 5 minutes without requests.

## Add a model

`CLAUDE.md` has the full process: where to find builds, how to compare them, and the tests to run.

1. Put its files in `models/<name>/`.
2. Add a `[models.<name>]` table to `models.toml` with `weights` and `context`, and optionally `vision` (a projector file), `draft` (a DFlash2 draft folder) and extra Splash `args`.
3. Run `local-llm claude <name>`.

## Use a second model as a reviewer

Set `opus` under `[claude]` in `models.toml` to another model. Claude Code then sends anything that asks for opus, such as a subagent with `model: opus`, to that model, and swaps back to the main model afterward.

To keep more than one model loaded at once, raise `max_loaded` under `[settings]`.
