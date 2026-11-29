# ytsum

Summarise a YouTube video from its transcript: the most important points, ranked by
importance, each with a title, a short explanation and a timestamped link. The total is
always 500 words or fewer.

```
$ ytsum https://www.youtube.com/watch?v=wjZofJX0v4M
Transformers, the tech behind LLMs | Deep Learning Chapter 5 — 3Blue1Brown (27:14)

1. Transformers generate text by predict-sample-repeat
   GPT-style transformer predicts a probability distribution over next tokens, samples
   one, appends it, and repeats. ...
   ▶ 1:38  https://youtu.be/wjZofJX0v4M?t=98
...
```

## Requirements

- [`uv`](https://docs.astral.sh/uv/) (runs the script; Python is fetched automatically if needed)
- [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) — keep it up to date (`brew upgrade yt-dlp`)
- [`claude`](https://claude.com/claude-code), logged in

## Install

```sh
ln -s "$PWD/ytsum.py" ~/.local/bin/ytsum
```

## Usage

```
ytsum URL [-n MAX_ITEMS] [--max-words N] [--focus TEXT] [--lang CODE]
          [--model MODEL] [--format text|md|json] [--transcript-only] [--no-cache] [-v]
```

| Option | Default | Notes |
|---|---|---|
| `-n, --max-items` | 8 | Upper bound on the number of points |
| `--max-words` | 500 | Titles + summaries combined; can be lowered, never raised |
| `--focus` | — | Replace the automatic "what matters here" guess, e.g. `--focus "commands used"` |
| `--lang` | `en` | Preferred caption language *and* output language; foreign-language videos are translated |
| `--model` | `sonnet` | Passed to `claude --model` |
| `--format` | `text` | `md` for notes, `json` for scripting |
| `--transcript-only` | | Print the cleaned, timestamped transcript (no `claude` call) |
| `--no-cache` | | Transcripts are cached in `${XDG_CACHE_HOME:-~/.cache}/ytsum/` |

Exit codes: 1 usage, 2 missing dependency, 3 no transcript, 4 bad model output, 5 download failed.

## How it works

1. `yt-dlp -J` fetches metadata (title, duration, chapters, caption list).
2. Picks a caption track: human subs in `--lang` → original-language auto captions →
   human subs in the video's language → … (machine-translated captions are a last resort;
   Claude translates better).
3. Downloads the track as json3, merges it into ~20–35 s blocks tagged `[t=SECONDS]`.
4. `claude -p --json-schema … --tools ""` returns ranked items with `start_seconds`.
   It runs with no tools, in an empty directory, and the transcript is treated as untrusted data.
5. The script enforces the word limit (asks Claude to shorten once, then drops
   lowest-ranked items), snaps timestamps to real block starts, and builds the links.

## Tests

```sh
uv run --with pytest pytest -q tests
```
