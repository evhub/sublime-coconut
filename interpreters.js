// Finding Python interpreters that have Coconut, for when the Python extension isn't there to say which one to use, or
// Coconut isn't installed for the one that it says (but is somewhere else that's likely to be meant).
//
// Nothing here needs VS Code, so it can be unit tested (test/unit).

"use strict";

const cp = require("child_process");
const fs = require("fs");
const path = require("path");

// what virtual environments made inside a project are usually called (the same as in server/coconut_ls/environment.py)
const VENV_NAMES = [".venv", "venv"];

const isWindows = process.platform === "win32";

function isFile(file) {
    try {
        return fs.statSync(file).isFile();
    } catch (err) {
        return false;
    }
}

// the interpreter of a virtual environment, or null if directory isn't one
function venvPython(directory) {
    if (!isFile(path.join(directory, "pyvenv.cfg"))) {
        return null;
    }
    const names = isWindows ? [path.join("Scripts", "python.exe")] : [path.join("bin", "python"), path.join("bin", "python3")];
    return names.map((name) => path.join(directory, name)).find(isFile) || null;
}

// the interpreters of the virtual environments in a directory and its parents (up to top, if it's one of them), with the
// nearest first
function nearbyVenvPythons(directory, top) {
    const found = [];
    while (directory) {
        for (const name of VENV_NAMES) {
            const python = venvPython(path.join(directory, name));
            if (python) {
                found.push(python);
            }
        }
        const parent = path.dirname(directory);
        if (directory === top || parent === directory) {
            break;
        }
        directory = parent;
    }
    return found;
}

// where a command is on the PATH, or null
function findCommand(name, env = process.env) {
    const extensions = isWindows ? [".exe"] : [""];
    const dirs = (env.PATH || env.Path || "").split(path.delimiter).filter((dir) => dir && path.isAbsolute(dir));
    for (const dir of dirs) {
        for (const extension of extensions) {
            const file = path.join(dir, name + extension);
            // (in WindowsApps, python.exe can be a link to the Microsoft Store rather than Python)
            if (isFile(file)) {
                return file;
            }
        }
    }
    return null;
}

// the interpreter that a script installed by pip, pipx, or uv runs with, going by its first lines (or, on Windows, what
// the .exe that starts it ends with), or null if that isn't known
function scriptPython(file) {
    let text;
    try {
        const data = fs.readFileSync(file);
        text = isWindows ? data.subarray(-20000).toString("latin1") : data.subarray(0, 4096).toString("utf8");
    } catch (err) {
        return null;
    }
    // (if the path is long or has a space in it, it's #!/bin/sh and then '''exec' "<path>" "$0" "$@")
    const match = isWindows
        ? /#!"?([A-Za-z]:[^"\r\n]*python[\w.]*\.exe)/i.exec(text)
        : /^#!\s*(\/[^\r\n]*?(?:python|pypy)[\w.-]*)[ \t]*(?:-\S+[ \t]*)?\r?\n/.exec(text) || /^#![^\n]*\/sh\n'''exec' "?([^"\n]*?(?:python|pypy)[\w.-]*)"? "\$0"/.exec(text);
    return match && !/\/env /.test(match[1]) && isFile(match[1]) ? match[1] : null;
}

// whether Coconut can be found by an interpreter (which has to be run to tell, as there are many places that it can be)
function hasCoconut(python) {
    return new Promise((resolve) => {
        const code = "import importlib.util, sys; sys.exit(importlib.util.find_spec('coconut') is None)";
        // (python -c looks in the current directory first, which could have a directory called coconut in it)
        cp.execFile(python, ["-c", code], { cwd: __dirname, timeout: 20000 }, (err) => resolve(!err));
    });
}

// what there is to install packages for an interpreter with: whether it has pip, whether it's one that packages can't be installed for
// (since the operating system or uv manages it: https://peps.python.org/pep-0668), and where uv is, or null if nothing has it
function installationTools(python, env = process.env) {
    const code = [
        "import importlib.util, json, os, sys, sysconfig",
        "in_venv = sys.prefix != getattr(sys, 'base_prefix', sys.prefix) or os.path.isdir(os.path.join(sys.prefix, 'conda-meta'))",
        "managed = not in_venv and os.path.isfile(os.path.join(sysconfig.get_path('stdlib'), 'EXTERNALLY-MANAGED'))",
        "print(json.dumps({'pip': importlib.util.find_spec('pip') is not None, 'managed': managed}))",
    ].join("\n");
    return new Promise((resolve) => {
        cp.execFile(python, ["-c", code], { cwd: __dirname, timeout: 20000 }, (err, stdout) => {
            let found;
            try {
                found = JSON.parse(stdout);
            } catch (parseErr) {  // (what's wrong with it is then said by trying to install something for it)
                found = { pip: true, managed: false };
            }
            resolve(Object.assign(found, { uv: findCommand("uv", env) }));
        });
    });
}

// the interpreters that could be meant by a file in a directory (which is in the workspace folder top, or not in any), with
// the likeliest first: the activated virtual environment's, those of the virtual environments around it, the one that running
// python3 starts, and the one that the coconut command runs with (such as if it's installed with uv or pipx)
function candidates(directory, top, env = process.env) {
    const found = [];
    if (env.VIRTUAL_ENV) {
        found.push(venvPython(env.VIRTUAL_ENV));
    }
    if (directory) {
        found.push(...nearbyVenvPythons(directory, top || directory));
    }
    found.push(...(isWindows ? ["python"] : ["python3", "python"]).map((name) => findCommand(name, env)).filter((python) => python).slice(0, 1));
    const command = findCommand("coconut", env);
    if (command) {
        found.push(scriptPython(command));
    }
    return found.filter((python, i) => python && found.indexOf(python) === i);
}

// the first of some interpreters that has Coconut, or null
async function firstWithCoconut(pythons, check = hasCoconut) {
    for (const python of pythons) {
        if (await check(python)) {
            return python;
        }
    }
    return null;
}

module.exports = { venvPython, nearbyVenvPythons, findCommand, scriptPython, hasCoconut, installationTools, candidates, firstWithCoconut };
