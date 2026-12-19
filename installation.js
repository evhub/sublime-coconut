// Describing the Coconut installation in an interpreter, and installing or upgrading it without replacing a different
// installation of it, from what the language server's coconut/status notification (or the bundled server's 'info'
// command) says about it.
//
// Nothing here needs VS Code, so it can be unit tested (test/unit).

"use strict";

// the fields of a coconut/status (and of the 'info' command's output) that say where Coconut is installed: whether the
// coconut package is there (even if importing it fails), the directory it's imported from, the installed distribution
// that provides it ("coconut-develop", "coconut", or null, e.g. for a source checkout), and the source directory of
// an editable install (servers from before these were added don't send them)
const INSTALLATION_FIELDS = ["coconut_installed", "coconut_location", "coconut_distribution", "coconut_editable"];

// whether a coconut/status says where Coconut is installed (servers from before that don't)
function hasInstallationFields(status) {
    return !!status && "coconut_installed" in status;
}

// the JSON the bundled server's 'info' command prints, from its output, or null if there isn't any (or it's from a
// version that doesn't say where Coconut is installed)
function parseInfoOutput(stdout) {
    const output = String(stdout || "");
    // (anything that importing Coconut printed comes first)
    const start = output.search(/^\{/m);
    if (start === -1) {
        return null;
    }
    let info;
    try {
        info = JSON.parse(output.slice(start));
    } catch (err) {
        return null;
    }
    return hasInstallationFields(info) ? info : null;
}

// status with the INSTALLATION_FIELDS from info (for a status from a server that doesn't send them)
function withInstallation(status, info) {
    const result = Object.assign({}, status);
    INSTALLATION_FIELDS.forEach((field) => {
        result[field] = info[field] === undefined ? null : info[field];
    });
    return result;
}

// the pip arguments that install or upgrade Coconut for an interpreter without replacing a different installation of
// it, given its INSTALLATION_FIELDS, or null if Coconut is there but wasn't installed with pip (e.g. it's imported
// from a source checkout, which pip installing it wouldn't change). Installing coconut where coconut-develop is
// installed would replace the development version with the latest release (both install the same package), and
// upgrading an editable install would replace it with a copy from PyPI, so this upgrades coconut-develop if that's
// what's installed and reinstalls an editable install from its source directory.
function pipInstallArgs(info) {
    if (info && info.coconut_editable) {
        return ["install", "-e", info.coconut_editable];
    }
    if (info && info.coconut_distribution) {
        return ["install", "--upgrade", info.coconut_distribution];
    }
    if (info && info.coconut_installed) {
        return null;
    }
    return ["install", "--upgrade", "coconut"];
}

// what running pipInstallArgs(info) does: {label (for a button), verb, what (it installs)}, or null if nothing
function installAction(info) {
    if (pipInstallArgs(info) === null) {
        return null;
    }
    const what = info && info.coconut_distribution === "coconut-develop" ? "coconut-develop" : "Coconut";
    if (info && info.coconut_editable) {
        return { label: "Reinstall " + what, verb: "reinstall", what: what + " from " + info.coconut_editable };
    }
    if (info && info.coconut_installed) {
        return { label: "Upgrade " + what, verb: "upgrade", what: what };
    }
    return { label: "Install Coconut", verb: "install", what: "Coconut" };
}

// for a coconut/status without a working Coconut: {title, message} saying whether Coconut isn't installed or is
// installed but failed to load (statuses without INSTALLATION_FIELDS are taken to mean it isn't installed)
function coconutProblem(status) {
    const python = status.python_executable || "the selected interpreter";
    if (!status.coconut_installed) {
        return { title: "Coconut not installed", message: "Coconut isn't installed for " + python };
    }
    let where = "";
    if (status.coconut_editable) {
        where = " (an editable install of " + (status.coconut_distribution || "Coconut") + " from " + status.coconut_editable + ")";
    } else if (status.coconut_distribution) {
        where = " (" + status.coconut_distribution + ")";
    } else if (status.coconut_location) {
        where = " (from " + status.coconut_location + ")";
    }
    return {
        title: "Coconut failed to load",
        message: "Coconut is installed for " + python + where + " but failed to load: " + (status.coconut_error || "unknown error"),
    };
}

// the warning to show for a coconut/status without a working Coconut
function coconutWarning(status) {
    const message = coconutProblem(status).message;
    if (status.coconut_installed) {
        return message.replace(/\.$/, "") + ". Until it loads, Coconut files won't get errors, hover, completions, or go to definition.";
    }
    return message + ". Install it to get errors, hover, completions, and go to definition for Coconut files.";
}

module.exports = {
    INSTALLATION_FIELDS,
    hasInstallationFields,
    parseInfoOutput,
    withInstallation,
    pipInstallArgs,
    installAction,
    coconutProblem,
    coconutWarning,
};
