# ytsum

Summarises a YouTube video from its transcript: the most important points, each with a title, 
a short explanation and a timestamped link, followed by a short glossary. The summary is always 
in British English. The length scales with the video: 10% of the transcript's words; `--max-words` 
sets any limit you like instead.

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
  - youtube
  - summary
  - transformers
  - large-language-model
  - word-embedding
  - deep-learning
---

# [Transformers, the tech behind LLMs | Deep Learning Chapter 5](https://youtu.be/wjZofJX0v4M)

3Blue1Brown · 27:14

1. **Transformers generate text by predict-sample-repeat** — [▶ 1:38](https://youtu.be/wjZofJX0v4M?t=98)
   A GPT-style transformer predicts a probability distribution over next tokens, samples one, ...
```

The output is Markdown with [Obsidian properties](https://help.obsidian.md/properties)
(YAML front matter). The keys match Obsidian Web Clipper's, so the notes sit alongside
clipped pages in a vault.

The `tags` include 3–6 **topic keywords**. ytsum keeps every keyword it has used, with
a count, in `${XDG_DATA_HOME:-~/.local/share}/ytsum/keywords.json` (or `--keywords-file`). The most-used
ones are offered to the summariser for reuse, and a new keyword is only created when none fits,
so related videos end up with the same tags. Point
`--keywords-file` into your vault to keep the list with your notes, or edit the file to
merge or remove keywords.

## Requirements

- [`uv`](https://docs.astral.sh/uv/) (runs the script; Python is fetched automatically if needed)
- [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) — keep it up to date (`brew upgrade yt-dlp`)
  - On Linux, distro packages (e.g. `apt install yt-dlp`) are often too old for YouTube and fail with "Requested format is not available". Install a current version with `uv tool install yt-dlp` (upgrade with `uv tool upgrade yt-dlp`).
- [`claude`](https://claude.com/claude-code), the current summariser. Log in before generating summaries.

## Install

```sh
ln -s "$PWD/ytsum.py" ~/.local/bin/ytsum
```

## Usage

```
ytsum URL [--dir DIR] [-n MAX_ITEMS] [--max-words N] [--focus TEXT] [--model MODEL]
          [--transcript-only] [--no-cache] [--keywords-file FILE] [-q] [-v]
```

| Option | Default | Notes |
|---|---|---|
| `-n, --max-items` | 8 | Upper bound on the number of points |
| `--max-words` | 10% of transcript | Total words, glossary included. Default is 10% of the transcript's words, at least 120 and at most 750. A value given here (10 or more) replaces the default and may be above 750 |
| `--focus` | — | Replace the automatic "what matters here" guess, e.g. `--focus "commands used"` |
| `--model` | `sonnet` | Model for the summariser. Currently passed to `claude --model` |
| `--dir` | — | Save to `DIR/<video title>.md` instead of printing; prints the path. Characters that are invalid in filenames or break Obsidian links (`/\:*?"<>\|#^[]`) are removed, spaces are kept, and an existing file is never overwritten (`Title (2).md` instead) |
| `--transcript-only` | | Print the cleaned, timestamped transcript and exit |
| `--no-cache` | | Download the transcript again instead of using the cached copy. Transcripts are cached in `${XDG_CACHE_HOME:-~/.cache}/ytsum/` |
| `--keywords-file` | `${XDG_DATA_HOME:-~/.local/share}/ytsum/keywords.json` | Keywords used so far (with counts), offered for reuse and updated after each successful run |
| `-q, --quiet` | | Hide the progress lines (`Fetching video information…`, …) that are written to stderr; errors still show |
| `-v, --verbose` | | Also show commands and decisions on stderr |

Exit codes: 0 success, 1 failure (the message on stderr says why), 2 invalid command line.

## How it works

1. `yt-dlp -J` fetches metadata (title, duration, chapters, caption list).
2. Prefers English captions (human subs, then original auto captions), followed by the
   same options in the video's own language. It then tries any original auto captions,
   any human subs and finally any remaining auto captions. Machine-translated captions
   come last to favour the original wording.
3. Downloads the track as json3, merges it into ~20–35 s blocks tagged `[t=SECONDS]`.
4. The summariser returns ranked points with timestamps. ytsum validates the response and
   retries once if the response is unusable.
5. The prompt gives the summariser a word target. If the summary exceeds 1.5× that target,
   ytsum can drop lower-ranked points while keeping the top point. It then snaps timestamps
   to transcript block starts and builds the links.

The current integration runs `claude -p --json-schema … --tools ""` in an empty directory.
The prompt treats the transcript as untrusted data.

## Tests

```sh
uv run --with pytest pytest -q tests
```
