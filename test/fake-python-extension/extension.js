// A stand-in for the Python extension (ms-python.python) in the integration tests: it supplies the
// interpreter through the same API, and, like the real extension, reports the interpreter it settles on
// while VS Code is starting up (which used to leave two Coconut language servers running).

"use strict";

const path = require("path");
const vscode = require("vscode");

function activate() {
    const python = process.env.COCONUT_TEST_PYTHON || (process.platform === "win32" ? "python" : "python3");
    const envPath = { id: python, path: python };
    const changed = new vscode.EventEmitter();
    let announced = false;
    return {
        environments: {
            getActiveEnvironmentPath: () => envPath,
            resolveEnvironment: async () => (path.isAbsolute(python) ? { executable: { uri: vscode.Uri.file(python) } } : undefined),
            onDidChangeActiveEnvironmentPath(listener, thisArg, disposables) {
                const disposable = changed.event(listener, thisArg, disposables);
                if (!announced) {
                    announced = true;
                    setTimeout(() => changed.fire(envPath), 0);
                }
                return disposable;
            },
        },
    };
}

module.exports = { activate };
