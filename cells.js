// Finding the code to run in the Coconut interpreter: cells (delimited by "# %%" lines, as in the Jupyter
// extension's Python files) and top-level statements (for running the statement under the cursor).
//
// Everything here works on arrays of lines, so it can be unit tested without VS Code (test/unit).

"use strict";

// the Jupyter extension's default cell markers (jupyter.interactiveWindow.cellMarker.default)
const CELL_MARKER = /^\s*#\s*(%%|<codecell>|<markdowncell>|In\[\d*\]|In\[ \])/;
const MARKDOWN_MARKER = /^\s*#\s*(%%\s*\[markdown\]|<markdowncell>)/;

// a line that continues the statement before it even though it isn't indented
const DEDENTED_CLAUSE = /^(else|elif|except|finally)\b/;

function isCellMarker(line) {
    return CELL_MARKER.test(line);
}

function isBlank(line) {
    return line.trim() === "";
}

// The cells in a document, in order: {start, bodyStart, end, markdown}, where start is the cell's marker line,
// bodyStart the line after it, and end its last line (all inclusive, 0-based). Code before the first marker,
// if there's any, is a cell too (without a marker: start === bodyStart). A document without markers has no cells.
function findCells(lines) {
    const markers = [];
    lines.forEach((line, i) => {
        if (isCellMarker(line)) {
            markers.push(i);
        }
    });
    if (markers.length === 0) {
        return [];
    }
    const cells = [];
    if (lines.slice(0, markers[0]).some((line) => !isBlank(line))) {
        cells.push({ start: 0, bodyStart: 0, end: markers[0] - 1, markdown: false });
    }
    markers.forEach((marker, k) => {
        const end = (k + 1 < markers.length ? markers[k + 1] : lines.length) - 1;
        cells.push({ start: marker, bodyStart: marker + 1, end: end, markdown: MARKDOWN_MARKER.test(lines[marker]) });
    });
    return cells;
}

// the index in cells of the cell containing line (the last cell before it, for a line before every cell)
function cellIndexAt(cells, line) {
    let found = -1;
    cells.forEach((cell, i) => {
        if (cell.start <= line) {
            found = i;
        }
    });
    return found === -1 && cells.length > 0 ? 0 : found;
}

// Scan one line of code, given whether it starts inside a triple-quoted string (the string's quotes, or null)
// and the bracket depth at its start. Returns the state at the end of the line, whether the line has any code
// outside of strings and comments, and whether it ends with a backslash continuation.
function scanLine(line, state) {
    let string = state.string;
    let depth = state.depth;
    let code = false;
    let i = 0;
    while (i < line.length) {
        if (string !== null) {
            if (line[i] === "\\") {
                i += 2;
            } else if (line.startsWith(string, i)) {
                i += string.length;
                string = null;
            } else {
                i++;
            }
            continue;
        }
        const c = line[i];
        if (c === "#") {
            break;
        }
        if (c === "\"" || c === "'") {
            code = true;
            const triple = c.repeat(3);
            if (line.startsWith(triple, i)) {
                string = triple;
                i += 3;
            } else {
                // a single-quoted string ends on the same line
                i++;
                while (i < line.length && line[i] !== c) {
                    i += line[i] === "\\" ? 2 : 1;
                }
                i++;
            }
            continue;
        }
        if (!/\s/.test(c)) {
            code = true;
        }
        if ("([{".includes(c)) {
            depth++;
        } else if (")]}".includes(c)) {
            depth = Math.max(0, depth - 1);
        }
        i++;
    }
    const continued = string === null && /\\\s*$/.test(line) && !/#/.test(line.replace(/(["']).*?\1/g, ""));
    return { string: string, depth: depth, code: code, continued: continued };
}

// The top-level statements in a document, in order: {start, end} (0-based, inclusive). A statement goes on over
// indented lines, open brackets, backslash continuations, triple-quoted strings, decorators, and dedented clauses
// like else and except. Blank and comment-only lines after a statement aren't part of it.
function topLevelStatements(lines) {
    const statements = [];
    let state = { string: null, depth: 0 };
    let continuing = false;  // the line continues the one before it whatever its indentation
    let decorated = false;   // the current statement so far is just decorators
    let current = null;
    lines.forEach((line, i) => {
        const startsInside = continuing;
        const scanned = scanLine(line, state);
        state = { string: scanned.string, depth: scanned.depth };
        continuing = scanned.string !== null || scanned.depth > 0 || scanned.continued;
        if (!startsInside) {
            if (!scanned.code) {
                return;  // blank or comment-only
            }
            const indented = /^\s/.test(line);
            const startsNew = !indented && !(current && (decorated || DEDENTED_CLAUSE.test(line)));
            if (startsNew) {
                current = { start: i, end: i };
                statements.push(current);
                decorated = line.startsWith("@");
            } else if (current && !indented) {
                decorated = decorated && line.startsWith("@");
            }
        }
        if (current) {
            current.end = i;
        }
    });
    return statements;
}

// the statement containing line, else the first one after it, else null
function statementAt(statements, line) {
    for (const statement of statements) {
        if (statement.end >= line) {
            return statement;
        }
    }
    return null;
}

// remove the indentation that every non-blank line has
function dedent(text) {
    const lines = text.split(/\r?\n/);
    let common = null;
    for (const line of lines) {
        if (!isBlank(line)) {
            const indent = line.match(/^[ \t]*/)[0];
            if (common === null || !indent.startsWith(common)) {
                common = common === null ? indent : commonPrefix(common, indent);
            }
        }
    }
    return common ? lines.map((line) => (line.startsWith(common) ? line.slice(common.length) : line.trimStart())).join("\n") : lines.join("\n");
}

function commonPrefix(a, b) {
    let i = 0;
    while (i < a.length && i < b.length && a[i] === b[i]) {
        i++;
    }
    return a.slice(0, i);
}

// The code to send for some lines: dedented, without leading or trailing blank lines, and with Windows line endings
// normalized. Returns "" if there's nothing but blank lines and comments to run.
function codeToRun(text) {
    const lines = dedent(text).split("\n").map((line) => line.replace(/\s+$/, ""));
    while (lines.length && isBlank(lines[0])) {
        lines.shift();
    }
    while (lines.length && isBlank(lines[lines.length - 1])) {
        lines.pop();
    }
    const hasCode = topLevelStatements(lines).length > 0 || lines.some((line) => !isBlank(line) && !/^\s*#/.test(line));
    return hasCode ? lines.join("\n") : "";
}

// Wrap code in a bracketed paste, so that the Coconut interpreter (through prompt_toolkit) takes it as a single
// input, blank lines and all.
function bracketedPaste(code) {
    return "\x1b[200~" + code + "\x1b[201~";
}

module.exports = {
    isCellMarker,
    findCells,
    cellIndexAt,
    topLevelStatements,
    statementAt,
    dedent,
    codeToRun,
    bracketedPaste,
};
