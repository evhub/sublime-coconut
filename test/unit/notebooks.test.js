// Unit tests for notebooks.js (run with: node --test test/unit)

"use strict";

const test = require("node:test");
const assert = require("node:assert");
const notebooks = require("../../notebooks");

function notebook(metadata, ...languages) {
    const name = "/nb" + Math.random() + ".ipynb";
    return {
        uri: "file://" + name,
        metadata,
        getCells() {
            return languages.map((languageId, i) => ({
                document: { languageId, uri: { scheme: "vscode-notebook-cell", toString: () => "vscode-notebook-cell:" + name + "#" + i } },
            }));
        },
    };
}

const COCONUT = { metadata: { kernelspec: { name: "coconut", display_name: "Coconut", language: "coconut" }, language_info: { name: "coconut" } } };
const PYTHON = { metadata: { language_info: { name: "python" } } };

test("the language of a notebook", () => {
    assert.strictEqual(notebooks.notebookLanguage(COCONUT), "coconut");
    assert.strictEqual(notebooks.notebookLanguage(PYTHON), "python");
    assert.strictEqual(notebooks.notebookLanguage({ metadata: { kernelspec: { language: "Coconut" } } }), "coconut");
    assert.strictEqual(notebooks.notebookLanguage({ metadata: { kernelspec: { name: "coconut_py3" } } }), "coconut");
    assert.strictEqual(notebooks.notebookLanguage({ custom: COCONUT }), "coconut");  // (in older versions of VS Code)
    for (const metadata of [undefined, {}, { metadata: {} }, { metadata: { kernelspec: { name: "ir" }, language_info: { name: "" } } }]) {
        assert.strictEqual(notebooks.notebookLanguage(metadata), null);
    }
});

test("which cells are Coconut once the Coconut kernel is selected", () => {
    const tracker = new notebooks.KernelTracker();
    const changed = (document, metadata) => {
        document.metadata = metadata;
        return tracker.cellsToChange(document).map((cell) => cell.document.languageId);
    };
    const blank = notebook({}, "python", "markdown", "plaintext", "shellscript", "coconut");
    tracker.opened(blank);
    assert.deepStrictEqual(changed(blank, { metadata: { language_info: { name: "" } } }), []);
    assert.deepStrictEqual(changed(blank, COCONUT), ["python", "plaintext"]);
    // (only then, as a cell can be made a Python one afterwards)
    assert.deepStrictEqual(changed(blank, { ...COCONUT, cells: 1 }), []);
    assert.deepStrictEqual(changed(blank, PYTHON), []);
    assert.deepStrictEqual(changed(blank, COCONUT), ["python", "plaintext"]);
    // (nor in a notebook that was saved with the Coconut kernel)
    const saved = notebook(COCONUT, "coconut", "python");
    tracker.opened(saved);
    assert.deepStrictEqual(changed(saved, { ...COCONUT }), []);
    const other = notebook({ metadata: { language_info: { name: "R" } } }, "r", "python");
    tracker.opened(other);
    assert.deepStrictEqual(changed(other, COCONUT), ["r", "python"]);
});

test("the notebook that a document is in", () => {
    const first = notebook({}, "python");
    const second = notebook({}, "python", "coconut");
    const cell = second.getCells()[1].document;
    assert.strictEqual(notebooks.notebookOf(cell, [first, second]), second);
    assert.strictEqual(notebooks.notebookOf(cell, [first]), undefined);
    assert.strictEqual(notebooks.isCell(cell), true);
    const file = { uri: { scheme: "file", toString: () => "file:///a.coco" } };
    assert.strictEqual(notebooks.notebookOf(file, [first, second]), undefined);
    assert.strictEqual(notebooks.isCell(file), false);
});
