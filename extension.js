// VS Code extension entry point for Coconut.
//
// Syntax highlighting and snippets are contributed declaratively in package.json. This file starts
// the Coconut language server bundled in ./server (run with a Python interpreter that has Coconut
// installed) and adds commands for running, compiling, and viewing the compiled Python of Coconut files, and for
// running cells, selections, and statements in the Coconut interpreter.

"use strict";

const path = require("path");
const cp = require("child_process");
const vscode = require("vscode");
const { CloseAction, ErrorAction, LanguageClient, LSPErrorCodes, TransportKind, State } = require("vscode-languageclient/node");
const cells = require("./cells");
const goto = require("./goto");
const installation = require("./installation");
const interpreters = require("./interpreters");
const notebooks = require("./notebooks");
const project = require("./project");

const COMPILED_SCHEME = "coconut-compiled";
const DOCS_URL = "https://coconut.readthedocs.io/en/latest/DOCS.html";
// the documents that the language server is for: files, and the cells of notebooks (as VS Code's API and the language client want them)
const SCHEMES = ["file", "untitled"];
const FILE_SELECTOR = SCHEMES.map((scheme) => ({ scheme, language: "coconut" }));
const DOCUMENT_SELECTOR = [...FILE_SELECTOR, ...SCHEMES.map((scheme) => ({ notebookType: "*", scheme, language: "coconut" }))];
const CLIENT_SELECTOR = [...FILE_SELECTOR, ...SCHEMES.map((scheme) => ({ notebook: { notebookType: "*", scheme }, language: "coconut" }))];

let client = null;
let extensionContext = null;
let statusItem = null;
let lastStatus = null;
let outputChannel = null;
// starts, stops, and restarts of the language client run one at a time, in order
let restarting = Promise.resolve();
let clientChanges = 0;  // how many of them haven't finished
// whether there's been anything to run the language server for (the extension is also there in notebooks without any Coconut in
// them, for when the Coconut kernel is selected)
let serverWanted = false;
// what to say in the status bar about a language server that couldn't be started or keeps crashing: {tooltip, command}
let serverProblem = null;
const compiledViews = new vscode.EventEmitter();

function config(resource) {
    return vscode.workspace.getConfiguration("coconut", resource === undefined ? null : resource);
}

function expandVariables(value, resource) {
    const folder = workspaceFolderOf(resource);
    return value
        .replace(/\$\{workspaceFolder\}/g, folder ? folder.uri.fsPath : "")
        .replace(/\$\{userHome\}/g, require("os").homedir())
        .replace(/^~(?=$|[\\/])/, require("os").homedir());
}

// the workspace folder that a file is in, or else (such as if there isn't a file) the first one, if there are any
function workspaceFolderOf(resource) {
    return (resource && vscode.workspace.getWorkspaceFolder(resource)) || (vscode.workspace.workspaceFolders || [])[0];
}

// the interpreters that could be meant by the user, if the Python extension isn't there to say (see interpreters.js)
function candidatePythons(resource) {
    const folder = workspaceFolderOf(resource);
    const top = folder && folder.uri.scheme === "file" ? folder.uri.fsPath : undefined;
    if (!resource || resource.scheme !== "file") {
        return interpreters.candidates(top, top);
    }
    const directory = path.dirname(resource.fsPath);
    return vscode.workspace.getWorkspaceFolder(resource) ? interpreters.candidates(directory, top) : interpreters.candidates(directory);
}

// the interpreter selected in the Python extension, or null
async function getSelectedPython(resource) {
    const pythonExt = vscode.extensions.getExtension("ms-python.python");
    if (!pythonExt) {
        return null;
    }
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
    return null;
}

// Find the Python interpreter to use: the coconut.languageServer.pythonPath setting, else the interpreter selected in the
// Python extension, else the first one that has Coconut (or the first one, if none do) of the virtual environment around the
// file, python3/python on the PATH, and what the coconut command runs with.
async function getPython(resource) {
    const configured = config(resource).get("languageServer.pythonPath");
    if (configured) {
        return expandVariables(configured, resource);
    }
    const selected = await getSelectedPython(resource);
    if (selected) {
        return selected;
    }
    const pythons = candidatePythons(resource);
    return await interpreters.firstWithCoconut(pythons) || pythons[0] || (process.platform === "win32" ? "python" : "python3");
}

// the path of a file from the first workspace folder, or null if it isn't in it
function relativeToFolder(file) {
    const folder = workspaceFolderOf();
    const relative = folder && folder.uri.scheme === "file" ? path.relative(folder.uri.fsPath, file) : "";
    return relative && !relative.startsWith("..") && !path.isAbsolute(relative) ? relative : null;
}

// run Coconut with an interpreter from now on (which only Coconut's own setting says, as it needn't be the one for Python files)
async function usePython(python) {
    if (await getPython(activeResource()) !== python) {
        // (with more than one folder, which one ${workspaceFolder} is depends on the file)
        const relative = (vscode.workspace.workspaceFolders || []).length === 1 ? relativeToFolder(python) : null;
        await config().update(
            "languageServer.pythonPath",
            relative ? "${workspaceFolder}/" + relative.split(path.sep).join("/") : python,
            vscode.workspace.workspaceFolders ? vscode.ConfigurationTarget.Workspace : vscode.ConfigurationTarget.Global,
        );  // (which restarts the language server)
    } else {
        await restartClient();
    }
}

// choose an interpreter with the Python extension if it's what says which one to use, else from the ones that can be found
async function selectInterpreter() {
    if (!isTrusted()) {
        return;
    }
    const hasPythonExtension = (await vscode.commands.getCommands(true)).includes("python.setInterpreter");
    if (hasPythonExtension && !config().get("languageServer.pythonPath")) {
        await vscode.commands.executeCommand("python.setInterpreter");
        return;
    }
    const same = { label: "$(python) Same as the Python extension", description: "Don't use a different one for Coconut" };
    const browse = { label: "$(folder) Browse...", description: "Choose the Python to use from where it is" };
    const pythons = candidatePythons(activeResource());
    const picked = await vscode.window.showQuickPick(
        Promise.all(pythons.map(async (python) => ({
            label: relativeToFolder(python) || python, description: await interpreters.hasCoconut(python) ? "has Coconut" : "doesn't have Coconut", python,
        }))).then((items) => [...(hasPythonExtension ? [same] : []), ...items, browse]),
        { title: "Coconut: Select Interpreter", placeHolder: "The Python interpreter to run Coconut with" },
    );
    if (picked === same) {
        const setting = config().inspect("languageServer.pythonPath");
        for (const [value, target] of [
            [setting.workspaceValue, vscode.ConfigurationTarget.Workspace], [setting.globalValue, vscode.ConfigurationTarget.Global],
        ]) {
            if (value) {
                await config().update("languageServer.pythonPath", undefined, target);
            }
        }
    } else if (picked === browse) {
        const files = await vscode.window.showOpenDialog({ title: "Select the Python interpreter to run Coconut with", openLabel: "Select" });
        if (files && files[0]) {
            await usePython(files[0].fsPath);
        }
    } else if (picked) {
        await usePython(picked.python);
    }
}

// whether the workspace is trusted (without which nothing in it can be run), saying what to do about it if it isn't
function isTrusted() {
    if (!vscode.workspace.isTrusted) {
        const manage = "Manage Workspace Trust";
        vscode.window.showInformationMessage("Coconut code can only be compiled and run in workspaces that you trust.", manage).then((choice) => {
            if (choice === manage) {
                vscode.commands.executeCommand("workbench.trust.manage");
            }
        });
    }
    return vscode.workspace.isTrusted;
}

// what a document is saved as: the URI of the notebook that it's a cell of, or its own
function uriOf(document) {
    return (notebooks.notebookOf(document, vscode.workspace.notebookDocuments) || document).uri;
}

function activeResource() {
    const editor = vscode.window.activeTextEditor;
    return editor ? uriOf(editor.document) : undefined;
}

// the Coconut document that's being edited, including a cell that's only selected, or undefined
function activeDocument() {
    const editor = vscode.window.activeTextEditor;
    const notebookEditor = vscode.window.activeNotebookEditor;
    let document = editor && editor.document;
    if (!document && notebookEditor && notebookEditor.selection.start < notebookEditor.notebook.cellCount) {
        document = notebookEditor.notebook.cellAt(notebookEditor.selection.start).document;
    }
    return document && document.languageId === "coconut" ? document : undefined;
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
    // the launcher runs the newer of Coconut's own server (coconut --lsp), if the installed Coconut has
    // one, and the language server bundled with this extension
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

// Doesn't let a language server that doesn't support notebooks (Coconut's own from before it did) have their cells, each of which it
// would take for a file of its own.
class NotebookSupport {
    preInitialize(capabilities, documentSelector) {
        if (!capabilities.notebookDocumentSync) {
            documentSelector.splice(0, documentSelector.length, ...FILE_SELECTOR);
        }
    }

    fillClientCapabilities() {}

    initialize() {}

    getState() {
        return { kind: "static" };
    }

    clear() {}
}

class CoconutLanguageClient extends LanguageClient {
    started = false;

    async start() {
        try {
            await super.start();
        } catch (err) {
            // (when restarting it after it crashed, which the language client does on its own, so nothing else would say that it failed)
            if (this.started) {
                this.started = false;
                if (client === this) {
                    serverCrashed();
                }
            }
            throw err;
        }
    }

    error(message, data, showNotification) {
        // (startClient says what's wrong if it can't be started)
        super.error(message, data, this.started && showNotification);
    }

    handleFailedRequest(type, token, error, defaultValue, ...rest) {
        // (a file with errors in it can't be formatted, which shouldn't give a notification every time it's saved when it's
        // formatted on save, as its errors are shown already)
        if (/^textDocument\/(formatting|rangeFormatting|rangesFormatting)$/.test(type.method) && error && error.code === LSPErrorCodes.RequestFailed) {
            log(error.message);
            vscode.window.setStatusBarMessage("$(warning) " + error.message.split("\n")[0], 8000);
            return defaultValue;
        }
        return super.handleFailedRequest(type, token, error, defaultValue, ...rest);
    }
}

// a language server that keeps crashing isn't started again until it's asked for
function serverCrashed() {
    client = null;
    serverProblem = { tooltip: "The Coconut language server keeps crashing. Click to restart it.", command: "coconut.restartLanguageServer" };
    updateStatusItem();
    vscode.window.showErrorMessage(
        "The Coconut language server keeps crashing, so errors, hover, completions, and go to definition don't work until it's restarted.",
        "Restart", "Show Output",
    ).then((choice) => {
        if (choice === "Restart") {
            restartClient();
        } else if (choice === "Show Output") {
            outputChannel.show();
        }
    });
}

async function startClient() {
    serverProblem = null;
    if (!serverWanted || !config().get("languageServer.enabled", true) || !vscode.workspace.isTrusted) {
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
        documentSelector: [...CLIENT_SELECTOR],
        // (not, for example, the ones from Git that VS Code opens to compare a notebook with)
        notebookDocumentOptions: { filterCells: (notebook, found) => (SCHEMES.includes(notebook.uri.scheme) ? found : []) },
        synchronize: { configurationSection: "coconut" },
        middleware: {
            workspace: {
                // (which doesn't work, and doesn't have to, if the setting that's changed is one that restarts the language server)
                didChangeConfiguration: (sections, next) => next(sections).catch((err) => log("Couldn't send the settings: " + err)),
            },
        },
        // (showsStatus: that Coconut isn't installed or can't be loaded is said here rather than by the server, going by coconut/status)
        initializationOptions: Object.assign({ showsStatus: true }, serverSettings()),
        outputChannel: outputChannel,
        initializationFailedHandler: () => false,
        errorHandler: {
            // (sending something to a server that's just crashed gives an error before the connection is closed, which is what restarts it,
            //  and the default is to stop the language client then, so that it never is)
            error: () => ({ action: ErrorAction.Continue, handled: true }),
            closed: async () => {
                // (if it never started, or it's been replaced, then that's what's said below or nothing)
                const result = newClient.started && client === newClient ? await defaultErrorHandler.closed() : { action: CloseAction.DoNotRestart };
                if (result.action !== CloseAction.DoNotRestart) {
                    return result;
                }
                if (newClient.started && client === newClient) {
                    serverCrashed();
                }
                return { action: CloseAction.DoNotRestart, handled: true };
            },
        },
    };
    const newClient = new CoconutLanguageClient("coconut", "Coconut Language Server", serverOptions, clientOptions);
    newClient.registerFeature(new NotebookSupport());
    const defaultErrorHandler = newClient.createDefaultErrorHandler();
    newClient.onDidChangeState((event) => {
        if (event.newState === State.Stopped) {
            updateStatusItem();
        }
    });
    // register handlers before starting, so that notifications sent during startup aren't dropped
    newClient.onNotification("coconut/status", (status) => {
        onStatus(status).catch((err) => log("Error handling the server's status: " + err));
    });
    newClient.onNotification("coconut/compiled", (params) => {
        compiledViews.fire(compiledUriFor(vscode.Uri.parse(params.uri)));
    });
    client = newClient;
    try {
        await newClient.start();
        if (!newClient.isRunning()) {  // (start() doesn't always fail if the server exits while it's starting)
            throw new Error("the language server exited");
        }
        newClient.started = true;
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
        }
        updateStatusItem();
    } catch (err) {
        if (client === newClient) {
            client = null;
        }
        log("Failed to start the language server: " + err);
        serverProblem = { tooltip: "The Coconut language server couldn't start with " + command + ". Click to choose an interpreter.", command: "coconut.selectInterpreter" };
        updateStatusItem();
        // don't await the notification: that would block activation and queued restarts until it's dismissed
        vscode.window.showWarningMessage(
            "Couldn't start the Coconut language server with '" + command + "'. "
            + "Syntax highlighting still works; for errors, hover, completions, and go to definition, "
            + "select a Python interpreter that has Coconut installed.",
            "Select Interpreter", "Open Settings",
        ).then((choice) => {
            if (choice === "Select Interpreter") {
                vscode.commands.executeCommand("coconut.selectInterpreter");
            } else if (choice === "Open Settings") {
                vscode.commands.executeCommand("workbench.action.openSettings", "coconut.languageServer");
            }
        });
    }
}

// the language client, if it's running a server that's for a document, or null
function clientFor(document) {
    return client && (!notebooks.isCell(document) || client.initializeResult.capabilities.notebookDocumentSync) ? client : null;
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
    clientChanges++;
    restarting = restarting.then(change, change).finally(() => {
        clientChanges--;
    });
    return restarting;
}

function restartClient() {
    return queueClientChange(async () => {
        await stopClient();
        lastStatus = null;
        statusCount++;
        await startClient();
    });
}

// ---------------------------------------------------------------------------------------------
// status bar

// the number of coconut/status notifications received, so that one still being processed can tell it's out of date
let statusCount = 0;
let warnedAbout = null;  // the last problem with a Coconut installation that there's been a notification about

async function onStatus(status) {
    const count = ++statusCount;
    if (!status.coconut_version && !installation.hasInstallationFields(status) && status.python_executable) {
        // an older server, which doesn't say whether Coconut isn't installed or failed to load: ask its interpreter
        const info = await checkCoconutInstallation(status.python_executable);
        if (count !== statusCount) {
            return;
        }
        if (info !== null) {
            status = installation.withInstallation(status, info);
        }
    }
    lastStatus = status;
    updateStatusItem();
    if (status.coconut_version) {
        warnedAbout = null;
        return;
    }
    const problem = installation.coconutProblem(status).message;
    if (warnedAbout === problem) {
        return;
    }
    warnedAbout = problem;
    const action = installation.installAction(status);
    const select = "Select Interpreter";
    const use = "Use That One";
    const other = await interpreters.firstWithCoconut(candidatePythons(activeResource()).filter((python) => python !== status.python_executable));
    if (warnedAbout !== problem) {  // (it's changed in the meantime)
        return;
    }
    const choice = await vscode.window.showWarningMessage(
        installation.coconutWarning(status, other), ...(other ? [use] : []), ...(action ? [action.label] : []), select,
    );
    if (choice === use) {
        await usePython(other);
    } else if (action && choice === action.label) {
        await installCoconut();
    } else if (choice === select) {
        await selectInterpreter();
    }
}

function updateStatusItem() {
    if (!statusItem) {
        return;
    }
    if (!activeDocument()) {
        statusItem.hide();
        return;
    }
    if (!config().get("languageServer.enabled", true)) {
        statusItem.text = "$(circle-slash) Coconut";
        statusItem.tooltip = "The Coconut language server is disabled (coconut.languageServer.enabled)";
        statusItem.command = { command: "workbench.action.openSettings", title: "Settings", arguments: ["coconut.languageServer"] };
    } else if (!vscode.workspace.isTrusted) {
        statusItem.text = "$(shield) Coconut";
        statusItem.tooltip = "The Coconut language server only runs in workspaces that you trust, since it can run the Python in them. Click to choose whether to trust this one.";
        statusItem.command = "workbench.trust.manage";
    } else if (serverProblem) {
        statusItem.text = "$(error) Coconut";
        statusItem.tooltip = serverProblem.tooltip;
        statusItem.command = serverProblem.command;
    } else if (lastStatus && !lastStatus.coconut_version && !lastStatus.server_name) {
        // (a server_name means the status was made up from the serverInfo of a server that doesn't send one)
        const problem = installation.coconutProblem(lastStatus);
        const action = installation.installAction(lastStatus);
        statusItem.text = "$(warning) " + problem.title;
        statusItem.tooltip = problem.message + "\n\n" + (action ? "Click to " + action.verb + " it." : "Click to choose another interpreter.");
        statusItem.command = action ? "coconut.installCoconut" : "coconut.selectInterpreter";
    } else if (lastStatus && lastStatus.server_name) {
        statusItem.text = "$(check) Coconut" + (lastStatus.coconut_version ? " " + lastStatus.coconut_version : "");
        statusItem.tooltip = "Language server: " + lastStatus.server_name + " (" + lastStatus.python_executable + ")\n\nClick to show the compiled Python";
        statusItem.command = "coconut.showCompiledPython";
    } else if (lastStatus) {
        statusItem.text = "$(check) Coconut " + lastStatus.coconut_version;
        const tooltip = new vscode.MarkdownString();
        tooltip.appendMarkdown("**Coconut " + lastStatus.coconut_version + "**\n\n");
        tooltip.appendMarkdown("Python " + lastStatus.python_version + ": `" + lastStatus.python_executable + "`\n\n");
        tooltip.appendMarkdown("Language server: " + (serverKind === "coconut" ? "Coconut's own" : "the extension's (version " + extensionContext.extension.packageJSON.version + ")") + "  \n");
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
        path: path.posix.join(parsed.dir, parsed.name + " (compiled).py"),
        query: sourceUri.toString(),
    });
}

// compiled view URI -> array mapping each displayed line to its 0-based Coconut source line (or -1)
const compiledLineMaps = new Map();
// compiled view URI of a notebook -> {URI of a cell: the line of the notebook's code that it starts at}
const compiledCellStarts = new Map();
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
            return "# The Coconut language server isn't running" + (vscode.workspace.isTrusted ? "" : ", as this workspace isn't trusted") + ".\n";
        }
        const sourceUri = uri.query;
        // (all of a notebook is compiled together, so any of its cells will do)
        const notebook = vscode.workspace.notebookDocuments.find((n) => n.uri.toString() === sourceUri);
        const cell = notebook && notebook.getCells().find((c) => c.document.languageId === "coconut");
        if (notebook && !cell) {
            return "# There aren't any Coconut cells in this notebook.\n";
        }
        let result;
        try {
            result = await client.sendRequest("coconut/compiled", { textDocument: { uri: cell ? cell.document.uri.toString() : sourceUri } });
        } catch (err) {  // (it doesn't have it)
            return compileWithCli(uri, sourceUri);
        }
        if (!result || result.compiled === null || result.compiled === undefined) {
            const errors = (result && result.errors || []).map((e) => "#   line " + (e.range.start.line + 1) + ": " + e.message);
            return "# This " + (cell ? "notebook" : "file") + " doesn't compile yet" + (errors.length ? ":\n" + errors.join("\n") : ".") + "\n";
        }
        if (cell) {
            compiledCellStarts.set(uri.toString(), result.cellStarts || {});
        }
        const prefix = result.upToDate ? [] : [cell
            ? "# NOTE: some cells have errors, and what doesn't compile in them isn't here."
            : "# NOTE: showing the last successfully compiled version (the current version has errors)."];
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
    const document = activeDocument();
    if (!document) {
        vscode.window.showInformationMessage("Open a Coconut file to see its compiled Python.");
        return;
    }
    const editor = vscode.window.activeTextEditor;
    const sourceLine = editor ? editor.selection.active.line : 0;
    const doc = await vscode.workspace.openTextDocument(compiledUriFor(uriOf(document)));
    await vscode.languages.setTextDocumentLanguage(doc, "python");
    const shown = await vscode.window.showTextDocument(doc, { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true, preview: true });
    revealCompiledLine(shown, sourceLine + cellStart(shown, document));
}

// the line that a cell starts at in the code of its notebook that a compiled view was compiled from (0 for a file)
function cellStart(compiledEditor, document) {
    return (compiledCellStarts.get(compiledEditor.document.uri.toString()) || {})[document.uri.toString()] || 0;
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
    const target = compiledUriFor(uriOf(sourceEditor.document)).toString();
    for (const editor of vscode.window.visibleTextEditors) {
        if (editor.document.uri.toString() === target) {
            revealCompiledLine(editor, sourceEditor.selection.active.line + cellStart(editor, sourceEditor.document), vscode.TextEditorRevealType.InCenterIfOutsideViewport);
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
    if (!isTrusted()) {
        return;
    }
    const python = await getPython(resource);
    if (terminal === null || terminal.exitStatus !== undefined) {
        terminal = vscode.window.createTerminal({ name: "Coconut", cwd: cwd });
    }
    terminal.show();
    const prefix = process.platform === "win32" && /\s/.test(python) ? "& " : "";
    terminal.sendText(prefix + [python, ...args].map(shellQuote).join(" "));
}

// the options for running code, or for compiling a file to write it if it's given
function compileArgs(compiled) {
    const args = [];
    const target = config().get("target");
    if (target || !compiled || !project.projectHasTarget(path.dirname(compiled.fsPath))) {
        args.push("--target", target || "sys");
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
    if (notebooks.isCell(editor.document)) {
        vscode.window.showInformationMessage("Notebooks can't be run or compiled as a file. Run their cells with the Coconut kernel instead.");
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
        await runInTerminal(["-m", "coconut", ...compileArgs(uri), uri.fsPath], uri, path.dirname(uri.fsPath));
    }
}

// ---------------------------------------------------------------------------------------------
// the Coconut interpreter, for running cells, selections, and statements

// {terminal, ready}, where ready resolves to the info the interpreter reports once it's ready for input
let interpreter = null;

function interpreterCwd(resource) {
    if (resource && resource.scheme === "file") {
        return path.dirname(resource.fsPath);
    }
    const folder = workspaceFolderOf(resource);
    return folder ? folder.uri.fsPath : undefined;
}

// wait for server/coconut_repl.py to write readyFile, which it does just before the interpreter first prompts
function waitForInterpreter(terminal, readyFile) {
    const fs = require("fs");
    return vscode.window.withProgress(
        { location: vscode.ProgressLocation.Window, title: "Starting the Coconut interpreter" },
        () => new Promise((resolve, reject) => {
            const deadline = Date.now() + 120000;
            const poll = () => {
                let info = null;
                try {
                    info = JSON.parse(fs.readFileSync(readyFile, "utf8"));
                } catch (err) {
                    // not written yet
                }
                if (info !== null) {
                    try {
                        fs.unlinkSync(readyFile);
                    } catch (err) {
                        // already gone
                    }
                    if (info.error) {
                        reject(new Error(info.error));
                    } else if (info.at_prompt) {
                        resolve(info);
                    } else {
                        // an old Coconut that doesn't say when it's at the prompt: give it time to get there
                        setTimeout(() => resolve(info), 5000);
                    }
                } else if (terminal.exitStatus !== undefined) {
                    reject(new Error("the Coconut interpreter exited (see its terminal for details)"));
                } else if (Date.now() > deadline) {
                    reject(new Error("timed out waiting for the Coconut interpreter to start"));
                } else {
                    setTimeout(poll, 100);
                }
            };
            poll();
        }),
    );
}

async function getInterpreter(resource) {
    if (interpreter !== null && interpreter.terminal.exitStatus === undefined) {
        return interpreter;
    }
    const python = await getPython(resource);
    const readyFile = path.join(require("os").tmpdir(), "coconut-interpreter-" + process.pid + "-" + Date.now() + ".json");
    const terminal = vscode.window.createTerminal({
        name: "Coconut Interpreter",
        shellPath: python,
        shellArgs: [
            path.join(extensionContext.extensionPath, "server", "coconut_repl.py"),
            readyFile,
            "--interact",
            ...compileArgs(),
        ],
        cwd: interpreterCwd(resource),
        iconPath: new vscode.ThemeIcon("terminal"),
    });
    const ready = waitForInterpreter(terminal, readyFile);
    ready.catch(() => undefined);  // reported by whoever sends code
    interpreter = { terminal: terminal, ready: ready };
    return interpreter;
}

// send code to the Coconut interpreter (starting it if it isn't running), returning whether it was sent
async function sendToInterpreter(code, resource) {
    if (!code || !isTrusted()) {
        return false;
    }
    const current = await getInterpreter(resource);
    current.terminal.show(true);
    let info;
    try {
        info = await current.ready;
    } catch (err) {
        vscode.window.showErrorMessage("Couldn't start the Coconut interpreter: " + err.message);
        return false;
    }
    if (info.prompt_toolkit === false) {
        vscode.window.showWarningMessage(
            "The Coconut interpreter isn't using prompt_toolkit (is COCONUT_STYLE set to none?), "
            + "so code with more than one line may not run correctly.",
        );
    }
    // a bracketed paste reaches the interpreter as one input, which it compiles and runs as a whole
    current.terminal.sendText(cells.bracketedPaste(code), true);
    if (!info.pastes) {
        // older Coconut versions wait for more lines after a multi-line input that doesn't compile
        current.terminal.sendText("", true);
    }
    return true;
}

function documentLines(document) {
    const lines = [];
    for (let i = 0; i < document.lineCount; i++) {
        lines.push(document.lineAt(i).text);
    }
    return lines;
}

function linesText(document, start, end) {
    return documentLines(document).slice(start, end + 1).join("\n");
}

function moveCursor(editor, line) {
    const position = new vscode.Position(Math.min(line, editor.document.lineCount - 1), 0);
    editor.selection = new vscode.Selection(position, position);
    editor.revealRange(new vscode.Range(position, position), vscode.TextEditorRevealType.Default);
}

function activeCoconutEditor() {
    const editor = vscode.window.activeTextEditor;
    if (!editor || editor.document.languageId !== "coconut") {
        vscode.window.showInformationMessage("Open a Coconut file first.");
        return null;
    }
    return editor;
}

// the editor for uri, if it's visible, else the active Coconut editor (code lenses pass the document's uri)
function editorFor(uri) {
    if (uri instanceof vscode.Uri) {
        const editor = vscode.window.visibleTextEditors.find((e) => e.document.uri.toString() === uri.toString());
        if (editor) {
            return editor;
        }
    }
    return activeCoconutEditor();
}

function cellCode(document, cell) {
    return cell.markdown ? "" : cells.codeToRun(linesText(document, cell.bodyStart, cell.end));
}

// the cells of editor's document and the index of the one to run: the cell at line, else the one at the cursor
function cellsAt(editor, line) {
    const found = cells.findCells(documentLines(editor.document));
    const at = typeof line === "number" ? line : editor.selection.active.line;
    return { cells: found, index: cells.cellIndexAt(found, at) };
}

async function runCell(uri, line, advance = false) {
    const editor = editorFor(uri);
    if (!editor) {
        return;
    }
    const { cells: found, index } = cellsAt(editor, line);
    if (index === -1) {
        // no cells: run the whole file in the interpreter
        await sendToInterpreter(cells.codeToRun(editor.document.getText()), editor.document.uri);
        return;
    }
    await sendToInterpreter(cellCode(editor.document, found[index]), editor.document.uri);
    if (advance && index + 1 < found.length) {
        moveCursor(editor, found[index + 1].bodyStart);
    }
}

async function runCells(uri, line, which) {
    const editor = editorFor(uri);
    if (!editor) {
        return;
    }
    const { cells: found, index } = cellsAt(editor, line);
    if (index === -1) {
        return;
    }
    const selected = which === "above" ? found.slice(0, index) : found.slice(index);
    const code = selected.map((cell) => cellCode(editor.document, cell)).filter((c) => c).join("\n\n");
    await sendToInterpreter(code, editor.document.uri);
}

// run the selection, or, without one, the top-level statement at the cursor (and move to the next statement)
async function runSelection() {
    const editor = activeCoconutEditor();
    if (!editor) {
        return;
    }
    if (!editor.selection.isEmpty) {
        await sendToInterpreter(cells.codeToRun(editor.document.getText(editor.selection)), editor.document.uri);
        return;
    }
    const statements = cells.topLevelStatements(documentLines(editor.document));
    const statement = cells.statementAt(statements, editor.selection.active.line);
    if (statement === null) {
        return;
    }
    await sendToInterpreter(cells.codeToRun(linesText(editor.document, statement.start, statement.end)), editor.document.uri);
    const next = statements[statements.indexOf(statement) + 1];
    moveCursor(editor, next ? next.start : editor.document.lineCount - 1);
}

async function openInterpreter() {
    if (!isTrusted()) {
        return;
    }
    const current = await getInterpreter(activeResource());
    current.terminal.show();
}

// "Run Cell | Run Above" (or "Run Below", for the first cell) on each cell marker, as in the Jupyter extension
class CellCodeLensProvider {
    constructor() {
        this.changed = new vscode.EventEmitter();
        this.onDidChangeCodeLenses = this.changed.event;
    }

    provideCodeLenses(document) {
        if (notebooks.isCell(document) || !config(document.uri).get("cells.codeLens", true)) {
            return [];
        }
        const lenses = [];
        const found = cells.findCells(documentLines(document));
        found.forEach((cell, i) => {
            if (cell.markdown || cell.start === cell.bodyStart) {
                return;  // nothing to run, or no marker line to put the lens on
            }
            const range = new vscode.Range(cell.start, 0, cell.start, 0);
            const args = [document.uri, cell.start];
            lenses.push(new vscode.CodeLens(range, { title: "Run Cell", command: "coconut.runCell", arguments: args }));
            lenses.push(i === 0
                ? new vscode.CodeLens(range, { title: "Run Below", command: "coconut.runCellsBelow", arguments: args })
                : new vscode.CodeLens(range, { title: "Run Above", command: "coconut.runCellsAbove", arguments: args }));
        });
        return lenses;
    }
}

// the coconut.hasCells context key decides what Ctrl+Enter and Shift+Enter do
let hasCellsTimer = null;

function updateHasCells() {
    const editor = vscode.window.activeTextEditor;
    const has = !!editor && editor.document.languageId === "coconut" && !notebooks.isCell(editor.document)
        && documentLines(editor.document).some((line) => cells.isCellMarker(line));
    vscode.commands.executeCommand("setContext", "coconut.hasCells", has);
}

// what the bundled server's 'info' command says about the Coconut installed for python (which works whichever server
// is running, and with servers that don't say where Coconut is installed), or null if that can't be found out
function checkCoconutInstallation(python) {
    return new Promise((resolve) => {
        const options = { timeout: 60000, env: Object.assign({}, process.env, { PYTHONIOENCODING: "utf-8" }) };
        // (it exits with 1 if Coconut fails to load, but still prints its JSON)
        cp.execFile(python, [bundledEntryPoint(), "info"], options, (err, stdout, stderr) => {
            const info = installation.parseInfoOutput(stdout);
            if (info === null) {
                log("Couldn't check the Coconut installation for " + python + ": " + (err || "") + "\n" + stdout + stderr);
            }
            resolve(info);
        });
    });
}

// run commands one after the other in the terminal, as a task, returning whether they all succeeded
async function runTask(name, commands) {
    for (const [command, ...args] of commands) {
        log("Running: " + [command, ...args].join(" "));
        const task = new vscode.Task(
            { type: "process", task: "install-coconut" }, vscode.TaskScope.Workspace, name, "coconut", new vscode.ProcessExecution(command, args),
        );
        const exitCode = await new Promise((resolve, reject) => {
            const running = vscode.tasks.executeTask(task);
            const disposable = vscode.tasks.onDidEndTaskProcess(async (event) => {
                if (event.execution === await running) {
                    disposable.dispose();
                    resolve(event.exitCode);
                }
            });
            running.catch(reject);
        });
        if (exitCode !== 0) {
            return false;
        }
    }
    return true;
}

async function installCoconut() {
    if (!isTrusted()) {
        return;
    }
    const python = await getPython(activeResource());
    let [info, tools] = await vscode.window.withProgress(
        { location: vscode.ProgressLocation.Window, title: "Checking the Coconut installation for " + python },
        () => Promise.all([checkCoconutInstallation(python), interpreters.installationTools(python)]),
    );
    if (info === null && installation.hasInstallationFields(lastStatus)) {
        info = lastStatus;
    }
    const pipArgs = installation.pipInstallArgs(info);
    const select = "Select Interpreter";
    if (pipArgs === null) {
        vscode.window.showWarningMessage(
            "Coconut for " + python + " is imported from " + info.coconut_location
            + ", which wasn't installed with pip, so installing Coconut with pip wouldn't change it.",
            select,
        ).then((choice) => {
            if (choice === select) {
                vscode.commands.executeCommand("coconut.selectInterpreter");
            }
        });
        return;
    }
    const action = installation.installAction(info);
    const folder = workspaceFolderOf(activeResource());
    const plan = installation.installationPlan(python, pipArgs, tools, folder && folder.uri.scheme === "file" ? path.join(folder.uri.fsPath, ".venv") : null);
    if (plan.problem) {
        const go = "Create Virtual Environment";
        const choice = await vscode.window.showWarningMessage(plan.problem, ...(plan.commands ? [go] : []), select);
        if (choice === select) {
            vscode.commands.executeCommand("coconut.selectInterpreter");
        }
        if (choice !== go) {
            return;
        }
    }
    if (await runTask(action.label + " for " + plan.python, plan.commands)) {
        warnedAbout = null;
        vscode.window.showInformationMessage(action.what + " is installed for " + plan.python + "; restarting the language server.");
        await usePython(plan.python);
    } else {
        vscode.window.showErrorMessage(
            "Couldn't " + action.verb + " " + action.what + " for " + plan.python + " (see the terminal for details).",
        );
    }
}

// ---------------------------------------------------------------------------------------------

// start the language server if this is the first time that there's something for it
function startServer() {
    if (serverWanted) {
        return restarting;
    }
    serverWanted = true;
    return queueClientChange(startClient);
}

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
    const cellCodeLenses = new CellCodeLensProvider();
    const kernels = new notebooks.KernelTracker();
    context.subscriptions.push(
        outputChannel,
        statusItem,
        vscode.workspace.registerTextDocumentContentProvider(COMPILED_SCHEME, new CompiledContentProvider()),
        vscode.window.onDidChangeActiveTextEditor(() => updateStatusItem()),
        vscode.window.onDidChangeActiveNotebookEditor(() => updateStatusItem()),
        vscode.window.onDidChangeNotebookEditorSelection(() => updateStatusItem()),
        vscode.workspace.onDidOpenTextDocument((document) => {
            if (document.languageId === "coconut") {
                startServer();
            }
        }),
        vscode.workspace.onDidOpenNotebookDocument((notebook) => kernels.opened(notebook)),
        vscode.workspace.onDidChangeNotebookDocument((event) => {
            if (event.metadata) {
                for (const cell of kernels.cellsToChange(event.notebook)) {
                    vscode.languages.setTextDocumentLanguage(cell.document, "coconut").then(undefined, (err) => log("Couldn't change a cell's language: " + err));
                }
            }
        }),
        vscode.window.onDidChangeTextEditorSelection((event) => syncCompiledViews(event.textEditor)),
        vscode.workspace.onDidChangeTextDocument((event) => {
            if (serverKind !== "bundled" && event.document.languageId === "coconut") {
                const target = compiledUriFor(uriOf(event.document));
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
            if (event.affectsConfiguration("coconut.cells.codeLens")) {
                cellCodeLenses.changed.fire();
            }
            if (event.affectsConfiguration("coconut.languageServer.enabled")
                || event.affectsConfiguration("coconut.languageServer.server")
                || event.affectsConfiguration("coconut.languageServer.pythonPath")
                || event.affectsConfiguration("coconut.languageServer.command")) {
                restartClient();
            }
        }),
        vscode.workspace.onDidGrantWorkspaceTrust(() => restartClient()),
        vscode.commands.registerCommand("coconut.restartLanguageServer", () => {
            serverWanted = true;
            return isTrusted() ? restartClient() : undefined;
        }),
        vscode.commands.registerCommand("coconut.selectInterpreter", selectInterpreter),
        vscode.commands.registerCommand("coconut.showCompiledPython", showCompiledPython),
        vscode.commands.registerCommand("coconut.runFile", runFile),
        vscode.commands.registerCommand("coconut.compileFile", compileFile),
        vscode.commands.registerCommand("coconut.openInterpreter", openInterpreter),
        vscode.commands.registerCommand("coconut.runCell", (uri, line) => runCell(uri, line)),
        vscode.commands.registerCommand("coconut.runCellAndAdvance", (uri, line) => runCell(uri, line, true)),
        vscode.commands.registerCommand("coconut.runCellsAbove", (uri, line) => runCells(uri, line, "above")),
        vscode.commands.registerCommand("coconut.runCellsBelow", (uri, line) => runCells(uri, line, "below")),
        vscode.commands.registerCommand("coconut.runSelection", runSelection),
        vscode.languages.registerCodeLensProvider({ language: "coconut" }, cellCodeLenses),
        ...goto.registerWhileStarting(vscode.languages, DOCUMENT_SELECTOR, () => (clientChanges > 0 ? restarting : null), clientFor),
        vscode.window.onDidChangeActiveTextEditor(() => updateHasCells()),
        vscode.workspace.onDidChangeTextDocument((event) => {
            const editor = vscode.window.activeTextEditor;
            if (editor && event.document === editor.document) {
                clearTimeout(hasCellsTimer);
                hasCellsTimer = setTimeout(updateHasCells, 300);
            }
        }),
        vscode.window.onDidCloseTerminal((closed) => {
            if (interpreter !== null && closed === interpreter.terminal) {
                interpreter = null;
            }
        }),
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
    updateHasCells();
    vscode.workspace.notebookDocuments.forEach((notebook) => kernels.opened(notebook));
    // queued like restarts, so a restart requested while this start is in progress (e.g. by the Python extension
    // reporting its interpreter during startup) waits for it instead of leaving two servers running
    if (vscode.workspace.textDocuments.some((document) => document.languageId === "coconut")) {
        await startServer();
    }
    // (for the integration tests, which can't see what's in the status bar otherwise)
    return { status: () => ({ text: statusItem.text, tooltip: statusItem.tooltip }) };
}

function deactivate() {
    return queueClientChange(stopClient);
}

module.exports = { activate, deactivate };
