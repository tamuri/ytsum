"""Build walkthrough.html from a prose template and ytsum.py.

usage: build.py SOURCE TEMPLATE OUTPUT COMMIT

The template holds the prose. This script supplies everything that can be derived from the
source: the code itself, line numbers, section numbers, links between names and the sections
that define them, "used in" lists, the contents, the index and the file-order map.
It then checks the result against the source.
"""

import ast
import html
import io
import keyword
import re
import sys
import tokenize
from html.parser import HTMLParser
from pathlib import Path

src_path, tpl_path, out_path, commit = sys.argv[1:5]
source = Path(src_path).read_text()
lines = source.splitlines()
tree = ast.parse(source)


def charcol(row: int, bytecol: int) -> int:
    """ast counts columns in UTF-8 bytes; everything else here counts characters."""
    return len(lines[row - 1].encode()[:bytecol].decode())


# ---- what the source defines and where it is used ----

defs: dict[str, int] = {}             # top-level name -> line of its definition
defsites: set[tuple[int, int]] = set()
stmts: list[tuple[int, int]] = []     # first and last line of each top-level statement
for node in tree.body:
    stmts.append((node.lineno, node.end_lineno))
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        defs[node.name] = node.lineno
        defsites.add((node.lineno, re.match(r"(?:def|class)\s+", lines[node.lineno - 1]).end()))
    elif isinstance(node, ast.Assign):
        for target in node.targets:
            for n in ast.walk(target):
                if isinstance(n, ast.Name):
                    defs[n.id] = n.lineno
                    defsites.add((n.lineno, charcol(n.lineno, n.col_offset)))

refs: dict[tuple[int, int], str] = {}  # position of each use of a top-level name
for n in ast.walk(tree):
    if isinstance(n, ast.arg):
        assert n.arg not in defs, f"parameter shadows a top-level name: {n.arg}"
    if isinstance(n, ast.Name) and n.id in defs:
        pos = (n.lineno, charcol(n.lineno, n.col_offset))
        if isinstance(n.ctx, ast.Load):
            refs[pos] = n.id
        else:
            assert pos in defsites, f"top-level name rebound: {n.id}, line {n.lineno}"

# ---- colour: one class per character ----

paint: list[list[str | None]] = [[None] * len(l) for l in lines]


def fill(start, end, cls):
    (r1, c1), (r2, c2) = start, end
    for r in range(r1, r2 + 1):
        row = paint[r - 1]
        for i in range(c1 if r == r1 else 0, min(c2 if r == r2 else len(row), len(row))):
            row[i] = cls


STRINGS = {tokenize.STRING} | {
    getattr(tokenize, n) for n in dir(tokenize) if re.fullmatch(r"[FT]STRING_(START|MIDDLE|END)", n)
}
for tok in tokenize.generate_tokens(io.StringIO(source).readline):
    if tok.type == tokenize.COMMENT:
        fill(tok.start, tok.end, "c")
    elif tok.type in STRINGS:
        fill(tok.start, tok.end, "q")
    elif tok.type == tokenize.NAME:
        if keyword.iskeyword(tok.string):
            fill(tok.start, tok.end, "k")
        elif tok.start in defsites:
            fill(tok.start, tok.end, "d")
        elif tok.start in refs:
            fill(tok.start, tok.end, "ref:" + tok.string)

# ---- the template: sections, parts and the code each section shows ----

tpl = Path(tpl_path).read_text()

entries = []   # contents, in order: dicts with kind, id, title and, for sections, number
sections = {}  # id -> entry
num = part = 0
for m in re.finditer(r'<section class="(sec|aux)" id="([\w-]+)">\s*<h3>(.*?)</h3>'
                     r'|<h2 class="part" id="([\w-]+)">(.*?)</h2>', tpl):
    if m.group(4):
        part += 1
        entries.append({"kind": "part", "id": m.group(4), "title": m.group(5), "n": part})
    else:
        e = {"kind": m.group(1), "id": m.group(2), "title": m.group(3)}
        if e["kind"] == "sec":
            num += 1
            e["n"] = num
        entries.append(e)
        sections[e["id"]] = e

SECTION_RE = re.compile(r'<section class="sec" id="([\w-]+)">(.*?)</section>', re.S)
PRE_RE = re.compile(r'<pre data-src="(\d+)-(\d+)"></pre>')

blocks = []        # (first line, last line, section id)
line_sec = {}      # line -> section id
for m in SECTION_RE.finditer(tpl):
    for p in PRE_RE.finditer(m.group(2)):
        a, b = int(p.group(1)), int(p.group(2))
        blocks.append((a, b, m.group(1)))
        for ln in range(a, b + 1):
            assert ln not in line_sec, f"line {ln} is shown twice"
            line_sec[ln] = m.group(1)
blocks.sort()

for name, ln in defs.items():
    assert ln in line_sec, f"definition of {name} (line {ln}) is not shown"
def_sec = {name: line_sec[ln] for name, ln in defs.items()}

used_in: dict[str, set[str]] = {name: set() for name in defs}
for (row, _), name in refs.items():
    assert row in line_sec, f"use of {name} on line {row} is not shown"
    if line_sec[row] != def_sec[name]:
        used_in[name].add(line_sec[row])

# A top-level statement shown in pieces: each piece points to the one before and after.
before, after = {}, {}
for first, last in stmts:
    chain = []
    for a, b, sid in blocks:
        if a <= last and b >= first and (not chain or chain[-1] != sid):
            chain.append(sid)
    for x, y in zip(chain, chain[1:]):
        after[x], before[y] = y, x


def sec_no(sid: str) -> int:
    return sections[sid]["n"]


def sec_link(sid: str, cls: str = "x") -> str:
    return f'<a class="{cls}" href="#{sid}">§{sec_no(sid)}</a>'


def plain(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s))


# ---- rendering ----

def render_line(row: int, here: str) -> str:
    text, classes, out, i = lines[row - 1], paint[row - 1], [], 0
    while i < len(text):
        j, cls = i, classes[i]
        while j < len(text) and classes[j] == cls:
            j += 1
        chunk = html.escape(text[i:j], quote=False)
        if cls is None:
            out.append(chunk)
        elif cls.startswith("ref:"):
            target = def_sec[cls[4:]]
            if target == here:
                out.append(chunk)
            else:
                tip = html.escape(f"§{sec_no(target)} {plain(sections[target]['title'])}")
                out.append(f'<a class="r" href="#{target}" title="{tip}">{chunk}</a>')
        else:
            out.append(f'<span class="{cls}">{chunk}</span>')
        i = j
    return f'<span class="l">{"".join(out)}</span>'


def render_pre(a: int, b: int, here: str) -> str:
    body = "\n".join(render_line(r, here) for r in range(a, b + 1))
    return f'<pre class="code" style="counter-reset:ln {a - 1}">{body}\n</pre>'


def footer(sid: str) -> str:
    items = []
    if sid in before:
        items.append(f'<li class="cont">Continued from {sec_link(before[sid])}.</li>')
    for name in sorted((n for n in defs if def_sec[n] == sid), key=defs.get):
        users = sorted(used_in[name], key=sec_no)
        if users:
            items.append(f"<li><code>{name}</code> is used in "
                         + ", ".join(sec_link(u) for u in users) + ".</li>")
    if sid in after:
        items.append(f'<li class="cont">Continues in {sec_link(after[sid])}.</li>')
    return '<ul class="used">\n' + "\n".join(items) + "\n</ul>\n" if items else ""


def render_section(m: re.Match) -> str:
    sid, body = m.group(1), m.group(2)

    def prose_name(c: re.Match) -> str:
        name = c.group(1)
        if name in defs and def_sec[name] != sid:
            return f'<a class="pn" href="#{def_sec[name]}"><code>{name}</code></a>'
        return c.group(0)

    body = re.sub(r"<code>([A-Za-z_]\w*)</code>", prose_name, body)
    body = body.replace("<h3>", f'<h3><a class="n" href="#{sid}">§{sec_no(sid)}</a> ', 1)
    body = PRE_RE.sub(lambda p: render_pre(int(p.group(1)), int(p.group(2)), sid), body)
    return f'<section class="sec" id="{sid}">{body}{footer(sid)}</section>'


def render_toc() -> str:
    out = []
    for e in entries:
        if e["kind"] == "part":
            out.append(f'<a class="part" href="#{e["id"]}">{e["title"]}</a>')
        elif e["kind"] == "sec":
            out.append(f'<a class="sec" href="#{e["id"]}"><b>{e["n"]}</b><span>{e["title"]}</span></a>')
        else:
            out.append(f'<a class="aux" href="#{e["id"]}"><span>{e["title"]}</span></a>')
    return "\n".join(out)


def render_index() -> str:
    out = []
    for name in sorted(defs, key=lambda n: (n.lstrip("_").lower(), n)):
        nums = [sec_link(def_sec[name], "def")]
        nums += [sec_link(u, "use") for u in sorted(used_in[name], key=sec_no)]
        out.append(f"<li><code>{name}</code> {' '.join(nums)}</li>")
    return '<ul class="index">\n' + "\n".join(out) + "\n</ul>"


def render_map() -> str:
    out = []
    for a, b, sid in blocks:
        span = f"{a}–{b}" if b > a else str(a)
        out.append(f'<li><span>{span}</span> <a href="#{sid}"><b>§{sec_no(sid)}</b> '
                   f'{sections[sid]["title"]}</a></li>')
    return '<ol class="map">\n' + "\n".join(out) + "\n</ol>"


def ref(m: re.Match) -> str:
    assert m.group(1) in sections and "n" in sections[m.group(1)], f"unknown section {m.group(0)}"
    return sec_link(m.group(1))


page = SECTION_RE.sub(render_section, tpl)
parts = iter(e for e in entries if e["kind"] == "part")
page = re.sub(r'(<h2 class="part" id="[\w-]+">)',
              lambda m: f"{m.group(1)}<span>Part {next(parts)['n']}</span>", page)
page = re.sub(r"\{§([\w-]+)\}", ref, page)
for key, value in {
    "<!--TOC-->": render_toc(), "<!--INDEX-->": render_index(), "<!--MAP-->": render_map(),
    "@@LINES@@": str(len(lines)), "@@SECTIONS@@": str(num), "@@NAMES@@": str(len(defs)),
    "@@COMMIT@@": commit,
}.items():
    assert key in page, f"template has no {key}"
    page = page.replace(key, value)

# ---- checks ----

for leftover in ("{§", "@@", "data-src", "<!--"):
    assert leftover not in page, f"unprocessed {leftover!r} in output"

shown = re.findall(r'<pre class="code" style="counter-reset:ln (\d+)">(.*?)</pre>', page, re.S)
assert len(shown) == len(blocks)
for start, body in shown:
    got = plain(body).rstrip("\n").split("\n")
    first = int(start) + 1
    assert got == lines[first - 1:first - 1 + len(got)], f"code from line {first} differs from the source"

ids = re.findall(r'\bid="([^"]+)"', page)
assert len(ids) == len(set(ids)), "duplicate id"
for target in re.findall(r'href="#([^"]*)"', page):
    assert target in ids, f"link to missing #{target}"


class Balance(HTMLParser):
    VOID = {"meta", "br", "hr", "img", "link", "input"}

    def __init__(self):
        super().__init__()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack[-1] == tag, f"</{tag}> closes <{self.stack[-1:]}> near line {self.getpos()[0]}"
        self.stack.pop()


checker = Balance()
checker.feed(page)
checker.close()
assert not checker.stack, f"unclosed tags: {checker.stack}"

Path(out_path).write_text(page)

omitted = [(i, l) for i, l in enumerate(lines, 1) if i not in line_sec and l.strip()]
print(f"{out_path}: {len(page):,} bytes, {num} sections, {len(blocks)} code blocks, "
      f"{len(line_sec)} of {len(lines)} lines shown, {len(defs)} names, {len(refs)} links")
print(f"non-blank lines left out: {len(omitted)}")
for i, l in omitted:
    print(f"  {i:4} {l}")
unused = sorted(n for n in defs if not used_in[n])
print("names with no use outside their own section:", ", ".join(unused))
