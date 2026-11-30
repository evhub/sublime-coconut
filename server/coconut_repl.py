#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Starts Coconut's interpreter for the VS Code extension's Run Cell and Run Selection commands.

Usage: python coconut_repl.py READY_FILE [coconut arguments...]

This runs `coconut` with the given arguments (normally --interact), with two changes:
- Just before the interpreter first prompts for input, it writes READY_FILE, a JSON object, so the extension
  knows when it can send code (code sent any earlier can get lost).
- The extension sends code as a bracketed paste, which reaches the interpreter as a single multi-line input.
  Such an input is compiled as a whole, so that if it doesn't compile, the error shows right away, rather than
  the interpreter waiting for more lines (which would then swallow the next code sent).

Both changes are skipped if they don't apply to the installed version of Coconut, and READY_FILE says which apply.
"""

from __future__ import print_function, absolute_import, unicode_literals, division

import json
import os
import sys


def write_ready_file(path, info):
    """Write the ready file atomically, so the extension never reads half of it."""
    temp = path + ".tmp"
    with open(temp, "w") as f:
        json.dump(info, f)
    os.rename(temp, path)


def main():
    if len(sys.argv) < 2:
        print("usage: python coconut_repl.py READY_FILE [coconut arguments...]", file=sys.stderr)
        return 2
    ready_file = sys.argv[1]
    sys.argv = [sys.argv[0]] + sys.argv[2:]

    try:
        from coconut.command import Command
    except ImportError as err:
        print("Coconut isn't installed for {python} ({err}).".format(python=sys.executable, err=err), file=sys.stderr)
        print("Run 'Coconut: Install/Upgrade Coconut in the Selected Interpreter' to install it.", file=sys.stderr)
        write_ready_file(ready_file, {"error": "Coconut isn't installed for " + sys.executable})
        return 1

    info = {"at_prompt": False, "pastes": False, "prompt_toolkit": None}

    # compile multi-line (pasted) input as a whole
    try:
        from coconut.exceptions import CoconutException
        from coconut.terminal import logger
        original_handle_input = Command.handle_input
        Command.parse_block  # noqa: B018 (make sure it exists)
    except (ImportError, AttributeError):
        pass
    else:
        def handle_input(self, code):
            if "\n" in code.strip():
                try:
                    return self.parse_block(code)
                except CoconutException:
                    logger.print_exc()
                    return None
            return original_handle_input(self, code)
        Command.handle_input = handle_input
        info["pastes"] = True

    # write the ready file right before the first prompt
    try:
        from coconut.command.util import Prompt
        original_input = Prompt.input
    except (ImportError, AttributeError):
        write_ready_file(ready_file, info)
    else:
        def prompt_input(self, *args, **kwargs):
            if not info["at_prompt"]:
                info["at_prompt"] = True
                # without prompt_toolkit (e.g. with --style none), pastes arrive one line at a time
                info["prompt_toolkit"] = getattr(self, "style", None) is not None and sys.stdin.isatty()
                write_ready_file(ready_file, info)
            return original_input(self, *args, **kwargs)
        Prompt.input = prompt_input

    Command().start()
    return 0


if __name__ == "__main__":
    sys.exit(main())
