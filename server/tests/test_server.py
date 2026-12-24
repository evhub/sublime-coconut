"""End-to-end tests of the language server over stdio."""

import importlib.util
import os
import subprocess
import sys
import textwrap

import pytest

from lsp_client import (
    BROKEN_COCONUT, BROKEN_COCONUT_ERROR, LspClient, LspError, coconut_collects_strict_errors, coconut_compiles, coconut_has_case_data,
    coconut_has_union, make_coconut_venv, make_venv, without_virtual_env,
)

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
                "documentSymbolProvider", "workspaceSymbolProvider", "renameProvider", "signatureHelpProvider"):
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
        assert "Python-style lambda" in diags[0]["message"] and diags[0]["range"] == {"start": {"line": 0, "character": 4}, "end": {"line": 0, "character": 13}}, diags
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


def test_signature_help(client, main_uri, project):
    path = os.path.join(project, "sig.coco")
    text = "def add(a, b) = a + b\nadd(1, "
    uri = client.open(path, text)
    result = client.request("textDocument/signatureHelp", {"textDocument": td(uri), "position": {"line": 1, "character": 7}})
    assert result["signatures"][0]["label"] == "add(a, b)"
    assert result["activeParameter"] == 1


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
    cleared = client.wait_notification("textDocument/publishDiagnostics", lambda p: p["uri"] == uri)
    assert cleared["diagnostics"] == []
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
