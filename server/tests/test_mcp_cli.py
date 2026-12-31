"""Tests for the MCP server and the command-line interface."""

import json
import importlib.util
import os
import queue
import re
import subprocess
import threading
import sys
import textwrap

import pytest

from lsp_client import coconut_finds_all_errors

SERVER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "coconut_language_server.py")

CODE = textwrap.dedent('''\
    import sys

    data Point(x, y)

    def scale(p, k) = Point(p.x * k, p.y * k)

    origin = Point(0, 0) |> scale$(k=2)
''')


UNFORMATTED = "def f( x ) = x+1\nclass A:\n\n    y=[1,2]\nprint(f(1) , A.y)\n"
FORMATTED = "def f(x) = x + 1\n\n\nclass A:\n    y = [1, 2]\n\n\nprint(f(1), A.y)\n"

needs_formatter = pytest.mark.skipif(importlib.util.find_spec("coconut.formatter") is None, reason="needs a version of Coconut with a formatter")


def formatter_has_line_length():
    """Whether Coconut's formatter takes its line length from the project's [tool.coconut] configuration."""
    try:
        from coconut.formatter import configured_line_length  # NOQA
    except ImportError:
        return False
    return True


LONG_LINE = "value = some_function(argument_number_one, argument_number_two, argument_number_three, x)\n"
LONG_LINE_SPLIT = "value = some_function(\n    argument_number_one, argument_number_two, argument_number_three, x\n)\n"


@pytest.fixture(scope="module")
def coco_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("cli") / "geo.coco"
    path.write_text(CODE)
    return str(path)


@pytest.fixture(scope="module")
def mcp():
    # stderr must be drained (or discarded): a full pipe would block the server (Windows pipes are tiny)
    proc = subprocess.Popen([sys.executable, SERVER, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, universal_newlines=True, bufsize=1)
    lines = queue.Queue()

    def reader():
        for line in proc.stdout:
            lines.put(line)

    threading.Thread(target=reader, daemon=True).start()
    state = {"id": 0}

    def call(method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            state["id"] += 1
            msg["id"] = state["id"]
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        if notify:
            return None
        response = json.loads(lines.get(timeout=120))
        assert response["id"] == state["id"]
        return response

    init = call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    call("notifications/initialized", notify=True)
    yield call
    proc.stdin.close()
    proc.wait(timeout=10)


def tool(mcp, name, **args):
    response = mcp("tools/call", {"name": name, "arguments": args})
    result = response["result"]
    return result["content"][0]["text"], result["isError"]


@needs_formatter
def test_mcp_encoding(tmp_path):
    # what an agent sends is in UTF-8, whatever encoding Python uses by default (e.g. on Windows)
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    # (\u0141 has a byte in UTF-8 that isn't anything in cp1252)
    code = "x  = '\u2192\u0141'\n"
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "coconut_format", "arguments": {"code": code}}}
    out = subprocess.run(
        [sys.executable, SERVER, "mcp"], input=json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n", env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    ).stdout
    result = json.loads(out.decode("utf-8"))["result"]
    assert not result["isError"] and "x = '\u2192\u0141'" in result["content"][0]["text"], result


def test_mcp_tools_list(mcp):
    names = [t["name"] for t in mcp("tools/list")["result"]["tools"]]
    assert names == ["coconut_check", "coconut_compile", "coconut_format", "coconut_docs", "coconut_hover",
                     "coconut_definition", "coconut_references", "coconut_symbols", "coconut_missing_cases"]


def test_mcp_check(mcp, coco_file):
    text, err = tool(mcp, "coconut_check", path=coco_file)
    assert not err
    assert "0 errors" in text and "'sys'" in text
    text, err = tool(mcp, "coconut_check", code="x = (1 +\n")
    assert "1 error" in text and ":1:5: error: unclosed" in text
    if coconut_finds_all_errors():
        text, err = tool(mcp, "coconut_check", code="x = 1 +\ny = (1\nz = 5 5\n")
        assert text.startswith("Checked 1 file: 3 errors, 0 warnings."), text
        assert [line.split(":")[1] for line in text.splitlines()[1:]] == ["1", "2", "3"], text


def test_mcp_compile(mcp):
    text, err = tool(mcp, "coconut_compile", code="x = [1, 2] |> map$(.+1) |> list\n")
    assert not err
    assert "Coconut Header" not in text and "(line in Coconut source)" not in text
    assert "x = " in text and "|>" not in text, text
    text, err = tool(mcp, "coconut_compile", code="x = (\n")
    assert err and "doesn't compile" in text


def test_mcp_docs(mcp):
    text, err = tool(mcp, "coconut_docs", query="|>")
    assert not err and "Pipes" in text
    text, err = tool(mcp, "coconut_docs", query="addpattern")
    assert "addpattern" in text
    # (all of the documentation of the one thing that was looked up, but only the start of each of several that mention something)
    text, err = tool(mcp, "coconut_docs", query="thread_map")
    assert "Coconut will pick a suitable _max\\_workers_" in text and "to see the rest" not in text, text
    text, err = tool(mcp, "coconut_docs", query="max_workers")
    assert '(look up "process_map" to see the rest)' in text, text
    text, err = tool(mcp, "coconut_docs")
    assert "`fmap`" in text
    text, err = tool(mcp, "coconut_docs", query="zzzz-nothing")
    assert err


def test_mcp_code_intelligence(mcp, coco_file):
    text, err = tool(mcp, "coconut_definition", path=coco_file, line=7, column=25)
    assert not err and ":5:5:" in text  # scale
    text, err = tool(mcp, "coconut_hover", path=coco_file, line=7, column=25)
    assert "scale" in text
    text, err = tool(mcp, "coconut_references", path=coco_file, line=5, column=5)
    assert text.count("geo.coco") == 2
    text, err = tool(mcp, "coconut_symbols", path=coco_file)
    assert "data Point" in text and "function scale" in text and "variable origin" in text
    text, err = tool(mcp, "coconut_hover", path=coco_file, line=0, column=1)
    assert err


@needs_formatter
def test_mcp_format(mcp, tmp_path):
    text, err = tool(mcp, "coconut_format", code=UNFORMATTED)
    assert not err
    assert text == FORMATTED
    text, err = tool(mcp, "coconut_format", code="x = (\n")
    assert err
    path = tmp_path / "messy.coco"
    path.write_text(UNFORMATTED)
    text, err = tool(mcp, "coconut_format", path=str(tmp_path), check=True)
    assert not err
    assert text.startswith("Would reformat 1 of 1 file.") and "messy.coco" in text, text
    assert path.read_text() == UNFORMATTED
    text, err = tool(mcp, "coconut_format", path=str(path))
    assert text.startswith("Reformatted 1 of 1 file."), text
    assert path.read_text() == FORMATTED


@pytest.mark.skipif(not formatter_has_line_length(), reason="needs a version of Coconut whose formatter has a configurable line length")
def test_mcp_format_line_length(mcp, tmp_path):
    long_path = tmp_path / "long_line.coco"
    long_path.write_text(LONG_LINE)
    # lines shorter than the default line length (90, or 120 in Coconut v3.4.0) are left alone
    text, err = tool(mcp, "coconut_format", path=str(long_path))
    assert not err and long_path.read_text() == LONG_LINE, (text, long_path.read_text())
    # but not ones as long as the line-length in the project's [tool.coconut] configuration
    (tmp_path / "pyproject.toml").write_text("[tool.coconut]\nline-length = 88\n")
    text, err = tool(mcp, "coconut_format", code=LONG_LINE, path=str(long_path))
    assert not err and text == LONG_LINE_SPLIT, text
    text, err = tool(mcp, "coconut_format", path=str(long_path))
    assert not err and long_path.read_text() == LONG_LINE_SPLIT, (text, long_path.read_text())
    # the format CLI command too
    long_path.write_text(LONG_LINE)
    code, out, err = run_cli("format", str(long_path))
    assert code == 0 and long_path.read_text() == LONG_LINE_SPLIT, (out, err)


def test_mcp_unknown(mcp):
    assert mcp("bogus/method")["error"]["code"] == -32601
    text, err = tool(mcp, "nope")
    assert err


def write_files(directory, files):
    for name, contents in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)


def run_cli(*args, **kwargs):
    proc = subprocess.run([kwargs.get("python") or sys.executable, SERVER] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=240, env=kwargs.get("env"), cwd=kwargs.get("cwd"))
    return proc.returncode, proc.stdout, proc.stderr


def test_cli_check(coco_file, tmp_path):
    code, out, err = run_cli("check", coco_file)
    assert code == 0 and "unused import 'sys'" in out
    code, out, err = run_cli("check", coco_file, "-W")
    assert code == 1
    bad = tmp_path / "bad.coco"
    bad.write_text("def f(x) =\n")
    code, out, err = run_cli("check", str(tmp_path), "--json")
    assert code == 1
    data = json.loads(out)
    assert data["files_checked"] == 1 and data["diagnostics"][0]["severity"] == "error"


def test_cli_position_commands(coco_file):
    code, out, err = run_cli("definition", coco_file, "7", "25")
    assert code == 0 and ":5:5:" in out
    code, out, err = run_cli("symbols", coco_file, "--json")
    assert [s["name"] for s in json.loads(out)] == ["Point", "scale", "origin"]
    code, out, err = run_cli("compile", coco_file, "--no-line-comments")
    assert code == 0 and "def scale(p, k):" in out
    code, out, err = run_cli("docs", "fmap")
    assert code == 0 and "fmap" in out
    code, out, err = run_cli("docs", "max_workers")
    assert code == 0 and '(look up "process_map" to see the rest)' in out, out


@needs_formatter
def test_cli_format(tmp_path):
    messy = tmp_path / "messy.coco"
    messy.write_bytes(UNFORMATTED.replace("\n", "\r\n").encode("utf-8"))
    clean = tmp_path / "clean.coco"
    clean.write_bytes(FORMATTED.encode("utf-8"))
    code, out, err = run_cli("format", "--check", str(tmp_path))
    assert code == 1
    assert "would reformat" in out and "messy.coco" in out and "clean.coco" not in out, out
    assert messy.read_bytes() == UNFORMATTED.replace("\n", "\r\n").encode("utf-8")
    code, out, err = run_cli("format", str(tmp_path))
    assert code == 0, err
    # (the file's line endings are kept)
    assert messy.read_bytes() == FORMATTED.replace("\n", "\r\n").encode("utf-8")
    assert run_cli("format", "--check", str(tmp_path))[0] == 0
    # (and its encoding, if it has a coding line)
    latin = tmp_path / "latin.coco"
    latin.write_bytes("# coding: latin-1\nx='\xe9'\n".encode("latin-1"))
    assert run_cli("format", str(latin))[0] == 0
    assert latin.read_bytes() == "# coding: latin-1\nx = '\xe9'\n".encode("latin-1")
    broken = tmp_path / "broken.coco"
    broken.write_text("x = (\n")
    code, out, err = run_cli("format", str(broken))
    assert code == 1 and "error" in err
    # and the Coconut in notebooks
    notebook = tmp_path / "notebook.ipynb"
    contents = '{"cells": [{"cell_type": "code", "source": "%s"}, {"cell_type": "code", "source": "x="}], "metadata": {"kernelspec": {"language": "coconut"}}}'
    notebook.write_text(contents % "%time x\\nx=1")
    code, out, err = run_cli("format", str(tmp_path))
    assert "formatted " + str(notebook) in out and "left cell 2 as it was" in err, (out, err)
    assert notebook.read_text() == contents % "%time x\\nx = 1"


def write_notebook(path, cells, language="coconut"):
    """Write a notebook file, given the source of each of its cells, or ("markdown", source)."""
    cells = [cell if isinstance(cell, tuple) else ("code", cell) for cell in cells]
    path.write_text(json.dumps({
        "cells": [{"cell_type": cell_type, "metadata": {}, "source": source.splitlines(True)} for cell_type, source in cells],
        "metadata": {"kernelspec": {"language": language}}, "nbformat": 4, "nbformat_minor": 5,
    }))


def places(out):
    """The places and severities that check shows, without the messages, which depend on the version of Coconut."""
    return [re.match(r"(.*?:\d+:\d+: \w+)", line).group(1) for line in out.splitlines()]


def test_cli_notebooks(tmp_path, capsys, monkeypatch):
    from coconut_ls.cli import main
    monkeypatch.chdir(tmp_path)

    def run(*args):
        code = main(list(args))
        out, err = capsys.readouterr()
        return code, out, err

    # (all of the cells count in the numbers of cells, as in the formatter)
    write_notebook(tmp_path / "a.ipynb", [
        ("markdown", "# Shapes"),
        "%matplotlib inline\ndata Circle(r)",
        "def area(shape: Circle) = 3 * shape.r ** 2",
        "import os\narea(Circle(1))",
        "%%bash\necho area",
        "%time area(nowhere)",
        "x = 1\ny = = 5",
        "z = nowhere2\nz2 = 1",
        "%prun -s cumtime -l 3 nowhere3 |> area",
        "%debug nowhere4 |> area",
    ])
    code, out, err = run("check", "a.ipynb")
    assert code == 1
    assert places(out) == [
        "a.ipynb:cell 6:1:12: warning", "a.ipynb:cell 7:2:5: error", "a.ipynb:cell 8:1:5: warning",
        "a.ipynb:cell 9:1:23: warning", "a.ipynb:cell 10:1:8: warning",
    ], out
    diag = json.loads(run("check", "a.ipynb", "--json")[1])["diagnostics"][2]
    assert (diag["file"], diag["cell"], diag["line"], diag["column"]) == ("a.ipynb", 8, 1, 5)
    # the project's configuration doesn't apply to notebooks, but options do
    (tmp_path / "pyproject.toml").write_text("[tool.coconut]\nstrict = true\n")
    write_notebook(tmp_path / "b.ipynb", ["f = lambda x: x"])
    assert run("check", "b.ipynb")[:2] == (0, "")
    assert "b.ipynb:cell 1:1:5: " in run("check", "b.ipynb", "--strict")[1]

    # the notebooks in a directory are only checked if they have Coconut in them
    write_notebook(tmp_path / "python.ipynb", ["x = = 1"], language="python")
    write_notebook(tmp_path / "magic.ipynb", ["x = 1", "%%coconut\nx |> = 2"], language="python")
    (tmp_path / "empty.ipynb").write_text("")
    code, out, err = run("check", ".", "--json")
    assert code == 1
    assert json.loads(out)["files_checked"] == 3
    assert set((os.path.basename(diag["file"]), diag["cell"]) for diag in json.loads(out)["diagnostics"] if diag["severity"] == "error") == set([("a.ipynb", 7), ("magic.ipynb", 2)])
    for name in ("python.ipynb", "empty.ipynb"):
        code, out, err = run("check", name, "-W")
        assert code == 0 and out.startswith(name + ":1:1: info: there's no Coconut code in this notebook"), out
    (tmp_path / "broken.ipynb").write_text('{"coconut": ')
    code, out, err = run("check", "broken.ipynb")
    assert code == 1 and out.startswith("broken.ipynb:1:1: error: broken.ipynb isn't a notebook, since it isn't valid JSON"), out
    assert run("symbols", "broken.ipynb")[0] == 2
    (tmp_path / "broken.ipynb").unlink()

    # the other commands
    path = str(tmp_path / "a.ipynb")
    assert run("definition", "a.ipynb", "2", "1", "--cell", "4")[:2] == (0, path + ":cell 3:1:5: def area(shape: Circle) = 3 * shape.r ** 2\n")
    code, out, err = run("references", "a.ipynb", "2", "6", "--cell", "2", "--json")
    assert json.loads(out) == [
        {"file": path, "cell": cell, "line": line, "column": column, "end_column": column + 6}
        for cell, line, column in ((2, 2, 6), (3, 1, 17), (4, 2, 6))
    ], out
    for args, message in (
        (("a.ipynb", "1", "1"), "need the number of the cell"),
        (("a.ipynb", "1", "1", "--cell", "1"), "no Coconut code in that cell"),
        (("a.ipynb", "1", "1", "--cell", "5"), "no Coconut code in that cell"),
        (("a.ipynb", "1", "1", "--cell", "2"), "isn't Coconut code"),
        (("a.ipynb", "5", "1", "--cell", "2"), "no such line"),
        (("a.coco", "1", "1"), "a.coco"),
    ):
        code, out, err = run("definition", *args)
        assert code == 2 and message in err, (args, err)
    code, out, err = run("symbols", "a.ipynb")
    assert out.splitlines()[:2] == ["cell 2:2:6: data Circle", "cell 3:1:5: function area"], out
    assert run("compile", "a.ipynb")[:2] == (1, "")
    code, out, err = run("compile", "b.ipynb")
    assert code == 0 and re.search(r"(?m)^f = lambda x: x  # ?1 \(line in cell 1\)$", out), out


def test_cli_errors(tmp_path):
    # what doesn't compile isn't replaced by something that does
    path = tmp_path / "bad.coco"
    path.write_text("x = 1\ny = = 2\n")
    code, out, err = run_cli("compile", str(path))
    assert (code, out) == (1, "") and "bad.coco:2:5: error: " in err, (out, err)
    if coconut_finds_all_errors():
        path.write_text("x = 1 +\ny = (1\nz = 5 5\n")
        code, out, err = run_cli("check", str(path))
        assert code == 1 and [line.split("bad.coco:")[1][:2] for line in out.splitlines()] == ["1:", "2:", "3:"], (out, err)
    code, out, err = run_cli("symbols", str(tmp_path / "missing.coco"))
    assert code == 2 and "missing.coco" in err and "Traceback" not in err, err


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_cli_check_notebook_types(tmp_path, checker):
    # a cell with an error in it doesn't keep the others from being type checked
    pytest.importorskip(checker)
    path = tmp_path / "typed.ipynb"
    write_notebook(path, [("markdown", "Types"), "def f(x: int) -> int = x", "y = = 1", "%time f(1)\n%time f('a')", "import asyncio\nawait asyncio.sleep(1)\nf"])
    code, out, err = run_cli("check", str(path), "--" + checker, "--json")
    diags = json.loads(out)["diagnostics"]
    assert [(diag["cell"], diag["line"], diag["source"]) for diag in diags] == [(3, 1, "coconut"), (4, 2, checker)], out + err


def test_mcp_notebook(mcp, tmp_path):
    path = tmp_path / "a.ipynb"
    write_notebook(path, [("markdown", "Adding"), "def add(x, y) = x + y", "add(1, 2)", "x = = 5"])
    write_notebook(tmp_path / "python.ipynb", ["x = = 5"], language="python")
    for checked in (path, tmp_path):
        text, err = tool(mcp, "coconut_check", path=str(checked))
        assert not err and text.startswith("Checked 1 file: 1 error, 0 warnings.") and "a.ipynb:cell 4:1:5: error: " in text, text
    text, err = tool(mcp, "coconut_check", path=str(tmp_path / "python.ipynb"))
    assert "no Coconut code" in text, text
    text, err = tool(mcp, "coconut_definition", path=str(path), cell=3, line=1, column=1)
    assert not err and text.endswith("a.ipynb:cell 2:1:5: def add(x, y) = x + y"), text
    text, err = tool(mcp, "coconut_definition", path=str(path), line=1, column=1)
    assert err and "number of the cell" in text, text
    text, err = tool(mcp, "coconut_symbols", path=str(path))
    assert text.splitlines()[0] == "cell 2:1:5: function add", text
    text, err = tool(mcp, "coconut_compile", path=str(path))
    assert err and "a.ipynb:cell 4:1:5: error" in text, text


def test_cli_accepts_stdio_flag():
    # LSP clients often launch servers with --stdio; it must start the server, not error out
    proc = subprocess.Popen([sys.executable, SERVER, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = proc.communicate(b"", timeout=30)
    assert b"unrecognized arguments" not in err


def test_cli_check_fixes_and_config(tmp_path):
    from lsp_client import coconut_has_project_config, coconut_suggests_fixes
    if not coconut_suggests_fixes() or not coconut_has_project_config():
        pytest.skip("needs a version of Coconut with suggested fixes and project configuration")
    path = tmp_path / "elsif.coco"
    path.write_text("x = 1\nif x:\n    pass\nelsif x == 2:\n    pass\n")
    code, out, err = run_cli("check", str(path), "--json")
    assert json.loads(out)["diagnostics"][0]["fix"] == {"line": 4, "column": 1, "end_line": 4, "end_column": 6, "replacement": "elif"}
    path.write_text("def total(xs):\n    acc = []\n    acc.append(sum(xs))\n    return acc\n")
    assert "mutating method" not in run_cli("check", str(path))[1]
    assert "mutating method" in run_cli("check", str(path), "--pure")[1]
    (tmp_path / "pyproject.toml").write_text("[tool.coconut]\npure = true\n")
    assert "mutating method" in run_cli("check", str(path))[1]


def test_source_encodings(tmp_path):
    from coconut_ls.uris import source_encoding
    path = tmp_path / "module.coco"
    for first_line, encoding in (
        (b"x = 1", "utf-8"), (b"# -*- coding: latin-1 -*-", "iso-8859-1"), (b"#!/usr/bin/env coconut-run\n# vim: set fileencoding=cp1252 :", "cp1252"),
        (b"\xef\xbb\xbfx = 1", "utf-8-sig"), (b"# coding: nonexistent", "utf-8"), (b"# coding: rot13", "utf-8"), (b"# coding: coconut", "utf-8"), (b"", "utf-8"),
    ):
        path.write_bytes(first_line + b"\n")
        assert source_encoding(str(path)) == encoding, first_line
    # names in files in other encodings can be found
    (tmp_path / "accents.coco").write_bytes("# coding: latin-1\ndef caf\xe9() = '\xe9'\n".encode("latin-1"))
    main = tmp_path / "main.coco"
    main.write_text("from accents import caf\xe9\ncaf\xe9()\n", encoding="utf-8")
    code, out, err = run_cli("definition", str(main), "2", "2")
    assert code == 0 and "accents.coco:2:5:" in out, out + err


def test_type_checker_failures(tmp_path, monkeypatch):
    # when a type checker fails, checking a file does too, rather than finding no problems in it
    from coconut_ls import typecheck
    from coconut_ls.cli import Engine
    path = tmp_path / "typed.coco"
    path.write_text("def f(x: int) -> int = x\n")
    results = []
    all_args = []

    def run_checker(name, args, **kwargs):
        all_args.append(args)
        return results.pop(0)
    monkeypatch.setattr(typecheck, "run_checker", run_checker)
    monkeypatch.setattr(typecheck, "mypy_available", lambda: True)
    monkeypatch.setattr(typecheck, "pyright_available", lambda: True)
    crash = ("", "error: INTERNAL ERROR -- Please try using mypy master on GitHub:\nhttps://mypy.readthedocs.io\n", 2)
    for checker, checker_results, message in (
        # (mypy crashes when another mypy writes to its cache at the same time, so it's run again without one)
        ("mypy", [crash, ("", "", 0)], None),
        ("mypy", [crash, crash], "since mypy failed with exit code 2: error: INTERNAL ERROR"),
        ("mypy", [("", "mypy: error: unrecognized arguments: --nonexistent\n", 2)], "since mypy failed with exit code 2: mypy: error: unrecognized"),
        ("pyright", [("", "Traceback:\nOSError: no node\n", 1)], "since pyright failed with exit code 1: OSError: no node"),
    ):
        results[:] = checker_results
        all_args[:] = []
        diagnostics = Engine({checker: True}, [str(tmp_path)]).check(str(path))
        assert not results, (checker, results)
        assert ["--cache-dir", os.devnull] == all_args[-1][-3:-1] or len(checker_results) == 1, all_args
        if message is None:
            assert not diagnostics, diagnostics
        else:
            assert len(diagnostics) == 1 and message in diagnostics[0]["message"] and diagnostics[0]["severity"] == 1, diagnostics


def test_cli_check_pyright(tmp_path):
    pytest.importorskip("pyright")
    path = tmp_path / "typed.coco"
    path.write_text("def f(x: int) -> str = x\n")
    code, out, err = run_cli("check", str(path), "--pyright")
    assert code == 1 and ':1:24: error: Type "int" is not assignable to return type "str"' in out, out + err


def test_cli_check_mypy(tmp_path):
    pytest.importorskip("mypy")
    path = tmp_path / "typed.coco"
    path.write_text("def f(x: int) -> str = x\n")
    code, out, err = run_cli("check", str(path), "--mypy")
    assert code == 1 and ":1:24: error: Incompatible return value type" in out, out + err


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_cli_check_project_environment(tmp_path, checker):
    from lsp_client import make_venv, without_virtual_env
    pytest.importorskip(checker)
    make_venv(tmp_path / ".venv", {"venvonlypkg": "def f() -> int:\n    return 1\n"})
    path = tmp_path / "use.coco"
    path.write_text("import venvonlypkg\nx: str = venvonlypkg.f()\n")
    code, out, err = run_cli("check", str(path), "--" + checker, env=without_virtual_env())
    # (without the project's environment, the import couldn't be resolved, so the type of f() would be unknown)
    assert code == 1 and ":2:10: error:" in out and "could not be resolved" not in out and "Cannot find" not in out, out + err


def test_cli_check_shares_pyright(tmp_path, monkeypatch, capsys):
    # checking several files only starts Pyright once, finds what checking each one by itself does, and leaves nothing running
    pytest.importorskip("pyright")
    from coconut_ls import cli, pyright_server
    (tmp_path / "shapes.coco").write_text("data Point(x: int, y: int)\nbad: str = Point(1, 2).x\n")
    (tmp_path / "uses.coco").write_text("from shapes import Point\nother: str = Point(1, 2).y\n")
    (tmp_path / "fine.coco").write_text("from shapes import Point\nfine: int = Point(1, 2).y\n")
    started = []

    class CountedServer(pyright_server.PyrightServer):
        def __init__(self, *args):
            super().__init__(*args)
            started.append(self)

    monkeypatch.setattr(pyright_server, "PyrightServer", CountedServer)
    monkeypatch.chdir(tmp_path)

    def get_errors(*paths):
        assert cli.main(["check", "--pyright"] + list(paths)) in (0, 1)
        return sorted(line for line in capsys.readouterr().out.splitlines() if ": error: " in line)

    apart = get_errors("shapes.coco") + get_errors("uses.coco") + get_errors("fine.coco")
    assert len(apart) == 2 and not started, apart
    assert get_errors("shapes.coco", "uses.coco", "fine.coco") == apart
    assert len(started) == 1 and started[0].proc.poll() is not None


@pytest.mark.parametrize("target", ["3.8", "3.14", "sys"])
@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_cli_check_forward_references(tmp_path, checker, target):
    # annotations can refer to what's defined later, and errors in them are still where they are in the source
    pytest.importorskip(checker)
    path = tmp_path / "forward.coco"
    path.write_text("""union Tree:
    data Leaf(value: int)
    data Node(left: Tree, right: Tree?)

class Engine:
    def load(self, tree: Tree, other: list[Engin]) -> Engine = self
    def other(self) -> Later[] = ()

class Later
x: str = Engine().load(Leaf(1), []).other()
""")
    code, out, err = run_cli("check", str(path), "--" + checker, "--target", target)
    errors = [line for line in out.splitlines() if ": error: " in line]
    assert code == 1 and len(errors) == 2, out + err
    assert ':6:44: error: ' in errors[0] and '"Engin" is not defined' in errors[0] and ":10:10: error: " in errors[1], out + err


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_cli_check_src_layout(tmp_path, checker):
    # a package in a project's src folder can be imported from anywhere in the project, even if it's not installed or compiled, and even
    #  if the project is in a folder of the workspace
    pytest.importorskip(checker)
    files = {
        "pyproject.toml": "[tool.coconut]\ntarget = '3.10'\n",
        "src/shapes/__init__.coco": "",
        "src/shapes/area.coco": "def area(w: int, h: int) -> int = w * h\n",
        "src/shapes/use.coco": "from shapes.area import area\nx: str = area(1, 2)\n",
        "tests/test_area.coco": "from shapes.area import area\ny: str = area(1, 2)\n",
    }
    for folder, package in (("", "shapes"), ("nested", "nested_shapes")):
        write_files(tmp_path / folder, {path.replace("shapes", package): contents.replace("shapes", package) for path, contents in files.items()})
    paths = ["src/shapes/use.coco", "tests/test_area.coco", "nested/src/nested_shapes/use.coco", "nested/tests/test_area.coco"]
    code, out, err = run_cli("check", "--" + checker, *paths, cwd=str(tmp_path))
    errors = [line for line in out.replace(os.sep, "/").splitlines() if ": error: " in line]
    assert code == 1 and [error.split(":")[:3] for error in errors] == [[path, "2", "10"] for path in paths], out + err
    assert not list(tmp_path.glob("**/*.py")), out


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_cli_check_internals(tmp_path, checker):
    # errors that mention Coconut's internals are put in terms of the Coconut code, rather than left out
    pytest.importorskip(checker)
    # (only Coconut versions that have coconut.typecheck_messages give operator sections types like
    #  _coconut_operator_section[...]; for older ones, (.+1) is a plain partial)
    pytest.importorskip("coconut.typecheck_messages")
    path = tmp_path / "sections.coco"
    path.write_text("x: int = (.+1)\n")
    code, out, err = run_cli("check", str(path), "--" + checker)
    assert code == 1 and ":1:" in out and "(. + int)" in out and "_coconut" not in out, out + err


UNION_AREA = textwrap.dedent('''\
    union Shape:
        data Circle(r: float)
        data Rect(w: float, h: float)
        with:
            @staticmethod
            def unit() = Circle(1.0)

    case def area:
        type(shape: Shape) -> float
        case(Circle(r)) = 3.14 * r**2

    unit = Shape.unit()
''')


@pytest.mark.parametrize("checker", ["pyright", "mypy"])
def test_cli_check_union(tmp_path, checker):
    # a match that doesn't handle every variant of a union, and getting a static method of a union itself (which
    #  type checkers see as the Union of its variants), are explained in terms of the union
    from lsp_client import coconut_has_union
    pytest.importorskip(checker)
    if not coconut_has_union():
        pytest.skip("needs a version of Coconut with union")
    path = tmp_path / "shapes.coco"
    path.write_text(UNION_AREA)
    code, out, err = run_cli("check", str(path), "--" + checker)
    assert code == 1, out + err
    assert ":8:1: error: not every union variant is handled (unhandled: Rect)" in out, out + err
    assert ":12:" in out and 'access "unit" through one of its variants instead' in out, out + err
    assert "_coconut" not in out and "Unhandled" not in out, out + err


def _initialize_server_info(*args):
    """Start the entry script with args, send initialize, and return (serverInfo, stderr)."""
    proc = subprocess.Popen([sys.executable, SERVER] + list(args), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"processId": None, "rootUri": None, "capabilities": {}}}).encode()
    proc.stdin.write(b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
    proc.stdin.flush()
    headers = {}
    while True:
        line = proc.stdout.readline().strip()
        if not line:
            break
        key, value = line.decode().split(":", 1)
        headers[key.lower()] = value.strip()
    response = json.loads(proc.stdout.read(int(headers["content-length"])))
    proc.kill()
    _, err = proc.communicate(timeout=30)
    return response["result"].get("serverInfo") or {}, err.decode("utf-8", "replace")


def test_runs_the_newer_server():
    try:
        import coconut.lsp.server  # noqa
        from coconut.root import VERSION
    except Exception:
        pytest.skip("the installed Coconut has no coconut --lsp")
    from coconut_ls import COCONUT_VERSION
    from coconut_ls.cli import version_key
    is_older = version_key(VERSION) < version_key(COCONUT_VERSION)
    info, err = _initialize_server_info()
    assert info.get("name") == ("coconut-language-server" if is_older else "coconut-lsp"), err
    assert ("newer than the one in Coconut " + VERSION in err) == is_older, err
    info, err = _initialize_server_info("--server", "coconut")
    assert info.get("name") == "coconut-lsp", err
    info, err = _initialize_server_info("--server", "bundled")
    assert info.get("name") == "coconut-language-server", err


def test_falls_back_to_bundled_server():
    try:
        import coconut.lsp.server  # noqa
        pytest.skip("the installed Coconut has coconut --lsp")
    except Exception:
        pass
    info, err = _initialize_server_info()
    assert info.get("name") == "coconut-language-server", err
    code, out, err = run_cli("--server", "coconut")
    assert code == 2 and "coconut --lsp isn't available for " + sys.executable + ": " in err, err


def test_cli_without_coconut(tmp_path):
    from lsp_client import make_coconut_venv
    python, env = make_coconut_venv(tmp_path / "venv")
    code, out, err = run_cli("info", python=python, env=env)
    info = json.loads(out)
    assert code == 1 and info["coconut_version"] is None and info["coconut_installed"] is False, info
    install = python + ' -m pip install --upgrade "coconut[lsp]"'
    assert err.strip() == "Coconut isn't installed for {exe}; install it with: {exe} -m pip install --upgrade coconut".format(exe=python)
    code, out, err = run_cli("--server", "coconut", python=python, env=env)
    assert code == 2 and err.strip() == "coconut --lsp isn't available for {exe}: Coconut isn't installed; to get it: {cmd}".format(exe=python, cmd=install)
    coco_file = tmp_path / "a.coco"
    coco_file.write_text("x = 1\n")
    code, out, err = run_cli("compile", str(coco_file), python=python, env=env)
    assert code == 2 and err.strip() == "Coconut isn't installed for {exe}; install it with: {exe} -m pip install --upgrade coconut".format(exe=python)


def test_cli_with_broken_coconut_develop(tmp_path):
    from lsp_client import BROKEN_COCONUT, BROKEN_COCONUT_ERROR, make_coconut_venv
    python, env = make_coconut_venv(tmp_path / "venv", coconut_init=BROKEN_COCONUT, distribution="coconut-develop")
    code, out, err = run_cli("info", python=python, env=env)
    info = json.loads(out)
    assert code == 1 and info["coconut_installed"] is True and info["coconut_distribution"] == "coconut-develop", info
    assert info["coconut_error"] == "ImportError: " + BROKEN_COCONUT_ERROR
    assert err.strip() == (
        "Coconut is installed for {exe} (coconut-develop) but failed to load (ImportError: {err}); "
        "to upgrade it: {exe} -m pip install --upgrade coconut-develop"
    ).format(exe=python, err=BROKEN_COCONUT_ERROR)
    # (Coconut's own language server needs coconut-develop[lsp], not coconut[lsp], which would replace coconut-develop)
    code, out, err = run_cli("--server", "coconut", python=python, env=env)
    assert code == 2 and err.strip() == (
        "coconut --lsp isn't available for {exe}: Coconut is installed but importing its language server failed (ImportError: {err}); "
        "to get it: {exe} -m pip install --upgrade \"coconut-develop[lsp]\""
    ).format(exe=python, err=BROKEN_COCONUT_ERROR)
    coco_file = tmp_path / "a.coco"
    coco_file.write_text("x = 1\n")
    code, out, err = run_cli("compile", str(coco_file), python=python, env=env)
    assert code == 2 and "Coconut is installed for " + python + " (coconut-develop) but failed to load" in err, err
    # (not that this version of Coconut has no formatter)
    code, out, err = run_cli("format", str(coco_file), python=python, env=env)
    assert code == 1 and "error: Coconut is installed for " + python + " (coconut-develop) but failed to load" in err, err


def test_auto_server_says_why_it_falls_back(tmp_path):
    from lsp_client import BROKEN_COCONUT, make_coconut_venv
    python, env = make_coconut_venv(tmp_path / "missing")
    proc = subprocess.run([python, SERVER], input="", stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60, env=env)
    assert "using the bundled Coconut language server with " + python + " (Coconut isn't installed)" in proc.stderr, proc.stderr
    python, env = make_coconut_venv(tmp_path / "broken", coconut_init=BROKEN_COCONUT, distribution="coconut-develop")
    proc = subprocess.run([python, SERVER], input="", stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60, env=env)
    assert "using the bundled Coconut language server with " + python + " (Coconut is installed but importing its language server failed (ImportError: " in proc.stderr, proc.stderr


def test_auto_uses_the_newer_server(monkeypatch):
    """In auto mode, Coconut's own language server is only used if it isn't older than the bundled one."""
    import types
    from coconut_ls import COCONUT_VERSION, cli
    modules = {name: types.ModuleType(name) for name in ("coconut", "coconut.root", "coconut.lsp", "coconut.lsp.server")}
    for name, module in modules.items():
        module.__path__ = []
        monkeypatch.setitem(sys.modules, name, module)
    main = modules["coconut.lsp.server"].main = lambda: None
    for version in "3.2.0-post_dev20", "3.4.0", "3.4.0-post_dev9", "3.4.0-a_dev60":
        modules["coconut.root"].VERSION = version
        errors = []
        assert cli.coconut_lsp_main(errors=errors) is None, version
        assert cli.coconut_lsp_unavailable(*errors) == ("which is newer than the one in Coconut " + version, None)
        # (unless it's asked for)
        assert cli.coconut_lsp_main(require_newer=False) is main
    for version in COCONUT_VERSION, "3.4.0-post_dev1000", "3.4.1", "3.5.0", "3.10.0", "4.0.0-a_dev1":
        modules["coconut.root"].VERSION = version
        assert cli.coconut_lsp_main() is main, version


def test_coconut_version_is_the_one_in_the_changelog():
    """The bundled server has to know which version of Coconut's it's the same as, since the newer one is what gets used."""
    from coconut_ls import COCONUT_VERSION
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "CHANGELOG.md"), encoding="utf-8") as f:
        latest = re.search(r"Coconut's own `coconut --lsp`.* from (?:`coconut-develop` )?([\w.]+) on", f.read()).group(1)
    assert latest == COCONUT_VERSION.replace("-post_dev", ".post0.dev")
