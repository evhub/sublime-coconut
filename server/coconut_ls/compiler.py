"""Compiling Coconut code and turning compiler errors/warnings into LSP diagnostics.

This module imports Coconut lazily, and is normally run inside a separate worker process
(see worker.py) so that slow compiles never block the language server, and a pathological
compile can be killed without taking the server down.
"""

import os
import re
import sys
import threading
import traceback

from .sourcemap import CompiledDocument, word_occurrences

SEVERITY_ERROR = 1
SEVERITY_WARNING = 2
SEVERITY_INFORMATION = 3
SEVERITY_HINT = 4

TAG_UNNECESSARY = 1
TAG_DEPRECATED = 2

DEFAULT_SETTINGS = {
    "target": "sys",
    "strict": False,
    "lint": True,
    "pyright": False,
    "mypy": False,
}

# Incremental parsing reuses parse results across compiles (much faster recompiles after small
# edits), so the long-lived compile worker turns it on; Coconut itself only uses it for inputs
# below this length, since it's slower for large inputs.
USE_INCREMENTAL = False
INCREMENTAL_MAX_LEN = 20480

_coconut_lock = threading.Lock()
_current_setup = None
_collected_warnings = None


def coconut_info():
    """Information about the Coconut installation available to this interpreter."""
    info = {
        "python_version": ".".join(str(v) for v in sys.version_info[:3]),
        "python_executable": sys.executable,
    }
    try:
        from coconut.api import version
        info["coconut_version"] = version("num")
    except Exception as err:
        info["coconut_version"] = None
        info["coconut_error"] = "{t}: {e}".format(t=type(err).__name__, e=err)
    try:
        import pyflakes.checker  # noqa
        import pyflakes
        info["pyflakes_version"] = getattr(pyflakes, "__version__", "unknown")
    except Exception:
        info["pyflakes_version"] = None
    return info


def _install_warning_hook():
    """Make Coconut's logger hand us warnings instead of printing them."""
    from coconut.terminal import logger

    if getattr(logger, "_coconut_ls_hooked", False):
        return

    def warn_err(warning, force=False):
        if _collected_warnings is not None:
            _collected_warnings.append(warning)

    logger.warn_err = warn_err
    logger._coconut_ls_hooked = True


def _set_incremental(code):
    try:
        from coconut.compiler.util import disable_incremental_parsing, enable_incremental_parsing
    except ImportError:
        return
    try:
        if USE_INCREMENTAL and len(code) < INCREMENTAL_MAX_LEN:
            enable_incremental_parsing()
        else:
            disable_incremental_parsing()
    except Exception:
        pass


def _setup_accepts(param):
    """Whether the installed Coconut's compiler setup takes the given option."""
    try:
        import inspect
        from coconut.compiler import Compiler
        return param in inspect.signature(Compiler.setup).parameters
    except Exception:
        return False


def _setup(settings):
    global _current_setup
    from coconut.api import setup
    # when type checking with MyPy, compile types in a form MyPy can check (as coconut --lsp does): e.g. MyPy
    #  doesn't support the infer_variance in the TypeVars that newer Coconut versions compile type parameters
    #  to below Python 3.12 (Coconut's use_mypy_types setup option, which was called infer_variance=False
    #  before; no_infer_variance is the old name of the use_mypy_types setting)
    use_mypy_types = bool(settings.get("mypy") or settings.get("use_mypy_types") or settings.get("no_infer_variance"))
    key = (str(settings.get("target") or "sys"), bool(settings.get("strict")), use_mypy_types)
    if key != _current_setup:
        kwargs = dict(target=key[0], strict=key[1], line_numbers=True, keep_lines=False, no_wrap=True, minify=False)
        if use_mypy_types:
            if _setup_accepts("use_mypy_types"):
                kwargs["use_mypy_types"] = True
            elif _setup_accepts("infer_variance"):
                kwargs["infer_variance"] = False
        setup(**kwargs)
        _current_setup = key


def make_range(start_line, start_col, end_line, end_col):
    return {
        "start": {"line": max(start_line, 0), "character": max(start_col, 0)},
        "end": {"line": max(end_line, 0), "character": max(end_col, 0)},
    }


def _error_range(err, source_lines):
    """Compute an LSP range for a CoconutSyntaxError (or subclass)."""
    args = list(getattr(err, "args", ())) + [None] * 7
    _, snippet, point, ln, _, endpoint, _ = args[:7]
    if not ln:
        return make_range(0, 0, 0, len(source_lines[0]) if source_lines else 0)
    line = min(int(ln) - 1, max(len(source_lines) - 1, 0))
    doc_line = source_lines[line] if source_lines else ""
    snippet = snippet or ""
    snippet_lines = snippet.splitlines() or [""]
    start_col = point if isinstance(point, int) else 0

    # the snippet may have been reformatted; re-anchor columns on the real document line
    first = snippet_lines[0]
    offset = 0
    if first and first != doc_line:
        idx = doc_line.find(first.strip())
        if idx >= 0:
            offset = idx - (len(first) - len(first.lstrip()))
    start_col = start_col + offset

    end_line, end_col = line, None
    if isinstance(endpoint, int) and endpoint > (point or 0):
        before = snippet[:endpoint]
        newlines = before.count("\n")
        if newlines:
            end_line = min(line + newlines, len(source_lines) - 1)
            end_col = len(before) - before.rfind("\n") - 1
        else:
            end_col = endpoint + offset
    start_col = max(0, min(start_col, len(doc_line)))
    if end_col is None or (end_line == line and end_col <= start_col):
        # highlight the token at the error location (or the last char of the line)
        m = re.match(r"\w+|\S", doc_line[start_col:])
        if m:
            end_col = start_col + len(m.group(0))
        elif doc_line.rstrip():
            end_col = len(doc_line.rstrip())
            start_col = max(end_col - 1, 0)
        else:
            end_col = start_col
    end_line_text = source_lines[end_line] if 0 <= end_line < len(source_lines) else ""
    if end_line != line:
        end_col = min(end_col, len(end_line_text))
    return make_range(line, start_col, end_line, end_col)


def _error_message(err):
    args = list(getattr(err, "args", ())) + [None] * 5
    message = args[0] if isinstance(args[0], str) else str(err)
    # some errors embed a rendered snippet of the code; keep just the message itself
    message = message.split("\n", 1)[0]
    message = re.sub(r"\s*\(line \d+(?: in [^)]*)?\)\s*$", "", message)
    extra = args[4]
    if extra and str(extra) not in message:
        message += " (" + str(extra) + ")"
    return message


def _reanchor_on_quoted_name(diag, source_lines):
    """For messages like "found unused import 'os'", point the range at the name itself."""
    m = re.search(r"(?:unused import|undefined name|unused variable) '([\w.]+)'", diag["message"])
    if not m:
        return
    rng = diag["range"]
    line = rng["start"]["line"]
    if not 0 <= line < len(source_lines):
        return
    name = m.group(1).split(".")[-1]
    occ = word_occurrences(source_lines[line], name)
    if occ and not any(rng["start"]["character"] <= c < rng["end"]["character"] for c in occ):
        start = min(occ, key=lambda c: abs(c - rng["start"]["character"]))
        diag["range"] = make_range(line, start, line, start + len(name))
    if "unused" in m.group(0):
        diag["tags"] = [TAG_UNNECESSARY]


def _err_to_diagnostic(err, source_lines, severity):
    from coconut.exceptions import CoconutSyntaxError
    name = type(err).__name__
    diag = {
        "severity": severity,
        "source": "coconut",
        "code": name,
        "message": _error_message(err) if isinstance(err, CoconutSyntaxError) else str(err),
    }
    if isinstance(err, CoconutSyntaxError):
        diag["range"] = _error_range(err, source_lines)
    else:
        diag["range"] = make_range(0, 0, 0, len(source_lines[0]) if source_lines else 0)
    _reanchor_on_quoted_name(diag, source_lines)
    if "deprecated" in diag["message"].lower():
        diag["tags"] = [TAG_DEPRECATED]
    if "NOQA" in diag["message"]:
        diag["data"] = {"noqa": True}
    return diag


def compile_coconut(code, settings=None):
    """Compile code; returns {"compiled": str or None, "diagnostics": [...], "info": {...}}."""
    global _collected_warnings
    settings = dict(DEFAULT_SETTINGS, **(settings or {}))
    source_lines = code.splitlines()
    diagnostics = []
    compiled = None
    try:
        from coconut.api import parse
        from coconut.exceptions import CoconutException, CoconutStyleError
    except Exception as err:
        return {
            "compiled": None,
            "diagnostics": [],
            "fatal": "Coconut is not installed for {exe} ({t}: {e}); install it with: {exe} -m pip install coconut".format(
                exe=sys.executable, t=type(err).__name__, e=err,
            ),
        }

    with _coconut_lock:
        _install_warning_hook()
        warnings = _collected_warnings = []
        try:
            try:
                _setup(settings)
                _set_incremental(code)
                compiled = parse(code, "sys")
            except CoconutStyleError as err:
                # in strict mode, report the style error as a warning and still compile normally
                diagnostics.append(_err_to_diagnostic(err, source_lines, SEVERITY_WARNING))
                _setup(dict(settings, strict=False))
                try:
                    compiled = parse(code, "sys")
                finally:
                    _setup(settings)
        except CoconutException as err:
            diagnostics.append(_err_to_diagnostic(err, source_lines, SEVERITY_ERROR))
        except RecursionError:
            diagnostics.append({
                "range": make_range(0, 0, 0, 0), "severity": SEVERITY_ERROR, "source": "coconut",
                "message": "maximum recursion depth exceeded while compiling (expression nested too deeply?)",
            })
        except Exception as err:
            diagnostics.append({
                "range": make_range(0, 0, 0, 0), "severity": SEVERITY_ERROR, "source": "coconut",
                "message": "internal Coconut compiler error: {t}: {e}".format(t=type(err).__name__, e=err),
            })
            traceback.print_exc(file=sys.stderr)
        finally:
            _collected_warnings = None

    seen = set()
    exported = None
    for warning in warnings:
        diag = _err_to_diagnostic(warning, source_lines, SEVERITY_WARNING)
        unused = re.search(r"found unused import '([\w.]+)'", diag["message"])
        if unused:
            # older versions of Coconut also report explicit re-exports as unused
            line = diag["range"]["start"]["line"]
            name = unused.group(1).split(".")[-1]
            if exported is None:
                exported = _all_names(compiled)
            if name in exported or (0 <= line < len(source_lines) and _is_reexport(name, source_lines[line])):
                continue
        key = (diag["message"], diag["range"]["start"]["line"])
        if key not in seen:
            seen.add(key)
            diagnostics.append(diag)

    if compiled is not None and settings.get("lint", True):
        try:
            covered = set()
            for diag in diagnostics:
                for name in re.findall(r"'([\w.]+)'", diag["message"]):
                    covered.add((diag["range"]["start"]["line"], name.split(".")[-1]))
            for diag in lint_compiled(code, compiled):
                names = re.findall(r"'([\w.]+)'", diag["message"])
                line = diag["range"]["start"]["line"]
                if diag["code"] in ("UndefinedName", "UnusedImport") and any((line, n.split(".")[-1]) in covered for n in names):
                    continue
                diagnostics.append(diag)
        except Exception:
            traceback.print_exc(file=sys.stderr)

    return {"compiled": compiled, "diagnostics": diagnostics}


def coconut_has_formatter():
    """Whether the installed Coconut has a formatter, worked out without importing Coconut (which only the worker does)."""
    try:
        import importlib.util
        spec = importlib.util.find_spec("coconut")
    except (ImportError, ValueError):
        return False
    return any(os.path.isfile(os.path.join(loc, "formatter.py")) for loc in (spec and spec.submodule_search_locations) or ())


def coconut_has_range_formatter():
    """Whether the installed Coconut's formatter can format just some lines (format_code's line_ranges), worked out
    without importing Coconut (which only the worker does)."""
    try:
        import importlib.util
        spec = importlib.util.find_spec("coconut")
    except (ImportError, ValueError):
        return False
    for loc in (spec and spec.submodule_search_locations) or ():
        try:
            with open(os.path.join(loc, "formatter.py"), encoding="utf-8") as formatter_file:
                if "def mark_line_ranges(" in formatter_file.read():
                    return True
        except (OSError, UnicodeDecodeError):
            pass
    return False


def format_document(code, path=None, line_ranges=None):
    """Format code with Coconut's formatter (splitting lines as long as the line-length in the project configuration
    of the file at path, if any, in versions of Coconut that support it), or only the statements on line_ranges
    ((first, last) pairs of line numbers, counting from 1) if given; returns {"formatted": str, "warnings": [str]}
    or {"error": message}."""
    try:
        from coconut.formatter import format_code
        from coconut.exceptions import CoconutException
        from coconut.terminal import logger
    except ImportError:
        return {"error": "this version of Coconut doesn't have a formatter (upgrade Coconut to format Coconut code)"}
    try:
        from coconut.formatter import configured_line_length
    except ImportError:
        configured_line_length = None
    config_warnings = []
    kwargs = {}
    if line_ranges is not None:
        import inspect
        if "line_ranges" not in inspect.signature(format_code).parameters:
            return {"error": "this version of Coconut can't format part of a file (upgrade Coconut to format a selection)"}
        kwargs["line_ranges"] = [tuple(line_range) for line_range in line_ranges]
    if path and configured_line_length is not None:
        try:
            line_length = configured_line_length(path)
        except CoconutException as err:
            config_warnings.append("ignoring invalid project configuration: " + str(err).split("\n", 1)[0])
        else:
            if line_length is not None:
                kwargs["line_length"] = line_length
    with _coconut_lock:
        # (the formatter collects the warnings from the compiles it does itself, which the hook
        #  from _install_warning_hook would take instead, so it's removed while formatting)
        hook = logger.__dict__.pop("warn_err", None)
        try:
            with logger.collect_warnings() as warnings:
                formatted = format_code(code, **kwargs)
        except CoconutException as err:
            return {"error": str(err).split("\n", 1)[0]}
        finally:
            if hook is not None:
                logger.warn_err = hook
    return {"formatted": formatted, "warnings": config_warnings + [str(warning).split("\n", 1)[0] for warning in warnings]}


# -----------------------------------------------------------------------------------------------------------------------
# PYFLAKES LINTING OF COMPILED CODE
# -----------------------------------------------------------------------------------------------------------------------

_star_import_names = None


def _coconut_star_names():
    global _star_import_names
    if _star_import_names is None:
        try:
            import coconut.__coconut__ as header_module
            names = getattr(header_module, "__all__", None)
            if names is None:
                names = [n for n in dir(header_module) if not n.startswith("_")]
            _star_import_names = list(names)
        except Exception:
            _star_import_names = []
    return _star_import_names


STAR_IMPORT_RE = re.compile(r"^from coconut\.__coconut__ import \*\s*$", re.MULTILINE)

# pyflakes message classes we never report, since they're artifacts of compilation
IGNORED_PYFLAKES = (
    "ImportStarUsed", "ImportStarUsage", "ImportStarNotPermitted", "FutureFeatureNotDefined",
    "LateFutureImport", "ReturnOutsideFunction", "YieldOutsideFunction",
)

PYFLAKES_SEVERITY = {
    "UndefinedName": SEVERITY_WARNING,
    "UndefinedLocal": SEVERITY_WARNING,
    "UndefinedExport": SEVERITY_WARNING,
    "UnusedImport": SEVERITY_HINT,
    "UnusedVariable": SEVERITY_HINT,
    "UnusedAnnotation": SEVERITY_HINT,
    "RedefinedWhileUnused": SEVERITY_INFORMATION,
    "ImportShadowedByLoopVar": SEVERITY_INFORMATION,
}


def _map_line_ref(doc, compiled_lineno):
    idx = compiled_lineno - 1
    src = doc.line_map[idx] if 0 <= idx < len(doc.line_map) else None
    return "line " + str(src + 1) if src is not None else "line " + str(compiled_lineno) + " of the compiled code"


def _is_reexport(name, src_line):
    """Whether src_line imports name as an explicit re-export, like 'from a import b as b' (PEP 484)."""
    return re.search(r"(?<![\w.])" + re.escape(name) + r"\s+as\s+" + re.escape(name) + r"\b", src_line) is not None


def _all_names(compiled):
    """The names listed in the module-level __all__ of the compiled code, which count as used."""
    names = set()
    if compiled is None:
        return names
    import ast
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(compiled)
    except SyntaxError:
        return names
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            targets, value = stmt.targets, stmt.value
        elif isinstance(stmt, (ast.AugAssign, ast.AnnAssign)):
            targets, value = [stmt.target], stmt.value
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets) and isinstance(value, (ast.List, ast.Tuple)):
            for elt in value.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    names.add(elt.value)
    return names


def lint_compiled(source, compiled):
    """Run pyflakes (if available) over the compiled Python and map its messages back to source."""
    try:
        from pyflakes import checker
    except Exception:
        return []
    import ast

    # make the header's star import explicit so pyflakes can detect undefined names
    names = _coconut_star_names()
    explicit = "from coconut.__coconut__ import " + ", ".join(names) if names else "pass"
    checked = STAR_IMPORT_RE.sub(lambda m: explicit, compiled, count=1)
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # e.g. SyntaxWarnings for escapes in the compiled code
            tree = ast.parse(checked)
    except SyntaxError:
        return []
    w = checker.Checker(tree, filename="<coconut>")
    doc = CompiledDocument(source, compiled)
    diagnostics = []
    seen = set()
    for message in w.messages:
        kind = type(message).__name__
        if kind in IGNORED_PYFLAKES:
            continue
        line = message.lineno - 1
        src = doc.line_map[line] if 0 <= line < len(doc.line_map) else None
        if src is None:
            continue
        args = [a for a in getattr(message, "message_args", ()) if isinstance(a, str)]
        if any("_coconut" in a for a in args):
            continue
        text = message.message % message.message_args
        name = args[0] if args else None
        if kind == "UnusedImport" and name:
            # 'a.b.c' imported but unused -> highlight the last component
            name = name.split(" as ")[-1].split(".")[-1]
        src_line = doc.source_line(src)
        if name and not word_occurrences(src_line, name):
            # name doesn't appear in the source line: compiler-generated, so don't report it
            continue
        if kind == "UnusedImport" and name and _is_reexport(name, src_line):
            continue
        if kind == "RedefinedWhileUnused" and (
            re.search(r"\b(addpattern|match|case)\b", src_line)
            or (name and name.startswith("__") and name.endswith("__"))  # e.g. data types' generated methods
        ):
            continue
        if re.search(r"#.*\bnoqa\b", src_line, re.IGNORECASE):
            continue
        # pyflakes refers to other lines of the compiled code; translate them to source lines
        text = re.sub(
            r"\bline (\d+)\b",
            lambda m: _map_line_ref(doc, int(m.group(1))),
            text,
        )
        mapped = doc.compiled_to_source(line, getattr(message, "col", None), word=name)
        if mapped is None:
            continue
        sline, scol, ecol = mapped
        key = (kind, sline, scol, text)
        if key in seen:
            continue
        seen.add(key)
        diag = {
            "range": make_range(sline, scol, sline, ecol),
            "severity": PYFLAKES_SEVERITY.get(kind, SEVERITY_WARNING),
            "source": "pyflakes",
            "code": kind,
            "message": text,
        }
        if kind in ("UnusedImport", "UnusedVariable", "UnusedAnnotation"):
            diag["tags"] = [TAG_UNNECESSARY]
        diagnostics.append(diag)
    return diagnostics


# -----------------------------------------------------------------------------------------------------------------------
# ERROR-TOLERANT ANALYSIS
# -----------------------------------------------------------------------------------------------------------------------

def first_error_line(diagnostics):
    lines = [d["range"]["start"]["line"] for d in diagnostics if d.get("severity") == SEVERITY_ERROR and d.get("source") == "coconut"]
    return min(lines) if lines else None


def repair_source(text, line):
    """Neutralize source line `line` so that the rest of the file can compile for analysis.

    The line is replaced (keeping the line count) by 'pass', or by 'if True:' if it opens an
    indented block, so that the block's body stays syntactically valid."""
    lines = text.split("\n")
    if not 0 <= line < len(lines):
        return None
    current = lines[line]
    indent = current[:len(current) - len(current.lstrip())]
    next_indent = None
    for following in lines[line + 1:]:
        if following.strip() and not following.strip().startswith("#"):
            next_indent = len(following) - len(following.lstrip())
            break
    if next_indent is not None and next_indent > len(indent):
        replacement = indent + "if True:"
    else:
        replacement = indent + "pass"
    if replacement == current:
        return None
    lines[line] = replacement
    return "\n".join(lines)
