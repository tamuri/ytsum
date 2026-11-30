---
name: walkthrough
description: Use when the user asks for a walk-through, guided tour or literate-programming style explanation of Python code as a single HTML page. Covers choosing the scope, planning the order of exposition, writing the prose file, and building and checking the page with the bundled build.py and template.html.
---

# Writing a code walk-through

Your task is to produce a walk-through of a codebase, or of a part of one: a single HTML page that a programmer can read from top to bottom and come away understanding the code well enough to change it. The page presents the code in the order that explains it best, cut into numbered sections, each a short piece of prose followed by the code it describes. The model is Donald Knuth's literate programming.

The skill bundles two files that do the mechanical half of the work. Their paths are relative to this skill's base directory:

- `scripts/build.py` reads a *prose file* that you write, pulls the cited lines out of the source files, and produces the page. It supplies the code, line numbers, section numbers, syntax colouring, a link from each use of a name to the section that defines it, a "used in" list under each definition, the contents sidebar, an index of names and a map of each file. It then checks the page against the sources.
- `assets/template.html` is the page design: layout, typography, the sidebar and its script. Leave it alone unless the user asks for a change of design.

Your half is the part no script can do: deciding the order, and writing prose that is true and worth reading. Because the code on the page is copied by the script, you never type code into the prose file, and the page cannot misquote the source.

## Limits to know before you start

- **Python only.** `build.py` parses the sources with Python's own `ast` and `tokenize` modules. If the code to be explained is in another language, say so to the user and stop; do not paste code into the prose file by hand as a substitute.
- **Python 3.12 or later runs the build.** The script declares this in its header, so `uv run` picks a suitable interpreter. It has no dependencies.
- **Links are made only where a name can be resolved statically.** That covers module-level names, names imported from another cited file, attributes of a module or class, and `self.name` inside a class that defines or inherits `name`. A method called on some other object is not linked. Where a connection matters and the script cannot see it, make it in the prose with a section reference.

## 1. Settle the scope

Find out what is to be explained and where the result should go. If the user named files or a directory, that is the scope. If they said "the codebase" and it is large, propose a scope and ask, because a walk-through of everything is one nobody finishes: the page for an 800-line program runs to about forty sections. For more than a few thousand lines, suggest the main path through the system, or one subsystem per page, and say plainly in the preface what is left out.

Unless the project has its own convention, write the prose file to `docs/<name>.prose.html` and build `docs/<name>.html`. Keep both: the prose file is the source and the page is generated from it.

## 2. Read everything first

Read every file in scope completely before planning anything. Then read what explains the reasons behind the code: the README, the tests, comments, and the commit history of the files (`git log --follow -p` on a puzzling function is often the only place its reason is recorded).

Where behaviour is not obvious from reading, run the code and look. Importing a module and calling a pure function with a few inputs is cheap, and it turns a guess into a fact. Do not run anything that changes the user's data or reaches the network without asking.

## 3. Plan the order

This is the decision that makes or breaks the page. Source files are ordered for the interpreter and by accident of history; a reader needs a different order. Some guidance:

- **Begin with the main line.** Open with whatever shows the whole shape in miniature: the entry point, the top-level function, the request handler, the public API. A reader who has seen the plot can place every later detail. If the code has no single entry point, begin with the central data structure, since everything else is defined by what it does to that.
- **Then follow the data or the control flow**, stage by stage, in the order things happen at run time.
- **Explain a convention before its first serious use**: how errors are reported, how logging works, how configuration arrives. These are small and everything leans on them.
- **Put each definition where it acquires meaning**, not where it sits in the file. A constant belongs with the function that interprets it.
- **Group sections into parts**, usually five to nine, each with a title of a few words and a one-sentence introduction.
- **One idea per section.** Typically that is one function, or a few small related ones: between about five and sixty lines of code. A long function is better shown in pieces across several sections, cut at its natural seams; the script joins the pieces with "continues in" links. A long literal (a prompt, a schema, a table) can be cut the same way.
- **Every line is shown at most once.** The script refuses to show a line twice. Within the scope, aim to show every line of code, so that the page can honestly claim to be complete. Blank lines between definitions and banner comments can be left out simply by not including them in any range.

Write the plan down as a list of parts and sections with their line ranges before writing any prose. Changing the order afterwards is cheap, because sections are numbered by the script and referred to by id.

## 4. Write the prose

Each section answers, for its piece of code: what is this for, why is it done this way, and what would a careful reader otherwise miss? Good material includes the reason behind a non-obvious choice, the order of operations where order matters, what happens on failure, the edge cases, an invariant the code maintains, and how the piece connects to others.

- **Do not narrate the code line by line.** The code is directly beneath the prose and the reader can read it. Say what the code cannot say for itself.
- **State only what you have verified** by reading or running the code. Compute examples by running the function, not by imagining its output. Quote text from the source exactly.
- **Give a reason only when the code, its comments, its tests or its history give one.** Otherwise describe the effect ("the duration is quoted, so no parser can read it as a number") without claiming to know the intention.
- **Report what you find, but do not fix it.** If the code contradicts its documentation, or looks wrong, describe in the walk-through what the code actually does, and tell the user about the discrepancy when you finish. Do not change the sources.
- **Write plainly.** Short declarative sentences, one to four short paragraphs per section, in the same variety of English as the project's own documentation. Use a table for anything enumerable: flags, exit codes, cases, inputs and their results. Use a numbered list for an order of steps or of preference.
- **Section titles are short noun phrases** that name the idea ("Choosing a caption track", "Never overwrite"), not the function. Do not number them; the script does.
- **Connect sections.** Refer to another section with `{§id}` wherever the reader might want to follow a thread: where a value comes from, where it is used, where a promise made here is kept.

The preface should say in two or three sentences what the program does, then explain how to read the page, then give a short overview of the route through the code. If the program has a visible result, such as a file it writes or output it prints, show a sample early, so the reader knows what all the code is working towards.

## 5. The prose file

The prose file is an HTML fragment: the content of the page's `<main>` element, preceded by a `<title>`. This skeleton shows every construct the script understands.

```html
<title>NAME — a walk-through</title>

<header id="top">
<p class="kicker">A walk-through of the source</p>
<h1>name<span>.py</span></h1>
<p class="lede">One or two sentences: what the program does.</p>
<dl class="facts">
<div><dt>Files</dt><dd>@@FILES@@</dd></div>
<div><dt>Lines</dt><dd>@@LINES@@</dd></div>
<div><dt>Sections</dt><dd>@@SECTIONS@@</dd></div>
<div><dt>Names</dt><dd>@@NAMES@@</dd></div>
</dl>
</header>

<section class="aux" id="reading">
<h3>How to read this</h3>
<p>What the code is, what is in scope and what is not, and why the order here differs from the order of the files.</p>
<ul>
<li>The code is exact: it was copied from the sources by a script, with its own line numbers.</li>
<li>In the code, a name set in red is being defined. A name underlined in red is defined in another section; follow it.</li>
<li>Under each piece of code is a list of the sections that use what it defines.</li>
<li>The sidebar follows your position and lists the neighbours of the current section.</li>
<li>At the end are an <a href="#names">index of every name</a> and <a href="#file-order">a map of each file</a>.</li>
</ul>
</section>

<section class="aux" id="route">
<h3>The route</h3>
<ol class="flow">
<li><b>Input → parsed request</b><span>One sentence about this stage.</span>{§parse}</li>
<li><b>Request → result</b><span>One sentence about this stage.</span>{§run}</li>
</ol>
</section>

<h2 class="part" id="p-plot">The plot</h2>
<p class="intro">One sentence introducing the part.</p>

<section class="sec" id="parse">
<h3>Reading the request</h3>
<p>Prose. Mention <code>parse_request</code> by its exact name and it becomes a link. See {§run}.</p>
<pre data-src="src/app/cli.py:12-40"></pre>
<p>More prose may follow, and another block.</p>
<pre data-src="src/app/cli.py:5-9"></pre>
</section>

<section class="sec" id="run">
<h3>Doing the work</h3>
<p>Prose.</p>
<table>
<tr><td><code>0</code></td><td>Success.</td></tr>
<tr><td><code>1</code></td><td>Failure; the message says why.</td></tr>
</table>
<pre data-src="src/app/core.py:1-30"></pre>
</section>

<h2 class="part" id="p-index">Index</h2>

<section class="aux" id="names">
<h3>Names</h3>
<p>The first number, underlined, is the section that defines the name; the others use it.</p>
<!--INDEX-->
</section>

<section class="aux" id="file-order">
<h3>The files in their own order</h3>
<!--MAP-->
</section>

<footer>
<p>This page describes the code at commit <code>@@COMMIT@@</code>. If the code changes, rebuild the page.</p>
</footer>
```

The rules behind the skeleton:

| Construct | Meaning |
|---|---|
| `<title>…</title>` | Required, first. Becomes the page title. |
| `<header id="top">` with an `<h1>` | Required. The `<h1>` is repeated in the sidebar; a `<span>` inside it is set in red. `.facts` is a row of four figures. |
| `<h2 class="part" id="…">` | Starts a part. Numbered "Part 1", "Part 2" by the script. An optional `<p class="intro">` follows. |
| `<section class="sec" id="…">` | A numbered section. An `<h3>` must come immediately after the opening tag. Only these sections may show code. |
| `<section class="aux" id="…">` | An unnumbered section (preface, index), also beginning with an `<h3>`. Listed in the sidebar. |
| `<pre data-src="path:first-last"></pre>` | Shows those lines of that file, inclusive. `path:n` shows one line. The element must be empty and written exactly so. Paths are relative to `--root`, with forward slashes. |
| `{§id}` | Becomes a link reading "§12" to the numbered section with that id. |
| `<code>name</code>` | If `name` is exactly a definition shown on the page (`fmt_time`, or `Store.load` for a method), it becomes a link to the defining section. Other `<code>` text is left alone. |
| `@@FILES@@`, `@@LINES@@`, `@@SECTIONS@@`, `@@NAMES@@` | Counts: files cited, total lines in them, numbered sections, names defined on the page. |
| `@@COMMIT@@` | The last commit that changed the cited files, taken from git. Says so if they have uncommitted changes. |
| `<!--INDEX-->`, `<!--MAP-->` | The index of names, and the list of line ranges per file with the section that shows each. |
| `<pre class="out">…</pre>` | A sample that is not source code, such as program output. Type it in, with `<` and `&` escaped. |
| `<ol class="flow">` | The overview list. Each item is a `<b>` title, a `<span>` sentence and a `{§id}`. |
| `<table>` | A plain table. The first column does not wrap, so keep it short. |

Things the script will reject, so avoid them: an id used twice; a link to an id that does not exist; an unclosed tag (close every `<p>`, `<li>`, `<tr>` and `<td>`); a line shown twice; HTML comments other than the two placeholders. Do not put one section inside another; the script does not understand that. Ids may contain letters, digits, hyphens and underscores. Write `<` and `&` in prose as `&lt;` and `&amp;`.

## 6. Build, and read the report

From the project root, where `SKILL_DIR` stands for this skill's base directory:

```sh
uv run SKILL_DIR/scripts/build.py docs/NAME.prose.html docs/NAME.html
```

Run the script from where the skill is installed. It finds the template by itself, so do not copy either file into the project.

Add `--root DIR` if the `data-src` paths are relative to somewhere other than the current directory, and `--commit REV` if the sources are not in a git repository.

If something is wrong, the script prints one line saying what and where, and exits with status 1 without writing the page. Fix it and run again. On success it prints a report like this:

```
docs/NAME.html: 166,637 bytes, 40 sections, 46 code blocks, 62 names, 100 links
src/app/cli.py: 720 of 838 lines shown
  non-blank lines left out (all comments): 67–69, 112–114
  definitions not shown: _legacy_parse
names with no use in another section: main, _plural
```

Read it as a list of questions:

- **Lines left out.** Is each omission intended? "includes code" means real code is missing from the page. Either show it, or make sure the preface does not claim the page is complete.
- **Definitions not shown.** The same question, by name. A use of a name that is not shown gets no link.
- **Names with no use in another section.** Often correct (an entry point, a constant used beside its definition). Sometimes it reveals dead code, or a use the script could not resolve that deserves a `{§id}` in the prose.

## 7. Check your own work

The script guarantees that the code on the page matches the sources and that every link lands somewhere. It cannot tell whether the prose is true. Before finishing:

- Re-read each section against the code it sits above. Check every number, every name, every "always" and "never", and every quoted string.
- Check that each `{§id}` points to the section you meant; ids are easy to confuse after reordering.
- Check that what the preface claims (about completeness, about what is left out) matches the report.
- Open the page in a browser if you have one. If you do not, say so; the layout and the sidebar are then unverified by you.

When you finish, tell the user: where the prose file and the page are, and the exact command that rebuilds the page; what was left out of scope; anything you could not verify; and any discrepancy you found between the code and its documentation.

`examples/prompt.md` in this skill holds the same guidance as a standalone prompt, for agents that have no skills. You do not need to read it.
