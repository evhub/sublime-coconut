"""End-to-end tests of the language server over stdio."""

import importlib.machinery
import importlib.util
import os
import re
import subprocess
import sys
import textwrap

import pytest

from coconut_ls.cli import Engine
from coconut_ls.intel import Analyzer, jedi_available
from coconut_ls.resolve import Cancelled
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
        if label in ("Base.__init__", "<+>", "missing_name", "children"):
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
