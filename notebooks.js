// Jupyter notebooks: which documents are cells, and which cells have to be made Coconut ones when a kernel is selected.
//
// Nothing here needs VS Code to be loaded, so it can be unit tested (test/unit).

"use strict";

const CELL_SCHEME = "vscode-notebook-cell";
// what the cells of a notebook are in before there's anything that says otherwise (without the Python extension, plaintext)
const DEFAULT_LANGUAGES = ["python", "plaintext"];

function isCell(document) {
    return document.uri.scheme === CELL_SCHEME;
}

// the notebook that a document is a cell of, or undefined if it isn't one
function notebookOf(document, notebooks) {
    const uri = document.uri.toString();
    return isCell(document) ? notebooks.find((notebook) => notebook.getCells().some((cell) => cell.document.uri.toString() === uri)) : undefined;
}

// what language a notebook says that it's in, going by the metadata that VS Code gives it (which has the file's in it), or null
function notebookLanguage(metadata) {
    const inFile = (metadata && (metadata.metadata || (metadata.custom && metadata.custom.metadata))) || {};
    const kernel = inFile.kernelspec || {};
    const language = (inFile.language_info && inFile.language_info.name) || kernel.language
        || (String(kernel.name).startsWith("coconut") ? "coconut" : null);
    return language ? String(language).toLowerCase() : null;
}

// Keeps track of the notebooks' languages, so that it can tell when one starts using the Coconut kernel. The Jupyter extension
// puts the language of the kernel that's selected in the notebook's metadata, but only changes the language of the cells for
// languages that it knows about, so in a new notebook they'd stay Python ones.
class KernelTracker {
    constructor() {
        this.languages = new WeakMap();
    }

    opened(notebook) {
        this.languages.set(notebook, notebookLanguage(notebook.metadata));
    }

    // the cells of a notebook whose metadata has changed that should now be Coconut ones
    cellsToChange(notebook) {
        const before = this.languages.get(notebook);
        const now = notebookLanguage(notebook.metadata);
        this.languages.set(notebook, now);
        if (now !== "coconut" || before === "coconut") {
            return [];
        }
        return notebook.getCells().filter((cell) => [before, ...DEFAULT_LANGUAGES].includes(cell.document.languageId));
    }
}

module.exports = { CELL_SCHEME, KernelTracker, isCell, notebookLanguage, notebookOf };
