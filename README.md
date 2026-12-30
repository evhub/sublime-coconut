# Coconut Editor Support: VS Code, Sublime Text, and AI Agents

[Coconut](https://github.com/evhub/coconut) is a functional programming language that compiles to Python: all valid Python is valid Coconut, plus pipes, pattern matching, algebraic data types, and more. This repository contains support for it in [Visual Studio Code](https://marketplace.visualstudio.com/items?itemName=evhub.coconut) (and compatible editors like VSCodium and Cursor, via [Open VSX](https://open-vsx.org/extension/evhub/coconut)), [Sublime Text](https://packagecontrol.io/packages/Coconut), and AI coding agents (via [MCP](#ai-agents)):

- **Syntax highlighting** and snippets for `.coco` files (and Coconut code blocks in Markdown).
- **A Coconut language server**, providing:
  - errors and warnings from the Coconut compiler as you type, with precise locations;
  - linting of the compiled code (undefined names, unused imports and variables, redefinitions), mapped back to your Coconut source;
  - type checking with [Pyright](https://github.com/microsoft/pyright) (whenever it's installed) or [mypy](https://mypy-lang.org), also mapped back to your Coconut source;
  - hover information: types, signatures, and docstrings, plus Coconut's own documentation for built-ins (`fmap`, `reduce`, ...), keywords (`match`, `data`, `where`, ...), and operators (`|>`, `..>`, `$`, `??`, ...);
  - completions (including while the file doesn't compile yet) and signature help;
  - go to definition, type definition, and implementations, find references, highlight references, and rename, across all of the `.coco` files in the workspace;
  - document outline and workspace symbol search, folding, and expanding the selection to what's around it;
  - semantic highlighting (names are colored by what they are) and inlay hints with the types of names that patterns and annotated functions give;
  - quick fixes to make the changes that the compiler suggests (also all at once, or on save), import undefined names, remove unused imports, or suppress a warning with `# NOQA`, and an action that adds the cases that a `match` or `case def` is missing;
  - refactorings that never change what the code does: rewrite nested calls as a pipeline (and back), extract a variable or function, inline a variable, and rewrite lambdas as operator sections or partials (and back), loops as comprehensions, and functions as assignment functions;
  - formatting with Coconut's formatter (`coconut --format`), with versions of Coconut that have one.
- **Jupyter notebooks** (VS Code): all of the above also works in the Coconut cells of notebooks, and across them (see [below](#jupyter-notebooks)).
- **Commands** (VS Code) to show the compiled Python side by side, run or compile the current file, and run cells, selections, and statements in the Coconut interpreter.

| Hover docs for Coconut built-ins, live errors and lint | Completions, even while the line doesn't compile |
| --- | --- |
| ![Hovering over fmap shows its documentation](images/hover.png) | ![Completing the attributes of a data type](images/completion.png) |
| **Pattern-matching functions and the Problems panel** | **Compiled Python, side by side and in sync** |
| ![Hovering over a case def function shows its cases](images/problems.png) | ![The compiled Python for the current line](images/compiled.png) |

For installation instructions for Coconut itself, see [Coconut's documentation](https://coconut.readthedocs.io/en/master/DOCS.html#installation).

## VS Code

1. Install the [Coconut extension](https://marketplace.visualstudio.com/items?itemName=evhub.coconut).
2. Open a `.coco` file. If Coconut isn't installed yet, a notification offers to install it (or install it yourself with `pip install coconut`).
3. The status bar then shows the version of Coconut that's used, and errors, hover, completions, and go to definition work. Click ▷ at the top right of the file to run it.

Coconut runs with the interpreter selected in the [Python extension](https://marketplace.visualstudio.com/items?itemName=ms-python.python). Without that extension, it's the first one that has Coconut of the activated virtual environment, the `.venv` or `venv` around the file, `python3` or `python`, and the one that the `coconut` command runs with (if it's installed with `uv tool` or `pipx`, for example). To use a different one, run `Coconut: Select Interpreter` or set `coconut.languageServer.pythonPath`. If Coconut fails to load, or if its language server can't be started, the status bar and a notification say so. In workspaces that you haven't trusted, Coconut files are only highlighted.

Code intelligence ([jedi](https://github.com/davidhalter/jedi)) and linting ([pyflakes](https://github.com/PyCQA/pyflakes)) come bundled; versions installed in your environment take precedence. For type checking, install Pyright (`pip install pyright`) for the same interpreter.

**Commands** (Command Palette → "Coconut"):

| Command | |
| --- | --- |
| Coconut: Show Compiled Python (`Ctrl+K V`) | Opens the compiled Python beside the editor, scrolled to the current line, updating live as you type |
| Coconut: Run Coconut File | Runs the file in a terminal (`coconut --run --no-write`) |
| Coconut: Compile Coconut File | Compiles the file to a `.py` next to it |
| Coconut: Run Cell (`Ctrl+Enter`, `Cmd+Enter` on macOS) | Runs the cell at the cursor in the Coconut interpreter (see [below](#running-code-in-the-interpreter)) |
| Coconut: Run Cell and Advance (`Shift+Enter`) | Runs the cell at the cursor, then moves to the next cell |
| Coconut: Run Cells Above, Run Cell and Below | Runs every cell above the current one, or the current one and every cell below it |
| Coconut: Run Selection/Line in Coconut Interpreter (`Shift+Enter`) | Runs the selection, or the top-level statement at the cursor (then moves to the next statement) |
| Coconut: Open Coconut Interpreter | Opens the Coconut interpreter that code is run in |
| Coconut: Select Interpreter | Chooses the Python interpreter that Coconut runs with |
| Coconut: Install/Upgrade Coconut in the Selected Interpreter | Runs pip (or uv) for that interpreter, keeping the kind of Coconut installed there: `coconut-develop` is upgraded as `coconut-develop` (not replaced with the `coconut` release), and an editable install is reinstalled from its source directory. For a Python that belongs to the operating system, offers to create a virtual environment for the project |
| Coconut: Restart Language Server | |

**Settings:**

| Setting | Default | |
| --- | --- | --- |
| `coconut.target` | `""` | Python version to target (Coconut's `--target`), e.g. `"3.8"`, `"2.7"` (default: the project's, see below, or else `"sys"`, the Python running Coconut) |
| `coconut.strict` | `false` | Coconut's `--strict` style checks (also on if the project turns them on) |
| `coconut.cells.codeLens` | `true` | Show Run Cell and Run Above/Below links on `# %%` lines |
| `coconut.languageServer.enabled` | `true` | Start the language server |
| `coconut.languageServer.server` | `"auto"` | `"auto"`: the newer of Coconut's own `coconut --lsp`, if the installed Coconut has it, and the bundled server; or `"coconut"` / `"bundled"` (see [below](#which-language-server-runs)) |
| `coconut.languageServer.pythonPath` | `""` | Interpreter with Coconut installed (default: see above) |
| `coconut.languageServer.lint` | `true` | Lint compiled code with pyflakes |
| `coconut.languageServer.pyright` | `"auto"` | Type-check with Pyright on open/save: `"auto"` (whenever Pyright is installed: `pip install pyright`), `true`, or `false` |
| `coconut.languageServer.mypy` | `false` | Type-check with mypy on open/save (needs `pip install mypy`) |
| `coconut.languageServer.compileTimeout` | `60` | Seconds before giving up on compiling a file |
| `coconut.languageServer.command` | `[]` | Advanced: a custom command to start a language server |

The `target`, `strict`, and `pure` options under `[tool.coconut]` in the project's `pyproject.toml` (see [Coconut's documentation](https://coconut.readthedocs.io/en/latest/DOCS.html#project-configuration)) apply in the editor too.

To format Coconut files and make the changes that Coconut suggests whenever you save them, add this to your settings:

```json
"[coconut]": {
    "editor.formatOnSave": true,
    "editor.codeActionsOnSave": {"source.fixAll": "explicit"}
}
```

### Running code in the interpreter

As with Python files in the Jupyter extension, a `# %%` line starts a cell:

```coconut
# %%
data Point(x, y)

# %%
points = [Point(1, 2), Point(3, 4)]
points |> map$(.x) |> sum |> print
```

Each cell's marker line has Run Cell and Run Above (or Run Below) links, `Ctrl+Enter` (`Cmd+Enter` on macOS) runs the cell at the cursor, and `Shift+Enter` runs it and moves to the next cell. In a file without cells, `Shift+Enter` runs the selection, or the top-level statement at the cursor (a whole function or `match` block, say) and moves to the next statement.

Code runs in a Coconut interpreter in the terminal, using the same interpreter as the language server, the `coconut.target` and `coconut.strict` settings, and the directory of the first file run as its working directory. The interpreter keeps its state between runs, so later cells can use what earlier ones defined; to start over, close its terminal (or enter `exit()`).

### Jupyter notebooks

Installing Coconut also installs a Coconut kernel for Jupyter. To use it, install the [Jupyter extension](https://marketplace.visualstudio.com/items?itemName=ms-toolsai.jupyter), open or create a notebook, and choose the Coconut kernel with Select Kernel at the top right. The notebook's cells then become Coconut cells, and are run with that kernel (including with `Ctrl+Enter` and `Shift+Enter`).

The Coconut cells of a notebook are analyzed together, in the order that they're in in the notebook:

- Errors, completions, hover information, go to definition, find references, rename, quick fixes, refactorings, and so on work in cells as they do in files, and across cells. An error in one cell doesn't take anything away from the others.
- `%magics`, `!commands`, and `obj?` aren't errors, and neither is what's only normal in notebooks, such as `await` outside of a function, imports that aren't used yet, or using a name that a later cell defines.
- `Coconut: Show Compiled Python` shows the compiled Python for the whole notebook.
- To format a notebook whenever you save it, turn on `notebook.formatOnSave.enabled`.
- The [commands](#command-line) and MCP tools work on notebooks too, e.g. to check one for errors in CI.
- In a notebook that uses a Python kernel, `%%coconut` cells (after `%load_ext coconut`) get all of this too once you set their language to Coconut, at the bottom right of the cell.

This needs either the bundled language server, which is the default with Coconut 3.4.0 and older, or a version of Coconut whose own one supports notebooks (see [below](#which-language-server-runs)).

## Sublime Text

Install the [Coconut package](https://packagecontrol.io/packages/Coconut) for syntax highlighting and build systems ("Run file", "Check file for errors", ...). For the language server, also install the [LSP package](https://packagecontrol.io/packages/LSP) and Coconut, plus optionally jedi and pyflakes for code intelligence and linting:

```bash
pip install coconut jedi pyflakes
```

The Coconut language server then starts automatically for Coconut files, using `python3` (`python` on Windows). To use a specific interpreter, open Preferences → Package Settings → Coconut → LSP Settings and set:

```json
{
    "command": ["/path/to/venv/bin/python", "${server_path}"]
}
```

LSP: Format File formats a Coconut file with Coconut's formatter (with a version of Coconut that has one); to do that whenever you save, set `"lsp_format_on_save": true` in Preferences → Package Settings → LSP → Settings. Semantic highlighting and inlay hints are off by default in the LSP package; to turn them on, set `"semantic_highlighting": true` and `"show_inlay_hints": true` there.

## AI agents

The language server, a [Model Context Protocol](https://modelcontextprotocol.io) server, and a command-line interface all make Coconut tooling available to AI coding agents. They need Python 3 with Coconut installed (`pip install coconut jedi pyflakes`).

### Claude Code

The Claude Code plugin for Coconut lives in the [Coconut repository](https://github.com/evhub/coconut), versioned with the compiler. It runs Coconut's own language server (`coconut --lsp`) and MCP server (`coconut --mcp`), and includes a skill built on `coconut --ai-docs`. It needs Coconut 3.4.0 or later (`pip install -U "coconut[lsp]"`):

```
/plugin marketplace add evhub/coconut
/plugin install coconut@coconut
```

### Other agents (MCP)

Any MCP-capable agent (Cursor, Codex, VS Code Copilot, Claude Desktop, ...) can use the Coconut MCP server. With Coconut 3.4.0 or later, use `"command": "coconut", "args": ["--mcp"]`. With an older Coconut, clone this repository and add a stdio server to your agent's MCP configuration:

```json
{
    "mcpServers": {
        "coconut": {
            "command": "python3",
            "args": ["/path/to/sublime-coconut/server/coconut_language_server.py", "mcp"]
        }
    }
}
```

Tools: `coconut_check` (errors and warnings for a file, directory, or snippet, type-checked with Pyright when it's installed, or optionally with mypy), `coconut_compile` (the Python a snippet compiles to), `coconut_format` (format a snippet, or files in place, with Coconut's formatter), `coconut_docs` (Coconut documentation for any built-in, keyword, or operator), `coconut_hover`, `coconut_definition`, `coconut_references`, `coconut_symbols`, and `coconut_missing_cases` (the cases that `match` blocks and `case def`s don't handle, with the code to add).

### Command line

The same features are available as one-shot commands, for scripts, CI, and agents without MCP support. Positions are 1-based; add `--json` for machine-readable output.

```bash
python3 server/coconut_language_server.py check src/              # exit code 1 if there are errors
python3 server/coconut_language_server.py check src/ --pyright    # also type-check with Pyright (or --mypy)
python3 server/coconut_language_server.py compile file.coco --no-line-comments
python3 server/coconut_language_server.py hover file.coco 12 5
python3 server/coconut_language_server.py definition file.coco 12 5
python3 server/coconut_language_server.py references file.coco 12 5
python3 server/coconut_language_server.py implementations file.coco 12 5
python3 server/coconut_language_server.py symbols file.coco
python3 server/coconut_language_server.py missing-cases src/      # what match blocks and case defs don't handle, and the cases to add
python3 server/coconut_language_server.py format src/ --check      # list files that would be reformatted (without --check: reformat them)
python3 server/coconut_language_server.py docs "|>"
```

The commands that take files also work on Jupyter notebooks, including the ones in directories. Positions in a notebook are in a cell, as in `notebook.ipynb:cell 3:2:5` for line 2, column 5 of the third cell (counting all of its cells):

```bash
python3 server/coconut_language_server.py check notebook.ipynb --pyright
python3 server/coconut_language_server.py definition notebook.ipynb 2 5 --cell 3
```

### Other editors

Any editor with LSP support (Neovim, Helix, Emacs, Zed, ...) can use the language server: run `python3 /path/to/sublime-coconut/server/coconut_language_server.py` (LSP over stdio) for files with the `coconut` language ID. Initialization options (also accepted through `workspace/didChangeConfiguration`): `target`, `strict`, `lint`, `pyright` (`true`, `false`, or `"auto"`), `mypy`, `compileTimeout`, `python`, and `showsStatus` (`true` if the editor shows by itself that Coconut isn't installed or can't be loaded, going by the server's `coconut/status` notifications). `target` and `strict` can also be set by the project's `[tool.coconut]` configuration. The server analyzes code using the packages in your project's environment even if Coconut is installed somewhere else (e.g. as a tool, with `uv tool install coconut` or `pipx`): the one that `python` names (an interpreter or environment directory, relative to the workspace folder), or else the activated virtual environment (`VIRTUAL_ENV`), or else the nearest `.venv` or `venv` in the file's directory or one of its parents. It finds the packages from the directories they're in, without running anything there, except that mypy runs the environment's interpreter. Editors that send notebooks to language servers (LSP 3.17) get all of this in their Coconut cells too. The server also answers `coconut/compiled` (`{textDocument: {uri}}` → the compiled Python, which is all of the notebook's for a cell of one) and `coconut/info` requests.

## Which language server runs

Coconut has its own language server, `coconut --lsp`, which is this repository's language server, merged into Coconut and versioned with the compiler (install it with `pip install -U "coconut[lsp]"`; it runs on Python 3.8+). The editor packages and the launcher (`server/coconut_language_server.py`) use whichever is newer: Coconut's own, or the one that's bundled here, which gets the same changes. So you always get the newest features with the released versions of Coconut, and the server that goes with the compiler with new development versions. To choose explicitly, set `coconut.languageServer.server` in VS Code to `"coconut"` or `"bundled"`, or pass `--server coconut|bundled` to the launcher.

## How the bundled language server works

The server (in [`server/`](server), pure Python with no dependencies besides Coconut) compiles each open file with the Coconut compiler in a background worker process, reporting the compiler's errors and warnings. For code intelligence, it runs jedi on the compiled Python and maps positions back to the Coconut source using the line-number comments the compiler emits. When the file doesn't compile (as while typing), it analyzes the most recent version that did, with the code being typed spliced in at the matching scope, and neutralizes broken lines so the rest of the file stays analyzable.

## Development

```bash
make test           # language server tests (pip install -r server/requirements.txt pytest)
make test-vscode    # VS Code integration tests (needs Node.js; uses xvfb-run on Linux)
make package        # build the .vsix (bundles jedi/pyflakes via scripts/vendor.py)
make docs-data      # regenerate hover docs from Coconut's DOCS.md
```

Syntax highlighting is generated from [`sublime_coconut/specification.py`](sublime_coconut/specification.py) with `python build.py` (requires [tmtools](https://github.com/evhub/tmtools)). See [AGENTS.md](AGENTS.md) for a guide to the codebase.

Credits:
- VSCode integration based on [kobarity](https://github.com/kobarity)'s [Coconut VSCode package](https://github.com/kobarity/vsce-coconut).
- Python syntax highlighting based on [petervaro](https://github.com/petervaro)'s [Python highlighter](https://github.com/petervaro/python).
