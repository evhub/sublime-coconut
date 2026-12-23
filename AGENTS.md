# Working on sublime-coconut

Editor support for the [Coconut](https://github.com/evhub/coconut) language: a VS Code extension, a Sublime Text package, and a language server (plus MCP server and CLI), all in one repository.

Coconut has its own language server, `coconut --lsp` (`coconut/lsp/` in the Coconut repo; this repository's server, merged in at `coconut-develop` 3.2.0.post0.dev20), which is canonical: the launcher (`server/coconut_language_server.py`, `--server auto` by default) runs it whenever the full-featured one is installed (`import coconut.lsp.mcp` works; older pygls-based versions don't count) and otherwise falls back to the bundled server in `server/coconut_ls/`, so released versions of Coconut keep full support. Make new server features in Coconut first and port them back here. The Claude Code plugin lives in the Coconut repo.

## Layout

| Path | What |
| --- | --- |
| `sublime_coconut/specification.py` | Source of the syntax grammar. `python build.py` (needs [tmtools](https://github.com/evhub/tmtools)) regenerates `langs/Coconut.tmLanguage`; if tmtools isn't available, make the identical edit in both files. |
| `langs/`, `*.tmPreferences`, `snippets/`, `*.sublime-*`, `coconut_lsp.py` | Sublime Text package (`coconut_lsp.py` registers the language server with the LSP package). `.no-sublime-package` makes Package Control unpack the package so `server/` can run. |
| `package.json`, `extension.js`, `language-configuration.json`, `snippets.json` | VS Code extension. `installation.js` describes the Coconut installation from the server's `coconut/status` (not installed vs. installed but failed to load) and picks the pip command that installs or upgrades it without replacing a different installation (e.g. `coconut-develop` or an editable install). |
| `cells.js`, `server/coconut_repl.py` | VS Code's Run Cell/Selection commands: `cells.js` finds cells (`# %%`) and top-level statements; `coconut_repl.py` starts the Coconut interpreter, says when it's ready for input, and runs each bracketed paste the extension sends as a whole. |
| `server/coconut_language_server.py` | Entry point for the language server, CLI, and MCP server. |
| `server/coconut_ls/` | The server package (stdlib only; jedi and pyflakes optional). |
| `server/tests/` | pytest suite: end-to-end LSP tests over stdio, MCP/CLI tests, unit tests. |
| `test/` | VS Code integration tests (drive a real VS Code via `@vscode/test-electron`), and unit tests for `cells.js` and `installation.js` in `test/unit/`. |
| `scripts/vendor.py` | Bundles jedi/parso/pyflakes into `server/vendor/` (not committed) for the `.vsix`. |
| `scripts/generate_docs.py` | Regenerates `server/coconut_ls/data/docs.json` (hover docs) from Coconut's `DOCS.md`. |

## Server architecture (`server/coconut_ls/`)

- `protocol.py`: JSON-RPC framing over stdio. `stdout` is reserved for protocol messages; `sys.stdout` is redirected to stderr. Set `COCONUT_LS_LOG=/path` to log every message.
- `server.py`: LSP handlers. Documents use full text sync. A compile thread debounces changes and sends compiles to `worker.py` (a child process, killed on timeout). After a failed compile, `repaired_compile` neutralizes broken lines (`compiler.repair_source`) so analysis keeps working.
- `compiler.py`: runs Coconut (`coconut.api.parse(code, "sys")` with `line_numbers=True`), converts `CoconutSyntaxError`s and captured warnings into diagnostics, lints compiled code with pyflakes. The worker enables Coconut's incremental parsing for inputs under 20KB (much faster recompiles). `format_document` runs Coconut's formatter (`coconut.formatter`, only in newer versions of Coconut) for document formatting and the `format` CLI command/`coconut_format` MCP tool.
- `sourcemap.py`: maps positions between Coconut source and compiled Python using the `#N (line in Coconut source)` comments plus identifier occurrence matching; `LineDiff` maps lines between the current text and the last successfully compiled text.
- `intel.py`: jedi on the compiled code (`Analyzer`): hover, completion, signatures, definitions, references, rename. If the cursor's line changed since the last good compile, the expression under the cursor is spliced into the compiled code (`Analyzer.splice`).
- `overlay.py`: a mirror of the workspace (in a private per-user cache directory) where the Coconut modules a document imports are compiled to `.py` next to copies of the real `.py` files, so jedi and the type checkers can follow imports of uncompiled `.coco` modules; results in the mirror are mapped back to the real files.
- `typecheck.py`: Pyright (setting `pyright`: `"auto"` by default, i.e. whenever it's installed) and optional mypy (setting `mypy`) runs over the compiled document in the mirror, on open/save in its own thread. Generated from Coconut's `coconut/lsp/typecheck.py` with relative imports.
- `typecheck_messages.py`: rewrites type checkers' messages about Coconut's internals (e.g. `_coconut_operator_section[...]`) in terms of the Coconut code. A copy of Coconut's `coconut/typecheck_messages.py` (without its `coconut.root` import, and with a check, after `tuple_type_hints`, that keeps it from suggesting `(;)` where the installed Coconut can't parse it); `test_typecheck_messages_match_coconut` checks that they agree.
- `symbols.py`: document symbols from the compiled AST; regex index for workspace symbols and cross-file fallbacks.
- `docs.py`: lookup/formatting of the generated Coconut docs; `cli.py` and `mcp.py` reuse everything above in-process via `cli.Engine`.

Keep the server compatible with Python 3.8+ (no newer syntax) and free of required third-party dependencies.

## Testing

```bash
cd server && python -m pytest tests            # needs: pip install -r server/requirements.txt pytest
npm run test:unit                              # cells.js, installation.js
COCONUT_TEST_PYTHON=$(which python) xvfb-run -a npm run test:vscode   # after npm install && python scripts/vendor.py
```

Add an end-to-end test in `server/tests/test_server.py` for every LSP feature change. `server/tests/test_grammar.py` checks that the grammar highlights every built-in, keyword, and string prefix of the installed Coconut, so when Coconut adds one, the CI job against `coconut-develop` fails until `sublime_coconut/specification.py` (or `common.py`) highlights it too; for other new syntax, check the highlighting by hand. After Coconut's `DOCS.md` changes, run `python scripts/generate_docs.py` to update the hover docs. `snippets.json` is compiled by `test_units.py`, so every snippet must compile without warnings or deprecations. Check UX changes in a real VS Code too: the integration tests run headless under `xvfb-run`, and ImageMagick's `import -window root` can screenshot the Xvfb display.

The tests run against whatever Coconut is importable, from old releases to `coconut-develop`, and newer versions of Coconut add warnings (such as unused-import warnings for re-exports) and notes. So assert on error-severity diagnostics only (`severity == 1`), and skip tests of features that only newer versions have unless those features are importable (e.g. `pytest.importorskip("coconut.typecheck_messages")`).

When type checking is on, the bundled server (like `coconut --pyright`/`--mypy`) links the stubs of the Coconut it uses into `$COCONUT_HOME/.coconut_stubs` (`COCONUT_HOME` defaults to `~`). Running these tests at the same time as a type-checked Coconut run from another checkout makes them break each other, so give each its own `COCONUT_HOME`.

The default branch is `master`; base pull requests on it.

## Releasing

Bump `version` in `package.json` and add a `CHANGELOG.md` entry. When that reaches `master`, the Release workflow (`.github/workflows/release.yml`) creates the `vX.Y.Z` tag (pushing the tag yourself works too), builds the `.vsix`, creates a GitHub release, and publishes to the VS Code Marketplace and Open VSX using the `VSCE_PAT` and `OVSX_PAT` repository secrets. Each publishing step is skipped with a warning if its secret is missing; re-run the workflow after adding it, and already-published steps are skipped. Package Control picks up the tag for Sublime Text. `make publish` does the same publishing locally.
