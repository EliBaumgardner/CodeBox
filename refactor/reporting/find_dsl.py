"""Condition DSL parsing and evaluation for refactor.find."""

import operator
import re

from ..workspace import Refusal

ALIASES = {"n": "numlines", "d": "distance", "dist": "distance"}

OPERATORS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le,
             "==": operator.eq, "=": operator.eq, "!=": operator.ne,
             "has": lambda held, value: value in held}

COMPARISON = re.compile(r"^([A-Za-z_]\w*)\s*(>=|<=|==|!=|>|<|=|\bhas\b)\s*([^\s<>=!]\S*)$")
BARE_VALUE = re.compile(r"^[A-Za-z_][\w:]*(?:<[^\s<>]*>)?[\*&]*$")
JOINERS = ("and", "or")


class Comparison:
    """One comparison a subject must satisfy, bound to the field reader that answers it."""

    def __init__(self, field, symbol, value, read_field):
        self.field = field
        self.symbol = symbol
        self.value = value
        self.read_field = read_field


class Condition:
    """Comparisons joined by and within a group, and groups joined by or."""

    def __init__(self, groups):
        self.groups = groups
        self.fields = {}
        for group in groups:
            for term in group:
                self.fields.setdefault(term.field, term.read_field)


def read_value(written):
    """A written value as the number it spells, or as the text itself when it spells none."""
    try:
        return int(written)
    except ValueError:
        pass
    try:
        return float(written)
    except ValueError:
        return written


def take_comparison(kind, tokens):
    """The comparison the leading tokens spell and the tokens left over."""
    if not tokens:
        return None, tokens
    for count in range(min(len(tokens), 3), 0, -1):
        written = COMPARISON.match(" ".join(tokens[:count]))
        if written is None:
            continue
        field = ALIASES.get(written.group(1).lower(), written.group(1).lower())
        if field not in kind.fields:
            raise Refusal("a %s has no field named %s - it answers %s"
                          % (kind.noun[:-1], written.group(1),
                             ", ".join(sorted(kind.fields))))
        return Comparison(field, written.group(2), read_value(written.group(3)),
                          kind.fields[field]), tokens[count:]
    if not BARE_VALUE.match(tokens[0]):
        return None, tokens
    field, symbol = kind.bare(tokens[0])
    return Comparison(field, symbol, read_value(tokens[0]), kind.fields[field]), tokens[1:]


def read_condition(kind, tokens):
    """The groups of comparisons the tokens spell, or None when they do not read as a condition."""
    groups, group = [], []
    while True:
        term, tokens = take_comparison(kind, tokens)
        if term is None:
            return None
        group.append(term)
        if not tokens:
            return groups + [group]
        if tokens[0] not in JOINERS:
            return None
        if tokens[0] == "or":
            groups.append(group)
            group = []
        tokens = tokens[1:]
        if not tokens:
            return None


def take_condition(kind, words):
    """The leading words read as one condition, and the words left over for the scope."""
    for count in range(len(words), 0, -1):
        groups = read_condition(kind, " ".join(words[:count]).split())
        if groups is None:
            continue
        return Condition(groups), words[count:]
    raise Refusal("'%s' is no condition - write one as 'numlines > 10', as a return type such as "
                  "'int' or 'const_int&', as a keyword such as 'protected', or as several of "
                  "them joined by and and or, quoted, or the shell reads the > as a redirect "
                  "before the command ever sees it" % " ".join(words[:3]))


def holds(group, row):
    """Whether every comparison of one group is true of a row."""
    for term in group:
        held = term.read_field(row)
        value = term.value
        if term.symbol == "has":
            if not isinstance(held, (list, tuple, set)):
                raise Refusal("%s reads as %r, which is one value rather than a list of words "
                              "to look %r up in" % (term.field, held, value))
        elif isinstance(held, (list, tuple, set)):
            raise Refusal("%s is a list of words - ask it with has, as in '%s has %s'"
                          % (term.field, term.field, value))
        elif isinstance(held, str) != isinstance(value, str):
            raise Refusal("%s reads as %r, which cannot be compared with %r"
                          % (term.field, held, value))
        elif isinstance(held, str):
            held, value = held.replace("_", " "), value.replace("_", " ")
        if not OPERATORS[term.symbol](held, value):
            return False
    return True


def matching(subjects, condition):
    """The subjects some group of the condition holds of, in the order they were collected."""
    kept = []
    for subject in subjects:
        for group in condition.groups:
            if holds(group, subject.row):
                kept.append(subject)
                break
    return kept


def written_condition(condition):
    """The condition as it reads back: every comparison spelt out, the groups joined by or."""
    return " or ".join(" and ".join("%s %s %s" % (term.field, term.symbol, term.value)
                                    for term in group)
                       for group in condition.groups)
