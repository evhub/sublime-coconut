"""A tiny synchronous LSP client for testing the server end to end over stdio."""

import importlib.util
import json
import os
import queue
import re
import subprocess
import sys
import threading

SERVER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "coconut_language_server.py")


class LspClient(object):

    def __init__(self, root, init_options=None, cwd=None, env=None, python=None, capabilities=None, time_limit=None, cmd=None):
        self.requested = queue.Queue()  # the methods of the requests that the server has made
        # these tests are for the bundled server, even where 'coconut --lsp' is installed
        cmd = cmd or [python or sys.executable, SERVER, "--server", "bundled"]
        if time_limit is not None:
            # (how many seconds it has for finding what names are, whatever else the computer is doing)
            code = "import sys; sys.path[0] = {path!r}; from coconut_ls import resolve, semantic, server; semantic.MAX_RESOLVE_TIME = resolve.INFER_TIME = {time}; server.serve_stdio()"
            cmd = [python or sys.executable, "-c", code.format(path=os.path.dirname(SERVER), time=time_limit)]
        self.proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.next_id = 0
        self.responses = {}
        self.notifications = queue.Queue()
        self.cond = threading.Condition()
        self.reader = threading.Thread(target=self._read)
        self.reader.daemon = True
        self.reader.start()
        self.stderr_lines = []
        self.err_reader = threading.Thread(target=self._read_err)
        self.err_reader.daemon = True
        self.err_reader.start()
        self.root = root
        self.init_result = self.request("initialize", {
            "processId": os.getpid(),
            "rootUri": self.uri(root),
            "workspaceFolders": [{"uri": self.uri(root), "name": "root"}],
            "capabilities": capabilities or {},
            "initializationOptions": init_options or {},
        })
        self.notify("initialized", {})

    @staticmethod
    def uri(path):
        from coconut_ls.uris import path_to_uri
        return path_to_uri(path)

    def _read_err(self):
        for line in self.proc.stderr:
            self.stderr_lines.append(line.decode("utf-8", "replace"))

    def _read(self):
        stream = self.proc.stdout
        while True:
            headers = {}
            while True:
                line = stream.readline()
                if not line:
                    return
                line = line.decode("ascii").strip()
                if not line:
                    break
                key, value = line.split(":", 1)
                headers[key.lower()] = value.strip()
            body = stream.read(int(headers["content-length"]))
            msg = json.loads(body.decode("utf-8"))
            if "id" in msg and "method" not in msg:
                with self.cond:
                    self.responses[msg["id"]] = msg
                    self.cond.notify_all()
            elif "id" in msg:
                # server -> client request: answer with null
                self._send({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                self.requested.put(msg["method"])
            else:
                self.notifications.put(msg)

    def _send(self, msg):
        body = json.dumps(msg).encode("utf-8")
        self.proc.stdin.write(b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body)
        self.proc.stdin.flush()

    def request(self, method, params, timeout=60):
        self.next_id += 1
        msg_id = self.next_id
        self._send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params})
        with self.cond:
            ok = self.cond.wait_for(lambda: msg_id in self.responses, timeout)
        if not ok:
            raise AssertionError("timed out waiting for " + method + "\nstderr:\n" + "".join(self.stderr_lines))
        response = self.responses.pop(msg_id)
        if "error" in response:
            raise LspError(response["error"])
        return response.get("result")

    def notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def wait_notification(self, method, predicate=None, timeout=60):
        import time
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise AssertionError("timed out waiting for " + method + "\nstderr:\n" + "".join(self.stderr_lines))
            try:
                msg = self.notifications.get(timeout=remaining)
            except queue.Empty:
                continue
            if msg["method"] == method and (predicate is None or predicate(msg["params"])):
                return msg["params"]

    def open(self, path, text, version=1):
        uri = self.uri(path)
        self.notify("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": "coconut", "version": version, "text": text}})
        return uri

    def change(self, uri, text, version):
        self.notify("textDocument/didChange", {"textDocument": {"uri": uri, "version": version}, "contentChanges": [{"text": text}]})

    def diagnostics(self, uri, version=None, timeout=60):
        return self.wait_notification(
            "textDocument/publishDiagnostics",
            lambda p: p["uri"] == uri and (version is None or p.get("version") == version),
            timeout,
        )["diagnostics"]

    def close(self):
        try:
            self.request("shutdown", None, timeout=10)
            self.notify("exit", None)
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


class LspError(Exception):
    def __init__(self, error):
        super(LspError, self).__init__(error.get("message"))
        self.error = error


def make_venv(directory, packages):
    """Make a virtual environment (with no pip) with the given packages, as {name: __init__.py source}, installed
    (typed, so that the type checkers use their types); returns its site-packages directory."""
    import glob
    import venv
    venv.create(str(directory), with_pip=False, symlinks=os.name != "nt")
    site_dir, = glob.glob(os.path.join(str(directory), "lib", "*", "site-packages")) or glob.glob(os.path.join(str(directory), "Lib", "site-packages"))
    for name, source in packages.items():
        os.mkdir(os.path.join(site_dir, name))
        with open(os.path.join(site_dir, name, "__init__.py"), "w", encoding="utf-8") as f:
            f.write(source)
        with open(os.path.join(site_dir, name, "py.typed"), "w", encoding="utf-8"):
            pass
    return site_dir


def venv_python(directory):
    """The Python interpreter of the virtual environment in directory."""
    return os.path.join(str(directory), "Scripts", "python.exe") if os.name == "nt" else os.path.join(str(directory), "bin", "python")


def make_coconut_venv(directory, coconut_init=None, distribution=None, direct_url=None, pth=None):
    """Make a virtual environment (see make_venv) with a coconut package whose __init__.py is coconut_init (unless
    that's None), installed as the given distribution (unless that's None, as if it weren't installed with pip; with
    direct_url as its PEP 610 direct_url.json, if given), with a .pth file putting the directory pth on sys.path (as
    some editable installs do), and return (its Python, an environment to run that in). The environment drops
    PYTHONPATH, so that the Coconut these tests run with can't be imported."""
    site_dir = make_venv(directory, {} if coconut_init is None else {"coconut": coconut_init})
    if pth is not None:
        with open(os.path.join(site_dir, "__editable__.coconut_test.pth"), "w", encoding="utf-8") as f:
            f.write(str(pth) + "\n")
    if distribution is not None:
        dist_info = os.path.join(site_dir, distribution.replace("-", "_") + "-9.9.9.dist-info")
        os.mkdir(dist_info)
        with open(os.path.join(dist_info, "METADATA"), "w", encoding="utf-8") as f:
            f.write("Metadata-Version: 2.1\nName: " + distribution + "\nVersion: 9.9.9\n")
        if direct_url is not None:
            with open(os.path.join(dist_info, "direct_url.json"), "w", encoding="utf-8") as f:
                json.dump(direct_url, f)
    env = without_virtual_env()
    env.pop("PYTHONPATH", None)
    return venv_python(directory), env


# what the broken Coconut in the environments these tests make says when it's imported
BROKEN_COCONUT_ERROR = "This version of Coconut requires cPyparsing version >= 9"
BROKEN_COCONUT = "raise ImportError(" + repr(BROKEN_COCONUT_ERROR) + ")\n"


def without_virtual_env():
    """The environment variables for a process that isn't in an activated virtual environment."""
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    return env


def coconut_has_union():
    """Whether the installed Coconut has union (which replaced case data)."""
    try:
        from coconut.constants import reserved_vars
    except ImportError:
        return False
    return "union" in reserved_vars


def coconut_has_case_data():
    """Whether the installed Coconut has case data (from Coconut 3.3.0 until union replaced it, and deprecated since)."""
    try:
        from coconut import constants
    except ImportError:
        return False
    return hasattr(constants, "union_base_prefix") or hasattr(constants, "case_data_base_prefix")


def coconut_collects_strict_errors():
    """Whether the installed Coconut can collect all of the errors that --strict gives (after Coconut 3.4.0)."""
    try:
        from coconut.exceptions import CoconutSyntaxError
    except ImportError:
        return False
    return hasattr(CoconutSyntaxError, "other_errors")


def coconut_suggests_fixes():
    """Whether the installed Coconut's errors and warnings can suggest a replacement."""
    try:
        from coconut.exceptions import CoconutSyntaxError
    except ImportError:
        return False
    return hasattr(CoconutSyntaxError, "suggestion")


def coconut_has_project_config():
    """Whether the installed Coconut has project configuration ([tool.coconut] in pyproject.toml)."""
    return importlib.util.find_spec("coconut.project_config") is not None


def coconut_says_what_turned_on():
    """Whether the installed Coconut's messages can say where strict or pure mode was turned on."""
    try:
        from coconut.project_config import project_config_turn_off  # noqa
    except Exception:
        return False
    return True


def coconut_knows_init_files():
    """Whether the installed Coconut knows that relative imports in a package's __init__ file are exports rather than unused."""
    from coconut.compiler import Compiler
    return hasattr(Compiler, "is_init_file")


def coconut_explains_keyword_names():
    """Whether the installed Coconut explains where :matches and :match are Python code that uses a variable with that name."""
    from coconut.compiler import Compiler
    return hasattr(Compiler, "misread_matches")


def coconut_finds_all_errors():
    """Whether the installed Coconut finds every syntax error in a file, rather than only the first one."""
    from coconut.compiler import Compiler
    return hasattr(Compiler, "finds_other_errs")


def coconut_lists_redefined_builtins():
    """Whether the installed Coconut has the header list the built-ins it imports in files that redefine some of them."""
    from coconut_ls.compiler import compile_coconut
    return re.search(r"from coconut\.__coconut__ import (?![*_])", compile_coconut("\\map = 1")["compiled"] or "") is not None


def coconut_compiles(code):
    """Whether the installed Coconut can compile the given code (as a way to tell whether it has some syntax)."""
    from coconut_ls.compiler import compile_coconut
    return not any(diag["severity"] == 1 for diag in compile_coconut(code)["diagnostics"])


def coconut_has_matches_sections():
    """Whether the installed Coconut has sections like (. matches 1), which older versions take for something else."""
    from coconut_ls.compiler import compile_coconut
    return "attrgetter" not in (compile_coconut("(. matches 1)")["compiled"] or "").split("# Compiled Coconut:")[-1]
