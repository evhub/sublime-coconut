"""Tests that the syntax highlighting grammar keeps up with Coconut's built-ins, keywords, and string and collection prefixes.

These read the lists of built-ins and keywords from the installed Coconut, so a new
built-in or keyword in Coconut fails here until the grammar highlights it too. How code is
highlighted is tested with the regex engine that editors use in test/unit/grammar.test.js.
"""

import os
import plistlib
import re
import sys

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


def python_regex(regex):
    """The regex with each lookbehind that has alternatives of different lengths split up, since Python doesn't support those."""
    def split(m):
        kind, alts = m.group(1), m.group(2).split("|")
        lookbehinds = ["(?<" + kind + alt + ")" for alt in alts]
        return "".join(lookbehinds) if kind == "!" else "(?:" + "|".join(lookbehinds) + ")"
    return re.sub(r"\(\?<([=!])((?:\\.|\[(?:\\.|[^]\\])*\]|[^\\()[|])+(?:\|(?:\\.|\[(?:\\.|[^]\\])*\]|[^\\()[|])+)+)\)", split, regex)


def compiled_regexes(grammar, key):
    """(rule, regex) for every rule's regex under key that Python's re can compile."""
    for rule in all_rules(grammar):
        regex = rule.get(key)
        if regex is None:
            continue
        try:
            yield rule, re.compile(python_regex(regex))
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


def test_grammar_matches_specification(grammar):
    """langs/Coconut.tmLanguage has to be what build.py makes from sublime_coconut/specification.py."""
    sys.path.insert(0, ROOT)
    try:
        from sublime_coconut.specification import syntax as specification
    finally:
        sys.path.remove(ROOT)

    def convert(value, key=None):
        # what tmtools does
        if isinstance(value, dict):
            return {str(k): convert(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [convert(item) for item in value]
        return value.format(NAME="Coconut", SCOPE="coconut") if key in ("name", "contentName", "scopeName") else value

    patterns = specification["patterns"]
    assert convert(dict(specification, patterns=[patterns[key] for key in sorted(patterns)])) == grammar


def test_lookbehinds(grammar):
    """Old versions of Oniguruma, which Sublime Text might use, don't allow \\b in lookbehinds."""
    for key in ("match", "begin", "end"):
        for rule in all_rules(grammar):
            assert not re.search(r"\(\?<[=!][^()]*(?:\([^()]*\)[^()]*)*\\b", rule.get(key, "")), rule[key]


def test_builtins_highlighted(grammar):
    builtins = [name for name in constants.coconut_specific_builtins if not name.startswith("_")]
    builtins += list(constants.coconut_exceptions) + list(constants.python_builtins) + list(constants.python_exceptions)
    missing = [name for name in builtins if not highlighted_as_word(grammar, name)]
    assert missing == [], "Coconut built-ins that sublime_coconut/specification.py doesn't highlight: " + repr(missing)


# most of Coconut's keywords are soft: they're only highlighted where they're not names
KEYWORD_EXAMPLES = {
    "data": "data Point(x, y)",
    "union": "union Shape:",
    "type": "type X = int",
    "match": "match x in y:",
    "case": "case x:",
    "cases": "cases x:",
    "where": "x = y where:",
    "then": "x = if a then b else c",
    "matches": "x matches y",
    "final": "final x = 1",
    "operator": "operator !!",
    "lazy": "lazy import x",
    "addpattern": "addpattern def f(x): pass",
    "copyclosure": "copyclosure def f(x): pass",
    "recursive": "recursive def f(x): pass",
}


def highlighted_as_keyword(grammar, word):
    """Whether some rule gives the word the scope of a keyword in its example (or, if it doesn't have one, on its own)."""
    text = KEYWORD_EXAMPLES.get(word, " " + word + " ")
    for key, captures_key in (("match", "captures"), ("begin", "beginCaptures")):
        for rule, regex in compiled_regexes(grammar, key):
            names = {int(group): capture["name"] for group, capture in rule.get(captures_key, {}).items() if "name" in capture}
            if key == "match" and "name" in rule:
                names[0] = rule["name"]
            for m in regex.finditer(text):
                if any(name.startswith(("keyword.", "storage.")) and word in (m.group(group) or "").split() for group, name in names.items()):
                    return True
    return False


def test_keywords_highlighted(grammar):
    missing = [name for name in constants.reserved_vars if not highlighted_as_keyword(grammar, name)]
    assert missing == [], "Coconut keywords that sublime_coconut/specification.py doesn't highlight: " + repr(missing)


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
            # (there's another rule for ones in patterns in parameters, which don't have prefixes)
            matched = (m.group(1) or "") == prefix if regex.groups else not prefix
            if matched:
                break
    assert matched, "no collection rule highlights the prefix of " + repr(text)
