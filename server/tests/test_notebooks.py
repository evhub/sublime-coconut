"""End-to-end tests of notebooks in the language server."""

import os

import pytest

from coconut_ls.intel import jedi_available
from coconut_ls.uris import uri_to_path
from lsp_client import LspClient, LspError, coconut_has_union
from test_server import apply_edits, formatter_has_line_ranges, has_formatter, rng, td


class Notebook(object):
    """A notebook that's open in an editor, given the source of each of its cells."""

    def __init__(self, client, path, cells, language="coconut"):
        self.client = client
        self.uri = client.uri(str(path))
        self.version = 1
        self.num_cells = 0
        self.cells = []  # the URI of each cell
        self.shown = {}  # the URI of each cell -> its diagnostics
        items = [self.new_cell(source, language) for source in cells]
        self.cells = [item["uri"] for item in items]
        client.notify("notebookDocument/didOpen", {
            "notebookDocument": {
                "uri": self.uri, "notebookType": "jupyter-notebook", "version": 1,
                "cells": [{"kind": 2, "document": item["uri"]} for item in items],
            },
            "cellTextDocuments": items,
        })

    def new_cell(self, source, language="coconut"):
        self.num_cells += 1
        return {"uri": self.uri.replace("file:", "vscode-notebook-cell:") + "#W" + str(self.num_cells), "languageId": language, "version": 1, "text": source}

    def change(self, **cells):
        self.version += 1
        self.client.notify("notebookDocument/didChange", {"notebookDocument": {"uri": self.uri, "version": self.version}, "change": {"cells": cells}})

    def edit(self, i, text, edited=None):
        """Change the source of a cell, or only a range of it."""
        change = dict({"text": text}, **({"range": edited} if edited is not None else {}))
        self.change(textContent=[{"document": {"uri": self.cells[i], "version": self.version + 1}, "changes": [change]}])

    def replace(self, start, num_deleted, sources=()):
        """Replace some cells with new ones."""
        items = [self.new_cell(source) for source in sources]
        deleted = self.cells[start:start + num_deleted]
        self.cells[start:start + num_deleted] = [item["uri"] for item in items]
        self.change(structure={
            "array": {"start": start, "deleteCount": num_deleted, "cells": [{"kind": 2, "document": item["uri"]} for item in items]},
            "didOpen": items,
            "didClose": [{"uri": uri} for uri in deleted],
        })

    def diagnostics(self):
        """Wait for the notebook to be compiled, and get the diagnostics that are shown in each cell, as (cell, line, column, message)s."""

        def is_compiled(params):
            if "diagnostics" in params:
                self.shown[params["uri"]] = params["diagnostics"]
            return "success" in params and params["uri"] == self.uri

        while True:
            message = self.client.notifications.get(timeout=120)
            if is_compiled(message["params"]):
                break
        return sorted(
            (i, diag["range"]["start"]["line"], diag["range"]["start"]["character"], diag["message"].split(" (")[0])
            for i, uri in enumerate(self.cells) for diag in self.shown.get(uri, [])
        )

    def request(self, method, i, position=None, **params):
        if position is not None:
            params["position"] = {"line": position[0], "character": position[1]}
        return self.client.request(("coconut/" if method == "compiled" else "textDocument/") + method, dict(params, textDocument=td(self.cells[i])), timeout=120)

    def places(self, locations):
        """Locations as (cell, or the name of a file, line, start column, end column)s."""
        return [
            (self.cells.index(loc["uri"]) if loc["uri"] in self.cells else os.path.basename(uri_to_path(loc["uri"])),)
            + (loc["range"]["start"]["line"], loc["range"]["start"]["character"], loc["range"]["end"]["character"])
            for loc in locations
        ]


NOTEBOOK = [
    """\
%matplotlib inline
import os, sys
from shapes import Rect
operator <+>
def a <+> b = a + b""",
    """\
def area(r: Rect) -> int =
    \'\'\'The area.\'\'\'
    r.width * r.height

total = area(Rect(1, 2))
total""",
    """\
%time   later(total) |> print
files = !ls  {files}
os.path?
x = 1 <+> 2
_ = await run(x, Out[1])
display(x);""",
    """\
%%bash
echo total""",
    """\
%%time
def later(value) = area(Rect(value, 2))
def area(r) = 1
async def run(*args) = args""",
]


def test_notebook(tmp_path):
    (tmp_path / "shapes.coco").write_text("data Rect(width, height)\n")
    client = LspClient(str(tmp_path))
    try:
        # (the project's configuration doesn't apply to notebooks, as it doesn't in the Coconut kernel)
        (tmp_path / "pyproject.toml").write_text("[tool.coconut]\nstrict = true\n")
        assert client.init_result["capabilities"]["notebookDocumentSync"]["notebookSelector"] == [{"notebook": "*", "cells": [{"language": "coconut"}]}]
        notebook = Notebook(client, tmp_path / "notebook.ipynb", NOTEBOOK)
        # there's nothing wrong with magics, names from later cells or from IPython, unused imports, or defining something again
        assert notebook.diagnostics() == []

        # everything works in and across cells
        assert notebook.places(notebook.request("definition", 1, (4, 9))) == [(1, 0, 4, 8)]
        assert notebook.places(notebook.request("definition", 1, (4, 14))) == [("shapes.coco", 0, 5, 9)]
        assert notebook.places(notebook.request("definition", 2, (0, 8))) == [(4, 1, 4, 9)]
        assert notebook.places(notebook.request("references", 2, (0, 15), context={"includeDeclaration": True})) == [(1, 4, 0, 5), (1, 5, 0, 5), (2, 0, 14, 19)]
        assert notebook.places(notebook.request("references", 2, (3, 7), context={"includeDeclaration": True})) == [(0, 3, 9, 12), (0, 4, 6, 9), (2, 3, 6, 9)]
        assert [highlight["range"] for highlight in notebook.request("documentHighlight", 1, (5, 1))] == [rng(4, 0, 4, 5), rng(5, 0, 5, 5)]
        assert [symbol["name"] for symbol in notebook.request("documentSymbol", 4)] == ["later", "area", "run"]
        assert notebook.request("documentSymbol", 1)[0]["range"] == rng(0, 0, 2, 22)
        assert notebook.request("foldingRange", 1) == [{"startLine": 0, "endLine": 2}]
        assert notebook.request("semanticTokens/full", 2)["data"][:3] == [0, 8, 5]
        assert notebook.request("semanticTokens/full", 3) is None
        assert notebook.request("inlayHint", 1, range=rng(0, 0, 6, 0)) == [{"position": {"line": 4, "character": 5}, "label": ": int", "kind": 1}]
        selection = notebook.request("selectionRange", 1, positions=[{"line": 5, "character": 1}])[0]
        assert selection["range"] == rng(5, 0, 5, 5) and selection["parent"]["range"] == rng(0, 0, 5, 5), selection
        if jedi_available():
            hover = notebook.request("hover", 2, (0, 15))
            assert "total: int" in hover["contents"]["value"] and hover["range"] == rng(0, 14, 0, 19), hover
            assert "total" in [item["label"] for item in notebook.request("completion", 2, (0, 17))["items"]]
            assert notebook.request("signatureHelp", 1, (4, 13))["signatures"][0]["documentation"]["value"] == "The area."
            assert "module" in notebook.request("hover", 2, (2, 4))["contents"]["value"]
        # (and there's nothing about what isn't Coconut)
        assert notebook.request("hover", 2, (0, 2)) is notebook.request("hover", 2, (1, 15)) is notebook.request("hover", 3, (0, 3)) is None

        # the compiled code is that of all of the cells
        compiled = notebook.request("compiled", 1)
        assert sorted(compiled) == ["cellStarts", "compiled", "errors", "upToDate", "version"] and compiled["upToDate"] and not compiled["errors"], compiled
        line, = [line for line in compiled["compiled"].split("\n") if line.startswith("total = ")]
        assert line.endswith("#{n} (line in Coconut source)".format(n=compiled["cellStarts"][notebook.cells[1]] + 5)), line

        # and from and to files
        found = client.request("workspace/symbol", {"query": "later"})
        assert notebook.places([symbol["location"] for symbol in found]) == [(4, 1, 4, 9)]
        uri = client.open(str(tmp_path / "shapes.coco"), "data Rect(width, height)\n")
        found = client.request("textDocument/references", {"textDocument": td(uri), "position": {"line": 0, "character": 6}, "context": {"includeDeclaration": False}})
        assert notebook.places(found) == [(0, 2, 19, 23), (1, 0, 12, 16), (1, 4, 13, 17), (4, 1, 24, 28)]

        # renaming changes all of the cells
        assert notebook.request("prepareRename", 1, (0, 5)) == {"range": rng(0, 4, 0, 8), "placeholder": "area"}
        changes = notebook.request("rename", 1, (4, 5), newName="total_area")["changes"]
        places = [(notebook.cells.index(uri), edit["range"]["start"]["line"]) for uri, edits in changes.items() for edit in edits]
        assert places == [(1, 4), (1, 5), (2, 0)], changes
        # (but not if what isn't Coconut could be using the name)
        with pytest.raises(LspError, match="magic or shell command"):
            notebook.request("rename", 2, (1, 1), newName="paths")

        # formatting a cell doesn't need the rest, except for which operators there are
        if formatter_has_line_ranges():
            options = {"tabSize": 4, "insertSpaces": True}
            assert apply_edits(NOTEBOOK[2], notebook.request("formatting", 2, options=options)) == NOTEBOOK[2]
            assert notebook.request("formatting", 3, options=options) is None
            notebook.edit(2, "x=1<+>2\n!ls  -a\nif x :\n  %time f( )\n\n")
            notebook.edit(4, "%%time\nx=1\ny=2")
            formatted = apply_edits("x=1<+>2\n!ls  -a\nif x :\n  %time f( )\n\n", notebook.request("formatting", 2, options=options))
            assert formatted == "x = 1 <+> 2\n!ls  -a\nif x:\n    %time f( )", formatted
            assert apply_edits("%%time\nx=1\ny=2", notebook.request("rangeFormatting", 4, range=rng(2, 0, 2, 3), options=options)) == "%%time\nx=1\ny = 2"
    finally:
        client.close()


def test_notebook_errors(tmp_path):
    client = LspClient(str(tmp_path))
    try:
        notebook = Notebook(client, tmp_path / "notebook.ipynb", [
            "def area(p) = p.x * p.y",
            "x = area(\ny = 5",
            "print(x, y, nowhere)\narea(1)",
            "def g(x):",
            "s = \'\'\'abc\n",
            "z = 5 +",
            "    area(2) |> print\n    area(3)",
            "else:\n    area(4)",
            "area(area)\nnowhere2",
            "area(5 6)",
        ])
        # an error in a cell is only an error in that cell, with everything else still working in it and the others
        errors = [
            (1, 0, 8, "unclosed open '('"),
            (2, 0, 12, "found undefined name 'nowhere'"),
            (3, 0, 8, "expected an indented block after 'def' on line 1"),
            (4, 0, 4, "unclosed string"),
            (5, 0, 6, "expected an expression after '+'"),
            (7, 0, 0, "'else' must come right after an 'if', 'for', 'while', 'try', or 'match' block at the same indentation"),
            (8, 1, 0, "found undefined name 'nowhere2'"),
            (9, 0, 5, "expected ',' or an operator between '5' and '6'"),
        ]
        assert notebook.diagnostics() == errors
        assert notebook.places(notebook.request("definition", 8, (0, 6))) == [(0, 0, 4, 8)]
        assert notebook.places(notebook.request("definition", 2, (0, 9))) == [(1, 1, 0, 1)]
        if jedi_available():
            assert "area" in notebook.request("hover", 8, (0, 1))["contents"]["value"]
        # (except that a name can't be renamed if there's an error in a cell that uses it)
        with pytest.raises(LspError, match="can't rename 'area' until"):
            notebook.request("rename", 0, (0, 5), newName="size")
        if has_formatter:
            with pytest.raises(LspError, match="can't format this cell"):
                notebook.request("formatting", 5, options={"tabSize": 4, "insertSpaces": True})

        # fixing the errors, in the ways that editors say that cells were changed
        notebook.edit(1, "x = area(5)\ny = 5")
        assert notebook.diagnostics() == errors[1:]
        notebook.edit(3, " pass", rng(0, 9, 0, 9))
        assert notebook.diagnostics() == [errors[1]] + errors[3:]
        notebook.replace(7, 1)
        assert notebook.diagnostics() == [errors[1]] + errors[3:5] + [(7,) + errors[6][1:], (8,) + errors[7][1:]]
        notebook.replace(4, 2, ["nowhere = 5", "%run definitions", "nowhere3"])
        assert notebook.diagnostics() == [(9,) + errors[7][1:]]
        notebook.edit(9, ",", rng(0, 6, 0, 7))
        assert notebook.diagnostics() == []
        # (moving cells)
        notebook.change(structure={"array": {"start": 0, "deleteCount": 2, "cells": [{"kind": 2, "document": uri} for uri in notebook.cells[1::-1]]}})
        notebook.cells[:2] = notebook.cells[1::-1]
        assert notebook.diagnostics() == []
        assert notebook.places(notebook.request("references", 0, (0, 5), context={"includeDeclaration": True}))[:2] == [(0, 0, 4, 8), (1, 0, 4, 8)]

        # what's shown in a cell goes away with it
        notebook.edit(0, "x = \n")
        assert notebook.diagnostics() == [(0, 0, 2, "expected an expression after '='")]
        client.notify("notebookDocument/didClose", {"notebookDocument": {"uri": notebook.uri}, "cellTextDocuments": [td(uri) for uri in notebook.cells]})
        assert client.diagnostics(notebook.cells[0]) == []
        with pytest.raises(LspError):
            notebook.request("hover", 1, (0, 0))
    finally:
        client.close()


@pytest.mark.skipif(not coconut_has_union(), reason="needs a version of Coconut with union")
def test_notebook_code_actions(tmp_path):
    client = LspClient(str(tmp_path))
    try:
        cells = ["import os", "x = '\U0001f600'; Path(x)\r\ny = u'd'", "%%time\nPath(1)", "union A:\n    data B()\n    data C()", "def f(a: A) = match a:\n    case B() = 1", "# g\ndef g(y): return abs(y) + f(A())\nx = abs(1)\nx", "%time abs(1)\n%time abs(2)"]
        notebook = Notebook(client, tmp_path / "notebook.ipynb", cells)
        assert notebook.diagnostics() == [(1, 0, 10, "found undefined name 'Path'"), (1, 1, 4, "found Python-2-style unicode string"), (2, 1, 0, "found undefined name 'Path'")]

        def actions(i, selection=rng(0, 0, 5, 0), **context):
            """What each action changes the cell to."""
            diagnostics = notebook.shown.get(notebook.cells[i], [])
            found = {}
            for action in notebook.request("codeAction", i, range=selection, context=dict(context, diagnostics=diagnostics)):
                assert all(diagnostic in diagnostics for diagnostic in action.get("diagnostics", []))
                (uri, edits), = action["edit"]["changes"].items()
                assert uri == notebook.cells[i], action
                # (UTF-16 columns)
                text = cells[i].replace("\U0001f600", "\ue000\ue001")
                found[action["title"]] = apply_edits(text, edits).replace("\ue000\ue001", "\U0001f600")
            return found

        # something is imported in the cell that uses it, since that's the one that's run next
        found = actions(1)
        assert found["Import 'Path' from 'pathlib'"] == "from pathlib import Path\n\n" + cells[1], found
        assert found["Remove 'u'"] == cells[1].replace("u'd'", "'d'"), found
        assert actions(1, only=["source.fixAll"]) == {"Make all the changes Coconut suggests": cells[1].replace("u'd'", "'d'")}
        assert actions(2)["Import 'Path' from 'pathlib'"] == "%%time\nfrom pathlib import Path\n\nPath(1)"
        assert actions(2, only=["source.fixAll"]) == {}
        assert actions(4) == {"Add the missing case C()": cells[4] + "\n    case C() = (raise)(NotImplementedError())"}
        # (for the 0, 0 to 5, 0 that's selected)
        assert actions(5) == actions(6) == {}
        # refactorings only change the cell that they're in, and nothing in it that isn't Coconut
        assert actions(5, selection=rng(1, 17, 1, 23)) == {
            "Extract function": "def new_function(y) = abs(y)\n\n\n" + cells[5].replace("abs(y)", "new_function(y)"),
            "Rewrite as a pipeline": cells[5].replace("abs(y)", "(y |> abs)"),
        }
        assert list(actions(5, selection=rng(2, 0, 2, 10))) == ["Extract function"]
        assert actions(5, selection=rng(2, 0, 3, 1)) == actions(6, selection=rng(0, 6, 0, 12)) == {}
    finally:
        client.close()


def test_python_notebook(tmp_path):
    client = LspClient(str(tmp_path))
    try:
        # (its Python cells could define names, and use them, and aren't always sent)
        notebook = Notebook(client, tmp_path / "notebook.ipynb", ["x = = 1", "%%coconut --strict\n\nx |> print\ndef f(y) = y\nf(1", "# %%coconut"], language="python")
        assert notebook.diagnostics() == [(1, 4, 1, "unclosed open '('")]
        notebook.edit(1, ")", rng(4, 3, 4, 3))
        assert notebook.diagnostics() == []
        assert notebook.places(notebook.request("definition", 1, (4, 0))) == [(1, 3, 4, 5)]
        assert notebook.request("hover", 0, (0, 0)) is None
        with pytest.raises(LspError, match="Python cells"):
            notebook.request("rename", 1, (4, 0), newName="g")
    finally:
        client.close()


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_notebook_type_checking(tmp_path, checker):
    pytest.importorskip(checker)
    client = LspClient(str(tmp_path), init_options={checker: True})
    try:
        notebook = Notebook(client, tmp_path / "notebook.ipynb", [
            "import asyncio\nx = 1\ndef f(a: int) -> int = a",
            "x = 'abc'\nx.upper()\ndef f(a: str) -> str = a\nf('a')",
            "await asyncio.sleep(1)\nlater(1)\nfiles = !ls\nfiles.n",
            "[\n    x,\n]\n# (which is shown)",
            "x = = 5",
            "def later(x: int) = x",
            "%time later('b')",
        ])
        assert notebook.diagnostics() == [(4, 0, 4, "expected an expression after '='")]
        found = client.wait_notification("textDocument/publishDiagnostics", timeout=330)
        assert found["uri"] == notebook.cells[6], found
        assert [(diag["source"], diag["code"]) for diag in found["diagnostics"]] == [(checker, "reportArgumentType" if checker == "pyright" else "arg-type")], found
    finally:
        client.close()


def test_notebook_edits():
    from coconut_ls.notebook import Cell, Layout, combine
    cells = [Cell("a", "coconut", "x = 1\ny = 2", 1), Cell("b", "coconut", "z = 3", 1)]
    layout = Layout(cells)
    assert combine([cell.lines for cell in cells]).split("\n")[layout.firsts[1]] == "z = 3"

    def edited(i, *edit):
        (uri, edits), = layout.edits([{"range": rng(*edit[:4]), "newText": edit[4]}]).items()
        assert uri == cells[i].uri
        return apply_edits(cells[i].text, edits)

    # (a cell's last line doesn't have a newline to replace)
    assert edited(0, 1, 0, 2, 0, "") == "y = 2"
    assert edited(0, 2, 0, 3, 0, "") == "x = 1"
    assert edited(0, 1, 0, 3, 0, "") == ""
    assert edited(0, 2, 0, 3, 0, "w = 5\n") == "x = 1\nw = 5"
    assert edited(0, 3, 0, 3, 0, "w = 5\n") == "x = 1\ny = 2\nw = 5"
    assert edited(1, 4, 0, 4, 0, "w = 5\n") == "w = 5\nz = 3"
    assert edited(1, 5, 0, 5, 0, "w = 5\n") == "z = 3\nw = 5"
    # what's in several cells isn't an edit that a cell can have
    assert layout.edits([{"range": rng(2, 0, 4, 1), "newText": ""}]) is None
