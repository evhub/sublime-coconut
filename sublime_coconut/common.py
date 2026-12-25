## INFO ########################################################################
##                                                                            ##
##                         Coconut Syntax Highlighter                         ##
##                   =====================================                    ##
##                                                                            ##
##                       Version: 2.0.00.015 (20141006)                       ##
##                            File: sublime_coconut/common.coco               ##
##                                                                            ##
##            For more information about the project, please visit            ##
##                   <https://github.com/petervaro/python>                    ##
##                    Copyright (C) 2013 - 2014 Peter Varo                    ##
##                   <https://github.com/evhub/sublime-coconut>               ##
##                    Copyright (C) 2016 Evan Hubinger                        ##
##                                                                            ##
##  This program is free software: you can redistribute it and/or modify it   ##
##   under the terms of the GNU General Public License as published by the    ##
##       Free Software Foundation, either version 3 of the License, or        ##
##                    (at your option) any later version.                     ##
##                                                                            ##
##    This program is distributed in the hope that it will be useful, but     ##
##         WITHOUT ANY WARRANTY; without even the implied warranty of         ##
##            MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.            ##
##            See the GNU General Public License for more details.            ##
##                                                                            ##
##     You should have received a copy of the GNU General Public License      ##
##     along with this program, most likely a file in the root directory,     ##
##        called 'LICENSE'. If not, see <http://www.gnu.org/licenses>.        ##
##                                                                            ##
######################################################################## INFO ##

#-- CHEATSHEET ----------------------------------------------------------------#
# HOWTO: http://sublimetext.info/docs/en/reference/syntaxdefs.html
# REGEX: http://manual.macromates.com/en/regular_expressions

from itertools import combinations, permutations


def string_prefixes(required, optional=()):
    """Regex matching a string prefix made of all the required letters and any
    of the optional ones, in any order and any case (e.g. Coconut's d-strings
    combine d with r, b, f, or t in any order)."""
    alts = set()
    for num_optional in range(len(optional) + 1):
        for opts in combinations(optional, num_optional):
            for perm in permutations(tuple(required) + opts):
                alts.add("".join(perm))
    return "(?i:" + "|".join(sorted(alts, key=lambda alt: (-len(alt), alt))) + ")"

def regular_expressions(string_end):
    """Patterns for what's in a regular expression. Since the end of a string isn't looked for in the rules inside of it that have
    ends of their own, they have to end at the end of the string too (string_end), or else the [ of e.g. r"[" would
    make the rest of the file part of the string."""
    return [
        {
            # (?=  positive look-ahead)
            # (?!  negative look-ahead)
            # (?<= positive look-behind)
            # (?<! negative look-behind)
            # (?:  non-capturing)
            # (?P<id> group)
            # (?(id/name)yes-pattern|no-pattern)
            'name' : 'constant.character.escape.{SCOPE}',
            'match': r'(?<=\()\?(=|!|<=|<!|:|P<[a-zA-Z_]\w*?>|'
                     r'\(([1-9]\d?|[a-zA-Z_]\w*)\))'
            # NOTE: the problem of making this to be a begin/end block
            #       is that the patterns needs to include the multiline-
            #       comments only if the expression is in multline
            #       quotes otherwise it should be exclude it...
        },
        {
            # (?P=this_is_a_group)
            'name' : 'keyword.other.group_reference_name.regex.{SCOPE}',
            'match': r'\((\?P=)([a-zA-Z_]\w*)\)',
            'captures':
            {
                1: {'name': 'constant.character.escape.{SCOPE}'}
            }
        },
        {
            # \g<this_is_a_group>
            'name' : 'keyword.other.group_reference_name.regex.{SCOPE}',
            'match': r'(\\g)<([a-zA-Z_]\w*|[1-9]\d*)>',
            'captures':
            {
                1: {'name': 'constant.character.escape.{SCOPE}'}
            }
        },
        {
            'name' : 'keyword.control.anchor.regex.{SCOPE}',
            'match': r'\\[bBAZzG]|\^|\$'
        },
        {
            # \number
            'name' : 'keyword.other.group_reference_order.regex.{SCOPE}',
            'match': r'\\[1-9]\d*'
        },
        {
            # {2}, {2,}, {,2}, {2,3}, {2,3}?
            'name' : 'keyword.operator.quantifier.regex.{SCOPE}',
            'match': r'[?+*][?+]?|\{(\d+,\d+|\d+,|,\d+|\d+)\}\??'
        },
        {
            'name' : 'keyword.operator.or.regex.{SCOPE}',
            'match': r'\|'
        },
        {
            # (?# comment)
            'name' : 'comment.block.regex.{SCOPE}',
            'begin': r'\(\?#',
            'end'  : r'\)|' + string_end
        },
        {
            # flags: a: ASCII-only matching)
            #        i: ignore case
            #        L: locale dependent
            #        m: multi-line
            #        s: dot matches all
            #        u: unicode
            #        x: extended form (verbose)
            'name' : 'keyword.other.option_toggle.regex.{SCOPE}',
            'match': r'\(\?[aiLmsux]+\)'
        },
        {
            'include': '#regular_expressions_escaped_characters'
        },
        {
            'include': '#regular_expressions_character_classes'
        },
        {
            # [set of characters]
            'name' : 'constant.other.character_class.set.regex.{SCOPE}',
            'begin': r'\[(\^)?(\](?=.*\]))?',
            'beginCaptures':
            {
                1: {'name': 'keyword.operator.negation.regex.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#escaped_characters_raw'},
                {
                    'name' : 'constant.character.escaped.special.regex.except.{SCOPE}',
                    'match': r'\[|\\\\|\\\]'
                },
                {'include': '#regular_expressions_character_classes'},
                {'include': '#regular_expressions_escaped_characters'}
            ],
            'end': r'\]|' + string_end
        },
        {
            'name' : 'keyword.operator.group.regex.{SCOPE}',
            'match': r'[()]'
        }
    ]


# |> |*> |?**> etc., <| <*| <**?| etc., .. ..> <.. ..*> <*?.. etc. (but not ...), and their unicode versions
pipes_and_compositions = (
    r'\|\??\*?\*?>|<\*?\*?\??\|'
    r'|(?:<\*?\*?\??)?\.\.(?!\.)(?<!\.\.\.)(?:\??\*?\*?>)?'
    r'|\??\*?\*?↦|↤\*?\*?\??|<?\*?\*?\??∘\??\*?\*?>?'
)

# Syntax Definition
syntax = {
    'name': '{NAME}',
    'comment': ('\n\t\tCopyright (C) 2013 - 2014 Peter Varo'
                '\n\t\t<http://github.com/petervaro/python>'
                '\n\t\tCopyright (C) 2016 Evan Hubinger'
                '\n\t\t<http://github.com/evhub/sublime-coconut>'
                '\n'
                '\n\t\tThis program is free software: you can redistribute it'
                '\n\t\tand/or modify it under the terms of the GNU General'
                '\n\t\tPublic License as published by the Free Software'
                '\n\t\tFoundation, either version 3 of the License, or (at your'
                '\n\t\toption) any later version.'
                '\n'
                '\n\t\tThis program is distributed in the hope that it will be'
                '\n\t\tuseful, but WITHOUT ANY WARRANTY; without even the'
                '\n\t\timplied warranty of MERCHANTABILITY or FITNESS FOR A'
                '\n\t\tPARTICULAR PURPOSE. See the GNU General Public License'
                '\n\t\tfor more details.'
                '\n'
                '\n\t\tYou should have received a copy of the GNU General Public'
                '\n\t\tLicense along with this program, most likely a file in'
                '\n\t\tthe root directory, called "LICENSE". If not, see'
                '\n\t\t<http://www.gnu.org/licenses>.'
                '\n\t'),
    'scopeName': 'source.{SCOPE}',
    # Patterns
    'patterns':
    {
#-- COMMENT -------------------------------------------------------------------#
        0x0000:
        {
            'include': '#comment'
        },


#-- NUMBERS -------------------------------------------------------------------#
        0x0010:
        {
            'include': '#numbers'
        },


#-- KEYWORDS ------------------------------------------------------------------#
        # 0x0080: storage.modifier.declaration

        0x0081:
        {
            'name' : 'storage.modifier.coroutine.{SCOPE}',
            'match': r'\b(async|await)\b'
        },

        # 0x0090: keyword.control.import_and_import_from

        # 0x00A0: keyword.control.flow_block_delimiters

        0x00B0:
        {
            'name' : 'keyword.operator.bool.logical.{SCOPE}',
            'match': r'\b(and|in|is|not|or)\b'
        },

        # 0x00C0: keyword.other


#-- OPERATORS -----------------------------------------------------------------#
        0x00D0:
        {
            'include': '#operators'
        },


#-- LAMBDA --------------------------------------------------------------------#
        0x0130:
        {
            'name' : 'meta.function.anonymous.{SCOPE}',
            'begin': r'\b(lambda|λ)\b',
            'beginCaptures':
            {
                1: {'name': 'storage.type.function.anonymous.{SCOPE}'}
            },
            'patterns':
            [
                {
                    'begin': r'\s+',
                    'patterns':
                    [
                        # Keyword arguments
                        {
                            'begin': r'\b([^\W\d]\w*)\s*(=)',
                            'beginCaptures':
                            {
                                1: {'name': 'variable.parameter.function.{SCOPE}'},
                                2: {'name': 'keyword.operator.assignment.{SCOPE}'}
                            },
                            'patterns':
                            [
                                {'include': '$self'}
                            ],
                            'end': r'(?=,|:)'
                        },
                        # Positional arguments
                        {
                            'name' : 'variable.parameter.function.{SCOPE}',
                            'match': r'[^\W\d]\w*'
                        },
                        {'include': '#operators'}
                    ],
                    'end': r'(?=:)'
                }
            ],
            'end': r':'
        },


#-- DECORATOR -----------------------------------------------------------------#
        # Decorator with arguments
        # 0x0140:
        # {
        #     'name' : 'meta.function.decorator.with_arguments.{SCOPE}',
        #     'begin': r'^\s*@',
        #     'beginCaptures':
        #     {
        #         1: {'name': 'support.function.decorator.{SCOPE}'}
        #     },
        #     'patterns':
        #     [
        #         {'include': '$self'}
        #     ],
        #     'end': r'(?=\s|$\n?|#)'
        # },

#-- CONSTANTS -----------------------------------------------------------------#
        # 0x0160: constant.language.word_like

#-- STORAGES ------------------------------------------------------------------#
        # 0x0180: storage.type.function

        0x0190:
        {
            'name' : 'storage.type.class.{SCOPE}',
            'match': r'\b(class)\b'
        },


#-- BUILTINS ------------------------------------------------------------------#
        0x01A0:
        {
            'include': '#builtin_types'
        },

        0x01B0:
        {
            'include': '#builtin_functions'
        },

        0x01C0:
        {
            'include': '#builtin_exceptions'
        },


#-- MAGIC STUFFS --------------------------------------------------------------#
        0x01D0:
        {
            'include': '#magic_function_names'
        },

        0x01F0:
        {
            'include': '#magic_variable_names'
        },


#-- ETC -----------------------------------------------------------------------#
        # 0x0200:
        # {
        #     'include': '#line_continuation'
        # },

        0x0210:
        {
            'include': '#language_variables'
        },


#-- STRUCTURES ----------------------------------------------------------------#
        # LIST
        0x0220:
        {
            'name': 'meta.structure.list.{SCOPE}',
            'begin': r'\[',
            'patterns':
            [
                {
                    'begin': r'(?<=\[|,|;)\s*(?![\],;])',
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end'  : r'\s*(?:,|;+|(?=\]))'
                }
            ],
            'end'  : r'\]'
        },

        # DICTIONARY
        0x0230:
        {
            'name': 'meta.structure.dictionary.{SCOPE}',
            'begin': r'([fF][sSdD]|[sSdD][fF]|[sSfFmMdD])?\{',
            'beginCaptures':
            {
                1: {'name': 'storage.type.string.prefix.{SCOPE}'}
            },
            'patterns':
            [
                {
                    'begin': r'(?<=\{|,|^)\s*(?![,}])',
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end'  : r'\s*(?:(?=\})|:(?![:=]))'
                },
                {
                    'begin': r'(?<=:|^)\s*',
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end'  : r'\s*(?:(?=\})|,)'
                }
            ],
            'end'  : r'\}'
        },

        0x0240:
        # GROUPS, TUPLES
        {
            'name' : 'meta.structure.group.{SCOPE}',
            'begin': r'(?<=\[|\{|,|;|=|\+|-|\*|/|\||:|<|>|~|%|\^|\\|@|`|\\)\s*\(',
            'patterns':
            [
                {'include': '$self'}
            ],
            'end': r'\)'
        },


#-- ACCESS --------------------------------------------------------------------#
        0x0250:
        {
            'name' : 'meta.function_call.{SCOPE}',
            'begin': r'(?<!:|,|;|\[|\{|\}|=|\+|-|\*|/|\||<|>|~|%|\^|\\|\n|@|`|\\)\s*\$?\(',
            'patterns':
            [
                {'include': '#keyword_arguments'},
                {'include': '$self'}
            ],
            'end': r'\)'
        },


#-- STRING --------------------------------------------------------------------#
        0x0260:
        {
            'include': '#f_string_quoted'
        },


        0x0270:
        {
            'include': '#string_quoted_regex'
        },

        0x0280:
        {
            'include': '#string_quoted'
        },
    },

#-- REPOSITORY ----------------------------------------------------------------#
    'repository':
    {
#-- COMMENTS ------------------------------------------------------------------#
        'comment':
        {
            'patterns':
            [
                {'include': '#comment_extended_re'},
                {'include': '#comment_extended_old'},
                {'include': '#comment_extended_fmt'},
                {'include': '#comment_extended_tmp'},
                {
                    'name' : 'comment.line.hashmark.{SCOPE}',
                    'match': r'#.*$\n?'
                }
            ]
        },

        # Optional Regular Expressions Highlighting
        'comment_extended_re':
        {
            'name' : 'meta.syntax.comment.line.hashmark.extended.re.{SCOPE}',
            'begin': r"(?i)(#(#|\s)*syntax:re)$",
            'beginCaptures':
            {
                1: {'name': 'comment.line.hashmark.extended.re.open.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#string_quoted_regex'},
                {'include': '$self'}
            ],
            'end': r"(?i)(#(#|\s)*end:re)$",
            'endCaptures':
            {
                1: {'name': 'comment.line.hashmark.extended.re.close.{SCOPE}'}
            },
        },

        # Optional Formatting Mini-langauge Highlighting
        'comment_extended_old':
        {
            'name' : 'meta.syntax.comment.line.hashmark.extended.fmt.{SCOPE}',
            'begin': r"(?i)(#(#|\s)*syntax:old)$",
            'beginCaptures':
            {
                1: {'name': 'comment.line.hashmark.extended.fmt.open.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#string_quoted_old'},
                {'include': '$self'}
            ],
            'end': r"(?i)(#(#|\s)*end:old)$",
            'endCaptures':
            {
                1: {'name': 'comment.line.hashmark.extended.fmt.close.{SCOPE}'}
            },
        },

        # Optional Formatting Mini-langauge Highlighting
        'comment_extended_fmt':
        {
            'name' : 'meta.syntax.comment.line.hashmark.extended.fmt.{SCOPE}',
            'begin': r"(?i)(#(#|\s)*syntax:fmt)$",
            'beginCaptures':
            {
                1: {'name': 'comment.line.hashmark.extended.fmt.open.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#string_quoted_format'},
                {'include': '$self'}
            ],
            'end': r"(?i)(#(#|\s)*end:fmt)$",
            'endCaptures':
            {
                1: {'name': 'comment.line.hashmark.extended.fmt.close.{SCOPE}'}
            },
        },

        # Optional Templating Strings
        'comment_extended_tmp':
        {
            'name' : 'meta.syntax.comment.line.hashmark.extended.tmp.{SCOPE}',
            'begin': r"(?i)(#(#|\s)*syntax:tmp)$",
            'beginCaptures':
            {
                1: {'name': 'comment.line.hashmark.extended.tmp.open.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#string_quoted_template'},
                {'include': '$self'}
            ],
            'end': r"(?i)(#(#|\s)*end:tmp)$",
            'endCaptures':
            {
                1: {'name': 'comment.line.hashmark.extended.tmp.close.{SCOPE}'}
            },
        },

#-- NUMBERS -------------------------------------------------------------------#
        # (all in one regex, as are operators, since that's faster than one for each of them)
        'numbers':
        {
            'match':
            (
                r'(?<![\w.])(?:'
                r'(0[bB][01_]+)|'
                r'(0[xX][\h_]+)|'
                r'(0[oO][0-7_]+)|'
                # 1.  1.0  1.e10  1.1e6  1.1E6  1.1e+6  1.1E+6  1.1e-6  1.1E-6
                r'(\d[\d_]*\.(?!\.)(?:\d[\d_]*)?(?:[eE⏨][+-]?\d[\d_]*)?[iIjJ]?(?!\w))|'
                # 1e6  1E6  1e+6  1E+6  1e-6  1E-6
                r'(\d[\d_]*[eE⏨][+-]?\d[\d_]*[iIjJ]?)|'
                r'(\d[\d_]*[iIjJ]?)|'
                # .001  .1e6  .1E6  .1e+6  .1E+6  .1e-6  .1E-6
                r'(\.\d[\d_]*(?:[eE⏨][+-]?\d[\d_]*)?[iIjJ]?(?!\.))'
                r')'
            ),
            'captures':
            {
                1: {'name': 'constant.numeric.integer.binary.{SCOPE}'},
                2: {'name': 'constant.numeric.integer.hexadecimal.{SCOPE}'},
                3: {'name': 'constant.numeric.integer.octal.{SCOPE}'},
                4: {'name': 'constant.numeric.float_and_complex.decimal.pointfloat.{SCOPE}'},
                5: {'name': 'constant.numeric.float_and_complex.decimal.exponent.{SCOPE}'},
                6: {'name': 'constant.numeric.integer_and_complex.decimal.{SCOPE}'},
                7: {'name': 'constant.numeric.float_and_complex.decimal.floatnumber.{SCOPE}'}
            }
        },


#-- OPERATORS -----------------------------------------------------------------#
        # (with the longest ones first)
        'operators':
        {
            'match':
            (
                # (checking the first character makes this much faster)
                r'(?=[-+*/%^~@$|&`:=<>!?.¬≠≤≥⊆⊇⊊⊋↑÷−⁻∧∩∨∪⊻…«»×→⇒↦↤∘])(?:'
                r'(->|=>|→|⇒)|'
                r'((?:' + pipes_and_compositions +
                r'|\*\*|//|<<|>>|::|\?\?|\|\||[-+*/%^~@$|&:]|[↑÷−⁻∧∩∨∪⊻…«»×])=(?!=))|'
                r'(' + pipes_and_compositions +
                r'|\*\*|//|<<|>>|::|\?\??|\|\||&:|[-+*/%^~@$|&`]|!+(?!=)|[↑÷−⁻∧∩∨∪⊻…«»×])|'
                r'(==|!=|<=|>=|<(?!:)|>|¬=|[≠≤≥⊆⊇⊊⊋])|'
                r'(=|<:))'
            ),
            'captures':
            {
                1: {'name': 'keyword.operator.arrow.{SCOPE}'},
                2: {'name': 'keyword.operator.assignment.augmented.{SCOPE}'},
                3: {'name': 'keyword.operator.arithmetic.{SCOPE}'},
                4: {'name': 'keyword.operator.comparison.{SCOPE}'},
                5: {'name': 'keyword.operator.value_and_annotation_assignment.{SCOPE}'}
            }
        },


#-- BUILTINS ------------------------------------------------------------------#
        'builtin_exceptions':
        {
            'name' : 'support.type.exception.{SCOPE}',
            'match':
            (
                r'(?<!(?<!\.)\.)\b('
                r'(Arithmetic|Buffer|Lookup|Assertion|Attribute|EOF|FloatingPoint|'
                r'Import|Index|Key|Memory|Name|NotImplemented|OS|Overflow|Reference|'
                r'Runtime|Syntax|Indentation|Tab|System|Type|UnboundLocal|'
                r'Unicode(Encode|Decode|Translate)?|Value|ZeroDivision|'
                r'Environment|IO|VMS|Windows|BlockingIO|ChildProcess|'
                r'BrokenPipe|Connection(Aborted|Refused|Reset)?|'
                r'FileExists|FileNotFound|Interrupted|(Is|Not)ADirectory|'
                r'Permission|ProcessLookup|Timeout|Recursion|ModuleNotFound|ImportCycle|'
                r'PythonFinalization|_IncompleteInput)Error|(User|Deprecation|'
                r'PendingDeprecation|Syntax|Runtime|Future|Import|Bytes|'
                r'Resource|Unicode|Encoding)Warning|(Base)?Exception(Group)?|(Generator|System)Exit|'
                r'KeyboardInterrupt|Stop(Async)?Iteration|(Coconut)?Warning|MatchError'
                r')\b'
            )
        },


#-- KEYWORDS ------------------------------------------------------------------#
        'keyword_arguments':
        {
            'begin': r'(?<![\w.])([^\W\d]\w*)\s*(=)(?![=>])',
            'beginCaptures':
            {
                1: {'name': 'variable.parameter.function.{SCOPE}'},
                2: {'name': 'keyword.operator.assignment.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '$self'}
            ],
            'end': r'(?=[,\n)])'
        },


#-- MAGIC STUFFS --------------------------------------------------------------#
        # TODO: rearrange -> what is magic function and what is magic variable?
        'magic_variable_names':
        {
            'name' : 'support.variable.magic.{SCOPE}',
            'match':
            (
                r'\b__('
                r'all|annotations|bases|builtins|class|debug|dict|doc|file|'
                r'loader|members|metaclass|mro|name|package|qualname|slots|spec|weakref'
                r')__\b'
            )
        },
        # conventions
        'language_variables':
        {
            'name' : 'variable.language.{SCOPE}',
            'match': r'\b(self|cls)\b'
        },
        # 'line_continuation':
        # {
        #     'match': r'(\\)(.*)$\n?',
        #     'captures':
        #     {
        #         1: {'name': 'punctuation.separator.continuation.line.{SCOPE}'},
        #         2: {'name': 'invalid.illegal.unexpected_text.{SCOPE}'}
        #     }
        # },


#-- STRING --------------------------------------------------------------------#
        'string_quoted':
        {
            # stringprefix:  "r"  | "u"  | "R"  | "U"  |
            # bytesprefix :  "b"  | "B"  | "br" | "Br" | "bR" |
            #                "BR" | "rb" | "rB" | "Rb" | "RB" |
            'patterns':
            [
                # Single BLOCK
                {
                    'name' : 'string.quoted.single.block.{SCOPE}',
                    'begin': r"([bBuU]?|" + string_prefixes(["d"], ["b"]) + r")'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'}
                    ],
                    'end': r"'''"
                },

                # Single LINE
                {
                    'name' : 'string.quoted.single.line.{SCOPE}',
                    'begin': r"([bBuU]?)'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.{SCOPE}'}
                    }
                },

                # Double BLOCK
                {
                    'name' : 'string.quoted.double.block.{SCOPE}',
                    'begin': r"([bBuU]?|" + string_prefixes(["d"], ["b"]) + r')"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'}
                    ],
                    'end': r'"""'
                },


                # Double LINE
                {
                    'name' : 'string.quoted.double.line.{SCOPE}',
                    'begin': r'([bBuU]?)"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.{SCOPE}'}
                    }
                },
            ]
        },
        'f_string_quoted':
        {
            'patterns':
            [
                # Single Block
                {
                    'name' : 'string.quoted.single.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["[ft]"], ["d"]) + r")'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#format_specifier_extended'},
                    ],
                    'end': r"'''"
                },

                # Raw Single Block
                {
                    'name' : 'string.quoted.single.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r", "[ft]"], ["d"]) + r")'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#format_specifier_extended'},
                    ],
                    'end': r"'''"
                },

                # Single Line
                {
                    'name' : 'string.quoted.single.line.fmt.{SCOPE}',
                    'begin': r"([fFtT])'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#format_specifier_extended'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Raw Single Line
                {
                    'name' : 'string.quoted.single.line.fmt.{SCOPE}',
                    'begin': r"([rR][fFtT]|[fFtT][rR])'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#format_specifier_extended'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Double Block
                {
                    'name' : 'string.quoted.double.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["[ft]"], ["d"]) + r')"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#format_specifier_extended'},
                    ],
                    'end': r'"""'
                },

                # Raw Double Block
                {
                    'name' : 'string.quoted.double.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r", "[ft]"], ["d"]) + r')"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#format_specifier_extended'},
                    ],
                    'end': r'"""'
                },

                # Double Line
                {
                    'name' : 'string.quoted.double.line.fmt.{SCOPE}',
                    'begin': r'([fFtT])"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#format_specifier_extended'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Raw Double Line
                {
                    'name' : 'string.quoted.double.line.fmt.{SCOPE}',
                    'begin': r'([rR][fFtT]|[fFtT][rR])"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#format_specifier_extended'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                }
            ]
        },
        'string_quoted_regex':
        {
            'patterns':
            [
                # Single Block
                {
                    'name' : 'string.quoted.single.block.re.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r"], ["b", "d"]) + r")'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.re.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        # (a comment in a verbose regular expression)
                        {
                            'name' : 'comment.line.hashmark.regex.{SCOPE}',
                            'match': r'(?:(?<=\s)|^)#(?:(?!\'\'\').)*'
                        }
                    ] + regular_expressions(r'(?=\'\'\')'),
                    'end': r"'''"
                },

                # Single Line
                {
                    'name' : 'string.quoted.single.line.re.{SCOPE}',
                    'begin': r"([rR][bB]?|[bB][rR])'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.re.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'}
                    ] + regular_expressions(r'(?=[\'\n])'),
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.re.{SCOPE}'}
                    }
                },

                # Double Block
                {
                    'name' : 'string.quoted.double.block.re.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r"], ["b", "d"]) + r')"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.re.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        # (a comment in a verbose regular expression)
                        {
                            'name' : 'comment.line.hashmark.regex.{SCOPE}',
                            'match': r'(?:(?<=\s)|^)#(?:(?!""").)*'
                        }
                    ] + regular_expressions(r'(?=""")'),
                    'end': r'"""'
                },

                # Double Line
                {
                    'name' : 'string.quoted.double.line.re.{SCOPE}',
                    'begin': r'([rR][bB]?|[bB][rR])"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.re.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'}
                    ] + regular_expressions(r'(?=["\n])'),
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.re.{SCOPE}'}
                    }
                }
            ]
        },
        'string_quoted_format':
        {
            'patterns':
            [
                # Single Block
                {
                    'name' : 'string.quoted.single.block.fmt.{SCOPE}',
                    'begin': r"([uUbB]?)'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#format_specifier'},
                    ],
                    'end': r"'''"
                },

                # Raw Single Block
                {
                    'name' : 'string.quoted.single.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r"], ["b", "d"]) + r")'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#format_specifier'},
                    ],
                    'end': r"'''"
                },

                # Single Line
                {
                    'name' : 'string.quoted.single.line.fmt.{SCOPE}',
                    'begin': r"([uUbB]?)'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#format_specifier'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Raw Single Line
                {
                    'name' : 'string.quoted.single.line.fmt.{SCOPE}',
                    'begin': r"([rR][bB]?|[bB][rR])'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#format_specifier'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Double Block
                {
                    'name' : 'string.quoted.double.block.fmt.{SCOPE}',
                    'begin': r'([uUbB]?)"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#format_specifier'},
                    ],
                    'end': r'"""'
                },

                # Raw Double Block
                {
                    'name' : 'string.quoted.double.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r"], ["b", "d"]) + r')"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#format_specifier'},
                    ],
                    'end': r'"""'
                },

                # Double Line
                {
                    'name' : 'string.quoted.double.line.fmt.{SCOPE}',
                    'begin': r'([uUbB]?)"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#format_specifier'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Raw Double Line
                {
                    'name' : 'string.quoted.double.line.fmt.{SCOPE}',
                    'begin': r'([rR][bB]?|[bB][rR])"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#format_specifier'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                }
            ]
        },
        'string_quoted_template':
        {
            'patterns':
            [
                # Single Block
                {
                    'name' : 'string.quoted.single.block.fmt.{SCOPE}',
                    'begin': r"([uUbB]?)'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#template_string'},
                    ],
                    'end': r"'''"
                },

                # Raw Single Block
                {
                    'name' : 'string.quoted.single.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r"], ["b", "d"]) + r")'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#template_string'},
                    ],
                    'end': r"'''"
                },

                # Single Line
                {
                    'name' : 'string.quoted.single.line.fmt.{SCOPE}',
                    'begin': r"([uUbB]?)'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#template_string'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Raw Single Line
                {
                    'name' : 'string.quoted.single.line.fmt.{SCOPE}',
                    'begin': r"([rR][bB]?|[bB][rR])'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#template_string'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Double Block
                {
                    'name' : 'string.quoted.double.block.fmt.{SCOPE}',
                    'begin': r'([uUbB]?)"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#template_string'},
                    ],
                    'end': r'"""'
                },

                # Raw Double Block
                {
                    'name' : 'string.quoted.double.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r"], ["b", "d"]) + r')"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#template_string'},
                    ],
                    'end': r'"""'
                },

                # Double Line
                {
                    'name' : 'string.quoted.double.line.fmt.{SCOPE}',
                    'begin': r'([uUbB]?)"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#template_string'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Raw Double Line
                {
                    'name' : 'string.quoted.double.line.fmt.{SCOPE}',
                    'begin': r'([rR][bB]?|[bB][rR])"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#template_string'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                }
            ]
        },
        'string_quoted_old':
        {
            'patterns':
            [
                # Single Block
                {
                    'name' : 'string.quoted.single.block.fmt.{SCOPE}',
                    'begin': r"([uUbB]?)'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#constant_placeholder'},
                    ],
                    'end': r"'''"
                },

                # Raw Single Block
                {
                    'name' : 'string.quoted.single.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r"], ["b", "d"]) + r")'''",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#constant_placeholder'},
                    ],
                    'end': r"'''"
                },

                # Single Line
                {
                    'name' : 'string.quoted.single.line.fmt.{SCOPE}',
                    'begin': r"([uUbB]?)'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#constant_placeholder'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Raw Single Line
                {
                    'name' : 'string.quoted.single.line.fmt.{SCOPE}',
                    'begin': r"([rR][bB]?|[bB][rR])'",
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#constant_placeholder'}
                    ],
                    'end': r"'|(\n)",
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Double Block
                {
                    'name' : 'string.quoted.double.block.fmt.{SCOPE}',
                    'begin': r'([uUbB]?)"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#constant_placeholder'},
                    ],
                    'end': r'"""'
                },

                # Raw Double Block
                {
                    'name' : 'string.quoted.double.block.fmt.{SCOPE}',
                    'begin': r"(" + string_prefixes(["r"], ["b", "d"]) + r')"""',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#constant_placeholder'},
                    ],
                    'end': r'"""'
                },

                # Double Line
                {
                    'name' : 'string.quoted.double.line.fmt.{SCOPE}',
                    'begin': r'([uUbB]?)"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#string_patterns'},
                        {'include': '#constant_placeholder'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                },

                # Raw Double Line
                {
                    'name' : 'string.quoted.double.line.fmt.{SCOPE}',
                    'begin': r'([rR][bB]?|[bB][rR])"',
                    'beginCaptures':
                    {
                        1: {'name': 'storage.type.string.prefix.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#escaped_characters_raw'},
                        {'include': '#constant_placeholder'}
                    ],
                    'end': r'"|(\n)',
                    'endCaptures':
                    {
                        1: {'name': 'invalid.illegal.unclosed_string.fmt.{SCOPE}'}
                    }
                }
            ]
        },
        'string_patterns':
        {
            'patterns':
            [
                {'include': '#escaped_characters'},
                {'include': '#escaped_unicode_characters'}
            ]
        },
        # TODO: add better coloring, like in format mini-language
        'constant_placeholder':
        {
            'name' : 'string.interpolated.placeholder.{SCOPE}',
            'match': r'%(\(\w+\))?#?0?-?[ ]?\+?(\d*|\*)(\.(\d*|\*))?[hlL]?[diouxXeEfFgGcrs%]'
        },
        'escaped_characters_raw':
        {
            'name' : 'constant.character.escaped.raw.special.{SCOPE}',
            'match': r'\\(\\|\'|"|\n)'
        },
        'escaped_characters':
        {
            # escape:
            # hex          | octal  | newline   | double-quote |
            # single-quote | bell   | backspace | formfeed     |
            # line-feed    | return | tab       | vertical-tab | escape char
            'name' : 'constant.character.escaped.special.{SCOPE}',
            'match': r'\\(x\h{2}|[0-7]{1,3}|\n|\"|\'|a|b|f|n|r|t|v|\\)'
        },
        'escaped_unicode_characters':
        {
            # 16bit hex | 32bit hex | unicodename
            'name' : 'constant.character.escaped.{SCOPE}',
            'match': r'\\(u\h{4}|U\h{8}|N\{[^{}\n]+\})'
        },


#-- REGEX ---------------------------------------------------------------------#
        'regular_expressions_character_classes':
        {
            # \w, \W, \s, \S, \d, \D, .
            'name' : 'constant.character.character_class.regex.{SCOPE}',
            'match': r'\\[wWsSdD]|\.'
        },
        'regular_expressions_escaped_characters':
        {
            'name' : 'constant.character.escaped.special.regex.{SCOPE}',
            'match': r'\\(\\|\?|\.|\*|\+|\{|\}|\||\(|\)|\[|\]|\^|\$)'
        },


#-- FORMAT --------------------------------------------------------------------#
        'format_specifier':
        {
            # TODO: type-specific formatting
            #       >>> import datetime
            #       >>> d = datetime.datetime(2010, 7, 4, 12, 15, 58)
            #       >>> '{:%Y-%m-%d %H:%M:%S}'.format(d)
            'patterns':
            [
                {'include': '#format_escape'},
                {
                    'name' : 'meta.interpolated.format.string.{SCOPE}',
                    'begin': r'({)(\w*(\.\w+)*)?(!(a|r|s))?',
                    'beginCaptures':
                    {
                        1: {'name': 'string.interpolated.brace.fmt.{SCOPE}'},
                        2: {'name': 'variable.parameter.subscriptor.fmt.{SCOPE}'},
                        4: {'name': 'keyword.operator.exclamation.fmt.{SCOPE}'},
                        5: {'name': 'support.constant.ascii_repr_str.fmt.{SCOPE}'},
                    },
                    'patterns':
                    [
                        {
                            'name' : 'meta.interpolated.format.specifier.{SCOPE}',
                            'begin': r'(:)',
                            'beginCaptures':
                            {
                                1: {'name': 'keyword.operator.colon.fmt.{SCOPE}'},
                            },
                            'patterns':
                            [
                                {'include': '#format_specifier_fill_align'},
                                {'include': '#format_specifier_sign'},
                                {'include': '#format_specifier_alternate_form'},
                                {'include': '#format_specifier_zero_padding'},
                                {'include': '#format_specifier_width'},
                                {'include': '#format_specifier_thousand_separator'},
                                {'include': '#format_specifier_precision'},
                                {'include': '#format_specifier_type'},
                                {'include': '#format_specifier'}
                            ],
                            'end': r'(?=})'
                        },
                        {'include': '#format_specifier'}
                    ],
                    'end': r'(})',
                    'endCaptures':
                    {
                        1: {'name': 'string.interpolated.brace.fmt.{SCOPE}'}
                    }
                },
            ]
        },
        'format_specifier_fill_align':
        {
            'name' : 'meta.fill_char.fmt.{SCOPE}',
            'begin': r'([^{}]?(<|>|=|\^))',
            'beginCaptures':
            {
                1: {'name': 'string.quoted.fill_char.fmt.{SCOPE}'},
                2: {'name': 'keyword.operator.align.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_sign'},
                {'include': '#format_specifier_alternate_form'},
                {'include': '#format_specifier_zero_padding'},
                {'include': '#format_specifier_width'},
                {'include': '#format_specifier_thousand_separator'},
                {'include': '#format_specifier_precision'},
                {'include': '#format_specifier_type'},
                {'include': '#format_specifier'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_sign':
        {
            'name' : 'meta.sign.fmt.{SCOPE}',
            'begin': r'(\+|-|\s)',
            'beginCaptures':
            {
                1: {'name': 'keyword.operator.sign.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_alternate_form'},
                {'include': '#format_specifier_zero_padding'},
                {'include': '#format_specifier_width'},
                {'include': '#format_specifier_thousand_separator'},
                {'include': '#format_specifier_precision'},
                {'include': '#format_specifier_type'},
                {'include': '#format_specifier'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_alternate_form':
        {
            'name' : 'meta.alternate.fmt.{SCOPE}',
            'begin': r'(#)',
            'beginCaptures':
            {
                1: {'name': 'support.constant.alternate.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_zero_padding'},
                {'include': '#format_specifier_width'},
                {'include': '#format_specifier_thousand_separator'},
                {'include': '#format_specifier_precision'},
                {'include': '#format_specifier_type'},
                {'include': '#format_specifier'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_zero_padding':
        {
            'name' : 'meta.zero_padding.fmt.{SCOPE}',
            'begin': r'(0)',
            'beginCaptures':
            {
                1: {'name': 'constant.character.escape.zero_padding.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_width'},
                {'include': '#format_specifier_thousand_separator'},
                {'include': '#format_specifier_precision'},
                {'include': '#format_specifier_type'},
                {'include': '#format_specifier'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_width':
        {
            'name' : 'meta.width.fmt.{SCOPE}',
            'begin': r'(\d+)',
            'beginCaptures':
            {
                1: {'name': 'constant.character.width.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_thousand_separator'},
                {'include': '#format_specifier_precision'},
                {'include': '#format_specifier_type'},
                {'include': '#format_specifier'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_thousand_separator':
        {
            'name' : 'meta.thousand_separator.fmt.{SCOPE}',
            'begin': r'(,)',
            'beginCaptures':
            {
                1: {'name': 'keyword.operator.thousand_separator.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_precision'},
                {'include': '#format_specifier_type'},
                {'include': '#format_specifier'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_precision':
        {
            'name' : 'meta.precision.fmt.{SCOPE}',
            'begin': r'(\.\d+)',
            'beginCaptures':
            {
                1: {'name': 'constant.character.precision.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_type'},
                {'include': '#format_specifier'}
            ],
            'end' : r'(?=})'
        },
        'format_specifier_type':
        {
            'name' : 'meta.type.fmt.{SCOPE}',
            'begin': r'(b|c|d|e|E|f|F|g|G|n|o|s|x|X|%)',
            'beginCaptures':
            {
                1: {'name': 'constant.character.escape.type.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier'}
            ],
            'end': r'(?=})'
        },


#-- FSTRING -------------------------------------------------------------------#
        'format_specifier_extended':
        {
            'patterns':
            [
                {'include': '#format_escape'},
                {
                    'name' : 'meta.interpolated.format.fstring.{SCOPE}',
                    'begin': r'({)',
                    'beginCaptures':
                    {
                        1: {'name': 'string.interpolated.brace.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#format_specifier_extended_self'},
                        {'include': '#format_specifier_extended_ascii_repr_str'},
                        {'include': '#format_specifier_extended_colon'},
                        {'include': '#format_specifier_extended_fill_align'},
                        {'include': '#format_specifier_extended_sign'},
                        {'include': '#format_specifier_extended_alternate_form'},
                        {'include': '#format_specifier_extended_zero_padding'},
                        {'include': '#format_specifier_extended_width'},
                        {'include': '#format_specifier_extended_thousand_separator'},
                        {'include': '#format_specifier_extended_precision'},
                        {'include': '#format_specifier_extended_type'},
                        {'include': '#format_specifier_extended'},
                    ],
                    'end': r'(})',
                    'endCaptures':
                    {
                        1: {'name': 'string.interpolated.brace.fmt.{SCOPE}'}
                    }
                }
            ]
        },
        'format_specifier_extended_self':
        {
            'patterns':
            [
                {
                    # (code rather than text, which is what editors take meta.embedded and meta.interpolation to mean)
                    'name' : 'meta.embedded.expression.fstring.{SCOPE} meta.interpolation.{SCOPE}',
                    'begin': r'(?<={)',
                    'patterns':
                    [
                        {'include': '$self'},
                    ],
                    'end': r'(?=!(?!=)|:|})'
                }
            ]
        },
        'format_specifier_extended_ascii_repr_str':
        {
            'patterns':
            [
                {
                    'name' : 'meta.ascii_repr_str.{SCOPE}',
                    'begin': r'(!(a|r|s))',
                    'beginCaptures':
                    {
                        1: {'name': 'keyword.operator.exclamation.fmt.{SCOPE}'},
                        2: {'name': 'support.constant.ascii_repr_str.fmt.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#format_specifier_extended_colon'},
                        {'include': '#format_specifier_extended_fill_align'},
                        {'include': '#format_specifier_extended_sign'},
                        {'include': '#format_specifier_extended_alternate_form'},
                        {'include': '#format_specifier_extended_zero_padding'},
                        {'include': '#format_specifier_extended_width'},
                        {'include': '#format_specifier_extended_thousand_separator'},
                        {'include': '#format_specifier_extended_precision'},
                        {'include': '#format_specifier_extended_type'},
                        {'include': '#format_specifier_extended'}
                    ],
                    'end': r'(?=})'
                }
            ]
        },
        'format_specifier_extended_colon':
        {
            'patterns':
            [
                {
                    'name' : 'meta.colon.{SCOPE}',
                    'begin': r'(:)',
                    'beginCaptures':
                    {
                        1: {'name': 'keyword.operator.colon.fmt.{SCOPE}'},
                    },
                    'patterns':
                    [
                        {'include': '#format_specifier_extended_fill_align'},
                        {'include': '#format_specifier_extended_sign'},
                        {'include': '#format_specifier_extended_alternate_form'},
                        {'include': '#format_specifier_extended_zero_padding'},
                        {'include': '#format_specifier_extended_width'},
                        {'include': '#format_specifier_extended_thousand_separator'},
                        {'include': '#format_specifier_extended_precision'},
                        {'include': '#format_specifier_extended_type'},
                        {'include': '#format_specifier_extended'}
                    ],
                    'end': r'(?=})'
                }
            ]
        },
        'format_specifier_extended_fill_align':
        {
            'name' : 'meta.fill_char.fmt.{SCOPE}',
            'begin': r'([^{}]?(<|>|=|\^))',
            'beginCaptures':
            {
                1: {'name': 'string.quoted.fill_char.fmt.{SCOPE}'},
                2: {'name': 'keyword.operator.align.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_extended_sign'},
                {'include': '#format_specifier_extended_alternate_form'},
                {'include': '#format_specifier_extended_zero_padding'},
                {'include': '#format_specifier_extended_width'},
                {'include': '#format_specifier_extended_thousand_separator'},
                {'include': '#format_specifier_extended_precision'},
                {'include': '#format_specifier_extended_type'},
                {'include': '#format_specifier_extended'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_extended_sign':
        {
            'name' : 'meta.sign.fmt.{SCOPE}',
            'begin': r'(\+|-|\s)',
            'beginCaptures':
            {
                1: {'name': 'keyword.operator.sign.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_extended_alternate_form'},
                {'include': '#format_specifier_extended_zero_padding'},
                {'include': '#format_specifier_extended_width'},
                {'include': '#format_specifier_extended_thousand_separator'},
                {'include': '#format_specifier_extended_precision'},
                {'include': '#format_specifier_extended_type'},
                {'include': '#format_specifier_extended'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_extended_alternate_form':
        {
            'name' : 'meta.alternate.fmt.{SCOPE}',
            'begin': r'(#)',
            'beginCaptures':
            {
                1: {'name': 'support.constant.alternate.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_extended_zero_padding'},
                {'include': '#format_specifier_extended_width'},
                {'include': '#format_specifier_extended_thousand_separator'},
                {'include': '#format_specifier_extended_precision'},
                {'include': '#format_specifier_extended_type'},
                {'include': '#format_specifier_extended'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_extended_zero_padding':
        {
            'name' : 'meta.zero_padding.fmt.{SCOPE}',
            'begin': r'(0)',
            'beginCaptures':
            {
                1: {'name': 'constant.character.escape.zero_padding.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_extended_width'},
                {'include': '#format_specifier_extended_thousand_separator'},
                {'include': '#format_specifier_extended_precision'},
                {'include': '#format_specifier_extended_type'},
                {'include': '#format_specifier_extended'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_extended_width':
        {
            'name' : 'meta.width.fmt.{SCOPE}',
            'begin': r'(\d+)',
            'beginCaptures':
            {
                1: {'name': 'constant.character.width.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_extended_thousand_separator'},
                {'include': '#format_specifier_extended_precision'},
                {'include': '#format_specifier_extended_type'},
                {'include': '#format_specifier_extended'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_extended_thousand_separator':
        {
            'name' : 'meta.thousand_separator.fmt.{SCOPE}',
            'begin': r'(,)',
            'beginCaptures':
            {
                1: {'name': 'keyword.operator.thousand_separator.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_extended_precision'},
                {'include': '#format_specifier_extended_type'},
                {'include': '#format_specifier_extended'}
            ],
            'end': r'(?=})'
        },
        'format_specifier_extended_precision':
        {
            'name' : 'meta.precision.fmt.{SCOPE}',
            'begin': r'(\.\d+)',
            'beginCaptures':
            {
                1: {'name': 'constant.character.precision.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_extended_type'},
                {'include': '#format_specifier_extended'}
            ],
            'end' : r'(?=})'
        },
        'format_specifier_extended_type':
        {
            'name' : 'meta.type.fmt.{SCOPE}',
            'begin': r'(b|c|d|e|E|f|F|g|G|n|o|s|x|X|%)',
            'beginCaptures':
            {
                1: {'name': 'constant.character.escape.type.fmt.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#format_specifier_extended'}
            ],
            'end': r'(?=})'
        },


        # TODO: the escape is not in use so far...
        'format_escape':
        {
            'name' : 'constant.character.escape.fmt.{SCOPE}',
            'match': r'({{|}})'
        },


#-- TEMPLATE ------------------------------------------------------------------#
        'template_string':
        {
            'name' : 'string.interpolated.template.{SCOPE}',
            'match': r'\$(\$|[a-zA-Z_]\w*|{[a-zA-Z_]\w*})'
        }
    },
}
# end:re
