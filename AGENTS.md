# Working on sublime-coconut

Editor support for the [Coconut](https://github.com/evhub/coconut) language: a VS Code extension, a Sublime Text package, and a language server (plus MCP server and CLI), all in one repository.

Coconut has its own language server, `coconut --lsp` (`coconut/lsp/` in the Coconut repo; this repository's server, merged in at `coconut-develop` 3.2.0.post0.dev20), which is canonical. The launcher (`server/coconut_language_server.py`, `--server auto` by default) runs whichever is newer of it and the bundled server in `server/coconut_ls/` (Coconut's own if they're the same), so that everyone gets the newest features, including with released versions of Coconut. So the bundled server has to do everything that Coconut's own does: when you copy changes over, copy all of them. `COCONUT_VERSION` in `server/coconut_ls/__init__.py` says which version of Coconut's server the bundled one is the same as: update it, and the line about it in `CHANGELOG.md`, whenever you do (a test checks that they agree). Make new server features in Coconut first and port them back here. The Claude Code plugin lives in the Coconut repo.

## Layout

| Path | What |
| --- | --- |
| `sublime_coconut/specification.py` | Source of the syntax grammar. `python build.py` (needs [tmtools](https://github.com/evhub/tmtools)) regenerates `langs/Coconut.tmLanguage`, which is what both VS Code and Sublime Text use (it also writes a test copy to `~/AppData`, so set `HOME` to somewhere temporary); if tmtools isn't available, make the identical edit in both files (`test_grammar_matches_specification` checks that they agree). `common.py` has the parts that aren't specific to Coconut, such as strings and operators. A rule with a `begin` has to end by itself in code that's valid, or it changes the highlighting of the rest of the file, and what's in it has to end where it does. Don't use `\b` in lookbehinds, which old versions of Oniguruma don't allow. |
| `langs/`, `*.tmPreferences`, `snippets/`, `*.sublime-*`, `coconut_lsp.py` | Sublime Text package (`coconut_lsp.py` registers the language server with the LSP package). `.no-sublime-package` makes Package Control unpack the package so `server/` can run. |
| `package.json`, `extension.js`, `language-configuration.json`, `snippets.json` | VS Code extension. `installation.js` describes the Coconut installation from the server's `coconut/status` (not installed vs. installed but failed to load) and picks the pip command that installs or upgrades it without replacing a different installation (e.g. `coconut-develop` or an editable install), or uv where there's no pip. `interpreters.js` finds interpreters that have Coconut when the Python extension isn't there to say which one to use. `project.js` reads what the extension needs from the project's `[tool.coconut]` table. `goto.js` answers go to definition and the like while the server is starting. `notebooks.js` finds the notebook that a cell is in and the cells to make Coconut ones when the Coconut kernel is selected; the cells of notebooks are documents of their own to VS Code (with the scheme `vscode-notebook-cell`), so use `uriOf(document)` for the file that a document is in, and don't let a language server without `notebookDocumentSync` see them. Nothing in a workspace that isn't trusted can be run, so anything new that runs something has to check `isTrusted()`. |
| `cells.js`, `server/coconut_repl.py` | VS Code's Run Cell/Selection commands: `cells.js` finds cells (`# %%`) and top-level statements; `coconut_repl.py` starts the Coconut interpreter, says when it's ready for input, and runs each bracketed paste the extension sends as a whole. |
| `server/coconut_language_server.py` | Entry point for the language server, CLI, and MCP server. |
| `server/coconut_ls/` | The server package (stdlib only; jedi and pyflakes optional). |
| `server/tests/` | pytest suite: end-to-end LSP tests over stdio, MCP/CLI tests, unit tests. |
| `test/` | VS Code integration tests (drive a real VS Code via `@vscode/test-electron`), and unit tests in `test/unit/` for the files that don't need VS Code to be loaded (all but `extension.js`), including the grammar. |
| `scripts/vendor.py` | Bundles jedi/parso/pyflakes into `server/vendor/` (not committed) for the `.vsix`. |
| `scripts/generate_docs.py` | Regenerates `server/coconut_ls/data/docs.json` (hover docs) from Coconut's `DOCS.md`. |

## Server architecture (`server/coconut_ls/`)

- `protocol.py`: JSON-RPC framing over stdio. `stdout` is reserved for protocol messages; `sys.stdout` is redirected to stderr. Set `COCONUT_LS_LOG=/path` to log every message.
- `server.py`: LSP handlers. Documents use full text sync. A compile thread debounces changes and sends compiles to `worker.py` (a child process, killed on timeout). After a failed compile, `repaired_compile` neutralizes broken lines (`compiler.repair_source`) so analysis keeps working.
- `compiler.py`: runs Coconut (`coconut.api.parse(code, "sys")` with `line_numbers=True`), converts `CoconutSyntaxError`s and captured warnings into diagnostics, lints compiled code with pyflakes. The worker enables Coconut's incremental parsing for inputs under 20KB (much faster recompiles). `format_document` runs Coconut's formatter (`coconut.formatter`, only in newer versions of Coconut) for document formatting and the `format` CLI command/`coconut_format` MCP tool.
- `sourcemap.py`: maps positions between Coconut source and compiled Python using the `#N (line in Coconut source)` comments plus identifier occurrence matching; `LineDiff` maps lines between the current text and the last successfully compiled text.
- `scopes.py`: works out what each name in a file refers to from its source, without compiling it (`FileScopes`): tokens, statements, scopes, and where each name is bound and used. It reads Python files too, and files with errors in them.
- `resolve.py`: follows names to other files (`Resolver`): finds the workspace's source files and what modules are called in them, works out enough types to find attributes, and gives definitions, type definitions, implementations, references, and whether something can be renamed. What it can't find in the workspace is an `External` (Python code for it), which `intel.py` asks jedi about.
- `intel.py`: the code intelligence for a document (`Analyzer`): definitions, references, rename, etc. with `resolve.py`, and hover, completion, and signatures with jedi on the compiled code. If the cursor's line changed since the last good compile, the expression under the cursor is spliced into the compiled code (`Analyzer.splice`).
- `cases.py` (what a `match` or `case def` is missing, and writing it), `imports.py` (what could be imported for an undefined name, and where), `semantic.py` (semantic tokens), `hints.py` (inlay hints), and `folding.py` (folding and selection ranges): features that only read the source, using `scopes.py` and `resolve.py`. They're copies of the files with the same names in Coconut's `coconut/lsp/`, as are `scopes.py`, `resolve.py` (with a check in `item` for what older versions' stubs don't say about `takewhile` and `dropwhile`), and `environment.py` (which finds the environment that the project's packages are in).
- `overlay.py`: a mirror of the workspace (in a private per-user cache directory) where the Coconut modules a document imports are compiled to `.py` next to copies of the real `.py` files, so jedi and the type checkers can follow imports of uncompiled `.coco` modules; results in the mirror are mapped back to the real files.
- `typecheck.py`: Pyright (setting `pyright`: `"auto"` by default, i.e. whenever it's installed) and optional mypy (setting `mypy`) runs over the compiled document in the mirror, on open/save in its own thread. Generated from Coconut's `coconut/lsp/typecheck.py` with relative imports.
- `typecheck_messages.py`: rewrites type checkers' messages about Coconut's internals (e.g. `_coconut_operator_section[...]`) in terms of the Coconut code. A copy of Coconut's `coconut/typecheck_messages.py` (without its `coconut.root` import, and with a check, after `tuple_type_hints`, that keeps it from suggesting `(;)` where the installed Coconut can't parse it); `test_typecheck_messages_match_coconut` checks that they agree.
- `symbols.py`: document symbols from the compiled AST, with their ranges from the source; regex index for workspace symbols and cross-file fallbacks.
- `notebook.py`: notebook documents. The Coconut cells of a notebook are put together into one document (`combine`, with the magics masked), which everything else treats as a file, and `Layout` maps positions between it and the cells. `compile_cells` compiles them so that a cell with an error doesn't take away the others, and `cell_diagnostics` leaves out what's normal in a notebook.
- `notebooks.py`: which of a notebook's cells are Coconut and what in them is magics, and formatting `.ipynb` files. Both are copies of Coconut's (`coconut/lsp/notebook.py` and `coconut/notebooks.py`) with relative imports.
- `docs.py`: lookup/formatting of the generated Coconut docs; `cli.py` and `mcp.py` reuse everything above in-process via `cli.Engine`.

Keep the server compatible with Python 3.8+ (no newer syntax) and free of required third-party dependencies.

## Testing

```bash
cd server && python -m pytest tests            # needs: pip install -r server/requirements.txt pytest
npm run test:unit                              # after npm install
COCONUT_TEST_PYTHON=$(which python) xvfb-run -a npm run test:vscode   # after npm install && python scripts/vendor.py
```

Add an end-to-end test in `server/tests/test_server.py` for every LSP feature change. `server/tests/test_grammar.py` checks that the grammar highlights every built-in, keyword, and string prefix of the installed Coconut, so when Coconut adds one, the CI job against `coconut-develop` fails until `sublime_coconut/specification.py` (or `common.py`) highlights it too; for other new syntax, add the scopes that it should have to `test/unit/grammar.test.js`, which highlights code with the library that VS Code uses. After Coconut's `DOCS.md` changes, run `python scripts/generate_docs.py` to update the hover docs. `snippets.json` is compiled by `test_units.py`, so every snippet must compile without warnings or deprecations. Check UX changes in a real VS Code too: the integration tests run headless under `xvfb-run`, and ImageMagick's `import -window root` can screenshot the Xvfb display.

The tests run against whatever Coconut is importable, from old releases to `coconut-develop`, and newer versions of Coconut add warnings (such as unused-import warnings for re-exports) and notes. So assert on error-severity diagnostics only (`severity == 1`), and skip tests of features that only newer versions have unless those features are importable (e.g. `pytest.importorskip("coconut.typecheck_messages")`).

When type checking is on, the bundled server (like `coconut --pyright`/`--mypy`) links the stubs of the Coconut it uses into `$COCONUT_HOME/.coconut_stubs` (`COCONUT_HOME` defaults to `~`). Running these tests at the same time as a type-checked Coconut run from another checkout makes them break each other, so give each its own `COCONUT_HOME`.

The default branch is `master`; base pull requests on it.

## Releasing

Bump `version` in `package.json` and add a `CHANGELOG.md` entry. When that reaches `master`, the Release workflow (`.github/workflows/release.yml`) creates the `vX.Y.Z` tag (pushing the tag yourself works too), builds the `.vsix`, creates a GitHub release, and publishes to the VS Code Marketplace and Open VSX using the `VSCE_PAT` and `OVSX_PAT` repository secrets. Each publishing step is skipped with a warning if its secret is missing; re-run the workflow after adding it, and already-published steps are skipped. Package Control picks up the tag for Sublime Text. `make publish` does the same publishing locally.
