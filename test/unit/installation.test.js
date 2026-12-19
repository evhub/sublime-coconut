// Unit tests for installation.js (run with: node --test test/unit)

"use strict";

const test = require("node:test");
const assert = require("node:assert");
const installation = require("../../installation");

const PYTHON = "/venv/bin/python";

test("not installed", () => {
    const status = { coconut_version: null, coconut_error: "ModuleNotFoundError: No module named 'coconut'", python_executable: PYTHON, coconut_installed: false, coconut_location: null, coconut_distribution: null, coconut_editable: null };
    assert.deepStrictEqual(installation.pipInstallArgs(status), ["install", "--upgrade", "coconut"]);
    assert.strictEqual(installation.installAction(status).label, "Install Coconut");
    assert.deepStrictEqual(installation.coconutProblem(status), { title: "Coconut not installed", message: "Coconut isn't installed for " + PYTHON });
    assert.strictEqual(
        installation.coconutWarning(status),
        "Coconut isn't installed for " + PYTHON + ". Install it to get errors, hover, completions, and go to definition for Coconut files.",
    );
});

test("coconut-develop that fails to load is upgraded, not replaced by coconut", () => {
    const status = {
        coconut_version: null,
        coconut_error: "ImportError: This version of Coconut requires cPyparsing version >= 2.4.7.2.5.0.",
        python_executable: PYTHON,
        coconut_installed: true,
        coconut_location: "/venv/lib/python3.13/site-packages/coconut",
        coconut_distribution: "coconut-develop",
        coconut_editable: null,
    };
    assert.deepStrictEqual(installation.pipInstallArgs(status), ["install", "--upgrade", "coconut-develop"]);
    assert.deepStrictEqual(installation.installAction(status), { label: "Upgrade coconut-develop", verb: "upgrade", what: "coconut-develop" });
    const problem = installation.coconutProblem(status);
    assert.strictEqual(problem.title, "Coconut failed to load");
    assert.strictEqual(problem.message, "Coconut is installed for " + PYTHON + " (coconut-develop) but failed to load: " + status.coconut_error);
    assert.strictEqual(
        installation.coconutWarning(status),
        "Coconut is installed for " + PYTHON + " (coconut-develop) but failed to load: ImportError: This version of Coconut requires "
        + "cPyparsing version >= 2.4.7.2.5.0. Until it loads, Coconut files won't get errors, hover, completions, or go to definition.",
    );
});

test("a released Coconut is upgraded", () => {
    const status = { coconut_version: "3.1.2", python_executable: PYTHON, coconut_installed: true, coconut_distribution: "coconut", coconut_editable: null };
    assert.deepStrictEqual(installation.pipInstallArgs(status), ["install", "--upgrade", "coconut"]);
    assert.strictEqual(installation.installAction(status).label, "Upgrade Coconut");
});

test("an editable install is reinstalled from its source directory", () => {
    const status = { coconut_version: null, coconut_error: "ImportError: oops", python_executable: PYTHON, coconut_installed: true, coconut_location: "/src/coconut/coconut", coconut_distribution: "coconut-develop", coconut_editable: "/src/coconut" };
    assert.deepStrictEqual(installation.pipInstallArgs(status), ["install", "-e", "/src/coconut"]);
    assert.deepStrictEqual(installation.installAction(status), { label: "Reinstall coconut-develop", verb: "reinstall", what: "coconut-develop from /src/coconut" });
    assert.strictEqual(
        installation.coconutProblem(status).message,
        "Coconut is installed for " + PYTHON + " (an editable install of coconut-develop from /src/coconut) but failed to load: ImportError: oops",
    );
});

test("Coconut that pip didn't install isn't installed over", () => {
    const status = { coconut_version: null, coconut_error: "SyntaxError: invalid syntax", python_executable: PYTHON, coconut_installed: true, coconut_location: "/src/coconut/coconut", coconut_distribution: null, coconut_editable: null };
    assert.strictEqual(installation.pipInstallArgs(status), null);
    assert.strictEqual(installation.installAction(status), null);
    assert.strictEqual(
        installation.coconutProblem(status).message,
        "Coconut is installed for " + PYTHON + " (from /src/coconut/coconut) but failed to load: SyntaxError: invalid syntax",
    );
});

test("statuses from older servers are treated as before", () => {
    const status = { coconut_version: null, coconut_error: "ImportError: whatever", python_executable: PYTHON };
    assert.strictEqual(installation.hasInstallationFields(status), false);
    assert.deepStrictEqual(installation.pipInstallArgs(status), ["install", "--upgrade", "coconut"]);
    assert.strictEqual(installation.installAction(status).label, "Install Coconut");
    assert.strictEqual(installation.coconutProblem(status).message, "Coconut isn't installed for " + PYTHON);
    assert.deepStrictEqual(installation.pipInstallArgs(null), ["install", "--upgrade", "coconut"]);
    // and can be told where Coconut is installed by the 'info' command
    const info = { coconut_version: null, coconut_installed: true, coconut_location: "/x/coconut", coconut_distribution: "coconut-develop", coconut_editable: null };
    const merged = installation.withInstallation(status, info);
    assert.strictEqual(merged.coconut_error, "ImportError: whatever");
    assert.strictEqual(merged.coconut_distribution, "coconut-develop");
    assert.strictEqual(installation.installAction(merged).label, "Upgrade coconut-develop");
});

test("parsing the info command's output", () => {
    const json = JSON.stringify({ python_executable: PYTHON, coconut_version: null, coconut_installed: false, coconut_distribution: null }, null, 2);
    assert.strictEqual(installation.parseInfoOutput(json).coconut_installed, false);
    // (with whatever importing Coconut printed first)
    assert.strictEqual(installation.parseInfoOutput("some warning {\n" + json + "\n").python_executable, PYTHON);
    // (older versions of the bundled server don't say where Coconut is installed)
    assert.strictEqual(installation.parseInfoOutput(JSON.stringify({ coconut_version: null })), null);
    assert.strictEqual(installation.parseInfoOutput(""), null);
    assert.strictEqual(installation.parseInfoOutput("Traceback (most recent call last):\n"), null);
    assert.strictEqual(installation.parseInfoOutput(undefined), null);
});
