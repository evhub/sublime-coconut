"""End-to-end tests of the language server over stdio."""

import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from coconut_ls import resolve
from coconut_ls.cli import Engine
from coconut_ls.compiler import compile_coconut, lint_compiled
from coconut_ls.intel import Analyzer, jedi_available
from coconut_ls.refactor import Refactorer
from coconut_ls.resolve import Cancelled
from coconut_ls.scopes import FileScopes, Reader
from coconut_ls.server import to_text_edits
from lsp_client import (
    BROKEN_COCONUT, BROKEN_COCONUT_ERROR, LspClient, LspError, coconut_collects_strict_errors, coconut_compiles, coconut_explains_keyword_names, coconut_finds_all_errors, coconut_has_case_data,
    coconut_has_matches_sections, coconut_has_project_config, coconut_has_union, coconut_knows_init_files, coconut_lists_redefined_builtins, coconut_says_what_turned_on, coconut_suggests_fixes, make_coconut_venv, make_venv, without_virtual_env,
)

# (finding what names are has a time limit, which these tests shouldn't depend on when the computer is busy)
resolve.INFER_TIME = 30

MAIN = textwrap.dedent('''\
    import os
    from helpers import double

    data Point(x, y):
        def norm(self) = (self.x**2 + self.y**2)**0.5

    def add(a, b) = a + b

    match def fact(0) = 1
    addpattern def fact(n) = n * fact(n - 1)

    result = [1, 2, 3] |> map$(x => x * 2) |> list
    p = Point(1, 2)
    print(p.norm(), os.path.join("a", "b"), result |> fmap$(double), add(1, 2))
''')

HELPERS = textwrap.dedent('''\
    def double(x) = x * 2

    def triple(x) = x * 3
''')


UNFORMATTED = "def f( x ) = x+1\nclass A:\n\n    y=[1,2]\nprint(f(1) , A.y)\n"
FORMATTED = "def f(x) = x + 1\n\n\nclass A:\n    y = [1, 2]\n\n\nprint(f(1), A.y)\n"

has_formatter = importlib.util.find_spec("coconut.formatter") is not None


def formatter_has_line_length():
    """Whether Coconut's formatter takes its line length from the project's [tool.coconut] configuration."""
    try:
        from coconut.formatter import configured_line_length  # NOQA
    except ImportError:
        return False
    return True


def formatter_has_line_ranges():
    """Whether Coconut's formatter can format just the statements on some lines."""
    try:
        from coconut.formatter import mark_line_ranges  # NOQA
    except ImportError:
        return False
    return True


LONG_LINE = "value = some_function(argument_number_one, argument_number_two, argument_number_three, x)\n"
LONG_LINE_SPLIT = "value = some_function(\n    argument_number_one, argument_number_two, argument_number_three, x\n)\n"


def pos(text, line, needle, offset=0, nth=0):
    """Position of the nth occurrence of needle on (0-based) line, plus offset."""
    src = text.splitlines()[line]
    idx = -1
    for _ in range(nth + 1):
        idx = src.index(needle, idx + 1)
    return {"line": line, "character": idx + offset}


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("proj")
    (root / "main.coco").write_text(MAIN)
    (root / "helpers.coco").write_text(HELPERS)
    return str(root)


@pytest.fixture(scope="module")
def client(project):
    c = LspClient(project)
    yield c
    c.close()


@pytest.fixture(scope="module")
def main_uri(client, project):
    uri = client.open(os.path.join(project, "main.coco"), MAIN)
    diags = client.diagnostics(uri)
    assert [d for d in diags if d["severity"] == 1] == []
    return uri


def td(uri):
    return {"uri": uri}


def rng(start_line, start_col, end_line, end_col):
    return {"start": {"line": start_line, "character": start_col}, "end": {"line": end_line, "character": end_col}}


def apply_edits(text, edits):
    """Apply LSP text edits (which don't overlap) to text."""
    lines = text.split("\n")

    def offset(pos):
        return sum(len(line) + 1 for line in lines[:pos["line"]]) + pos["character"]

    for edit in sorted(edits, key=lambda edit: offset(edit["range"]["start"]), reverse=True):
        text = text[:offset(edit["range"]["start"])] + edit["newText"] + text[offset(edit["range"]["end"]):]
    return text


def test_capabilities(client):
    caps = client.init_result["capabilities"]
    for cap in ("hoverProvider", "completionProvider", "definitionProvider", "referencesProvider",
                "documentSymbolProvider", "workspaceSymbolProvider", "renameProvider", "signatureHelpProvider",
                "declarationProvider", "typeDefinitionProvider", "implementationProvider"):
        assert caps[cap]
    assert caps["documentFormattingProvider"] == has_formatter
    assert bool(caps["documentRangeFormattingProvider"]) == formatter_has_line_ranges()


def test_syntax_error_diagnostic(client, project):
    text = "x = 1\ny = (1 +\nz = 3\n"
    uri = client.open(os.path.join(project, "broken.coco"), text)
    diags = client.diagnostics(uri)
    errors = [d for d in diags if d["severity"] == 1]
    assert len(errors) == 1
    assert "unclosed" in errors[0]["message"]
    assert errors[0]["range"]["start"] == {"line": 1, "character": 4}
    # fix it: diagnostics clear
    client.change(uri, "x = 1\ny = (1 + 2)\nz = 3\n", 2)
    assert [d for d in client.diagnostics(uri, version=2) if d["severity"] == 1] == []


@pytest.mark.skipif(not coconut_finds_all_errors(), reason="needs a version of Coconut that finds every syntax error")
def test_all_syntax_errors(client, project):
    text = "x = 1 +\ndef f(y):\n    return y\nz = 5 5\na = (1\nb = f(z)\nc = 2 *\n"
    uri = client.open(os.path.join(project, "all_broken.coco"), text)

    def error_lines(diags):
        return [d["range"]["start"]["line"] for d in diags if d["severity"] == 1]

    def wait_for_errors(version, lines):
        """Wait for the errors to be on exactly these lines, returning the lines of the ones that were shown before that."""
        shown = []
        while True:
            shown.append(error_lines(client.diagnostics(uri, version=version)))
            if shown[-1] == lines:
                return shown[:-1]

    # the first one that's found is shown without waiting for the rest
    assert wait_for_errors(1, [0, 3, 4, 6]) == [[4]]
    # the rest stay while they're being looked for again
    text = "# comment\n" + text.replace("5 5", "5")
    client.change(uri, text, 2)
    assert wait_for_errors(2, [1, 5, 7]) == [[5, 1, 7]]
    # and go away once they're all fixed
    text = text.replace("1 +", "1").replace("(1", "1").replace("2 *", "2")
    client.change(uri, text, 3)
    assert wait_for_errors(3, []) == []
    # nothing but the first one is looked for if there's only one
    client.change(uri, text + "d = 5 5\n", 4)
    assert wait_for_errors(4, [8]) == []


@pytest.mark.skipif(not coconut_suggests_fixes(), reason="needs a version of Coconut whose errors and warnings suggest how to fix them")
def test_suggested_fixes(client, project):
    # quick fixes that make the changes Coconut's errors and warnings suggest
    keyword_name_fixes = (
        ("match_colon_fix.coco", "xs = [1, 2]\nif xs :match [a, b] = xs\n", "xs = [1, 2]\nif xs: :match [a, b] = xs\n"),
        ("matches_dict_fix.coco", "x = (1, 2)\ny = {x :matches (1, 2)}\n", "x = (1, 2)\ny = {(x matches (1, 2))}\n"),
    ) if coconut_explains_keyword_names() else ()
    for name, text, fixed in keyword_name_fixes + (
        ("and_fix.coco", "x = y = 1\nif x && y:\n    pass\n", "x = y = 1\nif x and y:\n    pass\n"),
        ("elif_fix.coco", "x = 1\nif x:\n    pass\nelsif x == 2:\n    pass\n", "x = 1\nif x:\n    pass\nelif x == 2:\n    pass\n"),
        ("true_fix.coco", "x = true\n", "x = True\n"),
        ("map_fix.coco", 'xs = ["\U0001F600"]\nys = ["\U0001F600"] |> map(str) |> list\n', 'xs = ["\U0001F600"]\nys = ["\U0001F600"] |> map$(str) |> list\n'),
    ):
        uri = client.open(os.path.join(project, name), text)
        diags = [d for d in client.diagnostics(uri) if (d.get("data") or {}).get("fix")]
        assert len(diags) == 1, (name, client.diagnostics(uri))
        actions = client.request("textDocument/codeAction", {
            "textDocument": td(uri), "range": diags[0]["range"], "context": {"diagnostics": diags},
        })
        fix, = [a for a in actions if a.get("isPreferred") and a["title"].startswith(("Replace ", "Remove "))]
        assert "edit" in fix and fix["edit"]["changes"][uri][0]["range"] == diags[0]["data"]["fix"]["range"]
        if "\U0001F600" not in text:  # (which take two UTF-16 code units)
            assert apply_edits(text, fix["edit"]["changes"][uri]) == fixed, name
        else:
            assert fix["edit"]["changes"][uri][0]["range"] == rng(1, 15, 1, 23), fix
    # (all at once, as with VS Code's "source.fixAll" on save)
    assert "source.fixAll" in client.init_result["capabilities"]["codeActionProvider"]["codeActionKinds"]
    text = "xs = [1]\nys = xs |> map(str) |> list()\ns = f{}\n"
    uri = client.open(os.path.join(project, "fix_all.coco"), text)
    client.diagnostics(uri)
    actions = client.request("textDocument/codeAction", {
        "textDocument": td(uri), "range": rng(0, 0, 0, 0), "context": {"diagnostics": [], "only": ["source.fixAll"]},
    })
    assert [a["kind"] for a in actions] == ["source.fixAll"], actions
    assert apply_edits(text, actions[0]["edit"]["changes"][uri]) == "xs = [1]\nys = xs |> map$(str) |> list\ns = fs{}\n"
    # (but not what's only a guess, which newer Coconuts make for a name that isn't defined, since it might not be completely typed yet)
    uri = client.open(os.path.join(project, "fix_all_guess.coco"), "def f(first) = firs\n")
    fixes = [d["data"] for d in client.diagnostics(uri) if (d.get("data") or {}).get("fix")]
    assert all(data["guess"] for data in fixes), fixes
    assert not client.request("textDocument/codeAction", {
        "textDocument": td(uri), "range": rng(0, 0, 0, 0), "context": {"diagnostics": [], "only": ["source.fixAll"]},
    })
    # (and unnecessary from __future__ imports can be removed)
    text = "from __future__ import division  # old\nx = 1\n"
    uri = client.open(os.path.join(project, "future_import.coco"), text)
    diag, = [d for d in client.diagnostics(uri) if "__future__" in d["message"]]
    assert diag.get("tags") == [1], diag  # (DiagnosticTag.Unnecessary, which editors show faded out)
    actions = client.request("textDocument/codeAction", {"textDocument": td(uri), "range": diag["range"], "context": {"diagnostics": [diag]}})
    remove, = [a for a in actions if a["title"] == "Remove unnecessary from __future__ import"]
    assert apply_edits(text, remove["edit"]["changes"][uri]) == "x = 1\n"


def test_pure_setting(client, project):
    client.notify("workspace/didChangeConfiguration", {"settings": {"coconut": {"pure": True}}})
    try:
        uri = client.open(os.path.join(project, "impure.coco"), "def total(xs):\n    acc = []\n    acc.append(sum(xs))\n    return acc\n")
        mutating = [d["message"] for d in client.diagnostics(uri) if "mutating method" in d["message"]]
        if coconut_says_what_turned_on():
            assert len(mutating) == 1 and "(turn off 'pure' in your editor's settings to dismiss)" in mutating[0], mutating
    finally:
        client.notify("workspace/didChangeConfiguration", {"settings": {"coconut": {"pure": False}}})
    assert not any("mutating method" in d["message"] for d in client.diagnostics(uri))


@pytest.mark.skipif(not coconut_has_project_config(), reason="needs a version of Coconut with project configuration")
def test_project_config(tmp_path):
    # the [tool.coconut] configuration in pyproject.toml, which the editor's target takes precedence over
    impure = "def total(xs):\n    acc = []\n    acc.append(sum(xs))\n    return acc\n"
    walrus = "if (n := 10) > 5:\n    print(n)\n"
    (tmp_path / "pyproject.toml").write_text('[tool.coconut]\npure = true\ntarget = "2.7"\n')
    client = LspClient(str(tmp_path))
    try:
        mutating, = [d["message"] for d in client.diagnostics(client.open(str(tmp_path / "impure.coco"), impure)) if "mutating method" in d["message"]]
        if coconut_says_what_turned_on():
            assert "(remove 'pure' from [tool.coconut] in pyproject.toml to dismiss)" in mutating, mutating
        uri = client.open(str(tmp_path / "walrus.coco"), walrus)
        assert any(d["severity"] == 1 for d in client.diagnostics(uri))
        client.notify("workspace/didChangeConfiguration", {"settings": {"coconut": {"target": "sys"}}})
        assert not any(d["severity"] == 1 for d in client.diagnostics(uri))
        client.notify("workspace/didChangeConfiguration", {"settings": {"coconut": {"target": ""}}})
        assert any(d["severity"] == 1 for d in client.diagnostics(uri))
        (tmp_path / "pyproject.toml").write_text("[tool.coconut]\npure = 1\n")
        client.change(uri, walrus + "\n", 2)
        assert any("invalid project configuration" in d["message"] for d in client.diagnostics(uri, version=2))
    finally:
        client.close()


def test_exports_of_init_files(tmp_path, client):
    code = "import sys\nfrom .shapes import Circle\nfrom . import shapes\nfrom os import path\n"
    (tmp_path / "shapes.coco").write_text("data Circle(r)\n")
    if coconut_knows_init_files():
        for name in ("__init__.coco", "other.coco", "__init__.coc"):
            (tmp_path / name).write_text(code)
            # (from both the compiler and pyflakes, which agree on what's unused)
            unused = [0, 3] if name.startswith("__init__") else [0, 1, 2, 3]
            diagnostics = client.diagnostics(client.open(str(tmp_path / name), code))
            assert sorted(set(d["range"]["start"]["line"] for d in diagnostics if "unused" in d["message"])) == unused, (name, diagnostics)
    # (without the compiler's warnings, pyflakes gives the same ones)
    pytest.importorskip("pyflakes")
    compiled = compile_coconut(code)["compiled"]
    for is_init_file, unused in ((True, [0, 3]), (False, [0, 1, 2, 3])):
        assert [d["range"]["start"]["line"] for d in lint_compiled(code, compiled, is_init_file)] == unused


def test_reexports_not_unused(client, project):
    # imports like 'from os import path as path' are explicit re-exports (PEP 484), as are imports of names in __all__
    text = "from os import path as path\nimport sys as sys\nfrom os import sep\n__all__ = ['sep']\nimport json\n"
    uri = client.open(os.path.join(project, "reexports.coco"), text)
    unused = [d["message"] for d in client.diagnostics(uri) if "unused" in d["message"]]
    assert unused and all("json" in m for m in unused), unused


def test_lint_diagnostics(client, project):
    text = "import sys\ndef f(x) = x + undefined_name\ndef g():\n    unused_local = 3\n    return 1\n"
    uri = client.open(os.path.join(project, "lint.coco"), text)
    diags = client.diagnostics(uri)
    messages = [d["message"] for d in diags]
    assert any("sys" in m and "unused" in m for m in messages)
    assert any("undefined_name" in m for m in messages)
    assert any("unused_local" in m for m in messages)
    undefined = [d for d in diags if "undefined_name" in d["message"]][0]
    assert undefined["range"]["start"] == {"line": 1, "character": 15}
    # code actions: remove the unused import / suppress with NOQA
    unused = [d for d in diags if "sys" in d["message"]][0]
    actions = client.request("textDocument/codeAction", {
        "textDocument": td(uri), "range": unused["range"], "context": {"diagnostics": [unused]},
    })
    titles = [a["title"] for a in actions]
    assert "Remove unused import 'sys'" in titles
    # (and one of several imports, or one in brackets, which other lines and comments are left alone around)
    for i, (import_text, name, removed) in enumerate((
        ("import sys, json\njson\n", "sys", "import json\njson\n"),
        ("import json, os.path as p  # both\njson\n", "p", "import json  # both\njson\n"),
        ("from os import (\n    getcwd,\n    listdir,  # old\n    path,\n)\n(getcwd, path)\n", "listdir", "from os import (\n    getcwd,\n    path,\n)\n(getcwd, path)\n"),
        ("from os import (getcwd, path as p)\ngetcwd\n", "p", "from os import (getcwd)\ngetcwd\n"),
        ("from os import (\n    getcwd,\n)\nx = 1\n", "getcwd", "x = 1\n"),
        ("def f():\n    import sys\nf()\n", "sys", "def f():\n    pass\nf()\n"),
    )):
        import_uri = client.open(os.path.join(project, "unused_import_{i}.coco".format(i=i)), import_text)
        found = [d for d in client.diagnostics(import_uri) if "'" + name + "'" in d["message"] or "as " + name + "'" in d["message"]]
        assert found, (import_text, client.diagnostics(import_uri))
        actions = client.request("textDocument/codeAction", {
            "textDocument": td(import_uri), "range": found[0]["range"], "context": {"diagnostics": found[:1]},
        })
        remove, = [a for a in actions if a["title"] == "Remove unused import '" + name + "'"]
        assert apply_edits(import_text, remove["edit"]["changes"][import_uri]) == removed
    noqa = [d for d in diags if d.get("source") == "coconut" and "NOQA" in d["message"]]
    if noqa:
        actions = client.request("textDocument/codeAction", {
            "textDocument": td(uri), "range": noqa[0]["range"], "context": {"diagnostics": [noqa[0]]},
        })
        assert any(a["title"] == "Suppress with # NOQA" for a in actions)


@pytest.mark.parametrize("name, text, start, removed", [
    ("operator_import.coco", "from ops import operator $$  # dollars\nx = 1\n", 16, "x = 1\n"),
    ("operator_list_import.coco", "from ops import operator %%, operator $$, y  # dollars\nx = y %% 1\n", 29, "from ops import operator %%, y  # dollars\nx = y %% 1\n"),
], ids=["alone", "in_list"])
def test_unused_operator_import(client, project, name, text, start, removed):
    # an unused import of a custom operator has a quick fix that removes just the 'operator <op>' that imports it
    uri = client.open(os.path.join(project, name), text)
    diags = [d for d in client.diagnostics(uri) if "unused import of custom operator" in d["message"]]
    if not diags:
        pytest.skip("the installed Coconut doesn't warn about unused operators, or only allows importing one per line")
    diag, = diags
    assert diag["range"] == {"start": {"line": 0, "character": start}, "end": {"line": 0, "character": start + len("operator $$")}}, diag
    assert "'$$'" in diag["message"] and diag["tags"] == [1], diag
    actions = client.request("textDocument/codeAction", {
        "textDocument": td(uri), "range": diag["range"], "context": {"diagnostics": [diag]},
    })
    action, = [a for a in actions if a["title"] == "Remove unused import of operator '$$'"]
    assert apply_edits(text, action["edit"]["changes"][uri]) == removed


def test_strict_errors(project):
    # everything that --strict gives an error for is reported as a warning, once each, and the code is still compiled
    client = LspClient(project, init_options={"strict": True})
    try:
        uri = client.open(os.path.join(project, "strict.coco"), "f = lambda: 1\ng = lambda: 2\nh = u'a'\nimport os\n")
        diags = client.diagnostics(uri)
        assert all(d["severity"] == 2 for d in diags), diags
        # (versions of Coconut that can't collect all of the errors only say what the first one is, so what's after it is
        #  only reported if it's also a warning without --strict, which a Python-style lambda isn't)
        lines = [0, 1, 2, 3] if coconut_collects_strict_errors() else [0, 2, 3]
        assert sorted(d["range"]["start"]["line"] for d in diags) == lines, diags
        # (newer versions of Coconut only point at the part of the lambda that should be different, 'lambda:', rather than all of it)
        assert "Python-style lambda" in diags[0]["message"] and diags[0]["range"] in [
            {"start": {"line": 0, "character": 4}, "end": {"line": 0, "character": end}} for end in (11, 13)
        ], diags
        result = client.request("textDocument/hover", {"textDocument": td(uri), "position": {"line": 2, "character": 0}})
        assert "h" in result["contents"]["value"], result
        # (even with a syntax error after them)
        uri = client.open(os.path.join(project, "strict_broken.coco"), "f = lambda: 1\ng = 1 +* 2\n")
        diags = client.diagnostics(uri)
        assert sorted((d["range"]["start"]["line"], d["severity"]) for d in diags) == [(0, 2), (1, 1)], diags
    finally:
        client.close()


def test_hover_user_function(client, main_uri):
    result = client.request("textDocument/hover", {"textDocument": td(main_uri), "position": pos(MAIN, 13, "norm")})
    assert "norm" in result["contents"]["value"]
    assert result["range"]["start"] == pos(MAIN, 13, "norm")


def test_hover_coconut_builtin(client, main_uri):
    result = client.request("textDocument/hover", {"textDocument": td(main_uri), "position": pos(MAIN, 13, "fmap", 1)})
    value = result["contents"]["value"]
    assert "Coconut" in value and "fmap" in value
    assert "coconut.readthedocs.io" in value


def test_hover_operator_and_keyword(client, main_uri):
    result = client.request("textDocument/hover", {"textDocument": td(main_uri), "position": pos(MAIN, 11, "|>", 1)})
    assert "Pipes" in result["contents"]["value"]
    result = client.request("textDocument/hover", {"textDocument": td(main_uri), "position": pos(MAIN, 3, "data", 1)})
    assert "data" in result["contents"]["value"]
    result = client.request("textDocument/hover", {"textDocument": td(main_uri), "position": pos(MAIN, 8, "match", 1)})
    assert "Pattern-Matching Functions" in result["contents"]["value"]


def test_hover_dollar_operators(client, project):
    text = "it = range(10)\nfirst = it$[0]\nevens = (range(10))$[::2]\nto_strs = map$(str)\n"
    uri = client.open(os.path.join(project, "dollar.coco"), text)
    client.diagnostics(uri)
    # hovering the $ shows its operator even right after a name, and $[ is iterator slicing
    for line in (1, 2):
        result = client.request("textDocument/hover", {"textDocument": td(uri), "position": pos(text, line, "$")})
        assert "Iterator Slicing" in result["contents"]["value"], (line, result)
    result = client.request("textDocument/hover", {"textDocument": td(uri), "position": pos(text, 3, "$")})
    assert "Partial Application" in result["contents"]["value"], result


HOVER = textwrap.dedent('''\
    from helpers import triple

    type Handler = (int) -> str?

    union Shape:
        data Circle(r: float)
        data Square(
            side: float,
        )
        with:
            case def area(self: Shape) = 1

    class Base[T](list):
        """A base."""
        count: int = 0

        def total(self, xs: T[], /, *,
                  key: int = 3) -> int[]:
            """Get the total."""
            return [key]

    case def g:
        """Doc."""
        type(x: int, shape: Shape) -> int
        case(0, _) = 1
        case(n, Circle(r)) =
            n + r
        case(_, _) = 2

    def first(shapes: Shape[], \\id: int) = shapes[0]

    def use(base, thing):
        try:
            y = f"some {thing.count} words"
        except ValueError as err:
            y = err
        return thing.nothing, triple(3), base.total, first, g, "str".lstrip, y
''')


def test_hover_coconut_source(client, project):
    uri = client.open(os.path.join(project, "hover_source.coco"), HOVER)
    client.diagnostics(uri)

    def hover(line_text, word, nth=0):
        (line, code), = [(i, code) for i, code in enumerate(HOVER.split("\n")) if line_text in code]
        col = [match.start() for match in re.finditer(r"\b" + word + r"\b", code)][nth]
        result = client.request("textDocument/hover", {"textDocument": td(uri), "position": {"line": line, "character": col}})
        return result and result["contents"]["value"]

    # definitions show what's written in the Coconut source, rather than what it compiles to
    assert hover("type Handler", "Handler") == "```coconut\ntype Handler = (int) -> str?\n```"
    union_hover = "```coconut\nunion Shape:\n    data Circle(r: float)\n    data Square(\n        side: float,\n    )\n```"
    assert hover("union Shape", "Shape") == hover("type(x: int", "Shape") == union_hover
    assert hover("data Circle", "Circle") == hover("case(n, Circle", "Circle") == "```coconut\ndata Circle(r: float)\n```"
    assert hover("data Square", "Square") == "```coconut\ndata Square(\n    side: float,\n)\n```"
    assert hover("side: float", "side") == "```coconut\n(field) side: float\n```"
    assert hover("class Base", "Base") == "```coconut\nclass Base[T](list)\n```\n\nA base."
    assert hover("class Base", "T") == "```coconut\n(type parameter) T\n```"
    assert hover("count: int", "count") == "```coconut\n(variable) count: int\n```"
    assert hover("def total", "total") == "```coconut\ndef total(self, xs: T[], /, *,\n          key: int = 3) -> int[]\n```\n\nGet the total."
    assert hover("return [key]", "key") == "```coconut\n(parameter) key: int = 3\n```"
    assert hover("def first", "id") == "```coconut\n(parameter) id: int\n```"
    case_def_hover = hover("case def g", "g")
    assert case_def_hover.startswith("```coconut\ncase def g:\n    type(x: int, shape: Shape) -> int\n    case(0, _) = 1\n    case(n, Circle(r)) =\n    case(_, _) = 2\n```"), case_def_hover
    assert hover("return thing", "g") == case_def_hover
    # (including what it knows about a name that a pattern binds)
    assert hover("case(n, Circle", "r") == "```coconut\n(parameter) r: float\n```"
    assert hover("case(n, Circle", "n") == hover("n + r", "n") == "```coconut\n(parameter) n: int\n```"
    assert hover("as err", "err") == hover("y = err", "err") == "```coconut\n(variable) err: ValueError\n```"
    # (and in other files)
    assert hover("return thing", "triple") == "```coconut\ndef triple(x)\n```"
    # an attribute of something unknown is what it most likely is, as when finding definitions, and never the documentation of '.'
    assert hover("return thing", "total") == hover("def total", "total").split("\n\n")[0]
    assert hover("y = f", "count") == "```coconut\n(variable) count: int\n```"
    assert hover("return thing", "nothing") is None
    # (nor what's in a string the documentation of str)
    assert hover("y = f", "words") is None
    assert "def lstrip" in hover("return thing", "lstrip")
    assert "_coconut" not in hover("def use", "use")


def test_definition_same_file(client, main_uri):
    result = client.request("textDocument/definition", {"textDocument": td(main_uri), "position": pos(MAIN, 12, "Point", 2)})
    assert result[0]["uri"] == main_uri
    assert result[0]["range"]["start"] == pos(MAIN, 3, "Point")
    result = client.request("textDocument/definition", {"textDocument": td(main_uri), "position": pos(MAIN, 13, "norm", 1)})
    assert result[0]["range"]["start"] == pos(MAIN, 4, "norm")


def test_definition_other_coconut_file(client, main_uri, project):
    result = client.request("textDocument/definition", {"textDocument": td(main_uri), "position": pos(MAIN, 13, "double", 1)})
    uris = [r["uri"] for r in result]
    assert any(u.endswith("helpers.coco") for u in uris), result
    target = [r for r in result if r["uri"].endswith("helpers.coco")][0]
    assert target["range"]["start"] == {"line": 0, "character": 4}


def test_definition_compiled_elsewhere(tmp_path):
    # imports from a package that's compiled into another directory find its compiled files, which aren't where to go
    src = tmp_path / "shapes-source"
    src.mkdir()
    (src / "__init__.coco").write_text("")
    (src / "shapes.coco").write_text("data Circle(r)\n\nmatch def area(Circle(r)) = 3 * r**2\n")
    main = "import shapes_pkg.shapes as shapes\nfrom shapes_pkg.shapes import Circle, area\nprint(area(Circle(1)), shapes.area)\n"
    (src / "main.coco").write_text(main)
    # (from there, since Coconut 3.4.0 can't compile files on a different drive on Windows)
    subprocess.check_call([sys.executable, "-m", "coconut", src.name, "shapes_pkg", "--quiet", "--target", "sys"], cwd=str(tmp_path))
    client = LspClient(str(tmp_path))
    try:
        uri = client.open(str(src / "main.coco"), main)
        client.diagnostics(uri)

        def check(**expected):
            for line, name in ((2, "area("), (2, "area)"), (2, "Circle"), (1, "area"), (0, "shapes as")):
                result = client.request("textDocument/definition", {"textDocument": td(uri), "position": pos(main, line, name, 1)})
                locations = [(os.path.basename(loc["uri"]), loc["range"]["start"]["line"]) for loc in result]
                assert locations == [("shapes.coco", expected[name.split(" ")[0].strip("()")])], (line, name, result)

        check(area=2, Circle=0, shapes=0)
        # even if the source has changed since then
        (src / "shapes.coco").write_text("\n\n\ndata Circle(r)\n\nmatch def area(Circle(r)) = 3 * r**2\n")
        check(area=5, Circle=3, shapes=0)
    finally:
        client.close()


# A project for testing where names are found to be defined: «name:label» is where a name is defined and ‹name:label› is a use of the name
#  with that label (which is the name itself if left out, @ and a path for a whole file, or ! for what isn't in any of these files).
#  A name can have several labels, and a definition that's one of several has the labels it goes to after a second !.
GOTO_PROJECT = {
    "shapes/__init__.coco": '''\
"""Shapes."""
from .types import *
from .types import ‹Circle› as ‹Round:Circle›
from .ops import (
    ‹area›,
    ‹total› as final_total,
)
import shapes.‹ops:@shapes/ops.coco› as shape_ops

__all__ = ["‹area›", "‹Round:Circle›", "‹shape_ops:@shapes/ops.coco›"]
''',
    "shapes/types.coco": '''\
import typing as ‹T:!›

union «Shape»:
    data «Circle»(«r»: ‹float:!›)
    data «Square»(«side»: float):
        def «double:Square.double»(self) = ‹Square›(self.‹side› * 2)
    data «Empty»
    with:
        """A shape."""
        «kind» = "shape"
        def «describe»(self) -> str = f"{self.‹kind›} {‹area_of›(self)}"
        def «double:Shape.double»(self) = self

type «Pair»[«A:Pair.A»] = (‹A:Pair.A›; ‹A:Pair.A›)

data «Point»[«N»: (int, float) = float](«x:Point.x»: ‹N›, «y:Point.y»: ‹N› = 0) from T.Generic[‹N›]:
    def «plus»(self, «other»: ‹Point›[‹N›]) -> ‹Point›[‹N›]:
        return ‹Point›(self.‹x:Point.x› + ‹other›.‹x:Point.x›, self.‹y:Point.y› + ‹other›.‹y:Point.y›)

    @property
    def «swapped»(self) -> "‹Point›" = ‹Point›(self.y, self.x)

match data «Pos»(«n:Pos.n» if ‹n:Pos.n› > 0)

case def «area_of»:
    """The area of a shape."""
    type(«shape:area_of.shape»: ‹Shape›) -> float
    case(‹Circle›(«r:area_of.r»)) = 3 * ‹r:area_of.r› ** 2
    case(‹Square›(‹side›=«s:area_of.s»)) = ‹s:area_of.s› ** 2
    case(‹Empty›()) = 0

def «origin»() -> ‹Point›[int] = ‹Point›(0, 0)

class «Base»:
    «limit»: int = 3
    def «__init__:Base.__init__»(self, «size»: int):
        self.«size:Base.size» = ‹size›
        self.«_hidden» = [‹size›]

    def «grow:Base.grow»(self, by=1) -> "‹Base›":
        self.‹size:Base.size› += by
        return self

    @‹classmethod:!›
    def «make»(«cls», «size:make.size»=1) = ‹cls›(‹size:make.size›)

class «Pairing»:
    def __init__(self, «left:Pairing.init.left»: ‹Base›, «right:Pairing.init.right»: ‹Point›):
        self.«left:Pairing.left», self.«right:Pairing.right» = ‹left:Pairing.init.left›, ‹right:Pairing.init.right›
    def «sizes»(self) = (self.‹left:Pairing.left›.‹size:Base.size›, self.‹right:Pairing.right›.‹x:Point.x›)

class «Derived»(‹Base›):
    def «grow:Derived.grow»(self, by=2) = super().‹grow:Base.grow›(by).‹size:Base.size›
''',
    "shapes/ops.coco": '''\
from .types import ‹Shape›, ‹Circle›, ‹Pos›, ‹area_of›, ‹origin›, ‹Base›, Derived, Point, Empty
from . import ‹types:@shapes/types.coco›
import collections.abc

operator ‹<+>:<+>›

def («<+>»)(«a:op.a», «b:op.b») = ‹a:op.a› + ‹b:op.b›

def «area»(«shape»: ‹Shape›) -> float = ‹area_of›(‹shape›)

def «total»(*«shapes») = sum(map(‹area›, ‹shapes›))

«uses_op» = 1 ‹<+>› 2

def «pt»() = ‹origin›().‹plus›(‹origin›()).‹x:Point.x›

«base» = ‹Base›(‹size›=2).‹grow:Base.grow›(3)
print(‹base›.‹size:Base.size›, ‹base›.‹limit›, ‹Base›.‹make›().‹_hidden›, types.‹Circle›(1).‹r›, ‹types:@shapes/types.coco›.‹Pair›)
print(‹Circle›(1).‹describe›() |> .‹upper:!›(), (Circle(2) |> area_of), ‹origin›() |> .‹swapped› |> .‹y:Point.y›)
print(‹origin›() |> (.‹x:Point.x› += 1) |> (.‹y:Point.y› = ‹origin›().‹x:Point.x› if ‹base› else 0) |> .‹plus›(‹origin›()).‹y:Point.y›)
print(‹origin›() |?> (.‹swapped›.‹x:Point.x›), [‹origin›()] |> .[0].‹x:Point.x›, ‹base› |> (.‹size:Base.size› = 1 `min` 2) |> .‹limit›)
''',
    "main.coco": '''\
import shapes
import shapes.‹types:@shapes/types.coco› as ‹ty:@shapes/types.coco›
from shapes import ‹Round:Circle› as ‹Disc:Circle›, ‹area›, ‹Square›, shape_ops
from ‹helpers:@helpers.py› import ‹helper›, ‹Helper›
from ‹missing_module:!› import «missing_name»
from functools import ‹reduce:!›

print(‹shapes:@shapes/__init__.coco›.‹Round:Circle›(1), ‹Disc:Circle›(1).‹r›, ‹area›(Disc(2)), ‹ty:@shapes/types.coco›.‹Shape›, ‹shape_ops:@shapes/ops.coco›.‹total›())
print(‹helper›(1), ‹Helper›().‹value:Helper.value›, shapes.‹types:@shapes/types.coco›.‹Base›)
print(‹missing_name›)

# functions with several cases
match def «fact:fact!fact,fact2»(0) = 1
addpattern def «fact:fact2!fact,fact2»(«n:fact2.n») = ‹n:fact2.n› * ‹fact:fact,fact2›(n - 1)
print(‹fact:fact,fact2›(5))

if len("a") > 1:
    def «either»() = 1
else:
    def «either:either2»() = 2
print(‹either:either,either2›())

«again» = 1
‹again› += 1
«again:again2» = ‹again› + 1
print(‹again:again2›)

try:
    import nonexistent as «maybe»
except ImportError:
    maybe = None
print(‹maybe›)

# assignment functions, defaults, and annotations
def «scale»[«X»](«xs»: ‹X›[], «by»: int = 2, *, «key»: (‹X› -> int)? = None) -> ‹X›[] = [‹x:scale.x› for «x:scale.x» in ‹xs›] * ‹by›
print(scale([1], ‹by›=3, ‹key›=None))

def «outer»(«p»):
    «count:outer.count» = 0
    def «bump»():
        nonlocal ‹count:outer.count› += 1
        return ‹count:outer.count› + ‹p›
    return ‹bump›

# where
def «clamp»(«low», «high») = ‹middle› if ‹middle› > ‹low› else ‹_nested›(‹high›) where:
    «middle» = (low + ‹high›) / 2
    def «_nested»(«v:nested.v») = ‹v:nested.v› + ‹extra› where:
        «extra» = 1

def «match_where»(«low:mw.low») = match ‹found:mw.found›:
    case [«x:mw.x»] = ‹x:mw.x› + ‹extra:mw.extra› + ‹low:mw.low›
    case _ = ‹low:mw.low›
where:
    «found:mw.found»: int[] = [‹low:mw.low›]
    «extra:mw.extra» = 1

class «WithWhere»:
    «scaled» = ‹factor› * 2 where:
        «factor» = 3

# destructuring
«first», [«second», *«others»] = 1, [2, 3, 4]
{"a": «from_dict», **«left»} = {"a": 1, "b": 2}
‹Square›(«sq») = Square(3)
(«aa», «bb») = («cc», «dd») = (1, 2)
print(‹first›, ‹second›, ‹others›, ‹from_dict›, ‹left›, ‹sq›, ‹aa›, ‹bb›, ‹cc›, ‹dd›)
for «i:for.i», («j:for.j», _) in [(1, (2, 3))]:
    print(‹i:for.i›, ‹j:for.j›)
with open(__file__) as «f:with.f», open(__file__) as («g:with.g»):
    print(‹f:with.f›, ‹g:with.g›)

# match statements and expressions
def «matching»(«value»):
    match ‹value›:
        case [«h», *«t»] if ‹h› > 1:
            return ‹h›, ‹t›
        case {"k": «kv»}:
            return ‹kv›
        case ty.‹Square›(«sd») as «whole»:
            return ‹sd›, ‹whole›.‹side›
        case ty.‹Base›(‹size:Base.size›=«bs», ‹limit›=3):
            return ‹bs›
        case «num» `isinstance` ‹int:!› and (len -> «ln»):
            return ‹num›, ‹ln›
        case ==‹first› or «rest_of»:
            return ‹rest_of›
    match «m1» in ‹value›:
        print(‹m1›)
    return match ‹value›:
        case («c1», ==‹c1›) = ‹c1›
        case _ = ‹fallback›
    where:
        «fallback» = 0
def «case_where»(«value:case_where.value») =
    match ‹value:case_where.value›:
        case («w1», «w2») = ‹w1› + ‹w3› where:
            «w3» = ‹w2› + ‹_w5›(1)
            def «_w5»(«w4») = ‹w4›
        case «w6» = match ‹w6›:
            case 1 = ‹w7› where: «w7» = ‹w6› + ‹w8›
            case _ =
                «w9» = 1
                ‹w9› + ‹w7:w7b› where:
                    «w7:w7b» = ‹w8›
        where:
            «w8» = 1

print(value matches («q1», ==‹q1›) for «value:genexp.value» in [(1, 1)])
print([‹elem› + ‹inner:comp.inner› for «elem» in range(3) if ‹elem› for «inner:comp.inner» in range(‹elem›)])
print([«got» := 3, ‹got›], {‹kk›: ‹vv› for «kk», «vv» in {}.items()})

# lambdas
print((«l1», «l2»=1) => ‹l1› + ‹l2›, («l3») -> ‹l3›, «l4» => «l5» => ‹l4› + ‹l5›, lambda «l6»: ‹l6›)
print(def ([«d1», «d2»]) => ‹d1› + ‹d2›)
print(match def («d3», ==‹d3›) => «d4» = ‹d3›; ‹d4›)
«composed» = ‹area› ..> (. + ‹first›) ..> («l7» => ‹l7›)
print(‹composed›, ‹area›$(?), 5 `‹scale›` 6, ‹first› |> ‹composed›)

# escaped names, and Python's keywords as names
\\«data» = 5
print(\\‹data›)
«match» = [1]
print(‹match›[0], ‹match›)

# classes
class «Node»(‹Helper›):
    «children»: ‹Node›[]
    def «walk»(self, «depth»=0):
        for «child» in self.‹children›:
            yield from ‹child›.‹walk›(‹depth› + 1)
        print(self.‹value:Helper.value›, self.‹children›[0].‹children›)

«node»: ‹Node›? = Node()
if ‹node› is not None:
    ‹node›.‹walk›(‹depth›=1)
«unknown» = eval("1")
print(‹unknown›.‹children›, (‹node› `isinstance` Node and ‹node›.‹children›))
print(f"{‹first›:>{‹second›}} {‹node›.‹children›!r}", fmap, ‹fmap:!›)

# the items of what built-ins that go through something give
class «Wheel»:
    «maker:Wheel.maker» = "a"
class «Motor»:
    «maker:Motor.maker» = "b"
class «Car»:
    «motor»: ‹Motor› = Motor()
    «wheels»: ‹Wheel›[] = []
    def «spares»(self) -> ‹Wheel›[] = self.‹wheels›
def «makers»(«cars»: ‹Car›[]):
    for «mo1» in ‹cars› |> map$(.‹motor›):
        print(‹mo1›.‹maker:Motor.maker›)
    for «mo2» in ‹cars› |> filter$(.‹wheels›) |> map$(.‹motor›) |> sorted$(key=id) |> list:
        print(‹mo2›.‹maker:Motor.maker›)
    for «mo3» in ‹cars› |> takewhile$(.‹wheels›) |> fmap$(.‹motor›):
        print(‹mo3›.‹maker:Motor.maker›)
    for «car4» in dropwhile(.‹wheels›, ‹cars›):
        print(‹car4›.‹motor›)
    for «wh1» in map(.‹wheels›[0], ‹cars›) if ‹cars› else ‹cars› |> map$(.‹spares›()[0]):
        print(‹wh1›.‹maker:Wheel.maker›)
    «mos» = ‹cars› |> fmap$(.‹motor›)
    print(‹mos›[0].‹maker:Motor.maker›, (‹cars› |> map$(.‹motor›))$[0].‹maker:Motor.maker›, tuple(map(.‹motor›, ‹cars›))[1].‹maker:Motor.maker›)
''',
    "helpers.py": '''\
from typing import Any


class «Helper»:
    def __init__(self) -> None:
        self.«value:Helper.value» = 1


def «helper»(«arg»: Any) -> "‹Helper›":
    return ‹arg›
''',
}

# definitions of the same thing, which has all of their uses
GOTO_SAME = [
    ("fact", "fact2"), ("either", "either2"), ("again", "again2"), ("Square.double", "Shape.double"), ("Base.grow", "Derived.grow"),
]


def parse_goto_project():
    """Returns {path: source}, {label: location}, and a (location, name, labels) for each marked name, where a location is a
    (path, line, start, end)."""
    mark_regex = re.compile(r"([«‹])([^:!»›]+)(?::([^!»›]+|!))?(?:!([^»›]+))?[»›]")
    sources, definitions, uses = {}, {}, []
    for path, marked in GOTO_PROJECT.items():
        lines = []
        definitions["@" + path] = (path, 0, 0, 0)
        for line, text in enumerate(marked.split("\n")):
            result, last = "", 0
            for m in mark_regex.finditer(text):
                result += text[last:m.start()]
                last = m.end()
                kind, name, label, goes_to = m.groups()
                location = (path, line, len(result), len(result) + len(name))
                result += name
                if kind == "«":
                    assert (label or name) not in definitions, label or name
                    definitions[label or name] = location
                uses.append((location, name, (goes_to or label or name).split(",")))
            lines.append(result + text[last:])
        sources[path] = "\n".join(lines)
    return sources, definitions, uses


@pytest.fixture(scope="module")
def goto_project(tmp_path_factory):
    """Writes the project (without ever compiling it), and returns a function that gets an Analyzer for a file in it and one
    that converts locations, along with what parse_goto_project does."""
    root = tmp_path_factory.mktemp("goto")
    sources, definitions, uses = parse_goto_project()
    for path, source in sources.items():
        (root / path).parent.mkdir(exist_ok=True)
        (root / path).write_text(source, encoding="utf-8")
    engine = Engine(roots=[str(root)])
    analyzers = {}

    def analyzer(path):
        if path not in analyzers:
            analyzers[path] = engine.analyzer(str(root / path), wait=False)
        return analyzers[path]

    def relative(locations):
        prefix = str(root) + os.sep
        return [(loc[0][len(prefix):].replace(os.sep, "/") if loc[0].startswith(prefix) else loc[0],) + tuple(loc[1:]) for loc in locations]

    return analyzer, relative, sources, definitions, uses


def test_goto_definitions(goto_project):
    analyzer, relative, sources, definitions, uses = goto_project
    for (path, line, start, end), name, labels in uses:
        found = relative(analyzer(path).definitions(line, start))
        where = "{p}:{l}:{c} {n}: {t}".format(p=path, l=line + 1, c=start + 1, n=name, t=sources[path].splitlines()[line].strip())
        if labels == ["!"]:
            assert not jedi_available() or not [loc for loc in found if loc[0].endswith(".coco")], where
        else:
            assert sorted(found) == sorted(definitions[label] for label in labels), where


def test_goto_unknown_items(tmp_path):
    # (fmap over a dictionary goes through its items, there's no telling what most functions give, and map can be redefined, so all of
    #  these could be either)
    code = """class A:
    maker = 1
class B:
    maker = 2
class C:
    a: A = A()
def f(cs: C[], named: dict[str, C], unknown):
    (named |> fmap$(.a))["a"].maker
    (cs |> map$(unknown) |> list)[0].maker
    (unknown |> map$(.a) |> list)[0].maker
    (cs |> map$(.a.b) |> list)[0].maker
def g(map, cs: C[]):
    (cs |> map$(.a) |> list)[0].maker
def h(cs: C[]):
    (cs |> map$(.a) |> list)[0].maker
"""
    path = tmp_path / "items.coco"
    path.write_text(code)
    analyzer = Engine(roots=[str(tmp_path)]).analyzer(str(path), wait=False)
    found = [
        [loc[1] for loc in analyzer.definitions(line, text.index(".maker") + 1)]
        for line, text in enumerate(code.splitlines()) if ".maker" in text
    ]
    assert found == [[1, 3]] * 5 + [[1]]


def test_goto_references(goto_project):
    analyzer, relative, sources, definitions, uses = goto_project
    for label, (path, line, start, end) in definitions.items():
        if not path.endswith(".coco") or label.startswith("@"):
            continue
        same = [group for group in GOTO_SAME if label in group]
        same = set(same[0] if same else [label])
        expected = set(location for location, name, labels in uses if same & set(labels))
        found = relative(analyzer(path).references(line, start, everywhere=True))
        assert len(set(found)) == len(found), label
        # (some of the uses aren't marked)
        marked = set(location for location, name, labels in uses)
        assert set(found) & marked == expected, label
        name = sources[path].splitlines()[line][start:end]
        for other_path, other_line, other_start, other_end in found:
            other_name = sources[other_path].splitlines()[other_line][other_start:other_end]
            assert other_name == name or (label, other_name) in (("Circle", "Round"), ("Circle", "Disc"), ("total", "final_total")), (label, other_name)
        in_file = relative(analyzer(path).references(line, start))
        assert set(in_file) <= set(found) and set(loc[0] for loc in in_file) == {path}, label
        # renaming changes all of them that have the same name, or none if there's no way to tell whether something is one of them
        #  (such as the .motor in map$(.motor))
        if label in ("Base.__init__", "<+>", "missing_name", "children", "motor", "wheels", "spares"):
            with pytest.raises(ValueError):
                analyzer(path).rename_locations(line, start)
        else:
            new_name, renamed = analyzer(path).rename_locations(line, start)
            assert new_name == name
            assert set(relative(renamed)) == set(loc for loc in found if sources[loc[0]].splitlines()[loc[1]][loc[2]:loc[3]] == name), label


def goto_locations(client, uri, position, request="definition", **params):
    """The (file name, line, character)s that a request about a position gives."""
    result = client.request("textDocument/" + request, dict({"textDocument": td(uri), "position": position}, **params))
    return [(os.path.basename(loc["uri"]), loc["range"]["start"]["line"], loc["range"]["start"]["character"]) for loc in result]


def write_files(directory, files):
    for path, text in files.items():
        (directory / path).parent.mkdir(parents=True, exist_ok=True)
        (directory / path).write_text(text, encoding="utf-8")


CIRCLES = {
    "circles-source/__init__.coco": "",
    "circles-source/shapes.coco": textwrap.dedent('''\
        class Shape:
            def grow(self, by) = self

        data Circle(r) from Shape
        data Square(side) from Shape:
            def grow(self, by) = Square(self.side + by)

        def unit() -> Shape = Circle(1)
    '''),
    "circles-source/other.coco": textwrap.dedent('''\
        from circles import shapes
        from circles.shapes import *
        bigger = Square(2).grow(by=3).grow(1)
        also = shapes.unit().grow(4)
    '''),
}
CIRCLES_MAIN = textwrap.dedent('''\
    from circles.shapes import Square, unit
    from .other import bigger
    square = Square(1).grow(2)
    grown = unit().grow(1)
    x = (square
''')


def test_goto_without_compiling(tmp_path):
    # in a package that's compiled into a directory with another name but hasn't been compiled yet, in a file with an error in it
    write_files(tmp_path, CIRCLES)
    client = LspClient(str(tmp_path))
    try:
        # (without waiting for it to compile)
        uri = client.open(str(tmp_path / "circles-source" / "main.coco"), CIRCLES_MAIN)
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 2, "Square")) == [("shapes.coco", 4, 5)]
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 0, "Square")) == [("shapes.coco", 4, 5)]
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 0, "shapes"), "declaration") == [("shapes.coco", 0, 0)]
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 2, "grow")) == [("shapes.coco", 5, 8)]
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 3, "grow(")) == [("shapes.coco", 1, 8)]
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 4, "square")) == [("main.coco", 2, 0)]
        # types
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 4, "square"), "typeDefinition") == [("shapes.coco", 4, 5)]
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 3, "unit"), "typeDefinition") == [("shapes.coco", 7, 4)]
        # (also of an attribute of something that isn't known, going by its name)
        priced = "class Money\ndata Item(price: Money)\nprices = map$(.price)\n"
        priced_uri = client.open(str(tmp_path / "circles-source" / "priced.coco"), priced)
        assert goto_locations(client, priced_uri, pos(priced, 2, "price)")) == [("priced.coco", 1, 10)]
        assert goto_locations(client, priced_uri, pos(priced, 2, "price)"), "typeDefinition") == [("priced.coco", 0, 6)]
        # what a class, and what a method of one, is inherited and overridden by
        shapes_text = CIRCLES["circles-source/shapes.coco"]
        shapes_uri = client.open(str(tmp_path / "circles-source" / "shapes.coco"), shapes_text)
        assert goto_locations(client, shapes_uri, pos(shapes_text, 0, "Shape"), "implementation") == [("shapes.coco", 3, 5), ("shapes.coco", 4, 5)]
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 3, "grow("), "implementation") == [("shapes.coco", 5, 8)]
        # references, in the files that are open and the ones that aren't
        everywhere = [("shapes.coco", 4, 5), ("shapes.coco", 5, 25), ("main.coco", 0, 27), ("main.coco", 2, 9), ("other.coco", 2, 9)]
        result = goto_locations(client, shapes_uri, pos(shapes_text, 4, "Square"), "references", context={"includeDeclaration": True})
        assert sorted(result) == sorted(everywhere)
        result = goto_locations(client, uri, pos(CIRCLES_MAIN, 2, "Square"), "references", context={"includeDeclaration": False})
        assert sorted(result) == sorted(everywhere[1:])
        # (open files are looked through as they are, rather than as they were saved)
        client.change(shapes_uri, "\n" + shapes_text, 2)
        assert goto_locations(client, uri, pos(CIRCLES_MAIN, 2, "Square")) == [("shapes.coco", 5, 5)]
        highlights = client.request("textDocument/documentHighlight", {"textDocument": td(uri), "position": pos(CIRCLES_MAIN, 2, "Square")})
        assert [(h["range"]["start"]["line"], h["range"]["start"]["character"]) for h in highlights] == [(0, 27), (2, 9)]
    finally:
        client.close()


def test_rename_in_other_files(tmp_path):
    directory = tmp_path / "circles-source"
    main = CIRCLES_MAIN.replace("x = (square\n", "print(square, bigger, grown, len([]))\n")
    files = dict((os.path.basename(path), text) for path, text in CIRCLES.items())
    files["main.coco"] = main
    write_files(directory, files)
    client = LspClient(str(tmp_path))
    try:
        uri = client.open(str(directory / "main.coco"), main)

        def rename(line, name, new_name):
            position = {"textDocument": td(uri), "position": pos(main, line, name)}
            prepared = client.request("textDocument/prepareRename", position)
            assert prepared["placeholder"] == name and prepared["range"]["start"] == position["position"]
            changes = client.request("textDocument/rename", dict(position, newName=new_name))["changes"]
            changes = dict((os.path.basename(changed), edits) for changed, edits in changes.items())
            return dict((name, apply_edits(files[name], edits)) for name, edits in changes.items())

        def renamed(old, new, names):
            return dict((name, files[name].replace(old, new)) for name in names)

        assert rename(0, "Square", "Box") == renamed("Square", "Box", ("main.coco", "shapes.coco", "other.coco"))
        assert rename(1, "bigger", "biggest") == renamed("bigger", "biggest", ("main.coco", "other.coco"))
        # (a method, along with the one that it overrides)
        assert rename(2, "grow", "enlarge") == renamed("grow(", "enlarge(", ("main.coco", "shapes.coco", "other.coco"))
        # but not what isn't defined in the workspace, or when there's no way to tell what something else is
        write_files(directory, {"unknown.coco": "def grown(x) = x.grow(1)\n"})
        for line, name, message in (
            (4, "len", "isn't defined in this workspace"),
            (0, "shapes", "can't rename modules"),
            (2, "grow", "there's no way to tell whether it's the same one in unknown.coco:1"),
        ):
            for request in ("prepareRename", "rename"):
                with pytest.raises(LspError, match=message):
                    client.request("textDocument/" + request, {"textDocument": td(uri), "position": pos(main, line, name), "newName": "x"})
    finally:
        client.close()


def test_goto_outside_workspace(tmp_path):
    # a file that isn't in any workspace folder can still import what's next to it, and be in a package
    main = "from .b import f\nprint(f(1))\n"
    write_files(tmp_path, {
        "workspace/x.coco": "",
        "lone/helpers.coco": "def double(x) = x * 2\n",
        "lone/pkg/__init__.coco": "",
        "lone/pkg/a.coco": main,
        "lone/pkg/b.coco": "from helpers import double\ndef f(x) = double(x)\n",
    })
    client = LspClient(str(tmp_path / "workspace"))
    try:
        uri = client.open(str(tmp_path / "lone" / "pkg" / "a.coco"), main)
        assert goto_locations(client, uri, pos(main, 1, "f(")) == [("b.coco", 1, 4)]
        references = goto_locations(client, uri, pos(main, 1, "f("), "references", context={"includeDeclaration": True})
        assert sorted(references) == [("a.coco", 0, 15), ("a.coco", 1, 6), ("b.coco", 1, 4)]
        with pytest.raises(LspError, match="defined outside of this workspace"):
            client.request("textDocument/rename", {"textDocument": td(uri), "position": pos(main, 1, "f("), "newName": "g"})
        # and one that was never saved
        text = "def g(x) = x\nprint(g(1))\n"
        client.notify("textDocument/didOpen", {"textDocument": {"uri": "untitled:Untitled-1", "languageId": "coconut", "version": 1, "text": text}})
        result = client.request("textDocument/definition", {"textDocument": td("untitled:Untitled-1"), "position": pos(text, 1, "g(")})
        assert [(loc["uri"], loc["range"]["start"]) for loc in result] == [("untitled:Untitled-1", pos(text, 0, "g"))]
    finally:
        client.close()


def test_goto_installed_packages(tmp_path):
    # packages in the project's environment, with their Coconut source, or with only what it was compiled to
    if not jedi_available():
        pytest.skip("finding compiled Python requires jedi")
    source = "\ndata Point(x, y)\n"
    write_files(tmp_path, {"sources/with_source.coco": source, "sources/without_source.coco": source})
    subprocess.check_call([sys.executable, "-m", "coconut", "sources", "compiled", "--package", "--quiet"], cwd=str(tmp_path))
    site_dir = make_venv(tmp_path / "project" / ".venv", {})
    for name in ("__coconut__.py", "with_source.py", "without_source.py"):
        os.rename(str(tmp_path / "compiled" / name), os.path.join(site_dir, name))
    os.rename(str(tmp_path / "sources" / "with_source.coco"), os.path.join(site_dir, "with_source.coco"))
    os.remove(str(tmp_path / "sources" / "without_source.coco"))
    main = "from with_source import Point\nfrom without_source import Point as Other\nprint(Point(1, 2).x, Other(1, 2))\n"
    write_files(tmp_path / "project", {"main.coco": main})
    client = LspClient(str(tmp_path / "project"), env=without_virtual_env())
    try:
        uri = client.open(str(tmp_path / "project" / "main.coco"), main)
        assert goto_locations(client, uri, pos(main, 2, "Point")) == [("with_source.coco", 1, 5)]
        assert goto_locations(client, uri, pos(main, 2, "x")) == [("with_source.coco", 1, 11)]
        (name, line, _), = goto_locations(client, uri, pos(main, 2, "Other"))
        with open(os.path.join(site_dir, name), encoding="utf-8") as f:
            assert name == "without_source.py" and "class Point" in f.read().splitlines()[line]
        # (which aren't the project's own to change, even though they're in its directory)
        with pytest.raises(LspError, match="defined outside of this workspace"):
            client.request("textDocument/rename", {"textDocument": td(uri), "position": pos(main, 2, "Point"), "newName": "P"})
    finally:
        client.close()


def test_goto_imported_modules(tmp_path, monkeypatch):
    # an import of a module only goes to the package that it's in if it could be what that's compiled to
    from coconut_ls import resolve
    main = "import {name}\nprint({name})\n"
    names = ("json", "typing", "math", "one_file", "one_c_file", "one_package", "not_installed", "circles", "my_project")
    write_files(tmp_path, {
        "my-project/circles-source/__init__.coco": "",
        "packages/one_file.py": "",
        "packages/one_c_file" + importlib.machinery.EXTENSION_SUFFIXES[0]: "",
        "packages/one_package/__init__.py": "",
    })
    write_files(tmp_path / "my-project" / "circles-source", dict(("use_" + name + ".coco", main.format(name=name)) for name in names))
    monkeypatch.setattr(Analyzer, "package_dirs", lambda self: [str(tmp_path / "packages")])

    def own_imports():
        """Which of the names go to the package that they're imported in."""
        engine = Engine(roots=[str(tmp_path / "my-project")])
        for name in names:
            analyzer = engine.analyzer(str(tmp_path / "my-project" / "circles-source" / ("use_" + name + ".coco")), wait=False)
            if any(os.path.basename(loc[0]) == "__init__.coco" for loc in analyzer.definitions(1, len("print("))):
                yield name

    assert list(own_imports()) == ["circles", "my_project"]
    # (what Python 3.8 and 3.9 don't have)
    monkeypatch.delattr(sys, "stdlib_module_names", raising=False)
    assert list(own_imports()) == ["circles", "my_project"]
    assert all(resolve.is_standard_module(name) for name in ("sys", "json", "typing", "math"))
    assert not any(resolve.is_standard_module(name) for name in ("test", "pytest", "coconut", "not_installed"))


def test_goto_builtins(client, project):
    text = "print([1] |> fmap$((.+1)), len('a'))\nimport os.path\nos.path.join('a', 'b')\n"
    uri = client.open(os.path.join(project, "uses_builtins.coco"), text)
    (name, line, _), = goto_locations(client, uri, pos(text, 0, "fmap"))
    assert name == "__init__.pyi"  # (the type stub, rather than the header of a compiled file)
    if jedi_available():
        assert [loc[0] for loc in goto_locations(client, uri, pos(text, 0, "len"))] == ["builtins.pyi"]
        (name, line, _), = goto_locations(client, uri, pos(text, 2, "join"))
        assert name.split(".")[0] in ("posixpath", "ntpath", "genericpath")


def test_references_stop_when_cancelled(goto_project):
    analyzer, relative, sources, definitions, uses = goto_project
    path, line, start, end = definitions["Base"]
    for find in ("references", "rename_locations", "implementations"):
        kwargs = {"everywhere": True} if find == "references" else {}
        with pytest.raises(Cancelled):
            getattr(analyzer(path), find)(line, start, cancelled=lambda: True, **kwargs)


def test_goto_unknown_types(tmp_path):
    # attributes (and keyword arguments) of what isn't known go to the only things that have them
    text = textwrap.dedent('''\
        data Settings(width, height):
            def scaled(self, factor) = self._replace(width=self.width * factor)

        def wider(settings) = settings.scaled(factor=2).width
        def shorter(settings) = settings._replace(height=1)
        def shout(text) = text.upper()
    ''')
    write_files(tmp_path, {"settings.coco": text})
    analyzer = Engine(roots=[str(tmp_path)]).analyzer(str(tmp_path / "settings.coco"), wait=False)

    def goto(line, name):
        start = pos(text, line, name)
        return [(os.path.basename(loc[0]),) + tuple(loc[1:3]) for loc in analyzer.definitions(start["line"], start["character"])]

    assert goto(3, "scaled") == [("settings.coco", 1, 8)]
    assert goto(3, "factor") == [("settings.coco", 1, 21)]
    assert goto(3, "width") == [("settings.coco", 0, 14)]
    assert goto(4, "height") == [("settings.coco", 0, 21)]
    if jedi_available():
        assert [loc[0] for loc in goto(5, "upper")] == ["builtins.pyi"]


def test_rename_with_modules_as_values(tmp_path):
    # the functions of a module that's used as a value can be used by anything that isn't known
    text = "def run(x) = x\n"
    write_files(tmp_path, {
        "first.coco": text,
        "second.coco": text,
        "either.coco": "import first\nimport second\nprint([module.run(1) for module in (first, second)])\n",
    })
    analyzer = Engine(roots=[str(tmp_path)]).analyzer(str(tmp_path / "first.coco"), wait=False)
    with pytest.raises(ValueError, match="it could also be something else in either.coco:3"):
        analyzer.rename_locations(0, 4)
    write_files(tmp_path, {"either.coco": "import first\ndef run_in(module) = module.run(1)\nrun_in(first)\n"})
    with pytest.raises(ValueError, match="there's no way to tell whether it's the same one in either.coco:2"):
        analyzer.rename_locations(0, 4)
    write_files(tmp_path, {"either.coco": "import first\ndef run_it(thing) = thing.run(1)\nfirst.run(1)\n"})
    name, locations = analyzer.rename_locations(0, 4)
    assert name == "run" and [loc[1:] for loc in locations] == [(0, 4, 7), (2, 6, 9)]


def test_references_and_highlight(client, main_uri):
    result = client.request("textDocument/references", {
        "textDocument": td(main_uri), "position": pos(MAIN, 12, "p"), "context": {"includeDeclaration": True},
    })
    starts = [r["range"]["start"] for r in result]
    assert pos(MAIN, 12, "p") in starts and pos(MAIN, 13, "p.", 0) in starts
    highlights = client.request("textDocument/documentHighlight", {"textDocument": td(main_uri), "position": pos(MAIN, 6, "a", 0, 1)})
    assert len(highlights) == 2


def test_rename(client, main_uri):
    prep = client.request("textDocument/prepareRename", {"textDocument": td(main_uri), "position": pos(MAIN, 9, "n)")})
    assert prep["placeholder"] == "n"
    edit = client.request("textDocument/rename", {"textDocument": td(main_uri), "position": pos(MAIN, 9, "n)"), "newName": "k"})
    edits = edit["changes"][main_uri]
    assert len(edits) == 3
    assert all(e["range"]["start"]["line"] == 9 for e in edits)
    with pytest.raises(LspError):
        client.request("textDocument/rename", {"textDocument": td(main_uri), "position": pos(MAIN, 9, "n)"), "newName": "not valid"})


def test_document_symbols(client, main_uri):
    symbols = client.request("textDocument/documentSymbol", {"textDocument": td(main_uri)})
    names = [s["name"] for s in symbols]
    assert names[:5] == ["Point", "add", "fact", "result", "p"]
    point = symbols[0]
    assert point["detail"] == "data"
    assert [c["name"] for c in point["children"]] == ["norm"]
    fact = symbols[2]
    assert fact["range"]["start"]["line"] == 8 and fact["range"]["end"]["line"] == 9


UNION = textwrap.dedent('''\
    union Expr:
        data Num(n: int)
        union Op:
            data Add(left: Expr, right: Expr)
        class Hole
        with:
            def size(self) -> int = 1
    x = Num(1)
''')


@pytest.mark.skipif(not coconut_has_union(), reason="needs a version of Coconut with union")
def test_union_document_symbols(client, project):
    uri = client.open(os.path.join(project, "union_symbols.coco"), UNION)
    assert [d for d in client.diagnostics(uri) if d["severity"] == 1] == []
    symbols = client.request("textDocument/documentSymbol", {"textDocument": td(uri)})
    # (a union is shown with its variants, including those of the unions in it, and the methods of its with: block in it)
    assert [s["name"] for s in symbols] == ["Expr", "x"]
    expr = symbols[0]
    assert expr["detail"] == "union"
    assert expr["range"]["start"]["line"] == 0 and expr["range"]["end"]["line"] == 6
    assert [c["name"] for c in expr["children"]] == ["Num", "Op", "Hole", "size"]
    num, op, hole, size = expr["children"]
    assert num["detail"] == "data" and op["detail"] == "union"
    assert [c["name"] for c in op["children"]] == ["Add"]


@pytest.mark.skipif(not coconut_has_case_data(), reason="needs a version of Coconut with case data")
def test_case_data_document_symbols(client, project):
    # case data, which union replaced, is shown as the union it is, with versions of Coconut from before union too
    text = "case data Shape:\n    case Circle(r)\n    case Square(side)\n    def kind(self) = 1\nx = Circle(1)\n"
    uri = client.open(os.path.join(project, "case_data_symbols.coco"), text)
    assert [d for d in client.diagnostics(uri) if d["severity"] == 1] == []
    symbols = client.request("textDocument/documentSymbol", {"textDocument": td(uri)})
    assert [s["name"] for s in symbols] == ["Shape", "x"]
    shape = symbols[0]
    assert shape["detail"] == "union" and shape["selectionRange"]["start"] == pos(text, 0, "Shape")
    assert [(c["name"], c["detail"]) for c in shape["children"]] == [("Circle", "data"), ("Square", "data"), ("kind", "")]


def test_hover_union(client, project):
    uri = client.open(os.path.join(project, "union_hover.coco"), UNION)
    client.diagnostics(uri)
    # (with versions of Coconut from before union, which can't compile this, the docs still come from the source)
    for line, word in ((0, "union"), (2, "union"), (5, "with")):
        result = client.request("textDocument/hover", {"textDocument": td(uri), "position": pos(UNION, line, word, 1)})
        assert "sum type" in result["contents"]["value"] and "#union" in result["contents"]["value"], (line, result)


def test_hover_match_expression_case(client, project):
    text = 'def sign(n) = match n:\n    case 0 = "zero"\n    case _ = "nonzero"\nmatch [1]:\n    case [x]:\n        pass\n'
    uri = client.open(os.path.join(project, "match_expr_hover.coco"), text)
    client.diagnostics(uri)
    # the case of a match expression ('case <pattern> = <result>') shows the docs for match expressions, and a match
    #  statement's case its own (with any version of Coconut, since the docs come from the source)
    for line in (1, 2):
        result = client.request("textDocument/hover", {"textDocument": td(uri), "position": pos(text, line, "case", 1)})
        assert "#match-expressions" in result["contents"]["value"], (line, result)
    result = client.request("textDocument/hover", {"textDocument": td(uri), "position": pos(text, 4, "case", 1)})
    assert "#match-expressions" not in result["contents"]["value"] and "DOCS.html#case" in result["contents"]["value"], result


def test_symbols_from_source(client, project):
    text = (
        "from typing import Iterable, Any as Anything, TypeForm\n"
        "import os.path\n"
        "data Vec(x: int, y: int):\n"
        "    case def scaled:\n"
        "        case(self, 1) = self\n"
        "        case(self, by) = (\n"
        "            Vec(self.x * by, self.y * by)\n"
        "        )\n"
        "\n"
        "# after\n"
        "case def total:\n"
        "    type(vecs: Iterable[Vec]) -> Anything\n"
        "    case([]) = os.path.sep\n"
        "    case(vecs) = 1\n"
        "\n"
        "last = (\n"
        "    1\n"
        ")\n"
    )
    uri = client.open(os.path.join(project, "symbols_from_source.coco"), text)
    client.diagnostics(uri)
    symbols = client.request("textDocument/documentSymbol", {"textDocument": td(uri)})
    # (what's only imported isn't defined here, whatever imports are compiled to)
    assert [s["name"] for s in symbols] == ["Vec", "total", "last"]
    vec, total, last = symbols
    # (each covers everything in it, for breadcrumbs and sticky scroll, including cases that aren't compiled to anything in it)
    scaled, = [c for c in vec["children"] if c["name"] == "scaled"]
    assert (scaled["range"]["start"]["line"], scaled["range"]["end"]["line"]) == (3, 7)
    assert (vec["range"]["start"]["line"], vec["range"]["end"]) == (2, {"line": 7, "character": 9})
    assert (total["range"]["start"]["line"], total["range"]["end"]["line"]) == (10, 13)
    # (also while the file doesn't compile, and if it hasn't ever)
    broken = text.replace("    case(vecs) = 1\n", "    case([x]) = 1\n    case(vecs) = 1 +\n")
    for broken_uri, version in ((uri, 2), (os.path.join(project, "symbols_from_broken_source.coco"), 1)):
        if version == 1:
            broken_uri = client.open(broken_uri, broken)
        else:
            client.change(broken_uri, broken, version)
        assert any(d["severity"] == 1 for d in client.diagnostics(broken_uri, version=version))
        symbols = client.request("textDocument/documentSymbol", {"textDocument": td(broken_uri)})
        total, = [s for s in symbols if s["name"] == "total"]
        assert (total["range"]["start"]["line"], total["range"]["end"]["line"]) == (10, 14)


def test_workspace_symbols(client, main_uri):
    result = client.request("workspace/symbol", {"query": "trip"})
    assert [r["name"] for r in result] == ["triple"]
    assert result[0]["location"]["uri"].endswith("helpers.coco")
    result = client.request("workspace/symbol", {"query": "Point"})
    assert any(r["name"] == "Point" for r in result)


def test_completion_while_typing(client, project):
    path = os.path.join(project, "typing.coco")
    base = MAIN.replace("from helpers import double\n", "")
    uri = client.open(path, base)
    client.diagnostics(uri)
    # start typing a new line: the document no longer compiles, completion must still work
    typed = base + "p.no"
    client.change(uri, typed, 2)
    line = len(typed.splitlines()) - 1
    result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": line, "character": 4}})
    labels = [i["label"] for i in result["items"]]
    assert "norm" in labels
    typed = base + "os.path.jo"
    client.change(uri, typed, 3)
    result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": line, "character": 10}})
    assert "join" in [i["label"] for i in result["items"]]
    # completion inside a method body, on self
    typed = base.replace(
        "    def norm(self) = (self.x**2 + self.y**2)**0.5\n",
        "    def norm(self) = (self.x**2 + self.y**2)**0.5\n    def other(self):\n        self.\n",
    )
    client.change(uri, typed, 4)
    result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": 5, "character": 13}})
    labels = [i["label"] for i in result["items"]]
    assert "norm" in labels and "x" in labels
    # Coconut built-ins and keywords
    typed = base + "fm"
    client.change(uri, typed, 5)
    result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": line, "character": 2}})
    fmap = [i for i in result["items"] if i["label"] == "fmap"]
    assert fmap and "Coconut" in fmap[0]["documentation"]["value"]


ATTRIBUTE_COMPLETION = textwrap.dedent('''\
    import io
    data Point(x: int, y: int = 0):
        def total(self) -> int = self.¦x + self.y
        @property
        def shifted(self) = self |> .¦total()
    union Shape:
        data Circle(radius: float)
        data Dot
        with:
            def area(self) = self.¦radius
            def doubled(self) = match self:
                case Circle() as c = c.¦radius * 2
                case Dot() = 0
    class Failed(Exception):
        def __init__(self, code: int):
            self.code = code
    def by_x(points: Point[], name: str) = points |> map$(.¦x) |> list |> name.¦join
    def show(named) = [f"{name} {point.¦x}" for name, point in named]
    def next_x(point: Point) = result where:
        result = point.¦x + 1
    def load():
        try:
            open("f")
        except* Failed as group:
            print(group.¦exceptions)
        try:
            open("f")
        except Failed as err:
            print(err.¦code)
    move = p => p |> (.¦x += 1)
    after = Point(1).¦y; before = "a.¦b" + io.¦StringIO("")  # a comment.¦b
    case def f:
        type(self: Point, final shape: Shape, /, n: int = 0, *, key: Point) -> int
        case(p, Circle(r), n if n.¦real > 3) = p.¦x + n.¦real
        case(p, s, _, key=k) = s.¦area()
''')


def test_tuple_attribute_completion(client, project):
    # a data type's own fields and methods come before the ones it only has since it's a tuple, which jedi gives
    text = "data Point(x: int, y: int = 0):\n    def total(self) -> int = self.x + self.y\nafter = Point(1)"
    uri = client.open(os.path.join(project, "tuples.coco"), text)
    client.diagnostics(uri)
    client.change(uri, text + ".", 2)
    result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": 2, "character": len("after = Point(1).")}})
    shown = [item["label"] for item in sorted(result["items"], key=lambda item: item["sortText"])]
    assert {"x", "y", "total"} <= set(shown)
    if jedi_available():
        assert max(shown.index(name) for name in ("x", "y", "total")) < min(shown.index(name) for name in ("count", "index")), shown


def test_attribute_completion(client, project):
    # what's after a dot, once there's nothing there yet, wherever in a statement that is
    uri = client.open(os.path.join(project, "attributes.coco"), ATTRIBUTE_COMPLETION.replace("¦", ""))
    client.diagnostics(uri)
    expected = [
        # (what completion gives, and what it doesn't)
        ({"x", "y", "total", "shifted"}, {"radius", "print"}),
        ({"x", "y", "total", "shifted"}, {"radius", "print"}),
        ({"radius", "area"}, {"x"}),
        ({"radius", "area"}, {"x"}),
        ({"x", "radius"}, {"print"}),  # (it isn't known what this is an attribute of)
        ({"join", "upper"}, {"x"}),
        ({"x", "radius"}, {"print"}),  # (nor for this one)
        ({"x", "total"}, {"radius"}),
        ({"exceptions", "split"}, {"code"}),
        ({"code", "args"}, {"exceptions"}),
        ({"x", "radius"}, {"print"}),
        ({"x", "total"}, {"radius"}),
        (set(), {"b", "x"}),
        ({"StringIO"}, {"x"}),
        (set(), {"b", "x"}),
        ({"real"}, {"x"}),  # (cases' parameters have the types that the case def's type signatures give them)
        ({"x", "total"}, {"radius"}),
        ({"real"}, {"x"}),
        ({"area"}, {"x"}),
    ]
    places = list(re.finditer(r"¦\w+", ATTRIBUTE_COMPLETION))
    assert len(places) == len(expected)
    for version, (place, (included, excluded)) in enumerate(zip(places, expected), 2):
        before = ATTRIBUTE_COMPLETION[:place.start()].replace("¦", "")
        client.change(uri, before + ATTRIBUTE_COMPLETION[place.end():].replace("¦", ""), version)
        line, character = before.count("\n"), len(before) - before.rfind("\n") - 1
        result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": line, "character": character}})
        labels = [item["label"] for item in result["items"]]
        assert included <= set(labels) and not excluded & set(labels) and len(set(labels)) == len(labels), (before.split("\n")[-1], labels)
    # (including attributes of what's in the files that it imports from)
    text = "from main import Point\nmove = (.x"
    client.change(uri, text, len(places) + 2)
    result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": 1, "character": 10}})
    assert [item["label"] for item in result["items"]] == ["x"]


def test_function_attributes(client, project):
    # functions have attributes too, including ones in f-strings and ones that are only known to be functions by how they're used
    lines = [
        "def handler(x) = x + 1",
        "class Router:",
        "    def route(self, handler, then: int -> str) =",
        "        names = (handler.__name__, then.__name__, self.route.__name__)",
        "        f'{handler.__code__} {route_all.__code__}'",
        "def route_all(routers) = routers |> map$(.route(handler, str)) |> list",
        "print(handler.__name__, handler.__code__.co_name, (.__name__))",
    ]
    text = "\n".join(lines) + "\n"
    uri = client.open(os.path.join(project, "functions.coco"), text)
    client.diagnostics(uri)
    version = 1
    for i, line in enumerate(lines):
        for match in re.finditer(r"\.(__\w+__)", line):
            name = match.group(1)
            result = client.request("textDocument/hover", {"textDocument": td(uri), "position": {"line": i, "character": match.start(1)}})
            # (a method's are properties, as in 'def __name__(self) -> str')
            assert result and re.search(name + r".*(: |-> )" + ("str" if name == "__name__" else "CodeType"), result["contents"]["value"]), (line, name, result)
            version += 1
            typed = lines[:i] + [line[:match.start(1)] + line[match.end(1):]] + lines[i + 1:]
            client.change(uri, "\n".join(typed) + "\n", version)
            result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": i, "character": match.start(1)}})
            labels = [item["label"] for item in result["items"]]
            assert {"__name__", "__code__"} <= set(labels) and len(set(labels)) == len(labels), (line, labels)
            version += 1
            client.change(uri, text, version)
            client.diagnostics(uri)


def test_signature_help(client, main_uri, project):
    path = os.path.join(project, "sig.coco")
    text = "def add(a, b) = a + b\nadd(1, "
    uri = client.open(path, text)
    result = client.request("textDocument/signatureHelp", {"textDocument": td(uri), "position": {"line": 1, "character": 7}})
    assert result["signatures"][0]["label"] == "add(a, b)"
    assert result["activeParameter"] == 1


SIGNATURES = textwrap.dedent('''\
    import helpers
    def pairs[T](xs: T[], key: T -> int, /, by: (int; int) = (1, 2), *, start=0, **rest) -> (T; int)[] = []
    case def size:
        """The size of xs."""
        type(xs: int[], by: int = ...) -> int
        case([], by=1) = 0
        case([_] + xs, by=1) = size(xs, by) + 1
    case def pick:
        case(int() as n) = n
        case(
            x,  # (the bigger one)
            y if x > y,
        ) = y
    match def fact(0) = 1
    addpattern def fact(n) = n * fact(n - 1)
    union Shape:
        data Circle(radius: float, name: str = "a, b")
        data Dot
        with:
            def scaled(self, by: float) -> Shape = self
    class Loader:
        def __init__(self, path: str?):
            self.path = path
        @staticmethod
        def open_all(paths: str[]) = paths
        def load(self) -> str = self.path or ""
''')


def test_signature_help_shows_source(client, project):
    # signatures are shown the way they're written in the Coconut source, however something is called
    uri = client.open(os.path.join(project, "signatures.coco"), SIGNATURES)
    client.diagnostics(uri)
    pairs = "pairs[T](xs: T[], key: T -> int, /, by: (int; int) = (1, 2), *, start=0, **rest) -> (T; int)[]"
    for version, (call, signatures, active) in enumerate([
        ("pairs(", [pairs], "xs: T[]"),
        ("pairs([1, 2], x => x, ", [pairs], "by: (int; int) = (1, 2)"),
        ("pairs([1, 2], x => x, start=", [pairs], "start=0"),
        ("pairs([1, 2], x => x, other=", [pairs], "by: (int; int) = (1, 2)"),
        ("xs |> pairs$(?, ", [pairs], "key: T -> int"),
        ("print(pairs(\n    [(1, 2)],  # (a comment\n    [f(')'), ", [pairs], "key: T -> int"),
        ("size([1], ", ["size(xs: int[], by: int = ...) -> int"], "by: int = ..."),
        ("pick(1, ", ["pick(int() as n)", "pick(x, y if x > y)"], "y if x > y"),
        ("fact(", ["fact(0)", "fact(n)"], "0"),
        ("Circle(1, ", ['Circle(radius: float, name: str = "a, b")'], 'name: str = "a, b"'),
        ("Dot(", ["Dot()"], None),
        ("Dot().scaled(", ["scaled(by: float) -> Shape"], "by: float"),
        ("Loader(", ["Loader(path: str?)"], "path: str?"),
        ("Loader(None).open_all(", ["open_all(paths: str[])"], "paths: str[]"),
        ("Loader(None).load(", ["load() -> str"], None),
        ("helpers.double(", ["double(x)"], "x"),
        ("safe_call(int, ", ["safe_call(func, /, *args, **kwargs)"], "*args"),
        ("def as_hex(x: float) = x.hex(", ["hex() -> str"], None),
        ("def new(x, ", [], None),
        ("(1, ", [], None),
    ], 2):
        text = SIGNATURES + call
        client.change(uri, text, version)
        position = {"line": text.count("\n"), "character": len(text) - text.rfind("\n") - 1}
        result = client.request("textDocument/signatureHelp", {"textDocument": td(uri), "position": position})
        labels = [signature["label"] for signature in result["signatures"]] if result else []
        assert labels == signatures, (call, labels)
        if active is not None:
            shown = result["signatures"][result["activeSignature"]]
            assert shown["parameters"][result["activeParameter"]]["label"] == active, (call, result)
            assert active in shown["label"]


@pytest.mark.skipif(not coconut_lists_redefined_builtins(), reason="needs a version of Coconut whose header lists the built-ins it imports in files that redefine some")
def test_redefined_builtins(client, project):
    # (the header lists the built-ins that it imports in files that redefine some of them)
    text = """from itertools import \\count
\\map = 5
def total(xs):
    from functools import \\reduce
    return reduce((+), xs)
for \\takewhile in (count(map), total([])):
    print(takewhile)
data Point(first_coord, second_coord)
points = [Point(1, 2)]
"""
    uri = client.open(os.path.join(project, "redefined.coco"), text)
    assert client.diagnostics(uri) == []
    client.change(uri, text + "points[0].", 2)
    items = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": 9, "character": 10}})
    assert "first_coord" in [item["label"] for item in items["items"]]


def test_compiled_request(client, main_uri):
    result = client.request("coconut/compiled", {"textDocument": td(main_uri)})
    assert result["upToDate"]
    assert "class Point" in result["compiled"]
    info = client.request("coconut/info", {})
    assert info["coconut_version"]


def test_settings_change_recompiles(client, project):
    # 'match x:' style errors aside, use a target-dependent feature: walrus requires 3.8+
    text = "if (n := 10) > 5:\n    print(n)\n"
    uri = client.open(os.path.join(project, "target.coco"), text)
    assert [d for d in client.diagnostics(uri) if d["severity"] == 1] == []
    client.notify("workspace/didChangeConfiguration", {"settings": {"coconut": {"target": "2.7"}}})
    diags = client.diagnostics(uri)
    assert any(d["severity"] == 1 for d in diags), diags
    client.notify("workspace/didChangeConfiguration", {"settings": {"coconut": {"target": "sys"}}})
    assert [d for d in client.diagnostics(uri) if d["severity"] == 1] == []
    # (clearing it in the editor goes back to the default)
    client.notify("workspace/didChangeConfiguration", {"settings": {"coconut": {"target": "2.7"}}})
    assert any(d["severity"] == 1 for d in client.diagnostics(uri))
    client.notify("workspace/didChangeConfiguration", {"settings": {"coconut": {"target": ""}}})
    assert [d for d in client.diagnostics(uri) if d["severity"] == 1] == []


def test_cross_module_intelligence(client, project):
    # helpers.coco has no compiled helpers.py, so jedi only sees it through the overlay
    assert not os.path.exists(os.path.join(project, "helpers.py"))
    text = "import helpers\nfrom helpers import double\nhelpers.tr\ndouble(\n"
    uri = client.open(os.path.join(project, "importer.coco"), text)
    client.diagnostics(uri)
    result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": 2, "character": 10}})
    assert "triple" in [i["label"] for i in result["items"]]
    sig = client.request("textDocument/signatureHelp", {"textDocument": td(uri), "position": {"line": 3, "character": 7}})
    assert sig["signatures"][0]["label"] == "double(x)"
    hover = client.request("textDocument/hover", {"textDocument": td(uri), "position": {"line": 1, "character": 22}})
    assert "double(x)" in hover["contents"]["value"]
    result = client.request("textDocument/definition", {"textDocument": td(uri), "position": {"line": 3, "character": 2}})
    assert result and result[0]["uri"].endswith("helpers.coco")
    assert result[0]["range"]["start"] == {"line": 0, "character": 4}


def test_completion_before_imports_are_compiled(tmp_path):
    pytest.importorskip("jedi")
    from coconut_ls.overlay import Overlay
    write_files(tmp_path, {"proj/helpers.coco": HELPERS})
    path, text = str(tmp_path / "proj" / "main.coco"), "import helpers\nhelpers.tr\n"
    overlay = Overlay(lambda text: "def triple(x):\n    return x * 3\n", str(tmp_path / "mirror"))

    def completions():
        analyzer = Analyzer(path, text, workspace_roots=[str(tmp_path / "proj")], overlay=overlay)
        return [item["label"] for item in analyzer.completions(1, len("helpers.tr"))]

    # (this is what the server does when something's completed as soon as a new project is opened)
    completions()
    overlay.prepare(path, text, [str(tmp_path / "proj")])
    assert completions() == ["triple"]


def test_module_completion(tmp_path):
    write_files(tmp_path, {
        "shapes/__init__.coco": "from .round import Circle as Round\nfrom .flat import *\nimport os\nunit = 1\n",
        "shapes/round.coco": "import sys\ndata Circle(r)\n",
        "shapes/flat.coco": "from .round import Circle\n\ndef square(x) = x\ndef _hidden() = 1\nclass Flat\noperator ++\ndef (x) ++ (y) = x\n",
    })

    def completions(text):
        analyzer = Analyzer(str(tmp_path / "main.coco"), text, workspace_roots=[str(tmp_path)])
        return dict((item["label"], item["kind"]) for item in analyzer.completions(text.count("\n"), len(text.split("\n")[-1])))

    # (these files haven't been compiled, so only their source has them)
    assert completions("import shapes.flat as flat\nflat.") == {"square": 3, "_hidden": 3, "Flat": 7}
    assert completions("from shapes import flat\nprint(flat.s") == {"square": 3}
    # a package also has what it imports
    found = completions("import shapes\nshapes.")
    assert {"Round": 6, "square": 3, "Flat": 7, "unit": 6}.items() <= found.items() and "_hidden" not in found and "Circle" not in found, found


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="needs POSIX permissions")
def test_overlay_dir(tmp_path, monkeypatch):
    from coconut_ls import overlay
    monkeypatch.setattr(overlay.sys, "platform", "linux")
    monkeypatch.setattr(overlay.tempfile, "mkdtemp", lambda prefix: "temporary")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "caches"))
    mirror = tmp_path / "caches" / "coconut-language-server" / "mirror"
    old_umask = os.umask(0o002)
    try:
        # the same directory every time, even if new directories can be written to by the user's group
        for _ in range(2):
            assert overlay.default_base_dir() == str(mirror)
            assert not mirror.stat().st_mode & 0o077 and not mirror.parent.stat().st_mode & 0o077
        mirror.parent.chmod(0o775)
        assert overlay.default_base_dir() == str(mirror)
        # but never one that others could have put something in
        mirror.chmod(0o777)
        assert overlay.default_base_dir() == "temporary"
        monkeypatch.setenv("XDG_CACHE_HOME", "relative")
        monkeypatch.chdir(tmp_path)
        assert overlay.default_base_dir() == "temporary"
        assert not (tmp_path / "relative").exists()
    finally:
        os.umask(old_umask)


@pytest.mark.parametrize("where", [".venv", "setting"])
def test_project_environment(tmp_path, where):
    # the server analyzes code with the packages in the project's environment, even if it isn't the
    #  environment the server runs in (as when Coconut is installed as a tool with uv or pipx)
    project = tmp_path / "proj"
    project.mkdir()
    make_venv(project / ("envs/coconut-project" if where == "setting" else ".venv"), {
        "venvonlypkg": "def venv_only_function(x: int) -> str:\n    return str(x)\n",
    })
    init_options = {"python": "envs/coconut-project"} if where == "setting" else None
    client = LspClient(str(project), init_options=init_options, env=without_virtual_env())
    try:
        text = "import venvonlypkg\nvenvonlypkg.venv_\n"
        uri = client.open(str(project / "use.coco"), text)
        client.diagnostics(uri)
        result = client.request("textDocument/completion", {"textDocument": td(uri), "position": {"line": 1, "character": 17}})
        assert "venv_only_function" in [i["label"] for i in result["items"]]
    finally:
        client.close()


@pytest.mark.parametrize("setting", [True, "auto"])
def test_pyright_type_checking(project, setting):
    pytest.importorskip("pyright")
    client = LspClient(project, init_options={"pyright": setting})
    try:
        text = "def g() -> int = 1\ndef f(x: int) -> str = x\nw: str = g()\nok: int = g()\n"
        uri = client.open(os.path.join(project, "typed.coco"), text)
        diags = client.wait_notification(
            "textDocument/publishDiagnostics",
            lambda p: p["uri"] == uri and any(d.get("source") == "pyright" for d in p["diagnostics"]),
            timeout=330,  # the first run may have to install Pyright's Node.js package
        )["diagnostics"]
        pyright = sorted((d["range"]["start"]["line"], d["range"]["start"]["character"], d["code"]) for d in diags if d.get("source") == "pyright")
        assert pyright == [(1, 23, "reportReturnType"), (2, 9, "reportAssignmentType")], diags
    finally:
        client.close()


def test_checker_output_encoding():
    # what type checkers write is read as UTF-8, whatever encoding Python uses by default (e.g. on Windows)
    code = r"""
import sys
from coconut_ls.typecheck import run_checker
raw = r"import sys; sys.stdout.buffer.write(b'\xc2\xa0')"
encoded = r"print(u'\u03c0')"
print([ascii(run_checker("test", [sys.executable, "-c", args], None, 60)[0].strip("\r\n")) for args in (raw, encoded)])
"""
    env = dict(os.environ, LC_ALL="C", PYTHONCOERCECLOCALE="0", PYTHONUTF8="0")
    env.pop("PYTHONIOENCODING", None)
    env["PYTHONPATH"] = os.pathsep.join(path for path in sys.path if path)
    out = subprocess.check_output([sys.executable, "-c", code], env=env)
    assert out.decode("ascii").strip() == str([ascii("\xa0"), ascii("\u03c0")])


def test_pyright_server_notices_changes(tmp_path, monkeypatch):
    # Pyright keeps running between checks, but finds what it would if it had just been started
    pytest.importorskip("pyright")
    from coconut_ls import typecheck
    from coconut_ls.pyright_server import CheckDropped, PyrightServers
    # (in directories whose names start with a dot, as the ones that caches are in do)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / ".cache"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / ".cache"))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setattr(typecheck, "pyright_config_file", str(tmp_path / "home" / "config.json"))
    root = tmp_path / "proj"
    package = root / "package"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "helper.coco").write_text("def f(x: int) -> int = x\n")
    (root / "plain.py").write_text("def g() -> int:\n    return 1\n")
    main = package / "main.coco"
    other = root / "other.coco"
    engine = Engine({}, [str(root)])
    servers = PyrightServers()

    def check(path, text, servers=servers):
        path.write_text(text)
        _, good = engine.compile(str(path))
        return typecheck.run_pyright(str(path), text, good.compiled, engine.overlay, [str(root)], servers=servers)

    def errors(path, text):
        return [(diag["range"]["start"]["line"] + 1, diag.get("code")) for diag in check(path, text)]

    def running():
        return [server for _, server in servers.servers.values()]

    text = "from .helper import f\nfrom plain import g\nx: str = f(1)\ny: int = g()\n"
    try:
        assert errors(main, text) == [(3, "reportAssignmentType")]
        first, = running()
        assert check(main, text) == check(main, text, None)
        assert errors(main, text + "\nz: str = g()\n") == [(3, "reportAssignmentType"), (6, "reportAssignmentType")]
        # changes to Coconut and Python files that it imports
        (package / "helper.coco").write_text("def f(x: int) -> str = str(x)\n")
        assert errors(main, text) == []
        (root / "plain.py").write_text("def g() -> list[int]:\n    return [1]\n")
        assert errors(main, text) == [(4, "reportAssignmentType")]
        # files that didn't exist before or don't anymore, including ones that another file imports
        text = "from .helper import f\nfrom .new import h\nx: str = h(f(1))\n"
        assert errors(main, text) == [(2, "reportMissingImports")]
        (package / "new.coco").write_text("from indirect import value\ndef h(x: str) = value\n")
        (root / "indirect.pyi").write_text("value: str\n")
        assert errors(main, text) == []
        (root / "indirect.pyi").write_text("value: int\n")
        assert errors(main, text) == [(3, "reportAssignmentType")]
        (root / "indirect.pyi").write_text("value: str\n")
        assert errors(main, text) == []
        # another file, which imports the one that was just checked
        assert errors(other, "from package.main import x\ny: int = x\n") == [(2, "reportAssignmentType")]
        assert errors(main, "x: int = 1\n") == []
        assert errors(other, "from package.main import x\ny: int = x\n") == []
        assert running() == [first] and not servers.failures
        # Pyright's configuration
        assert errors(main, "import os\n") == []
        (tmp_path / "home").mkdir()
        (tmp_path / "home" / "config.json").write_text(json.dumps({"reportUnusedImport": "error"}))
        assert errors(main, "import os\n") == [(1, "reportUnusedImport")]
        second, = running()
        assert second is not first and first.proc.returncode is not None
        # packages installed in the project's environment
        text = "from installed import x\ny: str = x\n"
        assert errors(main, text) == [(1, "reportMissingImports")]
        site_dir = make_venv(root / ".venv", {"installed": "x: int = 1\n"})
        assert errors(main, text) == [(2, "reportAssignmentType")]
        make_venv(root / ".venv", {"another": "x: str = ''\n"})
        assert os.path.isdir(str(site_dir))
        assert errors(main, "from another import x\ny: str = x\n") == []
        # it's started again if it dies
        third, = running()
        typecheck.kill_tree(third.proc)
        third.proc.wait()
        assert errors(main, "x: str = 1\n") == [(1, "reportAssignmentType")]
        fourth, = running()
        assert fourth is not third
    finally:
        servers.close()
    assert fourth.proc.returncode is not None and not typecheck._running
    with pytest.raises(CheckDropped):
        check(main, "x = 1\n")


# imitates the pyright package's language server, except that what it does depends on what's in the text
FAKE_PYRIGHT_SERVER = r"""
import json
import os
import socket
import subprocess
import sys

def read():
    length = None
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            sys.exit()
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
        elif not line.strip():
            return json.loads(sys.stdin.buffer.read(length).decode("utf-8"))

def write(message):
    body = json.dumps(dict(message, jsonrpc="2.0")).encode("utf-8")
    sys.stdout.buffer.write(b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body)
    sys.stdout.buffer.flush()

def diagnostic(line, severity, message):
    return {"range": {"start": {"line": line, "character": 0}, "end": {"line": line, "character": 1}}, "severity": severity, "message": message}

if __name__ == "__main__":
    print("installing Node...", flush=True)
    text = None
    while True:
        message = read()
        method, params = message.get("method"), message.get("params")
        if method == "textDocument/didOpen":
            text = params["textDocument"]["text"]
        elif method == "textDocument/didChange":
            text = params["contentChanges"][0]["text"]
        if method != "textDocument/diagnostic":
            if "id" in message:
                write({"id": message["id"], "result": {}})
        elif "dies" in text:
            os._exit(1)
        elif "hangs" in text:
            subprocess.call([sys.executable, "-c", "import socket, sys, time; s = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); time.sleep(600)", os.environ["TEST_PORT"]])
        elif "unsupported" in text:
            write({"id": message["id"], "error": {"code": -32601, "message": "unknown method"}})
        elif "nothing" in text:
            write({"id": message["id"], "result": {"kind": "full", "items": []}})
        else:
            line = next(i for i, line in enumerate(text.splitlines()) if "good" in line)
            write({"id": message["id"], "result": {"kind": "full", "resultId": "1", "items": [
                diagnostic(line, 1, "problem"), diagnostic(line, 4, "hint"),
            ]}})
"""


@pytest.fixture
def fake_pyright(tmp_path, monkeypatch):
    """Use FAKE_PYRIGHT_SERVER, and get a function that waits for something that hangs to start, returning one that waits for it to be gone."""
    import socket
    package = tmp_path / "fake" / "pyright"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text("print('no command')")
    (package / "langserver.py").write_text(FAKE_PYRIGHT_SERVER)
    monkeypatch.syspath_prepend(str(package.parent))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(path for path in (str(package.parent), os.environ.get("PYTHONPATH")) if path))
    monkeypatch.delitem(sys.modules, "pyright", raising=False)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    listener.settimeout(120)
    monkeypatch.setenv("TEST_PORT", str(listener.getsockname()[1]))

    def wait_for_start():
        connection = listener.accept()[0]
        connection.settimeout(120)

        def wait_until_gone():
            try:
                assert connection.recv(1) == b""
            except ConnectionResetError:
                pass
            connection.close()
        return wait_until_gone

    yield wait_for_start
    listener.close()


def test_pyright_server_failures(tmp_path, monkeypatch, fake_pyright):
    # whenever anything goes wrong with a Pyright that keeps running, the pyright command is used, and nothing is left running
    from coconut_ls import pyright_server, typecheck
    from coconut_ls.pyright_server import MAX_FAILURES, MAX_SERVERS, CheckDropped, PyrightServers
    monkeypatch.setattr(pyright_server, "OUTDATED_TIME", 0)
    servers = PyrightServers()

    def check(text, name="a", timeout=120, config={"extraPaths": []}, **kwargs):
        directory = tmp_path / name
        directory.mkdir(exist_ok=True)
        return servers.check(str(directory / "pyrightconfig.json"), config, None, str(directory / "main.py"), text, timeout, **kwargs)

    def running():
        return [server for _, server in servers.servers.values()]

    try:
        found, = check("x = 1\ngood = 1\n")["generalDiagnostics"]
        assert found == {
            "file": str(tmp_path / "a" / "main.py"), "severity": "error", "message": "problem", "rule": None,
            "range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 1}},
        }
        first, = running()
        assert check("good")["generalDiagnostics"][0]["range"]["start"]["line"] == 0
        assert running() == [first]
        # (what this depends on isn't kept track of)
        assert check("good", config={"extraPaths": [], "extends": "other.json"}) is None
        assert running() == [first]

        assert check("nothing") is None
        assert servers.failures == 1 and not running() and first.proc.returncode is not None
        assert check("good") and not servers.failures
        assert check("dies") is None
        assert servers.failures == 1 and not running()
        servers = PyrightServers()
        assert check("good")

        # a check that isn't needed anymore, which isn't a failure
        with pytest.raises(CheckDropped):
            gone = []
            check("hangs", is_outdated=lambda: bool(gone or gone.append(fake_pyright())))
        gone[0]()
        assert not servers.failures and not running()
        # (it's only dropped if it doesn't finish first)
        assert check("good")

        with pytest.raises(typecheck.CheckerFailed) as raised:
            # (which can also be over before it hangs)
            check("hangs", timeout=1)
        assert "pyright timed out after 1 seconds" in str(raised.value)
        assert servers.failures == MAX_FAILURES and not running()
        assert check("good") is None and not running()
        servers = PyrightServers()

        # only so many are kept, and not forever
        for i in range(MAX_SERVERS + 1):
            assert check("good", name="many" + str(i))
            if not i:
                first, = running()
        assert len(running()) == MAX_SERVERS and first not in running() and first.proc.returncode is not None
        servers.close_unused()
        assert len(running()) == MAX_SERVERS
        servers.close_unused(0)
        assert not running() and not typecheck._running

        # older versions can't do this
        assert check("unsupported") is None
        assert servers.failures == MAX_FAILURES
        assert check("good") is None and not running()

        servers = PyrightServers()
        for _ in range(MAX_FAILURES):
            assert check("dies") is None
        assert check("good") is None and not running()

        # (only for the file that it keeps failing for)
        servers = PyrightServers()
        for _ in range(MAX_FAILURES):
            assert check("good", name="b")
            assert check("dies") is None
        assert check("good") is None
        assert check("good", name="b")
    finally:
        servers.close()
    assert not typecheck._running
    with pytest.raises(CheckDropped):
        check("good")
    assert not typecheck._running


def test_pyright_check_dropped(tmp_path, fake_pyright):
    # saving a file again while it's being checked checks what's in it now, and nothing is left running when the server exits
    server_dir = str(Path(__file__).resolve().parents[1])
    code = "import sys; sys.path[0] = {path!r}; from coconut_ls import pyright_server, server; pyright_server.OUTDATED_TIME = 0; server.serve_stdio()"
    cmd = [sys.executable, "-c", code.format(path=server_dir)]
    client = LspClient(str(tmp_path), init_options={"pyright": True}, cmd=cmd)
    try:
        uri = client.open(str(tmp_path / "main.coco"), "hangs = 1\n")
        wait_until_gone = fake_pyright()
        client.change(uri, "\ngood = 1\n", 2)
        client.notify("textDocument/didSave", {"textDocument": {"uri": uri}})
        wait_until_gone()
        diags = client.wait_notification(
            "textDocument/publishDiagnostics",
            lambda p: p["uri"] == uri and any(d.get("source") == "pyright" for d in p["diagnostics"]),
            timeout=120,
        )["diagnostics"]
        assert [(d["range"]["start"]["line"], d["message"]) for d in diags] == [(1, "problem")]
        client.change(uri, "hangs = 1\n", 3)
        client.notify("textDocument/didSave", {"textDocument": {"uri": uri}})
        wait_until_gone = fake_pyright()
    finally:
        client.close()
    wait_until_gone()


def test_pyright_server_finds_imports(tmp_path):
    from coconut_ls.pyright_server import ImportedFiles, find_imports
    assert find_imports(textwrap.dedent("""
        import a, b.c as d  # , no
        if True: import e
        x = 1; from . import (  # (no)
            f as g,
            h,
        )
        from ..i.j import k, \\
            l
        from.m import *
        # import no
        import /no, "no"
    """)) == set(["a", "b.c", "e", ".", ".f", ".h", "..i.j", "..i.j.k", "..i.j.l", ".m", ".m.*"])

    mirror, root = tmp_path / "mirror", tmp_path / "root"
    for directory in (mirror / "package", root / "package"):
        directory.mkdir(parents=True)
        (directory / "__init__.py").write_text("from .a import *\n")
        (directory / "a.py").write_text("import package.b, top\n")
        (directory / "b.pyi").write_text("import missing, package.main\n")
    (root / "top.py").write_text("")
    target = str(mirror / "package" / "main.py")
    files = ImportedFiles([str(mirror), str(root)])
    # (what's in the second directory doesn't matter for the modules that the first one has)
    found = files.find_all(target, "from . import a")
    assert sorted(found) == sorted([str(mirror / "package" / "__init__.py"), str(mirror / "package" / "a.py"), str(mirror / "package" / "b.pyi"), str(root / "top.py")])

    text = "import package.a"
    files.find_changes(target, text)
    assert files.find_changes(target, text) == ([], False)
    (root / "package" / "a.py").write_text("changed = True")
    assert files.find_changes(target, text) == ([], False)
    (mirror / "package" / "a.py").write_text("import top, missing")
    assert files.find_changes(target, text) == ([str(mirror / "package" / "a.py")], False)
    assert files.find_changes(target, text) == ([], False)
    (mirror / "missing.py").write_text("")
    assert files.find_changes(target, text) == ([], True)
    assert files.find_changes(target, text) == ([], False)
    os.remove(str(root / "top.py"))
    assert files.find_changes(target, "")[1]
    assert files.find_changes(target, text) == ([], False)


def test_mypy_type_checking(project):
    pytest.importorskip("mypy")
    client = LspClient(project, init_options={"mypy": True})
    try:
        text = "def g() -> int = 1\ndef f(x: int) -> str = x\nw: str = g()\nok: int = g()\n"
        uri = client.open(os.path.join(project, "typed.coco"), text)
        diags = client.wait_notification(
            "textDocument/publishDiagnostics",
            lambda p: p["uri"] == uri and any(d.get("source") == "mypy" for d in p["diagnostics"]),
            timeout=330,  # a cold mypy run on a slow CI machine can take a while
        )["diagnostics"]
        mypy = sorted((d["range"]["start"]["line"], d["range"]["start"]["character"], d["code"]) for d in diags if d.get("source") == "mypy")
        assert mypy == [(1, 23, "return-value"), (2, 9, "assignment")], diags
    finally:
        client.close()


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_type_checking_finds_coconut_stubs(tmp_path, checker):
    # the type checkers find Coconut's stubs even if coconut --pyright or --mypy has never installed them,
    #  and even if the workspace has a compiled __coconut__.py, so that e.g. the TYPE_CHECKING that
    #  pattern matching uses is defined
    pytest.importorskip(checker)
    project = tmp_path / "proj"
    project.mkdir()
    (project / "__coconut__.py").write_text("compiled_header = True\n")
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ)
    env["COCONUT_HOME"] = str(home)
    client = LspClient(str(project), init_options={"pyright": checker == "pyright", "mypy": checker == "mypy"}, env=env)
    try:
        text = textwrap.dedent("""
            case def classify:
                case(0) = "zero"
                case(int(n)) = "int"
                case(_) = "other"
            def f(int(x)) = x + 1
            match [a, b] in [1, 2]:
                print(classify(a), f(b))
            def g() -> int = 1
            w: str = g()
        """)
        uri = client.open(str(project / "typed.coco"), text)
        diags = client.wait_notification(
            "textDocument/publishDiagnostics",
            lambda p: p["uri"] == uri and any(d.get("source") == checker for d in p["diagnostics"]),
            timeout=330,
        )["diagnostics"]
        # (only errors, since e.g. older versions of Coconut get mypy notes about unchecked annotations)
        found = sorted((d["range"]["start"]["line"], d["code"]) for d in diags if d.get("source") == checker and d.get("severity") == 1)
        assert found == [(9, "reportAssignmentType" if checker == "pyright" else "assignment")], diags
    finally:
        client.close()


def check_types(project, checker, name, text):
    """Get the diagnostics that the given type checker gives for a new document, as (line, message) pairs."""
    client = LspClient(str(project), init_options={"pyright": checker == "pyright", "mypy": checker == "mypy"})
    try:
        uri = client.open(str(project / name), text)
        diags = client.wait_notification(
            "textDocument/publishDiagnostics",
            lambda p: p["uri"] == uri and any(d.get("source") == checker for d in p["diagnostics"]),
            timeout=330,
        )["diagnostics"]
        return [(d["range"]["start"]["line"], d["message"]) for d in diags if d.get("source") == checker]
    finally:
        client.close()


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_type_checking_tuple_types(tmp_path, checker):
    # errors about annotations that are tuples suggest how to write the type of a tuple in Coconut, in syntax that the
    #  installed Coconut can parse (versions that don't have (;) for the type of an empty tuple need Tuple[()])
    pytest.importorskip(checker)
    found = check_types(tmp_path, checker, "tuples.coco", "x: (int, str) = (1, '')\ny: () = ()\n")
    x_messages, y_messages = ["\n".join(message for line, message in found if line == ln) for ln in (0, 1)]
    empty_tuple_type = "(;)" if coconut_compiles("x: (;) = ()\n") else "Tuple[()]"
    assert "Use (T1; ...; Tn) " in x_messages and "Use " in y_messages and empty_tuple_type in y_messages, found
    assert ("(;)" in x_messages + y_messages) == (empty_tuple_type == "(;)"), found


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_type_checking_never_matches(tmp_path, checker):
    # data patterns that leave out fields without defaults are reported as never matching, even for data types from other
    #  files, which Coconut's compiler can't tell (with versions of Coconut whose stubs let type checkers tell)
    pytest.importorskip(checker)
    if not hasattr(pytest.importorskip("coconut.typecheck_messages"), "never_matches_regexes"):
        pytest.skip("needs a version of Coconut whose stubs can tell which data patterns never match")
    (tmp_path / "defs.coco").write_text("data Rect(w: int, h: int)\n")
    text = "from defs import Rect\ndef area(rect: Rect) -> int:\n    match rect:\n        case Rect(w):\n            return w\n        case Rect(w, h):\n            return w * h\n    return 0\n"
    found = check_types(tmp_path, checker, "area.coco", text)
    assert [line for line, _ in found] == [3] and found[0][1].startswith("data pattern 'Rect(...)' never matches"), found


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_type_checking_string_patterns(tmp_path, checker):
    # sequence patterns for what can only be a string are reported (with versions of Coconut whose stubs let type checkers tell)
    pytest.importorskip(checker)
    if not hasattr(pytest.importorskip("coconut.typecheck_messages"), "text_check_regexes"):
        pytest.skip("needs a version of Coconut whose stubs can tell which sequence patterns are for strings")
    text = "def size(s: str, xs: list[str]) -> int:\n    match s:\n        case [c] + rest:\n            return len(rest)\n    match xs:\n        case [x] + rest:\n            return len(rest)\n    return 0\n"
    found = check_types(tmp_path, checker, "size.coco", text)
    assert [line for line, _ in found] == [2] and found[0][1].startswith("sequence pattern for something of type str, but"), found


def test_mypy_unchecked_annotations(tmp_path):
    # mypy's notes that it isn't checking the annotations in a function without any in its signature are only shown for
    #  those that are in the Coconut code, not for what compiled matches annotate
    pytest.importorskip("mypy")
    text = "from collections import UserDict, OrderedDict\ndef f(x):\n    match x:\n        case UserDict():\n            return 1\n        case OrderedDict():\n            return 2\n    y: int = x\n    return y\n"
    found = check_types(tmp_path, "mypy", "unchecked.coco", text)
    assert [line for line, _ in found] == [7] and "untyped functions are not checked" in found[0][1], found


def test_mypy_ignore_comment_notes(tmp_path):
    # mypy's notes that a type: ignore comment doesn't cover the error on its line are only shown for the comments in the
    #  Coconut code, not for those that Coconut puts on the methods that it compiles
    pytest.importorskip("mypy")
    text = "data Wrong(x: int):\n    def __add__(self, other: Undefined) -> int = 1\ny: int = undefined  # type: ignore[misc]\n"
    found = check_types(tmp_path, "mypy", "ignored.coco", text)
    assert {line for line, message in found if "Undefined" in message or "undefined" in message} == {1, 2}, found
    assert [line for line, message in found if "not covered by" in message] == [2], found


def test_utf16_positions(client, project):
    # columns are UTF-16 code units in LSP; the emoji takes two of them
    text = 'foo = 1\nprint("\U0001F600", foo)\n'
    uri = client.open(os.path.join(project, "emoji.coco"), text)
    client.diagnostics(uri)
    refs = client.request("textDocument/references", {
        "textDocument": td(uri), "position": {"line": 1, "character": 12}, "context": {"includeDeclaration": True},
    })
    starts = sorted((r["range"]["start"]["line"], r["range"]["start"]["character"], r["range"]["end"]["character"]) for r in refs)
    assert starts == [(0, 0, 3), (1, 12, 15)]
    edit = client.request("textDocument/rename", {"textDocument": td(uri), "position": {"line": 1, "character": 13}, "newName": "bar"})
    assert sorted(e["range"]["start"]["character"] for e in edit["changes"][uri]) == [0, 12]


@pytest.mark.skipif(not has_formatter, reason="needs a version of Coconut with a formatter")
def test_formatting(client, project):
    options = {"tabSize": 4, "insertSpaces": True}
    uri = client.open(os.path.join(project, "unformatted.coco"), UNFORMATTED)
    edits = client.request("textDocument/formatting", {"textDocument": td(uri), "options": options}, timeout=120)
    assert apply_edits(UNFORMATTED, edits) == FORMATTED
    # only the lines that change are replaced (not "class A:" on line 1)
    assert all(edit["range"]["start"]["character"] == edit["range"]["end"]["character"] == 0 for edit in edits)
    assert not any(edit["range"]["start"]["line"] <= 1 < edit["range"]["end"]["line"] for edit in edits)
    # formatted code doesn't change
    uri = client.open(os.path.join(project, "formatted.coco"), FORMATTED)
    assert client.request("textDocument/formatting", {"textDocument": td(uri), "options": options}, timeout=120) == []
    # code that doesn't compile can't be formatted
    uri = client.open(os.path.join(project, "unformattable.coco"), "x = (\n")
    with pytest.raises(LspError) as err:
        client.request("textDocument/formatting", {"textDocument": td(uri), "options": options}, timeout=120)
    assert "can't format" in str(err.value)


@pytest.mark.skipif(not formatter_has_line_length(), reason="needs a version of Coconut whose formatter has a configurable line length")
def test_formatting_line_length(client, project):
    options = {"tabSize": 4, "insertSpaces": True}
    # lines shorter than the default line length (90, or 120 in Coconut v3.4.0) are left alone
    uri = client.open(os.path.join(project, "long_line.coco"), LONG_LINE)
    assert client.request("textDocument/formatting", {"textDocument": td(uri), "options": options}, timeout=120) == []
    # but not ones as long as the line-length in the project's [tool.coconut] configuration
    sub_project = os.path.join(project, "short_lines")
    os.mkdir(sub_project)
    with open(os.path.join(sub_project, "pyproject.toml"), "w") as config_file:
        config_file.write("[tool.coconut]\nline-length = 88\n")
    uri = client.open(os.path.join(sub_project, "long_line.coco"), LONG_LINE)
    edits = client.request("textDocument/formatting", {"textDocument": td(uri), "options": options}, timeout=120)
    assert [edit["newText"] for edit in edits] == [LONG_LINE_SPLIT]


RANGE_UNFORMATTED = "x=1\ndef f( x ):\n  y=x+1\n\n\n  return y\nz = [1,2]  \n"


@pytest.mark.skipif(not formatter_has_line_ranges(), reason="needs a version of Coconut whose formatter can format a selection")
def test_range_formatting(client, project):
    assert client.init_result["capabilities"]["documentRangeFormattingProvider"] == {"rangesSupport": True}
    options = {"tabSize": 4, "insertSpaces": True}
    uri = client.open(os.path.join(project, "range.coco"), RANGE_UNFORMATTED)

    def range_format(*ranges):
        if len(ranges) == 1:
            params = {"textDocument": td(uri), "range": ranges[0], "options": options}
            edits = client.request("textDocument/rangeFormatting", params, timeout=120)
        else:
            params = {"textDocument": td(uri), "ranges": list(ranges), "options": options}
            edits = client.request("textDocument/rangesFormatting", params, timeout=120)
        return apply_edits(RANGE_UNFORMATTED, edits)

    # only the statements in the range are formatted, keeping their block's indentation, and the rest (even its
    #  blank lines and trailing whitespace) is left exactly as it is
    assert range_format(rng(2, 3, 2, 5)) == "x=1\ndef f( x ):\n  y = x + 1\n\n\n  return y\nz = [1,2]  \n"
    # (selecting whole lines ends the range at the start of the next line, which isn't formatted)
    assert range_format(rng(0, 0, 2, 0)) == "x = 1\n\n\ndef f(x):\n  y=x+1\n\n\n  return y\nz = [1,2]  \n"
    assert range_format(rng(2, 0, 3, 0), rng(6, 0, 6, 3)) == "x=1\ndef f( x ):\n  y = x + 1\n\n\n  return y\n\n\nz = [1, 2]\n"
    # a range with no statements in it changes nothing
    params = {"textDocument": td(uri), "range": rng(3, 0, 4, 0), "options": options}
    assert client.request("textDocument/rangeFormatting", params, timeout=120) == []


def test_rename_refused_when_file_has_errors(client, project):
    text = "foo = 1\nprint(foo +)\nprint(foo)\n"
    uri = client.open(os.path.join(project, "broken_rename.coco"), text)
    client.diagnostics(uri)
    with pytest.raises(LspError):
        client.request("textDocument/rename", {"textDocument": td(uri), "position": {"line": 0, "character": 0}, "newName": "bar"})


def test_no_diagnostics_after_close(client, project):
    uri = client.open(os.path.join(project, "closed.coco"), "x = (\n")
    client.notify("textDocument/didClose", {"textDocument": {"uri": uri}})
    # (the error may get published first if the server only gets to the didClose after it, as on a busy machine)
    client.wait_notification("textDocument/publishDiagnostics", lambda p: p["uri"] == uri and p["diagnostics"] == [])
    # nothing may be published for the closed document afterwards
    import time
    time.sleep(2)
    while not client.notifications.empty():
        msg = client.notifications.get()
        assert not (msg["method"] == "textDocument/publishDiagnostics" and msg["params"]["uri"] == uri), msg


def test_workspace_modules_never_run(tmp_path):
    """The compile worker runs in the server's working directory (in VS Code, the workspace), and the type
    checkers in the mirror of the workspace, so none of them can import from there instead of importing
    Coconut, Pyright, or mypy."""
    ran_file = tmp_path / "ran"
    workspace = tmp_path / "workspace"
    (workspace / "coconut").mkdir(parents=True)
    record_run = "open({ran_file!r}, 'a').write(__name__ + ' ')\n".format(ran_file=str(ran_file))
    (workspace / "coconut" / "__init__.py").write_text(record_run)
    (workspace / "pyright.py").write_text(record_run)
    (workspace / "mypy.py").write_text(record_run)
    (workspace / "helper.py").write_text("y = 1\n")
    text = "import helper\nx: str = helper.y\n"
    (workspace / "main.coco").write_text(text)
    checkers = [checker for checker in ("pyright", "mypy") if importlib.util.find_spec(checker) is not None]
    client = LspClient(str(workspace), init_options={checker: True for checker in checkers}, cwd=str(workspace))
    try:
        uri = client.open(str(workspace / "main.coco"), text)
        sources = set()

        def checked(params):
            if params["uri"] == uri:
                sources.update(d.get("source") for d in params["diagnostics"])
            return params["uri"] == uri and sources.issuperset(checkers)
        client.wait_notification("textDocument/publishDiagnostics", checked, timeout=330)
    finally:
        client.close()
    assert not ran_file.exists(), ran_file.read_text()


def coconut_problem(tmp_path, **venv_options):
    """The coconut/status, and the message shown when a document is opened, from a server run in a virtual
    environment made by make_coconut_venv."""
    python, env = make_coconut_venv(tmp_path / "venv", **venv_options)
    client = LspClient(str(tmp_path), python=python, env=env)
    try:
        status = client.wait_notification("coconut/status")
        client.open(str(tmp_path / "main.coco"), "x = 1\n")
        message = client.wait_notification("window/showMessage")["message"]
    finally:
        client.close()
    assert status["python_executable"] == python
    return python, status, message


def test_client_that_shows_status(tmp_path):
    # editors that say themselves what's wrong with the Coconut installation, going by coconut/status, don't get a message about it too
    python, env = make_coconut_venv(tmp_path / "venv")
    client = LspClient(str(tmp_path), python=python, env=env, init_options={"showsStatus": True})
    try:
        client.open(str(tmp_path / "main.coco"), "x = 1\n")
        methods = []
        while methods.count("coconut/status") < 2:  # (once at the start, and once after what the message would be about)
            methods.append(client.notifications.get(timeout=120)["method"])
        assert "window/showMessage" not in methods, methods
    finally:
        client.close()


def test_coconut_not_installed(tmp_path):
    python, status, message = coconut_problem(tmp_path)
    assert status["coconut_version"] is None and status["coconut_installed"] is False, status
    assert status["coconut_distribution"] is None and status["coconut_editable"] is None
    assert message == "Coconut isn't installed for {exe}; install it with: {exe} -m pip install --upgrade coconut".format(exe=python)


def test_coconut_develop_fails_to_load(tmp_path):
    """coconut-develop that's installed but fails to load (e.g. with too old a cPyparsing) isn't reported as not
    installed, and the fix isn't installing coconut, which would replace it with the latest release."""
    python, status, message = coconut_problem(tmp_path, coconut_init=BROKEN_COCONUT, distribution="coconut-develop")
    assert status["coconut_version"] is None and status["coconut_installed"] is True, status
    assert status["coconut_error"] == "ImportError: " + BROKEN_COCONUT_ERROR
    assert status["coconut_distribution"] == "coconut-develop" and status["coconut_editable"] is None
    assert message == (
        "Coconut is installed for {exe} (coconut-develop) but failed to load (ImportError: {err}); "
        "to upgrade it: {exe} -m pip install --upgrade coconut-develop"
    ).format(exe=python, err=BROKEN_COCONUT_ERROR)


def test_coconut_editable_install_fails_to_load(tmp_path):
    """An editable install that fails to load is reinstalled from its source directory, not replaced from PyPI."""
    from coconut_ls.uris import path_to_uri
    checkout = tmp_path / "checkout"
    (checkout / "coconut").mkdir(parents=True)
    (checkout / "coconut" / "__init__.py").write_text(BROKEN_COCONUT)
    python, status, message = coconut_problem(
        tmp_path,
        distribution="coconut-develop",
        direct_url={"url": path_to_uri(str(checkout)), "dir_info": {"editable": True}},
        pth=checkout,
    )
    assert status["coconut_installed"] is True and status["coconut_distribution"] == "coconut-develop", status
    assert os.path.samefile(status["coconut_editable"], str(checkout))
    assert message == (
        "Coconut is installed for {exe} (an editable install of coconut-develop from {src}) but failed to load (ImportError: {err}); "
        "to reinstall it: {exe} -m pip install -e {src}"
    ).format(exe=python, src=status["coconut_editable"], err=BROKEN_COCONUT_ERROR)


def test_coconut_not_installed_with_pip_fails_to_load(tmp_path):
    python, status, message = coconut_problem(tmp_path, coconut_init=BROKEN_COCONUT)
    assert status["coconut_installed"] is True and status["coconut_distribution"] is None, status
    assert message.startswith("Coconut is installed for {exe} (from ".format(exe=python)), message
    assert message.endswith(" but failed to load (ImportError: {err})".format(err=BROKEN_COCONUT_ERROR)), message


def text_edits(edits):
    """(start line, start column, end line, end column, new text)s as LSP edits."""
    return [{"range": rng(*edit[:4]), "newText": edit[4]} for edit in edits]


SHAPES = """from dataclasses import dataclass
from enum import Enum

union Shape:
    data Circle(radius: float)
    data Rect(width: float, height: float)
    data Poly(*points)

match data Pair([a, b], int(c))

union Tree[T]:
    data Leaf(value: T)
    data Node(left: Tree[T], right: Tree[T])
    data Empty()

class Color(Enum):
    RED = 1
    GREEN = 2

type Token = Leaf[int] | Pair | None
"""

# (code after SHAPES, what each action is called, and what the cases that they add are, each going at the ¦ in the code)
MISSING_CASES = (
    # match statements, whose new cases are like the others
    ("""def area(shape: Shape) -> float:
    match shape:
        case Circle(r):
            return 3 * r
        case Rect(0, _):
            return 0
¦    return 1
""", "Add the missing cases Rect(width, height) and Poly(*points)", """        case Rect(width, height):
            raise NotImplementedError
        case Poly(*points):
            raise NotImplementedError
"""),
    ("""def name(tree):
    match tree:
        case Leaf(_): return "leaf"

        case Node(_, _): return "node"
            # (with a comment)
¦

x = 1
""", "Add the missing case Empty()", """
        case Empty(): raise NotImplementedError
"""),
    # match expressions
    ("""def name(tree: Tree[int]) = match tree:
    case Leaf(0) = "zero"
    case Node(Leaf(_), right) = "node"
    case Empty() = "empty"
¦""", "Add the missing cases Leaf(value), Node(Node(left, right), right2) and Node(Empty(), right)", """    case Leaf(value) = (raise)(NotImplementedError())
    case Node(Node(left, right), right2) = (raise)(NotImplementedError())
    case Node(Empty(), right) = (raise)(NotImplementedError())
"""),
    # case defs (which need a \\ to use the names of built-ins)
    ("""case def push:
    type(\\open: Tree[int], id: int) -> int
    case(Leaf(\\input), _) = \\input
¦""", "Add the missing case(Node(left, right), \\id) and case(Empty(), \\id)", """    case(Node(left, right), \\id) = (raise)(NotImplementedError())
    case(Empty(), \\id) = (raise)(NotImplementedError())
"""),
    ("""case def scale:
    type(shape: Shape, by: float) -> Shape
    case(Circle(r), by) = Circle(r * by)
    case(Rect(w, h), by) =
        Rect(w * by, h * by)
¦
x = 1
""", "Add the missing case(Poly(*points), by)", """    case(Poly(*points), by) =
        (raise)(NotImplementedError())
"""),
    ("""class Painter:
    async case def name:
        type(self, shape: Shape) -> str
        case(self, Circle(_)) = "circle"
        case(self, Rect(_, _)) = "rect"
¦
    async def color(self, color: Color) -> str = match color:
        case Color.RED = "red"
        case Color.GREEN =
            "green"
""", "Add the missing case(self, Poly(*points))", """        case(self, Poly(*points)) = (raise)(NotImplementedError())
"""),
    ("""class Painter:
    async def color(self, color: Color) -> str = match color:
        case Color.RED =
            red = "red"
            red
¦""", "Add the missing case Color.GREEN", """        case Color.GREEN =
            (raise)(NotImplementedError())
"""),
    ("""class Painter:
    case def paint:
        type(self, color: Color, shape: Shape?) -> None

        case(self, Color.RED, Circle(r)):
            print(r)

        case(self, Color.GREEN, _):
            pass
¦""", "Add the missing case(self, Color.RED, Rect(width, height)), case(self, Color.RED, Poly(*points)) and case(self, Color.RED, None)", """
        case(self, Color.RED, Rect(width, height)):
            raise NotImplementedError

        case(self, Color.RED, Poly(*points)):
            raise NotImplementedError

        case(self, Color.RED, None):
            raise NotImplementedError
"""),
    # (without a type, only what the cases have in common says what it is)
    ("""case def is_red:
    case(Color.RED) = True
¦""", "Add the missing case(Color.GREEN)", """    case(Color.GREEN) = (raise)(NotImplementedError())
"""),
    # type aliases, and data types with patterns
    ("""def describe(token: Token):
    match token:
        case Leaf(n): print(n)
¦""", "Add the missing cases Pair(a, b, c) and None", """        case Pair(a, b, c): raise NotImplementedError
        case None: raise NotImplementedError
"""),
    # several things at once, and a last case that's only there for type checkers
    ("""from typing import Literal, assert_never

def both(left: Literal["a", "b"], right: bool):
    match left, right:
        case 'a', True:
            print(1)
        case 'b', _:
            print(2)
¦        case unreachable:
            assert_never(unreachable)
""", "Add the missing case 'a', False", """        case 'a', False:
            raise NotImplementedError
"""),
    # names that something else uses aren't bound
    ("""def area(shape: Shape, width: int):
    match shape:
        case Circle(_) | Poly(*_):
            pass
¦    print(width)
""", "Add the missing case Rect(width2, height)", """        case Rect(width2, height):
            raise NotImplementedError
"""),
    # not patterns
    ("""def area(shape: Shape):
    match shape:
        case not (Circle(_) | Poly(*_)) as other:
            return other
        case Circle(_):
            return shape
¦""", "Add the missing case Poly(*points)", """        case Poly(*points):
            raise NotImplementedError
"""),
    ("""def area(shape: Shape?):
    match shape:
        case not None as shape:
            return shape
¦""", "Add the missing case None", """        case None:
            raise NotImplementedError
"""),
    ("""def area(shape: Shape?):
    match shape:
        case not Circle(0):
            return shape
        case Circle(_):
            return 0
""", None, None),
    # nothing is missing, or it can't be known
    ("""def area(shape: Shape):
    match shape:
        case Circle(_) | Poly(*_):
            pass
        case Rect(_, _):
            pass
""", None, None),
    ("""def area(shape: Shape):
    match shape:
        case Circle(_):
            pass
        case other if other:
            pass
        case _:
            pass
""", None, None),
    ("""def area(shape):
    match shape:
        case Circle(_):
            pass
    else:
        pass
""", None, None),
    ("""def area(shape: Shape):
    if shape `isinstance` Circle:
        return 1
    match shape:
        case Rect(_, _):
            return 2
        case Poly(_, *_) | Poly():
            return 3
""", None, None),
    ("""def first(xs):
    match xs:
        case [x, *_]:
            return x
""", None, None),
    ("""def first(value: Shape | list[int], unknown: Missing):
    match value:
        case Circle(_) | Poly(*_) | Rect(_, _) | list():
            return value
    match unknown:
        case 1:
            return value
""", None, None),
)


@pytest.mark.parametrize("code,title,added", MISSING_CASES)
def test_missing_cases(tmp_path, code, title, added):
    path = str(tmp_path / "shapes.coco")
    text = SHAPES + "\n" + code.replace("¦", "")
    found = Analyzer(path, text, workspace_roots=[str(tmp_path)]).missing_cases()
    if title is None:
        assert found == []
        return
    (found_title, _, edits), = found
    assert found_title == title
    fixed = apply_edits(text, text_edits(edits))
    assert fixed == SHAPES + "\n" + code.replace("¦", added)
    # the result compiles (if the installed Coconut has the syntax that it's added to), and nothing's missing from it
    assert coconut_compiles(fixed) or not coconut_compiles(text)
    assert Analyzer(path, fixed, workspace_roots=[str(tmp_path)]).missing_cases() == []


def test_missing_case_actions(client, project):
    write_files(Path(project), {
        "geometry/__init__.coco": "", "geometry/shapes.coco": SHAPES, "geometry/colors.coco": "from geometry.shapes import Color as Colour\n",
    })
    text = """from geometry.shapes import Circle, Shape
from geometry.colors import Colour
import geometry.shapes as shapes

def area(😀: Shape) -> float:
    match 😀:
        case Circle(r):
            return 3 * r

case def is_red:
    type(color: Colour) -> bool
    case(Colour.RED) = True

def size(tree: shapes.Tree) = match tree:
    case shapes.Leaf(_) = 1
    case shapes.Node(l, r) = size(l) + size(r)""".replace("😀", "shape")
    uri = client.open(os.path.join(project, "imported_shapes.coco"), text)

    def actions(line, diagnostics=(), **context):
        found = client.request("textDocument/codeAction", {
            "textDocument": td(uri), "range": rng(line, 4, line, 4), "context": dict(context, diagnostics=list(diagnostics)),
        })
        return [action for action in found if action["title"].startswith("Add the missing")]

    assert "refactor.rewrite" in client.init_result["capabilities"]["codeActionProvider"]["codeActionKinds"]
    # (from the first line of the block or of one of its cases, but not from what's in them, and importing what isn't yet)
    for line in (5, 6):
        action, = actions(line)
        assert action["title"] == "Add the missing cases Rect(width, height) and Poly(*points)" and action["kind"] == "refactor.rewrite"
        assert apply_edits(text, action["edit"]["changes"][uri]) == text.replace("import Circle, Shape", "import Circle, Poly, Rect, Shape").replace("return 3 * r\n", """return 3 * r
        case Rect(width, height):
            raise NotImplementedError
        case Poly(*points):
            raise NotImplementedError
""")
    assert actions(4) == actions(7) == []
    action, = actions(10)
    assert apply_edits(text, action["edit"]["changes"][uri]) == text.replace("= True\n", "= True\n    case(Colour.GREEN) = (raise)(NotImplementedError())\n")
    # (at the end of a file, without a newline)
    action, = actions(13)
    assert apply_edits(text, action["edit"]["changes"][uri]) == text + "\n    case shapes.Empty() = (raise)(NotImplementedError())"
    # it's a quick fix if a type checker says that they're missing
    diagnostic = {"range": rng(5, 4, 5, 9), "severity": 1, "source": "pyright", "message": "not every union variant is handled (unhandled: Poly | Rect)"}
    action, = actions(5, [diagnostic])
    assert action["kind"] == "quickfix" and action["diagnostics"] == [diagnostic]
    assert actions(5, only=["source.organizeImports"]) == actions(5, only=["quickfix"]) == []
    assert len(actions(5, only=["refactor"])) == len(actions(5, [diagnostic], only=["quickfix"])) == 1


def test_missing_cases_command(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    write_files(tmp_path, {"shapes.coco": SHAPES, "area.coco": """from shapes import *

def area(shape: Shape) -> float:
    match shape:
        case Circle(r):
            return 3 * r
        case Poly(*_):
            return 0
"""})
    code = "        case Rect(width, height):\n            raise NotImplementedError\n"
    expected = "area.coco:4:5: missing case Rect(width, height) (to add before line 9)\n" + code
    from coconut_ls.cli import main
    from coconut_ls.mcp import McpServer
    # (including what has to be imported for them)
    imports = "from shapes import (\n    Shape,\n    Circle,\n    Poly,\n)\n"
    write_files(tmp_path, {"uses.coco": imports + "def area(shape: Shape) -> int = match shape:\n    case Circle(_) = 1\n    case Poly(*_) = 0\n"})
    assert main(["missing-cases", "uses.coco"]) == 0
    case = "    case Rect(width, height) = (raise)(NotImplementedError())\n"
    out = capsys.readouterr().out
    assert out == "uses.coco:6:1: missing case Rect(width, height) (to add before line 9)\n" + case + "(where Rect has to be added to the import on line 4)\n", out
    os.remove(str(tmp_path / "uses.coco"))
    assert main(["missing-cases", "."]) == 0
    assert capsys.readouterr().out == os.path.join(".", expected)
    assert main(["missing-cases", "area.coco", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [
        {"file": "area.coco", "line": 4, "column": 5, "message": "missing case Rect(width, height)", "edits": [{"line": 9, "column": 1, "text": code}]},
    ]
    server = McpServer()
    assert server.call_tool("coconut_missing_cases", {"path": str(tmp_path)}) == {"content": [{"type": "text", "text": expected}], "isError": False}
    assert "shapes.coco: " not in server.call_tool("coconut_missing_cases", {"path": str(tmp_path / "shapes.coco")})["content"][0]["text"]


# (the selection is between « and », or the cursor is at |; each function that's called logs its call, which has to stay the same)
REFACTORINGS = [
    # rewriting nested calls as a pipeline, and back
    ("def main(xs) = f(|map((.*2), xs))", "Rewrite as a pipeline", "def main(xs) = xs |> map$(.*2) |> f"),
    ("def main(xs) = g(f(xs, 1), k=2).real + «f(g(1))»", "Rewrite as a pipeline", "def main(xs) = g(f(xs, 1), k=2).real + (1 |> g |> f)"),
    # (evaluation order stays the same: what's given to a partial is evaluated after what's piped into it, unless there's a ? in it)
    ("def main(xs) = f(|xs[0], g(xs[1]), *xs)", "Rewrite as a pipeline", None),
    ("def main(xs) = f(|g(xs[1]), 1, 2)", "Rewrite as a pipeline", "def main(xs) = xs[1] |> g |> f$(?, 1, 2)"),
    ("def main(xs) = f(|g(xs[1]), xs[0])", "Rewrite as a pipeline", None),
    ("def main(xs) = xs |> |f$(1, k=3) |> g", "Rewrite as nested calls", "def main(xs) = g(f(1, xs, k=3))"),
    ("def main(xs) = 1 + (xs |*> |f$(g(1)) |> .real)", "Rewrite as nested calls", "def main(xs) = 1 + f(g(1), *xs).real"),
    ("def main(xs) = xs[0] if xs else 1 |> |f", "Rewrite as nested calls", "def main(xs) = xs[0] if xs else f(1)"),
    ("def main(xs) = f(1) |> |f$(?, g(2))", "Rewrite as nested calls", None),
    ("def main(xs) = xs |> |(x => f(x))", "Rewrite as nested calls", None),
    # (this section would need its own parentheses)
    ("def main(xs) = xs |> |filter$(. matches 1) |> list", "Rewrite as nested calls", None),
    # (comments are kept, or nothing's offered)
    ("def main(xs) = f(  # this\n    |g(1))", "Rewrite as a pipeline", None),
    # extracting a variable
    ("def main(xs):\n    if xs:\n        return f(1, «xs[0] + 2 *\n            xs[1]»)  # why", "Extract variable", """\
def main(xs):
    if xs:
        value = (xs[0] + 2 *
            xs[1])
        return f(1, value)  # why"""),
    ("def main(xs) = f(«g(xs)», 2)", "Extract variable", "def main(xs) =\n    value = g(xs)\n    f(value, 2)"),
    ("def main(xs) = f((«x => g(x)»)(1))", "Extract variable", "def main(xs) =\n    value = x => g(x)\n    f((value)(1))"),
    ("def main(xs):\n    value = 1\n    return f(value + «xs[0]»)", "Extract variable", "def main(xs):\n    value = 1\n    value2 = xs[0]\n    return f(value + value2)"),
    # (but not if it'd be evaluated earlier than something that matters, more or less often, or somewhere else)
    ("def main(xs) = f(g(1), «g(2)»)", "Extract variable", None),
    ("def main(xs) = f((y := 1), «(y, 2)»)", "Extract variable", None),
    ("def main(xs) = xs |> f |> (. + «xs[0]»)", "Extract variable", None),
    ("def main(xs) = f(1 if xs else «g(2)»)", "Extract variable", None),
    ("def main(xs):\n    async def g(x) = await «f(x)»\n    return 1", "Extract variable", None),
    ("def main(xs):\n    match xs:\n        case «list(y)»:\n            match y:\n                case [z]: return f(z)", "Extract variable", None),
    ("def main(xs) = xs and «g(2)»", "Extract variable", None),
    ("def main(xs):\n    while f(«g(xs)») > 100: pass", "Extract variable", None),
    ("def main(xs) = [«g(x)» for x in xs]", "Extract variable", None),
    ("def main(xs) = (x => «g(x)»)(1)", "Extract variable", None),
    ("def main(xs) = 1 + «2 + f»(3)", "Extract variable", None),
    # (or if it's what a comment says to ignore something about)
    ("def main(xs):\n    return f(«xs[0]»)  # type: ignore[index]", "Extract variable", None),
    # extracting a function from an expression
    ("# main\ndef main(xs):\n    n = f(1)\n    return g(«xs[0] * n - len(xs)»)", "Extract function", """\
def new_function(xs, n) = xs[0] * n - len(xs)


# main
def main(xs):
    n = f(1)
    return g(new_function(xs, n))"""),
    ("def main(xs) = [«f(x, xs[0])» for x in xs]", "Extract function", "def new_function(x, xs) = f(x, xs[0])\n\n\ndef main(xs) = [new_function(x, xs) for x in xs]"),
    ("def main(xs) = f(sum(x + i for i, x in «enumerate(xs)»), 2)", "Extract function", "def new_function(xs) = enumerate(xs)\n\n\ndef main(xs) = f(sum(x + i for i, x in new_function(xs)), 2)"),
    ("def main(xs) = f(sum(x + i for i, «x in enumerate(xs)»), 2)", "Extract function", None),
    ("def main(xs):\n    y = f(z) where:\n        «z = g(xs)»\n    return y", "Extract function", None),
    ("def main(xs):\n    data P(x)\n    p = P(xs)\n    assert xs is xs and «p `.x = 2` == P(2)»", "Extract function", """\
def new_function(p, P) = p `.x = 2` == P(2)


def main(xs):
    data P(x)
    p = P(xs)
    assert xs is xs and new_function(p, P)"""),
    ('def main(xs) = xs |> map$(str) |> filter$(. not matches "1" | «"2" + _») |> list', "Extract function", None),
    ("operator >>-\ndef x >>- h = h(x)\ndef main(xs) = list«»(xs >>- y => map(f, y))", "Rewrite as a pipeline", None),
    ("operator >>-\ndef x >>- h = h(x)\ndef main(xs) = «list(sorted(xs >>- y => map(f, y)))»", "Rewrite as a pipeline", "operator >>-\ndef x >>- h = h(x)\ndef main(xs) = (xs >>- y => map(f, y)) |> sorted |> list"),
    ("def main(xs):\n    |h = def x => x\n    return len([h, 3])", "Inline variable", "def main(xs):\n    return len([(def x => x), 3])"),
    ("recursive def main(xs) = len(xs |> filter$((|. > 1)) |> list) if len(xs) < 9 else main([])", "Rewrite as a lambda", None),
    ('__all__ = «["main"]»\ndef main(xs) = 1', "Extract function", None),
    # (or from statements)
    ("def main(xs):\n    total = 0\n    «for x in xs:\n        total += f(x)\n        # the last one\n        last = g(x)\n    total *= 2»\n    return total", "Extract function", """\
def new_function(xs, total):
    for x in xs:
        total += f(x)
        # the last one
        last = g(x)
    total *= 2
    return total


def main(xs):
    total = 0
    total = new_function(xs, total)
    return total"""),
    ("def main(xs):\n    if xs:\n        «y = f(xs[0])\n        return g(y)»\n    return 1", "Extract function", """\
def new_function(xs):
    y = f(xs[0])
    return g(y)


def main(xs):
    if xs:
        return new_function(xs)
    return 1"""),
    # (but not if they might not return, might not assign to what's used later, or assign to what isn't their own)
    ("def main(xs):\n    «if xs:\n        return f(1)\n    y = 1»\n    return y", "Extract function", None),
    ("def main(xs):\n    y = 1\n    for x in xs:\n        «if x: break\n        y = 2»\n    return y", "Extract function", None),
    ("def main(xs):\n    «if xs[0]:\n        y = f(1)»\n    return f(1) if xs[1] else y", "Extract function", None),
    ("def main(xs):\n    y = 1\n    def inner():\n        nonlocal y\n        «y = f(y)»\n        return y\n    return inner()", "Extract function", None),
    ("def main(xs) = list(ys(xs))\ndef ys(xs):\n    «yield f(1)»", "Extract function", None),
    ("def main(xs):\n    if not xs:\n        return f(1)\n    «return main(xs[1:])»", "Extract function", None),
    # inlining a variable
    ("def main(xs):\n    |y = xs[0] + 1  \n    return f(y * 2)", "Inline variable", "def main(xs):\n    return f((xs[0] + 1) * 2)"),
    ("def main(xs):\n    y = 2\n    for x in xs:\n        f(x, |y)\n    return g(y)", "Inline variable", "def main(xs):\n    for x in xs:\n        f(x, 2)\n    return g(2)"),
    ("def main(xs):\n    |y = g(1)\n    return f(f(2), y)", "Inline variable", None),
    ("def main(xs):\n    |y = g(1)\n    return y + y", "Inline variable", None),
    ("def main(xs):\n    |y = xs[0]\n    xs[0] = 5\n    return y", "Inline variable", None),
    ("def main(xs):\n    |y = 1\n    y += 1\n    return y", "Inline variable", None),
    ("def main(xs):\n    |y = g(1)\n    return [y for _ in xs]", "Inline variable", None),
    # lambdas, and operator sections and partials
    ("def main(xs) = xs |> map$(|. + 1) |> list", "Rewrite as nested calls", "def main(xs) = list(map((. + 1), xs))"),
    ("def main(xs) = xs |> map$(|. + 1) |> list", "Rewrite as a lambda", "def main(xs) = xs |> map$(x => x + 1) |> list"),
    ("def main(xs) = xs |> reduce$|(+)", "Rewrite as nested calls", "def main(xs) = reduce((+), xs)"),
    ("operator !!\n(!!) = f\ndef main(xs) = xs |> map$|(!!) |> list", "Rewrite as nested calls", "operator !!\n(!!) = f\ndef main(xs) = list(map((!!), xs))"),
    ("def main(xs) = xs |> map$(«. + 1») |> list", "Extract variable", None),
    ("def main(xs) = xs |> map$(|x => x + 1) |> f", "Rewrite as an operator section or partial", "def main(xs) = xs |> map$(. + 1) |> f"),
    ("def main(xs) = xs |> map$(x => |f(1, x)) |> list", "Rewrite as an operator section or partial", "def main(xs) = xs |> map$(f$(1)) |> list"),
    ("def main(xs) = sorted(xs, key=x => |x.real)", "Rewrite as an operator section or partial", "def main(xs) = sorted(xs, key=.real)"),
    ("def main(xs) = xs |> map$(|x => x + f(1)) |> list", "Rewrite as an operator section or partial", None),
    ("def main(xs) = xs |> map$(|x => x + x) |> list", "Rewrite as an operator section or partial", None),
    ("def h(x):\n    global N\n    N = x\n    return x\ndef main(xs) = h(2) |> (|x => N * x)", "Rewrite as an operator section or partial", None),
    ("def main(xs) = xs |> filter$(|x => not x) |> list", "Rewrite as an operator section or partial", None),
    ("def main(xs) = xs |> map$((|1 - .)) |> list", "Rewrite as a lambda", "def main(xs) = xs |> map$(x => 1 - x) |> list"),
    # comprehensions
    ("def main(xs):\n    ys = []\n    |for x in xs:\n        if f(x) > 1:\n            ys.append(g(x))\n    return ys", "Rewrite as a comprehension", "def main(xs):\n    ys = [g(x) for x in xs if f(x) > 1]\n    return ys"),
    ("def main(xs):\n    ys = []\n    |for x in xs:\n        ys.append(g(x))\n    return ys, x", "Rewrite as a comprehension", None),
    ("def main(xs):\n    x = 1\n    for _ in range(2):\n        f(x)\n        ys = []\n        |for x in xs:\n            ys.append(g(x))\n    return ys", "Rewrite as a comprehension", None),
    ("def main(xs):\n    ys = []\n    |for x in xs:\n        ys.append(len(ys))\n    return ys", "Rewrite as a comprehension", None),
    # assignment functions
    ("def |main(xs):\n    return f(1), g(2)", "Rewrite as an assignment function", "def main(xs) = (f(1), g(2))"),
    ("def |main(xs):\n    if len(xs) > 9:\n        return f(1)\n    else:\n        return xs[0] or g(2)", "Rewrite as an assignment function", "def main(xs) = f(1) if len(xs) > 9 else xs[0] or g(2)"),
    ("def |main(xs):\n    # why\n    return f(1)", "Rewrite as an assignment function", None),
]


@pytest.mark.parametrize("text, title, expected", REFACTORINGS)
def test_refactorings(text, title, expected):
    marks = [m.start() for m in re.finditer(r"[«»]", text)] if "«" in text else [re.search(r"(?<!\|)\|(?![*>|])", text).start()] * 2
    before = text[:marks[0]] + text[marks[0] + 1:marks[1]] + text[marks[1] + 1:]
    reader = Reader(before)
    start, end = [(text.count("\n", 0, mark), len(text[:mark].split("\n")[-1])) for mark in marks]
    if marks[0] != marks[1] and start[0] == end[0]:
        end = (end[0], end[1] - 1)
    actions = dict(
        (found, apply_edits(before, to_text_edits(edits)))
        for found, _, edits in Refactorer(reader, lambda: FileScopes(before, reader)).actions(start, end, lambda kind: True)
    )
    assert actions.get(title) == expected, actions

    from coconut.api import get_state, parse, setup
    if not coconut_compiles(before) or "(. matches" in before and not coconut_has_matches_sections():
        return  # (this is syntax that the installed Coconut doesn't have)
    state = get_state()
    setup(target="sys", state=state)

    def run(code):
        """What a program returns, and the calls it makes."""
        calls = []

        def logged(name):
            def function(*args, **kwargs):
                args = [list(arg) if hasattr(arg, "__iter__") else arg for arg in args]
                calls.append((name, args, sorted(kwargs.items())))
                return len(calls) + sum(sum(arg) if isinstance(arg, list) else arg for arg in args)
            return function

        namespace = {"f": logged("f"), "g": logged("g")}
        exec(compile(parse(code, state=state), "<refactored>", "exec"), namespace)
        return namespace["main"]([3, 1, 2]), calls

    # none of the actions that are offered change what the code does
    expected_result = run(before)
    for after in actions.values():
        assert run(after) == expected_result, after


def test_refactoring_actions(client, project):
    kinds = client.init_result["capabilities"]["codeActionProvider"]["codeActionKinds"]
    assert set(["refactor.extract", "refactor.inline", "refactor.rewrite"]) <= set(kinds)
    text = "from math import sqrt\r\nx = '\U0001f600', sqrt(abs(1))\r\n"
    uri = client.open(os.path.join(project, "refactored.coco"), text)

    def actions(start, end, line=1, uri=uri, **context):
        return dict((action["title"], action) for action in client.request("textDocument/codeAction", {
            "textDocument": td(uri), "range": rng(line, start, line, end), "context": dict(context, diagnostics=[]),
        }))

    # (in UTF-16 columns, and with the line endings that the file has)
    found = actions(10, 22)
    assert [(action["kind"], title) for title, action in found.items()] == [
        ("refactor.extract", "Extract variable"), ("refactor.extract", "Extract function"), ("refactor.rewrite", "Rewrite as a pipeline"),
    ]
    assert found["Extract variable"]["edit"]["changes"][uri] == [
        {"range": rng(1, 0, 1, 0), "newText": "value = sqrt(abs(1))\r\n"}, {"range": rng(1, 10, 1, 22), "newText": "value"},
    ]
    assert found["Rewrite as a pipeline"]["edit"]["changes"][uri] == [{"range": rng(1, 10, 1, 22), "newText": "1 |> abs |> sqrt"}]
    # only what's asked for is found
    assert list(actions(10, 22, only=["refactor"])) == list(found)
    assert list(actions(10, 22, only=["refactor.extract"])) == ["Extract variable", "Extract function"]
    assert list(actions(10, 22, only=["refactor.extract.function"])) == []
    assert list(actions(10, 22, only=["quickfix"])) == list(actions(10, 22, only=["source.fixAll"])) == list(actions(10, 22, only=["refactor.inline"])) == []
    # extracting is only for what's selected
    assert list(actions(16, 16)) == ["Rewrite as a pipeline"]
    # nothing is offered for code that doesn't compile
    broken_uri = client.open(os.path.join(project, "refactored_broken.coco"), "x = abs(abs(1))\ny = 5 5\n")
    client.request("coconut/compiled", {"textDocument": td(broken_uri)})
    assert not actions(4, 15, line=0, uri=broken_uri)


IMPORTABLE = {
    "app/__init__.coco": "",
    "app/models/__init__.coco": "from app.models.users import User\n",
    "app/models/users.coco": "import typing as T\n\ndata User(name: str)\n\ndef load_user(name: T.Any) = User(name)\n\ndef _hidden() = 1\n\nx = 1\n\nMAX_USERS = 10\n",
    "app/views.coco": "import typing as T\nfrom app.models import User\nimport app.config as cfg\n\ndef view(user: User) -> T.Any = cfg.NAME\n",
    "app/config.py": "import typing as T\n\nNAME: T.Any = 'app'\n",
    "app/tests/test_users.coco": "from app.models.users import User as TestUser\n\ndef load_users() = [TestUser('a')]\n",
    "tools.coco": "def helper() = 1\n",
}

# (code, where in it something isn't defined, and what's offered for it)
IMPORTS_FOUND = (
    ("x = json.dumps(1)\n", "json", ["import json"]),
    ("x = json.no_such_function(1)\n", "json", []),
    ("x = os.path.join('a', 'b')\n", "os", ["import os"]),
    ("x = xml.etree.ElementTree.parse('a')\n", "xml", ["import xml.etree.ElementTree"]),
    ("x = concurrent.futures.wait([])\n", "concurrent", ["import concurrent.futures"]),
    ("x = json\n", "json", []),
    ("x = this.that\n", "this", []),
    ("x = Path('a')\n", "Path", ["from pathlib import Path"]),
    ("x: OrderedDict = dict()\n", "OrderedDict", ["from collections import OrderedDict"]),
    # (from the workspace, the same way that its other files do it, or else from where it's defined)
    ("def f(x: T.Any) = x\n", "T", ["import typing as T"]),
    ("x = User('a')\n", "User", ["from app.models import User", "from app.models.users import User"]),
    ("x = load_user('a')\n", "load_user", ["from app.models.users import load_user"]),
    ("x = MAX_USERS\n", "MAX_USERS", ["from app.models.users import MAX_USERS"]),
    ("x = cfg.NAME\n", "cfg", ["import app.config as cfg"]),
    ("x = tools.helper()\n", "tools", ["import tools"]),
    ("x = tools.no_such_function()\n", "tools", []),
    ("x = users.load_user('a')\n", "users", ["from app.models import users"]),
    # (but not things that are private, only in tests, or variables that something else probably just has the same name as)
    ("y = x + 1\n", "x", []),
    ("y = _hidden()\n", "_hidden", []),
    ("y = load_users()\n", "load_users", []),
    ("y = no_such_name()\n", "no_such_name", []),
)


def import_code(edits):
    """What a single edit that adds an import to a file without any adds."""
    (_, _, _, _, code), = edits
    return code.strip()


def test_find_imports(tmp_path):
    write_files(tmp_path, IMPORTABLE)
    for code, name, expected in IMPORTS_FOUND:
        path = str(tmp_path / "main.coco")
        found = Analyzer(path, code, workspace_roots=[str(tmp_path)]).imports_for(0, code.index(name), name)
        assert [import_code(edits) for _, edits in found] == expected, (code, found)
    # inside of a package that uses relative imports, so do the new ones
    code = "from .models import users\nfrom . import config\n\nx = load_user('a')\ny = User('a')\n"
    analyzer = Analyzer(str(tmp_path / "app" / "main.coco"), code, workspace_roots=[str(tmp_path)])
    (title, edits), = analyzer.imports_for(3, 4, "load_user")
    assert title == "Import 'load_user' from '.models.users'"
    assert apply_edits(code, text_edits(edits)) == code.replace("import config\n", "import config\nfrom .models.users import load_user\n")
    (title, edits), _ = analyzer.imports_for(4, 4, "User")
    assert title == "Import 'User' from '.models'"
    assert apply_edits(code, text_edits(edits)) == code.replace("import users\n", "import users, User\n")


# (code, what to import, and the code after importing it)
IMPORTS_ADDED = (
    ("x = 1\n", ("json", None, None), "import json\n\nx = 1\n"),
    ("", ("json", None, None), "import json\n"),
    # after what has to come first
    ("#!/usr/bin/env coconut-run\n# -*- coding: utf-8 -*-\nx = 1\n", ("json", None, None), "#!/usr/bin/env coconut-run\n# -*- coding: utf-8 -*-\n\nimport json\n\nx = 1\n"),
    ("# what x is\nx = 1\n", ("json", None, None), "import json\n\n# what x is\nx = 1\n"),
    ('"""\nDocs.\n"""\n\nx = 1\n', ("json", None, None), '"""\nDocs.\n"""\n\nimport json\n\nx = 1\n'),
    ('"""Docs."""\nx = 1\n', ("json", None, None), '"""Docs."""\n\nimport json\n\nx = 1\n'),
    ("from __future__ import annotations\n\nx = 1\n", ("json", None, None), "from __future__ import annotations\n\nimport json\n\nx = 1\n"),
    # with the others like it, in the same order
    ("import abc\nimport sys\n\nx = 1\n", ("json", None, None), "import abc\nimport json\nimport sys\n\nx = 1\n"),
    ("import sys\nimport abc\n\nx = 1\n", ("json", None, None), "import sys\nimport abc\nimport json\n\nx = 1\n"),
    ("import os\nfrom abc import ABC\n\nx = 1\n", ("json", None, None), "import json\nimport os\nfrom abc import ABC\n\nx = 1\n"),
    ("import requests\n\nfrom app.models import User\n", ("json", None, None), "import json\n\nimport requests\n\nfrom app.models import User\n"),
    ("import json\n\nimport requests\n", ("app.config", None, "cfg"), "import json\n\nimport requests\n\nimport app.config as cfg\n"),
    ("import os  # for paths\n\ntry:\n    import fast\nexcept ImportError:\n    fast = None\n\nimport sys\n\nx = 1\nimport abc\n", ("typing", None, "T"),
     "import os  # for paths\n\ntry:\n    import fast\nexcept ImportError:\n    fast = None\n\nimport sys\nimport typing as T\n\nx = 1\nimport abc\n"),
    # to the same import if there's one
    ("from os import getcwd, remove\n", ("os", "listdir", None), "from os import getcwd, listdir, remove\n"),
    ("from os import remove, getcwd  # both\n", ("os", "listdir", None), "from os import remove, getcwd, listdir  # both\n"),
    ("from os import remove\n", ("os", "listdir", "ls"), "from os import remove, listdir as ls\n"),
    ("from os import listdir\n", ("os", "listdir", None), None),
    ("from os import *\n", ("os", "listdir", None), "from os import *\nfrom os import listdir\n"),
    ("from os import (\n    getcwd,\n    remove,\n)\n", ("os", "listdir", None), "from os import (\n    getcwd,\n    listdir,\n    remove,\n)\n"),
    ("from os import (\n    getcwd,\n    remove,  # (a file)\n)\n", ("os", "stat", None), "from os import (\n    getcwd,\n    remove,  # (a file)\n    stat,\n)\n"),
    ("from os import (\n    getcwd,\n    remove\n)\n", ("os", "stat", None), "from os import (\n    getcwd,\n    remove,\n    stat\n)\n"),
    ("from ops import operator <+>, x\n", ("ops", "y", None), "from ops import operator <+>, x, y\n"),
)


def test_add_imports(tmp_path):
    write_files(tmp_path, IMPORTABLE)
    from coconut_ls.imports import ImportFinder
    for code, item, expected in IMPORTS_ADDED:
        path = str(tmp_path / "main.coco")
        edits = ImportFinder(Analyzer(path, code, workspace_roots=[str(tmp_path)]).resolver(), path).adder().add(*item)
        assert (apply_edits(code, text_edits(edits)) if edits is not None else None) == expected


def test_import_actions(client, project):
    text = "import sys  # NOQA\n\nemoji, x = '😀', json.dumps(1)\ndouble_it = double\n"
    uri = client.open(os.path.join(project, "undefined.coco"), text)
    diags = [diag for diag in client.diagnostics(uri) if "undefined name" in diag["message"]]
    for name, title, expected in (
        ("json", "Import 'json'", "import json\n" + text),
        ("double", "Import 'double' from 'helpers'", text.replace("# NOQA\n", "# NOQA\n\nfrom helpers import double\n")),
    ):
        diag = [diag for diag in diags if "'" + name + "'" in diag["message"]][0]
        actions = client.request("textDocument/codeAction", {"textDocument": td(uri), "range": diag["range"], "context": {"diagnostics": [diag]}})
        action, = [action for action in actions if action["title"].startswith("Import")]
        assert action["title"] == title and action["kind"] == "quickfix" and action["isPreferred"]
        assert apply_edits(text, action["edit"]["changes"][uri]) == expected
    # (and for what type checkers say)
    for message in ('"json" is not defined', 'Name "json" is not defined'):
        diag = {"range": rng(2, 17, 2, 21), "severity": 1, "message": message}
        actions = client.request("textDocument/codeAction", {"textDocument": td(uri), "range": diag["range"], "context": {"diagnostics": [diag]}})
        assert [action["title"] for action in actions] == ["Import 'json'"]


def test_definitions_in_coconut_itself(tmp_path, monkeypatch):
    # not in the links to Coconut that are made for type checkers
    import coconut
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    if not jedi_available():
        pytest.skip("finding what's in installed packages requires jedi")
    make_venv(tmp_path / ".venv", {})
    text = "from coconut.api import parse\nparse('x')\n"
    locs = Analyzer(str(tmp_path / "main.coco"), text, workspace_roots=[str(tmp_path)]).definitions(1, 1)
    assert [loc[0] for loc in locs] == [os.path.join(os.path.dirname(os.path.abspath(coconut.__file__)), "api.py")], locs


def test_implementations_in_other_files(tmp_path):
    uses = "from shapes import Shape\n\ndata = Shape()  # a class that Shape: is\ndef area(shape: Shape) = shape.area()\n"
    files = {
        "shapes.coco": "class Shape:\n    def area(self) = 0\nclass Square(Shape):\n    def area(self) = 1\n",
        "names.coco": "from shapes import (  # (everything)\n    \\Shape,  # used :)\n    Square as Sq,\n)\n",
        "all_names.coco": "from names import *\n",
        "a.coco": "import shapes as s\n\nclass A(s.Shape): pass\n",
        "b.coco": "from names import Shape as S\nFigure = S\nclass B(\n    Figure,\n):\n    def area(self) = 2\n",
        "c.coco": "def make():\n    from all_names import Sq\n    data C(x) from Sq:\n        def area(self) = 3\n    C(1)\n",
        "d.coco": "if True: from shapes import Shape as D0\nclass D(D0[int], metaclass=type):\n    x = 1\n",
        "e.coco": "from shapes import operator ++, Shape as Sh\n\nclass E(Sh)\n",
        "aliases.coco": "import names as n\nAlias = n.Shape  # another name\nAlias2 = Alias\n",
        "f.coco": "from aliases import Alias2 as F0\nclass F(F0): pass\n",
        "g.coco": "import aliases\ndata G(x) from aliases.Alias\n",
    }
    files.update(("uses_{i}.coco".format(i=i), uses) for i in range(3))
    write_files(tmp_path, files)
    analyzer = Analyzer(str(tmp_path / "shapes.coco"), files["shapes.coco"], workspace_roots=[str(tmp_path)])

    def found(line, name):
        locations = analyzer.implementations(line, files["shapes.coco"].split("\n")[line].index(name))
        return sorted((os.path.basename(loc[0]), loc[1]) for loc in locations)

    assert found(0, "Shape") == [("a.coco", 2), ("b.coco", 2), ("c.coco", 2), ("d.coco", 1), ("e.coco", 2), ("f.coco", 1), ("g.coco", 1), ("shapes.coco", 2)]
    assert found(1, "area") == [("b.coco", 5), ("c.coco", 3), ("shapes.coco", 3)]
    # (going through everything in all of the files that only use a class would take a long time in a big project)
    assert not any(os.path.basename(path).startswith("uses_") for path in analyzer.files.scopes)
    references = analyzer.references(0, len("class "), everywhere=True)
    assert set(os.path.basename(loc[0]) for loc in references) == set(files) - {"c.coco", "all_names.coco", "f.coco", "g.coco"}


def test_goto_attributes_in_patterns(tmp_path):
    # (which are checked for, unless they're on the left of an =)
    text = """class Color:
    RED = 1
    def __init__(self, xs):
        self.first, self.rest = xs

def is_red(color) = match color:
    case Color.RED = True
    case _ = False

case def is_red2:
    case(Color.RED) = True
"""
    analyzer = Analyzer(str(tmp_path / "colors.coco"), text, workspace_roots=[str(tmp_path)])
    for line in (6, 10):
        assert [loc[1:] for loc in analyzer.definitions(line, text.split("\n")[line].index("RED"))] == [(1, 4, 7)]
    assert [loc[1:] for loc in analyzer.definitions(3, 13)] == [(3, 13, 18)]


# (each name with its type after it, where = is a declaration, ! is readonly, ~ is async, and * is one of the default library's)
HIGHLIGHTED = """
import os‹namespace›.path‹namespace› as osp‹namespace›, abc‹namespace›
from collections‹namespace› import OrderedDict‹class›
from enum‹namespace› import Enum‹class›
from helpers‹namespace› import double‹function›, no_such_name

type‹keyword+› Num‹type=› = int‹type*› | float‹type*›

union‹keyword+› Shape‹enum=›[T‹typeParameter=›]:
    data‹keyword+› Circle‹enumMember=›(radius‹property=›: T‹typeParameter›)
    data‹keyword+› Rect‹enumMember=›(w‹property=›, h‹property=›)

match‹modifier› data‹keyword+› Pair‹struct=›(left‹property=›, right‹property=› if left‹property› matches‹operator› int‹type*›()) from ValueError‹type*›

class Color‹enum=›(Enum‹class›):
    RED‹enumMember=!› = 1

class Counter‹class=›:
    start‹property=› = 0

    def __init__‹method=›(self):
        self.count‹property=› = 0

    @property‹type*›
    def twice‹property=›(self) = double‹function›(self.count‹property›)

    async def tick‹method=~›(self):
        self.tick‹method~›()

data‹variable=› = 1
type‹variable=› = data‹variable›.real‹property›
match‹variable=› = [data‹variable›, type‹variable›]
MAX_SIZE‹variable=!› = len‹function*›(match‹variable›)

final‹modifier› is_typed‹variable=› = TYPE_CHECKING or Pair‹struct›

operator‹keyword› <+>‹operator›
def a‹parameter=› <+>‹operator› b‹parameter=› = a‹parameter› + b‹parameter›

def area‹function=›(shape‹parameter=›: Shape‹enum›[Num‹type›], *, scale‹parameter=›=1) = match‹keyword› shape‹parameter›:
    case‹keyword› Circle‹enumMember›(r‹variable=›) = 3 <+>‹operator› r‹variable›
    case‹keyword› Rect‹enumMember›(_, h‹property›=_) = fmap‹function*›(double‹function›, [scale‹parameter›])

case‹modifier› def size‹function=›:
    type‹modifier›(color‹parameter=›: Color‹enum›) -> int‹type*›
    case‹keyword+›(Color‹enum›.RED‹enumMember!›) = where‹variable› where‹keyword›:
        where‹variable=› = area‹function›(Circle‹enumMember›(1), scale‹parameter›=2)

addpattern‹modifier› match‹modifier› def shadowing‹function=›(len‹parameter=›, range‹parameter=›) = f"{len‹parameter›} {range‹parameter›} {osp‹namespace›.join‹function›('a')}" + "".join‹method›([])
"""

highlighted_regex = re.compile("(\\w+|<\\+>)\u2039([^\u203a]*)\u203a", re.U)


def show_tokens(text, data, legend):
    """Mark the semantic tokens in some code, like in HIGHLIGHTED."""
    lines = [line.encode("utf-16-le") for line in text.split("\n")]
    marks = {}
    line = col = 0
    for i in range(0, len(data), 5):
        line_delta, col_delta, length, kind, modifiers = data[i:i + 5]
        assert line_delta or col_delta or not i
        line, col = line + line_delta, col_delta if line_delta else col + col_delta
        names = [name for j, name in enumerate(legend["tokenModifiers"]) if modifiers & 1 << j]
        mark = "\u2039" + legend["tokenTypes"][kind] + "".join({"declaration": "=", "readonly": "!", "async": "~", "defaultLibrary": "*", "declaring": "+"}[name] for name in names) + "\u203a"
        marks.setdefault(line, []).append((2 * (col + length), mark))
    for line, found in marks.items():
        for end, mark in reversed(found):
            lines[line] = lines[line][:end] + mark.encode("utf-16-le") + lines[line][end:]
    return "\n".join(line.decode("utf-16-le") for line in lines)


@pytest.mark.skipif(not coconut_has_union(), reason="needs a version of Coconut with union")
def test_semantic_tokens(project):
    client = LspClient(project, time_limit=60, capabilities={"workspace": {"semanticTokens": {"refreshSupport": True}}})
    try:
        provider = client.init_result["capabilities"]["semanticTokensProvider"]
        assert provider["full"] == {"delta": True}

        def tokens(uri, text, method="full", **params):
            result = client.request("textDocument/semanticTokens/" + method, dict(textDocument=td(uri), **params))
            if "edits" in result:
                for edit in result["edits"]:
                    data[edit["start"]:edit["start"] + edit["deleteCount"]] = edit["data"]
            else:
                data[:] = result["data"]
            return show_tokens(text, data, provider["legend"]), result["resultId"]

        data = []
        text = highlighted_regex.sub(r"\1", HIGHLIGHTED)
        uri = client.open(os.path.join(project, "highlighted.coco"), text)
        assert [diag for diag in client.diagnostics(uri) if diag["severity"] == 1] == []
        shown, result_id = tokens(uri, text)
        assert shown == HIGHLIGHTED
        # nothing else changes while something halfway written makes the rest of the file look like something else
        for version, broken in enumerate((
            text.replace("MAX_SIZE = len", "MAX_SIZE = (len"), text.replace("type = data.real", 'type = """data.real'), text.replace("from helpers import", "from helpers impor"),
        ), 2):
            client.change(uri, broken, version)
            shown, result_id = tokens(uri, broken, "full/delta", previousResultId=result_id)
            changed = [line for line, old in zip(shown.split("\n"), HIGHLIGHTED.split("\n")) if line != old]
            assert len(changed) == 1
            assert any(diag["severity"] == 1 for diag in client.diagnostics(uri, version))
        # but once it compiles, the client is told to ask for what isn't the same anymore
        fixed = text.replace("class Color(Enum):", "class Color:")
        while not client.requested.empty():
            client.requested.get()
        client.change(uri, fixed, 5)
        shown, result_id = tokens(uri, fixed, "full/delta", previousResultId=result_id)
        client.diagnostics(uri, 5)
        assert client.requested.get(timeout=30) == "workspace/semanticTokens/refresh"
        shown, _ = tokens(uri, fixed, "full/delta", previousResultId=result_id)
        assert shown == HIGHLIGHTED.replace("(Enum\u2039class\u203a)", "").replace("Color\u2039enum", "Color\u2039class").replace("RED\u2039enumMember=!", "RED\u2039property=").replace("RED\u2039enumMember!", "RED\u2039property")
        # (columns are in UTF-16)
        text = "emoji, x = '\U0001f600', 1\ny = '\U0001f600', x\n"
        uri = client.open(os.path.join(project, "highlighted_emoji.coco"), text)
        shown, _ = tokens(uri, text)
        assert shown == "emoji\u2039variable=\u203a, x\u2039variable=\u203a = '\U0001f600', 1\ny\u2039variable=\u203a = '\U0001f600', x\u2039variable\u203a\n"
    finally:
        client.close()


def test_running_out_of_time(project):
    # with too little time to find everything, clients are told to ask again a few times, but not forever
    names = "semanticTokens", "inlayHint"
    client = LspClient(project, time_limit=-1, capabilities={"workspace": dict((name, {"refreshSupport": True}) for name in names)})
    try:
        text = highlighted_regex.sub(r"\1", HIGHLIGHTED)
        uri = client.open(os.path.join(project, "highlighted.coco"), text)
        client.diagnostics(uri)
        time.sleep(1)
        while not client.requested.empty():
            client.requested.get()
        for version in 1, 2:
            for method, params in ("semanticTokens/full", {}), ("inlayHint", {"range": rng(0, 0, 1000, 0)}):
                refresh = "workspace/" + method.split("/")[0] + "/refresh"
                for _ in range(3):
                    client.request("textDocument/" + method, dict(textDocument=td(uri), **params))
                    assert client.requested.get(timeout=30) == refresh
                client.request("textDocument/" + method, dict(textDocument=td(uri), **params))
                time.sleep(1)
                assert client.requested.empty()
            # (a change starts over)
            client.change(uri, text + "x = 1\n", 2)
            client.diagnostics(uri, 2)
            time.sleep(1)
            while not client.requested.empty():
                client.requested.get()
    finally:
        client.close()


# (each inlay hint is in angle quotes)
HINTED = """
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple, TypeVar
from hinted_types import Shape, Circle, Rect, Poly, Pair, Leaf, load, make

K = TypeVar("K")

def area(shape: Shape) -> float = match shape:
    case Circle(center«: Point», r«: float») = 3 * r * r
    case Rect(_, corner=(x«: int», y«: int»)) = x * y
    case Poly(first«: Point», *rest) as poly = 0

# (what's obvious, or isn't known)
one = 1
circle = Circle(None, 1)
unknown = undefined(1)
leaf = Leaf(1)
for i in range(10):
    print(i)

found«: Shape?» = load("a")
size«: float» = load("a") |> area
part = area$(circle)
name«: str», sizes«: int[]» = make(1)
total«: int» = sizes[0]
some«: int[]» = sizes[1:]
squares = [n * n for n«: int» in sizes]

def get(key: str, table: Dict[str, List[float]], maybe: Optional[int], shape: Shape):
    row«: List[float]» = table[key]
    center = shape.center
    if maybe is not None:
        known = maybe
    if (cell«: float» := row[0]) > 1:
        print(cell)
    match shape:
        case Circle() as other:
            again = other
    return row[0]

def longest(xs: str[])« -> str» = pick(xs)
def pick(xs: str[]) -> str = max(xs, key=len)
def both(x) = x, x
def boxed(x)« -> Circle» = Circle(x, 1)

# (type parameters only mean something where they are)
def first[T](xs: T[]) -> T = xs[0]
def swap[A, B](pair: (A; B)) -> (B; A) = match pair:
    case (a«: A», b«: B») = (b, a)
def of_pair(pair) = match pair:
    case Pair(a, count«: int») = a
item = first([1])
def old_first(xs: List[K]) -> K = xs[0]
old = old_first([1])

case def scaled:
    type(shape: Shape, by: int) -> float
    case(Circle(_, r«: float»), by) = r * by
    case(_, by) = 0.0
bigger«: float» = scaled(circle, 2)
case def viewed:
    type(xs: List[int], pair: (str; int)) -> int
    case([n«: int»], (_, m«: int»)) = n + m
    case(sum -> total, (name«: str», _)) = total
    case([first«: int»] + rest, _) = first

case def either:
    type(x: int) -> int
    type(x: str) -> str
    case(x) = x
chosen = either(1)

async def fetch(url: str) -> bytes = b""
async def main():
    body«: bytes» = await fetch("a")
    waiting = fetch("b")
    again = await waiting

def wrapped(function: Callable[..., Any]) -> Callable[..., Any] = function
@wrapped
def decorated() -> int = 1
result = decorated()

class Settings:
    mode: Literal["a", "b"] = "a"
    @property
    def depth(self) -> int = 3
    def with_mode(self, mode: str) -> Settings = self
    def save(self):
        mode«: Literal["a", "b"]» = self.mode
        depth«: int» = self.depth
        copy«: Settings» = self.with_mode("b").with_mode("a")
        self.previous«: Settings» = copy
"""

HINTED_TYPES = """
data Point(x: int, y: int)
union Shape:
    data Circle(center: Point, radius: "float")
    data Rect(color: str, corner: (int; int))
    data Poly(first: Point, *rest: Point)
data Pair[T](item: T, count: int)
data Leaf[T](value: T)
def load(name: str) -> Shape? = None
def make(count: int) -> (str; int[]) = ("", [])
"""

hint_regex = re.compile("\u00ab.*?\u00bb", re.U)


def show_hints(text, hints):
    """Put inlay hints in some code, like in HINTED."""
    lines = text.split("\n")
    for line, col, hint in sorted(hints, reverse=True):
        lines[line] = lines[line][:col] + "\u00ab" + hint + "\u00bb" + lines[line][col:]
    return "\n".join(lines)


@pytest.mark.skipif(not coconut_has_union(), reason="needs a version of Coconut with union")
def test_inlay_hints(project):
    client = LspClient(project, time_limit=60, capabilities={"workspace": {"inlayHint": {"refreshSupport": True}}})
    try:
        assert client.init_result["capabilities"]["inlayHintProvider"]

        def hints(uri, first=0, last=10**6):
            found = client.request("textDocument/inlayHint", {"textDocument": td(uri), "range": rng(first, 0, last, 0)})
            assert all(hint["kind"] == 1 for hint in found)
            return [(hint["position"]["line"], hint["position"]["character"], hint["label"]) for hint in found]

        Path(project, "hinted_types.coco").write_text(HINTED_TYPES, encoding="utf-8")
        text = hint_regex.sub("", HINTED)
        uri = client.open(os.path.join(project, "hinted.coco"), text)
        assert [diag for diag in client.diagnostics(uri) if diag["severity"] == 1] == []
        found = hints(uri)
        assert show_hints(text, found) == HINTED
        # (only for the lines that are asked for)
        assert hints(uri, 7, 8) == [hint for hint in found if 7 <= hint[0] <= 8] != []
        # they stay where they are while something's halfway written
        broken = text.replace("one = 1", "one = (1\ntwo = 2")
        client.change(uri, broken, 2)
        line = text.split("\n").index("one = 1")
        assert hints(uri) == [hint if hint[0] < line else (hint[0] + 1,) + hint[1:] for hint in found]
        client.diagnostics(uri, 2)
        assert client.requested.empty()
        # but once it compiles, the client is told to ask for what isn't the same anymore
        client.change(uri, text.replace("-> str = max", "-> bytes = max"), 3)
        hints(uri)
        client.diagnostics(uri, 3)
        while client.requested.get(timeout=30) != "workspace/inlayHint/refresh":
            pass
        assert show_hints(text, hints(uri)) == HINTED.replace("\u00ab -> str\u00bb = pick", "\u00ab -> bytes\u00bb = pick")
    finally:
        client.close()


# (the comments say what can be folded there: what kind of thing up to which line)
FOLDED = """\"\"\"A docstring  # comment to 2
that goes on.\"\"\"

# a comment  # comment to 6
#
# that goes on

import os  # imports to 12
import sys
from collections import (  # None to 12
    OrderedDict,
    defaultdict)

# region Shapes  # region to 39
union Shape:  # None to 21
    data Circle(r: float)
    data Rect(w: float, h: float):  # None to 21
        def area(self) =  # None to 19
            self.w * self.h

        square = False

case def area:  # None to 27
    type(shape: Shape) -> float
    case(Circle(r)) = 3 * r ** 2
    case(Rect(w, h)):  # None to 27
        return w * h

def perimeter(  # None to 31
    shape,
    scale=1,
):  # None to 37
    # not a block of comments
    return match shape:  # None to 37
        case Circle(r) = 6 * r
        case _ = \"\"\"  # None to 37
        text\"\"\"

# endregion

if sys.argv:  # None to 42
    print(os)
else:  # None to 47
    x = [  # None to 46
        1,
        2,
    ]
"""


@pytest.mark.skipif(not coconut_has_union(), reason="needs a version of Coconut with union")
def test_folding_ranges(project):
    client = LspClient(project)
    try:
        assert client.init_result["capabilities"]["foldingRangeProvider"]

        def folds(uri):
            return [(fold["startLine"] + 1, fold.get("kind"), fold["endLine"] + 1) for fold in client.request("textDocument/foldingRange", {"textDocument": td(uri)})]

        expected = []
        lines = FOLDED.split("\n")
        for i, line in enumerate(lines):
            m = re.search(r"  # (\w+) to (\d+)$", line)
            if m is not None:
                expected.append((i + 1, m.group(1) if m.group(1) != "None" else None, int(m.group(2))))
                lines[i] = line[:m.start()]
        uri = client.open(os.path.join(project, "folded.coco"), "\n".join(lines))
        assert [diag for diag in client.diagnostics(uri) if diag["severity"] == 1] == []
        assert folds(uri) == expected
        # what's folded stays that way while something's halfway written
        broken = lines[:22] + ["", "x = '''", ""] + lines[22:]
        client.change(uri, "\n".join(broken), 2)
        assert folds(uri) == [(first + 3 * (first > 22), kind, last + 3 * (last > 22)) for first, kind, last in expected]
        assert any(diag["severity"] == 1 for diag in client.diagnostics(uri, 2))
    finally:
        client.close()


# (what expanding the selection from the | selects)
SELECTIONS = [
    ("total = scale * area(sh|ape, by=2) + 1", ["shape", "shape, by=2", "(shape, by=2)", "area(shape, by=2)", "scale * area(shape, by=2)", "scale * area(shape, by=2) + 1"]),
    ("xs |> map$(f|n) |> list", ["fn", "(fn)", "map$(fn)"]),
    # (pipes bind more tightly than comparisons and and)
    ("x and y| |> f == 1", ["y", "y |> f", "y |> f == 1", "x and y |> f == 1"]),
    ("return [x.na|me for x in xs if x]", ["name", "x.name", "x.name for x in xs if x", "[x.name for x in xs if x]"]),
    ("print('it is | big', y)", ["it is  big", "'it is  big'", "'it is  big', y", "('it is  big', y)"]),
    ("x = 1  # so|me words", ["some", "some words", "# some words"]),
    ("case def f:\n    type(x: int) -> int\n    case(0|) = 1\n    case(x) = x", ["0", "(0)", "case(0)", "case(0) = 1", "type(x: int) -> int\n    case(0) = 1\n    case(x) = x"]),
    ("@wraps(g)\ndef f(x, y) = (x + y|)", ["y", "x + y", "(x + y)", "def f(x, y) = (x + y)", "@wraps(g)\ndef f(x, y) = (x + y)"]),
    ("if a:\n    b\nelse:\n    c|c()", ["cc", "cc()", "else:\n    cc()", "if a:\n    b\nelse:\n    cc()"]),
    ("f\"{na|me!r} is\"", ["name", "{name!r}", "f\"{name!r} is\""]),
    ("s = '\U0001f600', wo|rd", ["word", "'\U0001f600', word"]),
]


def test_selection_ranges(project):
    client = LspClient(project)
    try:
        assert client.init_result["capabilities"]["selectionRangeProvider"]
        for i, (text, expected) in enumerate(SELECTIONS):
            before, after = re.split(r"\|(?!>)", text, maxsplit=1)
            text = before + after
            uri = client.open(os.path.join(project, "selected{i}.coco".format(i=i)), text)
            lines = before.split("\n")
            result, = client.request("textDocument/selectionRange", {"textDocument": td(uri), "positions": [
                {"line": len(lines) - 1, "character": len(lines[-1].encode("utf-16-le")) // 2},
            ]})
            found = []
            while result is not None:
                (start_line, start), (end_line, end) = [(result["range"][name]["line"], result["range"][name]["character"]) for name in ("start", "end")]
                selected = [line.encode("utf-16-le") for line in text.split("\n")[start_line:end_line + 1]]
                selected[-1] = selected[-1][:2 * end]
                selected[0] = selected[0][2 * start:]
                found.append("\n".join(line.decode("utf-16-le") for line in selected))
                result = result.get("parent")
            assert found[:len(expected)] == expected
            assert found[-1] == text
    finally:
        client.close()
