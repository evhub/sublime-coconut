// Integration tests: exercise the language server through VS Code's own APIs.

"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vscode = require("vscode");

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(description, fn, timeout = 60000) {
    const deadline = Date.now() + timeout;
    let last;
    while (Date.now() < deadline) {
        last = await fn();
        if (last) {
            return last;
        }
        await sleep(250);
    }
    throw new Error("timed out waiting for " + description + " (last value: " + JSON.stringify(last) + ")");
}

function positionOf(doc, needle, offset = 0) {
    const index = doc.getText().indexOf(needle);
    assert.ok(index >= 0, "couldn't find " + needle);
    return doc.positionAt(index + offset);
}

function hoverText(hovers) {
    return hovers.map((h) => h.contents.map((c) => (typeof c === "string" ? c : c.value)).join("\n")).join("\n");
}

const tests = {
    async "reports diagnostics"(doc) {
        const diags = await waitFor("diagnostics", () => {
            const d = vscode.languages.getDiagnostics(doc.uri);
            return d.length > 0 ? d : null;
        });
        assert.ok(diags.some((d) => d.message.includes("sys")), JSON.stringify(diags.map((d) => d.message)));
    },

    async "exactly one language server answers"(doc) {
        // the Python extension reports its interpreter during startup, restarting the language server while it's
        // still starting; that used to leave two servers running, so every hover appeared twice
        const position = positionOf(doc, "fmap", 1);
        await waitFor("a hover", async () => {
            const hovers = await vscode.commands.executeCommand("vscode.executeHoverProvider", doc.uri, position);
            return hovers.length > 0;
        });
        await sleep(5000);  // give any second server time to come up
        const hovers = await vscode.commands.executeCommand("vscode.executeHoverProvider", doc.uri, position);
        assert.strictEqual(hovers.length, 1, hoverText(hovers));
    },

    async "hover shows Coconut docs for built-ins"(doc) {
        const hovers = await vscode.commands.executeCommand("vscode.executeHoverProvider", doc.uri, positionOf(doc, "fmap", 1));
        const text = hoverText(hovers);
        assert.ok(text.includes("fmap") && text.includes("coconut.readthedocs.io"), text);
    },

    async "hover on user code"(doc) {
        const hovers = await vscode.commands.executeCommand("vscode.executeHoverProvider", doc.uri, positionOf(doc, "p.norm", 3));
        assert.ok(hoverText(hovers).includes("norm"));
    },

    async "go to definition"(doc) {
        const locs = await vscode.commands.executeCommand("vscode.executeDefinitionProvider", doc.uri, positionOf(doc, "Point(3", 1));
        assert.strictEqual(locs.length, 1);
        const loc = locs[0];
        const range = loc.range || loc.targetSelectionRange || loc.targetRange;
        assert.strictEqual(range.start.line, 3);
    },

    async "go to definition while the language server is restarting"(doc) {
        const restarted = vscode.commands.executeCommand("coconut.restartLanguageServer");
        const locs = await vscode.commands.executeCommand("vscode.executeDefinitionProvider", doc.uri, positionOf(doc, "Point(3", 1));
        assert.strictEqual(locs.length, 1);
        await restarted;
        const again = await vscode.commands.executeCommand("vscode.executeDefinitionProvider", doc.uri, positionOf(doc, "Point(3", 1));
        assert.strictEqual(again.length, 1);
    },

    async "go to type definition, implementations, and references"(doc) {
        const position = positionOf(doc, "p.norm");
        const types = await vscode.commands.executeCommand("vscode.executeTypeDefinitionProvider", doc.uri, position);
        assert.deepStrictEqual(types.map((loc) => (loc.range || loc.targetRange).start.line), [3]);
        if ((process.env.COCONUT_TEST_SERVER || "bundled") === "bundled") {  // (older versions of 'coconut --lsp' don't have these)
            const implementations = await vscode.commands.executeCommand("vscode.executeImplementationProvider", doc.uri, position.translate(0, 2));
            assert.strictEqual(implementations.length, 1);
        }
        const references = await vscode.commands.executeCommand("vscode.executeReferenceProvider", doc.uri, position);
        assert.strictEqual(references.length, 2);
    },

    async "document symbols"(doc) {
        const symbols = await vscode.commands.executeCommand("vscode.executeDocumentSymbolProvider", doc.uri);
        assert.deepStrictEqual(symbols.map((s) => s.name), ["Point", "add", "p"]);
        assert.deepStrictEqual(symbols[0].children.map((s) => s.name), ["norm"]);
    },

    async "completion while typing"(doc, editor) {
        const end = doc.lineAt(doc.lineCount - 1).range.end;
        await editor.edit((b) => b.insert(end, "\np.no"));
        const pos = doc.lineAt(doc.lineCount - 1).range.end;
        const list = await waitFor("completions", async () => {
            const result = await vscode.commands.executeCommand("vscode.executeCompletionItemProvider", doc.uri, pos);
            return result.items.some((i) => (i.label.label || i.label) === "norm") ? result : null;
        }, 20000);
        assert.ok(list);
        await vscode.commands.executeCommand("undo");
    },

    async "semantic highlighting, inlay hints, folding, selection ranges, and adding cases and imports"() {
        if ((process.env.COCONUT_TEST_SERVER || "bundled") !== "bundled") {
            return;  // (older versions of 'coconut --lsp' don't have these)
        }
        const file = path.join(vscode.workspace.workspaceFolders[0].uri.fsPath, "shapes.coco");
        const text = [
            "union Shape:",
            "    data Circle(radius: float)",
            "    data Rect(width: float, height: float)",
            "",
            "def area(shape: Shape) -> float = match shape:",
            "    case Circle(r) = math.pi * r**2",
            "",
        ].join("\n");
        fs.writeFileSync(file, text);
        const doc = await vscode.workspace.openTextDocument(file);
        await vscode.window.showTextDocument(doc);
        const applied = async (title, position) => {
            const action = await waitFor("the action to " + title, async () => {
                const actions = await vscode.commands.executeCommand(
                    "vscode.executeCodeActionProvider", doc.uri, new vscode.Range(position, position),
                );
                return actions.find((action) => action.title === title);
            });
            assert.ok(await vscode.workspace.applyEdit(action.edit));
            return doc.getText();
        };

        const legend = await vscode.commands.executeCommand("vscode.provideDocumentSemanticTokensLegend", doc.uri);
        const tokens = await waitFor("semantic tokens", () => vscode.commands.executeCommand("vscode.provideDocumentSemanticTokens", doc.uri));
        const kinds = {};
        for (let i = 0, line = 0, col = 0; i < tokens.data.length; i += 5) {
            const [lineDelta, colDelta, length, type, modifiers] = tokens.data.slice(i, i + 5);
            [line, col] = [line + lineDelta, lineDelta ? colDelta : col + colDelta];
            const name = doc.getText(new vscode.Range(line, col, line, col + length));
            kinds[name] = [legend.tokenTypes[type], ...legend.tokenModifiers.filter((_, j) => modifiers & 1 << j)].join(".");
        }
        assert.strictEqual(kinds.data, "keyword.declaring");
        assert.strictEqual(kinds.case, "keyword");
        assert.strictEqual(kinds.Shape, "enum");
        assert.strictEqual(kinds.Circle, "enumMember");
        assert.strictEqual(kinds.float, "type.defaultLibrary");

        const hints = await vscode.commands.executeCommand("vscode.executeInlayHintProvider", doc.uri, new vscode.Range(0, 0, doc.lineCount, 0));
        assert.deepStrictEqual(hints.map((hint) => [hint.position.line, hint.position.character, hint.label]), [[5, 17, ": float"]]);

        const folds = await vscode.commands.executeCommand("vscode.executeFoldingRangeProvider", doc.uri);
        assert.deepStrictEqual(folds.map((fold) => [fold.start, fold.end]), [[0, 2], [4, 5]]);

        const [selection] = await vscode.commands.executeCommand("vscode.executeSelectionRangeProvider", doc.uri, [positionOf(doc, "radius")]);
        const selected = [];
        for (let range = selection; range; range = range.parent) {
            selected.push(doc.getText(range.range));
        }
        assert.deepStrictEqual(selected.slice(0, 3), ["radius", "radius: float", "(radius: float)"]);

        assert.ok((await applied("Add the missing case Rect(width, height)", positionOf(doc, "Circle(r)"))).includes(
            "    case Rect(width, height) = (raise)(NotImplementedError())\n",
        ));
        assert.ok((await applied("Import 'math'", positionOf(doc, "math"))).startsWith("import math\n"));
        await vscode.commands.executeCommand("workbench.action.files.revert");
    },

    async "the project's configuration, and making the changes that Coconut suggests"() {
        const folder = vscode.workspace.workspaceFolders[0].uri.fsPath;
        const open = async (name, text) => {
            fs.writeFileSync(path.join(folder, name), text);
            const opened = await vscode.workspace.openTextDocument(path.join(folder, name));
            await vscode.window.showTextDocument(opened);
            return opened;
        };
        fs.writeFileSync(path.join(folder, "pyproject.toml"), "[tool.coconut]\ntarget = \"2.7\"\n");
        try {
            const walrus = await open("walrus.coco", "if (n := 10) > 5:\n    print(n)\n");
            await waitFor("an error about the target", () => vscode.languages.getDiagnostics(walrus.uri).find((d) => d.message.includes("target")));
        } finally {
            fs.unlinkSync(path.join(folder, "pyproject.toml"));
        }
        const fixable = await open("fixable.coco", "x = y = 1\nif x && y:\n    pass\n");
        await waitFor("an error with a fix", () => vscode.languages.getDiagnostics(fixable.uri).length > 0);
        await vscode.commands.executeCommand("editor.action.fixAll");
        await waitFor("the fix", () => fixable.getText() === "x = y = 1\nif x and y:\n    pass\n");
        await vscode.commands.executeCommand("workbench.action.files.save");
    },

    async "formatting a file with a syntax error"() {
        const file = path.join(vscode.workspace.workspaceFolders[0].uri.fsPath, "broken.coco");
        fs.writeFileSync(file, "x = (\n");
        const doc = await vscode.workspace.openTextDocument(file);
        // (which would be rejected if it were an error to show)
        const edits = await vscode.commands.executeCommand("vscode.executeFormatDocumentProvider", doc.uri, { tabSize: 4, insertSpaces: true });
        assert.ok(!edits || edits.length === 0, JSON.stringify(edits));
    },

    async "commands"() {
        const registered = await vscode.commands.getCommands(true);
        const { contributes } = vscode.extensions.getExtension("evhub.coconut").packageJSON;
        assert.deepStrictEqual(contributes.commands.map((c) => c.command).filter((command) => !registered.includes(command)), []);
    },

    async "a language server that can't be started or keeps crashing"(doc) {
        await vscode.window.showTextDocument(doc);
        const folder = vscode.workspace.workspaceFolders[0].uri.fsPath;
        const api = await vscode.extensions.getExtension("evhub.coconut").activate();
        const setting = (name, value) => vscode.workspace.getConfiguration("coconut").update("languageServer." + name, value, vscode.ConfigurationTarget.Workspace);
        const status = (description, icon, tooltip) => waitFor(description, () => {
            const shown = api.status();
            return shown.text.includes(icon) && (shown.tooltip.value || shown.tooltip).includes(tooltip);
        });
        await status("the language server", "$(check)", "Coconut");

        await setting("pythonPath", path.join(folder, "missing", "python"));
        await status("a language server that can't be started", "$(error)", "couldn't start");
        // (one that exits rather than answering)
        await setting("pythonPath", undefined);
        const python = process.env.COCONUT_TEST_PYTHON;
        await setting("command", [python, "-c", ""]);
        await status("a language server that exits", "$(error)", "couldn't start");

        const server = path.join(folder, "crashing_server.py");
        fs.writeFileSync(server, [
            "import json, sys",
            "length = int(sys.stdin.buffer.readline().split(b':')[1])",
            "while sys.stdin.buffer.readline().strip(): pass",
            "message = json.loads(sys.stdin.buffer.read(length).decode('utf-8'))",
            "answer = json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': {'capabilities': {}}}).encode('utf-8')",
            "sys.stdout.buffer.write(b'Content-Length: %d\\r\\n\\r\\n' % len(answer) + answer)",
            "sys.stdout.buffer.flush()",
            "sys.stdin.buffer.readline()",
        ].join("\n"));
        await setting("command", [python, server]);
        await status("a language server that keeps crashing", "$(error)", "keeps crashing");

        await setting("command", undefined);
        await status("the language server again", "$(check)", "Coconut");
        const locs = await vscode.commands.executeCommand("vscode.executeDefinitionProvider", doc.uri, positionOf(doc, "Point(3", 1));
        assert.strictEqual(locs.length, 1);
    },

    async "show compiled Python"(doc, editor) {
        await vscode.window.showTextDocument(doc);
        await vscode.commands.executeCommand("coconut.showCompiledPython");
        const compiled = await waitFor("compiled view", () => vscode.workspace.textDocuments.find(
            (d) => d.uri.scheme === "coconut-compiled" && d.getText().includes("class Point") && !d.getText().includes("(line in Coconut source)"),
        ), 20000);
        assert.strictEqual(compiled.languageId, "python");
    },

    async "run cells and statements in the Coconut interpreter"() {
        const folder = vscode.workspace.workspaceFolders[0].uri.fsPath;
        const file = path.join(folder, "cells.coco");
        fs.writeFileSync(file, [
            "# %%",
            "total = range(5) |> sum",
            "",
            "# %%",
            "def write(name, value):",
            "    with open(name, \"w\") as f:",
            "",
            "        f.write(str(value))",
            "",
            "write(\"cell_output.txt\", total)",
            "",
            "write(\"statement_output.txt\", total * 2)",
            "done = True",
            "",
        ].join("\n"));
        const doc = await vscode.workspace.openTextDocument(file);
        const editor = await vscode.window.showTextDocument(doc);
        const output = (name) => {
            try {
                return fs.readFileSync(path.join(folder, name), "utf8");
            } catch (err) {
                return null;
            }
        };

        const lenses = await vscode.commands.executeCommand("vscode.executeCodeLensProvider", doc.uri);
        assert.deepStrictEqual(lenses.map((l) => l.range.start.line + ": " + l.command.title), [
            "0: Run Cell", "0: Run Below", "3: Run Cell", "3: Run Above",
        ]);

        // the first cell, as its code lens runs it
        await vscode.commands.executeCommand("coconut.runCell", doc.uri, 0);
        // the second cell (with a blank line inside a block), from the cursor
        editor.selection = new vscode.Selection(5, 0, 5, 0);
        await vscode.commands.executeCommand("coconut.runCellAndAdvance");
        assert.strictEqual(await waitFor("the cell's output", () => output("cell_output.txt"), 120000), "10");
        assert.strictEqual(output("statement_output.txt"), "20");

        // the statement under the cursor, which then moves to the next statement
        fs.unlinkSync(path.join(folder, "statement_output.txt"));
        editor.selection = new vscode.Selection(11, 3, 11, 3);
        await vscode.commands.executeCommand("coconut.runSelection");
        assert.strictEqual(await waitFor("the statement's output", () => output("statement_output.txt")), "20");
        assert.strictEqual(editor.selection.active.line, 12);

        // a selection
        fs.unlinkSync(path.join(folder, "cell_output.txt"));
        editor.selection = new vscode.Selection(9, 0, 9, 32);
        await vscode.commands.executeCommand("coconut.runSelection");
        assert.strictEqual(await waitFor("the selection's output", () => output("cell_output.txt")), "10");
    },
};

async function run() {
    const folder = vscode.workspace.workspaceFolders[0].uri.fsPath;
    const doc = await vscode.workspace.openTextDocument(path.join(folder, "main.coco"));
    const editor = await vscode.window.showTextDocument(doc);
    assert.strictEqual(doc.languageId, "coconut");
    const failures = [];
    for (const [name, test] of Object.entries(tests)) {
        try {
            await test(doc, editor);
            console.log("  ✓ " + name);
        } catch (err) {
            console.log("  ✗ " + name + ": " + (err && err.stack || err));
            failures.push(name);
        }
    }
    if (failures.length) {
        throw new Error(failures.length + " test(s) failed: " + failures.join(", "));
    }
}

module.exports = { run };
