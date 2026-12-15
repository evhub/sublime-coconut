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
    builtins += list(constants.coconut_exceptions)
    missing = [name for name in builtins if not highlighted_as_word(grammar, name)]
    assert missing == [], "Coconut built-ins that sublime_coconut/specification.py doesn't highlight: " + repr(missing)


def test_keywords_highlighted(grammar):
    # (keywords like copyclosure and recursive only go before def, so they're only highlighted there)
    missing = [
        name for name in constants.reserved_vars
        if not highlighted_as_word(grammar, name) and not highlighted_as_word(grammar, name, after="def f(x): pass")
    ]
    assert missing == [], "Coconut keywords that sublime_coconut/specification.py doesn't highlight: " + repr(missing)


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
