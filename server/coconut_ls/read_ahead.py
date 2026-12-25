"""Has jedi parse what a document imports before that's needed.

The first hover or completion that needs a module has to wait for jedi to parse it, which takes seconds
for a large one. jedi also writes what it parses to disk, though, and can read that a lot faster. So this
does it in another process, which doesn't slow down the language server or take up any of its memory, and
which only has something to do the first time that something is imported, or after it's changed.
"""

import json
import os
import subprocess
import sys

from . import python_module_argv
from .worker import worker_env


def save_in_one_step():
    """Have jedi never leave a file that it's only written part of where the language server could read it."""
    import pickle
    from parso import cache

    def save(hashed_grammar, path, item, cache_path=None):
        target = str(cache._get_hashed_path(hashed_grammar, path, cache_path=cache_path))
        tmp = target + "." + str(os.getpid()) + ".tmp"
        try:
            with open(tmp, "wb") as f:
                pickle.dump(item, f, pickle.HIGHEST_PROTOCOL)
            os.replace(tmp, target)
        except OSError:
            # (such as when it's being read on Windows)
            if os.path.exists(tmp):
                os.remove(tmp)

    if not hasattr(cache, "_get_hashed_path") or not hasattr(cache, "_save_to_file_system"):
        raise RuntimeError("unknown version of parso")
    cache._save_to_file_system = save


def main():
    from .intel import Analyzer
    from .overlay import Overlay
    if hasattr(os, "nice"):
        os.nice(10)
    args = json.load(sys.stdin)
    save_in_one_step()
    overlay = Overlay(lambda text: None, args["mirror"])
    Analyzer(args["path"], args["text"], workspace_roots=args["roots"], overlay=overlay, python=args["python"]).read_imports()


def start(path, text, roots, overlay, python=None):
    """Start having jedi parse what a document imports, and get the process that does it."""
    proc = subprocess.Popen(
        # (not with -m, since the working directory, often the workspace, mustn't be on sys.path)
        python_module_argv(sys.executable, "coconut_ls.read_ahead"),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=worker_env(),
        universal_newlines=True,
        encoding="utf-8",
    )
    try:
        with proc.stdin:
            json.dump({"path": path, "text": text, "roots": roots, "mirror": overlay.base_dir, "python": python}, proc.stdin)
    except OSError:
        pass
    return proc


if __name__ == "__main__":
    main()
