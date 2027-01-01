## INFO ########################################################################
##                                                                            ##
##                         Coconut Syntax Highlighter                         ##
##                   =====================================                    ##
##                                                                            ##
##                       Version: 2.0.00.015 (20141006)                       ##
##                            File: sublime_coconut/specification.coco        ##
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

# Import python modules
from copy import deepcopy

# Import user modules
from .common import syntax as original

# Syntax Definition
syntax = deepcopy(original)

# Auto-recognition
syntax['fileTypes'] = ['coc', 'coco', 'coconut', 'py_template']
syntax['keyEquivalent'] = '^~O'

# Shebang
syntax['firstLineMatch'] = r'^#!/.*\bcoconut[\d.-]*\b'

# Folding marks for the TextEditor
syntax['foldingStartMarker'] = (r'^\s*((async|match|addpattern|yield|copyclosure|recursive|case)\s+)*(def|class|(?<!\\)data)\s+(?:final\s+)?([.\w>]+)\s*(\((.*)\))?\s*:'
                                r'|^\s*:?union\s+(?:final\s+)?[a-zA-Z_]\w*\s*(\[.*\])?\s*(\bfrom\b.*)?:'
                                r'|\{\s*$|\(\s*$|\[\s*$|^\s*"""(?=.)(?!.*""")')
syntax['foldingStopMarker'] = r'^\s*$|^\s*\}|^\s*\]|^\s*\)|^\s*"""\s*$'

# Parts of regexes (which have to work in every version of Oniguruma that editors use, and old ones don't allow \b in
#  lookbehinds, or alternatives of different lengths in them other than at the top level)

# a name, and what comes before a word that's not part of a longer name, an attribute (.data), or an escaped name (\data, as
#  opposed to \\data, which is Python code)
name = r'[^\W\d]\w*'
word_start = r'\b(?<!\.)(?<!(?<!\\)\\)'

# a \ and a pair of brackets with at most two levels of brackets in it, all on one line, without the brackets around it
in_parens = r'(?:[^()]|\((?:[^()]|\([^()]*\))*\))*'

# the words that can come after a name, so that a soft keyword before one of them is a name
after_name = r'(?:and|as|async\s+(?:match\s+)?for|else|for|from|if|import|in|is|matches|not\s+in|or|then)\b'

# what has to come after a soft keyword that has a value or a pattern after it (as opposed to = or an operator, which would make
#  it a name), other than brackets, which can also be a call or a subscript
before_value = r'\s+(?:(?!' + after_name + r')[\w"\'{\\]|(?:[-+~]|\*\*?|==?)(?=[\w"\'(\[{.\\]))'

# an infix check with nothing before it at the start of a case (as opposed to case `f` x, where case is a name)
infix_check = r'|\s+`[^`]*`.*(?::|\s=\s)'

# what can come after a pattern that's in brackets, other than a pipe or a =
after_pattern = r'\s*(?:[:+,&`]|\|(?!\??\*?\*?>)|(?:in|and|or|as|is|if)\b)'

# (none of the keywords that where: can't be a keyword after, as in if where:)
not_after_keyword = (
    r'(?<!\W(?:if|in|is|or)\s)(?<!\W(?:and|for|not)\s)(?<!\W(?:elif|with)\s)(?<!\W(?:while|match)\s)(?<!\Wlambda\s)'
    r'(?<!^if\s|^elif\s|^while\s|^with\s|^match\s)'
)

# what ends an expression in a pattern
pattern_end = r'(?=[,)\]}]|\|(?!\|)|(?<![=!<>])=(?![=>])|\b(?:and|or|as|if)\b)'

# what can end the value before an infix keyword, and the space after it
after_value = r'(?<=[\w)\]}"\'`?.]\s)'

# the words that can go before def
def_modifiers = r'(?:(?:async|match|addpattern|yield|copyclosure|recursive|case)\s+)*'

# names that can't be defined
illegal_names = (
    r'(?:and|as|assert|break|class|continue|def|del|elif|else|except|'
    r'finally|for|from|global|if|import|in|is|lambda|nonlocal|not|'
    r'or|pass|raise|return|try|while|with|yield|_coconut\w*)\b'
)

magic_function_names = (
    r'__(?:'
    r'abs|add|and|await|bool|bytes|call|ceil|complex|contains|copy|'
    r'deepcopy|del|delattr|delete|delitem|dir|div|divmod|a?enter|eq|'
    r'a?exit|float|floor|floordiv|format|ge|get|getattr|getattribute|'
    r'getinitargs|getitem|getnewargs|getstate|gt|hash|hex|iadd|'
    r'iand|idiv|ifloordiv|ilshift|imul|index|init|instancecheck|'
    r'int|invert|ior|ipow|irshift|isub|a?iter|itruediv|ixor|le|len|'
    r'lshift|lt|metaclass|missing|mod|mul|ne|neg|new|a?next|oct|or|'
    r'pos|pow|prepare|radd|rand|rdiv|rdivmod|reduce|reduce_ex|'
    r'repr|reversed|rfloordiv|rlshift|rmod|rmul|ror|round|rpow|'
    r'rrshift|rshift|rsub|rtruediv|rxor|set|setattr|setitem|'
    r'setstate|sizeof|str|sub|subclasscheck|subclasshook|truediv|'
    r'trunc|unicode|weakref|xor|matmul|fmap|set_name|iter_getitem'
    r')__\b'
)

# an operator other than the ones that can come after the name in an ordinary function definition
defined_operator = r'(?!=(?!=)|:(?!:)|->|→|⇒)(?:[^\s\w()\[\]{},;#.\'"\\]|\.(?![\w\s.]))'

# union is a soft keyword: it's only a keyword at the start of a union statement (after the indentation, and before
#  the union's name), so it's still a name in e.g. union = ..., xs.union(ys), union(a, b), and \union, and in an
#  expression on a line of its own like union in xs (so it can't be followed by a keyword that can follow a name)
union_keyword = r'^\s*:?(union)(?=\s+(?!' + after_name + r')[^\W\d])'

# the name being defined, with the final in class final Name
class_name = (
    r'(?:(final)\s+(?=\\?' + name + r'))?\\?(?:' + name + r'\s*\.\s*)*\\?(?:(' + illegal_names + r')|(' + name + r'))'
)


def class_name_captures(num_keywords):
    """The scopes of what's captured by a regex that captures num_keywords keywords before class_name."""
    names = ['storage.type.class'] * num_keywords + ['keyword.other', 'invalid.illegal_names.name', 'entity.name.type.class']
    return {i + 1: {'name': scope + '.{SCOPE}'} for i, scope in enumerate(names)}


# data is one too, but it can also come after something else on the same line, as in match data Name(...) in value
data_keyword = r'data(?=\s+(?!' + after_name + r'|where\b)\\?[^\W\d])'

# type is an ordinary name (the built-in), except at the start of a type statement (type X = ...) or a type expression
#  (type int?), which it only is where what's after it couldn't come after a name (so not in type(x), type [x], or
#  type in xs), or after a : that can't start a slice or an annotation, as in = :type (+)
type_keyword = (
    r'(?:(?<=[=(,]:)|(?<=[=(,]\s:)|(?<=return\s:)|'
    r'(?<!\\|\.)(?=\btype\s*(?:'
    r'["\']|'
    r'\((?:[^()]|\([^()]*\))*\)\s*->|'
    r'\((?:[^();]|\([^()]*\))*;|'
    r'\\?(?!(?:and|as|async\s+(?:match\s+)?for|else|for|from|if|import|in|is|matches|not|or|then|where)\b)(?!\d)\w'
    r')))\b(type)\b'
)

# Language ID
syntax['uuid'] = '7da2bcb1-621d-43b0-a187-c42d158b22ed'

# Patterns
syntax['patterns'].update({
#-- COMMENT -------------------------------------------------------------------#
        # ALL ARE COMMON

#-- KEYWORDS ------------------------------------------------------------------#
        # (these are before the rules for keywords, since the words that they start with, such as async, have rules of their own)
        0x0071:
        {
            # operator !!, and from ops import operator !!
            'match': r'(?:^\s*:?|(?<=[,(])\s*:?|(?<=\Wimport\s|\Wimport\s:))(operator)[ \t]+'
                     r'(?!' + after_name + r'|(?:[=!<>]=|[-+]?=)(?:\s|$))([^\s,;:#()\[\]{}\'"`]+)(?=\s*(?:[,;)#]|$))',
            'captures':
            {
                1: {'name': 'keyword.control.flow_block_delimiters.{SCOPE}'},
                2: {'name': 'keyword.operator.custom.{SCOPE}'}
            }
        },

        0x0072:
        {
            # def x `name` y, def (x) `name` (y), def self + other, and so on
            'name' : 'meta.function.infix.{SCOPE}',
            'begin': word_start + r'(' + def_modifiers + r')(def)\s+(?=(?:\(' + in_parens + r'\)|\\?' + name + r')?\s*' + defined_operator + r')',
            'beginCaptures':
            {
                1: {'name': 'storage.modifier.coroutine.{SCOPE}'},
                2: {'name': 'storage.type.function.{SCOPE}'}
            },
            'patterns':
            [
                {
                    'match': r'(`)\s*(?:final\s+)?(?:' + name + r'\s*\.\s*)*\\?(' + name + r')\s*(`)',
                    'captures':
                    {
                        1: {'name': 'keyword.operator.arithmetic.{SCOPE}'},
                        2: {'name': 'entity.name.function.{SCOPE}'},
                        3: {'name': 'keyword.operator.arithmetic.{SCOPE}'}
                    }
                },
                {'include': '#function_arguments'},
                {
                    'name' : 'variable.parameter.function.{SCOPE}',
                    'match': name
                },
                {'include': '#operators'}
            ],
            'end': r'(?=:(?!:)|=(?![=>])|->|→|\bif\b|$)'
        },

        0x0073:
        {
            # (without the return annotation and what's after it, so that nothing else has to end this)
            'name' : 'meta.function.{SCOPE}',
            'begin': word_start + r'(' + def_modifiers + r')(def)\s+(?:(final)\s+(?=\\?' + name + r'))?'
                     # (def (+)(x, y))
                     r'(?:\(\s*([^\s\w()\[\]{},;#\'"\\]+)\s*\)(?=\s*[\[(])|'
                     r'\\?(?:' + name + r'\s*\.\s*)*\\?(?:(' + magic_function_names + r')\b|(' + illegal_names + r')|'
                     r'(' + name + r')(?!\w|\s*(?:->|→|=>|⇒))))',
            'beginCaptures':
            {
                1: {'name': 'storage.modifier.coroutine.{SCOPE}'},
                2: {'name': 'storage.type.function.{SCOPE}'},
                # (the final in def final name(...))
                3: {'name': 'keyword.other.{SCOPE}'},
                4: {'name': 'entity.name.function.{SCOPE} keyword.operator.custom.{SCOPE}'},
                5: {'name': 'entity.name.function.{SCOPE} support.function.magic.{SCOPE}'},
                6: {'name': 'invalid.illegal_names.name.{SCOPE}'},
                7: {'name': 'entity.name.function.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#type_parameters'},
                {'include': '#function_arguments'}
            ],
            'end': r'(?<=\))(?!\s*[(\[])|(?=[^\s(\[])|$'
        },

        0x0074:
        {
            # statement lambdas, def (x) -> y and def (x) => y
            'name' : 'meta.function.inline.{SCOPE}',
            'begin': word_start + r'(' + def_modifiers + r')(def)\s*(?=\()',
            'beginCaptures':
            {
                1: {'name': 'storage.modifier.coroutine.{SCOPE}'},
                2: {'name': 'storage.type.function.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#function_arguments'}
            ],
            'end': r'(?<=\))'
        },

        0x0075:
        {
            # the case(...) and type(...) lines of a case def (and case (...) in a match statement)
            'name' : 'meta.function.inline.{SCOPE}',
            'begin': r'^\s*:?(?:(case)|(type)(?=\s*\(' + in_parens + r'(?:\)\s*(?:->|→)|$)))\s*(?=\((?!\s*;))',
            'beginCaptures':
            {
                1: {'name': 'storage.type.function.{SCOPE}'},
                2: {'name': 'storage.modifier.coroutine.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#function_arguments'}
            ],
            'end': r'(?<=\))'
        },

        0x0076:
        {
            # lambdas, (x, y) => z
            'name' : 'meta.function.inline.{SCOPE}',
            'begin': r'\s*(?=\(' + in_parens + r'\)\s*(?:=>|⇒))',
            'patterns':
            [
                {'include': '#function_arguments'}
            ],
            'end': r'(?<=\))'
        },

        0x0077:
        {
            # x => y, def x -> y, and def x => y
            'name' : 'variable.parameter.function.{SCOPE}',
            'match': r'\b(?=\w+\s*(?:=>|⇒|->|→))' + word_start +
                     r'(?:(?=\w+\s*(?:=>|⇒))(?<!->\s|→\s)(?!' + illegal_names + r')|(?<=\Wdef\s|^def\s))' + name
        },

#-- CLASS ---------------------------------------------------------------------#
        0x0078:
        {
            'name' : 'meta.class.{SCOPE}',
            'begin': word_start + r'((?:(?:case|match)\s+)?class)\s+' + class_name,
            'beginCaptures': class_name_captures(1),
            'patterns':
            [
                {'include': '#type_parameters'},
                {
                    'begin': r'\(',
                    'patterns':
                    [
                        {'include': '#base_classes'}
                    ],
                    'end': r'\)'
                }
            ],
            'end': r'(?<=\))|(?=[^\s(\[])|$'
        },

        0x0079:
        {
            'name' : 'meta.class.{SCOPE}',
            'begin': r'(?:' + word_start + r'((?:(?:case|match)\s+)?' + data_keyword + r')|' + union_keyword + r')\s+' + class_name,
            'beginCaptures': class_name_captures(2),
            'patterns':
            [
                {'include': '#type_parameters'},
                # (the fields)
                {'include': '#function_arguments'},
                # (the from in data Name(fields) from Base: or union Name[T] from Base:)
                {
                    'begin': r'\bfrom\b',
                    'beginCaptures':
                    {
                        0: {'name': 'storage.type.class.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '#base_classes'}
                    ],
                    'end': r'(?=\s*(?::|=|;|#|$))'
                }
            ],
            'end': r'(?=[^\s(\[])(?!from\b)|$'
        },

        # (type Name = ..., type Name[T] = ...)
        0x007A:
        {
            'name' : 'meta.type.{SCOPE}',
            'begin': r'^\s*:?(type)\s+(' + name + r')(?=\s*(?:\[.*)?=)',
            'beginCaptures':
            {
                1: {'name': 'storage.type.class.{SCOPE}'},
                2: {'name': 'entity.name.type.{SCOPE}'}
            },
            'patterns':
            [
                {'include': '#type_parameters'}
            ],
            'end': r'(?=[^\s\[])|$'
        },


#-- KEYWORDS ------------------------------------------------------------------#
        0x0080:
        {
            'name' : 'storage.modifier.declaration.{SCOPE}',
            'match': r'\b(global|nonlocal)\b'
        },

        0x0090:
        {
            'name' : 'keyword.control.import_and_import_from.{SCOPE}',
            'match': r'\b(import|from)\b|' + word_start + r'lazy(?=\s+(?:import|from)\b)'
        },

        # (soft keywords, which are names unless what's around them can only be around a keyword)
        0x0091:
        {
            'name' : 'keyword.control.flow_block_delimiters.{SCOPE}',
            'match': word_start + r'match(?=' + before_value + r')|'
                     # (match (x, y) in z: is a statement, but match(x) can be a call)
                     r'(?<=[=(,:>]\s|\Wreturn\s|\Wyield\s)match(?=\s+[(\[].*:\s*(?:#.*)?$)|' +
                     # (x match for y in z)
                     after_value + r'(?:then(?=' + before_value + r'|\s+[(\[])|match(?=\s+(?:async\s+)?for\b)|' + not_after_keyword + r'where(?=\s*:))|' +
                     word_start + not_after_keyword + r'where(?=\s*:\s*(?:#.*)?$)'
        },

        0x0092:
        {
            'match': r'^\s*:?(?:'
                     r'((?<=:)match)(?=\s+\[)|(match)(?=\s+(?:async\s+)?(?:for\s+(?!match\b)|with\b\s*(?![\s=.,:)\]])))|'
                     r'(match)(?=\s*\(' + in_parens + r'(?:$|\)(?:\s*=(?!=)|' + after_pattern + r'))|\s+\[(?:.*\]' + after_pattern + r'|[^\]]*$))|'
                     r'(case|then)(?=' + before_value + r'|\s+[(\[]' + infix_check + r')|'
                     r'(cases)(?=(?:' + before_value + r'|\s+[(\[]).*:\s*(?:#.*)?$))',
            'captures':
            {
                1: {'name': 'keyword.control.flow_block_delimiters.{SCOPE}'},
                2: {'name': 'keyword.control.flow_block_delimiters.{SCOPE}'},
                3: {'name': 'keyword.control.flow_block_delimiters.{SCOPE}'},
                4: {'name': 'keyword.control.flow_block_delimiters.{SCOPE}'},
                5: {'name': 'keyword.control.flow_block_delimiters.{SCOPE}'}
            }
        },

        0x0093:
        {
            # (including in operator sections, as in (. matches Ok(_)))
            'match': r'(?:' + after_value + r'|^\s*|(?<=\()|(?<=[(`]\.\s)(?:(not)\s+)?)(matches)(?=' + before_value + r'|\s+[(\[])|' + after_value + r'(matches)(?=\s+`)',
            'captures':
            {
                1: {'name': 'keyword.operator.bool.logical.{SCOPE} keyword.operator.wordlike.{SCOPE}'},
                2: {'name': 'keyword.operator.bool.logical.{SCOPE} keyword.operator.wordlike.{SCOPE}'},
                3: {'name': 'keyword.operator.bool.logical.{SCOPE} keyword.operator.wordlike.{SCOPE}'}
            }
        },

        0x00A0:
        {
            'name' : 'keyword.control.flow_block_delimiters.{SCOPE}',
            'match': r'\b(elif|else|except|finally|for|if|try|while|'
                     r'with|break|continue|pass|raise|return|yield)\b'
        },

        0x00B0:
        {
            # (wordlike is what makes VS Code's themes color these differently from + and so on)
            'name' : 'keyword.operator.bool.logical.{SCOPE} keyword.operator.wordlike.{SCOPE}',
            'match': r'\b(and|in|is|not|or)\b'
        },

        0x00C0:
        {
            'name' : 'keyword.other.{SCOPE}',
            'match': r'\b(as|assert|del)\b|' + word_start + r'final(?=\s+(?!' + after_name + r')\\?[^\W\d])'
        },


#-- OPERATORS -----------------------------------------------------------------#
        # ALL ARE COMMON

#-- LAMBDA --------------------------------------------------------------------#
        # ALL ARE COMMON

#-- DECORATOR -----------------------------------------------------------------#
        # ALL ARE COMMON

#-- CONSTANTS -----------------------------------------------------------------#
        0x0160:
        {
            'include': '#constants'
        },


#-- STORAGES ------------------------------------------------------------------#
        0x0180:
        {
            'name' : 'storage.type.function.{SCOPE}',
            'match': word_start + def_modifiers + r'(?:def|lambda|λ)(?!\w)'
        },

        # (before the rule for type as a built-in)
        0x0191:
        {
            'include': '#type_keyword'
        },


#-- BUILTINS ------------------------------------------------------------------#
        # ALL ARE COMMON

#-- MAGIC STUFFS --------------------------------------------------------------#
        # ALL ARE COMMON

#-- ETC -----------------------------------------------------------------------#
        # ALL ARE COMMON

#-- STRUCTURES ----------------------------------------------------------------#
        # ALL ARE COMMON

#-- ACCESS --------------------------------------------------------------------#
        # ALL ARE COMMON

#-- STRING --------------------------------------------------------------------#
        # ALL ARE COMMON
    })


#-- REPOSITORY ----------------------------------------------------------------#
syntax['repository'].update({
#-- COMMENTS ------------------------------------------------------------------#
        # ALL ARE COMMON

#-- CLASS ---------------------------------------------------------------------#
        'type_keyword':
        {
            'match': type_keyword,
            'captures':
            {
                1: {'name': 'storage.type.class.{SCOPE}'}
            }
        },

        # Base, module.Base, and Base[T] in class Name(Base) or data Name(fields) from Base
        'base_classes':
        {
            'patterns':
            [
                {'include': '#keyword_arguments'},
                {'include': '#constants'},
                {'include': '#builtin_types'},
                {'include': '#builtin_exceptions'},
                {
                    'name' : 'entity.other.inherited-class.{SCOPE}',
                    'match': name + r'(?=\s*(?:[,:;)\[#]|$))'
                },
                {'include': '$self'}
            ]
        },
        # [T, U <: Bound, *Ts, **P, V = Default]
        'type_parameters':
        {
            'begin': r'\[',
            'patterns':
            [
                {'include': '#comment'},
                {
                    'begin': r'<:|<=|:(?![:=])|=(?!=)',
                    'beginCaptures':
                    {
                        0: {'name': 'keyword.operator.value_and_annotation_assignment.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end': r'(?=[,\]]|=(?![=>]))'
                },
                {'include': '#operators'},
                {
                    'name' : 'entity.name.type.parameter.{SCOPE}',
                    'match': name
                }
            ],
            'end': r'\]'
        },

#-- FUNCTION ------------------------------------------------------------------#
        # the parameters of a function, or the fields of a data type, any of which can be patterns
        'function_arguments':
        {
            'begin': r'\(',
            'patterns':
            [
                {
                    # annotations
                    'begin': r':(?![:=])',
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end': r'(?=[,)]|=(?![=>]))'
                },
                {
                    # defaults
                    'begin': r'(?<![=!<>])=(?![=>])',
                    'beginCaptures':
                    {
                        0: {'name': 'keyword.operator.assignment.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end': r'(?=[,)])'
                },
                {'include': '#pattern'}
            ],
            'end': r'\)'
        },
        # patterns, where names are what's being given a value (unlike in the patterns of match statements, which are
        #  highlighted as if they were expressions)
        'pattern':
        {
            'patterns':
            [
                {'include': '#comment'},
                {'include': '#f_string_quoted'},
                {'include': '#string_quoted_regex'},
                {'include': '#string_quoted'},
                {'include': '#numbers'},
                {'include': '#constants'},
                {
                    # the guard of a pattern in parentheses
                    'begin': r'\bif\b',
                    'beginCaptures':
                    {
                        0: {'name': 'keyword.control.flow_block_delimiters.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end': r'(?=[)\]}])'
                },
                {
                    # what a value has to be: is type and ==value
                    'begin': r'\b(is)\b|(==)',
                    'beginCaptures':
                    {
                        1: {'name': 'keyword.operator.bool.logical.{SCOPE} keyword.operator.wordlike.{SCOPE}'},
                        2: {'name': 'keyword.operator.comparison.{SCOPE}'}
                    },
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end': pattern_end
                },
                {
                    # x `isinstance` type
                    'begin': r'(?=`[^`\n]*`)',
                    'patterns':
                    [
                        {
                            'begin': r'`',
                            'beginCaptures':
                            {
                                0: {'name': 'keyword.operator.arithmetic.{SCOPE}'}
                            },
                            'patterns':
                            [
                                {'include': '$self'}
                            ],
                            'end': r'`',
                            'endCaptures':
                            {
                                0: {'name': 'keyword.operator.arithmetic.{SCOPE}'}
                            }
                        },
                        {'include': '$self'}
                    ],
                    'end': pattern_end
                },
                {
                    'name' : 'keyword.operator.bool.logical.{SCOPE} keyword.operator.wordlike.{SCOPE}',
                    'match': r'\b(and|in|not|or)\b'
                },
                {
                    'name' : 'keyword.other.{SCOPE}',
                    'match': r'\bas\b|' + word_start + r'final(?=\s+' + name + r')'
                },
                {
                    'name' : 'storage.type.class.{SCOPE}',
                    'match': word_start + r'(?:class|' + data_keyword + r')\b'
                },
                {
                    # names of things that already exist: Class(...), func$(...) -> ..., func -> ..., and Enum.member
                    'begin': r'(?=' + name + r'(?:\s*\.\s*' + name + r')*\s*(?:\$?\(|->|→)|' + name + r'\s*\.\s*' + name + r')',
                    'patterns':
                    [
                        {'include': '#builtin_types'},
                        {'include': '#builtin_functions'},
                        {'include': '#builtin_exceptions'},
                        {
                            'match': name
                        }
                    ],
                    'end': r'(?<=\w)(?!\w|\s*\.\s*\w)'
                },
                {
                    'name' : 'variable.parameter.function.{SCOPE}',
                    'match': name
                },
                {
                    # (expression) -> pattern
                    'name' : 'meta.structure.group.{SCOPE}',
                    'begin': r'\((?=' + in_parens + r'\)\s*(?:->|→))|(?<=\$)\(',
                    'patterns':
                    [
                        {'include': '$self'}
                    ],
                    'end': r'\)'
                },
                {
                    'name' : 'meta.structure.group.{SCOPE}',
                    'begin': r'\(',
                    'patterns':
                    [
                        {'include': '#pattern'}
                    ],
                    'end': r'\)'
                },
                {
                    'name' : 'meta.structure.list.{SCOPE}',
                    'begin': r'\[',
                    'patterns':
                    [
                        {'include': '#pattern'}
                    ],
                    'end': r'\]'
                },
                {
                    'name' : 'meta.structure.dictionary.{SCOPE}',
                    'begin': r'\{',
                    'patterns':
                    [
                        {'include': '#pattern'}
                    ],
                    'end': r'\}'
                },
                {'include': '#operators'}
            ]
        },

#-- CONSTANTS -----------------------------------------------------------------#
        'constants':
        {
            'patterns':
            [
                {
                    'name' : 'constant.language.word_like.{SCOPE}',
                    'match': word_start + r'(None|True|False|Ellipsis|NotImplemented|TYPE_CHECKING)\b'
                },
                {
                    'name' : 'constant.language.symbol_like.{SCOPE}',
                    'match': r'(?<=\W|^)\.\.\.(?=\W|$)'
                }
            ]
        },

#-- BUILTINS ------------------------------------------------------------------#
        # TODO: rearrange -> what is builtin function and what is builtin type?
        'builtin_functions':
        {
            'name' : 'support.function.builtin.{SCOPE}',
            'match':
            (
                r'(?<!(?<!\.)\.)\b('
                r'__((lazy_)?import|build_class)__|abs|all|any|ascii|bin|callable|(py_)?chr|compile|delattr|'
                r'dir|divmod|eval|exec|format|getattr|globals|hasattr|hash|vars|'
                r'help|(py_)?hex|id|(py_)?input|(py_)?isinstance|(py_)?issubclass|a?iter|len|locals|'
                r'(py_)?min|a?next|(py_)?oct|ord|(py_)?pow|(py_)?print|(py_)?repr|(py_)?round|setattr|sorted|(py_)?sum|(py_)?max|'
                r'reduce|takewhile|dropwhile|tee|makedata|consume|py_raw_input|py_xrange|'
                r'addpattern|recursive_generator|memoize|fmap|_namedtuple_of|collectby|derive_data_methods|'
                r'(py_)?breakpoint|override|ident|call|safe_call|all_equal|mapreduce|prepattern|datamaker|reveal_type|reveal_locals'
                r')\b'
            )
        },
        'builtin_types':
        {
            'name' : 'support.type.{SCOPE}',
            'match':
            (
                r'(?<!(?<!\.)\.)\b('
                r'bool|bytearray|(py_)?bytes|classmethod|complex|(py_)?dict|(py_)?range|tuple|(py_)?open|'
                r'(py_)?enumerate|float|frozenset|(py_)?int|list|memoryview|(py_)?object|'
                r'property|(py_)?reversed|set|slice|staticmethod|(py_)?str|(py_)?super|type|'
                r'(py_)?map|(py_)?zip|(process|thread|async)_map|count|starmap|zip_longest|'
                r'multi_enumerate|cartesian_product|reiterable|scan|iterate|unfold|groupsof|Expected|'
                r'flip|const|lift(_apart)?|flatten|(py_)?filter|multiset|frozendict|sentinel|cycle|windowsof|and_then(_await)?|TYPE_CHECKING'
                r')\b'
            )
        },

#-- KEYWORDS ------------------------------------------------------------------#
        # ALL ARE COMMON

#-- MAGIC STUFFS --------------------------------------------------------------#
        # TODO: rearrange -> what is magic function and what is magic variable?
        'magic_function_names':
        {
            'name' : 'support.function.magic.{SCOPE}',
            'match': r'\b' + magic_function_names
        },


#-- STRING --------------------------------------------------------------------#
        # ALL ARE COMMON

#-- REGEX ---------------------------------------------------------------------#
        # ALL ARE COMMON
    })
