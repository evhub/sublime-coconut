// Integration tests: exercise the language server through VS Code's own APIs.

"use strict";

const assert = require("assert");
const childProcess = require("child_process");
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

    async "refactorings"() {
        if ((process.env.COCONUT_TEST_SERVER || "bundled") !== "bundled") {
            return;  // (older versions of 'coconut --lsp' don't have these)
        }
        const text = [
            "def total(xs) = sum(map((.*2), xs)) + 1",
            "",
            "def longest(words):",
            "    lengths = []",
            "    for word in words:",
            "        lengths.append(len(word))",
            "    return max(lengths) + 1",
            "",
        ].join("\n");
        const file = path.join(vscode.workspace.workspaceFolders[0].uri.fsPath, "refactored.coco");
        fs.writeFileSync(file, text);
        const doc = await vscode.workspace.openTextDocument(file);
        const editor = await vscode.window.showTextDocument(doc);
        // (undoing a change also moves the selection, which can arrive here after we've already selected something else, so this checks
        //  that what's selected stays selected)
        const select = async (from, to) => {
            const wanted = new vscode.Selection(from, to || from);
            await waitFor("the selection", async () => {
                if (editor.selection.isEqual(wanted)) {
                    await sleep(250);
                }
                const selected = editor.selection.isEqual(wanted);
                if (!selected) {
                    editor.selection = wanted;
                }
                return selected;
            });
        };
        const kinds = async (kind) => (await vscode.commands.executeCommand("vscode.executeCodeActionProvider", doc.uri, editor.selection, kind))
            .map((action) => [action.kind.value, action.title])
            .filter(([kind]) => !kind.includes("copilot"));  // (which VS Code itself offers)
        // what the menus (Refactor..., which only asks for refactorings, and Quick Fix..., which asks for everything) do with the only one
        const refactored = async (command, args, expected) => {
            const { anchor, active } = editor.selection;
            await waitFor(command + " to " + JSON.stringify(expected), async () => {
                await vscode.commands.executeCommand(command, ...args);
                // (which finishes before the change is made, and doing it again before then would race with it and could change it back)
                for (let i = 0; i < 50 && doc.getText() === text; i++) {
                    await sleep(100);
                }
                return doc.getText().includes(expected);
            });
            await vscode.commands.executeCommand("undo");
            await waitFor("undoing " + command, () => doc.getText() === text);
            await select(anchor, active);
        };
        const pipeline = ["refactor.rewrite", "Rewrite as a pipeline"];
        const sum = positionOf(doc, "sum(");
        await select(sum);
        await waitFor("refactorings", async () => (await kinds()).length > 0);
        assert.deepStrictEqual(await kinds(), [pipeline]);
        await refactored("editor.action.refactor", [{ kind: "refactor", apply: "ifSingle" }], "def total(xs) = (xs |> map$(.*2) |> sum) + 1\n");
        await refactored("editor.action.codeAction", [{ kind: "refactor.rewrite", apply: "first" }], "def total(xs) = (xs |> map$(.*2) |> sum) + 1\n");
        // (extracting is for what's selected)
        await select(sum, positionOf(doc, " + 1"));
        const extract = [["refactor.extract", "Extract variable"], ["refactor.extract", "Extract function"]];
        assert.deepStrictEqual(await kinds(), [...extract, pipeline]);
        assert.deepStrictEqual(await kinds("refactor"), [...extract, pipeline]);
        assert.deepStrictEqual(await kinds("refactor.extract"), extract);
        assert.deepStrictEqual([await kinds("quickfix"), await kinds("source"), await kinds("source.fixAll")], [[], [], []]);
        await refactored("editor.action.refactor", [{ kind: "refactor.extract", apply: "first" }], "def total(xs) =\n    value = sum(map((.*2), xs))\n    value + 1\n");
        await select(positionOf(doc, "for word"));
        await refactored("editor.action.refactor", [{ kind: "refactor", apply: "ifSingle" }], "    lengths = [len(word) for word in words]\n    return");
        // they're never made on save
        const actionsOnSave = vscode.workspace.getConfiguration("editor", doc);
        await actionsOnSave.update("codeActionsOnSave", { "source.fixAll": "explicit" }, vscode.ConfigurationTarget.Workspace);
        try {
            const saved = text + "# (saved)\n";
            await editor.edit((b) => b.insert(new vscode.Position(doc.lineCount - 1, 0), "# (saved)\n"));
            await vscode.commands.executeCommand("workbench.action.files.save");
            assert.strictEqual(fs.readFileSync(file, "utf8"), saved);
        } finally {
            await actionsOnSave.update("codeActionsOnSave", undefined, vscode.ConfigurationTarget.Workspace);
        }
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

        // (one that crashes once it's been started)
        const server = path.join(folder, "crashing_server.py");
        const crashedBefore = path.join(folder, "crashed_before");
        fs.writeFileSync(server, [
            "import json, os, sys, time",
            "def read():",
            "    length = int(sys.stdin.buffer.readline().split(b':')[1])",
            "    while sys.stdin.buffer.readline().strip(): pass",
            "    return json.loads(sys.stdin.buffer.read(length).decode('utf-8'))",
            "message = read()",
            "can_read = not os.path.exists(sys.argv[1]) or not open(sys.argv[1]).read()",
            "if not can_read:",
            "    sys.stdin.close()",
            "    os.close(0)",
            "answer = json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': {'capabilities': {}}}).encode('utf-8')",
            "sys.stdout.buffer.write(b'Content-Length: %d\\r\\n\\r\\n' % len(answer) + answer)",
            "sys.stdout.buffer.flush()",
            "if not can_read:",
            "    time.sleep(1)",
            "else:",
            "    if os.path.exists(sys.argv[1]):",
            "        with open(sys.argv[1], 'w') as f: f.write('yes')",
            "    read()",
        ].join("\n"));
        await setting("command", [python, server, crashedBefore]);
        await status("a language server that keeps crashing", "$(error)", "keeps crashing");
        // (and one that crashes while it's being restarted because of that, before it can be told that it's been started)
        fs.writeFileSync(crashedBefore, "");
        await vscode.commands.executeCommand("coconut.restartLanguageServer");
        await status("a language server that crashes while it's being restarted", "$(error)", "keeps crashing");
        assert.strictEqual(fs.readFileSync(crashedBefore, "utf8"), "yes");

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

    async "cells of a notebook"() {
        const notebook = await openNotebook("analysis.ipynb", { kernelspec: { display_name: "Coconut", language: "coconut", name: "coconut" }, language_info: { name: "coconut" } }, [
            "%matplotlib inline\ndata Point(x, y)\ndef norm(Point(x, y)) = (x**2 + y**2)**0.5",
            "# A heading",
            "%time norm(Point(3, 4))\nlater(1)\nfiles = !ls\nx=1",
            "norm(",
            "def later(x) = undefined_name",
        ]);
        const cells = notebook.getCells().map((cell) => cell.document);
        assert.deepStrictEqual(cells.map((document) => document.languageId), ["coconut", "markdown", "coconut", "coconut", "coconut"]);
        if (!supportsNotebooks()) {
            // (it isn't given the cells, which it would take for files)
            await sleep(3000);
            assert.deepStrictEqual(cells.flatMap((document) => vscode.languages.getDiagnostics(document.uri)), []);
            assert.deepStrictEqual(await vscode.commands.executeCommand("vscode.executeHoverProvider", cells[0].uri, new vscode.Position(1, 0)), []);
            return;
        }
        const messages = () => cells.map((document) => vscode.languages.getDiagnostics(document.uri).map((d) => d.message.split(" (")[0]));
        await waitFor("the errors in the cells", () => messages().flat().length === 2);
        assert.deepStrictEqual(messages(), [[], [], [], ["unclosed open '('"], ["found undefined name 'undefined_name'"]]);

        const start = new vscode.Position(0, 7);
        const [definition] = await vscode.commands.executeCommand("vscode.executeDefinitionProvider", cells[2].uri, start);
        assert.strictEqual((definition.uri || definition.targetUri).toString(), cells[0].uri.toString());
        assert.ok(hoverText(await vscode.commands.executeCommand("vscode.executeHoverProvider", cells[2].uri, start)).includes("norm"));
        const formatting = await vscode.commands.executeCommand("vscode.executeFormatDocumentProvider", cells[2].uri, { tabSize: 4, insertSpaces: true });

        // fixing the error
        const edit = new vscode.WorkspaceEdit();
        edit.set(cells[2].uri, formatting);
        edit.insert(cells[3].uri, new vscode.Position(0, 5), "Point(1, 2))");
        await vscode.workspace.applyEdit(edit);
        await waitFor("the error to go away", () => messages()[3].length === 0);
        assert.ok(cells[2].getText().endsWith("files = !ls\nx = 1"), cells[2].getText());
        const renamed = await vscode.commands.executeCommand("vscode.executeDocumentRenameProvider", cells[0].uri, new vscode.Position(2, 5), "size");
        assert.deepStrictEqual(renamed.entries().map(([uri]) => uri.toString()), [0, 2, 3].map((i) => cells[i].uri.toString()));

        await vscode.workspace.getConfiguration("notebook").update("formatOnSave.enabled", true, vscode.ConfigurationTarget.Workspace);
        const messy = new vscode.WorkspaceEdit();
        messy.insert(cells[2].uri, cells[2].lineAt(cells[2].lineCount - 1).range.end, "+2");
        await vscode.workspace.applyEdit(messy);
        await vscode.window.showNotebookDocument(notebook);
        await vscode.commands.executeCommand("workbench.action.files.save");
        await waitFor("the notebook to be formatted and saved", () => !notebook.isDirty && cells[2].getText().endsWith("x = 1 + 2"));

        // (all of the notebook is compiled together)
        await vscode.window.showNotebookDocument(notebook, { selections: [new vscode.NotebookRange(2, 3)] });
        await vscode.commands.executeCommand("coconut.showCompiledPython");
        const compiled = await waitFor("the compiled Python", () => vscode.workspace.textDocuments.find((d) => d.uri.scheme === "coconut-compiled" && d.uri.path.endsWith("analysis (compiled).py")));
        assert.ok(compiled.getText().includes("def later(x)") && !compiled.getText().includes("line in Coconut source"), compiled.getText().slice(-1000));
    },

    async "selecting the Coconut kernel"() {
        const notebook = await openNotebook("blank.ipynb", {}, ["1 |> print", "# A heading", "2 |> nowhere"]);
        const languages = () => notebook.getCells().map((cell) => cell.document.languageId);
        await vscode.languages.setTextDocumentLanguage(notebook.cellAt(0).document, "python");
        assert.ok(!languages().includes("coconut"));
        // (what the Jupyter extension does)
        const edit = new vscode.WorkspaceEdit();
        edit.set(notebook.uri, [vscode.NotebookEdit.updateNotebookMetadata({
            ...notebook.metadata, metadata: { kernelspec: { display_name: "Coconut", language: "coconut", name: "coconut" }, language_info: { name: "coconut" } },
        })]);
        await vscode.workspace.applyEdit(edit);
        await waitFor("the cells to be Coconut ones", () => languages().join() === "coconut,markdown,coconut");
        if (supportsNotebooks()) {
            await waitFor("the warning in the last one", () => vscode.languages.getDiagnostics(notebook.cellAt(2).document.uri).length === 1);
        }
    },
};

// whether the language server that's being tested has notebook support, which versions of 'coconut --lsp' from before 3.4.0.post0.dev55 don't
function supportsNotebooks() {
    return (process.env.COCONUT_TEST_SERVER || "bundled") === "bundled"
        || childProcess.spawnSync(process.env.COCONUT_TEST_PYTHON || "python3", ["-c", "import coconut.lsp.notebook"]).status === 0;
}

// open a new notebook with the given metadata and cells (where ones that start with "# " are Markdown)
async function openNotebook(name, metadata, sources) {
    const file = path.join(vscode.workspace.workspaceFolders[0].uri.fsPath, name);
    fs.writeFileSync(file, JSON.stringify({
        cells: sources.map((source) => (source.startsWith("# ")
            ? { cell_type: "markdown", metadata: {}, source }
            : { cell_type: "code", execution_count: null, metadata: {}, outputs: [], source })),
        metadata, nbformat: 4, nbformat_minor: 4,
    }));
    const notebook = await vscode.workspace.openNotebookDocument(vscode.Uri.file(file));
    await vscode.window.showNotebookDocument(notebook);
    return notebook;
}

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
