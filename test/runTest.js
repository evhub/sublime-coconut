// Runs the extension's integration tests in a real VS Code instance.
//   COCONUT_TEST_PYTHON=/path/to/python-with-coconut node test/runTest.js
// (on Linux without a display, run under xvfb-run)

"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const { runTests } = require("@vscode/test-electron");

async function main() {
    // the stand-in Python extension supplies the interpreter (COCONUT_TEST_PYTHON) the way the real one does
    const extensionDevelopmentPath = [path.resolve(__dirname, ".."), path.resolve(__dirname, "fake-python-extension")];
    const extensionTestsPath = path.resolve(__dirname, "suite", "index.js");
    // copy the fixture so tests can't modify the checked-in files
    const workspace = fs.mkdtempSync(path.join(os.tmpdir(), "coconut-vscode-test-"));
    fs.copyFileSync(path.join(__dirname, "fixture", "main.coco"), path.join(workspace, "main.coco"));
    fs.mkdirSync(path.join(workspace, ".vscode"));
    fs.writeFileSync(path.join(workspace, ".vscode", "settings.json"), JSON.stringify({
        // no coconut.languageServer.pythonPath: like most users, take the interpreter from the Python extension
        // COCONUT_TEST_SERVER=coconut tests with Coconut's own 'coconut --lsp' (needs coconut[lsp])
        "coconut.languageServer.server": process.env.COCONUT_TEST_SERVER || "bundled",
    }));
    try {
        await runTests({
            extensionDevelopmentPath,
            extensionTestsPath,
            extensionTestsEnv: {
                COCONUT_TEST_SERVER: process.env.COCONUT_TEST_SERVER || "bundled",
                COCONUT_TEST_PYTHON: process.env.COCONUT_TEST_PYTHON || (process.platform === "win32" ? "python" : "python3"),
            },
            launchArgs: [workspace, "--disable-extensions", "--disable-workspace-trust", "--skip-welcome", "--skip-release-notes"],
        });
    } catch (err) {
        console.error("Integration tests failed:", err);
        process.exit(1);
    }
}

main();
