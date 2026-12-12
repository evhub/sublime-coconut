// Runs the extension's integration tests in a real VS Code instance.
//   COCONUT_TEST_PYTHON=/path/to/python-with-coconut node test/runTest.js
// (on Linux without a display, run under xvfb-run)

"use strict";

const fs = require("fs");
const net = require("net");
const os = require("os");
const path = require("path");
const { downloadAndUnzipVSCode, runTests } = require("@vscode/test-electron");

const DOWNLOAD_ATTEMPTS = 4;

// Node gives each address only 250ms to connect before trying the next (and on CI runners without IPv6,
// a slow IPv4 connection then fails the download with ETIMEDOUT), so allow more time per address
if (net.setDefaultAutoSelectFamilyAttemptTimeout) {
    net.setDefaultAutoSelectFamilyAttemptTimeout(5000);
}

// @vscode/test-electron (through at least 3.1.0) doesn't wait for its check of the downloaded archive when unpacking it
//  fails, so when the connection drops, that check's rejection goes unhandled, which ends the process before the download
//  is retried (by test-electron or by getVSCode), so getVSCode just logs rejections like that
function logDownloadRejection(err) {
    console.error("Downloading VS Code failed (retrying):", err);
}

// downloads VS Code (or finds it in .vscode-test), retrying network errors, so only the tests themselves can fail the run
async function getVSCode(download = downloadAndUnzipVSCode, retryDelay = 5000) {
    process.on("unhandledRejection", logDownloadRejection);
    try {
        for (let attempt = 1; ; attempt++) {
            try {
                return await download({});
            } catch (err) {
                if (attempt >= DOWNLOAD_ATTEMPTS) {
                    throw err;
                }
                console.error(`Downloading VS Code failed (attempt ${attempt} of ${DOWNLOAD_ATTEMPTS}), retrying:`, err);
                await new Promise((resolve) => setTimeout(resolve, retryDelay * attempt));
            }
        }
    } finally {
        process.off("unhandledRejection", logDownloadRejection);
    }
}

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
    let vscodeExecutablePath;
    try {
        vscodeExecutablePath = await getVSCode();
    } catch (err) {
        console.error("Couldn't download VS Code:", err);
        process.exit(1);
    }
    try {
        await runTests({
            vscodeExecutablePath,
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

module.exports = { getVSCode };

if (require.main === module) {
    main();
}
