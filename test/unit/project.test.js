// Unit tests for project.js (run with: node --test test/unit)

"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const project = require("../../project");

test("whether a project says which Python version to compile for", () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "coconut-project-test-"));
    try {
        const src = path.join(root, "src", "pkg");
        fs.mkdirSync(src, { recursive: true });
        const file = path.join(root, "pyproject.toml");
        for (const [text, expected] of [
            ['[tool.coconut]\ntarget = "3.10"\n', true],
            ['[project]\r\nname = "x"\r\n\r\n[ tool.coconut ]  # for Coconut\r\nstrict = true\r\n"target"="3"\r\n', true],
            ["[tool.coconut]\nstrict = true\n", false],
            ['[tool.coconut]\n# target = "3.10"\n', false],
            ['[tool.coconut]\nstrict = true\n[tool.black]\ntarget = "py310"\n', false],
            ["", false],
        ]) {
            fs.writeFileSync(file, text);
            assert.strictEqual(project.projectHasTarget(src), expected, text);
        }
        // (the nearest pyproject.toml is the one that applies, even if it says nothing about Coconut)
        fs.writeFileSync(file, '[tool.coconut]\ntarget = "3.10"\n');
        fs.writeFileSync(path.join(src, "pyproject.toml"), "[project]\n");
        assert.strictEqual(project.projectHasTarget(src), false);
        assert.strictEqual(project.projectHasTarget(path.dirname(src)), true);
    } finally {
        fs.rmSync(root, { recursive: true, force: true });
    }
});
