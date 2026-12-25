"""Command-line interface: the language server, plus one-shot commands for scripts, CI, and AI agents.

    coconut-language-server                      # run the language server over stdio (default)
    coconut-language-server check src/ a.coco    # report errors/warnings (exit code 1 on errors)
    coconut-language-server compile a.coco       # print the compiled Python
    coconut-language-server hover a.coco 12 5    # type/doc info at line 12, column 5 (1-based)
    coconut-language-server definition a.coco 12 5
    coconut-language-server references a.coco 12 5
    coconut-language-server implementations a.coco 12 5
    coconut-language-server symbols a.coco       # outline of a file
    coconut-language-server missing-cases src/   # what case defs and match blocks don't handle, and the cases to add
    coconut-language-server docs "|>"            # Coconut documentation for a built-in/keyword/operator
    coconut-language-server format src/ a.coco   # format files in place (--check: just list what would change)
    coconut-language-server mcp                  # run as an MCP server (for AI agents)

Lines and columns on the command line are 1-based; JSON output (--json) uses 1-based lines and
columns too, so results can be fed straight back into these commands.
"""

import argparse
import io
import json
import os
import re
import sys

from . import COCONUT_VERSION, __version__
from .symbols import COCONUT_EXTENSIONS, NOTEBOOK_EXTENSION, iter_coconut_files
from .uris import source_encoding

SEVERITY_NAMES = {1: "error", 2: "warning", 3: "info", 4: "hint"}


def read_file(path):
    if path.endswith(NOTEBOOK_EXTENSION):
        raise RuntimeError("only the 'format' command works on notebooks (" + path + ")")
    with io.open(path, encoding=source_encoding(path)) as f:
        return f.read()


def collect_files(paths, notebooks=False):
    exts = COCONUT_EXTENSIONS + ((NOTEBOOK_EXTENSION,) if notebooks else ())
    files = []
    for path in paths:
        if os.path.isdir(path):
            files.extend(sorted(iter_coconut_files(path, max_files=100000, exts=exts)))
        else:
            files.append(path)
    return files


def format_files(paths, check=False):
    """Format the Coconut files and notebooks in paths in place (or, if check, only work out which would change).

    Returns a list of (path, status, info), where status is "formatted", "unchanged", or "error", and info is
    the formatter's warnings, or the error message."""
    from .compiler import format_document, format_notebook_document
    results = []
    for path in collect_files(paths, notebooks=True):
        is_notebook = path.endswith(NOTEBOOK_EXTENSION)
        encoding = "utf-8" if is_notebook else source_encoding(path)
        with io.open(path, encoding=encoding, newline="") as f:
            text = f.read()
        result = (format_notebook_document if is_notebook else format_document)(text, path)
        if "error" in result:
            results.append((path, "error", result["error"]))
        elif result["formatted"] == text:
            results.append((path, "unchanged", result["warnings"]))
        else:
            if not check:
                with io.open(path, "w", encoding=encoding, newline="") as f:
                    f.write(result["formatted"])
            results.append((path, "formatted", result["warnings"]))
    return results


class Engine(object):
    """Compiles and analyzes files in-process (shared by the CLI and the MCP server)."""

    def __init__(self, settings=None, roots=None):
        from .worker import InProcessCompiler
        self.settings = settings or {}
        self.compiler = InProcessCompiler()
        self.roots = roots or [os.getcwd()]
        self.cache = {}
        from .intel import coconut_source_for
        from .overlay import Overlay
        from .resolve import Files
        self.files = Files(coconut_source_for)
        self.overlay = Overlay(lambda text: self.compiler.call("compile", {"code": text, "settings": dict(self.settings, lint=False)}).get("compiled"))

    def compile(self, path, text=None):
        from .sourcemap import CompiledDocument
        path = os.path.abspath(path)
        if text is None:
            text = read_file(path)
        # only explicitly passed options are in self.settings, so they all take precedence
        settings, config_diagnostics = self.compiler.call("project_settings", {"settings": self.settings, "path": path, "explicit": sorted(self.settings)})
        key = (path, text, json.dumps(settings, sort_keys=True))
        if key not in self.cache:
            from .compiler import first_error_line, repair_source
            result = self.compiler.call("compile", {"code": text, "settings": settings})
            if config_diagnostics:
                result = dict(result, diagnostics=config_diagnostics + result.get("diagnostics", []))
            good = CompiledDocument(text, result["compiled"]) if result.get("compiled") is not None else None
            repaired, diags = text, result.get("diagnostics", [])
            for _ in range(3):
                if good is not None or result.get("fatal"):
                    break
                line = first_error_line(diags)
                repaired = repair_source(repaired, line) if line is not None else None
                if repaired is None:
                    break
                attempt = self.compiler.call("compile", {"code": repaired, "settings": dict(settings, lint=False)})
                diags = attempt.get("diagnostics", [])
                if attempt.get("compiled") is not None:
                    good = CompiledDocument(repaired, attempt["compiled"])
            self.cache[key] = (result, good)
        return self.cache[key]

    def analyzer(self, path, text=None, wait=True):
        """An Analyzer for a file, compiling it first (or only once it needs the compiled code, if not wait)."""
        from .intel import Analyzer, jedi_available
        path = os.path.abspath(path)
        if text is None:
            text = read_file(path)

        def compiled():
            result, good = self.compile(path, text)
            if jedi_available():
                try:
                    self.overlay.prepare(path, text, self.roots)
                except Exception:
                    pass
            return good

        good = compiled() if wait else None
        return Analyzer(path, text, good, self.roots, self.overlay, files=self.files, wait_for_compile=compiled)

    def check(self, path, text=None):
        result, good = self.compile(path, text)
        if result.get("fatal"):
            raise RuntimeError(result["fatal"])
        diagnostics = list(result.get("diagnostics", []))
        if result.get("compiled") is not None:
            from .typecheck import checker_setting, pyright_available, run_pyright, mypy_available, run_mypy
            for checker, available, run in (("pyright", pyright_available, run_pyright), ("mypy", mypy_available, run_mypy)):
                if not checker_setting(self.settings, checker, available):
                    continue
                if text is None:
                    text = read_file(path)
                diagnostics += run(os.path.abspath(path), text, result["compiled"], self.overlay, self.roots)
        return diagnostics


def diag_to_json(path, diag):
    start, end = diag["range"]["start"], diag["range"]["end"]
    result = {
        "file": path,
        "line": start["line"] + 1,
        "column": start["character"] + 1,
        "end_line": end["line"] + 1,
        "end_column": end["character"] + 1,
        "severity": SEVERITY_NAMES.get(diag.get("severity"), "error"),
        "source": diag.get("source", "coconut"),
        "code": diag.get("code"),
        "message": diag.get("message", ""),
    }
    # (the replacement that the compiler suggests)
    fix = (diag.get("data") or {}).get("fix")
    if fix:
        fix_start, fix_end = fix["range"]["start"], fix["range"]["end"]
        result["fix"] = {
            "line": fix_start["line"] + 1,
            "column": fix_start["character"] + 1,
            "end_line": fix_end["line"] + 1,
            "end_column": fix_end["character"] + 1,
            "replacement": fix["newText"],
        }
    return result


def find_missing_cases(engine, paths):
    """Get the match blocks and case defs in some files or directories that don't handle everything they could be given, as dicts with
    1-based positions."""
    for path in collect_files(paths):
        for title, lines, edits in engine.analyzer(path, wait=False).missing_cases():
            line = min(first for first, _ in lines)
            text = read_file(path).split("\n")[line]
            yield {
                "file": path,
                "line": line + 1,
                "column": len(text) - len(text.lstrip()) + 1,
                "message": title.replace("Add the ", "", 1),
                "edits": [{"line": edit[0] + 1, "column": edit[1] + 1, "text": edit[4]} for edit in edits],
            }


def format_missing_cases(found, path):
    """Describe a result of find_missing_cases, given what to call the file."""
    edits = ["(to add before line {line})\n{text}".format(**edit) if edit["column"] == 1 else "(to add at the end of line {line}){text}\n".format(**edit) for edit in found["edits"]]
    return "{p}:{line}:{column}: {message} ".format(p=path, **found) + "".join(edits)


def loc_to_json(loc):
    path, line, start, end = loc
    return {"file": path, "line": line + 1, "column": start + 1, "end_column": end + 1}


def format_loc(loc, with_text=True):
    path, line, start, end = loc
    text = ""
    if with_text:
        try:
            text = read_file(path).splitlines()[line].strip()
        except Exception:
            text = ""
    return "{p}:{l}:{c}{t}".format(p=path, l=line + 1, c=start + 1, t=(": " + text) if text else "")


def make_parser():
    parser = argparse.ArgumentParser(
        prog="coconut-language-server",
        description="Coconut language server and code-intelligence CLI.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n\n", 1)[1],
    )
    parser.add_argument("--version", action="version", version="coconut-language-server " + __version__)
    parser.add_argument(
        "--server", choices=("auto", "coconut", "bundled"), default=os.environ.get("COCONUT_LS_SERVER") or "auto",
        help="which language server to run: Coconut's own ('coconut --lsp', from coconut[lsp]), this bundled one, "
        "or auto (the default): Coconut's own when the installed Coconut has one that's at least as new as the bundled "
        "one (which is from Coconut " + COCONUT_VERSION + "), else the bundled one",
    )
    sub = parser.add_subparsers(dest="command")

    def common(p, json_flag=True):
        p.add_argument("--target", default=None, help="Python version to target (default: sys)")
        p.add_argument("--strict", action="store_true", help="enable Coconut's --strict style checks")
        p.add_argument("--pure", action="store_true", help="enable Coconut's --pure functional-purity checks")
        p.add_argument("--no-lint", action="store_true", help="don't run pyflakes on the compiled code")
        if json_flag == "check":
            p.add_argument("--pyright", action="store_true", help="also type-check the compiled code with Pyright")
            p.add_argument("--mypy", action="store_true", help="also type-check the compiled code with mypy")
        if json_flag:
            p.add_argument("--json", action="store_true", help="output JSON")

    sub.add_parser("serve", help="run the language server over stdio (the default)")
    p = sub.add_parser("check", help="report compiler errors/warnings and lint results")
    p.add_argument("paths", nargs="+", help="Coconut files or directories")
    p.add_argument("--warnings-as-errors", "-W", action="store_true", help="exit with code 1 on warnings too")
    common(p, json_flag="check")
    p = sub.add_parser("compile", help="print the compiled Python for a file")
    p.add_argument("file")
    p.add_argument("--no-line-comments", action="store_true", help="strip the '#N (line in Coconut source)' comments")
    common(p, json_flag=False)
    for name, help_text in (
        ("hover", "show type/documentation information at a position"),
        ("definition", "find where the symbol at a position is defined"),
        ("references", "find references to the symbol at a position (in the Coconut and Python files under the current directory)"),
        ("implementations", "find the classes that inherit from the class at a position, or the methods that override the one at it"),
        ("complete", "list completions at a position"),
        ("signature", "show the signature of the call at a position"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("file")
        p.add_argument("line", type=int, help="1-based line")
        p.add_argument("column", type=int, help="1-based column")
        common(p)
    p = sub.add_parser("symbols", help="list the symbols defined in a file")
    p.add_argument("file")
    common(p)
    p = sub.add_parser("missing-cases", help="list the case defs and match blocks that don't handle everything that they could be given, with the cases to add")
    p.add_argument("paths", nargs="+", help="Coconut files or directories")
    p.add_argument("--json", action="store_true", help="output JSON")
    p = sub.add_parser("docs", help="look up Coconut documentation for a built-in, keyword, or operator")
    p.add_argument("query", nargs="?", default=None)
    p.add_argument("--list", action="store_true", help="list all documented names")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("format", help="format Coconut files in place (needs a Coconut with a formatter)")
    p.add_argument("paths", nargs="+", help="Coconut files, notebooks, or directories")
    p.add_argument("--check", action="store_true", help="don't write anything; list the files that would change (exit code 1 if any)")
    sub.add_parser("mcp", help="run as a Model Context Protocol server over stdio")
    sub.add_parser("info", help="show the Coconut/Python/jedi/pyflakes versions in use")
    return parser


def settings_from(args):
    settings = {}
    if getattr(args, "target", None):
        settings["target"] = args.target
    if getattr(args, "strict", False):
        settings["strict"] = True
    if getattr(args, "pure", False):
        settings["pure"] = True
    if getattr(args, "no_lint", False):
        settings["lint"] = False
    if getattr(args, "pyright", False):
        settings["pyright"] = True
    if getattr(args, "mypy", False):
        settings["mypy"] = True
    return settings


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # flags that LSP clients commonly pass when launching a server over stdio
    argv = [a for a in argv if a not in ("--stdio", "--lsp") and not a.startswith("--clientProcessId")]
    parser = make_parser()
    args = parser.parse_args(argv)
    command = args.command or "serve"

    if command == "serve":
        return serve(args.server)
    if command == "mcp":
        from .mcp import serve_mcp
        return serve_mcp()
    if command == "info":
        from .compiler import coconut_info, coconut_unavailable_message
        from .intel import jedi_available
        info = coconut_info()
        info["jedi"] = jedi_available()
        info["server_version"] = __version__
        print(json.dumps(info, indent=2))
        if not info.get("coconut_version"):
            print(coconut_unavailable_message(info), file=sys.stderr)
            return 1
        return 0
    if command == "docs":
        return docs_command(args)
    if command == "format":
        return format_command(args)

    engine = Engine(settings_from(args))
    try:
        if command == "check":
            return check_command(engine, args)
        if command == "missing-cases":
            return missing_cases_command(engine, args)
        if command == "compile":
            result, good = engine.compile(args.file)
            if result.get("fatal"):
                print(result["fatal"], file=sys.stderr)
                return 2
            if good is None:
                for diag in result["diagnostics"]:
                    print(format_diag(args.file, diag), file=sys.stderr)
                return 1
            code = good.compiled
            if args.no_line_comments:
                from .sourcemap import strip_line_comment
                code = "\n".join(strip_line_comment(l) for l in code.splitlines()) + "\n"
            sys.stdout.write(code)
            return 0
        return position_command(engine, command, args)
    except RuntimeError as err:
        print(str(err), file=sys.stderr)
        return 2


class OlderServer(Exception):
    """What makes Coconut's own language server unavailable if it's older than the bundled one."""


def version_key(version):
    """What to compare versions of Coconut by, which look like 3.4.0, 3.4.0-post_dev50 (after 3.4.0), or 4.0.0-a_dev1 (before 4.0.0)."""
    release, stage, develop = re.match(r"([\d.]+)(?:-(a|post)_dev(\d+))?", version).groups()
    return [int(part) for part in release.strip(".").split(".")], {"a": -1, None: 0, "post": 1}[stage], int(develop or 0)


def coconut_lsp_main(require_newer=True, errors=None):
    """Coconut's own language server entry point ('coconut --lsp'), or None if unavailable (then appending the
    exception that made it unavailable to errors, if given).

    With require_newer, it only counts if it's at least as new as the bundled server."""
    try:
        if require_newer:
            from coconut.root import VERSION
            if version_key(VERSION) < version_key(COCONUT_VERSION):
                raise OlderServer(VERSION)
        from coconut.lsp.server import main as coconut_lsp
    except Exception as err:  # not installed, too old a Coconut, or (for older Coconut versions) a missing dependency
        if errors is not None:
            errors.append(err)
        return None
    return coconut_lsp


# what importing the parts of Coconut that coconut_lsp_main needs fails with when the installed Coconut doesn't have them
_NOT_IN_OLDER_COCONUT = ("coconut.lsp", "coconut.lsp.server")


def coconut_lsp_unavailable(err):
    """(why Coconut's own language server is unavailable, how to get it or None), given the exception that
    importing it raised."""
    if isinstance(err, OlderServer):
        return "which is newer than the one in Coconut {v}".format(v=err), None
    from .compiler import coconut_install_command, coconut_install_info
    info = dict(coconut_install_info(err), python_executable=sys.executable)
    command = coconut_install_command(info, extras="lsp")
    if not info["coconut_installed"]:
        why = "Coconut isn't installed"
    elif isinstance(err, ImportError) and getattr(err, "name", None) in _NOT_IN_OLDER_COCONUT:
        why = "the installed Coconut has no coconut --lsp"
    else:
        why = "Coconut is installed but importing its language server failed ({t}: {e})".format(t=type(err).__name__, e=err)
    return why, command


def serve(which="auto"):
    """Run a language server over stdio, which in auto mode is the newer of Coconut's own 'coconut --lsp' and the bundled one."""
    if which in ("auto", "coconut"):
        errors = []
        coconut_lsp = coconut_lsp_main(require_newer=which == "auto", errors=errors)
        if coconut_lsp is not None:
            sys.stderr.write("using Coconut's language server (coconut --lsp)\n")
            coconut_lsp()
            return 0
        why, command = coconut_lsp_unavailable(errors[0] if errors else None)
        if which == "coconut":
            sys.stderr.write("coconut --lsp isn't available for {exe}: {why}{fix}\n".format(
                exe=sys.executable,
                why=why,
                fix="; to get it: " + command if command else "",
            ))
            return 2
        sys.stderr.write("using the bundled Coconut language server with {exe} ({why})\n".format(exe=sys.executable, why=why))
    from .server import serve_stdio
    return serve_stdio()


def format_command(args):
    exit_code = 0
    for path, status, info in format_files(args.paths, check=args.check):
        if status == "error":
            print("{p}: error: {m}".format(p=path, m=info), file=sys.stderr)
            exit_code = 1
            continue
        for warning in info:
            print("{p}: warning: {m}".format(p=path, m=warning), file=sys.stderr)
        if status == "formatted":
            print(("would reformat " if args.check else "formatted ") + path)
            if args.check:
                exit_code = 1
    return exit_code


def format_diag(path, diag):
    d = diag_to_json(path, diag)
    d["code"] = " [" + d["code"] + "]" if d["code"] else ""
    return "{file}:{line}:{column}: {severity}: {message}{code}".format(**d)


def check_command(engine, args):
    files = collect_files(args.paths)
    all_diags = []
    exit_code = 0
    for path in files:
        try:
            diags = engine.check(path)
        except (OSError, UnicodeDecodeError) as err:
            diags = [{"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 0}},
                      "severity": 1, "message": "couldn't read file: " + str(err)}]
        for diag in sorted(diags, key=lambda d: (d["range"]["start"]["line"], d["range"]["start"]["character"])):
            sev = diag.get("severity", 1)
            if sev == 1 or (args.warnings_as_errors and sev == 2):
                exit_code = 1
            if sev == 4 and not args.json:
                continue  # hints (e.g. unused variables) are editor-only in text mode
            all_diags.append(diag_to_json(path, diag))
            if not args.json:
                print(format_diag(path, diag))
    if args.json:
        print(json.dumps({"files_checked": len(files), "diagnostics": all_diags}, indent=2))
    elif not all_diags:
        print("checked {n} file{s}: no problems found".format(n=len(files), s="" if len(files) == 1 else "s"), file=sys.stderr)
    return exit_code


def missing_cases_command(engine, args):
    results = list(find_missing_cases(engine, args.paths))
    if args.json:
        print(json.dumps(results, indent=2))
        return 0
    for found in results:
        sys.stdout.write(format_missing_cases(found, found["file"]))
    if not results:
        print("(no missing cases found)", file=sys.stderr)
    return 0


def position_command(engine, command, args):
    finders = {
        "definition": lambda line, col: analyzer.definitions(line, col),
        "references": lambda line, col: analyzer.references(line, col, everywhere=True),
        "implementations": lambda line, col: analyzer.implementations(line, col),
    }
    analyzer = engine.analyzer(args.file, wait=command not in finders)
    if command == "symbols":
        from .symbols import document_symbols, flatten_symbols
        syms = document_symbols(analyzer.good) if analyzer.good is not None else []
        rows = []
        for sym, container in flatten_symbols(syms):
            start = sym["selectionRange"]["start"]
            rows.append({"name": sym["name"], "kind": SYMBOL_KIND_NAMES.get(sym["kind"], str(sym["kind"])),
                         "line": start["line"] + 1, "column": start["character"] + 1, "container": container,
                         "detail": sym.get("detail") or None})
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            if analyzer.good is None:
                print("(file doesn't compile; run 'check' for details)", file=sys.stderr)
            for row in rows:
                print("{line}:{column}: {kind} {name}{c}".format(c=(" (in " + row["container"] + ")") if row["container"] else "", **row))
        return 0

    line, col = args.line - 1, args.column - 1
    if command == "hover":
        result = analyzer.hover(line, col)
        if args.json:
            print(json.dumps({"markdown": result[0] if result else None}, indent=2))
        else:
            print(result[0] if result else "(no information)")
        return 0 if result else 1
    if command in finders:
        locs = finders[command](line, col)
        if args.json:
            print(json.dumps([loc_to_json(l) for l in locs], indent=2))
        else:
            for loc in locs:
                print(format_loc(loc))
            if not locs:
                print("(nothing found)", file=sys.stderr)
        return 0 if locs else 1
    if command == "complete":
        items = analyzer.completions(line, col)
        items.sort(key=lambda i: i.get("sortText", i["label"]))
        if args.json:
            print(json.dumps([{"label": i["label"], "detail": i.get("detail")} for i in items], indent=2))
        else:
            for item in items:
                print(item["label"])
        return 0
    if command == "signature":
        help_ = analyzer.signature_help(line, col)
        if args.json:
            print(json.dumps(help_, indent=2))
        elif help_:
            for sig in help_["signatures"]:
                print(sig["label"])
        else:
            print("(no signature)", file=sys.stderr)
        return 0 if help_ else 1
    raise RuntimeError("unknown command " + command)


def docs_command(args):
    from . import docs
    if args.list or not args.query:
        names = sorted(docs.all_docs())
        if args.json:
            print(json.dumps(names))
        else:
            print("\n".join(names))
        return 0
    results = docs.search(args.query)
    if args.json:
        print(json.dumps([dict(entry, key=key) for key, entry in results], indent=2))
    elif results:
        print(docs.format_results(results))
    else:
        print("no Coconut documentation found for " + repr(args.query), file=sys.stderr)
    return 0 if results else 1


SYMBOL_KIND_NAMES = {
    2: "module", 5: "class", 6: "method", 7: "property", 12: "function", 13: "variable",
    14: "constant", 23: "data", 25: "operator",
}
