// VS Code extension entry point for Coconut.
//
// Syntax highlighting and snippets are contributed declaratively in package.json. This file starts
// the Coconut language server bundled in ./server (run with a Python interpreter that has Coconut
// installed) and adds commands for running, compiling, and viewing the compiled Python of Coconut files.

"use strict";

const path = require("path");
const cp = require("child_process");
const vscode = require("vscode");
const { LanguageClient, TransportKind, State } = require("vscode-languageclient/node");

const COMPILED_SCHEME = "coconut-compiled";
const DOCS_URL = "https://coconut.readthedocs.io/en/latest/DOCS.html";

let client = null;
let extensionContext = null;
let statusItem = null;
let lastStatus = null;
let outputChannel = null;
// starts, stops, and restarts of the language client run one at a time, in order
let restarting = Promise.resolve();
const compiledViews = new vscode.EventEmitter();

function config(resource) {
    return vscode.workspace.getConfiguration("coconut", resource === undefined ? null : resource);
}

function expandVariables(value, resource) {
    const folder = (resource && vscode.workspace.getWorkspaceFolder(resource))
        || (vscode.workspace.workspaceFolders || [])[0];
    return value
        .replace(/\$\{workspaceFolder\}/g, folder ? folder.uri.fsPath : "")
        .replace(/\$\{userHome\}/g, require("os").homedir())
        .replace(/^~(?=$|[\\/])/, require("os").homedir());
}

// Find the Python interpreter to use: the coconut.languageServer.pythonPath setting, else the
// interpreter selected in the Python extension, else python3/python on the PATH.
async function getPython(resource) {
    const configured = config(resource).get("languageServer.pythonPath");
    if (configured) {
        return expandVariables(configured, resource);
    }
    const pythonExt = vscode.extensions.getExtension("ms-python.python");
    if (pythonExt) {
        try {
            const api = pythonExt.isActive ? pythonExt.exports : await pythonExt.activate();
            if (api && api.environments) {
                const envPath = api.environments.getActiveEnvironmentPath(resource);
                const env = await api.environments.resolveEnvironment(envPath);
                if (env && env.executable && env.executable.uri) {
                    return env.executable.uri.fsPath;
                }
                if (envPath && envPath.path) {
                    return envPath.path;
                }
            } else if (api && api.settings && api.settings.getExecutionDetails) {
                const details = api.settings.getExecutionDetails(resource);
                if (details && details.execCommand && details.execCommand[0]) {
                    return details.execCommand[0];
                }
            }
        } catch (err) {
            log("Couldn't get the interpreter from the Python extension: " + err);
        }
    }
    return process.platform === "win32" ? "python" : "python3";
}

function activeResource() {
    const editor = vscode.window.activeTextEditor;
    return editor ? editor.document.uri : undefined;
}

function log(message) {
    if (outputChannel) {
        outputChannel.appendLine(message);
    }
}

async function getServerCommand() {
    const command = config().get("languageServer.command");
    if (Array.isArray(command) && command.length > 0) {
        return command.map((part) => expandVariables(part, activeResource()));
    }
    const python = await getPython(activeResource());
    // the launcher runs Coconut's own server (coconut --lsp) when the installed Coconut has one,
    // and otherwise the language server bundled with this extension
    return [python, bundledEntryPoint(), "--server", config().get("languageServer.server", "auto")];
}

function bundledEntryPoint() {
    return extensionContext.asAbsolutePath(path.join("server", "coconut_language_server.py"));
}

// "bundled" when this extension's own server is running (which supports the coconut/* extras),
// "coconut" for Coconut's built-in 'coconut --lsp', null if unknown
let serverKind = null;

function serverSettings() {
    const cfg = config();
    return {
        target: cfg.get("target"),
        strict: cfg.get("strict"),
        lint: cfg.get("languageServer.lint"),
        pyright: cfg.get("languageServer.pyright"),
        mypy: cfg.get("languageServer.mypy"),
        compileTimeout: cfg.get("languageServer.compileTimeout"),
    };
}

async function startClient() {
    if (!config().get("languageServer.enabled", true)) {
        updateStatusItem();
        return;
    }
    const [command, ...args] = await getServerCommand();
    log("Starting Coconut language server: " + [command, ...args].join(" "));
    const serverOptions = {
        command: command,
        args: args,
        transport: TransportKind.stdio,
        options: { env: Object.assign({}, process.env, { PYTHONIOENCODING: "utf-8" }) },
    };
    const clientOptions = {
        documentSelector: [
            { scheme: "file", language: "coconut" },
            { scheme: "untitled", language: "coconut" },
        ],
        synchronize: { configurationSection: "coconut" },
        initializationOptions: serverSettings(),
        outputChannel: outputChannel,
    };
    const newClient = new LanguageClient("coconut", "Coconut Language Server", serverOptions, clientOptions);
    newClient.onDidChangeState((event) => {
        if (event.newState === State.Stopped) {
            updateStatusItem();
        }
    });
    // register handlers before starting, so that notifications sent during startup aren't dropped
    newClient.onNotification("coconut/status", (status) => onStatus(status));
    newClient.onNotification("coconut/compiled", (params) => {
        compiledViews.fire(compiledUriFor(vscode.Uri.parse(params.uri)));
    });
    client = newClient;
    try {
        await newClient.start();
        const info = (newClient.initializeResult && newClient.initializeResult.serverInfo) || {};
        serverKind = info.name === "coconut-language-server" ? "bundled" : (info.name === "coconut-lsp" ? "coconut" : null);
        log("Connected to " + (info.name || "a language server") + (info.version ? " " + info.version : ""));
        if (serverKind !== "bundled") {
            // other servers don't send coconut/status; describe what's running from serverInfo instead
            lastStatus = lastStatus || {
                coconut_version: info.name === "coconut-lsp" ? info.version : null,
                server_name: info.name === "coconut-lsp" ? "coconut --lsp" : (info.name || "custom server"),
                python_executable: command,
            };
            updateStatusItem();
        }
    } catch (err) {
        if (client === newClient) {
            client = null;
        }
        log("Failed to start the language server: " + err);
        updateStatusItem({ failed: true, python: command });
        // don't await the notification: that would block activation and queued restarts until it's dismissed
        vscode.window.showWarningMessage(
            "Couldn't start the Coconut language server with '" + command + "'. "
            + "Syntax highlighting still works; for errors, hover, completions, and go to definition, "
            + "select a Python interpreter that has Coconut installed (or set coconut.languageServer.pythonPath).",
            "Select Interpreter", "Open Settings",
        ).then((choice) => {
            if (choice === "Select Interpreter") {
                vscode.commands.executeCommand("python.setInterpreter");
            } else if (choice === "Open Settings") {
                vscode.commands.executeCommand("workbench.action.openSettings", "coconut.languageServer");
            }
        });
    }
}

async function stopClient() {
    if (client !== null) {
        const oldClient = client;
        client = null;
        try {
            if (oldClient.state === State.Starting) {
                // a client that's still starting can't be stopped (stop() throws, leaving the server running)
                await oldClient.start().catch(() => undefined);
            }
            await oldClient.stop();
        } catch (err) {
            log("Error stopping the language server: " + err);
        }
    }
}

function queueClientChange(change) {
    restarting = restarting.then(change, change);
    return restarting;
}

function restartClient() {
    return queueClientChange(async () => {
        await stopClient();
        lastStatus = null;
        await startClient();
    });
}

// ---------------------------------------------------------------------------------------------
// status bar

function onStatus(status) {
    lastStatus = status;
    updateStatusItem();
    if (!status.coconut_version && !onStatus.warned) {
        onStatus.warned = true;
        const install = "Install Coconut";
        vscode.window.showWarningMessage(
            "Coconut isn't installed for " + status.python_executable
            + ". Install it to get errors, hover, completions, and go to definition for Coconut files.",
            install, "Select Interpreter",
        ).then((choice) => {
            if (choice === install) {
                vscode.commands.executeCommand("coconut.installCoconut");
            } else if (choice === "Select Interpreter") {
                vscode.commands.executeCommand("python.setInterpreter");
            }
        });
    }
}

function updateStatusItem(extra) {
    if (!statusItem) {
        return;
    }
    const editor = vscode.window.activeTextEditor;
    if (!editor || editor.document.languageId !== "coconut") {
        statusItem.hide();
        return;
    }
    if (!config().get("languageServer.enabled", true)) {
        statusItem.text = "$(circle-slash) Coconut";
        statusItem.tooltip = "The Coconut language server is disabled (coconut.languageServer.enabled)";
        statusItem.command = { command: "workbench.action.openSettings", title: "Settings", arguments: ["coconut.languageServer"] };
    } else if (extra && extra.failed) {
        statusItem.text = "$(error) Coconut";
        statusItem.tooltip = "The Coconut language server couldn't start with " + extra.python + ". Click to choose an interpreter.";
        statusItem.command = "python.setInterpreter";
    } else if (lastStatus && !lastStatus.coconut_version) {
        statusItem.text = "$(warning) Coconut not installed";
        statusItem.tooltip = "Coconut isn't installed for " + lastStatus.python_executable + ". Click to install it.";
        statusItem.command = "coconut.installCoconut";
    } else if (lastStatus && lastStatus.server_name) {
        statusItem.text = "$(check) Coconut" + (lastStatus.coconut_version ? " " + lastStatus.coconut_version : "");
        statusItem.tooltip = "Language server: " + lastStatus.server_name + " (" + lastStatus.python_executable + ")\n\nClick to show the compiled Python";
        statusItem.command = "coconut.showCompiledPython";
    } else if (lastStatus) {
        statusItem.text = "$(check) Coconut " + lastStatus.coconut_version;
        const tooltip = new vscode.MarkdownString();
        tooltip.appendMarkdown("**Coconut " + lastStatus.coconut_version + "** (language server " + lastStatus.server_version + ")\n\n");
        tooltip.appendMarkdown("Python " + lastStatus.python_version + ": `" + lastStatus.python_executable + "`\n\n");
        tooltip.appendMarkdown("Code intelligence (jedi): " + (lastStatus.jedi ? "on" : "off") + "  \n");
        tooltip.appendMarkdown("Linting (pyflakes): " + (lastStatus.pyflakes_version ? "on" : "off") + "\n\n");
        tooltip.appendMarkdown("Click to show the compiled Python");
        statusItem.tooltip = tooltip;
        statusItem.command = "coconut.showCompiledPython";
    } else {
        statusItem.text = "$(sync~spin) Coconut";
        statusItem.tooltip = "Starting the Coconut language server...";
        statusItem.command = "coconut.showOutput";
    }
    statusItem.show();
}

// ---------------------------------------------------------------------------------------------
// compiled Python view

function compiledUriFor(sourceUri) {
    const parsed = path.parse(sourceUri.path);
    return vscode.Uri.from({
        scheme: COMPILED_SCHEME,
        path: path.posix.join(parsed.dir, parsed.name + ".py"),
        query: sourceUri.toString(),
    });
}

// compiled view URI -> array mapping each displayed line to its 0-based Coconut source line (or -1)
const compiledLineMaps = new Map();
const LINE_COMMENT_RE = /\s*#(\d+) \(line in Coconut source\)\s*$/;
let compiledHighlight = null;

function stripLineComments(uri, prefixLines, compiled) {
    const lines = compiled.split("\n");
    const map = prefixLines.map(() => -1);
    const out = prefixLines.slice();
    for (const line of lines) {
        const m = LINE_COMMENT_RE.exec(line);
        map.push(m ? parseInt(m[1], 10) - 1 : -1);
        out.push(m ? line.slice(0, m.index) : line);
    }
    compiledLineMaps.set(uri.toString(), map);
    return out.join("\n");
}

class CompiledContentProvider {
    constructor() {
        this.onDidChange = compiledViews.event;
    }

    async provideTextDocumentContent(uri) {
        if (client === null) {
            return "# The Coconut language server isn't running.\n";
        }
        const sourceUri = uri.query;
        if (serverKind !== "bundled") {
            return compileWithCli(uri, sourceUri);
        }
        let result;
        try {
            result = await client.sendRequest("coconut/compiled", { textDocument: { uri: sourceUri } });
        } catch (err) {
            return compileWithCli(uri, sourceUri);
        }
        if (!result || result.compiled === null || result.compiled === undefined) {
            const errors = (result && result.errors || []).map((e) => "#   line " + (e.range.start.line + 1) + ": " + e.message);
            return "# This file doesn't compile yet:\n" + errors.join("\n") + "\n";
        }
        const prefix = result.upToDate ? [] : ["# NOTE: showing the last successfully compiled version (the current version has errors)."];
        return stripLineComments(uri, prefix, result.compiled);
    }
}

// compile the current text with the bundled CLI (for servers without the coconut/compiled request)
async function compileWithCli(uri, sourceUri) {
    const doc = vscode.workspace.textDocuments.find((d) => d.uri.toString() === sourceUri);
    if (!doc) {
        return "# The Coconut file isn't open.\n";
    }
    const os = require("os");
    const fs = require("fs");
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "coconut-compiled-"));
    const file = path.join(dir, "source.coco");
    fs.writeFileSync(file, doc.getText());
    const python = await getPython(doc.uri);
    const args = [bundledEntryPoint(), "compile", file];
    const target = config().get("target");
    if (target) {
        args.push("--target", target);
    }
    return new Promise((resolve) => {
        cp.execFile(python, args, { maxBuffer: 64 * 1024 * 1024 }, (err, stdout, stderr) => {
            fs.rmSync(dir, { recursive: true, force: true });
            if (err && !stdout) {
                const lines = String(stderr || err).replace(/^.*source\.coco:/gm, "line ").split("\n");
                resolve("# This file doesn't compile yet:\n" + lines.map((l) => "#   " + l).join("\n") + "\n");
            } else {
                resolve(stripLineComments(uri, [], stdout));
            }
        });
    });
}

let compiledRefreshTimer = null;

async function showCompiledPython() {
    const editor = vscode.window.activeTextEditor;
    if (!editor || editor.document.languageId !== "coconut") {
        vscode.window.showInformationMessage("Open a Coconut file to see its compiled Python.");
        return;
    }
    const sourceLine = editor.selection.active.line;
    const doc = await vscode.workspace.openTextDocument(compiledUriFor(editor.document.uri));
    await vscode.languages.setTextDocumentLanguage(doc, "python");
    const shown = await vscode.window.showTextDocument(doc, { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true, preview: true });
    revealCompiledLine(shown, sourceLine);
}

// scroll the compiled view to (and highlight) the code generated from the given (0-based) source line
function revealCompiledLine(compiledEditor, sourceLine, revealType = vscode.TextEditorRevealType.InCenter) {
    const map = compiledLineMaps.get(compiledEditor.document.uri.toString());
    if (!map) {
        return;
    }
    let lines = [];
    for (let i = 0; i < map.length; i++) {
        if (map[i] === sourceLine) {
            lines.push(i);
        }
    }
    if (lines.length === 0) {
        // e.g. a blank line or comment: go to the code from the next source line that has some
        let best = -1;
        for (let i = 0; i < map.length; i++) {
            if (map[i] > sourceLine && (best === -1 || map[i] < map[best])) {
                best = i;
            }
        }
        if (best === -1) {
            compiledEditor.setDecorations(compiledHighlight, []);
            return;
        }
        lines = [best];
    }
    compiledEditor.setDecorations(compiledHighlight, lines.map((i) => new vscode.Range(i, 0, i, 0)));
    compiledEditor.revealRange(new vscode.Range(lines[0], 0, lines[lines.length - 1], 0), revealType);
}

// keep visible compiled views in sync with the cursor in their Coconut source
function syncCompiledViews(sourceEditor) {
    if (!sourceEditor || sourceEditor.document.languageId !== "coconut") {
        return;
    }
    const target = compiledUriFor(sourceEditor.document.uri).toString();
    for (const editor of vscode.window.visibleTextEditors) {
        if (editor.document.uri.toString() === target) {
            revealCompiledLine(editor, sourceEditor.selection.active.line, vscode.TextEditorRevealType.InCenterIfOutsideViewport);
        }
    }
}

// ---------------------------------------------------------------------------------------------
// terminal commands

function shellQuote(arg) {
    if (process.platform === "win32") {
        return /[\s"&|<>^]/.test(arg) ? "\"" + arg.replace(/"/g, "\\\"") + "\"" : arg;
    }
    return /^[\w@%+=:,./-]+$/.test(arg) ? arg : "'" + arg.replace(/'/g, "'\\''") + "'";
}

let terminal = null;

async function runInTerminal(args, resource, cwd) {
    const python = await getPython(resource);
    if (terminal === null || terminal.exitStatus !== undefined) {
        terminal = vscode.window.createTerminal({ name: "Coconut", cwd: cwd });
    }
    terminal.show();
    const prefix = process.platform === "win32" && /\s/.test(python) ? "& " : "";
    terminal.sendText(prefix + [python, ...args].map(shellQuote).join(" "));
}

function compileArgs() {
    const args = [];
    const target = config().get("target");
    if (target) {
        args.push("--target", target);
    }
    if (config().get("strict")) {
        args.push("--strict");
    }
    return args;
}

async function activeCoconutFile() {
    const editor = vscode.window.activeTextEditor;
    if (!editor || editor.document.languageId !== "coconut") {
        vscode.window.showInformationMessage("Open a Coconut file first.");
        return null;
    }
    if (editor.document.isUntitled) {
        vscode.window.showInformationMessage("Save the file first.");
        return null;
    }
    if (editor.document.isDirty) {
        await editor.document.save();
    }
    return editor.document.uri;
}

async function runFile() {
    const uri = await activeCoconutFile();
    if (uri) {
        await runInTerminal(["-m", "coconut", "--run", "--no-write", ...compileArgs(), uri.fsPath], uri, path.dirname(uri.fsPath));
    }
}

async function compileFile() {
    const uri = await activeCoconutFile();
    if (uri) {
        await runInTerminal(["-m", "coconut", ...compileArgs(), uri.fsPath], uri, path.dirname(uri.fsPath));
    }
}

async function openInterpreter() {
    const resource = activeResource();
    const folder = (resource && vscode.workspace.getWorkspaceFolder(resource)) || (vscode.workspace.workspaceFolders || [])[0];
    await runInTerminal(["-m", "coconut", "--interact", ...compileArgs()], resource, folder ? folder.uri.fsPath : undefined);
}

async function installCoconut() {
    const python = await getPython(activeResource());
    const task = new vscode.Task(
        { type: "process", task: "install-coconut" },
        vscode.TaskScope.Workspace,
        "Install Coconut",
        "coconut",
        new vscode.ProcessExecution(python, ["-m", "pip", "install", "--upgrade", "coconut"]),
    );
    const execution = await vscode.tasks.executeTask(task);
    const disposable = vscode.tasks.onDidEndTaskProcess((event) => {
        if (event.execution === execution) {
            disposable.dispose();
            if (event.exitCode === 0) {
                onStatus.warned = false;
                vscode.window.showInformationMessage("Coconut installed; restarting the language server.");
                restartClient();
            } else {
                vscode.window.showErrorMessage("Installing Coconut failed (see the terminal for details).");
            }
        }
    });
}

// ---------------------------------------------------------------------------------------------

async function activate(context) {
    extensionContext = context;
    outputChannel = vscode.window.createOutputChannel("Coconut");
    statusItem = vscode.window.createStatusBarItem("coconut.status", vscode.StatusBarAlignment.Right, 100);
    statusItem.name = "Coconut";
    compiledHighlight = vscode.window.createTextEditorDecorationType({
        backgroundColor: new vscode.ThemeColor("editor.rangeHighlightBackground"),
        isWholeLine: true,
    });
    context.subscriptions.push(compiledHighlight);
    context.subscriptions.push(
        outputChannel,
        statusItem,
        vscode.workspace.registerTextDocumentContentProvider(COMPILED_SCHEME, new CompiledContentProvider()),
        vscode.window.onDidChangeActiveTextEditor(() => updateStatusItem()),
        vscode.window.onDidChangeTextEditorSelection((event) => syncCompiledViews(event.textEditor)),
        vscode.workspace.onDidChangeTextDocument((event) => {
            if (serverKind !== "bundled" && event.document.languageId === "coconut") {
                const target = compiledUriFor(event.document.uri);
                if (vscode.workspace.textDocuments.some((d) => d.uri.toString() === target.toString())) {
                    clearTimeout(compiledRefreshTimer);
                    compiledRefreshTimer = setTimeout(() => compiledViews.fire(target), 600);
                }
            }
            if (event.document.uri.scheme === COMPILED_SCHEME) {
                setTimeout(() => syncCompiledViews(vscode.window.activeTextEditor), 50);
            }
        }),
        vscode.workspace.onDidChangeConfiguration((event) => {
            if (event.affectsConfiguration("coconut.languageServer.enabled")
                || event.affectsConfiguration("coconut.languageServer.server")
                || event.affectsConfiguration("coconut.languageServer.pythonPath")
                || event.affectsConfiguration("coconut.languageServer.command")) {
                restartClient();
            }
        }),
        vscode.commands.registerCommand("coconut.restartLanguageServer", () => restartClient()),
        vscode.commands.registerCommand("coconut.showCompiledPython", showCompiledPython),
        vscode.commands.registerCommand("coconut.runFile", runFile),
        vscode.commands.registerCommand("coconut.compileFile", compileFile),
        vscode.commands.registerCommand("coconut.openInterpreter", openInterpreter),
        vscode.commands.registerCommand("coconut.installCoconut", installCoconut),
        vscode.commands.registerCommand("coconut.showOutput", () => outputChannel.show()),
        vscode.commands.registerCommand("coconut.openDocumentation", () => vscode.env.openExternal(vscode.Uri.parse(DOCS_URL))),
    );

    // restart when the selected Python interpreter changes
    const pythonExt = vscode.extensions.getExtension("ms-python.python");
    if (pythonExt) {
        Promise.resolve(pythonExt.isActive ? pythonExt.exports : pythonExt.activate()).then((api) => {
            if (api && api.environments && api.environments.onDidChangeActiveEnvironmentPath) {
                context.subscriptions.push(api.environments.onDidChangeActiveEnvironmentPath(() => {
                    // also after a failed start: picking an interpreter is how users fix that
                    if (!config().get("languageServer.pythonPath") && config().get("languageServer.enabled", true)) {
                        restartClient();
                    }
                }));
            }
        }, () => undefined);
    }

    updateStatusItem();
    // queued like restarts, so a restart requested while this start is in progress (e.g. by the Python extension
    // reporting its interpreter during startup) waits for it instead of leaving two servers running
    await queueClientChange(startClient);
}

function deactivate() {
    return queueClientChange(stopClient);
}

module.exports = { activate, deactivate };
