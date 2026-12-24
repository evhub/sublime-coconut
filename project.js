// Reading what the extension needs to know from a project's configuration for Coconut ([tool.coconut] in pyproject.toml).
//
// Nothing here needs VS Code, so it can be unit tested (test/unit).

"use strict";

const fs = require("fs");
const path = require("path");

// the pyproject.toml that applies to the files in a directory, which is the nearest one, or null
function findProjectFile(directory) {
    for (;;) {
        const file = path.join(directory, "pyproject.toml");
        if (fs.existsSync(file)) {
            return file;
        }
        const parent = path.dirname(directory);
        if (parent === directory) {
            return null;
        }
        directory = parent;
    }
}

// whether the project that a directory is in says which Python version to compile for (which --target would take precedence over)
function projectHasTarget(directory) {
    const file = findProjectFile(directory);
    if (file === null) {
        return false;
    }
    let text;
    try {
        text = fs.readFileSync(file, "utf8");
    } catch (err) {
        return false;
    }
    let inTable = false;
    for (const line of text.split(/\r?\n/)) {
        if (/^\s*\[/.test(line)) {
            inTable = /^\s*\[\s*tool\s*\.\s*coconut\s*\]\s*(#.*)?$/.test(line);
        } else if (inTable && /^\s*(target|"target"|'target')\s*=/.test(line)) {
            return true;
        }
    }
    return false;
}

module.exports = { findProjectFile, projectHasTarget };
