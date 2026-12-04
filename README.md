# ytsum

Summarises YouTube transcripts in English, with ranked points, timestamped links,
and a short glossary.

```
$ ytsum --dir ~/Vault/YouTube https://www.youtube.com/watch?v=wjZofJX0v4M
/Users/me/Vault/YouTube/Transformers, the tech behind LLMs Deep Learning Chapter 5.md
```

```markdown
---
title: "Transformers, the tech behind LLMs | Deep Learning Chapter 5"
source: https://www.youtube.com/watch?v=wjZofJX0v4M
author: "3Blue1Brown"
published: 2024-04-01
created: 2026-11-29
duration: "27:14"
video_type: "Explainer / lecture"
tags:
  - "youtube"
  - "summary"
  - "transformers"
  - "large-language-model"
  - "word-embedding"
  - "deep-learning"
---

# [Transformers, the tech behind LLMs | Deep Learning Chapter 5](https://youtu.be/wjZofJX0v4M)

3Blue1Brown · 27:14

1. **Transformers generate text by predict-sample-repeat** — [▶ 1:38](https://youtu.be/wjZofJX0v4M?t=98)
   A GPT-style transformer predicts a probability distribution over next tokens, samples one, ...
```

The Markdown notes use YAML front matter compatible with Obsidian Web Clipper. [Obsidian properties](https://help.obsidian.md/properties)

The summariser reuses topic tags from previous notes where they fit. Use `--keywords-file`
to keep the vocabulary in your vault. Edit the file to merge or remove keywords.

## Requirements

- [`uv`](https://docs.astral.sh/uv/) (runs the script; Python is fetched automatically if needed)
- [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) is needed to download or refresh transcripts. Keep it up to date (`brew upgrade yt-dlp`).
  - On Linux, distro packages (e.g. `apt install yt-dlp`) are often too old for YouTube and fail with "Requested format is not available". Install a current version with `uv tool install yt-dlp` (upgrade with `uv tool upgrade yt-dlp`).
- [`claude`](https://claude.com/claude-code), the current summariser. Log in before generating summaries.

## Install

```sh
ln -s "$PWD/ytsum.py" ~/.local/bin/ytsum
```

## Usage

```sh
ytsum URL [options]
```

| Option | Default | Notes |
|---|---|---|
| `-n, --max-items` | 8 | Requested maximum number of points. ytsum warns if the summariser returns more. The word target governs trimming. |
| `--max-words N` | 10% of transcript words, between 120 and 750 | Word target including the glossary. An explicit `N` can be any integer of at least 10 |
| `--focus TEXT` | — | Prioritise a topic, such as `--focus "commands used"` |
| `--model MODEL` | `sonnet` | Model passed to `claude --model` |
| `--dir DIR` | — | Save as `DIR/<video title>.md` and print the path. Unsafe filename characters are removed. If the file exists, use a name like `Title (2).md` |
| `--transcript-only` | | Print the cleaned, timestamped transcript and exit |
| `--no-cache` | | Refresh the cached transcript in `${XDG_CACHE_HOME:-~/.cache}/ytsum/` |
| `--keywords-file FILE` | `${XDG_DATA_HOME:-~/.local/share}/ytsum/keywords.json` | Keyword counts, updated after each successful summary |
| `-q, --quiet` | | Hide progress messages. Errors still appear on stderr |
| `-v, --verbose` | | Also show commands and decisions on stderr |

Exit codes are 0 for success, 1 for failure, and 2 for argument parsing errors.

## How it works

1. `yt-dlp -J` fetches metadata (title, duration, chapters, caption list).
2. Prefers English captions (human subs, then original auto captions), followed by the
   same options in the video's own language. It then tries any original auto captions,
   any human subs and finally any remaining auto captions. Machine-translated captions
   come last to favour the original wording.
3. Downloads the track as json3, merges it into ~20–35 s blocks tagged `[t=SECONDS]`.
4. The summariser returns ranked points with timestamps. ytsum validates the response and
   retries once if the response is unusable.
5. Above 1.5× the word target, ytsum drops lower-ranked points as needed and keeps the
   top point. Timestamp links use transcript block starts.

The current integration runs `claude -p --json-schema … --tools ""` in an empty directory.
The prompt treats the transcript as untrusted data.

## Tests

```sh
uv run --with pytest pytest -q tests
```
