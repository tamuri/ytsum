import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import ytsum  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    """Never read or write the real transcript cache or keyword vocabulary."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


# --- URL parsing -----------------------------------------------------------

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
    with pytest.raises(ytsum.YtsumError) as e:
        ytsum.parse_video_id(bad)
    assert e.value.code == ytsum.EXIT_USAGE


def test_watch_url_and_fmt_time():
    assert ytsum.watch_url("abc", 0) == "https://youtu.be/abc"
    assert ytsum.watch_url("abc", 372) == "https://youtu.be/abc?t=372"
    assert ytsum.fmt_time(5) == "0:05"
    assert ytsum.fmt_time(372) == "6:12"
    assert ytsum.fmt_time(3725) == "1:02:05"


# --- track choice ------------------------------------------------------------

def meta(manual=(), auto=(), language=None):
    return {"subtitles": {k: [] for k in manual},
            "automatic_captions": {k: [] for k in auto},
            "language": language}


def test_prefers_manual_in_lang():
    assert ytsum.choose_track(meta(["en", "fr"], ["en-orig", "en"], "en"), "en") == ("en", False)


def test_manual_regional_variant():
    assert ytsum.choose_track(meta(["en-GB"], ["en-orig"]), "en") == ("en-GB", False)


def test_prefers_original_asr_over_translated():
    assert ytsum.choose_track(meta([], ["en-orig", "fr", "de"], "en"), "en") == ("en-orig", True)


def test_foreign_video_uses_original_language():
    # German video, auto captions only: use the German original, not machine-translated English.
    m = meta([], ["de-orig", "en", "fr"], "de")
    assert ytsum.choose_track(m, "en") == ("de-orig", True)
    m = meta(["de"], ["de-orig", "en"], "de")
    assert ytsum.choose_track(m, "en") == ("de", False)


def test_ignores_live_chat_and_handles_none():
    assert ytsum.choose_track(meta(["live_chat"]), "en") is None
    assert ytsum.choose_track({"subtitles": None, "automatic_captions": None}, "en") is None


# --- json3 parsing and blocking ----------------------------------------------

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
    # No text lost
    assert sum(len(t.split()) for _, t in blocks) == sum(len(t.split()) for _, t in pieces)


# --- claude output parsing ---------------------------------------------------

def envelope(structured=None, result="", is_error=False):
    return json.dumps({"type": "result", "is_error": is_error, "result": result,
                       "structured_output": structured})


GOOD = {"video_type": "explainer", "items": [
    {"title": "Attention shares context", "summary": "Tokens exchange meaning.", "start_seconds": 372},
    {"title": "Embeddings", "summary": "Words become vectors.", "start_seconds": 100},
], "glossary": [
    {"term": "Tokens", "definition": "Small chunks of text the model reads."},
    {"term": "Embeddings", "definition": "Vectors that represent the meaning of tokens."},
]}


def test_parse_claude_structured():
    out = ytsum.parse_claude_output(envelope(GOOD), max_items=8)
    assert out["video_type"] == "explainer"
    assert [i["start_seconds"] for i in out["items"]] == [372, 100]
    assert [g["term"] for g in out["glossary"]] == ["Tokens", "Embeddings"]


def test_parse_claude_glossary_is_optional_and_lenient():
    out = ytsum.parse_claude_output(envelope({"items": GOOD["items"]}), max_items=8)
    assert out["glossary"] == []
    glossary = [{"term": "ok", "definition": "fine"}, {"term": "", "definition": "x"}, "junk",
                {"term": "no definition"}] + [{"term": f"t{n}", "definition": "d"} for n in range(9)]
    out = ytsum.parse_claude_output(envelope({"items": GOOD["items"], "glossary": glossary}), max_items=8)
    assert [g["term"] for g in out["glossary"]] == ["ok", "t0", "t1", "t2", "t3"]


def test_parse_claude_falls_back_to_result_text():
    out = ytsum.parse_claude_output(envelope(None, json.dumps(GOOD)), max_items=1)
    assert len(out["items"]) == 1


@pytest.mark.parametrize("bad", [
    "not json",
    envelope(GOOD, is_error=True),
    envelope({"items": []}),
    envelope({"items": [{"title": "x", "summary": "", "start_seconds": 1}]}),
    envelope({"items": [{"title": "x", "summary": "y", "start_seconds": "12"}]}),
])
def test_parse_claude_rejects(bad):
    with pytest.raises(ValueError):
        ytsum.parse_claude_output(bad, max_items=8)


# --- word limit and timestamps -----------------------------------------------

def item(title_words, summary_words, t=0):
    return {"title": " ".join(["t"] * title_words), "summary": " ".join(["s"] * summary_words),
            "start_seconds": t}


def test_enforce_word_limit_noop():
    items = [item(3, 20), item(3, 20)]
    glossary = [{"term": "t", "definition": "a b c"}]
    assert ytsum.enforce_word_limit(items, 500, glossary) == (items, glossary)


def test_enforce_word_limit_drops_lowest_ranked():
    items = [item(5, 100, 1), item(5, 100, 2), item(5, 100, 3)]
    out, _ = ytsum.enforce_word_limit(items, 250)
    assert [i["start_seconds"] for i in out] == [1, 2]
    assert ytsum.count_words(out) <= 250


@pytest.mark.parametrize("transcript_words,expected", [
    (0, 120), (706, 120), (1200, 120), (1500, 150), (2604, 260), (5274, 527),
    (4000, 400), (7500, 750), (7600, 750), (27000, 750),
])
def test_default_word_limit(transcript_words, expected):
    assert ytsum.default_word_limit(transcript_words) == expected


def test_count_words_includes_glossary():
    assert ytsum.count_words([item(2, 3)], [{"term": "big word", "definition": "one two three"}]) == 10


def test_enforce_word_limit_drops_glossary_terms_of_dropped_items():
    items = [{"title": "Attention", "summary": " ".join(["s"] * 100), "start_seconds": 1},
             {"title": "Logits", "summary": " ".join(["s"] * 100), "start_seconds": 2}]
    glossary = [{"term": "attention", "definition": "d"}, {"term": "logits", "definition": "d"}]
    out, gl = ytsum.enforce_word_limit(items, 150, glossary)
    assert [i["title"] for i in out] == ["Attention"]
    assert [g["term"] for g in gl] == ["attention"]


def test_enforce_word_limit_trims_glossary_before_truncating():
    items = [item(5, 90)]
    glossary = [{"term": "a", "definition": " ".join(["d"] * 4)} for _ in range(3)]  # 5 words each
    out, gl = ytsum.enforce_word_limit(items, 100, glossary)
    assert len(gl) == 1 and out == items
    assert ytsum.count_words(out, gl) <= 100


def test_enforce_word_limit_truncates_single_item():
    out, _ = ytsum.enforce_word_limit([item(5, 1000)], 500)
    assert ytsum.count_words(out) <= 500
    assert out[0]["summary"].endswith("…")


def test_snap_timestamp():
    starts = [0, 22, 47, 70]
    assert ytsum.snap_timestamp(47, starts, 100) == 47
    assert ytsum.snap_timestamp(50, starts, 100) == 47
    assert ytsum.snap_timestamp(-5, starts, 100) == 0
    assert ytsum.snap_timestamp(9999, starts, 100) == 70
    assert ytsum.snap_timestamp(9999, starts, None) == 70


# --- rendering ---------------------------------------------------------------

META = {"id": "wjZofJX0v4M", "title": "Transformers", "channel": "3B1B", "duration": 1634}


def test_render_text_plain():
    items = [dict(GOOD["items"][0], url=ytsum.watch_url(META["id"], 372))]
    out = ytsum.render_text(META, items, color=False)
    assert out.startswith("Transformers — 3B1B (27:14)")
    assert "1. Attention shares context" in out
    assert "▶ 6:12  https://youtu.be/wjZofJX0v4M?t=372" in out
    assert "\033[" not in out
    assert "Glossary" not in out


def test_render_text_glossary():
    items = [dict(GOOD["items"][0], url=ytsum.watch_url(META["id"], 372))]
    out = ytsum.render_text(META, items, color=False, glossary=GOOD["glossary"])
    assert out.rstrip().endswith("Glossary\n\n   Tokens: Small chunks of text the model reads.\n"
                                 "   Embeddings: Vectors that represent the meaning of tokens.")
    colored = ytsum.render_text(META, items, color=True, glossary=GOOD["glossary"])
    assert "\033[1mTokens\033[0m: Small chunks" in colored


def test_render_md():
    items = [dict(GOOD["items"][0], url=ytsum.watch_url(META["id"], 372))]
    meta = dict(META, upload_date="20240401")
    out = ytsum.render_md(meta, "explainer", items, "2026-11-29")
    assert out.startswith("---\ntitle: \"Transformers\"\n")
    fm, body = out.split("\n---\n", 1)
    assert "source: https://www.youtube.com/watch?v=wjZofJX0v4M" in fm
    assert 'author: "3B1B"' in fm
    assert "published: 2024-04-01" in fm
    assert "created: 2026-11-29" in fm
    assert 'duration: "27:14"' in fm
    assert "tags:\n  - youtube\n  - summary" in fm
    assert "# [Transformers](https://youtu.be/wjZofJX0v4M)" in body
    assert "1. **Attention shares context** — [▶ 6:12](https://youtu.be/wjZofJX0v4M?t=372)\n" \
           "   Tokens exchange meaning." in body
    assert "Glossary" not in body


def test_render_md_glossary():
    items = [dict(GOOD["items"][0], url=ytsum.watch_url(META["id"], 372))]
    glossary = GOOD["glossary"] + [{"term": "snake_case [x]", "definition": "d"}]
    out = ytsum.render_md(META, "", items, "2026-11-29", glossary)
    assert out.endswith("## Glossary\n\n"
                        "- **Tokens**: Small chunks of text the model reads.\n"
                        "- **Embeddings**: Vectors that represent the meaning of tokens.\n"
                        "- **snake\\_case \\[x\\]**: d\n")


def test_render_md_escapes_awkward_titles():
    meta = dict(META, title='Song [Official Video]: "live" #1', upload_date=None)
    out = ytsum.render_md(meta, "", [], "2026-11-29")
    assert 'title: "Song [Official Video]: \\"live\\" #1"' in out
    assert "published:" not in out and "video_type:" not in out
    assert "# [Song \\[Official Video\\]: \"live\" #1](" in out


def test_render_json():
    items = [dict(GOOD["items"][0], url=ytsum.watch_url(META["id"], 372))]
    j = json.loads(ytsum.render_json(META, "explainer", items, GOOD["glossary"]))
    assert j["word_count"] == 6 + 8 + 8 and j["items"][0]["start_seconds"] == 372
    assert j["glossary"] == GOOD["glossary"]


# --- saving to a directory ---------------------------------------------------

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
    p1 = ytsum.save_output("one", d, "My Video", ".md")
    p2 = ytsum.save_output("two", d, "My Video", ".md")
    p3 = ytsum.save_output("three", d, "My Video", ".md")
    assert [p.name for p in (p1, p2, p3)] == ["My Video.md", "My Video (2).md", "My Video (3).md"]
    assert p1.read_text() == "one" and p3.read_text() == "three"


def test_cli_dir_saves_file(tmp_path, monkeypatch, capsys):
    data = {"meta": dict(META, upload_date="20240401", language="en", chapters=[],
                         title="A: B | C?"),
            "track": {"key": "en", "auto": False, "lang": "en"},
            "pieces": [[0.0, "hello."], [30.0, "world."]]}
    monkeypatch.setattr(ytsum.shutil, "which", lambda t: "/bin/" + t)
    monkeypatch.setattr(ytsum, "fetch_transcript", lambda *a, **k: data)
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: GOOD)
    for fmt, ext in [("md", ".md"), ("text", ".txt"), ("json", ".json")]:
        assert ytsum.main(["wjZofJX0v4M", "--dir", str(tmp_path), "--format", fmt]) == 0
        saved = tmp_path / f"A B C{ext}"
        assert capsys.readouterr().out.strip() == str(saved)
        assert saved.exists()
    assert (tmp_path / "A B C.md").read_text().startswith("---\n")
    assert "\033[" not in (tmp_path / "A B C.txt").read_text()
    json.loads((tmp_path / "A B C.json").read_text())


def test_cli_dir_with_transcript_only_is_usage_error():
    assert ytsum.main(["wjZofJX0v4M", "--dir", "x", "--transcript-only"]) == ytsum.EXIT_USAGE


# --- CLI ---------------------------------------------------------------------

def test_cli_bad_url_exit_code(capsys):
    assert ytsum.main(["https://example.com"]) == ytsum.EXIT_USAGE
    assert "not a recognisable" in capsys.readouterr().err


def test_cli_missing_dependency(monkeypatch):
    monkeypatch.setattr(ytsum.shutil, "which", lambda _: None)
    assert ytsum.main(["wjZofJX0v4M"]) == ytsum.EXIT_MISSING_DEP


def test_cli_default_word_limit_scales_with_transcript(monkeypatch, capsys):
    long_items = {"video_type": "talk", "glossary": [{"term": "x", "definition": " ".join(["d"] * 20)}],
                  "items": [item(5, 60, n) for n in range(6)]}  # 390 words + glossary
    data = {"meta": dict(META, upload_date=None, language="en", chapters=[]),
            "track": {"key": "en", "auto": False, "lang": "en"},
            "pieces": [[float(n), " ".join(["w"] * 100)] for n in range(25)]}  # 2,500 words -> 250
    calls = []
    monkeypatch.setattr(ytsum.shutil, "which", lambda t: "/bin/" + t)
    monkeypatch.setattr(ytsum, "fetch_transcript", lambda *a, **k: data)
    monkeypatch.setattr(ytsum, "call_claude", lambda prompt, *a, **k: calls.append(prompt) or long_items)
    assert ytsum.main(["wjZofJX0v4M", "--format", "json"]) == 0
    j = json.loads(capsys.readouterr().out)
    assert j["word_count"] <= 375  # 150% of the 250-word limit
    assert "Word budget (titles + summaries + glossary combined): 212 words" in calls[0]
    # An explicit --max-words wins over the computed default.
    assert ytsum.main(["wjZofJX0v4M", "--format", "json", "--max-words", "100"]) == 0
    assert json.loads(capsys.readouterr().out)["word_count"] <= 150  # 150% of 100


def test_cli_help_renders(capsys):
    with pytest.raises(SystemExit) as e:
        ytsum.main(["--help"])
    assert e.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "10% of the transcript's words, at least 120; at most 750; a value given here is used as is" in out


def test_cli_max_words_can_exceed_default_cap(monkeypatch, capsys):
    big = {"video_type": "talk", "glossary": [], "items": [item(5, 295, n) for n in range(5)]}  # 1,500 words
    data = {"meta": dict(META, upload_date=None, language="en", chapters=[]),
            "track": {"key": "en", "auto": False, "lang": "en"},
            "pieces": [[float(n), " ".join(["w"] * 1000)] for n in range(30)]}  # 30,000 words
    monkeypatch.setattr(ytsum.shutil, "which", lambda t: "/bin/" + t)
    monkeypatch.setattr(ytsum, "fetch_transcript", lambda *a, **k: data)
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: big)
    assert ytsum.main(["wjZofJX0v4M", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["word_count"] <= 1125  # default 750 is capped (150% = 1,125)
    assert ytsum.main(["wjZofJX0v4M", "--format", "json", "--max-words", "1200"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["word_count"] == 1500  # within 150% of 1,200: nothing trimmed
    assert "capped" not in captured.err


# --- progress ----------------------------------------------------------------

def _stub_run(monkeypatch, data, fresh: bool):
    monkeypatch.setattr(ytsum.shutil, "which", lambda t: "/bin/" + t)
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: GOOD)
    if fresh:
        def fake_fetch(*a, **k):
            ytsum.PROGRESS.step("Fetching video information")
            ytsum.PROGRESS.step("Downloading transcript (en, human-written)")
            return data
        monkeypatch.setattr(ytsum, "fetch_transcript", fake_fetch)
    else:
        monkeypatch.setattr(ytsum, "load_cached_transcript", lambda *a: data)
        monkeypatch.setattr(ytsum, "fetch_transcript", lambda *a, **k: pytest.fail("should use cache"))


DATA = {"meta": dict(META, upload_date=None, language="en", chapters=[]),
        "track": {"key": "en", "auto": False, "lang": "en"},
        "pieces": [[0.0, "hello there."], [30.0, "general remarks."]]}


def test_progress_fresh_download(monkeypatch, capsys):
    _stub_run(monkeypatch, DATA, fresh=True)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    out, err = capsys.readouterr()
    steps = [l for l in err.splitlines() if l.startswith("Step")]
    assert steps == ["Step 1/3 - Fetching video information",
                     "Step 2/3 - Downloading transcript (en, human-written)",
                     "Step 3/3 - Summarising with claude (sonnet): 4 transcript words, limit 120 words"]
    assert err.splitlines()[-1].startswith("  Done: 2 points, 26 words, 2 glossary terms, in ")
    assert "Step" not in out  # stdout carries only the summary


def test_progress_cached(monkeypatch, capsys):
    _stub_run(monkeypatch, DATA, fresh=False)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    steps = [l for l in capsys.readouterr().err.splitlines() if l.startswith("Step")]
    assert steps == ["Step 1/2 - Loading cached transcript",
                     "Step 2/2 - Summarising with claude (sonnet): 4 transcript words, limit 120 words"]


def test_progress_transcript_only_cached(monkeypatch, capsys):
    _stub_run(monkeypatch, DATA, fresh=False)
    assert ytsum.main(["wjZofJX0v4M", "--transcript-only"]) == 0
    out, err = capsys.readouterr()
    assert err.strip() == "Step 1/1 - Loading cached transcript"
    assert out.startswith("[t=0] hello there.")


def test_progress_quiet(monkeypatch, capsys):
    _stub_run(monkeypatch, DATA, fresh=True)
    assert ytsum.main(["wjZofJX0v4M", "-q"]) == 0
    out, err = capsys.readouterr()
    assert err == "" and out.startswith("---")


def test_progress_reports_shortening(monkeypatch, capsys):
    long = {"video_type": "talk", "glossary": [], "items": [item(5, 100, n) for n in range(3)]}
    _stub_run(monkeypatch, DATA, fresh=False)
    responses = iter([long, GOOD])
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: next(responses))
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    assert "  Summary is 315 words, more than 150% of the 120-word limit; asking claude to shorten it" \
        in capsys.readouterr().err


def test_progress_done_line_singular(monkeypatch, capsys):
    one = {"video_type": "talk", "items": [GOOD["items"][0]], "glossary": [GOOD["glossary"][0]]}
    _stub_run(monkeypatch, DATA, fresh=False)
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: one)
    assert ytsum.main(["wjZofJX0v4M"]) == 0
    assert "  Done: 1 point, 14 words, 1 glossary term, in " in capsys.readouterr().err


@pytest.mark.parametrize("summary_words,expect_shorten", [
    (40, False),   # 3 items x 45 = 135 words: over 120 but within 150% (180) -> accepted as is
    (55, False),   # 3 x 60 = 180: exactly 150% -> accepted as is
    (56, True),    # 3 x 61 = 183: more than 150% -> ask claude to shorten
])
def test_shorten_only_above_150_percent(monkeypatch, capsys, summary_words, expect_shorten):
    long = {"video_type": "talk", "glossary": [], "items": [item(5, summary_words, n) for n in range(3)]}
    _stub_run(monkeypatch, DATA, fresh=False)
    calls = []
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: calls.append(a) or (long if len(calls) == 1 else GOOD))
    assert ytsum.main(["wjZofJX0v4M", "--format", "json"]) == 0
    out, err = capsys.readouterr()
    assert (len(calls) == 2) == expect_shorten
    assert ("asking claude to shorten" in err) == expect_shorten
    words = json.loads(out)["word_count"]
    if expect_shorten:
        assert words == 26  # claude's shortened answer (GOOD)
    else:
        assert words == 3 * (5 + summary_words)  # untouched: nothing dropped


def test_shortened_result_still_over_150_percent_is_trimmed(monkeypatch, capsys):
    long = {"video_type": "talk", "glossary": [], "items": [item(5, 95, n) for n in range(3)]}  # 300 words
    _stub_run(monkeypatch, DATA, fresh=False)
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: long)  # "shortening" changes nothing
    assert ytsum.main(["wjZofJX0v4M", "--format", "json"]) == 0
    j = json.loads(capsys.readouterr().out)
    assert j["word_count"] == 100 and len(j["items"]) == 1  # 2 items = 200 > 180, so 1 is kept


# --- keywords ----------------------------------------------------------------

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


def test_clean_keywords_dedupes_and_caps():
    raw = ["AI", "ai", "Machine learning", "machine-learning", 7, "", "youtube", "a", "b", "c", "d", "e"]
    assert ytsum._clean_keywords(raw) == ["ai", "machine-learning", "a", "b", "c", "d"]
    assert ytsum._clean_keywords(None) == []


def test_parse_claude_includes_keywords():
    out = ytsum.parse_claude_output(envelope(dict(GOOD, keywords=["Transformers", "deep learning"])), 8)
    assert out["keywords"] == ["transformers", "deep-learning"]
    assert ytsum.parse_claude_output(envelope(GOOD), 8)["keywords"] == []


def test_keyword_store_roundtrip(tmp_path):
    path = tmp_path / "sub" / "keywords.json"
    assert ytsum.load_keywords(path) == {}
    assert ytsum.save_keywords(path, {}, ["ai", "physics"]) == ["ai", "physics"]
    vocab = ytsum.load_keywords(path)
    assert vocab == {"ai": 1, "physics": 1}
    assert ytsum.save_keywords(path, vocab, ["ai", "chemistry"]) == ["chemistry"]
    assert ytsum.load_keywords(path) == {"ai": 2, "chemistry": 1, "physics": 1}
    assert not list(path.parent.glob("*.tmp"))


def test_load_keywords_tolerates_bad_files(tmp_path):
    p = tmp_path / "k.json"
    p.write_text("not json")
    assert ytsum.load_keywords(p) == {}
    p.write_text('["a", "b"]')
    assert ytsum.load_keywords(p) == {}
    p.write_text('{"Machine Learning": 2, "machine-learning": 1, "bad": "x", "2024": 3}')
    assert ytsum.load_keywords(p) == {"machine-learning": 3}


def test_vocab_for_prompt_keeps_most_used(monkeypatch):
    monkeypatch.setattr(ytsum, "MAX_VOCAB_IN_PROMPT", 2)
    assert ytsum.vocab_for_prompt({"rare": 1, "common": 9, "middle": 5}) == ["common", "middle"]


def test_build_prompt_lists_known_keywords():
    blocks = [(0, "hello")]
    p = ytsum.build_prompt(DATA, blocks, max_items=3, word_budget=100, out_lang="British English",
                           focus=None, known_keywords=["ai", "physics"])
    assert "Existing keywords (reuse where they fit): ai, physics" in p
    p = ytsum.build_prompt(DATA, blocks, max_items=3, word_budget=100, out_lang="British English", focus=None)
    assert "Existing keywords: none yet" in p


def test_frontmatter_tags_include_keywords():
    fm = ytsum.render_frontmatter(META, "", "2026-11-30", ["machine-learning", "true", "3d-printing", "münchen"])
    assert fm.endswith('tags:\n  - youtube\n  - summary\n  - machine-learning\n  - "true"\n'
                       '  - "3d-printing"\n  - münchen\n---')


def test_text_and_json_show_keywords():
    items = [dict(GOOD["items"][0], url=ytsum.watch_url(META["id"], 372))]
    assert "\nKeywords: ai, physics\n" in ytsum.render_text(META, items, False, (), ["ai", "physics"])
    assert json.loads(ytsum.render_json(META, "", items, (), ["ai"]))["keywords"] == ["ai"]


def test_cli_keywords_flow(tmp_path, monkeypatch, capsys):
    kw_file = tmp_path / "vault" / "keywords.json"
    kw_file.parent.mkdir()
    kw_file.write_text('{"machine-learning": 4, "physics": 1}')
    prompts = []
    answer = dict(GOOD, keywords=["Machine Learning", "transformers"])
    _stub_run(monkeypatch, DATA, fresh=False)
    monkeypatch.setattr(ytsum, "call_claude", lambda prompt, *a, **k: prompts.append(prompt) or answer)
    assert ytsum.main(["wjZofJX0v4M", "--keywords-file", str(kw_file)]) == 0
    out, err = capsys.readouterr()
    assert "Existing keywords (reuse where they fit): machine-learning, physics" in prompts[0]
    assert "tags:\n  - youtube\n  - summary\n  - machine-learning\n  - transformers\n---" in out
    assert "  Keywords: reused machine-learning; new transformers" in err
    assert json.loads(kw_file.read_text()) == {"machine-learning": 5, "physics": 1, "transformers": 1}


def test_cli_default_keywords_file_location(monkeypatch, tmp_path):
    _stub_run(monkeypatch, DATA, fresh=False)
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: dict(GOOD, keywords=["ai"]))
    assert ytsum.main(["wjZofJX0v4M", "-q"]) == 0
    assert json.loads((tmp_path / "data" / "ytsum" / "keywords.json").read_text()) == {"ai": 1}


def test_cli_failed_run_does_not_record_keywords(monkeypatch, tmp_path):
    _stub_run(monkeypatch, DATA, fresh=False)
    monkeypatch.setattr(ytsum, "call_claude", lambda *a, **k: dict(GOOD, keywords=["ai"]))
    bad_dir = tmp_path / "file"
    bad_dir.write_text("not a directory")
    assert ytsum.main(["wjZofJX0v4M", "-q", "--dir", str(bad_dir)]) == ytsum.EXIT_USAGE
    assert not (tmp_path / "data" / "ytsum" / "keywords.json").exists()
