"""Tests for coconut_repl.py, which starts the Coconut interpreter for VS Code's Run Cell commands."""

import json
import os
import re
import select
import subprocess
import sys
import time

import pytest

REPL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "coconut_repl.py")


def test_piped_input(tmp_path):
    ready = str(tmp_path / "ready.json")
    proc = subprocess.run(
        [sys.executable, REPL, ready, "--interact"],
        input="x = range(4) |> sum\nprint(x + 1)\n",
        capture_output=True, text=True, timeout=300, cwd=str(tmp_path),
    )
    assert "7" in proc.stdout.splitlines(), proc.stdout + proc.stderr
    info = json.loads(open(ready).read())
    assert info["at_prompt"] and info["pastes"]
    assert info["prompt_toolkit"] is False  # stdin isn't a terminal


def test_missing_coconut(tmp_path):
    ready = str(tmp_path / "ready.json")
    env = dict(os.environ, PYTHONPATH=str(tmp_path))
    (tmp_path / "coconut.py").write_text("raise ImportError('no coconut here')\n")
    proc = subprocess.run([sys.executable, REPL, ready, "--interact"], capture_output=True, text=True, timeout=60, env=env, cwd=str(tmp_path))
    assert proc.returncode == 1
    # (something named coconut is there, but importing it fails)
    error = json.loads(open(ready).read())["error"]
    assert error.startswith("Coconut is installed for " + sys.executable + " (from "), error
    assert error.endswith(" but failed to load (ImportError: no coconut here)"), error
    assert error in proc.stderr


def test_coconut_not_installed(tmp_path):
    from lsp_client import make_coconut_venv
    python, env = make_coconut_venv(tmp_path / "venv")
    ready = str(tmp_path / "ready.json")
    proc = subprocess.run([python, REPL, ready, "--interact"], capture_output=True, text=True, timeout=60, env=env, cwd=str(tmp_path))
    assert proc.returncode == 1
    error = json.loads(open(ready).read())["error"]
    assert error == "Coconut isn't installed for {exe}; install it with: {exe} -m pip install --upgrade coconut".format(exe=python)


def test_coconut_develop_fails_to_load(tmp_path):
    from lsp_client import BROKEN_COCONUT, BROKEN_COCONUT_ERROR, make_coconut_venv
    python, env = make_coconut_venv(tmp_path / "venv", coconut_init=BROKEN_COCONUT, distribution="coconut-develop")
    ready = str(tmp_path / "ready.json")
    proc = subprocess.run([python, REPL, ready, "--interact"], capture_output=True, text=True, timeout=60, env=env, cwd=str(tmp_path))
    assert proc.returncode == 1
    error = json.loads(open(ready).read())["error"]
    assert error == (
        "Coconut is installed for {exe} (coconut-develop) but failed to load (ImportError: {err}); "
        "to upgrade it: {exe} -m pip install --upgrade coconut-develop"
    ).format(exe=python, err=BROKEN_COCONUT_ERROR)


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal")
def test_bracketed_pastes(tmp_path):
    import pty

    ready = str(tmp_path / "ready.json")
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        [sys.executable, REPL, ready, "--interact"],
        stdin=slave, stdout=slave, stderr=slave, cwd=str(tmp_path), close_fds=True,
    )
    os.close(slave)
    output = []

    def read_for(seconds, until=None):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if select.select([master], [], [], 0.2)[0]:
                try:
                    output.append(os.read(master, 65536).decode("utf-8", "replace"))
                except OSError:
                    break
            text = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", "".join(output)).replace("\r", "")
            if until is not None and until in text:
                return text
        return re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", "".join(output)).replace("\r", "")

    try:
        deadline = time.time() + 300
        while not os.path.exists(ready) and time.time() < deadline:
            read_for(0.2)
        info = json.loads(open(ready).read())
        assert info["at_prompt"] and info["pastes"] and info["prompt_toolkit"], info

        def paste(code):
            os.write(master, ("\x1b[200~" + code + "\x1b[201~\r").encode("utf-8"))

        # a block with a blank line inside it runs as a whole
        paste("def f(x):\n    y = x + 1\n\n    return y * 2\nprint('result', f(1) + f(2))")
        assert "result 10" in read_for(60, until="result 10")
        # an input that doesn't compile shows its error right away, and the next one still runs
        paste("print('oops' +)\nprint(1)")
        paste("print('after', f(0))")
        text = read_for(60, until="after 2")
        assert "CoconutParseError" in text and "after 2" in text, text
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
