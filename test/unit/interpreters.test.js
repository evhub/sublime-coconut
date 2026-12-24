// Unit tests for interpreters.js (run with: node --test test/unit)

"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const interpreters = require("../../interpreters");

const isWindows = process.platform === "win32";

function inTemporaryDirectory(run) {
    return async () => {
        const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "coconut interpreters-")));
        try {
            await run(root);
        } finally {
            fs.rmSync(root, { recursive: true, force: true });
        }
    };
}

function writeFile(file, text = "") {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
    return file;
}

function makeVenv(directory) {
    writeFile(path.join(directory, "pyvenv.cfg"));
    return writeFile(path.join(directory, ...(isWindows ? ["Scripts", "python.exe"] : ["bin", "python"])));
}

test("virtual environments around a file, up to the workspace folder", inTemporaryDirectory((root) => {
    const outer = makeVenv(path.join(root, ".venv"));
    const workspace = path.join(root, "workspace");
    const top = makeVenv(path.join(workspace, ".venv"));
    const nested = makeVenv(path.join(workspace, "packages", "a", "venv"));
    const src = path.join(workspace, "packages", "a", "src");
    fs.mkdirSync(src);
    fs.mkdirSync(path.join(src, "venv"));  // (which isn't a virtual environment)
    assert.deepStrictEqual(interpreters.nearbyVenvPythons(src, workspace), [nested, top]);
    assert.deepStrictEqual(interpreters.nearbyVenvPythons(workspace, workspace), [top]);
    assert.deepStrictEqual(interpreters.nearbyVenvPythons(root, root), [outer]);
}));

test("likeliest interpreters", inTemporaryDirectory((root) => {
    const exe = isWindows ? ".exe" : "";
    const active = makeVenv(path.join(root, "active"));
    const nearby = makeVenv(path.join(root, "workspace", ".venv"));
    const python = writeFile(path.join(root, "bin", isWindows ? "python.exe" : "python3"));
    const env = { PATH: ["relative", path.join(root, "missing"), path.join(root, "bin")].join(path.delimiter) };
    const workspace = path.join(root, "workspace");
    assert.deepStrictEqual(interpreters.candidates(workspace, workspace, env), [nearby, python]);
    assert.deepStrictEqual(interpreters.candidates(undefined, undefined, env), [python]);
    assert.deepStrictEqual(interpreters.candidates(workspace, workspace, Object.assign({ VIRTUAL_ENV: path.join(root, "active") }, env)), [active, nearby, python]);
    // (each one only once)
    assert.deepStrictEqual(interpreters.candidates(workspace, workspace, Object.assign({ VIRTUAL_ENV: path.join(workspace, ".venv") }, env)), [nearby, python]);
    // the one that a coconut command installed on its own runs with
    const tool = makeVenv(path.join(root, "tools", "coconut"));
    const script = path.join(root, "bin", "coconut" + exe);
    for (const text of isWindows
        ? ["MZ\0\0#!" + tool + "\r\nPK\x03\x04", 'MZ\0\0#!"' + tool + '"\r\nPK\x03\x04']
        : ["#!" + tool + "\nimport sys\n", "#!/bin/sh\n'''exec' \"" + tool + "\" \"$0\" \"$@\"\n' '''\nimport sys\n", "#!/bin/sh\n'''exec' " + tool + " \"$0\" \"$@\"\n' '''\nimport sys\n"]
    ) {
        writeFile(script, text);
        assert.deepStrictEqual(interpreters.candidates(undefined, undefined, env), [python, tool], text);
    }
    for (const text of ["", "#!/usr/bin/env python3\n", "#!" + path.join(root, "gone", "python") + "\n"]) {
        writeFile(script, text);
        assert.deepStrictEqual(interpreters.candidates(undefined, undefined, env), [python], text);
    }
}));

test("first interpreter with Coconut", async () => {
    const checked = [];
    const check = async (python) => {
        checked.push(python);
        return python === "b";
    };
    assert.strictEqual(await interpreters.firstWithCoconut(["a", "b", "c"], check), "b");
    assert.deepStrictEqual(checked, ["a", "b"]);
    assert.strictEqual(await interpreters.firstWithCoconut(["a"], check), null);
    assert.strictEqual(await interpreters.firstWithCoconut([], check), null);
});

test("asking interpreters that can't be run", inTemporaryDirectory(async (root) => {
    const python = path.join(root, "python");
    assert.strictEqual(await interpreters.hasCoconut(python), false);
    assert.deepStrictEqual(await interpreters.installationTools(python, { PATH: "" }), { pip: true, managed: false, uv: null });
}));
