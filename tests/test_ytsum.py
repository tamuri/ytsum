import json
import re
import sys
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import ytsum  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_ytsum_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


# URL parsing

@pytest.mark.parametrize("url", [
    "wjZofJX0v4M",
    "https://www.youtube.com/watch?v=wjZofJX0v4M",
    "https://www.youtube.com/watch?v=wjZofJX0v4M&t=42s&list=PLabc",
    "youtube.com/watch?v=wjZofJX0v4M",
    "https://m.youtube.com/watch?v=wjZofJX0v4M",
    "https://music.youtube.com/watch?v=wjZofJX0v4M",
    "https://youtu.be/wjZofJX0v4M?si=xyz",
    "https://www.youtube.com/shorts/wjZofJX0v4M",
    "https://www.youtube.com/live/wjZofJX0v4M?feature=share",
    "https://www.youtube.com/embed/wjZofJX0v4M",
])
def test_parse_video_id(url):
    assert ytsum.parse_video_id(url) == "wjZofJX0v4M"


@pytest.mark.parametrize("bad", ["", "hello", "https://vimeo.com/12345", "https://www.youtube.com/@channel"])
def test_parse_video_id_rejects(bad):
    with pytest.raises(ytsum.YtsumError):
        ytsum.parse_video_id(bad)


def test_watch_url_and_fmt_time():
    assert ytsum.watch_url("abc", 0) == "https://youtu.be/abc"
    assert ytsum.watch_url("abc", 372) == "https://youtu.be/abc?t=372"
    assert ytsum.fmt_time(5) == "0:05"
    assert ytsum.fmt_time(372) == "6:12"
    assert ytsum.fmt_time(3725) == "1:02:05"


# Caption track selection

def meta(manual=(), auto=(), language=None):
    return {"subtitles": {k: [] for k in manual},
            "automatic_captions": {k: [] for k in auto},
            "language": language}


def test_prefers_manual_in_video_language():
    assert ytsum.choose_track(meta(["en", "fr"], ["en-orig", "en"], "en")) == ("en", False)


def test_manual_regional_variant():
    assert ytsum.choose_track(meta(["en-GB"], ["en-orig"], "en")) == ("en-GB", False)


def test_prefers_original_asr_over_translated():
    assert ytsum.choose_track(meta([], ["en-orig", "fr", "de"], "en")) == ("en-orig", True)


@pytest.mark.parametrize("video_metadata,expected_track", [
    pytest.param(meta([], ["ar-orig", "en-orig", "ar", "en"]), ("en-orig", True),
                 id="original_english_beats_alphabetical_fallback"),
    pytest.param(meta([], ["ar-orig", "en-orig", "ar", "en"], "ar"), ("en-orig", True),
                 id="original_english_beats_video_language"),
    pytest.param(meta(["en"], ["de-orig", "en"], "de"), ("en", False),
                 id="manual_english_beats_original_german"),
])
def test_english_wins_when_it_exists(video_metadata, expected_track):
    assert ytsum.choose_track(video_metadata) == expected_track


@pytest.mark.parametrize("video_metadata,expected_track", [
    pytest.param(meta([], ["de-orig", "en", "fr"], "de"), ("de-orig", True),
                 id="original_german_beats_translated_english"),
    pytest.param(meta(["de"], ["de-orig", "en"], "de"), ("de", False),
                 id="manual_german_beats_automatic_german"),
    pytest.param(meta([], ["ar-orig", "de-orig", "en"], "de"), ("de-orig", True),
                 id="video_language_beats_alphabetical_fallback"),
])
def test_foreign_video_uses_original_language(video_metadata, expected_track):
    assert ytsum.choose_track(video_metadata) == expected_track


def test_falls_back_to_any_track():
    assert ytsum.choose_track(meta(["fr", "en"], [], "de")) == ("en", False)
    assert ytsum.choose_track(meta([], ["de"], "de")) == ("de", True)


def test_ignores_live_chat_and_handles_none():
    assert ytsum.choose_track(meta(["live_chat"])) is None
    assert ytsum.choose_track({"subtitles": None, "automatic_captions": None}) is None


# Caption parsing and blocking

def test_parse_manual_json3():
    pieces = ytsum.parse_json3(json.loads((FIX / "manual.en.json3").read_text()))
    assert pieces[0] == (0.0, "The initials GPT stand for Generative Pretrained Transformer.")
    assert all(a[0] <= b[0] for a, b in zip(pieces, pieces[1:]))


def test_parse_auto_json3():
    pieces = ytsum.parse_json3(json.loads((FIX / "auto.en-orig.json3").read_text()))
    assert pieces[0][1].startswith("the initials GPT stand for generative")
    assert all(text and "\n" not in text and "  " not in text for _, text in pieces)


def test_parse_strips_tags():
    data = {"events": [{"tStartMs": 1000, "segs": [{"utf8": "[Music]"}]},
                       {"tStartMs": 2000, "segs": [{"utf8": "hello [Applause] world"}]}]}
    assert ytsum.parse_json3(data) == [(2.0, "hello world")]


@pytest.mark.parametrize("name", ["manual.en.json3", "auto.en-orig.json3"])
def test_blocks_reasonable(name):
    pieces = ytsum.parse_json3(json.loads((FIX / name).read_text()))
    blocks = ytsum.make_blocks(pieces)
    starts = [t for t, _ in blocks]
    assert starts[0] == 0
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert all(15 <= g <= 45 for g in gaps), gaps
    assert sum(len(t.split()) for _, t in blocks) == sum(len(t.split()) for _, t in pieces)


# Summariser output

def summariser_response(payload=None, result="", is_error=False):
    return json.dumps({"type": "result", "is_error": is_error, "result": result,
                       "structured_output": payload})


VALID_SUMMARY_RESULT = {"video_type": "explainer", "items": [
    {"title": "Attention shares context", "summary": "Tokens exchange meaning.", "start_seconds": 372},
    {"title": "Embeddings", "summary": "Words become vectors.", "start_seconds": 100},
], "glossary": [
    {"term": "Tokens", "definition": "Small chunks of text the model reads."},
    {"term": "Embeddings", "definition": "Vectors that represent the meaning of tokens."},
], "keywords": []}


def test_parse_summariser_output_returns_summary():
    out = ytsum.parse_summariser_output(summariser_response(VALID_SUMMARY_RESULT))
    assert out["video_type"] == "explainer"
    assert [i["start_seconds"] for i in out["items"]] == [372, 100]
    assert [g["term"] for g in out["glossary"]] == ["Tokens", "Embeddings"]


@pytest.mark.parametrize("bad", [
    "not json",
    summariser_response(VALID_SUMMARY_RESULT, is_error=True),
    summariser_response(None),
    summariser_response(dict(VALID_SUMMARY_RESULT, items=[])),
])
def test_parse_summariser_output_rejects_invalid_response(bad):
    with pytest.raises(ValueError):
        ytsum.parse_summariser_output(bad)


@pytest.mark.parametrize("bad", [
    "[]",
    summariser_response(dict(VALID_SUMMARY_RESULT, items=[dict(VALID_SUMMARY_RESULT["items"][0], start_seconds="372")])),
])
def test_run_summariser_recovers_on_retry(monkeypatch, bad):
    monkeypatch.setattr(ytsum.shutil, "which", lambda tool: "/bin/" + tool)
    run = Mock(side_effect=[
        CompletedProcess("summariser", 0, stdout=bad),
        CompletedProcess("summariser", 0, stdout=summariser_response(VALID_SUMMARY_RESULT)),
    ])
    monkeypatch.setattr(ytsum, "run", run)

    assert ytsum.run_summariser("prompt", "test-model", max_items=2) == VALID_SUMMARY_RESULT
    assert run.call_count == 2


def test_run_summariser_reports_last_error_after_retry(monkeypatch):
    monkeypatch.setattr(ytsum.shutil, "which", lambda tool: "/bin/" + tool)
    run = Mock(side_effect=[
        CompletedProcess("summariser", 0, stdout="[]"),
        CompletedProcess("summariser", 0, stdout=summariser_response(dict(VALID_SUMMARY_RESULT, keywords=[123]))),
    ])
    monkeypatch.setattr(ytsum, "run", run)

    with pytest.raises(ytsum.YtsumError, match=r"summarisation failed: .*structured_output: keywords"):
        ytsum.run_summariser("prompt", "test-model", max_items=2)
    assert run.call_count == 2


def test_run_summariser_reports_missing_claude(monkeypatch):
    monkeypatch.setattr(ytsum.shutil, "which", lambda _: None)
    with pytest.raises(ytsum.YtsumError, match="missing required tool: claude"):
        ytsum.run_summariser("prompt", "test-model", max_items=2)


@pytest.mark.parametrize("payload, field", [
    (None, "summary object"),
    (dict(VALID_SUMMARY_RESULT, video_type=123), "video_type"),
    (dict(VALID_SUMMARY_RESULT, items=[]), "items"),
    (dict(VALID_SUMMARY_RESULT, items=[{"title": "A", "summary": "B", "start_seconds": True}]), "start_seconds"),
    (dict(VALID_SUMMARY_RESULT, glossary=[{"term": "Tokens"}]), "glossary"),
    (dict(VALID_SUMMARY_RESULT, keywords=[123]), "keywords"),
])
def test_validate_summary_result_rejects_invalid_payload(payload, field):
    with pytest.raises(ValueError, match=field):
        ytsum.validate_summary_result(payload)


# Word limit and timestamps

def item(title_words, summary_words, t=0):
    return {"title": " ".join(["t"] * title_words), "summary": " ".join(["s"] * summary_words),
            "start_seconds": t}


def test_trim_summary_within_cutoff():
    items = [item(3, 20), item(3, 20)]
    glossary = [{"term": "t", "definition": "a b c"}]
    assert ytsum.trim_summary(items, 34, glossary) == (items, glossary)


def test_trim_summary_drops_lowest_ranked():
    items = [item(5, 100, 1), item(5, 100, 2), item(5, 100, 3)]
    out, _ = ytsum.trim_summary(items, 160)
    assert [i["start_seconds"] for i in out] == [1, 2]
    assert ytsum.count_words(out) <= 240


@pytest.mark.parametrize("transcript_words,expected", [
    (0, 120), (706, 120), (1200, 120), (1500, 150), (2604, 260), (5274, 527),
    (4000, 400), (7500, 750), (7600, 750), (27000, 750),
])
def test_default_word_limit(transcript_words, expected):
    assert ytsum.default_word_limit(transcript_words) == expected


def test_count_words_includes_glossary():
    assert ytsum.count_words([item(2, 3)], [{"term": "big word", "definition": "one two three"}]) == 10


def test_trim_summary_drops_glossary_terms_of_dropped_items():
    items = [{"title": "Attention", "summary": " ".join(["s"] * 100), "start_seconds": 1},
             {"title": "Logits", "summary": " ".join(["s"] * 100), "start_seconds": 2}]
    glossary = [{"term": "attention", "definition": "d"}, {"term": "logits", "definition": "d"}]
    out, gl = ytsum.trim_summary(items, 100, glossary)
    assert [i["title"] for i in out] == ["Attention"]
    assert [g["term"] for g in gl] == ["attention"]


def test_trim_summary_matches_whole_glossary_terms():
    items = [
        {"title": "Paid work", "summary": "Uses a Neural Network.", "start_seconds": 1},
        {"title": "AI", "summary": "How it can support other tasks.", "start_seconds": 2},
    ]
    glossary = [
        {"term": "AI", "definition": "Artificial intelligence"},
        {"term": "neural network", "definition": "A learning model"},
    ]
    assert ytsum.trim_summary(items, 8, glossary) == (items[:1], glossary[1:])


def test_trim_summary_keeps_next_point_when_dropped_glossary_frees_space():
    items = [
        {"title": "Attention", "summary": "Context", "start_seconds": 1},
        {"title": "Embeddings", "summary": "Vectors", "start_seconds": 2},
        {"title": "Logits", "summary": "Scores", "start_seconds": 3},
    ]
    glossary = [
        {"term": "Embeddings", "definition": "Vector representations"},
        {"term": "Logits", "definition": "Raw scores before normalisation"},
    ]
    assert ytsum.trim_summary(items, 5, glossary) == (items[:2], glossary[:1])


def test_trim_summary_keeps_glossary_of_kept_items():
    items = [item(5, 90)]
    glossary = [{"term": "t", "definition": " ".join(["d"] * 4)} for _ in range(3)]  # 5 words each
    assert ytsum.trim_summary(items, 65, glossary) == (items, glossary)  # over, but nothing to drop


def test_trim_summary_keeps_top_item_whole():
    items = [item(5, 1000)]
    out, _ = ytsum.trim_summary(items, 300)
    assert out == items


def test_snap_timestamp():
    starts = [0, 22, 47, 70]
    assert ytsum.snap_timestamp(47, starts) == 47
    assert ytsum.snap_timestamp(50, starts) == 47
    assert ytsum.snap_timestamp(-5, starts) == 0
    assert ytsum.snap_timestamp(9999, starts) == 70


# Markdown rendering

META = {"id": "wjZofJX0v4M", "title": "Transformers", "channel": "3B1B", "duration": 1634}


def summary_of(meta=META, video_type="", items=(), glossary=(), keywords=()):
    return {"meta": meta, "video_type": video_type, "items": list(items), "glossary": list(glossary),
            "keywords": list(keywords)}


def test_render_md():
    items = VALID_SUMMARY_RESULT["items"][:1]
    meta = dict(META, upload_date="20240401")
    out = ytsum.render_md(summary_of(meta, "explainer", items), "2026-11-29")
    assert out.startswith("---\ntitle: \"Transformers\"\n")
    fm, body = out.split("\n---\n", 1)
    assert "source: https://www.youtube.com/watch?v=wjZofJX0v4M" in fm
    assert 'author: "3B1B"' in fm
    assert "published: 2024-04-01" in fm
    assert "created: 2026-11-29" in fm
    assert 'duration: "27:14"' in fm
    assert 'tags:\n  - "youtube"\n  - "summary"' in fm
    assert "# [Transformers](https://youtu.be/wjZofJX0v4M)" in body
    assert "1. **Attention shares context** — [▶ 6:12](https://youtu.be/wjZofJX0v4M?t=372)\n" \
           "   Tokens exchange meaning." in body
    assert "Glossary" not in body
    assert body.endswith("   Tokens exchange meaning.\n\nWord count: 6\n")


def test_render_md_glossary():
    items = VALID_SUMMARY_RESULT["items"][:1]
    glossary = VALID_SUMMARY_RESULT["glossary"] + [{"term": "snake_case [x]", "definition": "d"}]
    out = ytsum.render_md(summary_of(META, "", items, glossary), "2026-11-29")
    assert out.endswith("## Glossary\n\n"
                        "- **Tokens**: Small chunks of text the model reads.\n"
                        "- **Embeddings**: Vectors that represent the meaning of tokens.\n"
                        "- **snake\\_case \\[x\\]**: d\n"
                        "\nWord count: 25\n")  # 6 in the item + 8 + 8 + 3 in the glossary


def test_render_md_escapes_awkward_titles():
    meta = dict(META, title='Song [Official Video]: "live" #1', upload_date=None)
    out = ytsum.render_md(summary_of(meta), "2026-11-29")
    assert 'title: "Song [Official Video]: \\"live\\" #1"' in out
    assert "published:" not in out and "video_type:" not in out
    assert "# [Song \\[Official Video\\]: \"live\" #1](" in out


# Saving notes

@pytest.mark.parametrize("title,expected", [
    ("Transformers, the tech behind LLMs | Deep Learning Chapter 5",
     "Transformers, the tech behind LLMs Deep Learning Chapter 5"),
    ('What is AI? A/B "testing": <part 1> #shorts [4K] ^*\\', "What is AI AB testing part 1 shorts 4K"),
    ("  ...hidden.  ", "hidden"),
    ("tab\tand\nnewline", "tab and newline"),
    ("Café – naïve ünïcode 日本語", "Café – naïve ünïcode 日本語"),
    ("???", "VIDEOID1234"),
])
def test_safe_filename(title, expected):
    assert ytsum.safe_filename(title, "VIDEOID1234") == expected


def test_safe_filename_truncates_on_utf8_boundary():
    name = ytsum.safe_filename("日本語" * 100, "x")
    assert len(name.encode("utf-8")) <= ytsum.MAX_NAME_BYTES
    name.encode("utf-8").decode("utf-8")  # still valid


def test_save_output_never_overwrites(tmp_path):
    d = tmp_path / "new" / "sub"
    p1 = ytsum.save_output("one", d, "My Video")
    p2 = ytsum.save_output("two", d, "My Video")
    p3 = ytsum.save_output("three", d, "My Video")
    assert [p.name for p in (p1, p2, p3)] == ["My Video.md", "My Video (2).md", "My Video (3).md"]
    assert p1.read_text() == "one" and p3.read_text() == "three"


def test_cli_dir_saves_file(tmp_path, monkeypatch, capsys):
    data = {"meta": dict(META, upload_date="20240401", chapters=[],
                         title="A: B | C?"),
            "track": {"auto": False, "lang": "en"},
            "blocks": [(0, "hello."), (30, "world.")]}
    monkeypatch.setattr(ytsum, "fetch_transcript", lambda *a, **k: data)
    monkeypatch.setattr(ytsum, "run_summariser", lambda *a, **k: VALID_SUMMARY_RESULT)
    assert ytsum.main(["wjZofJX0v4M", "--dir", str(tmp_path)]) == 0
    saved = tmp_path / "A B C.md"
    assert capsys.readouterr().out.strip() == str(saved)
    note = saved.read_text()
    assert note.startswith("---\n")
    assert "[▶ 0:30](https://youtu.be/wjZofJX0v4M?t=30)" in note


# CLI

@pytest.mark.parametrize("options,reason", [
    (["--max-items", "0"], "must be at least 1"),
    (["--max-words", "9"], "must be at least 10"),
    (["--max-words", "many"], "expected an integer"),
    (["--dir", "x", "--transcript-only"], "not allowed with argument --dir"),
])
def test_cli_invalid_options_are_usage_errors(options, reason, capsys):
    with pytest.raises(SystemExit) as e:
        ytsum.main([META["id"], *options])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert err.startswith("usage: ytsum")
    assert reason in err


def test_cli_bad_url_exit_code(capsys):
    assert ytsum.main(["https://example.com"]) == 1
    assert "not a recognisable" in capsys.readouterr().err


def test_cli_missing_yt_dlp_for_uncached_transcript(monkeypatch, capsys):
    monkeypatch.setattr(ytsum.shutil, "which", lambda _: None)
    assert ytsum.main(["wjZofJX0v4M", "--transcript-only"]) == 1
    assert "missing required tool: yt-dlp" in capsys.readouterr().err


def done_stats(err: str) -> tuple[int, int]:
    """(points, words) from the 'Done: ...' progress line."""
    m = re.search(r"Done: (\d+) points?, (\d+) words?", err)
    return int(m[1]), int(m[2])


def test_cli_default_word_limit_scales_with_transcript(monkeypatch, capsys):
    long_items = {"video_type": "talk", "keywords": [], "glossary": [{"term": "x", "definition": " ".join(["d"] * 20)}],
                  "items": [item(5, 60, n) for n in range(6)]}  # 390 words + glossary
    data = {"meta": META,
            "track": {"auto": False, "lang": "en"},
            "blocks": [(0, " ".join(["w"] * 2500))]}
    summarise = Mock(return_value=long_items)
    monkeypatch.setattr(ytsum, "fetch_transcript", lambda *a, **k: data)
    monkeypatch.setattr(ytsum, "run_summariser", summarise)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    assert done_stats(capsys.readouterr().err)[1] <= 375  # 150% of the 250-word limit
    assert "Word budget (titles + summaries + glossary combined): 250 words" in summarise.call_args.args[0]
    assert ytsum.main(["wjZofJX0v4M", "--max-words", "100"]) == 0
    assert done_stats(capsys.readouterr().err)[1] <= 150  # 150% of 100


def test_cli_help_renders(capsys):
    with pytest.raises(SystemExit) as e:
        ytsum.main(["--help"])
    assert e.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "10% of the transcript's words, at least 120; at most 750; a value given here is used as is" in out
    assert "above 150%, ytsum drops lowest-ranked points as needed and keeps the top point" in out


def test_cli_max_words_can_exceed_default_cap(monkeypatch, capsys):
    big = {"video_type": "talk", "keywords": [], "glossary": [], "items": [item(5, 295, n) for n in range(5)]}  # 1,500 words
    data = {"meta": META,
            "track": {"auto": False, "lang": "en"},
            "blocks": [(0, " ".join(["w"] * 30000))]}
    monkeypatch.setattr(ytsum, "fetch_transcript", lambda *a, **k: data)
    monkeypatch.setattr(ytsum, "run_summariser", lambda *a, **k: big)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    assert done_stats(capsys.readouterr().err)[1] <= 1125  # default 750 is capped (150% = 1,125)
    assert ytsum.main(["wjZofJX0v4M", "--max-words", "1200"]) == 0
    assert done_stats(capsys.readouterr().err)[1] == 1500  # within 150% of 1,200: nothing trimmed


# Progress and cache

CACHED_TRANSCRIPT = {
    "meta": dict(META, upload_date=None, chapters=[]),
    "track": {"auto": False, "lang": "en"},
    "blocks": [(0, "hello there."), (30, "general remarks.")],
}


def _stub_cached_run(monkeypatch):
    monkeypatch.setattr(ytsum, "run_summariser", Mock(return_value=VALID_SUMMARY_RESULT))
    cache = ytsum.cache_file_for(CACHED_TRANSCRIPT["meta"]["id"])
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(CACHED_TRANSCRIPT))
    monkeypatch.setattr(ytsum, "fetch_transcript", lambda *a, **k: pytest.fail("should use cache"))


@pytest.fixture
def stub_fresh_run(monkeypatch, tmp_path):
    monkeypatch.setattr(ytsum, "__file__", str(tmp_path / "ytsum.py"))
    info = dict(META, language="en", subtitles={"en": [{"ext": "json3"}]})
    captions = {"events": [
        {"tStartMs": 0, "segs": [{"utf8": "[Music] hello\nthere."}]},
        {"tStartMs": 30_000, "segs": [{"utf8": "general remarks."}]},
    ]}

    def fake_run(cmd):
        assert cmd[0] == "yt-dlp"
        if "-J" in cmd:
            return CompletedProcess(cmd, 0, stdout=json.dumps(info))
        info_path = Path(cmd[cmd.index("--load-info-json") + 1])
        assert json.loads(info_path.read_text()) == info
        output_stem = Path(cmd[cmd.index("-o") + 1])
        output_stem.with_suffix(".en.json3").write_text(json.dumps(captions))
        return CompletedProcess(cmd, 0)

    monkeypatch.setattr(ytsum.shutil, "which", lambda tool: "/bin/" + tool)
    monkeypatch.setattr(ytsum, "run", fake_run)
    summarise = Mock(return_value=VALID_SUMMARY_RESULT)
    monkeypatch.setattr(ytsum, "run_summariser", summarise)
    return summarise


SUMMARISING = f"Summarising ({ytsum.DEFAULT_MODEL}): 4 transcript words, limit 120 words…"


def test_cli_warns_and_writes_summary_when_item_limit_is_exceeded(monkeypatch, capsys):
    monkeypatch.setattr(ytsum, "fetch_transcript", Mock(return_value=CACHED_TRANSCRIPT))
    monkeypatch.setattr(ytsum.shutil, "which", lambda tool: "/bin/" + tool)
    run = Mock(return_value=CompletedProcess(
        "claude", 0, stdout=summariser_response(VALID_SUMMARY_RESULT),
    ))
    monkeypatch.setattr(ytsum, "run", run)

    assert ytsum.main([CACHED_TRANSCRIPT["meta"]["id"], "--max-items", "1", "--quiet"]) == 0
    out, err = capsys.readouterr()
    assert "2. **Embeddings**" in out
    assert err == "Summariser returned 2 points, exceeding the requested maximum of 1.\n"
    run.assert_called_once()


def test_progress_fresh_download(stub_fresh_run, capsys):
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    out, err = capsys.readouterr()
    lines = err.splitlines()
    assert lines[:4] == [
        "Fetching video information…",
        '"Transformers" (27:14)',
        "Downloading transcript (en, human-written)…",
        SUMMARISING,
    ]
    assert lines[-1].startswith("Done: 2 points, 26 words, 2 glossary terms, in ")
    assert "Fetching" not in out
    stub_fresh_run.assert_called_once()
    prompt = stub_fresh_run.call_args.args[0]
    assert "<transcript>\n[t=0] hello there.\n[t=30] general remarks.\n</transcript>" in prompt


@pytest.mark.parametrize("payload,detail", [
    ("not JSON", "Expecting value"),
    ("[]", "expected a video information object"),
    ('{"duration": "unknown"}', "expected a numeric video duration"),
])
def test_cli_reports_invalid_video_information(stub_fresh_run, monkeypatch, capsys, payload, detail):
    run = Mock(return_value=CompletedProcess("yt-dlp", 0, stdout=payload))
    monkeypatch.setattr(ytsum, "run", run)

    assert ytsum.main([META["id"], "--transcript-only", "-q"]) == 1
    out, err = capsys.readouterr()
    assert not out
    assert err.startswith("ytsum: invalid yt-dlp video information:")
    assert detail in err
    run.assert_called_once()


@pytest.mark.parametrize("payload,detail", [
    ("not JSON", "Expecting value"),
    ('{"events": {}}', "expected a list of caption events"),
    ('{"events": [{"tStartMs": NaN, "segs": [{"utf8": "hello"}]}]}',
     "expected a finite caption timestamp"),
])
def test_cli_reports_invalid_captions(stub_fresh_run, monkeypatch, capsys, payload, detail):
    fresh_run = ytsum.run

    def run_with_bad_captions(cmd):
        result = fresh_run(cmd)
        if "-o" in cmd:
            output_stem = Path(cmd[cmd.index("-o") + 1])
            output_stem.with_suffix(".en.json3").write_text(payload)
        return result

    monkeypatch.setattr(ytsum, "run", run_with_bad_captions)

    assert ytsum.main([META["id"], "--transcript-only", "-q"]) == 1
    out, err = capsys.readouterr()
    assert not out
    assert err.startswith("ytsum: invalid caption track 'en':")
    assert detail in err
    assert not ytsum.cache_file_for(META["id"]).exists()


@pytest.mark.parametrize("has_cookies", [False, True])
def test_yt_dlp_uses_cookies_beside_script(stub_fresh_run, monkeypatch, tmp_path, has_cookies):
    script_dir = tmp_path / "script"
    script_dir.mkdir()
    script = script_dir / "ytsum.py"
    script.touch()
    entry_point = tmp_path / "ytsum"
    entry_point.symlink_to(script)
    monkeypatch.setattr(ytsum, "__file__", str(entry_point))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "cookies.txt").touch()
    cookies = script_dir / "cookies.txt"
    if has_cookies:
        cookies.touch()

    run = Mock(wraps=ytsum.run)
    monkeypatch.setattr(ytsum, "run", run)
    ytsum.fetch_transcript(META["id"])

    assert run.call_count == 2
    for call in run.call_args_list:
        cmd = call.args[0]
        if has_cookies:
            index = cmd.index("--cookies")
            assert cmd[index + 1] == str(cookies)
        else:
            assert "--cookies" not in cmd


def test_progress_cached(monkeypatch, capsys):
    _stub_cached_run(monkeypatch)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    assert capsys.readouterr().err.splitlines()[:2] == ["Loading cached transcript…", SUMMARISING]


def test_cached_transcript_only_works_without_external_tools(monkeypatch, capsys):
    _stub_cached_run(monkeypatch)
    monkeypatch.setattr(ytsum.shutil, "which", lambda _: None)
    assert ytsum.main(["wjZofJX0v4M", "--transcript-only"]) == 0
    out, err = capsys.readouterr()
    assert err == "Loading cached transcript…\n"
    assert out.startswith("[t=0] hello there.")


def test_progress_verbose_adds_debug_lines(monkeypatch, capsys):
    _stub_cached_run(monkeypatch)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    assert "word limit: 120" not in capsys.readouterr().err
    assert ytsum.main(["wjZofJX0v4M", "-v"]) == 0
    assert "word limit: 120" in capsys.readouterr().err


def test_transcript_cache(monkeypatch):
    video_id = CACHED_TRANSCRIPT["meta"]["id"]
    fetch = Mock(return_value=CACHED_TRANSCRIPT)
    monkeypatch.setattr(ytsum, "fetch_transcript", fetch)
    fresh = ytsum.get_transcript(video_id, read_cache=True)
    assert fresh == CACHED_TRANSCRIPT
    cached_json = json.loads(ytsum.cache_file_for(video_id).read_text())
    assert cached_json["blocks"] == [[0, "hello there."], [30, "general remarks."]]
    assert ytsum.get_transcript(video_id, read_cache=True) == fresh
    fetch.assert_called_once_with(video_id)
    ytsum.get_transcript(video_id, read_cache=False)
    assert fetch.call_count == 2


@pytest.mark.parametrize("content", [
    "not json",
    "{}",
    json.dumps(dict(CACHED_TRANSCRIPT, meta=dict(CACHED_TRANSCRIPT["meta"], chapters=[{"title": "Intro"}]))),
    json.dumps(dict(CACHED_TRANSCRIPT, track={"lang": "en", "auto": "false"})),
    json.dumps(dict(CACHED_TRANSCRIPT, blocks=[["0", "hello"]])),
])
def test_invalid_transcript_cache_is_replaced(monkeypatch, content):
    video_id = CACHED_TRANSCRIPT["meta"]["id"]
    cache = ytsum.cache_file_for(video_id)
    cache.parent.mkdir(parents=True)
    cache.write_text(content)
    fetch = Mock(return_value=CACHED_TRANSCRIPT)
    monkeypatch.setattr(ytsum, "fetch_transcript", fetch)

    assert ytsum.get_transcript(video_id, read_cache=True) == CACHED_TRANSCRIPT
    assert ytsum.get_transcript(video_id, read_cache=True) == CACHED_TRANSCRIPT
    fetch.assert_called_once_with(video_id)


def test_progress_quiet(stub_fresh_run, capsys):
    assert ytsum.main(["wjZofJX0v4M", "-q"]) == 0
    out, err = capsys.readouterr()
    assert err == "" and out.startswith("---")


def test_progress_reports_trimming(monkeypatch, capsys):
    long = {"video_type": "talk", "keywords": [], "glossary": [], "items": [item(5, 100, n) for n in range(3)]}
    _stub_cached_run(monkeypatch)
    monkeypatch.setattr(ytsum, "run_summariser", lambda *a, **k: long)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    assert "Summary is 315 words, more than 150% of the 120-word limit; dropping the lowest-ranked points" \
        in capsys.readouterr().err


def test_progress_done_line_singular(monkeypatch, capsys):
    one = dict(VALID_SUMMARY_RESULT, video_type="talk", items=VALID_SUMMARY_RESULT["items"][:1],
               glossary=VALID_SUMMARY_RESULT["glossary"][:1])
    _stub_cached_run(monkeypatch)
    monkeypatch.setattr(ytsum, "run_summariser", lambda *a, **k: one)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    assert "Done: 1 point, 14 words, 1 glossary term, in " in capsys.readouterr().err


def test_run_does_not_modify_summary_result(monkeypatch):
    result = json.loads(json.dumps(VALID_SUMMARY_RESULT))
    _stub_cached_run(monkeypatch)
    monkeypatch.setattr(ytsum, "run_summariser", lambda *a, **k: result)
    assert ytsum.main(["wjZofJX0v4M", "-q", "--max-words", "10"]) == 0  # trims and links
    assert result == VALID_SUMMARY_RESULT


@pytest.mark.parametrize("summary_words,expected_items", [
    pytest.param(40, 3, id="over_target_within_threshold"),
    pytest.param(55, 3, id="at_threshold"),
    pytest.param(56, 2, id="just_over_threshold"),
    pytest.param(95, 1, id="only_top_point_fits"),
])
def test_trim_only_above_150_percent(monkeypatch, capsys, summary_words, expected_items):
    long = {"video_type": "talk", "keywords": [], "glossary": [], "items": [item(5, summary_words, n) for n in range(3)]}
    _stub_cached_run(monkeypatch)
    summarise = Mock(return_value=long)
    monkeypatch.setattr(ytsum, "run_summariser", summarise)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    summarise.assert_called_once()
    assert done_stats(capsys.readouterr().err) == (expected_items, expected_items * (5 + summary_words))


# Keywords

@pytest.mark.parametrize("raw,expected", [
    ("Machine Learning", "machine-learning"),
    ("#Deep_Learning", "deep-learning"),
    ("  large  language   models ", "large-language-models"),
    ("C++ / Rust", "c-rust"),
    ("physics/quantum", "physics-quantum"),   # no accidental nested tags
    ("münchen", "münchen"),
    ("GPT-3", "gpt-3"),
    ("2024", None),          # Obsidian tags need a non-digit
    ("youtube", None),       # already a fixed tag
    ("Summary", None),
    ("!!!", None),
])
def test_normalise_keyword(raw, expected):
    assert ytsum.normalise_keyword(raw) == expected


def test_clean_keywords_dedupes():
    raw = ["AI", "ai", "Machine learning", "machine-learning", "", "youtube", "a"]
    assert ytsum._clean_keywords(raw) == ["ai", "machine-learning", "a"]


def test_validate_summary_result_normalises_keywords():
    payload = dict(VALID_SUMMARY_RESULT, keywords=["Transformers", "deep learning", "transformers"])
    result = ytsum.validate_summary_result(payload)
    assert result["keywords"] == ["transformers", "deep-learning"]
    assert payload["keywords"] == ["Transformers", "deep learning", "transformers"]


def test_keyword_store_roundtrip(tmp_path):
    path = tmp_path / "sub" / "keywords.json"
    assert ytsum.load_keywords(path) == {}
    ytsum.record_keywords(path, {}, ["ai", "physics"])
    vocab = ytsum.load_keywords(path)
    assert vocab == {"ai": 1, "physics": 1}
    ytsum.record_keywords(path, vocab, ["ai", "chemistry"])
    assert ytsum.load_keywords(path) == {"ai": 2, "chemistry": 1, "physics": 1}
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize("content", ["not json", '["a", "b"]'])
def test_load_keywords_rejects_bad_files(tmp_path, content):
    p = tmp_path / "k.json"
    p.write_text(content)
    with pytest.raises(ytsum.YtsumError) as e:
        ytsum.load_keywords(p)
    assert str(p) in str(e.value)


def test_load_keywords_normalises_hand_edited_keys(tmp_path):
    p = tmp_path / "k.json"
    p.write_text('{"Machine Learning": 2, "machine-learning": 1, "bad": "x", "2024": 3}')
    assert ytsum.load_keywords(p) == {"machine-learning": 3}


def test_cli_broken_keywords_file_is_not_overwritten(tmp_path, monkeypatch, capsys):
    kw_file = tmp_path / "keywords.json"
    kw_file.write_text('{"ai": 3,')
    _stub_cached_run(monkeypatch)
    monkeypatch.setattr(ytsum, "run_summariser", lambda *a, **k: pytest.fail("should stop before summarising"))
    assert ytsum.main(["wjZofJX0v4M", "--keywords-file", str(kw_file)]) != 0
    assert "cannot read keywords file" in capsys.readouterr().err
    assert kw_file.read_text() == '{"ai": 3,'


def test_vocab_for_prompt_keeps_most_used(monkeypatch):
    monkeypatch.setattr(ytsum, "MAX_VOCAB_IN_PROMPT", 2)
    assert ytsum.vocab_for_prompt({"rare": 1, "common": 9, "middle": 5}) == ["common", "middle"]


def test_build_prompt_lists_known_keywords():
    p = ytsum.build_prompt(CACHED_TRANSCRIPT, max_items=3, word_budget=100, focus=None,
                           known_keywords=["ai", "physics"])
    assert "Existing keywords (reuse where they fit): ai, physics" in p
    p = ytsum.build_prompt(CACHED_TRANSCRIPT, max_items=3, word_budget=100, focus=None)
    assert "Existing keywords: none yet" in p


def test_frontmatter_tags_include_keywords():
    keywords = ["machine-learning", "true", "3d-printing", "münchen"]
    fm = ytsum.render_frontmatter(summary_of(keywords=keywords), "2026-11-30")
    assert fm.endswith('tags:\n  - "youtube"\n  - "summary"\n  - "machine-learning"\n  - "true"\n'
                       '  - "3d-printing"\n  - "münchen"\n---')


def test_cli_keywords_flow(tmp_path, monkeypatch, capsys):
    kw_file = tmp_path / "vault" / "keywords.json"
    kw_file.parent.mkdir()
    kw_file.write_text('{"machine-learning": 4, "physics": 1}')
    result = dict(VALID_SUMMARY_RESULT, keywords=["machine-learning", "transformers"])
    summarise = Mock(return_value=result)
    _stub_cached_run(monkeypatch)
    monkeypatch.setattr(ytsum, "run_summariser", summarise)
    assert ytsum.main(["wjZofJX0v4M", "--keywords-file", str(kw_file)]) == 0
    out, err = capsys.readouterr()
    assert "Existing keywords (reuse where they fit): machine-learning, physics" in summarise.call_args.args[0]
    assert 'tags:\n  - "youtube"\n  - "summary"\n  - "machine-learning"\n  - "transformers"\n---' in out
    assert "\nKeywords: reused machine-learning; new transformers" in err
    assert json.loads(kw_file.read_text()) == {"machine-learning": 5, "physics": 1, "transformers": 1}


def test_cli_default_keywords_file_location(monkeypatch, tmp_path):
    _stub_cached_run(monkeypatch)
    monkeypatch.setattr(ytsum, "run_summariser", lambda *a, **k: dict(VALID_SUMMARY_RESULT, keywords=["ai"]))
    assert ytsum.main(["wjZofJX0v4M", "-q"]) == 0
    assert json.loads((tmp_path / "data" / "ytsum" / "keywords.json").read_text()) == {"ai": 1}


def test_cli_failed_run_does_not_record_keywords(monkeypatch, tmp_path):
    _stub_cached_run(monkeypatch)
    monkeypatch.setattr(ytsum, "run_summariser", lambda *a, **k: dict(VALID_SUMMARY_RESULT, keywords=["ai"]))
    bad_dir = tmp_path / "file"
    bad_dir.write_text("not a directory")
    assert ytsum.main(["wjZofJX0v4M", "-q", "--dir", str(bad_dir)]) == 1
    assert not (tmp_path / "data" / "ytsum" / "keywords.json").exists()
