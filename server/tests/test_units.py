"""Unit tests for source mapping, diagnostics, docs, snippets, and running without jedi."""

import importlib.util
import os
import re

import pytest

from coconut_ls import docs
from coconut_ls.compiler import compile_coconut, repair_source
from coconut_ls.scopes import FileScopes
from coconut_ls.sourcemap import CompiledDocument, LineDiff, blank_strings_and_comments, split_lines, word_occurrences
from coconut_ls.uris import path_to_uri, uri_to_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_split_lines():
    for text in ("", "a", "a\n", "a\n\nb", "a\r\nb\rc\n\r", "\n", "\r\n"):
        for keep_newlines in (False, True):
            assert split_lines(text, keep_newlines) == text.splitlines(keep_newlines), (text, keep_newlines)
    # only where Python and editors split lines, unlike str.splitlines
    odd_line = u"x = 'a\x0cb\x85c\u2028d'"
    assert split_lines(odd_line + "\r\ny") == [odd_line, "y"]
    # so what's after them is on the right line
    src = u"# a\x0cb\n" + odd_line + "\ndef f(y) = y + 1\n"
    doc = CompiledDocument(src, compile_coconut(src)["compiled"])
    assert doc.source_lines == src.split("\n")[:-1]


def test_blank_strings_and_comments():
    line = '''x = f("a(b)", 'c') + g(f"{x}") # comment x'''
    blanked = blank_strings_and_comments(line)
    assert len(blanked) == len(line)
    assert "a(b)" not in blanked and "comment" not in blanked and "{x}" in blanked
    assert word_occurrences(line, "x") == [0, 26]


def test_line_diff():
    old = ["a", "b", "c", "d"]
    new = ["a", "b", "X", "c", "d"]
    diff = LineDiff(old, new)
    assert diff.new_to_old(3) == 2 and diff.old_to_new(2) == 3
    assert diff.new_to_old(2) is None
    assert diff.nearest_new_to_old_before(2) == 1


def test_source_mapping_roundtrip():
    src = "def add(a, b) = a + b\nresult = [1, 2] |> map$(add$(1)) |> list\n"
    doc = CompiledDocument(src, compile_coconut(src)["compiled"])
    line = src.splitlines()[1]
    col = line.index("add")
    cl, cc = doc.source_to_compiled(1, col)
    assert doc.compiled_line(cl)[cc:cc + 3] == "add"
    assert doc.compiled_to_source(cl, cc, word="add") == (1, col, col + 3)


@pytest.mark.parametrize("code, line, col", [
    ("x = 1\ny = (1 +\nz = 3\n", 1, 4),
    ("def f(x) =\n", 0, None),
    ("a = 1\nb = 2 3\n", 1, None),
])
def test_error_positions(code, line, col):
    result = compile_coconut(code)
    assert result["compiled"] is None
    errors = [d for d in result["diagnostics"] if d["severity"] == 1]
    assert errors and errors[0]["range"]["start"]["line"] == line
    if col is not None:
        assert errors[0]["range"]["start"]["character"] == col
    rng = errors[0]["range"]
    assert (rng["end"]["line"], rng["end"]["character"]) >= (rng["start"]["line"], rng["start"]["character"])


def test_repair_source():
    assert repair_source("x = 1\ny = (\nz = 2", 1) == "x = 1\npass\nz = 2"
    assert repair_source("def f(x) =\n    x +\n", 0) == "if True:\n    x +\n"
    repaired = repair_source("a = 1\ndef g():\n    b = (\n    return 1\n", 2)
    assert compile_coconut(repaired)["compiled"] is not None


def test_strict_errors_with_older_coconut(monkeypatch):
    # versions of Coconut whose collect_warnings can't collect the errors that --strict gives (or that don't have it) raise
    #  the first one instead, in which case the code is compiled again without --strict, without repeating anything
    monkeypatch.setattr("coconut.api.collect_warnings", lambda: None, raising=False)
    code = "import os\nx = u'a'\n"
    result = compile_coconut(code, {"strict": True})
    assert result["compiled"] is not None
    assert sorted(d["range"]["start"]["line"] for d in result["diagnostics"]) == [0, 1], result
    assert result["diagnostics"][0]["code"] == "CoconutStyleError" and all(d["severity"] == 2 for d in result["diagnostics"]), result
    # (and Coconut shows its own warnings again afterwards)
    from coconut.terminal import logger
    assert "warn_err" not in vars(logger)
    monkeypatch.undo()
    assert sorted(d["range"]["start"]["line"] for d in compile_coconut(code, {"strict": True})["diagnostics"]) == [0, 1]


def test_docs():
    assert docs.lookup("fmap")["url"].endswith("#fmap")
    assert docs.operator_at("x |> f", 3)[0] == "|>"
    assert docs.operator_at("f ..> g", 2)[0] == "..>"
    assert docs.operator_at("a + b", 2) is None
    # $ before [ is iterator slicing, not partial application
    assert docs.operator_at("it$[0]", 2)[0] == "$["
    assert docs.operator_at("it$[0]", 3)[0] == "$["
    assert docs.operator_at("f$(x)", 1)[0] == "$"
    assert docs.keyword_entry("y = match x:", 4, 9) == "match expression"
    assert docs.keyword_entry("    case [a] if a == 1 = a", 4, 8) == "match expression"
    assert docs.keyword_entry("    case Point(x=1, s='a=b') =  # comment", 4, 8) == "match expression"
    assert docs.keyword_entry("    case [a] if a == 1:", 4, 8) == "case"
    assert docs.keyword_entry('    case Point(x=1, s="a=b"):  # =', 4, 8) == "case"
    assert docs.keyword_entry("    case(0) = 1", 4, 8) == "case"
    # (strings on the line are skipped in linear time, even ones full of backslashes, and an escaped quote doesn't
    #  end a string)
    assert docs.keyword_entry('    case "' + "\\a" * 200 + ' = 1', 4, 8) == "match expression"
    assert docs.keyword_entry('    case "' + "\\a" * 200 + '" = 1', 4, 8) == "match expression"
    assert docs.keyword_entry('    case "a\\" = 1":', 4, 8) == "case"
    assert docs.keyword_entry("case data Shape:", 0, 4) == "case data"
    assert docs.keyword_entry("case data Shape:", 5, 9) == "case data"
    assert docs.keyword_entry("match def f(x) = x", 0, 5) == "match def"
    assert docs.keyword_entry("data = 5", 0, 4) is None
    assert docs.keyword_entry("data Point(x, y)", 0, 4) == "data"
    # (union is only a keyword at the start of a union statement, and a with: block with nothing to enter is a union's)
    assert docs.keyword_entry("union Shape:", 0, 5) == "union"
    assert docs.keyword_entry("    union Polygon:", 4, 9) == "union"
    assert docs.keyword_entry("    with:  # shared", 4, 8) == "union"
    assert docs.keyword_entry("    with open(f) as g:", 4, 8) != "union"
    assert docs.keyword_entry("union = {1} | {2}", 0, 5) is None
    assert docs.keyword_entry("xs.union(ys)", 3, 8) is None
    # (type is only a keyword where what's after it couldn't come after a name)
    for type_expr in ("type int?", "type (int; str)", "type (int) -> str", "type 'T'", "type None", ":type (+)"):
        type_line = "x = cast(" + type_expr + ", y)"
        assert not any(use.name == "type" for uses in FileScopes(type_line).uses.values() for use in uses), type_line
        assert docs.keyword_entry(type_line, type_line.index("type"), type_line.index("type") + 4) == "type", type_line
    for type_call in ("type(y)", "type (y)", "type [y]", "type if y else z", "type is y", "type, y", "type", "y.type", "y[:type(z)]"):
        type_line = "x = cast(" + type_call + ")"
        assert any(use.name == "type" for uses in FileScopes(type_line).uses.values() for use in uses), type_line
        assert docs.keyword_entry(type_line, type_line.index("type"), type_line.index("type") + 4) is None, type_line
    assert docs.lookup("union")["url"].endswith("#union")
    assert docs.lookup("case data")["url"].endswith("#case-data-deprecated")


def test_docs_search():
    # looking up one thing shows everything there is on it, including all of its subsections and examples
    thread_map_docs = docs.format_results(docs.search("thread_map"))
    assert "Coconut will pick a suitable _max\\_workers_" in thread_map_docs and "\n..." not in thread_map_docs, thread_map_docs
    assert "\nprocess_map(pow$(2), range(100))" in thread_map_docs and "\nthread_map(get_data_for_user" in thread_map_docs, thread_map_docs
    assert "\n##### Syntax Specification\n" in docs.format_results(docs.search("match"))
    # (but searching for something shows only the start of each thing that mentions it, starting with what mentions it the most)
    assert sorted(key for key, _ in docs.search("max_workers")) == ["collectby", "process_map", "starmap"]
    max_workers_docs = docs.format_results(docs.search("max_workers"))
    assert '\n\n... (look up "process_map" to see the rest)\n' in max_workers_docs, max_workers_docs
    assert sorted(key for key, _ in docs.search("tail recursion")[:2]) == ["recursive", "tco"]
    # (including for what isn't a built-in, keyword, or operator)
    for query, title in (
        ("array literal", "Multidimensional Array Literal/Concatenation Syntax"),
        (";;", "Multidimensional Array Literal/Concatenation Syntax"),
        ("implicit lambdas", "Implicit Lambdas"),
        ("statement lambda", "Statement Lambdas"),
    ):
        assert [entry["title"] for _, entry in docs.search(query)][:1] == [title], query
    # (and editors show even less)
    hover_docs = docs.format_entry(docs.lookup("match"), max_chars=600)
    assert "\n\n...\n\nExample:\n" in hover_docs and hover_docs.endswith("\n3 |> factorial |> print\n\n...\n```\n\n[Coconut documentation](" + docs.lookup("match")["url"] + ")"), hover_docs
    long_entry = {"title": "t", "url": "u", "description": "a\n\n##### b\n\n" + "c" * 20}
    assert docs.format_entry(long_entry, max_chars=20) == "**Coconut: t**\n\na\n\n...\n\n[Coconut documentation](u)"


def test_scan_union_symbols():
    # (the index of files that aren't open finds unions and their variants)
    from coconut_ls.symbols import KIND_CLASS, KIND_STRUCT, KIND_VARIABLE, find_definition_in_text, scan_symbols
    text = "union Shape:\n    data Circle(r)\n    class Blob\nunion = 1\n"
    assert [(name, kind, line) for name, kind, line, col, indent in scan_symbols(text)] == [
        ("Shape", KIND_CLASS, 0), ("Circle", KIND_STRUCT, 1), ("Blob", KIND_CLASS, 2), ("union", KIND_VARIABLE, 3),
    ]
    assert find_definition_in_text(text, "Shape") == (0, 6)


def test_scan_final_definition_symbols():
    # (the name a definition declared final defines, as in 'def final f', is the one after 'final')
    from coconut_ls.symbols import KIND_CLASS, KIND_FUNCTION, KIND_STRUCT, find_definition_in_text, scan_symbols
    text = "def final f(x) = x\nmatch def final g(int(x)) = x\nclass final C: pass\ndata final D(x)\n"
    assert [(name, kind, line) for name, kind, line, col, indent in scan_symbols(text)] == [
        ("f", KIND_FUNCTION, 0), ("g", KIND_FUNCTION, 1), ("C", KIND_CLASS, 2), ("D", KIND_STRUCT, 3),
    ]
    assert find_definition_in_text(text, "f") == (0, 10)


def test_uris():
    path = os.path.abspath("some dir/file.coco")
    assert uri_to_path(path_to_uri(path)) == path
    assert uri_to_path("untitled:Untitled-1") is None


def test_editors_know_semantic_tokens():
    # the editors have to be told how to color the kinds of semantic tokens that aren't LSP's own
    import json
    from coconut_ls.semantic import TOKEN_MODIFIERS, TOKEN_TYPES
    standard_types = {
        "namespace", "type", "class", "enum", "interface", "struct", "typeParameter", "parameter", "variable", "property", "enumMember",
        "event", "function", "method", "macro", "keyword", "modifier", "comment", "string", "number", "regexp", "operator", "decorator",
    }
    standard_modifiers = {
        "declaration", "definition", "readonly", "static", "deprecated", "abstract", "async", "modification", "documentation", "defaultLibrary",
    }
    assert set(TOKEN_TYPES) <= standard_types
    custom = set(TOKEN_MODIFIERS) - standard_modifiers
    with open(os.path.join(ROOT, "package.json"), encoding="utf-8") as f:
        contributes = json.load(f)["contributes"]
    assert {modifier["id"] for modifier in contributes["semanticTokenModifiers"]} == custom
    colors, = contributes["semanticTokenScopes"]
    assert colors["language"] == "coconut" and {kind.partition(".")[2] for kind in colors["scopes"]} == custom
    with open(os.path.join(ROOT, "LSP-coconut.sublime-settings"), encoding="utf-8") as f:
        settings = json.loads(re.sub(r"^\s*//.*$", "", f.read(), flags=re.M))
    assert set(settings["semantic_tokens"]) == set(colors["scopes"])


def test_snippets_compile():
    import json
    with open(os.path.join(ROOT, "snippets.json")) as f:
        snippets = json.load(f)
    for name, snippet in snippets.items():
        body = snippet["body"]
        body = re.sub(r"\$\{\d+:([^}]*)\}", r"\1", body)
        body = re.sub(r"\$\d+", "pass", body)
        if name in ("case", "casematch"):
            body = "match x:" + body.replace("\n", "\n    ")
        if name.startswith("pattern"):
            body = "def func(args) = None\n" + body
        result = compile_coconut(body)
        problems = [d["message"] for d in result["diagnostics"] if d["severity"] == 1 or "deprecated" in d["message"]]
        assert result["compiled"] is not None and not problems, (name, body, problems)


def test_format_without_formatter(monkeypatch):
    # older versions of Coconut have no formatter
    import sys
    from coconut_ls.compiler import format_document
    from coconut_ls.compiler import coconut_has_formatter
    assert coconut_has_formatter() == (importlib.util.find_spec("coconut.formatter") is not None)
    monkeypatch.setitem(sys.modules, "coconut.formatter", None)
    assert "doesn't have a formatter" in format_document("x=1\n")["error"]


def test_find_environment(tmp_path, monkeypatch):
    import sys
    from lsp_client import make_venv
    from coconut_ls.environment import find_environment, site_packages
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    project = tmp_path / "proj"
    site_dir = make_venv(project / ".venv", {"venvpkg": "x = 1\n"})
    (project / "src" / "editable").mkdir(parents=True)
    # (like an editable install's .pth file, plus lines that aren't directories to add)
    with open(os.path.join(site_dir, "_proj.pth"), "w", encoding="utf-8") as f:
        f.write("# comment\nimport sys\n" + str(project / "src") + "\nmissing_dir\n")
    nested = project / "pkg" / "sub"
    nested.mkdir(parents=True)
    doc = str(nested / "mod.coco")
    # the nearest .venv in the file's directory or a parent directory
    assert find_environment(doc, [str(project)]) == str(project / ".venv")
    assert site_packages(str(project / ".venv")) == [site_dir, str(project / "src")]
    # the python setting, as an interpreter or an environment directory, relative to the workspace folder
    other = tmp_path / "elsewhere"
    make_venv(other, {})
    python = os.path.join(str(other), "Scripts", "python.exe") if os.name == "nt" else os.path.join(str(other), "bin", "python")
    assert find_environment(doc, [str(project)], python) == str(other)
    assert find_environment(doc, [str(project)], os.path.join("..", "elsewhere")) == str(other)
    # then the activated virtual environment
    monkeypatch.setenv("VIRTUAL_ENV", str(other))
    assert find_environment(doc, [str(project)]) == str(other)
    # but not the language server's own environment
    monkeypatch.setenv("VIRTUAL_ENV", sys.prefix)
    assert find_environment(doc, [str(project)]) is None


def test_works_without_jedi(monkeypatch):
    from coconut_ls import intel
    monkeypatch.setattr(intel, "jedi", None)
    src = "x = [1] |> fmap$(y => y)\n"
    doc = CompiledDocument(src, compile_coconut(src)["compiled"])
    analyzer = intel.Analyzer("/tmp/nojedi.coco", src + "fm", doc)
    hover = analyzer.hover(0, src.index("fmap") + 1)
    assert hover and "fmap" in hover[0]
    assert "[Coconut documentation](" in hover[0], hover
    labels = [i["label"] for i in analyzer.completions(1, 2)]
    assert "fmap" in labels
    assert analyzer.definitions(0, 0) == [] or analyzer.definitions(0, 0)
    assert analyzer.signature_help(0, 5) is None


def test_source_mapping_in_multi_line_strings():
    src = 'def f(x):\n    return """a\nb""" + x\n\ny = """\nc\nd"""\nz = f(\n    """e\nf""",\n)\n'
    doc = CompiledDocument(src, compile_coconut(src)["compiled"])
    # (only the last line of these statements says which line it came from, but type checkers report errors on the first one)
    for ln, code in ((1, 'return """a'), (4, 'y = """')):
        compiled_ln, = [i for i, line in enumerate(doc.compiled_lines) if line.strip().startswith(code)]
        assert doc.line_map[compiled_ln] is None, doc.compiled_lines[compiled_ln]
        src_ln, start, end = doc.compiled_to_source(compiled_ln)
        assert src_ln == ln and src.splitlines()[ln][start:end] == code, (src_ln, start, end)
    # (what's in the header didn't come from anywhere)
    assert doc.compiled_to_source(5) is None


def test_use_mypy_types_for_mypy():
    """MyPy doesn't support infer_variance, so it's left out of compiled TypeVars when type checking with MyPy."""
    from coconut_ls.compiler import _setup_accepts
    if not _setup_accepts("infer_variance"):
        pytest.skip("the installed Coconut doesn't infer variance")
    code = "def ident[T](x: T) -> T = x\n"
    assert "infer_variance" in compile_coconut(code, {"target": "3.11"})["compiled"]
    assert "infer_variance" not in compile_coconut(code, {"target": "3.11", "mypy": True})["compiled"]
    assert "infer_variance" not in compile_coconut(code, {"target": "3.11", "no_infer_variance": True})["compiled"]
    assert "infer_variance" not in compile_coconut(code, {"target": "3.11", "use_mypy_types": True})["compiled"]


TYPECHECK_MESSAGES = [
    ('Type "_coconut_complex_partial[int]" is not assignable to declared type "int"', 'Type "partial[int]" is not assignable to declared type "int"'),
    (
        'Type "_coconut_operator_section[_coconut_add_func, int]" is not assignable to declared type "int"\n  "_coconut_operator_section[_coconut_add_func, int]" is not assignable to "int"',
        'Type "(. + int)" is not assignable to declared type "int"\n  "(. + int)" is not assignable to "int"',
    ),
    ('"_coconut_left_section[_coconut_lt_func, list[int]]"', '"(list[int] < .)"'),
    ('"_coconut_op_U3c_U2b_U3e" is not defined', '"(<+>)" is not defined'),
    ('Type "(_coconut_obj: Unknown) -> Unknown"', 'Type "(obj: Unknown) -> Unknown"'),
    ('"_coconut_itemgetter_0" and "_coconut_itemgetter_neg_1"', '"(.[0])" and "(.[-1])"'),
    ('Type "_coconut_mul_func" and "_coconut.operator._coconut_minus_func"', 'Type "(*)" and "(-)"'),
    ('"Overload[(_x: _T@_coconut_comma_op) -> Tuple[_T@_coconut_comma_op]]"', '"Overload[(_x: _T) -> Tuple[_T]]"'),
    ('"_coconut_anon_namedtuple_1a_4b_c2[int, list[str]]"', '"(a: int, b_c2: list[str])"'),
    ('"_coconut_updater" and "_coconut_frozendict[str, int]" and "__coconut__._coconut_map[int]"', '"update section" and "frozendict[str, int]" and "map[int]"'),
    ('Property "x" defined in "Point@base1" is read-only', 'Property "x" defined in "Point" is read-only'),
    (
        'Argument of type "UnhandledCaseDataVariants[Square | Rect]" cannot be assigned to parameter "leftover" of type "ExhaustiveMatch" in function "match_must_handle_case_data"\n  "UnhandledCaseDataVariants[Square | Rect]" is not assignable to "ExhaustiveMatch"',
        "not every case data variant is handled (unhandled: Square | Rect)",
    ),
    (
        'Argument 1 to "match_must_be_total" has incompatible type "int | str"; expected "Never"',
        "not every possible value is handled, but this match must be total (unhandled: int | str)",
    ),
    ('"is_coconut_file" is not defined', '"is_coconut_file" is not defined'),
]

# the messages about unions, which only versions of Coconut with union (which replaced case data) rewrite
UNION_TYPECHECK_MESSAGES = [
    (
        'Argument of type "UnhandledUnionVariants[Square | Rect]" cannot be assigned to parameter "leftover" of type "ExhaustiveMatch" in function "match_must_handle_union"\n  "UnhandledUnionVariants[Square | Rect]" is not assignable to "ExhaustiveMatch"',
        "not every union variant is handled (unhandled: Square | Rect)",
    ),
    (
        'Argument 1 to "match_must_handle_union" has incompatible type "UnhandledUnionVariants[Leaf[int]]"; expected "ExhaustiveMatch"  [arg-type]',
        "not every union variant is handled (unhandled: Leaf[int])  [arg-type]",
    ),
    (
        'Argument 1 to "match_must_handle_union" has incompatible type\n"UnhandledUnionVariants[Add | Mul]"; expected "ExhaustiveMatch"',
        "not every union variant is handled (unhandled: Add | Mul)",
    ),
    # (MyPy shows the Any in what's left over of something that could also be anything outside the brackets, where
    #  Pyright shows it inside them)
    (
        'Argument 1 to "match_must_handle_union" has incompatible type\n"UnhandledUnionVariants[Square] |\nAny"; expected "ExhaustiveMatch"',
        "not every union variant is handled (unhandled: Square | Any)",
    ),
    (
        'Argument 1 to "match_must_handle_union" has incompatible type "Any | UnhandledUnionVariants[Leaf[int]]"; expected "ExhaustiveMatch" [arg-type]',
        "not every union variant is handled (unhandled: Any | Leaf[int])  [arg-type]",
    ),
    # (type checkers see a union as the Union of its variants, so accessing its static methods is explained)
    (
        'Cannot access attribute "unit" for class "UnionType"\n  Attribute "unit" is unknown',
        'Cannot access attribute "unit" for class "UnionType" (type checkers see a union as the Union of its variants, so if this is one, access "unit" through one of its variants instead)\n  Attribute "unit" is unknown',
    ),
]


def never_matches_message(cls):
    return (
        "data pattern '" + cls + "(...)' never matches, since it leaves out fields of '" + cls + "' without defaults or has too many positional patterns"
        " (data patterns match all of the data type's fields; end it with '**_' to ignore the rest, or use 'class " + cls + "()' or '" + cls + "(*_)' to only check the type)"
    )


# the messages that the stubs of versions of Coconut after 3.4.0 give, which only those versions rewrite
NEWER_TYPECHECK_MESSAGES = [
    (
        'Argument of type "str" cannot be assigned to parameter "unhandled" of type "UnknownBase" in function "match_must_be_total"\n  "str" is not assignable to "UnknownBase"',
        "not every possible value is handled, but this match must be total (unhandled: str)",
    ),
    (
        'Argument 1 to "match_must_be_total" has incompatible type\n"int | str"; expected "UnknownBase"',
        "not every possible value is handled, but this match must be total (unhandled: int | str)",
    ),
    (
        'Type "_coconut_NeverMatches[Some[Unknown]]" is not assignable to declared type "_coconut_matched_fields"\n  "_coconut_NeverMatches[Some[Unknown]]" is not assignable to "tuple[Any, ...]"',
        never_matches_message("Some"),
    ),
    (
        'Incompatible types in assignment (expression has type "_coconut_NeverMatches[Circle]", variable has type "Tuple[Any, ...]")  [assignment]',
        never_matches_message("Circle") + "  [assignment]",
    ),
    (
        'Incompatible types in assignment (expression has type\n"_coconut_NeverMatches[Circle]", variable has type "tuple[Any, ...]")',
        never_matches_message("Circle"),
    ),
]

def no_match_args_hint(cls):
    return (
        ' (positional arguments in a class pattern match the attributes that the class lists in "__match_args__", and "' + cls + '" doesn\'t list any,'
        ' so match its attributes by name instead, as in "' + cls + '(attr=pattern)")'
    )


# the messages that only versions of Coconut whose stubs give each operator its own section types rewrite
SECTION_TYPECHECK_MESSAGES = [
    (
        'Type "_coconut_add_right_section[int]" is not assignable to declared type "int"\n  "_coconut_add_right_section[int]" is not assignable to "int"',
        'Type "(. + int)" is not assignable to declared type "int"\n  "(. + int)" is not assignable to "int"',
    ),
    ('"_coconut_lt_left_section[list[int]]" and "_coconut_complex_partial_of[_coconut_minus_right_section[int]]"', '"(list[int] < .)" and "partial[(. - int)]"'),
    ('Type "_coconut_is_not_none" and "_coconut.operator._coconut_is_not_func"', 'Type "(. is not None)" and "(is not)"'),
    # (the names that Coconut gives the variables of where blocks and of the cases of case defs, and type parameters below Python 3.12)
    (
        'Argument of type "Literal[1]" cannot be assigned to parameter "y" of type "_coconut_typevar_T_12@g" in function "_coconut_where_go_1"',
        'Argument of type "Literal[1]" cannot be assigned to parameter "y" of type "T@g" in function "go"',
    ),
    ('Name "_coconut_case_my_name_1_0" is used before definition  [used-before-def]', 'Name "my_name_1" is used before definition  [used-before-def]'),
    # (positional arguments in a pattern for a class with no __match_args__ are explained)
    (
        'Too many positional patterns for class "date"; expected 0 but received 1',
        'Too many positional patterns for class "date"; expected 0 but received 1' + no_match_args_hint("date"),
    ),
    (
        'Class "datetime.date" doesn\'t define "__match_args__"  [misc]',
        'Class "datetime.date" doesn\'t define "__match_args__"' + no_match_args_hint("date") + "  [misc]",
    ),
    ('Too many positional patterns for class "Point"; expected 2 but received 3', 'Too many positional patterns for class "Point"; expected 2 but received 3'),
]


# type checkers' suggestions of how to write the type of a tuple, which only versions of Coconut after 3.4.0 rewrite, and which
#  use (;) for an empty tuple only with those versions, since others can't parse it
TUPLE_TYPE_MESSAGES = [
    (
        "Suggestion: Use Tuple[()] instead of () for an empty tuple, or None for a function without a return value",
        "Suggestion: Use (;) instead of () for an empty tuple, or None for a function without a return value",
    ),
    ("Suggestion: Use Tuple[T1, ..., Tn] instead of (T1, ..., Tn)", "Suggestion: Use (T1; ...; Tn) instead of (T1, ..., Tn)"),
    (
        "Tuple expression not allowed in type expression\n  Use tuple[T1, ..., Tn] to indicate a tuple type or T1 | T2 to indicate a union type",
        "Tuple expression not allowed in type expression\n  Use (T1; ...; Tn) to indicate a tuple type, (;) to indicate the type of an empty tuple, or T1 | T2 to indicate a union type",
    ),
]


# what type checkers say about a data type's own methods, and what it's shown as
DATA_METHOD_TYPECHECK_MESSAGES = [
    (
        'Method "__iter__" overrides class "tuple" in an incompatible manner\n  Return type mismatch: base method returns type "Iterator[int]", override returns type "str"',
        'Method "__iter__" overrides class "tuple" in an incompatible manner'
        ' (data types are tuples, so to override tuple\'s __iter__, write the type that it returns as "Iterator[...]", or leave it out)'
        '\n  Return type mismatch: base method returns type "Iterator[int]", override returns type "str"',
    ),
    (
        'Return type "str" of "__len__" incompatible with return type "int" in supertype "builtins.tuple"',
        'Return type "str" of "__len__" incompatible with return type "int" in supertype "builtins.tuple"',
    ),
    (
        'Method "__contains__" overrides class "contains" in an incompatible manner\n  Return type mismatch: base method returns type "bool", override returns type "str"',
        'Method "__contains__" overrides class "tuple" in an incompatible manner'
        " (data types are tuples, so to override one of tuple's methods, leave out the types that don't match its)"
        '\n  Return type mismatch: base method returns type "bool", override returns type "str"',
    ),
    (
        '"data_fields_of[tuple[int, str]]" is not assignable to "int"',
        '"tuple[int, str]" is not assignable to "int"',
    ),
]


def string_pattern_message(typ):
    return (
        "sequence pattern for something of type " + typ + ", but sequence patterns don't match strings (they still do until Coconut v4, with a deprecation"
        " warning, but the rest of the string is then a list); use 's[0]' and 's[1:]' after a 'case \"\":' instead, or a string pattern like '\"prefix\" + rest'"
    )


STRING_PATTERN_TYPECHECK_MESSAGES = [
    (
        'Argument of type "MatchedText[str]" cannot be assigned to parameter "text" of type "MatchedText[object] | None" in function "must_not_be_text"\n'
        '  Type "MatchedText[str]" is not assignable to type "MatchedText[object] | None"\n    "MatchedText[str]" is not assignable to "None"',
        string_pattern_message("str"),
    ),
    (
        'Argument of type "MatchedText[<subclass of int and str> | str]" cannot be assigned to parameter "text" of type "MatchedText[object] | None" in function "must_not_be_text"',
        string_pattern_message("str"),
    ),
    (
        'Argument 1 to "must_not_be_text" has incompatible type "MatchedText[bytes]"; expected "MatchedText[object] | None"  [arg-type]',
        string_pattern_message("bytes") + "  [arg-type]",
    ),
    (
        'Argument 1 to "must_not_be_text" has incompatible type\n"MatchedText[Literal[\'a\', \'b\']]"; expected\n"MatchedText[object] | None"  [arg-type]',
        string_pattern_message("Literal['a', 'b']") + "  [arg-type]",
    ),
]
COMPOSITION_TYPECHECK_MESSAGES = [
    # (functions that don't go together in a composition are the only ones that these can be about, and Pyright, which indents with
    #  non-breaking spaces, can say why they don't)
    (
        'Argument of type "tuple[(x: int) -> int, Literal[0], Literal[False]]" cannot be assigned to parameter "_f1" of type "_coconut_then[_T@_coconut_base_compose, _U@_coconut_base_compose]" in function "_coconut_base_compose"\n\xa0\xa0Type "(x: int) -> int" is not assignable to type "(str) -> int"\n\xa0\xa0\xa0\xa0Parameter 1: type "str" is incompatible with type "int"',
        'This composition calls "(x: int) -> int" with "str", which it doesn\'t accept\n\xa0\xa0Parameter 1: type "str" is incompatible with type "int"',
    ),
    (
        'Argument of type "(x: int) -> str" cannot be assigned to parameter "_f" of type "(_T@_coconut_forward_compose) -> _U@_coconut_forward_compose" in function "_coconut_forward_compose"\n  Type "(x: int) -> str" is not assignable to type "(str) -> str"',
        'This composition calls "(x: int) -> str" with "str", which it doesn\'t accept',
    ),
    (
        'Argument of type "Literal[5]" cannot be assigned to parameter "_f0" of type "(**_P@_coconut_base_compose) -> _T@_coconut_base_compose" in function "_coconut_base_compose"\n  Type "Literal[5]" is not assignable to type "(**_P@_coconut_base_compose) -> int"',
        'This composition calls "Literal[5]", which isn\'t a function',
    ),
    (
        'Argument 2 to "_coconut_base_compose" has incompatible type "tuple[Callable[[int], int], Literal[0], Literal[False]]"; expected "tuple[Callable[[str], int], Literal[0], Literal[False]]"  [arg-type]',
        'This composition calls "Callable[[int], int]" with "str", which it doesn\'t accept  [arg-type]',
    ),
    (
        'Argument 2 to "_coconut_base_compose" has incompatible type "tuple[Callable[[int], str], Literal[0], Literal[False]]"; expected "tuple[Callable[[int], int], Literal[0], Literal[False]]"  [arg-type]',
        'This composition needs "int" from "Callable[[int], str]", which returns something else  [arg-type]',
    ),
    (
        'Argument 1 to "_coconut_back_compose" has incompatible type "Callable[[int], str]"; expected "Callable[[str], str]"  [arg-type]',
        'This composition calls "Callable[[int], str]" with "str", which it doesn\'t accept  [arg-type]',
    ),
    ('Cannot infer value of type parameter "_U" of "_coconut_base_compose"  [misc]', "One of the functions in this composition can't be called with what the one before it returns  [misc]"),
    (
        'No overload variant of "_coconut_base_compose" matches argument types "int", "tuple[Callable[[int], str], int, bool]"  [call-overload]',
        "One of the functions in this composition can't be called with what the one before it returns  [call-overload]",
    ),
]

NEWEST_TYPECHECK_MESSAGES = [
    ('"data_items_of[tuple[int, str]]" is not assignable to "int"', '"tuple[int, str]" is not assignable to "int"'),
    # (the Never that the type of a field that's just a generic union is in a Union with)
    ('Type "Tree | _coconut_never_type_Tree" is not assignable to return type "int"', 'Type "Tree" is not assignable to return type "int"'),
    (
        'Type "Tree[A@Tree] | NoReturn | None" is not assignable to return type "Outer._coconut_never_type_Tree | Leaf[int]"',
        'Type "Tree[A@Tree] | None" is not assignable to return type "Leaf[int]"',
    ),
    ('Type "NoReturn" is not assignable to type "int"', 'Type "NoReturn" is not assignable to type "int"'),
    (
        'Argument 1 to "must_not_be_text_in_expr" has incompatible type "MatchedText[str]"; expected "MatchedText[object] | None"  [arg-type]',
        string_pattern_message("str") + "  [arg-type]",
    ),
    # (update sections)
    (
        'Argument of type "Literal[2]" cannot be assigned to parameter "_coconut_new_value" of type "str" in function "__call__"\n  "Literal[2]" is not assignable to "str"',
        'update gives something of type "str" a value of type "Literal[2]"\n  "Literal[2]" is not assignable to "str"',
    ),
    (
        'Argument 1 to "__call__" of "_coconut_update_target_t" has\nincompatible type "int"; expected "str"  [arg-type]',
        'update gives something of type "str" a value of type "int"  [arg-type]',
    ),
    # (the variables of comprehensions made out of map and filter)
    ('"_coconut_comp_x" is not defined, but "_coconut_comp_1_y" is', '"x" is not defined, but "y" is'),
    ('No overloads for "_coconut_caught" match the provided arguments', 'No overloads for "except" match the provided arguments'),
    (
        'Incompatible types in capture pattern (pattern captures type "list[int]", variable has type "Iterator[int]")  [assignment]',
        'Incompatible types in capture pattern (pattern captures type "list[int]", variable has type "Iterator[int]")  [assignment]',
    ),
    (
        'Class "tuple[Any | None, Any | None, fallback=_coconut_patterns.Expected[Any, Any]]" has no attribute "value"  [misc]',
        'Class "tuple[Any | None, Any | None, fallback=Expected[Any, Any]]" has no attribute "value"  [misc]',
    ),
    (
        'No overload variant of "__call__" of "_coconut_collectby_func" matches argument types "str", "list[int]"  [call-overload]',
        'No overload variant of "__call__" of "collectby" matches argument types "str", "list[int]"  [call-overload]',
    ),
    (
        'Argument of type "int" cannot be assigned to parameter "index" of type "slice" in function "_coconut_iter_getitem"',
        'Argument of type "int" cannot be assigned to parameter "index" of type "slice" in function "$[]"',
    ),
    ('Type "(_coconut_match_arg_0: Any, x: int, /) -> Any"', 'Type "(arg0: Any, x: int, /) -> Any"'),
    ('parameter "_func" of type "_coconut_right_section[Any] | _coconut_left_section[Any]"', 'parameter "_func" of type "operator section"'),
]

# (from Coconut's test_typecheck_messages)
FOREIGN_TYPECHECK_MESSAGES = [
    (
        'Argument of type "map[int]" cannot be assigned to parameter "xs" of type "Sequence[int]" in function "total"\n  "map[int]" is not assignable to "Sequence[int]"',
        'Argument of type "map[int]" cannot be assigned to parameter "xs" of type "Sequence[int]" in function "total"'
        ' (this is only iterable, not a sequence, so put it in a list first, as in "... |> list")'
        '\n  "map[int]" is not assignable to "Sequence[int]"',
    ),
    (
        'Cannot access attribute "append" for class "Sequence[int]"\n  Attribute "append" is unknown',
        'Cannot access attribute "append" for class "Sequence[int]"'
        ' (a "int[]" can be any kind of sequence, including ones that can\'t change, so use "list[int]" for a list)'
        '\n  Attribute "append" is unknown',
    ),
    ('Cannot access attribute "map" for class "list[int]"', 'Cannot access attribute "map" for class "list[int]" (use "xs |> map$(f)" instead)'),
    (
        '"list[int]" has no attribute "push"; maybe "pop"?  [attr-defined]',
        '"list[int]" has no attribute "push"; maybe "pop"? (use "xs.append(x)" instead)  [attr-defined]',
    ),
    ('Cannot access attribute "map" for class "Box[int]"', 'Cannot access attribute "map" for class "Box[int]"'),
    (
        'Generator has incompatible item type "int | list[int]";\nexpected "Iterable[Any]"  [misc]',
        'Generator has incompatible item type "int | list[int]";\nexpected "Iterable[Any]"'
        ' (if this is from "::", both sides of it have to be iterable, so to add one item to an iterable, put the item in brackets, as in "[x] :: xs")  [misc]',
    ),
    ('got "Expected[Expected[int, BaseException], ValueError]"', 'got "Expected[Expected[int], ValueError]"'),
    ('got "Expected[int, KeyError | BaseException]"', 'got "Expected[int, KeyError | BaseException]"'),
]
EMPTY_TUPLE_TYPE_MESSAGE = 'Expected class but received "tuple[()]"'


def test_pattern_scopes():
    # names that the patterns of matches sections and with statements bind are only used where those patterns say
    scopes = FileScopes("""
data Point(x, y)
is_diagonal = (. matches Point(a, ==a))
not_origin = (. not matches Point(0, 0))
attribute = (.matches)
match with open("f") as Point(b, c):
    print(b, c)
async def f(cm):
    async match with cm as Point(d, _):
        print(d)
    match async with cm as Point(e, _):
        print(e)
""")
    binds = {}
    loads = {}
    for use in scopes.all_uses():
        (binds if use.kind == "bind" else loads).setdefault(use.name, []).append(use)
    assert "matches" in loads and [use.kind for use in loads["matches"]] == ["attr"]  # (only .matches is a name)
    for name in "abcde":
        assert len(binds[name]) == len(loads[name]) == 1, name
        assert scopes.lookup(name, loads[name][0].scope) == [binds[name][0].info], name
    assert len(loads["Point"]) == 5


def test_not_pattern_scopes():
    # names that a not pattern binds stay inside of it, but it can use the ones that what comes before it binds
    scopes = FileScopes("""
_a = 1
def f(v):
    match v:
        case (n, not [n, _a, ==_a]) as pair:
            return n, pair, _a
""")
    found = {}
    for use in sorted(scopes.all_uses(), key=lambda use: (use.line, use.col)):
        found.setdefault(use.name, []).append(scopes.lookup(use.name, use.scope))
    outer, bound, loaded, returned = found["_a"]
    assert outer == returned != bound == loaded
    assert found["n"][0] == found["n"][1] == found["n"][2]
    assert len(found["pair"]) == 2 and found["pair"][0] == found["pair"][1]


def test_typecheck_messages():
    # type checkers' messages are put in terms of the Coconut code rather than Coconut's internals
    from coconut_ls.typecheck_messages import clean_message, mentions_internals
    for message, cleaned in TYPECHECK_MESSAGES + UNION_TYPECHECK_MESSAGES + NEWER_TYPECHECK_MESSAGES + SECTION_TYPECHECK_MESSAGES + DATA_METHOD_TYPECHECK_MESSAGES + STRING_PATTERN_TYPECHECK_MESSAGES + NEWEST_TYPECHECK_MESSAGES + FOREIGN_TYPECHECK_MESSAGES + COMPOSITION_TYPECHECK_MESSAGES:
        assert clean_message(message) == cleaned, message
    assert mentions_internals('"_coconut_case_def_exhaustiveness_check_0"') and mentions_internals('Import "__coconut__" could not be resolved')
    assert not mentions_internals('"is_coconut_file" is not defined')


def test_composition_errors_are_shown_once():
    # (from Coconut's test_typecheck_messages)
    from coconut_ls.typecheck_messages import CopiedErrors, clean_message, has_internal_notes
    copied_errors = CopiedErrors()
    errs = [clean_message('Cannot infer value of type parameter "' + typevar + '" of "_coconut_base_compose"  [misc]') for typevar in ("_T", "_U")]
    errs.append(clean_message('No overload variant of "_coconut_base_compose" matches argument type "int"  [call-overload]'))
    assert [copied_errors.is_copy(err, "c.coco", ["f ..> g  #1"], 0) for err in errs] == [False, True, True]
    assert all(has_internal_notes(err) for err in errs) and not has_internal_notes('"int" has no attribute "index"')


def test_each_typecheck_error_is_shown_once():
    # (from Coconut's test_typecheck_messages)
    from coconut_ls.typecheck_messages import CopiedErrors, clean_message, drop_covered_overload_errors
    copied_errors = CopiedErrors()

    def arg_err(explanation, arg="f"):
        return f'Argument of type "{arg}" cannot be assigned to parameter "function" of type "(_T1@__new__) -> _T@map" in function "__new__"\n  {explanation}'
    call_lines = ["map(f, xs); map(g, xs)  #1", "map(f, xs)  #2"]
    assert [
        copied_errors.is_copy(err, "c.coco", call_lines, i)
        for err, i in (
            (arg_err('Type "f" is not assignable to type "(int) -> str"'), 0),
            (arg_err('Type "f" is not assignable to type "(_T1@__new__) -> _T@map"'), 0),
            (arg_err('Type "g" is not assignable to type "(int) -> str"', arg="g"), 0),
            (arg_err('Type "f" is not assignable to type "(int) -> str"'), 1),
        )
    ] == [False, True, False, False]

    # (Pyright says both that no overload matches and what's wrong for the one that could have been meant)
    def pyright_diag(message, start, end, file="c.py", rule="reportArgumentType"):
        return {
            "file": file,
            "severity": "error",
            "message": message,
            "rule": rule,
            "range": {"start": {"line": start, "character": 4}, "end": {"line": end, "character": 9}},
        }
    no_overloads = 'No overloads for "f" match the provided arguments'
    covered = pyright_diag(no_overloads, 1, 3, rule="reportCallIssue")
    explained = pyright_diag(no_overloads + "\n  Argument types: (int)", 1, 3, rule="reportCallIssue")
    in_call = pyright_diag('Argument of type "int" cannot be assigned', 2, 2)
    in_other_file = pyright_diag('Argument of type "int" cannot be assigned', 2, 2, file="d.py")
    outside = pyright_diag('Argument of type "int" cannot be assigned', 4, 4)
    assert drop_covered_overload_errors([covered, in_call]) == [in_call]
    for kept in ([explained, in_call], [covered, in_other_file], [covered, outside], [covered]):
        assert drop_covered_overload_errors(kept) == kept
    # (other than for fmap, where what could have been meant is always an array)
    covered_fmap = pyright_diag('No overloads for "fmap" match the provided arguments', 1, 3, rule="reportCallIssue")
    not_an_array = pyright_diag('Argument of type "int" cannot be assigned to parameter "obj" of type "_coconut_array" in function "fmap"', 2, 2)
    assert drop_covered_overload_errors([covered_fmap, not_an_array]) == [covered_fmap]
    assert drop_covered_overload_errors([covered_fmap, not_an_array, in_call]) == [in_call]
    assert drop_covered_overload_errors([not_an_array]) == [not_an_array]
    assert "one (key, value) tuple at a time" in clean_message(covered_fmap["message"])


def test_tuple_type_messages():
    # type checkers' suggestions of how to write the type of a tuple only use syntax that the installed Coconut can parse
    from coconut_ls.typecheck_messages import clean_message
    from lsp_client import coconut_compiles
    has_empty_tuple_type = coconut_compiles("x: (;) = ()\n")
    for message, cleaned in TUPLE_TYPE_MESSAGES:
        assert clean_message(message) == (cleaned if has_empty_tuple_type else cleaned.replace("(;)", "Tuple[()]")), message
    # (which is only suggested where it works)
    empty_tuple_type_hint = ' (if you meant the type of an empty tuple, write "(;)" instead of "()")'
    assert clean_message(EMPTY_TUPLE_TYPE_MESSAGE) == EMPTY_TUPLE_TYPE_MESSAGE + (empty_tuple_type_hint if has_empty_tuple_type else "")
    assert coconut_compiles("from typing import Tuple\nx: (int; str) = (1, '')\ny: Tuple[()] = ()\n")


def test_unchecked_annotation_notes():
    # MyPy's notes that it isn't checking an annotation, since it's in a function with none in its signature, are only
    #  shown for annotations in the Coconut code, not for those of the variables that Coconut's compiled code uses
    from coconut_ls.typecheck import parse_mypy_output
    source = "def f(x):\n    match x:\n        case int(_):\n            pass\n    y: int = x\n"
    compiled = (
        "def f(x):  #1 (line in Coconut source)\n"
        "    _coconut_case_match_to_0 = x  #2 (line in Coconut source)\n"
        "    _coconut_case_match_check_0 = False  # type: _coconut.bool  #3 (line in Coconut source)\n"
        "    y = x  # type: int  #5 (line in Coconut source)\n"
    )
    target = os.path.abspath("typed.py")
    note = "By default the bodies of untyped functions are not checked, consider using --check-untyped-defs"
    output = "\n".join(target + ":" + str(line) + ":5: note: " + note + "  [annotation-unchecked]" for line in (3, 4))
    shown = [(d["range"]["start"]["line"], d["message"]) for d in parse_mypy_output(output, target, source, compiled)]
    assert shown == [(4, note)], shown


def test_ignore_comment_notes():
    # MyPy's notes that a type: ignore comment doesn't cover the error on its line aren't shown for the comments that
    #  Coconut puts on the definitions of methods, but are for the same comments anywhere else, and for any others
    from coconut_ls.typecheck_messages import is_internal_note
    for codes, is_own in (("misc", True), ("override, unused-ignore", True), ("override", False), ("arg-type, misc", False)):
        note = 'Error code "arg-type" not covered by "type: ignore[' + codes + ']" comment'
        for line, on_method in (("    def f(self: U) -> int:  #1", True), ("    @overload  #1", True), ("    y = f(1)  #1", False)):
            assert is_internal_note(note, [line], 0) is (is_own and on_method), (codes, line)
        assert not is_internal_note(note, ["def f(x): pass"], 1)
    # (or for the ones that it puts on the calls of the functions of view patterns)
    view_note = 'Error code "attr-defined" not covered by "type: ignore[arg-type, call-overload, unused-ignore]" comment'
    for line, is_own in (("    _coconut_view_result_0 = (f)(x)  #1", True), ("    y = f(1)  #1", False)):
        assert is_internal_note(view_note, [line], 0) is is_own, line
    # (nor are its errors about the variables that Coconut splits up nested calls into for type checkers)
    for name, is_own in (("_coconut_stage_12", True), ("_coconut_lambda_0", True), ("xs", False)):
        assert is_internal_note('Need type annotation for "' + name + '"  [var-annotated]', ["    " + name + " = list()"], 0) is is_own, name
    # (nor are its errors about the variance of a class's type parameters, which is inferred, unlike that of a TypeVar)
    variance_error = 'Invariant type variable "T" used in\nprotocol where covariant one is expected  [misc]'
    for line, is_own in (
        ("    class P(typing.Protocol, _coconut.typing.Generic[_coconut_typevar_T_0]):  #1", True),
        ("class P(typing.Protocol[T]):  #1", False),
    ):
        assert is_internal_note(variance_error, [line], 0) is is_own, line


def test_type_alias_class_errors():
    # type checkers don't know that Coconut's isinstance takes type aliases, but other errors about what it takes are right
    from coconut_ls.typecheck_messages import CopiedErrors
    mypy_error = 'Argument 2 to "isinstance" has incompatible type\n"TypeAliasType"; expected "_ClassInfo"  [arg-type]'
    pyright_error = (
        'Argument of type "TypeAliasType" cannot be assigned to parameter "class_or_tuple" of type "_ClassInfo" in function "isinstance"\n'
        '  Type "TypeAliasType" is not assignable to type "_ClassInfo"\n    "TypeAliasType" is not assignable to "type"'
    )
    for error, is_wrong in (
        (mypy_error, True),
        (mypy_error.replace('"TypeAliasType"', '"tuple[type[int], TypeAliasType]"'), True),
        (mypy_error.replace("TypeAliasType", "int"), False),
        (pyright_error, True),
        (pyright_error.replace("TypeAliasType", "int"), False),
    ):
        assert CopiedErrors().is_copy(error, "c.coco", ["isinstance(x, A)  #1"], 0) is is_wrong, error
        assert not CopiedErrors().is_copy(error, "c.coco", ["py_isinstance(x, A)  #1"], 0), error
    generic_error = "Parameterized generics cannot be used with class or instance checks  [misc]"
    for line_ind in (0, 1):
        copied_errors = CopiedErrors([(("c.coco", line_ind), mypy_error)])
        assert copied_errors.is_copy(generic_error, "c.coco", ["isinstance(x, A)  #1"], 0) is (line_ind == 0)
    # (nor does Pyright always know the type of what an update section in a loop updates)
    update_error = 'Argument of type "Literal[5]" cannot be assigned to parameter "_coconut_new_value" of type "Never" in function "__call__"'
    for error, is_wrong in ((update_error, True), (update_error.replace("Never", "str"), False)):
        assert CopiedErrors().is_copy(error, "c.coco", ["x = _coconut_update(x)  #1"], 0) is is_wrong, error


def test_copied_errors():
    # type checkers check a case of a case def once for each of its type(...) signatures, so an error in it is only shown
    #  once, unless it's from another line or about something else
    from coconut_ls.typecheck import parse_pyright_output, parse_mypy_output
    source = "case def f:\n    type(x: int) -> int\n    type(x: str) -> str\n    case(x) = x.nope\n    case(x) = x.nope\n"
    compiled = (
        "def _coconut_case_check_0(x: int) -> int:  #4 (line in Coconut source)\n"
        "    return x.nope  #4 (line in Coconut source)\n"
        "def _coconut_case_check_1(x: str) -> str:  #4 (line in Coconut source)\n"
        "    return x.nope  #4 (line in Coconut source)\n"
        "def _coconut_case_check_2(x: int) -> int:  #5 (line in Coconut source)\n"
        "    return x.nope  #5 (line in Coconut source)\n"
    )
    target = os.path.abspath("typed.py")

    def pyright_diag(line, message, severity="error"):
        return {"file": target, "range": {"start": {"line": line, "character": 11}}, "message": message, "severity": severity}

    def shown(diagnostics):
        return sorted((diag["range"]["start"]["line"], diag["message"]) for diag in diagnostics)
    pyright_diags = [pyright_diag(line, 'Cannot access attribute "nope" for class "' + cls + '"') for line, cls in ((1, "int"), (3, "str"), (5, "int"))]
    assert shown(parse_pyright_output({"generalDiagnostics": pyright_diags}, target, source, compiled)) == [
        (line, 'Cannot access attribute "nope" for class "int"') for line in (3, 4)
    ]
    pyright_diags.append(pyright_diag(3, '"nope" is private'))
    assert len(parse_pyright_output({"generalDiagnostics": pyright_diags}, target, source, compiled)) == 3
    # (what reveal_type gives for each of them is always shown)
    revealed = [pyright_diag(line, 'Type of "x" is "' + cls + '"', "information") for line, cls in ((1, "int"), (3, "str"))]
    assert shown(parse_pyright_output({"generalDiagnostics": revealed}, target, source, compiled)) == [(3, 'Type of "x" is "int"'), (3, 'Type of "x" is "str"')]
    mypy_output = "\n".join(target + ":" + str(line) + ':12: error: "' + cls + '" has no attribute "nope"  [attr-defined]' for line, cls in ((2, "int"), (4, "str"), (6, "int")))
    assert shown(parse_mypy_output(mypy_output, target, source, compiled)) == [(line, '"int" has no attribute "nope"') for line in (3, 4)]


def test_fall_through_hints():
    # errors for functions that can end without returning anything say which match that's after, if it's certain
    from coconut_ls.typecheck import parse_pyright_output, parse_mypy_output
    from coconut_ls.worker import InProcessCompiler
    target = os.path.abspath("typed.py")
    pyright_message = 'Function with declared return type "int" must return value on all code paths\n  "None" is not assignable to "int"'
    source = "x = 1\ndef f(x: int | str) -> int:\n    {before}match x:\n        case int(): return 1\n{after}"
    case_hint = " (when no case of the match on line {ln} matches, the function ends without returning anything, so it needs more cases or an 'else:')"
    for before, after, hint in (
        ("", "", case_hint.format(ln=3)),
        ("y = x\n    ", "", case_hint.format(ln=4)),
        ("", "    print(x)\n", ""),
    ):
        code = source.format(before=before, after=after)
        compiled = InProcessCompiler().call("compile", {"code": code})["compiled"]
        line, = [i for i, compiled_line in enumerate(compiled.splitlines()) if compiled_line.startswith("def f(")]
        data = {"generalDiagnostics": [{
            "file": target, "range": {"start": {"line": line, "character": 4}}, "message": pyright_message, "severity": "error", "rule": "reportReturnType",
        }]}
        diag, = parse_pyright_output(data, target, code, compiled)
        assert diag["message"] == pyright_message.replace("paths", "paths" + hint) and diag["range"]["start"]["line"] == 1, diag
        diag, = parse_mypy_output(target + ":" + str(line + 1) + ":1: error: Missing return statement  [return]", target, code, compiled)
        assert diag["message"] == "Missing return statement" + hint and diag["code"] == "return", diag


def test_unneeded_ignore_reports():
    # Coconut's generated code (including the header) has type: ignore and pyright: ignore comments of its own,
    #  which aren't always needed, so only reports of comments in the Coconut code are shown, and then only if
    #  every line that the Coconut line compiles to (each of which gets a copy of the comment) leaves it unneeded
    from coconut_ls.typecheck import parse_pyright_output, parse_mypy_output
    source = "x = 1\ny = 2  # type: ignore\nz = (3,\n    4)  # type: ignore\n"
    compiled = (
        "from __coconut__ import *  # pyright: ignore[reportAssignmentType]\n"
        "x = 1  # pyright: ignore[reportRedeclaration]  #1 (line in Coconut source)\n"
        "y = 2  # type: ignore  #2 (line in Coconut source)\n"
        "z = (3,  # type: ignore  #3 (line in Coconut source)\n"
        "    4)  # type: ignore  #4 (line in Coconut source)\n"
        "z = (3, 4)  # type: ignore  #4 (line in Coconut source)\n"
    )
    target = os.path.abspath("typed.py")

    def pyright_diag(line, message, severity="warning", rule="reportUnnecessaryTypeIgnoreComment"):
        return {"file": target, "range": {"start": {"line": line, "character": 0}}, "message": message, "severity": severity, "rule": rule}
    data = {"generalDiagnostics": [
        pyright_diag(0, 'Unnecessary "# pyright: ignore" rule: "reportAssignmentType"'),
        pyright_diag(1, 'Unnecessary "# pyright: ignore" rule: "reportRedeclaration"'),
        pyright_diag(1, 'Type "int" is not assignable to declared type "str"', severity="error", rule="reportAssignmentType"),
        pyright_diag(2, 'Unnecessary "# type: ignore" comment'),
        pyright_diag(4, 'Unnecessary "# type: ignore" comment'),
    ]}
    shown = sorted((d["range"]["start"]["line"], d["message"]) for d in parse_pyright_output(data, target, source, compiled))
    assert shown == [(0, 'Type "int" is not assignable to declared type "str"'), (1, 'Unnecessary "# type: ignore" comment')], shown
    # (once every copy of the comment on the last line is unneeded, it's shown, once)
    data["generalDiagnostics"].append(pyright_diag(5, 'Unnecessary "# type: ignore" comment'))
    shown = sorted((d["range"]["start"]["line"], d["message"]) for d in parse_pyright_output(data, target, source, compiled))
    assert shown == [(0, 'Type "int" is not assignable to declared type "str"'), (1, 'Unnecessary "# type: ignore" comment'), (3, 'Unnecessary "# type: ignore" comment')], shown

    output = "\n".join([
        target + ':2:1: error: Unused "type: ignore" comment  [unused-ignore]',
        target + ':5:1: error: Unused "type: ignore" comment  [unused-ignore]',
    ])
    assert parse_mypy_output(output, target, source, compiled) == []
    output = "\n".join([
        target + ':3:1: error: Unused "type: ignore" comment  [unused-ignore]',
        target + ':5:1: error: Unused "type: ignore" comment  [unused-ignore]',
        target + ':6:1: error: Unused "type: ignore" comment  [unused-ignore]',
    ])
    shown = sorted((d["range"]["start"]["line"], d["message"]) for d in parse_mypy_output(output, target, source, compiled))
    assert shown == [(1, 'Unused "type: ignore" comment'), (3, 'Unused "type: ignore" comment')], shown
    # (the copies in code that's only for when not TYPE_CHECKING don't count, since type checkers never report those)
    source = "x = 1  # type: ignore\n"
    comments = "  # type: ignore  #1 (line in Coconut source)\n"
    for compiled, unneeded_lines, is_shown in (
        ("x = 1{c}if not TYPE_CHECKING: f(x){c}", (1,), True),
        ("x = 1{c}if not TYPE_CHECKING:{c}    if y:{c}        f(x){c}\n    f(y){c}g(x){c}", (1, 2, 7), True),
        ("x = 1{c}if not TYPE_CHECKING:{c}    if y:{c}        f(x){c}\n    f(y){c}g(x){c}", (1, 2), False),
        ("if TYPE_CHECKING:{c}    x = 1{c}    if y:{c}        f(x){c}    else:{c}        g(x){c}else:{c}    x = 2{c}", (1, 2, 3, 4, 5, 6, 7), True),
        ("if TYPE_CHECKING:{c}    x = 1{c}    if y:{c}        f(x){c}    else:{c}        g(x){c}else:{c}    x = 2{c}", (1, 2, 3, 4, 5, 7), False),
        ("if TYPE_CHECKING: x = 1{c}else: x = 2{c}if y:{c}    f(x){c}else: g(x){c}", (1, 3, 4, 5), True),
        ("if TYPE_CHECKING: x = 1{c}else: x = 2{c}if y:{c}    f(x){c}else: g(x){c}", (1, 3, 4), False),
    ):
        compiled = compiled.format(c=comments)
        output = "\n".join(target + ":" + str(line) + ':1: error: Unused "type: ignore" comment  [unused-ignore]' for line in unneeded_lines)
        shown = [(d["range"]["start"]["line"], d["message"]) for d in parse_mypy_output(output, target, source, compiled)]
        assert shown == ([(0, 'Unused "type: ignore" comment')] if is_shown else []), (compiled, unneeded_lines, shown)


def test_install_messages_match_coconut():
    # coconut_info and its helpers in compiler.py are ported from Coconut's coconut/lsp/compiler.py, so they should agree
    coconut_compiler = pytest.importorskip("coconut.lsp.compiler")
    if not hasattr(coconut_compiler, "coconut_install_info"):
        pytest.skip("the installed Coconut's language server doesn't say where Coconut is installed")
    from coconut_ls import compiler
    assert compiler.COCONUT_DISTRIBUTIONS == coconut_compiler.COCONUT_DISTRIBUTIONS
    assert compiler.coconut_install_info() == coconut_compiler.coconut_install_info()
    assert compiler.coconut_install_info(ImportError("No module named 'coconut'", name="coconut")) == coconut_compiler.coconut_install_info(ImportError("No module named 'coconut'", name="coconut"))
    base = {"python_executable": "/path with spaces/python", "coconut_version": None, "coconut_error": "ImportError: oops"}
    for fields in (
        {"coconut_installed": False, "coconut_location": None, "coconut_distribution": None, "coconut_editable": None},
        {"coconut_installed": True, "coconut_location": "/site/coconut", "coconut_distribution": "coconut-develop", "coconut_editable": None},
        {"coconut_installed": True, "coconut_location": "/site/coconut", "coconut_distribution": "coconut", "coconut_editable": None},
        {"coconut_installed": True, "coconut_location": "/src/coconut", "coconut_distribution": "coconut-develop", "coconut_editable": "/src"},
        {"coconut_installed": True, "coconut_location": "/src/coconut", "coconut_distribution": None, "coconut_editable": None},
    ):
        info = dict(base, **fields)
        assert compiler.coconut_unavailable_message(info) == coconut_compiler.coconut_unavailable_message(info), info
        for extras in (None, "lsp"):
            assert compiler.coconut_install_command(info, extras) == coconut_compiler.coconut_install_command(info, extras), info


def test_coconut_install_command():
    from coconut_ls.compiler import coconut_install_command
    exe = "/path with spaces/python"
    assert coconut_install_command({"python_executable": exe, "coconut_installed": False}) == '"' + exe + '" -m pip install --upgrade coconut'
    # (installing coconut where coconut-develop is installed would replace it with the latest release)
    assert coconut_install_command({"python_executable": exe, "coconut_installed": True, "coconut_distribution": "coconut-develop"}) == '"' + exe + '" -m pip install --upgrade coconut-develop'
    assert coconut_install_command({"python_executable": exe, "coconut_installed": True, "coconut_distribution": "coconut-develop"}, extras="lsp") == '"' + exe + '" -m pip install --upgrade "coconut-develop[lsp]"'
    # (upgrading an editable install would replace it with a copy from PyPI)
    assert coconut_install_command({"python_executable": exe, "coconut_installed": True, "coconut_distribution": "coconut-develop", "coconut_editable": "/src"}) == '"' + exe + '" -m pip install -e /src'
    # (not installed with pip: installing it with pip wouldn't change what's imported)
    assert coconut_install_command({"python_executable": exe, "coconut_installed": True}) is None


def test_typecheck_messages_match_coconut():
    # typecheck_messages.py is a copy of Coconut's coconut/typecheck_messages.py, so they should agree
    coconut_messages = pytest.importorskip("coconut.typecheck_messages")
    from coconut_ls.typecheck_messages import clean_message
    from lsp_client import coconut_has_union
    # (versions of Coconut from before union don't know about it, and likewise for the newer messages)
    has_newer_messages = hasattr(coconut_messages, "tuple_type_hints")
    for message, _ in (
        TYPECHECK_MESSAGES
        + (UNION_TYPECHECK_MESSAGES if coconut_has_union() else [])
        + (NEWER_TYPECHECK_MESSAGES + TUPLE_TYPE_MESSAGES if has_newer_messages else [])
        + (SECTION_TYPECHECK_MESSAGES if hasattr(coconut_messages, "CopiedErrors") else [])
        + (DATA_METHOD_TYPECHECK_MESSAGES if hasattr(coconut_messages, "tuple_method_hints") else [])
        + (STRING_PATTERN_TYPECHECK_MESSAGES if hasattr(coconut_messages, "text_check_regexes") else [])
        + (NEWEST_TYPECHECK_MESSAGES if hasattr(coconut_messages, "drop_covered_overload_errors") else [])
        + (FOREIGN_TYPECHECK_MESSAGES if hasattr(coconut_messages, "no_method_regexes") else [])
        + (COMPOSITION_TYPECHECK_MESSAGES if hasattr(coconut_messages, "has_internal_notes") else [])
    ):
        assert clean_message(message) == coconut_messages.clean_message(message), message
