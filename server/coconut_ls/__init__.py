"""Coconut language server: compiler diagnostics and Python-level code intelligence for Coconut.

Only the Coconut compiler itself (pip install coconut) is required. Code intelligence (hover,
completion, go to definition, ...) uses jedi and linting uses pyflakes; both are used from the
current environment if installed, and otherwise from the copies bundled in server/vendor
(when present, as in the VS Code extension).
"""

import os
import sys

__version__ = "0.1.0"

# the version of Coconut whose own language server ('coconut --lsp') this one does the same as, which is preferred over those of
#  older versions (has to be updated along with the changelog whenever changes are copied over from Coconut)
COCONUT_VERSION = "3.4.0-post_dev122"

# python -m <module> puts the current directory first on sys.path, so a module there with the same name as
#  the one being run (or as anything it imports, like coconut) would be imported instead; this is run with
#  python -c (which puts the current directory first on sys.path as '') to run a module like -m does but
#  without the current directory on sys.path, removing it before anything that could come from it is
#  imported (sys is built in); the same as coconut.util.python_module_argv in Coconut
_MODULE_LAUNCH_CODE = "import sys; sys.path[:1] == [''] and sys.path.pop(0); import runpy; runpy.run_module('{module}', run_name='__main__', alter_sys=True)"


def python_module_argv(python, module, python_args=()):
    """The argv that runs the given module with the given Python like "python -m <module>" would, except
    without putting the current directory (for the server, usually the workspace) on sys.path."""
    return [python] + list(python_args) + ["-c", _MODULE_LAUNCH_CODE.format(module=module)]


_VENDOR_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "vendor",
    "modern" if sys.version_info >= (3, 11) else "compat",
)
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    # appended, so packages installed in the user's environment take precedence
    sys.path.append(_VENDOR_DIR)
