"""Tests that the syntax highlighting grammar keeps up with Coconut's built-ins, keywords, and string and collection prefixes.

These read the lists of built-ins and keywords from the installed Coconut, so a new
built-in or keyword in Coconut fails here until the grammar highlights it too.
"""

import os
import plistlib
import re

import pytest

constants = pytest.importorskip("coconut.constants")

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GRAMMAR_PATH = os.path.join(ROOT, "langs", "Coconut.tmLanguage")


def load_grammar():
    with open(GRAMMAR_PATH, "rb") as f:
        return plistlib.load(f)


def all_rules(grammar):
    """Every rule in the grammar (the top-level patterns and the repository), recursively."""
    stack = list(grammar["patterns"]) + list(grammar["repository"].values())
    while stack:
        rule = stack.pop()
        yield rule
        stack.extend(rule.get("patterns", []))


def compiled_regexes(grammar, key):
    """(rule, regex) for every rule's regex under key that Python's re can compile."""
    for rule in all_rules(grammar):
        regex = rule.get(key)
        if regex is None:
            continue
        try:
            yield rule, re.compile(regex)
        except re.error:
            # Oniguruma syntax that Python doesn't support; none of the rules tested here use it
            continue


def highlighted_as_word(grammar, word, after=""):
    """Whether some named rule, other than ones that match any name (like the rule for parameters), matches this
    word on its own (as in ' word '), or, given after, this word followed by after (as in ' word def f(x): pass')."""
    text = " " + word + " " + after
    for rule, regex in compiled_regexes(grammar, "match"):
        if "name" not in rule and "captures" not in rule:
            continue
        if regex.search(" not_a_coconut_name "):
            continue
        for m in regex.finditer(text):
            if m.group(0).strip() == word or after and m.group(0).split()[:1] == [word]:
                return True
    return False


@pytest.fixture(scope="module")
def grammar():
    return load_grammar()


def test_builtins_highlighted(grammar):
    builtins = [name for name in constants.coconut_specific_builtins if not name.startswith("_")]
    builtins += list(constants.coconut_exceptions) + list(constants.python_builtins) + list(constants.python_exceptions)
    missing = [name for name in builtins if not highlighted_as_word(grammar, name)]
    assert missing == [], "Coconut built-ins that sublime_coconut/specification.py doesn't highlight: " + repr(missing)


def test_keywords_highlighted(grammar):
    # (keywords like copyclosure and recursive only go before def, so they're only highlighted there)
    missing = [
        name for name in constants.reserved_vars
        if not highlighted_as_word(grammar, name) and not highlighted_as_word(grammar, name, after="def f(x): pass")
    ]
    assert missing == [], "Coconut keywords that sublime_coconut/specification.py doesn't highlight: " + repr(missing)


@pytest.mark.parametrize("line", [
    "match def fact(0) = 1",
    "case def size:",
    "yield def count():",
    "yield match def count(0):",
    "recursive case def size:",
])
def test_function_modifiers_highlighted(grammar, line):
    # at the start of a line, where the rule for functions has to win against the one for match, case, and yield elsewhere
    flow_rule, = [regex for rule, regex in compiled_regexes(grammar, "match") if rule.get("name", "").startswith("keyword.control.flow_block")]
    assert flow_rule.search(line) is None
    match = [m for rule, regex in compiled_regexes(grammar, "begin") for m in [regex.match(line)] if rule.get("name", "").startswith("meta.function.") and m]
    assert [m.group(1).split() + [m.group(2)] for m in match] == [line[:line.index("def") + 3].split()]
    for other in (line[:line.index("def")] + "(x):", "x = match y:", "yield default", "case defined:"):
        assert flow_rule.search(other) is not None, other


def class_keyword_spans(grammar, line):
    """The spans of line that some rule highlights as storage.type.class (the scope of class, data, and union)."""
    spans = set()
    for key, captures_key in (("match", "captures"), ("begin", "beginCaptures")):
        for rule, regex in compiled_regexes(grammar, key):
            names = {int(group): capture.get("name", "") for group, capture in rule.get(captures_key, {}).items()}
            if key == "match" and "name" in rule:
                names[0] = rule["name"]
            for m in regex.finditer(line + "\n"):
                for group, name in names.items():
                    if name.startswith("storage.type.class.") and m.group(group):
                        spans.add(m.span(group))
    return spans


@pytest.mark.parametrize("line", [
    "union Shape:",
    "    union Polygon:",
    "union Tree[T]:",
    "union Shape[T] from Base:",
    "union Shape from Base:",
    "\tunion  Shape :",
    ":union Shape:",
])
def test_union_statement_highlighted(grammar, line):
    start = line.index("union")
    assert (start, start + len("union")) in class_keyword_spans(grammar, line), line


@pytest.mark.parametrize("line", [
    # union is a soft keyword, so it's a name anywhere but at the start of a union statement
    "union = {1} | {2}",
    "x = xs.union(ys)",
    "xs.union(ys)",
    "union(a, b)",
    "union[0]",
    "union.x = 1",
    "\\union = 1",
    "print(union)",
    "def union(a, b) = a | b",
    "class union:",
    # (an expression on a line of its own, e.g. in brackets that span lines)
    "union in xs",
    "union  in xs",
    "union not in xs",
    "union is None",
    "union if cond else other",
    "    union for union in unions",
    "    union async for union in unions",
    "    union as u,",
    "union matches [_]",
])
def test_union_name_not_highlighted(grammar, line):
    spans = class_keyword_spans(grammar, line)
    for m in re.finditer(r"union", line):
        assert m.span() not in spans, line


@pytest.mark.parametrize("line", [
    # type expressions
    "x = type int?",
    "x = cast(type int?, x)",
    "    type int?,",
    "    type (int; str),",
    "x = type (int; str)",
    "x = type (int) -> str",
    "x = type ((int; str), () -> int) -> str",
    "x = type 'T'",
    "[type t? for t in types]",
    "x = :type (+)",
    "x = cast(:type (int -> str)[], x)",
    "return :type (+)",
    "class A(Box[type () -> int])",
    "class A(Box[type () -> int]):",
    "class Node(Box[type Node?]): pass",
    "class A(Box[(:type (+))])",
    "data D(x: int) from Box[type D?]",
    # type statements
    "type X = int?",
    "type X[T] = T?",
])
def test_type_keyword_highlighted(grammar, line):
    start = line.index("type")
    assert (start, start + len("type")) in class_keyword_spans(grammar, line), line


@pytest.mark.parametrize("line", [
    # type is an ordinary name (the built-in) wherever what comes after it could come after any other name
    "type(x)",
    "y = type (x)",
    "y = type(x).__name__",
    "y = type (f(x), {}) - (1)",
    "x.type",
    "x.type = y",
    "f(type=1)",
    "f(x, type = 1)",
    "type = 5",
    "type: int = 5",
    "\\type = 5",
    "isinstance(type, type)",
    "type [0]",
    "arr[:type(x)]",
    "arr[1:type]",
    "type in xs",
    "type is int",
    "type not in xs",
    "x if type else type or y",
    "[type for type in xs if type and x]",
    "[type async for type in xs]",
    "type matches [_]",
    "from x import type as t",
    "raise type from err",
    "type |> f",
    "def f(type, x: type = int):",
    "def type(x):",
    "class Meta(type):",
    "class Meta(type, Base):",
    "class type(Base):",
    "my_type x",
    "typed x",
])
def test_type_name_not_highlighted(grammar, line):
    spans = class_keyword_spans(grammar, line)
    for m in re.finditer(r"type", line):
        assert m.span() not in spans, line


def test_union_body_highlighted(grammar):
    # the with: block of a union is highlighted like any other with
    line = "    with:"
    start = line.index("with")
    with_scopes = [
        rule["name"] for rule, regex in compiled_regexes(grammar, "match")
        if "name" in rule and any(m.span() == (start, start + len("with")) for m in regex.finditer(line + "\n"))
    ]
    assert any(name.startswith("keyword.control.") for name in with_scopes), with_scopes
    assert class_keyword_spans(grammar, line) == set()
    # (a class variant of a union, class Name, has nothing after its name, so the class rule has to end at the end
    #  of its line, rather than go on into the next one)
    class_rule = next(rule for rule in grammar["patterns"] if rule.get("name", "").startswith("meta.class."))
    name_rule = grammar["repository"]["class_entity_name"]
    line = "    class Blob\n"
    name_end = re.compile(name_rule["end"]).match(line, line.index("Blob") + len("Blob"))
    assert name_end is not None and "\n" not in name_end.group(0)
    assert re.compile(class_rule["end"]).match(line, name_end.end()) is not None


@pytest.mark.parametrize("line, name", [
    ("def final f(x):", "f"),
    ("def final f(x) = x", "f"),
    ("async def final f(x):", "f"),
    ("recursive case def final f:", "f"),
    ("    def final method(self):", "method"),
    ("class final C:", "C"),
    ("class final C(Base):", "C"),
    ("data final Point(x, y)", "Point"),
    ("case data final Shape:", "Shape"),
    ("union final Shape:", "Shape"),
    ("union final Tree[T] from Base:", "Tree"),
])
def test_final_definition_highlighted(grammar, line, name):
    # the final in def final f, class final C, data final D, and union final U is highlighted as a keyword (as
    #  final is elsewhere), and the name after it is the name being defined, not final
    begin_rules = [
        rule for rule in grammar["patterns"]
        if rule.get("name", "").startswith(("meta.class.", "meta.function."))
    ]
    final_start = line.index("final")
    matched = False
    for rule in begin_rules:
        m = re.compile(rule["begin"]).match(line + "\n")
        if m is None:
            continue
        matched = True
        scopes = {
            m.span(int(group)): capture["name"] for group, capture in rule["beginCaptures"].items() if m.group(int(group))
        }
        assert scopes.get((final_start, final_start + len("final")), "").startswith("keyword.other."), (line, scopes)
        # (the rule for the name starts where the begin match ends)
        assert line[m.end():].startswith(name), (line, line[m.end():])
    assert matched, line


@pytest.mark.parametrize("prefix", [
    "", "b", "u", "r", "rb", "BR", "f", "rf", "t", "Rt", "tr",
    # d-strings (dedented, triple-quoted only) combine with r, b, f, and t in any order
    "d", "D", "db", "bd", "dr", "rd", "dbr", "rbd", "df", "fd", "dt", "td", "drf", "tdr",
])
def test_string_prefixes(grammar, prefix):
    for quote in ('"""', "'''") + (() if "d" in prefix.lower() else ('"', "'")):
        text = prefix + quote + "x" + quote
        matched = False
        for rule, regex in compiled_regexes(grammar, "begin"):
            m = regex.match(text)
            if m is not None and m.group(0) == prefix + quote and rule.get("name", "").startswith("string."):
                matched = True
                break
        assert matched, "no string rule starts at " + repr(text)


@pytest.mark.parametrize("prefix", [
    "", "s", "S", "m", "f", "fs", "sf", "SF", "d", "D", "fd", "df", "FD", "Df",
])
def test_collection_prefixes(grammar, prefix):
    """Set, multiset, frozenset, dict, and frozendict literals: s{}, m{}, fs{}, d{}, fd{}, etc."""
    text = prefix + "{1: 2}"
    matched = False
    for rule, regex in compiled_regexes(grammar, "begin"):
        m = regex.match(text)
        if m is not None and m.group(0) == prefix + "{" and rule.get("name", "").startswith("meta.structure.dictionary."):
            matched = (m.group(1) or "") == prefix
            break
    assert matched, "no collection rule highlights the prefix of " + repr(text)
