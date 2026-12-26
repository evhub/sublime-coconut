"""Tests of what keeps the language server fast and small: what it reads ahead, keeps for the next time, shows first, and forgets."""

import importlib.util
import os
import textwrap
import time
from pathlib import Path

import pytest

from coconut_ls import resolve
from coconut_ls.compiler import compile_coconut
from coconut_ls.intel import Analyzer, jedi_available
from coconut_ls.notebook import Cell
from coconut_ls.sourcemap import CompiledDocument

HAS_PYFLAKES = importlib.util.find_spec("pyflakes") is not None


def write_files(directory, files):
    for name, text in files.items():
        path = Path(str(directory)) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def test_references_to_parameters_of_unknown_functions(tmp_path):
    text = "import mod\ndef f(name) = name\nf(name=1)\ndef g(h: int -> int) = h(name=2) + mod(name=3)\n"
    write_files(tmp_path, {"a.coco": text, "mod.coco": ""})
    analyzer = Analyzer(str(tmp_path / "a.coco"), text, workspace_roots=[str(tmp_path)])
    assert [loc[1:3] for loc in analyzer.references(1, text.split("\n")[1].index("name"), everywhere=True)] == [(1, 6), (1, 14), (2, 2)]


def set_age(path, seconds):
    then = time.time() - seconds
    os.utime(str(path), (then, then))


def test_overlay_is_kept(tmp_path):
    from coconut_ls.overlay import Overlay
    root, base_dir = tmp_path / "project", tmp_path / "mirror"
    write_files(root, {"main.coco": "import a, broken, plain\n", "a.coco": "x = 1\n", "broken.coco": "x = (\n", "plain.py": "y = 1\n"})
    text = (root / "main.coco").read_text()
    compiled, settings, compiler = [], {"target": "sys"}, ["3.4.0"]

    def compile_func(code):
        compiled.append(code)
        return "# compiled\n" + code + "\n# the end" if "(" not in code else None

    def prepare():
        """Do what a server that was just started does, and get what it compiles."""
        del compiled[:]
        overlay = Overlay(compile_func, str(base_dir), lambda: settings, lambda: compiler)
        for _ in range(2):
            overlay.prepare(str(root / "main.coco"), text, [str(root)])
        return overlay, sorted(compiled)

    # (even what doesn't compile is only compiled once, and is still found)
    overlay, found = prepare()
    assert found == ["x = (\n", "x = 1\n"]
    mirrored = dict((name, overlay.script_path(str(root / name), [str(root)])) for name in ("a.coco", "broken.coco"))
    with open(mirrored["a.coco"]) as f:
        assert f.read().startswith("# compiled\nx = 1\n\n# the end\n# coconut-language-server: ")
    assert overlay.to_real(mirrored["broken.coco"]) == (str(root / "broken.coco"), True)
    plain = os.path.join(os.path.dirname(mirrored["a.coco"]), "plain.py")
    set_age(plain, 1000)
    old_time = os.stat(plain).st_mtime
    # what's there is used again the next time, unless it's been changed
    assert prepare()[1] == ["x = (\n"]
    assert os.stat(plain).st_mtime == old_time
    (root / "a.coco").write_text("x = 2\n")
    (root / "plain.py").write_text("y = 2\n")
    assert prepare()[1] == ["x = (\n", "x = 2\n"]
    with open(plain) as f:
        assert f.read() == "y = 2\n"
    # or it would be compiled differently
    settings["lint"] = False
    assert prepare()[1] == ["x = (\n"]
    settings["target"] = "3.9"
    assert prepare()[1] == ["x = (\n", "x = 2\n"]
    compiler[0] = "3.4.1"
    assert prepare()[1] == ["x = (\n", "x = 2\n"]
    # and nothing is used again without knowing which Coconut compiled it
    compiler = None
    for _ in range(2):
        assert prepare()[1] == ["x = (\n", "x = 2\n"]
    assert not list(base_dir.glob("**/*.tmp"))


def test_overlay_is_cleaned_up(tmp_path):
    from coconut_ls import overlay as overlay_module
    from coconut_ls.overlay import Overlay
    base_dir = tmp_path / "mirror"
    directories = {}
    for name in ("used", "unused", "gone"):
        root = tmp_path / name
        write_files(root, {"main.coco": "import a, sub.b, c\n", "a.coco": "x = 1\n", "sub/b.coco": "x = 1\n", "c.py": ""})
        overlay = Overlay(lambda code: code, str(base_dir), lambda: {})
        overlay.prepare(str(root / "main.coco"), (root / "main.coco").read_text(), [str(root)])
        directories[name] = Path(overlay.mirror_root(str(root)))
        assert directories[name].is_dir()
    write_files(base_dir, {
        ".mypy_cache/x.json": "{}", "mine/x.py": "", "old-0123456789ab/x.py": "", "new-0123456789ab/x.py": "",
        "stray-0123456789ab/.coconut-workspace": str(tmp_path / "gone"),
    })
    used = directories["used"]
    write_files(used, {"a.py.1.tmp": "", "a.py.2.tmp": "", "deleted.py": "", "new.py": "", "deleted/x.py": ""})
    long_ago = 10 * overlay_module.MAX_UNUSED_TIME
    set_age(directories["unused"] / ".coconut-workspace", long_ago)
    set_age(base_dir / "old-0123456789ab", long_ago)
    for path in ("a.py", "a.py.1.tmp", "deleted.py", "deleted/x.py", "sub/b.py", "c.py"):
        set_age(used / path, long_ago)
    overlay_module.shutil.rmtree(str(tmp_path / "gone"))
    overlay = Overlay(lambda code: code, str(base_dir), lambda: {})
    overlay.clean_up(lambda: True)
    assert directories["gone"].is_dir() and (used / "deleted.py").exists()
    overlay.clean_up()
    assert set(path.name for path in base_dir.iterdir()) == {used.name, ".mypy_cache", "mine", "new-0123456789ab", "stray-0123456789ab"}
    assert set(path.relative_to(used).as_posix() for path in used.glob("**/*") if path.is_file()) == {
        ".coconut-workspace", "a.py", "a.py.2.tmp", "sub/b.py", "c.py", "new.py",
    }
    assert not (used / "deleted").exists()


class FakeConnection(object):
    """A connection that has the given messages come from the editor and keeps track of what's sent to it."""

    def __init__(self, messages=()):
        self.messages = list(messages)
        self.sent = []

    def read_message(self):
        return self.messages.pop(0) if self.messages else None

    def respond(self, msg_id, result=None, error=None):
        self.sent.append((msg_id, (error or {}).get("code"), result))

    def notify(self, method, params):
        self.sent.append((method, params))

    request = notify


def test_cancel_before_handled():
    from coconut_ls.protocol import REQUEST_CANCELLED
    from coconut_ls.server import CoconutLanguageServer
    handled = []

    def slow_hover(params):
        handled.append(params["name"])
        # (the first one takes until the second one has been cancelled)
        while handled == ["first"] and not server.cancelled:
            time.sleep(0.01)
        return params["name"]

    connection = FakeConnection([
        {"id": 0, "method": "initialize", "params": {}},
        {"id": 1, "method": "textDocument/hover", "params": {"name": "first"}},
        {"id": 2, "method": "textDocument/hover", "params": {"name": "second"}},
        {"id": 3, "method": "textDocument/hover", "params": {"name": "third"}},
        {"method": "$/cancelRequest", "params": {"id": 2}},
        # (nothing has this one)
        {"method": "$/cancelRequest", "params": {"id": 17}},
        {"id": 4, "method": "shutdown"},
        {"method": "exit"},
    ])
    server = CoconutLanguageServer(connection)
    server.handlers["textDocument/hover"] = slow_hover
    assert server.run() == 0
    assert handled == ["first", "third"]
    assert [message[:2] for message in connection.sent if message[0] in range(1, 5)] == [(1, None), (2, REQUEST_CANCELLED), (3, None), (4, None)]
    assert not server.cancelled


def test_errors_are_shown_first(tmp_path):
    # before trying to find out what else there is to know about the rest of the code, which takes longer
    from coconut_ls.notebook import Layout, compile_cells
    from coconut_ls.server import CoconutLanguageServer, Document
    from coconut_ls.worker import InProcessCompiler

    class Compiler(InProcessCompiler):
        def call(self, method, params=None, timeout=None):
            if method == "compile":
                events.append(params["code"])
            return super(Compiler, self).call(method, params, timeout)

    events = []
    connection = FakeConnection()
    connection.notify = lambda method, params: events.append([method] + [diag["range"]["start"]["line"] for diag in params.get("diagnostics", ())])
    server = CoconutLanguageServer(connection, Compiler())
    text = "x = 1\ny = (\nz = 2\n"
    doc = Document("file:///a.coco", str(tmp_path / "a.coco"), text, 1)
    server.docs[doc.uri] = doc
    server.compile_document(doc, text, 1, server.settings)
    assert events[:2] == [text, ["textDocument/publishDiagnostics", 1]] and len(events) == 4 and events[-1] == ["coconut/compiled"], events
    assert doc.good is not None and "z = 2" in doc.good.compiled
    # (nothing else is done for a version that isn't the current one anymore)
    del events[:]
    doc.version = 2
    server.compile_document(doc, text, 1, server.settings)
    assert events == [text], events

    del events[:]
    layout = Layout([Cell(None, "coconut", code, 1) for code in ("x = (", "y = 1", "z = ]")])
    _, _, errors = compile_cells(layout, lambda code: server.compiler.call("compile", {"code": code}), on_error=lambda i, error: events.append((i, error["message"])))
    assert sorted(event for event in events if isinstance(event, tuple)) == sorted((i, error["message"]) for i, error in errors.items())
    assert sorted(errors) == [0, 2] and isinstance(events[1], tuple) and not isinstance(events[-1], tuple)


def test_caches_are_bounded(tmp_path, monkeypatch):
    from coconut_ls.symbols import WorkspaceIndex
    write_files(tmp_path, dict(("m{i}.coco".format(i=i), "name{i} = 1\n".format(i=i)) for i in range(6)))
    paths = [str(tmp_path / "m{i}.coco".format(i=i)) for i in range(6)]
    size = len("name0 = 1\n")
    monkeypatch.setattr(resolve, "MAX_CACHED_SIZE", 3 * size + 1)
    files = resolve.Files(lambda path: None)
    for path in paths + paths[4:5]:
        assert files.get(path).all_uses()
    assert list(files.scopes) == [paths[3], paths[5], paths[4]] and files.scopes_size == 3 * size
    (tmp_path / "m3.coco").write_text("")
    files.get(paths[3])
    assert list(files.scopes) == [paths[5], paths[4], paths[3]] and files.scopes_size == 2 * size
    assert not files.forget(1000) and len(files.scopes) == 3
    assert files.forget(-1) and not files.scopes and files.scopes_size == 0 and not files.forget(-1)
    # (what's been read is only kept for as long as it's what's in the file)
    assert files.get(paths[0]).all_uses()

    index = WorkspaceIndex()
    assert len(index.search([str(tmp_path)], "name")) == 5
    os.remove(paths[0])
    assert len(index.search([str(tmp_path)], "name")) == 4
    assert sorted(index.cache) == paths[1:]


def test_memory_is_given_back(tmp_path):
    from coconut_ls.server import CoconutLanguageServer
    from coconut_ls.worker import WorkerClient
    write_files(tmp_path, {"a.coco": "x = 1\n"})
    server = CoconutLanguageServer(FakeConnection(), WorkerClient())
    try:
        # (nothing's been compiled yet)
        server.forget_unused()
        assert server.compiler.proc is None
        assert server.compile_for_overlay("x = 1 |> str") is not None and server.has_garbage
        server.files.get(str(tmp_path / "a.coco"))
        server.files.scopes = resolve.OrderedDict((path, cached[:3] + (0,)) for path, cached in server.files.scopes.items())
        server.forget_unused()
        assert not server.files.scopes and not server.has_garbage
        assert server.compile_for_overlay("x = 1 |> str") is not None
    finally:
        server.compiler.close()


@pytest.mark.skipif(not jedi_available(), reason="requires jedi")
def test_read_ahead(tmp_path):
    from coconut_ls import read_ahead
    from coconut_ls.intel import forget_parsed, jedi_friendly
    from coconut_ls.overlay import Overlay
    from coconut_ls.worker import release_memory
    from parso.cache import parser_cache
    root = tmp_path / "project"
    text = "from helpers import helper, other\nimport textwrap, nothing\nhelper().upper()\n"
    write_files(root, {"main.coco": text, "helpers.coco": "def helper() = 'a'\n"})
    overlay = Overlay(lambda code: compile_coconut(code)["compiled"], str(tmp_path / "mirror"))
    path = str(root / "main.coco")
    overlay.prepare(path, text, [str(root)])
    proc = read_ahead.start(path, text, [str(root)], overlay)
    assert proc.wait(timeout=300) == 0

    analyzer = Analyzer(path, text, CompiledDocument(text, compile_coconut(text)["compiled"]), [str(root)], overlay)
    analyzer.read_imports()
    assert len(list(analyzer.read_ahead())) > 1
    helpers = overlay.script_path(str(root / "helpers.coco"), [str(root)])

    def parsed():
        return set(os.path.basename(str(path)) for items in parser_cache.values() for path in items)

    assert {"helpers.py", "textwrap.py"} <= parsed() and "main.py" in parsed()
    assert not forget_parsed(1000)
    assert forget_parsed(-1, [helpers])
    release_memory()
    assert "helpers.py" in parsed() and "textwrap.py" not in parsed()
    assert "upper" in [item["label"] for item in analyzer.completions(2, len("helper().up"))]

    # only what's changed is different after an edit
    compiled, edited = (jedi_friendly(compile_coconut(code)["compiled"]).split("\n") for code in (text, "x = 1\n" + text))
    assert len(edited) == len(compiled) + 1 and len(set(edited) - set(compiled)) <= 2, set(edited) - set(compiled)


@pytest.mark.skipif(not HAS_PYFLAKES, reason="requires pyflakes")
def test_fast_checker():
    import ast
    from pyflakes import checker, messages
    from coconut_ls.compiler import fast_checker
    code = textwrap.dedent('''\
        unknown0
        from os import *
        from os import path
        import re, sys
        def f(x, y):
            from sys import path
            z = unknown1 + x
            return path, __class__, __file__
        from sys import *
        class A(unknown2):
            unknown2 = unknown2
            def g(self):
                __class__, unknown3, __module__
                try:
                    del unknown4
                except NameError as e:
                    unknown1
            [unknown5 for unknown6 in unknown7]
        def g():
            global unknown8
            unknown8 = "{} {}".format(1)
            unknown9: unknown10 = 1
        __all__ = ["f", "unknown11"]
    ''')
    for code in (code, code.replace("from os import *\n", ""), code.replace("import *", "import argv"), compile_coconut("import os\nx = [1] |> map$(str) |> list\n" + "nowhere\nnowhere")["compiled"]):
        found, expected = [
            [(type(message).__name__, message.lineno, message.col, message.message_args) for message in w.messages if not isinstance(message, messages.ImportStarUsage)]
            for w in (fast_checker(ast.parse(code)), checker.Checker(ast.parse(code)))
        ]
        assert found == expected and found


@pytest.mark.skipif(not HAS_PYFLAKES, reason="requires pyflakes")
@pytest.mark.parametrize("target", ["universal", "sys"])
def test_lint_imports_from_typing(target):
    code = textwrap.dedent('''\
        from typing import TYPE_CHECKING, cast, overload
        if TYPE_CHECKING:
            from os import PathLike
            from sys import argv
        else:
            argv = map
        @overload
        def f(x: int) -> int: ...
        @overload
        def f(x: str) -> str: ...
        def f(x) = argv(x)
        y = cast("PathLike", f(1))
        def g(): pass
        def g(): pass
    ''')
    messages = [diag["message"] for diag in compile_coconut(code, {"target": target})["diagnostics"] if diag.get("source") == "pyflakes"]
    assert messages == ["redefinition of unused 'g' from line 13"]
