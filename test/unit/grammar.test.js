// Unit tests for langs/Coconut.tmLanguage, with what VS Code highlights with (run with: node --test test/unit)
// (server/tests/test_grammar.py checks that it has all of the installed Coconut's built-ins and keywords)

"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const oniguruma = require("vscode-oniguruma");
const textmate = require("vscode-textmate");

const GRAMMAR = path.join(__dirname, "..", "..", "langs", "Coconut.tmLanguage");

let loaded;

function loadGrammar() {
    loaded ??= (async () => {
        await oniguruma.loadWASM(fs.readFileSync(require.resolve("vscode-oniguruma/release/onig.wasm")));
        const registry = new textmate.Registry({
            onigLib: Promise.resolve({
                createOnigScanner: (patterns) => new oniguruma.OnigScanner(patterns),
                createOnigString: (string) => new oniguruma.OnigString(string),
            }),
            loadGrammar: async () => textmate.parseRawGrammar(fs.readFileSync(GRAMMAR, "utf8"), GRAMMAR),
        });
        return registry.loadGrammar("source.coconut");
    })();
    return loaded;
}

// for each line, its text, its tokens (each with where it starts and its scopes without .coconut, other than meta
//  scopes), and whether something on it goes on in the next line
async function tokenize(code) {
    const grammar = await loadGrammar();
    let state = textmate.INITIAL;
    return code.split("\n").map((text) => {
        const line = grammar.tokenizeLine(text, state);
        state = line.ruleStack;
        const tokens = line.tokens.map(({ startIndex, scopes }) => ({
            start: startIndex,
            scopes: scopes.slice(1).map((scope) => scope.replace(/\.coconut$/, "")),
        }));
        return { text, tokens, isOpen: state.depth > 1 };
    });
}

function scopesAt(line, column) {
    const { scopes } = line.tokens.findLast((token) => token.start <= column);
    return scopes.filter((scope) => !scope.startsWith("meta."));
}

const KEYWORD = /^(keyword\.(control|other|operator\.wordlike)|storage\.)/;

// check a line of code, given what each word in it (or other text, in order) should be: the start of its innermost scope, or
//  null if it should be a plain name
async function check(code, expected) {
    const lines = await tokenize(code);
    let row = 0;
    let column = 0;
    for (const [word, scope] of expected) {
        const pattern = new RegExp((/^\w/.test(word) ? "(?<!\\w)" : "") + word.replace(/[^\w\s]/g, "\\$&") + (/\w$/.test(word) ? "(?!\\w)" : ""), "g");
        let match = null;
        for (; row < lines.length; row++, column = 0) {
            pattern.lastIndex = column;
            match = pattern.exec(lines[row].text);
            if (match) {
                break;
            }
        }
        assert.ok(match, `${JSON.stringify(word)} isn't in ${JSON.stringify(code)}`);
        for (let i = match.index; i < match.index + word.length; i++) {
            const found = scopesAt(lines[row], i).at(-1);
            assert.ok(scope === null ? found === undefined : (found ?? "").startsWith(scope),
                `${JSON.stringify(word)} in ${JSON.stringify(code)} is ${found}, not ${scope}`);
        }
        column = match.index + word.length;
    }
}

const FUNCTION = "entity.name.function";
const CLASS = "entity.name.type.class";
const BASE = "entity.other.inherited-class";
const PARAMETER = "variable.parameter";
const TYPE_PARAMETER = "entity.name.type.parameter";
const DEF = "storage.type.function";
const MODIFIER = "storage.modifier.coroutine";
const DATA = "storage.type.class";
const FLOW = "keyword.control.flow_block_delimiters";
const IMPORT = "keyword.control.import";
const LOGICAL = "keyword.operator.wordlike";
const OTHER = "keyword.other";
const OPERATOR = "keyword.operator";
const TYPE = "support.type";
const NUMBER = "constant.numeric";
const STRING = "string.quoted";

test("function definitions", async () => {
    await check("def f(x: int, y: str = 'a', *args, **kwargs) -> int = x", [
        ["def", DEF], ["f", FUNCTION], ["x", PARAMETER], ["int", TYPE], ["y", PARAMETER], ["str", TYPE], ["a", STRING],
        ["args", PARAMETER], ["kwargs", PARAMETER], ["->", OPERATOR], ["int", TYPE], ["=", OPERATOR], ["x", null],
    ]);
    await check("def f[T: int, *Ts](x: T) = x", [["f", FUNCTION], ["T", TYPE_PARAMETER], ["int", TYPE], ["Ts", TYPE_PARAMETER], ["x", PARAMETER], ["T", null]]);
    await check("async def f(x):", [["async", MODIFIER], ["def", DEF], ["f", FUNCTION], ["x", PARAMETER]]);
    await check("def final f(x):", [["def", DEF], ["final", OTHER], ["f", FUNCTION], ["x", PARAMETER]]);
    await check("def __add__(self, other):", [["__add__", "support.function.magic"], ["self", PARAMETER]]);
    await check("def \\print(x) = x", [["print", FUNCTION], ["x", PARAMETER]]);
    await check("def f(\n    x,  # (\n    y: int,\n) = 1", [["x", PARAMETER], ["# (", "comment"], ["y", PARAMETER], ["int", TYPE], ["1", NUMBER]]);
    for (const line of ["match def fact(0) = 1", "case def size:", "yield def count():", "yield match def count(0):", "recursive case def final size:"]) {
        const words = line.match(/\w+/g);
        const def = words.indexOf("def");
        const name = words.indexOf("final") === -1 ? def + 1 : def + 2;
        await check(line, [...words.slice(0, def).map((word) => [word, MODIFIER]), ["def", DEF], [words[name], FUNCTION]]);
    }
});

test("operator definitions", async () => {
    await check("def x `plus` y = x", [["def", DEF], ["x", PARAMETER], ["plus", FUNCTION], ["y", PARAMETER], ["x", null]]);
    await check("def (x: int) `plus` (y) = x", [["x", PARAMETER], ["int", TYPE], ["plus", FUNCTION], ["y", PARAMETER]]);
    await check("def self + other = other", [["self", PARAMETER], ["+", OPERATOR], ["other", PARAMETER], ["=", OPERATOR], ["other", null]]);
    await check("def (<+>)[T](x: T, y) = x", [["<+>", OPERATOR], ["T", TYPE_PARAMETER], ["x", PARAMETER], ["y", PARAMETER]]);
    await check("operator !!", [["operator", FLOW], ["!!", OPERATOR]]);
    await check("from ops import operator !!, x", [["import", IMPORT], ["operator", FLOW], ["!!", OPERATOR], ["x", null]]);
});

test("patterns in parameters", async () => {
    await check("match def f(0, 'a, b)', None, [x, 1.5], {'k': v}, Some(y)) = 2", [
        ["0", NUMBER], ["a, b)", STRING], ["None", "constant.language"], ["x", PARAMETER], ["1.5", NUMBER], ["k", STRING], ["v", PARAMETER],
        ["Some", null], ["y", PARAMETER], ["2", NUMBER],
    ]);
    await check("def f(int(x), y is str, z `isinstance` int, ==w, A.b if x > 1) = x", [
        ["int", TYPE], ["x", PARAMETER], ["y", PARAMETER], ["is", LOGICAL], ["str", TYPE], ["z", PARAMETER], ["isinstance", "support.function"],
        ["int", TYPE], ["w", null], ["A", null], ["b", null], ["if", FLOW], ["x", null], ["1", NUMBER], ["x", null],
    ]);
    await check("def f(func(x) -> y, (g) -> z) = 1", [["func", null], ["x", null], ["y", PARAMETER], ["g", null], ["z", PARAMETER]]);
    await check("    case(Leaf(n), \"b\") if n > 1 = n", [
        ["case", DEF], ["Leaf", null], ["n", PARAMETER], ["b", STRING], ["if", FLOW], ["n", null], ["1", NUMBER], ["n", null],
    ]);
    await check("    type(x: int) -> str\n    case(x) = 1", [["type", MODIFIER], ["x", PARAMETER], ["int", TYPE], ["str", TYPE], ["case", DEF], ["x", PARAMETER]]);
});

test("lambdas", async () => {
    await check("f = def (x) -> x", [["def", DEF], ["x", PARAMETER], ["->", OPERATOR], ["x", null]]);
    await check("xs |> map$(match def ([x, 1]) => x)", [["|>", OPERATOR], ["map", TYPE], ["match", MODIFIER], ["def", DEF], ["x", PARAMETER], ["1", NUMBER], ["x", null]]);
    await check("(x, y=1) => x", [["x", PARAMETER], ["y", PARAMETER], ["1", NUMBER], ["=>", OPERATOR], ["x", null]]);
    await check("f(x => x + 1)", [["x", PARAMETER], ["=>", OPERATOR], ["x", null]]);
    await check("def => x", [["def", DEF], ["=>", OPERATOR], ["x", null]]);
    await check("lambda x, *y: x", [["lambda", DEF], ["x", PARAMETER], ["y", PARAMETER], ["x", null]]);
});

test("class, data, and union definitions", async () => {
    await check("class A(B, m.C[D], metaclass=M):", [["class", DATA], ["A", CLASS], ["B", BASE], ["C", BASE], ["D", null], ["metaclass", PARAMETER], ["M", null]]);
    await check("class A[T](B[T]):", [["A", CLASS], ["T", TYPE_PARAMETER], ["B", BASE], ["T", null]]);
    await check("class final C(Base):", [["class", DATA], ["final", OTHER], ["C", CLASS], ["Base", BASE]]);
    // (nothing after the name or the fields, so that has to be the end of it)
    await check("    class Blob\n    data Point(x, y)\n    data Empty\nx = 1", [
        ["class", DATA], ["Blob", CLASS], ["data", DATA], ["Point", CLASS], ["x", PARAMETER], ["y", PARAMETER], ["data", DATA], ["Empty", CLASS], ["x", null], ["1", NUMBER],
    ]);
    await check("data Node[T](x: T = 0, *rest) from Tree[T], Base:", [
        ["data", DATA], ["Node", CLASS], ["T", TYPE_PARAMETER], ["x", PARAMETER], ["T", null], ["0", NUMBER], ["rest", PARAMETER], ["from", DATA], ["Tree", BASE], ["T", null], ["Base", BASE],
    ]);
    await check("match data Positive(int(x) if x > 0)", [["match", DATA], ["data", DATA], ["Positive", CLASS], ["int", TYPE], ["x", PARAMETER], ["if", FLOW], ["x", null]]);
    await check("case data final Shape:", [["data", DATA], ["final", OTHER], ["Shape", CLASS]]);
    await check("union Shape[T] from Base:", [["union", DATA], ["Shape", CLASS], ["T", TYPE_PARAMETER], ["from", DATA], ["Base", BASE]]);
    await check("union final Shape:\n    data A\n    with:\n        x = 1", [["union", DATA], ["final", OTHER], ["Shape", CLASS], ["data", DATA], ["A", CLASS], ["with", FLOW], ["x", null]]);
    await check("type Tree[T] = Leaf[T] | None", [["type", DATA], ["Tree", "entity.name.type"], ["T", TYPE_PARAMETER], ["Leaf", null], ["None", "constant.language"]]);
});

test("soft keywords as keywords", async () => {
    await check("match [x, 1] + xs in y:", [["match", FLOW], ["1", NUMBER], ["in", LOGICAL]]);
    await check("match (x, y) in z:", [["match", FLOW]]);
    await check(":match [x, y] = z", [["match", FLOW]]);
    await check("x = match (y, z):", [["match", FLOW]]);
    await check("[x match for Some(x) in xs]", [["match", FLOW], ["for", FLOW]]);
    await check("    case [x, 1]:", [["case", FLOW], ["1", NUMBER]]);
    await check("x = y where:\n    y = 1", [["where", FLOW], ["y", null]]);
    await check("x = if a then b else c", [["if", FLOW], ["then", FLOW], ["else", FLOW]]);
    await check("x matches [1, *_]", [["matches", LOGICAL], ["1", NUMBER]]);
    await check("x matches `. > 2`", [["matches", LOGICAL], ["2", NUMBER]]);
    await check("xs |> filter$(. matches Ok(_))", [["matches", LOGICAL]]);
    await check("xs |> filter$(. not matches 1)", [["not", LOGICAL], ["matches", LOGICAL], ["1", NUMBER]]);
    await check("match x:\n    case not Point(0, not None as y):\n        pass", [["not", LOGICAL], ["0", NUMBER]]);
    await check("x matches not [*_, 0, *_]", [["matches", LOGICAL], ["not", LOGICAL], ["0", NUMBER]]);
    await check("match with f() as Point(x, y):", [["match", FLOW], ["with", FLOW]]);
    await check("async match with f() as Point(x, y):", [["match", FLOW], ["with", FLOW]]);
    await check("match async with f() as Point(x, y):", [["match", FLOW], ["with", FLOW]]);
    await check("    case `. > 2`:", [["case", FLOW], ["2", NUMBER]]);
    await check("final x: int = 1", [["final", OTHER], ["x", null]]);
    await check("lazy from x import y", [["lazy", IMPORT], ["from", IMPORT]]);
    await check("except ValueError as e if e.x:", [["except", FLOW], ["ValueError", "support.type.exception"], ["as", OTHER], ["if", FLOW], ["x", null]]);
});

test("soft keywords as names", async () => {
    const names = ["data", "match", "case", "cases", "where", "then", "operator", "matches", "lazy", "final", "union"];
    for (const name of names) {
        for (const code of [
            `${name} = 1`, `x = ${name}`, `x = ${name} + 1`, `x.${name} = y.${name}(1)`, `f(${name}, x)`, `for ${name} in xs:`, `if ${name}:`,
            `x = ${name} if ${name} else 1`, `${name}.x`, `${name}[0]`, `\\${name} = 1`, `return ${name}`, `[${name} for ${name} in xs]`, `import ${name}`,
        ]) {
            for (const line of await tokenize(code)) {
                for (const match of line.text.matchAll(new RegExp(`\\b${name}\\b`, "g"))) {
                    const scope = scopesAt(line, match.index).at(-1) ?? "";
                    assert.ok(!KEYWORD.test(scope), `${name} in ${code} is ${scope}`);
                }
            }
        }
        await check(`def f(${name}, x=${name}):`, [[name, PARAMETER], [name, null]]);
        await check(`f(${name}=${name})`, [[name, PARAMETER], [name, null]]);
    }
    await check("if match(x) and match[0]:", [["match", null], ["match", null]]);
});

test("strings", async () => {
    // (each of these used to make the rest of the file part of the string)
    for (const string of ['r"["', "r'(?#'", 'r"""a # b"""', 'rf"\\\\"', "r'[\\']'", 'f"{x["a"]}"', 'f"{x != y}"', 'f"\\N{HYPHEN-MINUS}"', 'def f("(")']) {
        const [line, next] = await tokenize(string + "; x = 1\nx");
        assert.deepStrictEqual(scopesAt(line, string.length + 6), ["constant.numeric.integer_and_complex.decimal"], string);
        assert.ok(!line.isOpen && !next.isOpen, string);
    }
    await check("f'{xs |> map$(g) !r:>{w}} {{x}} a' + t'{y ?? 1}'", [["|>", OPERATOR], ["map", TYPE], ["{{", "constant.character.escape"], ["x", STRING], ["a", STRING], ["??", OPERATOR], ["1", NUMBER]]);
    // what's in the braces is code, not text
    const [line] = await tokenize("f'a{x + 1:>2}b'");
    for (const [text, isCode] of [["a", false], ["x", true], ["1", true], ["2", false], ["b", false]]) {
        const { scopes } = line.tokens.findLast((token) => token.start <= line.text.indexOf(text));
        assert.strictEqual(scopes.some((scope) => scope.startsWith("meta.embedded")), isCode, text);
    }
});

test("operators are whole tokens", async () => {
    const operators = "-> => |> |*> |**> |?> |?*> |?**> <| <*| <**| <?| <*?| <**?| .. ..> <.. ..*> <*.. ..**> <**.. ..?> <?.. ..?*> <*?.. ..?**> <**?.. " +
        ":: ?? ** // << >> &: || + - * / % ^ ~ @ $ | & == != <= >= < > |>= ..>= ::= ??= **= += -> → ⇒ ↦ ∘ ≤ ≠ × ∩";
    for (const operator of operators.split(" ")) {
        const [line] = await tokenize(`  ${operator} y`);
        assert.deepStrictEqual(line.tokens.map(({ start }) => start), [0, 2, 2 + operator.length], operator);
        assert.ok(scopesAt(line, 2).at(-1).startsWith(OPERATOR), operator);
    }
});

test("numbers", async () => {
    for (const number of ["0", "12_000", "0xFF", "0XfF", "0b10", "0B1", "0o17", "1.5", "1.", ".5", "1e10", "1.5e-10", "3j", "1.5i", "5.5⏨3"]) {
        const [line] = await tokenize(number + " + x");
        assert.deepStrictEqual(line.tokens.slice(0, 2).map(({ start }) => start), [0, number.length], number);
        assert.ok(scopesAt(line, 0)[0].startsWith(NUMBER), number);
    }
});

test("nothing goes on after the statement that it's in", async () => {
    const code = [
        "data Point(x, y)", "union Shape:", "    data Circle(r)", "case def area(shape: Shape) -> float:", "    type(shape: Circle) -> float", "    case(Circle(r)) if r > 0 = 3.14 * r**2",
        "    case _ = 0.0", "def f(x: int,", "      y=\"(\") -> int =", "    x + y where:", "        y = 1", "x = (| 1, 2 |) :: (| 3 |)", "\\\\y = 1", "\\(z = 1)",
        "async def g(x) = await x", "xs |> map$(def (x) -> x) |> filter$(.x > 1)", "x = y if y else []", "assert x `isinstance` int, \"it's\"", "from x import (y, z)", "%time f(x)", "!ls it's",
    ];
    const lines = await tokenize(code.join("\n") + "\n");
    for (const [i, { text, isOpen }] of lines.entries()) {
        assert.strictEqual(isOpen, text === "def f(x: int,", text);
        assert.ok(i === 0 || !/^\S/.test(text) || !scopesAt(lines[i], 0).some((scope) => /^(string|comment|entity|variable)/.test(scope)), text);
    }
});
