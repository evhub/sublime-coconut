# Changelog

## 2.15.8

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev144 on.)

- Errors, symbols, hovers, and everything else are on the right lines in files with unusual characters that Python doesn't see as the end of a line, such as form feeds and the Unicode line separator.
- Clearer messages from MyPy about recursive variants of large unions with that version.

## 2.15.7

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev141 on.)

- With that version, Pyright gives the names that patterns bind exact types when compiling for Python versions below 3.10 too (such as `int` rather than `int | Any`), which also gets rid of false errors that functions whose `match` handles everything might not return, and it accepts a recursive generic union for a wider type argument (such as a `Tree[int]` for a `Tree[int | str]`). Type checking messages show the types as they're written in your code.
- MyPy's notes about the functions of view patterns that are only about Coconut's compiled code aren't shown.

## 2.15.6

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev137 on.)

- That version's `isinstance` and `issubclass` accept type aliases, as in `isinstance(x, Number)` after `type Number = int | float`, so type checkers' errors about that aren't shown, including for type aliases from other files. Python's own are highlighted as `py_isinstance` and `py_issubclass`.
- MyPy's errors about the variance of a protocol's type parameters, as in `class Box[T](Protocol)`, aren't shown, since Coconut infers it.
- Fewer false type checking errors: Pyright's about updating a variable in a loop, as in `if isinstance(last, A): last |>= (.n = 5)`, and MyPy's asking for annotations of statement lambdas with patterns.

## 2.15.5

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev133 on.)

- That version of Coconut suggests what undefined names might be misspellings of, as in `retrun x`, `delete x`, and `pritn(x)`, which you can use as quick fixes. Since those are only guesses, and the name might not be completely typed yet, fixing everything on save leaves them out.
- Clearer type checking messages about `iter`, which has new arguments in that version.

## 2.15.4

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev131 on.)

- Clearer type checking messages for compositions of functions that don't go together, as in `f ..> g`, which type checkers report from that version of Coconut on.
- With that version, messages about strict or pure mode say where it was turned on, rather than telling you to remove a command-line flag: in your editor's settings, or in a project's `pyproject.toml`.
- `coconut_ls docs` and the MCP server's `coconut_docs` find every feature by its name.
- Notebooks can use custom operators with a backslash in them, such as `<\>`.

## 2.15.3

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev126 on.)

- With type checking on, annotations that refer to something defined later (such as a method that returns its own class) are no longer reported as not defined on targets below 3.14.
- Files in a project's `src` folder can be imported from anywhere in the project, such as from its tests, even when the project is in a subfolder of the workspace.
- Type checkers check code as the newest Python that its target allows, as `coconut --pyright` and `coconut --mypy` do.
- `python -m coconut_ls check --pyright` is faster on several files, since it only starts Pyright once, and `missing-cases` says what has to be imported for the cases that it suggests.

## 2.15.2

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev122 on.)

- Each type checking error is shown once: Pyright's repeated errors for the same argument, and its extra "No overloads for ... match the provided arguments" next to an error that says what's wrong, are left out.
- Clearer type checking messages: errors for `fmap` say what could be wrong rather than complaining about arrays, and fewer of Coconut's internal names are shown.

## 2.15.1

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev120 on.)

- Fixes for Windows: the MCP server reads and writes UTF-8 whatever the system's encoding is, checking code that isn't in a file with type checking on works, and a compiled file that a type checker is reading is replaced once that's done with it, rather than that being an error.
- The `coconut_ls` commands show characters that the output's encoding doesn't have as escapes, rather than failing.
- Clearer type checking messages: updating a field in an update section with a value of the wrong type says so, and the names that Coconut gives the variables of the comprehensions that it compiles pipelines to are shown as they're written.

## 2.15.0

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev109 on.)

- Refactorings, in the light bulb's menu and under Refactor..., for what's selected or what the cursor is on. They work with any version of Coconut, and in notebooks:
  - rewrite nested calls as a pipeline (`sum(map(f, xs))` to `xs |> map$(f) |> sum`), and back;
  - extract the selected code to a variable or a function, and replace a variable with its value;
  - rewrite lambdas as operator sections or partials (`x => x + 1` to `(. + 1)`), and back;
  - rewrite a loop that builds a list as a comprehension, and a function that only returns something as an assignment function (`def f(x) = x + 1`).

  They never change what the code does, so when the language server can't be sure of that, they aren't offered.
- Expanding the selection follows how Coconut reads the code: in `x and y |> f == 1`, it goes from `y` to `y |> f`, and then to `y |> f == 1`.
- Pyright's and MyPy's messages show `and` and `or` as Coconut's operator functions `(and)` and `(or)`.

## 2.14.0

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev101 on.)

- Every syntax error in a file is shown, not just the first one (with a `coconut-develop` from dev101 on). The first one shows up as soon as before, and the rest follow. The `check` command and the `coconut_check` MCP tool show them all too.
- If the language server crashes while something is being sent to it, or again while it's being restarted, it's restarted, or the status bar says that it keeps crashing, rather than it sometimes staying off without anything saying so.

## 2.13.7

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev99 on.)

- Support for `not` patterns, as in `case not None as x:` (which are new in `coconut-develop`): "Add missing cases" knows what they handle, and going to, finding references to, and renaming the names in them works.

## 2.13.6

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev95 on.)

- Pyright's errors show up sooner after saving: Pyright keeps running between checks instead of starting each time, so checking a small file again takes about 1 second rather than 4. It usually takes 300 to 700 MB of memory (up to about 1 GB) for each of up to two workspace folders, and stops once it hasn't been needed for 10 minutes. This needs a Pyright from 2025 or later (`pip install -U pyright`); older ones work as before.
- On Windows, Pyright's and MyPy's messages don't have stray characters in place of indentation and other characters that aren't ASCII.

## 2.13.5

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev93 on.)

- Typing in long files is smoother: completion, signature help, semantic highlighting, inlay hints, folding, and the outline respond faster in files of around 1,700 lines, and compiling a version of the code that's already been changed again is stopped.
- Pyright's and MyPy's errors for functions that can end without returning anything say which `match` that's after, if it's certain.
- Virtual environments are left out when searching a project, whatever they're called.

## 2.13.4

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev86 on.)

- `check` fails, and says why, when Pyright or MyPy crashes or times out, instead of saying that there are no problems.
- MyPy gets run again without its cache if it crashes, which it sometimes does when two editor windows check code at the same time.
- MyPy's errors about variables that `coconut-develop` only shows type checkers, to check long pipelines faster, aren't shown.

## 2.13.3

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev83 on.)

- The type checking errors that `coconut-develop` gives for sequence patterns that a string is matched against, as in `case [c] + rest` for a `str`, say what's wrong and what to use instead.
- Completion, hovers, and go to definition know the types of the items of `takewhile$(...)` and `dropwhile$(...)`, as they do for `filter$(...)`.

## 2.13.2

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev81 on.)

- Completion, hovers, and go to definition know the types of the items of `xs |> map$(.attr)`, `map(.attr, xs)`, `fmap$(.attr)`, and `filter$(...)`, including after `list`, `tuple`, `sorted`, and `set`.
- Relative imports in a package's `__init__` file, such as `from .shapes import Circle`, are exports, so they aren't reported as unused (with `coconut-develop`; 3.4.0's own warnings about them still show).
- Overloads aren't reported as redefining each other, nor names only used in a `cast("...")` as unused, when the target is a specific version of Python 3.

## 2.13.1

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev79 on.)

- Go to definition, renaming, and highlighting find the parameters of a function that are used in the `where:` block of its match expression.
- They also find attributes that are updated by what an object is piped into, as in `point |> (.x += 1)`, and ones that are assigned several at once, as in `self.x, self.y = x, y`.
- The type checking message about a `data` pattern that never matches since it leaves out some of the fields says how to ignore the rest of them.

## 2.13.0

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev75 on.)

- Highlighting, go to definition, renaming, and other features understand the syntax that `coconut-develop` has added: operator sections for patterns, as in `xs |> filter$(. matches Some(_))`, patterns in `with` statements, as in `match with f() as Point(x, y):`, and infix checks without a pattern before them, as in `` x matches `. > 2` ``.
- Built-ins that newer versions of Coconut have, such as `py_sum`, `py_pow`, and `py_round`, are highlighted.
- Type checking messages leave out the error type of an `Expected` when it could be any exception, so they say `Expected[int]` rather than `Expected[int, BaseException]`.
- Finding what to import works on Windows for modules that are on a different drive.
- In Sublime Text, lambdas are completed with `=>` rather than the deprecated `->`.

## 2.12.3

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev67 on.)

- The first hover, completion, or signature help in a file is much faster (for example, 0.1 instead of 1 second in a file with 500 lines), since what it needs is now read ahead of time in the background. So is completion while typing in large files.
- Errors show up sooner after typing, most of all in large files and notebooks, and requests that the editor has cancelled aren't handled anymore.
- Finding references in a large workspace is faster, and completion keeps working while it's going on.
- The server gives back memory that it hasn't used for a few minutes, removes what it keeps on disk for workspaces and files that are gone, and exits right away, which could take 5 seconds.
- Find references doesn't fail anymore on a keyword argument in a call to a parameter with a function type.
- Clearer type checking messages: for methods that other languages have (such as `.map` on a list or `.len()`), for passing something lazy (such as what `map` gives) where a sequence is needed, for `()` as a type, and for what `fmap` gives for async iterables.

## 2.12.2

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev60 on.)

- When type checking says that a `data` type's own `__iter__` or `__len__` doesn't match the one it gets from `tuple`, the message says what to do about it.
- `type` isn't highlighted as the built-in in `type (int; str)` or `:type (...)`, which are type expressions.

## 2.12.1

Many fixes to the syntax highlighting, in both VS Code and Sublime Text (which also apply before the language server has started, and in Markdown):

- Fixed the rest of a file being highlighted as if it were in a string (or a pattern) after `case("a" | "b") = ...` in a `case def`, `r"["` or another regular expression with a bracket or a `(?#` that isn't closed, or a `#` in a triple-quoted raw string. The `type(...) -> ...` line of a `case def` also changed the highlighting of the line after it.
- `async def` functions have their names and parameters highlighted.
- Patterns in the parameters of a function, in `case(...)`, and in `data` fields are highlighted as patterns: strings, numbers, and `None` have their usual colors, only the names that the pattern gives values to look like parameters (so not the `Leaf` of `case(Leaf(x))`), and the guard after `if` is highlighted as code rather than as an error.
- `data`, `match`, `case`, `cases`, `where`, `then`, `operator`, `matches`, `lazy`, and `final` are only highlighted as keywords where they are keywords, and not in, for example, `data = f(data)`, `if match:`, `import operator`, `x.data`, or `f(data=1)`.
- The parameters of statement lambdas (`def (x) -> ...`) and `=>` lambdas are highlighted, and so are the names and parameters in infix, operator, and dotted function definitions, such as ``def x `op` y``, `def self + other`, `def (<+>)(x, y)`, and `def A.f(x)`.
- The fields of `data` types look like parameters rather than like classes, and so do type parameters like types rather than like functions. The base classes of a `class`, `data`, or `union` and the name in a `type` statement are highlighted too.
- The code in the braces of f-strings and t-strings no longer has the color of the text around it, and VS Code completes and matches brackets in it as it does in other code.
- `and`, `or`, `not`, `in`, and `is` have the color that they have in Python files in VS Code's themes.
- Smaller fixes: `!=` and `\N{HYPHEN-MINUS}` in f-strings, `rf"\\"`, attributes named like exceptions, `0XFF`, `1⏨3`, names that aren't in ASCII, `def` with a \ before the name, custom operators where they're declared, and `->` and other operators being split in two.
- Tests: the grammar is tested with the library that VS Code highlights with, and `langs/Coconut.tmLanguage` has to be what `sublime_coconut/specification.py` gives.

## 2.12.0

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev59 on.)

- The language server's commands (`check`, `definition`, `symbols`, `missing-cases`, and so on) and its MCP tools work on Jupyter notebooks, including the ones in directories. Before, only `format` did. Positions are in a cell, as in `notebook.ipynb:cell 3:2:5`, or `--cell 3` for the commands that take one.
- The code after `%prun` and `%debug` in a notebook gets errors, completion, and so on, as the code after `%time` and `%timeit` already did.
- Clearer explanations of some type checking errors: using what's lazy but isn't an iterator, such as a lazy list, as an `Iterator`; using `+`, `*`, and other operators on a `T[]`; and typed methods such as `__iter__` or `__lt__` in a `data` type or union that don't match the ones it gets from `tuple`, which mypy used to report many times for a union.
- The `compile` command shows a file's errors and exits with code 1 if it has any, rather than showing the compiled code without the lines that have errors.
- `missing-cases` and the other commands no longer leave out results when the computer is busy.

## 2.11.0

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev55 on.)

- Jupyter notebooks: the Coconut cells of a notebook get everything that Coconut files do, including errors and warnings, type checking, completion, hover information, go to definition, find references, rename, quick fixes, and formatting. Before, they were only highlighted. The cells are analyzed together, so what one cell defines is known in the others, and an error in one doesn't take anything away from the others. `%magics` and `!commands` aren't errors, and neither is what's normal in notebooks, such as `await` outside of a function or using a name that a later cell defines.
- Selecting the Coconut kernel in a new notebook, or in one that used another kernel, makes its cells Coconut cells. The Jupyter extension only does that for the languages that it knows about, so they used to stay Python cells.
- `Coconut: Show Compiled Python` works in notebooks.
- `Ctrl+Enter` and `Shift+Enter` in a notebook's Coconut cells run them with the notebook's kernel, as in other notebooks, rather than in the Coconut interpreter in the terminal.
- The `format` command and the `coconut_format` MCP tool also format the Coconut code in notebooks (with a version of Coconut that can). The other commands say that they don't work on notebooks, rather than reading the notebook as if it were Coconut code.
- `ModuleNotFoundError`, `RecursionError`, `ExceptionGroup`, `EncodingWarning`, `aiter`, `anext`, `__spec__`, and a few other built-ins that Python has added over the years are highlighted.

## 2.10.1

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev54 on.)

- Fixed completion after the name of one of the project's own modules, as in `helpers.`, sometimes not suggesting anything until the language server restarted, the first time that a project was opened. What's in such modules now comes from their source, so it's also suggested before they've been compiled (and without jedi).
- Completion after a dot suggests a data type's own fields and methods before the ones that it only has since it's a tuple, such as `count` and `index`.
- Going to the implementations of a class also finds the ones that inherit from another name for it that's defined in another file, as in `Alias = shapes.Shape`.
- What the language server compiles the files that a file imports to is kept in the same folder every time on systems where new folders can be written to by the user's group, rather than in a new temporary one.

## 2.10.0

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev52 on.)

- Fixed 2.9.0 losing what only Coconut 3.4.0's own language server did, which it no longer runs by default: the `[tool.coconut]` settings of the project's `pyproject.toml` (`target`, `strict`, and `pure`), quick fixes that make the changes that Coconut's errors and warnings suggest (also all at once and on save, as `source.fixAll`), removing unnecessary `from __future__` imports, fading out what's unnecessary, and errors being marked exactly where they are. They now work with every version of Coconut that has them, and `check --json` and the new `--pure` in the CLI and `pure` in the MCP server have them too.
- `coconut.target` is now empty by default, which means the `target` that the project's `pyproject.toml` has under `[tool.coconut]`, or else `sys` as before.
- Without the Python extension, the first interpreter that has Coconut is used, of the activated virtual environment, the `.venv` or `venv` around the file, `python3` or `python`, and the one that the `coconut` command runs with (so installing Coconut with `uv tool` or `pipx` is enough). Before, only `python3` was ever tried.
- New command: `Coconut: Select Interpreter`, which also works without the Python extension. "Select Interpreter" in notifications didn't do anything without it.
- If Coconut isn't installed for the interpreter that's selected but is for another one that's likely to be meant, the notification about it says so and offers to use that one. There's also only one notification about a missing Coconut rather than two, and not another one each time the language server restarts.
- Installing Coconut from VS Code now works in virtual environments without pip, such as those that uv makes, and offers to make a virtual environment for the project if the selected Python belongs to the operating system and so can't have packages installed for it.
- Coconut files are highlighted in workspaces that aren't trusted, where the extension used to be off completely. The language server and the commands that run code still need the workspace to be trusted, which the status bar says.
- Formatting a file with a syntax error (such as on save) says so in the status bar rather than with a notification each time.
- If the language server can't be started or keeps crashing, the status bar shows it, and there's one notification about it, with a button to choose another interpreter or to restart it. Changing a setting that restarts the language server no longer gives an error notification.
- The outline (and so breadcrumbs, sticky scroll, and going to a symbol) no longer lists what's only imported, and includes all of the lines of each function, class, and type rather than only its first one if the file has errors.
- Going to the type definition of an attribute works even if it isn't known what it's an attribute of, as in `map$(.price)`, like going to its definition does. Going to something in Coconut itself, such as `coconut.api`, opens the installed file rather than a link to it in `~/.coconut_stubs`.
- Removing an unused import works if it's one of several in the same statement, as in `import os, sys`, or in parentheses.
- Going to the implementations of a class takes a fraction of the time in big projects, since only the files that could have them are read closely.
- Clearing a setting, such as `coconut.target`, takes effect right away rather than after a restart.
- Files that say their encoding, with a line like `# coding: latin-1`, are read (and formatted) with it, also if they're not open.
- Names that are redefined on purpose with a backslash, as in `\map = ...`, no longer give warnings about the built-in that they replace, and names in a `where:` after the result of a case are understood (both need a Coconut newer than 3.4.0).
- The status bar item's tooltip says whether the language server is the extension's or Coconut's own, and the tab with the compiled Python is called `file (compiled).py`, so that it's not mistaken for a file that's there.
- On slow computers, semantic highlighting and inlay hints that there wasn't enough time to find everything for are completed soon after, rather than only after the next edit.

## 2.9.0

(Coconut's own `coconut --lsp` does the same from `coconut-develop` 3.4.0.post0.dev50 on.)

- With `coconut.languageServer.server` at its default of `"auto"`, the extension now runs the newer of Coconut's own language server and the bundled one, rather than Coconut's own whenever the installed Coconut has it. Before, everything that's new in 2.8.5 to 2.8.8 (such as the much better go to definition) was only used with a new enough `coconut-develop`, and not with Coconut 3.4.0.
- New: adding the cases that a `match` block or `case def` is missing (such as the variants of a `union` or the members of an enum that it doesn't handle). It's a refactoring wherever something is definitely missing, even without type checking, and a quick fix for type checkers' errors about it. The new cases raise a `NotImplementedError` until they're filled in. The CLI and MCP server have it too, as `missing-cases` and `coconut_missing_cases`.
- New: quick fixes that import undefined names from the standard library or from other files in the workspace.
- New: semantic highlighting, which colors names by what they are (parameters, fields, unions, type parameters, built-ins, ...), and words like `data`, `match`, and `type` as keywords only where they are.
- New: inlay hints with the types of names that patterns match and of what functions that say what they return give, going by the types that the source says.
- New: folding for blocks, cases, brackets, docstrings, comments, and imports, and expanding the selection to what's around it.
- Fixed the syntax highlighting of `match def`, `case def`, and `yield def` at the start of a line, whose names weren't highlighted as functions.
- Highlighting, folding, and inlay hints stay as they were on the lines that haven't changed while something else in the file is halfway written.
- Go to definition works on dotted names in patterns, such as `Color.RED` in `case Color.RED:`, and on what's an attribute of the names in a bracketed pattern, such as `point` in `case (point, 1):`.

## 2.8.8

(Coconut's own `coconut --lsp`, which the extension uses if the installed Coconut has it, does the same from `coconut-develop` 3.4.0.post0.dev46 on.)

- Hovering over a function, class, data type, union, field, or type alias shows its definition as it's written in the Coconut source, rather than what it's compiled to. Names that patterns bind have hovers too, with the types that a `case def`'s type signatures give them.
- Signature help shows signatures as they're written in the Coconut source, including each case of a function with several, the variants of unions, and calls that take up several lines.
- Completion after a `.` works in many more places, such as in functions and cases that are on one line, f-strings, comprehensions, and implicit partials like `(.name)`. If it isn't known what something is an attribute of, the attributes of the classes in the file (and in the files that it imports from) are suggested.
- Hovering over and completing the attributes of functions, such as `handler.__name__` and `handler.__code__`, works everywhere, including on parameters that are used as functions, in f-strings, and in implicit partials like `(.__name__)`.
- Renaming an attribute no longer misses the class patterns that match it, as in `case Error(code=404)`, and renaming a parameter with the same name no longer changes them.
- `# type: ignore` comments that aren't needed are now also reported on functions with annotations and on `data` types.

## 2.8.7

(Coconut's own `coconut --lsp`, which the extension uses if the installed Coconut has it, does the same from `coconut-develop` 3.4.0.post0.dev44 on.)

- MyPy's and Pyright's errors in statements with multi-line strings in them are now shown, which they weren't at all before.

## 2.8.6

(Coconut's own `coconut --lsp`, which the extension uses if the installed Coconut has it, does the same from `coconut-develop` 3.4.0.post0.dev43 on.)

- Go to definition on an import in a package, such as `import typing_extensions`, no longer opens the package's own `__init__` file if the module is installed as a single file, isn't installed, or, when the language server runs on Python 3.8 or 3.9, is in the standard library.
- Fixed the bundled server not starting when the Python it runs on is PyPy (broken in 2.8.5).

## 2.8.5

(Coconut's own `coconut --lsp`, which the extension uses if the installed Coconut has it, does all of these but the first from `coconut-develop` 3.4.0.post0.dev42 on.)

- Go to definition and the commands like it wait for the language server while it's starting or restarting (such as right after opening the first Coconut file), where they used to say that there's no definition.
- Go to definition finds nearly everything, and usually right away: it reads the Coconut source itself rather than looking for names in the compiled Python, so it works before a file has been compiled, while a file has errors in it, in projects that have never been compiled, and in files with any number of imports. It now finds type parameters, the names in `where` blocks, comprehensions, patterns, and the `type(...)` lines of `case def`s, keyword arguments, custom operators, and far more attributes. It goes to each case of a function with several (`addpattern def`), and to the name itself rather than to the same text elsewhere on the line.
- If it isn't known what something is an attribute of, go to definition shows everything in the workspace with an attribute of that name, as long as there are only a few.
- Go to definition on a Coconut built-in goes to the declaration in Coconut's type stub.
- Find all references looks through all of the Coconut and Python files in the workspace rather than only the current file, and so does rename. If there's no way to tell whether something is a use of what's being renamed, renaming gives an error that says where that is rather than changing only some of the uses. Things that are defined outside of the workspace, such as in installed packages, can't be renamed.
- New: go to implementations, for the classes that inherit from a class (such as the variants of a `union`) and the methods that override a method. The CLI has it too, as `implementations`.
- Go to type definition works for far more things, and goes to Coconut source.

## 2.8.4

- Go to definition opens the Coconut source of code that's compiled into another directory (as with `coconut src dest`), where it used to open the compiled Python for anything imported from another file of the project. Going to a module opens its Coconut source too. (Coconut's own `coconut --lsp`, which the extension uses if the installed Coconut has it, does the same from `coconut-develop` 3.4.0.post0.dev39 on.)
- Highlight the `type` of Coconut's new type expressions (`cast(type int?, x)`, `:type (+)`, `class A(Box[type () -> int])`) and of `type` statements as a keyword. It's still highlighted as before where it's an ordinary name, as in `type(x)`.
- Type checking: suggestions of how to write a tuple's type use Coconut's syntax, `(T1; ...; Tn)`, and mypy's notes about unchecked annotations are only shown for annotations in your code (as in Coconut's `coconut --lsp`).
- Type checking: with versions of Coconut after 3.4.0, data patterns that can never match are reported, an error in a case of a `case def` is only shown once when several of its `type(...)` signatures have it, messages use the names in your code for the variables of `where` blocks and type parameters, and positional arguments in a pattern for a class that has no `__match_args__` are explained (as in Coconut's `coconut --lsp`).
- Type checking with mypy: notes about the `type: ignore` comments that Coconut puts on the methods it compiles are no longer shown (as in Coconut's `coconut --lsp`).
- Language server: a quick fix removes unused imports of custom operators (as in Coconut's `coconut --lsp`).
- Language server: with `coconut.strict` on, everything `--strict` gives an error for is reported at once with versions of Coconut after 3.4.0, and nothing is reported twice with any version (as in Coconut's `coconut --lsp`).
- The `docs` command and the `coconut_docs` MCP tool show all of the documentation for what you look up, rather than cutting it off. A search that finds several things shows the start of each, starting with what mentions the words the most.

## 2.8.3

- Highlight Coconut's new `sentinel` built-in, a backport of Python 3.15's (PEP 661).
- Language server: hover docs for `sentinel`.

## 2.8.2

- Highlight the `final` in `def final f(...)`, `class final C`, `data final D(...)`, and `union final U` (which keep the name from being reassigned) as a keyword, as `final` is elsewhere, and the name after it as the name being defined, rather than `final` as the name and the real name as unhighlighted. Their blocks fold like those of any other `def`, `class`, or `union`.
- Language server: the outline, workspace symbols, and go to definition find names defined with `def final`, `class final`, `data final`, and `union final` (as in Coconut's `coconut --lsp`).
- Type checking with mypy: errors about a `match` or `case def` that doesn't handle every case of a value that could also be anything say what's unhandled, as in `(unhandled: Square | Any)`, as Pyright's errors already did (as in Coconut's `coconut --lsp`).
- Language server: hovering over a line with a long string full of backslashes after a `case` no longer takes exponentially long (as in Coconut's `coconut --lsp`).
- Language server: the hover docs are updated from the documentation of Coconut v3.4.0, including `match data` variants in unions, `__union_variants__`, `final`, `async`, `yield`, and `recursive` `case def`s, and tail recursion elimination in pattern-matching methods.

## 2.8.1

- VS Code and the language server tell apart Coconut not being installed for the interpreter from Coconut being installed but failing to load (e.g. because its cPyparsing is too old, a dependency is missing, or it doesn't support that version of Python), which they used to report as not installed. In that case they now say that Coconut is installed for the interpreter (and how: as `coconut-develop` or `coconut`, as an editable install from a source directory, or from where it's imported if it wasn't installed with pip) but failed to load, with the error importing it raised. The `coconut/status` notification has new `coconut_installed`, `coconut_location`, `coconut_distribution` (`"coconut-develop"`, `"coconut"`, or `null`), and `coconut_editable` fields, and with servers that don't send them (such as the `coconut --lsp` of earlier versions of Coconut), the extension asks the interpreter itself. The same goes for the server's warning when it can't compile, the CLI's `info` and `compile` commands, running cells in the Coconut interpreter, and formatting (which said that the installed Coconut has no formatter).
- Installing or upgrading Coconut (Coconut: Install/Upgrade Coconut in the Selected Interpreter, and the button on the warning) no longer installs `coconut` over `coconut-develop`, which replaced the development version with the latest release: it runs `pip install --upgrade coconut-develop` where that's what's installed, reinstalls an editable install from its source directory (`pip install -e <dir>`) rather than replacing it with a copy from PyPI, and doesn't install anything if the Coconut that's imported wasn't installed with pip (e.g. a source checkout on `PYTHONPATH`), since that wouldn't change it. It finds out what's installed by asking the interpreter just before installing, the task and its messages name the interpreter it installs into, and the button says what it does (Install Coconut, Upgrade coconut-develop, Reinstall coconut-develop). The language server's messages recommend the same commands, and `--server coconut` recommends `coconut-develop[lsp]` rather than `coconut[lsp]` where `coconut-develop` is installed (as in Coconut's `coconut --lsp`).
- When the launcher falls back to the bundled language server, it says why: Coconut isn't installed, importing Coconut's own language server failed (with the error), or the installed Coconut has no `coconut --lsp` (or only the older one). The status bar no longer says Coconut isn't installed when a custom `coconut.languageServer.command` runs a server that doesn't report the Coconut version.

## 2.8.0

- Language server: hovering over the `case` of a match expression's case, now written `case <pattern> = <result>`, shows the docs for match expressions rather than for `case` blocks (as in Coconut's `coconut --lsp`), and the hover docs are updated from Coconut's documentation.
- Highlight Coconut's new `derive_data_methods` built-in, a class decorator for `data` types that derives the comparison and sequence methods their body leaves out from the ones it defines.
- Language server: completions, hover, go to definition, and Pyright and mypy type checking use the packages in your project's Python environment even if it isn't the one the server runs in (as when Coconut is installed as a tool with `uv tool install coconut` or `pipx`, for other editors): the one that the new `python` setting names (an interpreter or environment directory, relative to the workspace folder), or else the activated virtual environment, or else the nearest `.venv` or `venv` in the file's directory or one of its parents. The server finds the packages there (including editable installs) from the directories they're in, without running anything there, except that mypy runs the environment's interpreter to find them (as in Coconut's `coconut --lsp`; [evhub/coconut#921](https://github.com/evhub/coconut/issues/921)).
- Type checking with mypy: with versions of Coconut where `--no-infer-variance` is called `--use-mypy-types` (and `coconut.api.setup` takes `use_mypy_types=True` in place of `infer_variance=False`), the bundled language server uses the new option, so Coconut doesn't warn that the old one is deprecated. The server's `no_infer_variance` setting is now called `use_mypy_types`, and the old name still works.
- Highlight Coconut's new `recursive` keyword, which goes before `def` like `copyclosure` (`recursive def f(...)` makes Coconut check, when it compiles `f`, that every recursive call in it is a tail call it turns into a loop), and complete and show docs for `recursive def` in the bundled language server.
- Tests: the VS Code tests check hovers and document symbols in full with Coconut's own `coconut --lsp` too, now that it has every feature of the bundled server, and the grammar test no longer counts a keyword as highlighted just because the rule for any name matches it.
- Type checking: Pyright and mypy errors that mention a custom operator's function show it as the operator, e.g. `(<+>)` rather than `_coconut_op_U3c_U2b_U3e` (as in Coconut's `coconut --lsp`).
- Type checking: with Pyright's `reportUnnecessaryTypeIgnoreComment` (or mypy's `--warn-unused-ignores`) turned on, reports about `# type: ignore` and `# pyright: ignore` comments that Coconut writes into the compiled code are no longer shown, and a comment on a line of Coconut code that compiles to several lines is only reported if none of its copies are needed (as in Coconut's `coconut --lsp`).
- Type checking: errors about accessing an attribute of a `union` (or `case data`) type (which type checkers see as the Union of its variants) suggest accessing it through one of its variants instead (as in Coconut's `coconut --lsp`).
- Highlight Coconut's new `union` statement, which replaces the now deprecated `case data`: `union Shape:`, followed by its `data`, `class`, and `union` variants and an optional `with:` block that holds what they share. Since `union` is only a keyword at the start of a union statement, it's only highlighted there, and stays a name everywhere else (e.g. `union = a | b` and `xs.union(ys)`). Editors indent after a `union` line, as after `class`. Also, the `from` in `data Name(...) from Base:` (and `union Name[T] from Base:`) is highlighted as a keyword rather than as an invalid name, and a `class` line with nothing after its name (as a union's class variants are) no longer runs on into the highlighting of the next line.
- Language server: the outline (document symbols) shows a union with its variants (including those of the unions in it) and the methods of its `with:` block in it, as it does a `case data` (with versions of Coconut from before `union`, too); go to definition and workspace symbols find unions in files that aren't open; `union` is completed and has hover docs (as does the `with:` of a union), and the hover docs are updated from Coconut's documentation. Type checking: a `match` or `case def` that doesn't handle every variant of a union gets `not every union variant is handled (unhandled: ...)` (as in Coconut's `coconut --lsp`), and the messages that versions of Coconut from before `union` give for `case data` are still rewritten as before.

## 2.7.1

- Linting: imports like `from .models import User as User` (and `import x as x`), which mark the name as re-exported (PEP 484), no longer get an unused import hint, as in Coconut's `coconut --lsp`. Neither do imports of names listed in `__all__` with released versions of Coconut, whose own unused import warnings included them.
- Type checking: Pyright and mypy errors about partials of `map`, `filter`, `starmap`, and `scan`, and partials with lambdas in them, show them as `partial` (as in Coconut's `coconut --lsp`, whose `typecheck_messages.py` the bundled server's is a copy of).

## 2.7.0

- Highlight Coconut's new `matches` operator (`x matches <pattern>`, a `True`/`False` pattern test with the precedence of `in`), and complete it as a keyword in the bundled language server.
- Highlight Coconut's new `frozendict` built-in and its collection literal letters: `fd{...}`/`df{...}` (frozendicts), `d{...}` (dicts), and `fs{...}`/`sf{...}` (frozensets), in any case.
- Type checking: Pyright and mypy errors that mention the code Coconut compiles to are now shown in terms of the Coconut code, rather than left out: e.g. the type of `(.+1)` is shown as `(. + int)`, `add$(?, 1)` as `partial[int]`, and `(a=1, b="x")` as `(a: int, b: str)`, and a `match` or `case def` that doesn't handle every `case data` variant gets `not every case data variant is handled (unhandled: ...)`. (As in Coconut's `coconut --lsp`, which the bundled server's new `typecheck_messages.py` is copied from.)
- Formatting: with versions of Coconut that have a formatter (`coconut --format`), the bundled language server formats documents (Format Document, and format on save if it's turned on), as `coconut --lsp` does. The formatter changes layout (indentation, spacing around operators, commas, and comments, blank lines, and trailing whitespace), puts each step of a pipeline with two or more pipes on its own line, splits lines that are 120 characters or longer (or the `line-length` in the `[tool.coconut]` table of the project's `pyproject.toml`) as Black does, and replaces deprecated syntax that has a direct replacement, and it checks that the formatted code compiles to the same thing. The CLI has a new `format` command (`--check` lists the files that would change), and the MCP server a new `coconut_format` tool.
- Formatting a selection: with versions of Coconut whose formatter supports it, the bundled language server formats just the statements in a selection (VS Code's Format Selection, and format on save with `"editor.formatOnSaveMode": "modifications"`), keeping their indentation and leaving the rest of the file exactly as it is. Formatting now also only replaces the lines that change, rather than the whole document, so the cursor and folded regions stay where they were.

## 2.6.1

- Type checking: Pyright and mypy no longer report names from Coconut's header, like the `TYPE_CHECKING` that `case def`, pattern-matching functions, and `match` use, as undefined when Coconut's type stubs haven't been installed yet (which `coconut --pyright` and `coconut --mypy` do) or when the workspace has a compiled `__coconut__.py`. The language server now installs the stubs itself if needed and puts them ahead of the workspace on mypy's path.

## 2.6.0

- Security ([GHSA-85q3-whq8-63qq](https://github.com/evhub/coconut/security/advisories/GHSA-85q3-whq8-63qq)): opening a Coconut file no longer runs code from the workspace. The language server started its compile worker with `python -m` in its working directory (in VS Code, the workspace), and Pyright and mypy with `python -m` in its mirror of the workspace, so a `coconut` package in the workspace, or a `pyright.py` or `mypy.py` next to an open file, was imported instead of the real one. It now starts them without the workspace on `sys.path`, and in `auto` mode only uses Coconut's own `coconut --lsp` if it does the same (Coconut 3.3.1 and later).
- Type checking with [Pyright](https://github.com/microsoft/pyright), Coconut's recommended type checker: the new `coconut.languageServer.pyright` setting (`pyright` in Sublime Text) type checks on open and save, by default whenever Pyright is installed (`"auto"`), with errors mapped back to the Coconut source. mypy is still available with `coconut.languageServer.mypy`.
- The `coconut_check` MCP tool type checks with Pyright by default when it's installed (`pyright: false` skips it), and the CLI's `check` takes `--pyright`.
- Hover, completion, and the other language features work with the compiled code of newer Coconut versions, whose header has a `# pyright: ignore` comment.
- VS Code: run code in the Coconut interpreter ([evhub/coconut#668](https://github.com/evhub/coconut/issues/668)). As with Python files in the Jupyter extension, `# %%` lines split a file into cells, with Run Cell and Run Above/Below links on each. `Ctrl+Enter` (`Cmd+Enter` on macOS) runs the cell at the cursor, and `Shift+Enter` runs it and moves to the next cell. Without cells, `Shift+Enter` runs the selection, or the top-level statement at the cursor and moves to the next one. Code runs in a Coconut interpreter in the terminal, which keeps its state between runs; Open Coconut Interpreter now opens that same interpreter.
- The bundled language server leaves `infer_variance` out of compiled `TypeVar`s when type checking with mypy (which doesn't support it), with Coconut versions that infer variance, as `coconut --lsp` does, and shows Coconut's documentation when hovering over names imported from `coconut.builtins`.
- Updated hover documentation from Coconut 3.3.1.

## 2.4.0

- Highlight Coconut 3.3.0's new syntax and built-ins: `iterate` and `unfold`, `case data` (and `match data`) definitions, d-strings (`d"""..."""`, combined with `r`, `b`, `f`, or `t` in any order), and t-strings (`t"..."`, highlighted like f-strings), plus `λ` as `lambda`.
- Hover: the `$` in iterator slicing (`it$[0]`) shows iterator slicing's documentation rather than partial application's, and hovering an operator right after a name (like the `$` in `it$[0]`) shows the operator rather than the name.
- Hover documentation for `match` expressions and `case data`, and updated documentation from Coconut 3.3.0.
- Tests check that the grammar highlights all of the installed Coconut's built-ins, keywords, and string prefixes, so CI against `coconut-develop` catches new ones.

## 2.3.2

- VS Code: fixed hovers (and the outline, and other language features) appearing twice. When the Python extension reported its interpreter while VS Code was starting, the language server was restarted mid-start, leaving two servers running.
- Outline: pattern-matching functions defined across several `addpattern def`s cover all of their definitions again with newer Coconut versions (which compile later `addpattern def`s inside an `if True:` block).

## 2.3.1

- The language server prefers Coconut's own `coconut --lsp` only when it's the full-featured server merged into Coconut (`coconut-develop` 3.2.0.post0.dev20 and later). Older `coconut --lsp` versions do less than the bundled server, so the bundled server runs instead (setting `coconut.languageServer.server` to `"coconut"` still forces Coconut's).
- The Claude Code plugin now lives in the Coconut repository: `/plugin marketplace add evhub/coconut`.

## 2.3.0

- **New: language server support.** The editor packages run Coconut's own language server (`coconut --lsp`, from `coconut[lsp]`) when the installed Coconut has one, and otherwise a language server bundled with both the VS Code extension and the Sublime Text package, providing:
  - compiler errors and warnings as you type, plus pyflakes linting of the compiled code, mapped back to the Coconut source;
  - optional mypy type checking (`coconut.languageServer.mypy`), mapped back to the Coconut source;
  - hover with types, signatures, and docstrings, and Coconut's own documentation for built-ins, keywords, and operators;
  - completions (even while the file doesn't compile) and signature help;
  - go to definition (including across `.coco` files), type definition, references, document highlights, and rename;
  - document outline and workspace symbols;
  - quick fixes: remove unused imports, suppress warnings with `# NOQA`.
- VS Code: new commands to show the compiled Python side by side (live-updating), run or compile the current file, open the Coconut interpreter, and install Coconut; a status bar item showing the Coconut version in use; new settings `coconut.target`, `coconut.strict`, and `coconut.languageServer.*`. The language server uses the interpreter selected in the Python extension.
- Sublime Text: the language server starts automatically when the [LSP package](https://packagecontrol.io/packages/LSP) is installed; new "Run file" and "Check file/project for errors" build variants.
- AI agents: an MCP server and a command-line interface (`check`, `compile`, `hover`, `definition`, `references`, `symbols`, `docs`).
- Highlight `final`, lazy imports, `prepattern`, `datamaker`, `reveal_type`, `reveal_locals`, `TYPE_CHECKING`, `py_oct`, `py_repr`, and `py_dict`.
- Snippets use modern syntax (`match`/`case`, `=>` statement lambdas); new `matchcase`, `casedef`, `data`, and `where` snippets.
- VS Code: requires VS Code 1.82 or newer.

## 2.2.4

- Added `case def`, `CoconutWarning`, `py_min`, and `py_max` highlighting.
