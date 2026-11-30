# ytsum plan

Pipeline: `URL → yt-dlp (metadata + json3 captions) → timestamped blocks → claude -p (JSON schema) → validate/trim → numbered list`.

Decisions: single-file Python script run via `uv run --script` (stdlib only); shells out to
`yt-dlp` and `claude`; default model `sonnet`; foreign-language transcripts are summarised
in the `--lang` language (default English); word limit (by default 10% of the transcript, 120–750 words;
`--max-words` overrides it with any value; glossary included). Claude aims for 85% of it;
summaries up to 150% pass as is, longer ones are shortened by Claude, then trimmed to 150%
by the script.

## Milestones

- [x] 1. URL/id parsing, dependency checks, exit codes
- [x] 2. yt-dlp metadata + caption track selection + download; `--transcript-only`
- [x] 3. json3 parsing and blocking (unit-tested on real fixtures)
- [x] 4. `claude` call with JSON schema, validation, one retry
- [x] 5. Word cap (shorten pass, then drop lowest-ranked), timestamp snapping, rendering
- [x] 6. `--focus`, `--format text|md|json`, transcript cache
- [ ] 7. Broader smoke testing (podcast, tutorial, auto-captions-only, no-captions, 3h+ video); prompt tuning
- [ ] 8. Optional: Whisper fallback for videos without captions (`--whisper`)
- [ ] 9. Optional: chunked map-reduce for transcripts over ~150k tokens
