// Unit tests for test/runTest.js's VS Code download retries (run with: node --test test/unit)

"use strict";

const test = require("node:test");
const assert = require("node:assert");
const cp = require("node:child_process");
const path = require("node:path");
const { getVSCode } = require("../runTest");

test("a dropped download with an unhandled rejection is retried", () => {
    // (in a plain node process, as node --test handles unhandled rejections itself)
    const script = `
        const { getVSCode } = require(${JSON.stringify(path.resolve(__dirname, "..", "runTest.js"))});
        let calls = 0;
        // like @vscode/test-electron when the connection drops: unpacking fails, and its archive check rejects unhandled
        async function download() {
            calls++;
            if (calls === 1) {
                Promise.reject(new Error("aborted"));
                throw new Error("aborted");
            }
            return "/path/to/code";
        }
        getVSCode(download, 1).then((codePath) => {
            // (and the handler is only there while downloading)
            console.log(JSON.stringify({ codePath, calls, listeners: process.listenerCount("unhandledRejection") }));
        });
    `;
    const result = cp.spawnSync(process.execPath, ["-e", script], { encoding: "utf8" });
    assert.strictEqual(result.status, 0, result.stderr);
    assert.deepStrictEqual(JSON.parse(result.stdout), { codePath: "/path/to/code", calls: 2, listeners: 0 });
});

test("downloading gives up after its attempts", async () => {
    let calls = 0;
    async function download() {
        calls++;
        throw new Error("ECONNRESET");
    }
    await assert.rejects(getVSCode(download, 1), /ECONNRESET/);
    assert.strictEqual(calls, 4);
});
