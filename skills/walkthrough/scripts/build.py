#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Build a single-page code walk-through from a prose file and the Python sources it cites.

usage: build.py PROSE OUTPUT [--root DIR] [--template FILE] [--commit REV]

The prose file holds the text of the walk-through and says which lines of which file each
section shows, with <pre data-src="path/to/file.py:10-42"></pre>. This script supplies
everything that can be derived from the sources: the code itself, line numbers, section
numbers, links from each use of a name to the section that defines it, "used in" lists,
the contents, the index and the map of each file. It then checks the page against the sources.
SKILL.md, in the directory above this one, describes the prose format.

Names are resolved statically, and a link is made only where that is possible: module-level
names, names imported from another cited file, attributes of a module or of a class, and
self.name inside a class that defines name (or inherits it from a cited class). A method
called on any other object is left alone. Imports are matched to files by the end of their
dotted path, so "import util" finds the one cited file named util.py wherever it lives.
"""

import argparse
import ast
import html
import io
import itertools
import keyword
import re
import subprocess
import sys
import tokenize
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

Key = tuple[str, str]  # a definition: (path of its file, qualified name)

DEF_RE = re.compile(r"(?:async\s+)?(?:def|class)\s+")
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
STRINGS = {tokenize.STRING} | {
    getattr(tokenize, n) for n in dir(tokenize) if re.fullmatch(r"[FT]STRING_(START|MIDDLE|END)", n)
}


class BuildError(Exception):
    """A problem with the prose file or the sources; main() prints it and exits with 1."""


def check(condition, message: str) -> None:
    if not condition:
        raise BuildError(message)


# --------------------------------------------------------------------------
# Sources: what each file defines, and what each name in it refers to
# --------------------------------------------------------------------------

sources: dict[str, "Source"] = {}


def module_level(body: list[ast.stmt]):
    """The statements that run at module level, including those inside if, try and with."""
    for node in body:
        yield node
        if isinstance(node, (ast.If, ast.Try, ast.TryStar, ast.With)):
            for field in ("body", "orelse", "finalbody"):
                yield from module_level(getattr(node, field, []))
            for handler in getattr(node, "handlers", []):
                yield from module_level(handler.body)


class Source:
    def __init__(self, root: Path, path: str):
        self.path = path
        try:
            self.text = (root / path).read_text(encoding="utf-8")
            self.tree = ast.parse(self.text, filename=path)
        except (OSError, UnicodeDecodeError) as e:
            raise BuildError(f"cannot read {root / path}: {e}") from None
        except SyntaxError as e:
            raise BuildError(f"{path} is not Python this interpreter can parse: {e}") from None
        self.lines = self.text.splitlines()
        parts = list(PurePosixPath(path).with_suffix("").parts)
        self.package = parts[:-1]
        if parts[-1] == "__init__":
            parts.pop()
        # Every dotted name the file could be imported by: a/b/c.py is a.b.c, b.c or c.
        self.modnames = {".".join(parts[i:]) for i in range(len(parts))}

        self.defs: dict[str, int] = {}                    # qualified name -> line of its definition
        self.defsites: set[tuple[int, int]] = set()       # where a defined name is written
        self.bases: dict[str, list[ast.expr]] = {}        # class -> its base class expressions
        self.imports: dict[str, tuple[str, str | None]] = {}  # local name -> (module, name in it)
        self.refs: dict[tuple[int, int], Key] = {}        # where a name is used -> its definition
        self.stmts: list[tuple[int, int]] = []            # first and last line of each top-level statement
        for node in self.tree.body:
            first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
            self.stmts.append((first, node.end_lineno))
        for node in module_level(self.tree.body):
            self.define(node, "")
            if isinstance(node, ast.ClassDef):
                self.bases[node.name] = node.bases
                for member in node.body:
                    self.define(member, node.name + ".")
            self.note_import(node)

    def col(self, row: int, bytecol: int) -> int:
        """ast counts columns in UTF-8 bytes; everything else here counts characters."""
        return len(self.lines[row - 1].encode()[:bytecol].decode())

    def define(self, node: ast.stmt, prefix: str) -> None:
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            col = self.col(node.lineno, node.col_offset)
            self.add(prefix + node.name, node.lineno, DEF_RE.match(self.lines[node.lineno - 1], col).end())
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for n in ast.walk(target):
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                        self.add(prefix + n.id, n.lineno, self.col(n.lineno, n.col_offset))

    def add(self, name: str, row: int, col: int) -> None:
        self.defs.setdefault(name, row)  # a name bound twice is defined where it is bound first
        self.defsites.add((row, col))

    def note_import(self, node: ast.stmt) -> None:
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                self.imports[a.asname or top] = (a.name if a.asname else top, None)
        elif isinstance(node, ast.ImportFrom):
            base = self.package[:max(0, len(self.package) - node.level + 1)] if node.level else []
            module = ".".join(base + ([node.module] if node.module else []))
            for a in node.names:
                self.imports[a.asname or a.name] = (module, a.name)

    def paint(self) -> list[list]:
        """One colour per character: None, a class name, or the Key of the definition referred to."""
        paint = [[None] * len(line) for line in self.lines]

        def fill(start, end, colour):
            (r1, c1), (r2, c2) = start, end
            for r in range(r1, min(r2, len(paint)) + 1):
                row = paint[r - 1]
                for i in range(c1 if r == r1 else 0, min(c2 if r == r2 else len(row), len(row))):
                    row[i] = colour

        try:
            for tok in tokenize.generate_tokens(io.StringIO(self.text).readline):
                if tok.type == tokenize.COMMENT:
                    fill(tok.start, tok.end, "c")
                elif tok.type in STRINGS:
                    fill(tok.start, tok.end, "q")
                elif tok.type == tokenize.NAME:
                    if keyword.iskeyword(tok.string):
                        fill(tok.start, tok.end, "k")
                    elif tok.start in self.defsites:
                        fill(tok.start, tok.end, "d")
                    elif tok.start in self.refs:
                        fill(tok.start, tok.end, self.refs[tok.start])
        except (tokenize.TokenError, SyntaxError) as e:
            raise BuildError(f"cannot tokenise {self.path}: {e}") from None
        return paint


def find_module(dotted: str) -> Source | None:
    hits = [s for s in sources.values() if dotted in s.modnames]
    return hits[0] if len(hits) == 1 else None


def lookup(src: Source, name: str, seen: tuple = ()) -> Key | str | None:
    """What a module-level name means: a definition (Key), a module (its dotted name) or unknown."""
    if name in src.defs:
        return (src.path, name)
    if name not in src.imports or (src.path, name) in seen:
        return None
    module, member = src.imports[name]
    if member is None:
        return module
    target = find_module(module)
    found = target and lookup(target, member, (*seen, (src.path, name)))  # follows re-exports
    return found or f"{module}.{member}".lstrip(".")


def attribute(base: Key | str | None, attr: str, seen: tuple = ()) -> Key | str | None:
    """What base.attr means, where base is something lookup() or attribute() returned."""
    if isinstance(base, str):
        module = find_module(base)
        return (module and lookup(module, attr)) or f"{base}.{attr}"
    if base is None or base in seen:
        return None
    src, cls = sources[base[0]], base[1]
    if f"{cls}.{attr}" in src.defs:
        return (src.path, f"{cls}.{attr}")
    for expr in src.bases.get(cls, []):
        if isinstance(found := attribute(Resolver(src).value(expr), attr, (*seen, base)), tuple):
            return found
    return None


def function_locals(node) -> set[str]:
    """The names a function binds, which hide module-level names of the same spelling."""
    a = node.args
    names = {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x}
    if isinstance(node, ast.Lambda):
        return names
    declared_global: set[str] = set()
    todo = list(node.body)
    while todo:
        n = todo.pop()
        if isinstance(n, (*FUNCTIONS, ast.ClassDef)):
            names.add(n.name)
            continue  # what a nested function binds is its own business
        if isinstance(n, ast.Lambda):
            continue
        if isinstance(n, ast.Global):
            declared_global.update(n.names)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            names.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            names.update((x.asname or x.name).split(".")[0] for x in n.names)
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
            names.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            names.add(n.rest)
        todo.extend(ast.iter_child_nodes(n))
    return names - declared_global


class Resolver(ast.NodeVisitor):
    """Record, for every use of a name in a file, the definition it refers to."""

    def __init__(self, src: Source):
        self.src = src
        self.scopes: list[set[str]] = []  # names bound by the enclosing functions and comprehensions
        self.cls = self.selfname = None   # inside a method of a module-level class: the class, and "self"

    def value(self, node: ast.expr) -> Key | str | None:
        if isinstance(node, ast.Name):
            if self.cls and node.id == self.selfname:
                return (self.src.path, self.cls)
            if any(node.id in scope for scope in self.scopes):
                return None
            return lookup(self.src, node.id)
        if isinstance(node, ast.Attribute):
            return attribute(self.value(node.value), node.attr)
        return None

    def visit_Name(self, node: ast.Name) -> None:
        is_self = self.cls and node.id == self.selfname
        if isinstance(node.ctx, ast.Load) and not is_self and isinstance(found := self.value(node), tuple):
            self.src.refs[(node.lineno, self.src.col(node.lineno, node.col_offset))] = found

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(found := self.value(node), tuple):
            end = self.src.col(node.end_lineno, node.end_col_offset)
            self.src.refs[(node.end_lineno, end - len(node.attr))] = found
        self.visit(node.value)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for a in node.names:
            if not self.scopes and isinstance(found := lookup(self.src, a.asname or a.name), tuple):
                self.src.refs[(a.lineno, self.src.col(a.lineno, a.col_offset))] = found

    def visit_function(self, node) -> None:
        # Decorators, defaults and annotations belong to the scope outside the function.
        for outside in (*getattr(node, "decorator_list", []), node.args, getattr(node, "returns", None)):
            if outside:
                self.visit(outside)
        self.scopes.append(function_locals(node))
        for inside in node.body if isinstance(node.body, list) else [node.body]:
            self.visit(inside)
        self.scopes.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = visit_function

    def visit_comprehension_scope(self, node) -> None:
        self.scopes.append({n.id for g in node.generators for n in ast.walk(g.target) if isinstance(n, ast.Name)})
        self.generic_visit(node)
        self.scopes.pop()

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_comprehension_scope

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for outside in (*node.decorator_list, *node.bases, *node.keywords):
            self.visit(outside)
        known = not self.scopes and self.src.defs.get(node.name) == node.lineno
        for member in node.body:
            if known and isinstance(member, FUNCTIONS):
                params = (*member.args.posonlyargs, *member.args.args)
                static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in member.decorator_list)
                self.cls, self.selfname = node.name, params[0].arg if params and not static else None
                self.visit(member)
                self.cls = self.selfname = None
            else:
                self.visit(member)


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------

ENTRY_RE = re.compile(r'<section class="(sec|aux)" id="([\w-]+)">\s*<h3>(.*?)</h3>'
                      r'|<h2 class="part" id="([\w-]+)">(.*?)</h2>', re.S)
SECTION_RE = re.compile(r'<section class="sec" id="([\w-]+)">(.*?)</section>', re.S)
PRE_RE = re.compile(r'<pre data-src="([^":]+):(\d+)(?:-(\d+))?"></pre>')


def cited(p: re.Match) -> tuple[str, int, int]:
    """The file and the first and last line that a <pre data-src> asks for."""
    return p.group(1), int(p.group(2)), int(p.group(3) or p.group(2))


def plain(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s))


def ranges(numbers: list[int]) -> str:
    out, i = [], 0
    while i < len(numbers):
        j = i
        while j + 1 < len(numbers) and numbers[j + 1] == numbers[j] + 1:
            j += 1
        out.append(str(numbers[i]) if i == j else f"{numbers[i]}–{numbers[j]}")
        i = j + 1
    return ", ".join(out)


def revision(root: Path, paths: list[str]) -> str:
    """The last commit that changed the cited files, with a warning if they have changed since."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args, "--", *paths], cwd=root, capture_output=True, text=True,
                              check=True).stdout.strip()

    try:
        commit, dirty = git("log", "-1", "--format=%h"), git("status", "--porcelain")
    except (OSError, subprocess.CalledProcessError):
        commit = dirty = ""
    check(commit, "the prose uses @@COMMIT@@ but git has no history for the cited files; pass --commit")
    return commit + (" plus uncommitted changes" if dirty else "")


class Balance(HTMLParser):
    VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})

    def __init__(self, where: str, text: str):
        super().__init__()
        self.where = where
        self.stack: list[tuple[str, int]] = []
        self.feed(text)
        self.close()
        check(not self.stack, f"{where}: unclosed " + ", ".join(f"<{t}> from line {n}" for t, n in self.stack))

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append((tag, self.getpos()[0]))

    def handle_endtag(self, tag):
        line = self.getpos()[0]
        check(self.stack, f"{self.where} line {line}: </{tag}> closes nothing")
        opened, at = self.stack.pop()
        check(opened == tag, f"{self.where} line {line}: </{tag}> closes the <{opened}> opened on line {at}")


def build(args: argparse.Namespace) -> str:
    root = Path(args.root)
    try:
        shell = Path(args.template).read_text(encoding="utf-8")
        prose = Path(args.prose).read_text(encoding="utf-8")
    except OSError as e:
        raise BuildError(f"cannot read {e.filename}: {e.strerror}") from None

    Balance(str(args.prose), prose)
    title = re.search(r"<title>(.*?)</title>\s*", prose, re.S)
    brand = re.search(r"<h1>(.*?)</h1>", prose, re.S)
    check(title and brand, "the prose file needs a <title> and an <h1>")
    prose = prose[:title.start()] + prose[title.end():]

    # ---- sections, parts and the code each section shows ----

    entries = []   # contents, in order: dicts with kind, id, title and, for sections, number
    sections = {}  # id -> entry of a numbered section
    count = parts = 0
    for m in ENTRY_RE.finditer(prose):
        if m.group(4):
            parts += 1
            entries.append({"kind": "part", "id": m.group(4), "title": m.group(5), "n": parts})
            continue
        entry = {"kind": m.group(1), "id": m.group(2), "title": m.group(3)}
        if entry["kind"] == "sec":
            count += 1
            entry["n"] = count
            sections[entry["id"]] = entry
        entries.append(entry)

    blocks = []  # (path, first line, last line, section id), in the order of the prose
    shown = {}   # (path, line) -> id of the section that shows it
    for m in SECTION_RE.finditer(prose):
        sid = m.group(1)
        check(sid in sections, f'section "{sid}" must begin with an <h3>')
        for p in PRE_RE.finditer(m.group(2)):
            path, a, b = cited(p)
            if path not in sources:
                sources[path] = Source(root, path)
            check(1 <= a <= b <= len(sources[path].lines),
                  f'section "{sid}": {path} has no lines {a}-{b} (it has {len(sources[path].lines)})')
            blocks.append((path, a, b, sid))
            for line in range(a, b + 1):
                check((path, line) not in shown,
                      f'{path} line {line} is shown twice, in "{shown.get((path, line))}" and "{sid}"')
                shown[(path, line)] = sid
    check(blocks, 'the prose shows no code: put <pre data-src="path:first-last"></pre> in a <section class="sec">')

    for src in sources.values():
        Resolver(src).visit(src.tree)
    paints = {path: src.paint() for path, src in sources.items()}

    def home(key: Key) -> str | None:
        """The section that shows the definition, if any does."""
        return shown.get((key[0], sources[key[0]].defs[key[1]]))

    visible = [(path, name) for path, src in sources.items() for name in src.defs if home((path, name))]
    by_name: dict[str, list[Key]] = {}
    for key in visible:
        by_name.setdefault(key[1], []).append(key)

    used_in: dict[Key, set[str]] = {key: set() for key in visible}
    links = 0
    for path, src in sources.items():
        for (row, _), key in src.refs.items():
            here = shown.get((path, row))
            if here and home(key) and home(key) != here:
                used_in[key].add(here)
                links += 1

    # A top-level statement shown in pieces: each piece points to the one before and the one after.
    before, after = {}, {}
    for path, src in sources.items():
        mine = sorted(b for b in blocks if b[0] == path)
        for first, last in src.stmts:
            chain = []
            for _, a, b, sid in mine:
                if a <= last and b >= first and (not chain or chain[-1] != sid):
                    chain.append(sid)
            for x, y in itertools.pairwise(chain):
                after[x], before[y] = y, x

    def number(sid: str) -> int:
        return sections[sid]["n"]

    def link(sid: str, cls: str = "x") -> str:
        return f'<a class="{cls}" href="#{sid}">§{number(sid)}</a>'

    # ---- rendering ----

    def render_line(path: str, row: int, here: str) -> str:
        text, colours, out, i = sources[path].lines[row - 1], paints[path][row - 1], [], 0
        while i < len(text):
            j, colour = i, colours[i]
            while j < len(text) and colours[j] == colour:
                j += 1
            chunk = html.escape(text[i:j], quote=False)
            if isinstance(colour, tuple):
                target = home(colour)
                if target and target != here:
                    tip = html.escape(f"§{number(target)} {plain(sections[target]['title'])}")
                    full = "" if colour[1] == text[i:j] else f' data-n="{html.escape(colour[1])}"'
                    chunk = f'<a class="r" href="#{target}" title="{tip}"{full}>{chunk}</a>'
            elif colour:
                chunk = f'<span class="{colour}">{chunk}</span>'
            out.append(chunk)
            i = j
        return f'<span class="l">{"".join(out)}</span>'

    def render_pre(path: str, a: int, b: int, here: str) -> str:
        body = "\n".join(render_line(path, row, here) for row in range(a, b + 1))
        check(plain(body).split("\n") == sources[path].lines[a - 1:b], f"{path} {a}-{b}: the rendered code differs from the source")
        label = f'<p class="file">{html.escape(path)}</p>\n' if len(sources) > 1 else ""
        return f'{label}<pre class="code" style="counter-reset:ln {a - 1}">{body}\n</pre>'

    def footer(sid: str) -> str:
        items = []
        if sid in before:
            items.append(f'<li class="cont">Continued from {link(before[sid])}.</li>')
        for key in sorted((k for k in visible if home(k) == sid), key=lambda k: (k[0], sources[k[0]].defs[k[1]])):
            if users := sorted(used_in[key], key=number):
                items.append(f"<li><code>{key[1]}</code> is used in " + ", ".join(link(u) for u in users) + ".</li>")
        if sid in after:
            items.append(f'<li class="cont">Continues in {link(after[sid])}.</li>')
        return '<ul class="used">\n' + "\n".join(items) + "\n</ul>\n" if items else ""

    def render_section(m: re.Match) -> str:
        sid, body = m.group(1), m.group(2)

        def prose_name(c: re.Match) -> str:
            keys = by_name.get(c.group(1), [])
            if len(keys) == 1 and home(keys[0]) != sid:
                return f'<a class="pn" href="#{home(keys[0])}">{c.group(0)}</a>'
            return c.group(0)

        body = re.sub(r"<code>([A-Za-z_][\w.]*)</code>", prose_name, body)
        body = body.replace("<h3>", f'<h3><a class="n" href="#{sid}">§{number(sid)}</a> ', 1)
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
        for key in sorted(visible, key=lambda k: (k[1].lstrip("_").lower(), k[1], k[0])):
            where = f" <i>{html.escape(key[0])}</i>" if len(by_name[key[1]]) > 1 else ""
            numbers = [link(home(key), "def")] + [link(u, "use") for u in sorted(used_in[key], key=number)]
            out.append(f"<li><code>{key[1]}</code>{where} {' '.join(numbers)}</li>")
        return '<ul class="index">\n' + "\n".join(out) + "\n</ul>"

    def render_map() -> str:
        out = []
        for path in sorted(sources):
            if len(sources) > 1:
                out.append(f'<li class="head"><code>{html.escape(path)}</code></li>')
            for _, a, b, sid in sorted(blk for blk in blocks if blk[0] == path):
                span = f"{a}–{b}" if b > a else str(a)
                out.append(f'<li><span>{span}</span> <a href="#{sid}"><b>§{number(sid)}</b> '
                           f'{sections[sid]["title"]}</a></li>')
        return '<ol class="map">\n' + "\n".join(out) + "\n</ol>"

    def reference(m: re.Match) -> str:
        check(m.group(1) in sections, f"{m.group(0)} refers to no numbered section")
        return link(m.group(1))

    for placeholder in ("<!--CONTENT-->", "<!--TOC-->", "@@TITLE@@", "@@BRAND@@"):
        check(placeholder in shell, f"{args.template} has no {placeholder}")
    page = shell.replace("<!--CONTENT-->", prose.strip("\n"))
    page = SECTION_RE.sub(render_section, page)
    part_numbers = iter(range(1, parts + 1))
    page = re.sub(r'(<h2 class="part" id="[\w-]+">)', lambda m: f"{m.group(1)}<span>Part {next(part_numbers)}</span>", page)
    page = re.sub(r"\{§([\w-]+)\}", reference, page)
    values = {
        "@@TITLE@@": lambda: title.group(1), "@@BRAND@@": lambda: brand.group(1),
        "<!--TOC-->": render_toc, "<!--INDEX-->": render_index, "<!--MAP-->": render_map,
        "@@LINES@@": lambda: f"{sum(len(s.lines) for s in sources.values()):,}",
        "@@FILES@@": lambda: str(len(sources)), "@@SECTIONS@@": lambda: str(count),
        "@@NAMES@@": lambda: str(len(visible)),
        "@@COMMIT@@": lambda: args.commit or revision(root, sorted(sources)),
    }
    for placeholder, value in values.items():
        if placeholder in page:
            page = page.replace(placeholder, value())

    # The code goes in last, so that nothing in the sources can be mistaken for a placeholder.
    for leftover in ("{§", "@@", "<!--"):
        check(leftover not in page, f"the page still contains {leftover!r}: an unknown placeholder?")
    section_of = {(path, a, b): sid for path, a, b, sid in blocks}
    page = PRE_RE.sub(lambda p: render_pre(*cited(p), section_of[cited(p)]) if cited(p) in section_of else p.group(0),
                      page)

    # ---- checks ----

    check("data-src" not in re.sub(r'<pre class="code".*?</pre>', "", page, flags=re.S),
          'a <pre data-src="…"> was not rendered: it must be written <pre data-src="path:first-last"></pre> '
          'and sit inside a <section class="sec">')
    ids = re.findall(r'<[^>]*\bid="([^"]+)"', page)
    for i in set(ids):
        check(ids.count(i) == 1, f'id="{i}" is used {ids.count(i)} times')
    for target in re.findall(r'<a [^>]*\bhref="#([^"]*)"', page):
        check(target in ids, f'a link points to #{target}, which does not exist')
    Balance("the finished page", page)

    try:
        Path(args.output).write_text(page, encoding="utf-8")
    except OSError as e:
        raise BuildError(f"cannot write {args.output}: {e.strerror}") from None

    # ---- report ----

    report = [f"{args.output}: {len(page.encode()):,} bytes, {count} sections, {len(blocks)} code blocks, "
              f"{len(visible)} names, {links} links"]
    for path, src in sorted(sources.items()):
        seen = sum(1 for p, _ in shown if p == path)
        report.append(f"{path}: {seen} of {len(src.lines)} lines shown")
        left = [i for i, text in enumerate(src.lines, 1) if (path, i) not in shown and text.strip()]
        if left:
            kind = "all comments" if all(src.lines[i - 1].lstrip().startswith("#") for i in left) else "includes code"
            report.append(f"  non-blank lines left out ({kind}): {ranges(left)}")
        hidden = sorted(name for name in src.defs if not home((path, name)))
        if hidden:
            report.append(f"  definitions not shown: {', '.join(hidden)}")
    unused = sorted(key[1] for key in visible if not used_in[key])
    if unused:
        report.append(f"names with no use in another section: {', '.join(unused)}")
    return "\n".join(report)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a single-page code walk-through.")
    parser.add_argument("prose", help="the prose file (see SKILL.md)")
    parser.add_argument("output", help="the HTML page to write")
    parser.add_argument("--root", default=".", help="directory that data-src paths are relative to (default: .)")
    parser.add_argument("--template", default=Path(__file__).parent.parent / "assets" / "template.html",
                        help="page template (default: assets/template.html in this skill)")
    parser.add_argument("--commit", help="revision to print for @@COMMIT@@ (default: the last commit "
                                         "that changed the cited files)")
    try:
        print(build(parser.parse_args()))
        return 0
    except BuildError as e:
        print(f"build.py: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
