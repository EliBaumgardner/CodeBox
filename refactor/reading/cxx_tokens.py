"""C++ token streaming and maximal repeat scanning without side effects."""

import re

from ..workspace import read
from .cxx_text import KEYWORDS

TOKEN = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|'
                   r'[A-Za-z_]\w*|\d[\w.]*|\S', re.S)

ANCHOR_TOKENS = 8
BOUNDARY = "\x00"
STATEMENT_END = {";", "{", "}"}
STATEMENT_CLOSE = {";", "}"}


class Likeness:
    """What makes two stretches of code the same segment."""

    def __init__(self, spell, distinct):
        self.spell = spell
        self.distinct = distinct


def shape_of(word):
    """A token as its shape alone spells it."""
    if word in KEYWORDS:
        return word
    if word[0].isalpha() or word[0] == "_":
        return "name"
    if word[0].isdigit():
        return "number"
    if word[0] in "\"\'":
        return "text"
    return word


TOKENS = Likeness(lambda word: word, False)
SHAPES = Likeness(shape_of, True)


class TokenStream:
    """Every code token in the scoped files laid end to end as the likeness spells it."""

    def __init__(self, files, likeness):
        self.symbol = [BOUNDARY + "head"]
        self.file = [None]
        self.line = [0]
        self.text = {}
        for index, rel in enumerate(files):
            body = read(rel)
            self.text[rel] = body
            starts, running = [0], 0
            for one in body.split("\n"):
                running += len(one) + 1
                starts.append(running)
            at = 0
            for hit in TOKEN.finditer(body):
                word = hit.group(0)
                if word.startswith(("//", "/*")):
                    continue
                while starts[at + 1] <= hit.start():
                    at += 1
                self.symbol.append(likeness.spell(word))
                self.file.append(rel)
                self.line.append(at + 1)
            self.symbol.append("%s%d" % (BOUNDARY, index))
            self.file.append(None)
            self.line.append(0)
        self.symbol.append(BOUNDARY + "end")
        self.file.append(None)
        self.line.append(0)
        self.opens = [self.line[i - 1] != self.line[i] or self.file[i - 1] != self.file[i]
                      for i in range(len(self.symbol))]
        self.closes = [i + 1 == len(self.symbol) or self.line[i + 1] != self.line[i]
                       or self.file[i + 1] != self.file[i] for i in range(len(self.symbol))]

    def starts_statement(self, positions, offset):
        for start in positions:
            if not self.opens[start + offset]:
                return False
            before = self.symbol[start + offset - 1]
            if before not in STATEMENT_END and not before.startswith(BOUNDARY):
                return False
        return True

    def ends_statement(self, positions, offset):
        if self.symbol[positions[0] + offset] not in STATEMENT_CLOSE:
            return False
        for start in positions:
            if not self.closes[start + offset]:
                return False
        return True

    def balanced_parts(self, first, head, tail):
        orphans = []
        depth = 0
        for offset in range(head, tail + 1):
            word = self.symbol[first + offset]
            if word == "{":
                depth += 1
            elif word == "}":
                if depth == 0:
                    orphans.append(offset)
                else:
                    depth -= 1
        depth = 0
        for offset in range(tail, head - 1, -1):
            word = self.symbol[first + offset]
            if word == "}":
                depth += 1
            elif word == "{":
                if depth == 0:
                    orphans.append(offset)
                else:
                    depth -= 1
        parts, low = [], head
        for cut in sorted(orphans):
            if low <= cut - 1:
                parts.append((low, cut - 1))
            low = cut + 1
        if low <= tail:
            parts.append((low, tail))
        return parts

    def whole_statement_tokens(self, positions, head, tail):
        best = None
        for low, high in self.balanced_parts(positions[0], head, tail):
            while low <= high and not self.starts_statement(positions, low):
                low += 1
            while low <= high and not self.ends_statement(positions, high):
                high -= 1
            if low > high:
                continue
            found = (low, high)
            if self.balanced_parts(positions[0], low, high) != [found]:
                found = self.whole_statement_tokens(positions, low, high)
            if found is None:
                continue
            if best is None or found[1] - found[0] > best[1] - best[0]:
                best = found
        return best


def maximal_repeats(stream):
    """Every run of tokens that occurs more than once and grows no further in every copy at once."""
    symbol = stream.symbol
    buckets = {}
    for start in range(len(symbol) - ANCHOR_TOKENS):
        buckets.setdefault(hash(tuple(symbol[start:start + ANCHOR_TOKENS])), []).append(start)
    found = []
    pending = [(group, 0) for group in buckets.values() if len(group) > 1]
    while pending:
        positions, length = pending.pop()
        while True:
            split = {}
            for start in positions:
                split.setdefault(symbol[start + length], []).append(start)
            if len(split) > 1 or next(iter(split)).startswith(BOUNDARY):
                break
            length += 1
        if length >= ANCHOR_TOKENS and len({symbol[start - 1] for start in positions}) > 1:
            found.append((sorted(positions), length))
        if len(split) > 1:
            for word, group in split.items():
                if len(group) > 1 and not word.startswith(BOUNDARY):
                    pending.append((group, length + 1))
    return found


def separate_copies(stream, positions, length):
    """The copies of a run that stand for a repetition rather than periodic overlap."""
    run = stream.symbol[positions[0]:positions[0] + length]
    for period in range(1, length // 2 + 1):
        if run[period:] == run[:-period]:
            return []
    kept, edge = [], -1
    for start in positions:
        if start >= edge:
            kept.append(start)
            edge = start + length
    return kept
