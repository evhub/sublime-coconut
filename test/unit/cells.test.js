// Unit tests for cells.js (run with: node --test test/unit)

"use strict";

const test = require("node:test");
const assert = require("node:assert");
const cells = require("../../cells");

function lines(text) {
    return text.split("\n");
}

function statementTexts(text) {
    const ls = lines(text);
    return cells.topLevelStatements(ls).map((s) => ls.slice(s.start, s.end + 1).join("\n"));
}

test("cell markers", () => {
    for (const marker of ["# %%", "#%%", "# %% [markdown]", "  # %% setup", "# <codecell>", "# In[1]", "# In[ ]"]) {
        assert.ok(cells.isCellMarker(marker), marker);
    }
    for (const line of ["", "x = 1  # %%", "# %", "#", "print('# %%')"]) {
        assert.ok(!cells.isCellMarker(line), line);
    }
});

test("no markers means no cells", () => {
    assert.deepStrictEqual(cells.findCells(lines("x = 1\ny = 2")), []);
});

test("cells", () => {
    const found = cells.findCells(lines("import math\n\n# %%\nx = 1\n\n# %% [markdown]\n# notes\n# %%\ny = 2"));
    assert.deepStrictEqual(found, [
        { start: 0, bodyStart: 0, end: 1, markdown: false },
        { start: 2, bodyStart: 3, end: 4, markdown: false },
        { start: 5, bodyStart: 6, end: 6, markdown: true },
        { start: 7, bodyStart: 8, end: 8, markdown: false },
    ]);
    assert.strictEqual(cells.cellIndexAt(found, 0), 0);
    assert.strictEqual(cells.cellIndexAt(found, 2), 1);
    assert.strictEqual(cells.cellIndexAt(found, 4), 1);
    assert.strictEqual(cells.cellIndexAt(found, 8), 3);
});

test("blank lines before the first marker aren't a cell", () => {
    const found = cells.findCells(lines("\n\n# %%\nx = 1"));
    assert.deepStrictEqual(found, [{ start: 2, bodyStart: 3, end: 3, markdown: false }]);
    assert.strictEqual(cells.cellIndexAt(found, 0), 0);
});

test("simple statements", () => {
    assert.deepStrictEqual(statementTexts("x = 1\ny = 2\n\nprint(x)"), ["x = 1", "y = 2", "print(x)"]);
});

test("blocks, with blank lines and comments inside them", () => {
    const code = "def f(x):\n    y = x + 1\n\n    # comment\n    return y\n\nz = f(1)";
    assert.deepStrictEqual(statementTexts(code), ["def f(x):\n    y = x + 1\n\n    # comment\n    return y", "z = f(1)"]);
});

test("comments at the start of a line inside a block don't end it", () => {
    const code = "if x:\n    a = 1\n# old code\n    b = 2\nc = 3";
    assert.deepStrictEqual(statementTexts(code), ["if x:\n    a = 1\n# old code\n    b = 2", "c = 3"]);
});

test("dedented clauses", () => {
    const code = "if x:\n    a\nelif y:\n    b\nelse:\n    c\ntry:\n    d\nexcept E:\n    e\nfinally:\n    f\nnext_thing";
    assert.deepStrictEqual(statementTexts(code), [
        "if x:\n    a\nelif y:\n    b\nelse:\n    c",
        "try:\n    d\nexcept E:\n    e\nfinally:\n    f",
        "next_thing",
    ]);
    // a name that merely starts with else isn't a clause
    assert.deepStrictEqual(statementTexts("if x:\n    a\nelsewhere = 1"), ["if x:\n    a", "elsewhere = 1"]);
});

test("decorators", () => {
    const code = "@memoize()\n@other\ndef f(x) = x\n@dec\nclass A:\n    pass\nb = 1";
    assert.deepStrictEqual(statementTexts(code), ["@memoize()\n@other\ndef f(x) = x", "@dec\nclass A:\n    pass", "b = 1"]);
});

test("brackets, backslashes, and triple-quoted strings", () => {
    const code = [
        "xs = [",
        "1,",
        "2,",
        "]",
        "y = 1 + \\",
        "2",
        "s = \"\"\"",
        "not = code",
        "",
        "# not a comment",
        "\"\"\"",
        "t = '(' + \"[\"  # )]",
        "u = 1",
    ].join("\n");
    assert.deepStrictEqual(statementTexts(code), [
        "xs = [\n1,\n2,\n]",
        "y = 1 + \\\n2",
        "s = \"\"\"\nnot = code\n\n# not a comment\n\"\"\"",
        "t = '(' + \"[\"  # )]",
        "u = 1",
    ]);
});

test("Coconut syntax", () => {
    const code = [
        "match [x, y] in point:",
        "    print(x)",
        "else:",
        "    print(\"no\")",
        "data Point(x, y):",
        "    def norm(self) = (self.x**2 + self.y**2)**0.5",
        "case def f:",
        "    case(0) = 1",
        "    case(n) = n * f(n-1)",
        "range(10) |> map$(.**2) |> list |> print",
    ].join("\n");
    assert.deepStrictEqual(statementTexts(code), [
        "match [x, y] in point:\n    print(x)\nelse:\n    print(\"no\")",
        "data Point(x, y):\n    def norm(self) = (self.x**2 + self.y**2)**0.5",
        "case def f:\n    case(0) = 1\n    case(n) = n * f(n-1)",
        "range(10) |> map$(.**2) |> list |> print",
    ]);
});

test("statementAt", () => {
    const ls = lines("x = 1\n\ndef f():\n    return 2\n\n");
    const statements = cells.topLevelStatements(ls);
    assert.deepStrictEqual(cells.statementAt(statements, 0), { start: 0, end: 0 });
    // a blank line between statements gives the next statement
    assert.deepStrictEqual(cells.statementAt(statements, 1), { start: 2, end: 3 });
    assert.deepStrictEqual(cells.statementAt(statements, 3), { start: 2, end: 3 });
    assert.strictEqual(cells.statementAt(statements, 5), null);
});

test("codeToRun", () => {
    assert.strictEqual(cells.codeToRun("\n    if x:\n        y\n\n    z  \n\n"), "if x:\n    y\n\nz");
    assert.strictEqual(cells.codeToRun("a\r\nb"), "a\nb");
    assert.strictEqual(cells.codeToRun("\n# just a comment\n\n"), "");
    assert.strictEqual(cells.codeToRun(""), "");
    assert.strictEqual(cells.codeToRun("\tx\n\ty"), "x\ny");
});

test("bracketedPaste", () => {
    assert.strictEqual(cells.bracketedPaste("a\nb"), "\x1b[200~a\nb\x1b[201~");
});
