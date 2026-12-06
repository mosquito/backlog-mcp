"""Quoted text search: the expression syntax, text folding, matching and BM25 order.

The engines only find candidates: records that contain at least one positive term. This
module checks the whole expression on the candidates and ranks them, so both engines give
the same matches in the same order. `guide/search.md` describes the rules for users.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache

from .db import SearchSyntaxError

#: A term shorter than this does not have a trigram, so no index can find it.
MINIMUM = 3
#: BM25 parameters.
K1 = 1.2
B = 0.75
ELLIPSIS = chr(0x2026)
#: Cyrillic small letters yo and ye: the search treats them as one letter.
YO, YE = chr(0x0451), chr(0x0435)
TOKEN = re.compile(r'\s*(?:("(?:[^"]|"")*")(\*?)|(\()|(\))|([^\s()"]+)|(".*))', re.S)
FILTER = re.compile(r"-?(?:\w+|\{[^}]*\})\s*:")
#: Combining marks after a Latin letter, as NFKD writes them.
LATIN_MARKS = re.compile("(?<=[a-z])[" + chr(0x300) + "-" + chr(0x36F) + "]+")
DIGITS = re.compile(r"\d+")


def invalid(reason: str) -> SearchSyntaxError:
    return SearchSyntaxError(f"Invalid text search expression: {reason}")


def fold(text: str) -> str:
    """Ignore letter case, the accents of Latin letters, and the difference of yo and ye."""
    folded = text.casefold().replace(YO, YE)
    if folded.isascii():
        return folded
    # Remove the marks of Latin letters only. A Cyrillic short i keeps its breve.
    stripped = LATIN_MARKS.sub("", unicodedata.normalize("NFKD", folded))
    return unicodedata.normalize("NFC", stripped)


@lru_cache(maxsize=4096)
def fold_char(character: str) -> str:
    return fold(character)


@dataclass(frozen=True)
class Term:
    """One quoted expression. `number` is set when the text is digits only."""

    text: str
    number: int | None = None


@dataclass(frozen=True)
class And:
    left: Node
    right: Node


@dataclass(frozen=True)
class Or:
    left: Node
    right: Node


@dataclass(frozen=True)
class Not:
    """The left expression, but not the right one."""

    left: Node
    right: Node


type Node = Term | And | Or | Not


def tokens(query: str) -> list[str]:
    """Split the query into quoted expressions, operators and parentheses."""
    found: list[str] = []
    position = 0
    stripped = query.rstrip()
    while position < len(stripped):
        match = TOKEN.match(stripped, position)
        assert match is not None
        quoted, _star, opening, closing, bare, unterminated = match.groups()
        position = match.end()
        if unterminated is not None:
            raise invalid("unterminated quote")
        if quoted is not None:
            # A star after the quotes changes nothing: a quoted text is a substring.
            found.append(quoted)
        elif opening or closing:
            found.append(opening or closing)
        elif bare in ("AND", "OR", "NOT"):
            found.append(bare)
        else:
            raise invalid(unsupported(bare))
    return found


def unsupported(text: str) -> str:
    if text.startswith("NEAR"):
        return "NEAR is not supported"
    if FILTER.match(text):
        return f"column filters are not supported: {text}"
    if text.startswith("^"):
        return "^ is not supported"
    if text == "+":
        return "+ is not supported; put the words in one pair of quotes"
    return f"text outside quotes: {text}"


def term(quoted: str) -> Term:
    text = quoted[1:-1].replace('""', '"')
    if not text:
        raise invalid("empty quotes")
    if DIGITS.fullmatch(text):
        return Term(fold(text), int(text))
    if len(text) < MINIMUM:
        raise invalid(f"a quoted text needs at least {MINIMUM} characters: {quoted}")
    return Term(fold(text))


def parse(query: str) -> Node:
    """Parse a text expression. NOT binds tighter than AND, AND tighter than OR."""
    items = tokens(query)
    position = 0

    def peek() -> str | None:
        return items[position] if position < len(items) else None

    def take() -> str:
        nonlocal position
        token = peek()
        if token is None:
            raise invalid("an operator without an operand")
        position += 1
        return token

    def primary() -> Node:
        nonlocal position
        token = take()
        if token == "(":
            node = either()
            if peek() != ")":
                raise invalid("unbalanced parentheses")
            position += 1
            return node
        if token == ")":
            raise invalid("unbalanced parentheses")
        if token in ("AND", "OR", "NOT"):
            raise invalid(f"{token} needs an operand on its left")
        return term(token)

    def negation() -> Node:
        node = primary()
        while peek() == "NOT":
            take()
            node = Not(node, primary())
        return node

    def conjunction() -> Node:
        node = negation()
        while (token := peek()) is not None and token not in ("OR", ")"):
            if token == "AND":
                take()
            node = And(node, negation())
        return node

    def either() -> Node:
        node = conjunction()
        while peek() == "OR":
            take()
            node = Or(node, conjunction())
        return node

    if not items:
        raise invalid("no quoted text")
    node = either()
    if position != len(items):
        raise invalid("unbalanced parentheses")
    return node


def positive(node: Node) -> list[Term]:
    """The terms of which a matching record contains at least one."""
    match node:
        case Term():
            return [node]
        case Not(left, _):
            return positive(left)
        case And(left, right) | Or(left, right):
            return positive(left) + positive(right)


def words(text: str) -> Node | None:
    """Plain words as an expression: every word of 3 or more characters must match."""
    found = [Term(fold(word)) for word in re.findall(r"\w+", text) if len(word) >= MINIMUM]
    if not found:
        return None
    node: Node = found[0]
    for item in found[1:]:
        node = And(node, item)
    return node


@dataclass
class Document:
    """The searched fields of one candidate, with their weights."""

    id: int
    fields: Sequence[str]
    weights: Sequence[float]
    #: True when a digits-only term is a record number for this kind of record.
    numbered: bool
    changed: float
    folded: list[str] = field(init=False)

    def __post_init__(self) -> None:
        self.folded = [fold(text) for text in self.fields]

    def contains(self, item: Term) -> bool:
        if item.number is not None and self.numbered:
            return item.number == self.id
        return any(item.text in text for text in self.folded)

    def frequency(self, item: Term) -> float:
        if item.number is not None and self.numbered:
            return 1.0 if item.number == self.id else 0.0
        return sum(
            weight * text.count(item.text)
            for weight, text in zip(self.weights, self.folded, strict=True)
        )


def matches(node: Node, document: Document) -> bool:
    match node:
        case Term():
            return document.contains(node)
        case And(left, right):
            return matches(left, document) and matches(right, document)
        case Or(left, right):
            return matches(left, document) or matches(right, document)
        case Not(left, right):
            return matches(left, document) and not matches(right, document)


def rank[T](
    node: Node, candidates: Iterable[T], document: Callable[[T], Document], limit: int
) -> list[T]:
    """Keep the candidates that match; order them by BM25, newest change first on ties."""
    found = [(item, document(item)) for item in candidates]
    found = [(item, doc) for item, doc in found if matches(node, doc)]
    if not found:
        return []
    terms = list(dict.fromkeys(positive(node)))
    lengths = [sum(len(text) for text in doc.folded) for _, doc in found]
    average = sum(lengths) / len(lengths) or 1.0
    count = len(found)
    rarity = {}
    for each in terms:
        containing = sum(1 for _, doc in found if doc.contains(each))
        rarity[each] = math.log(1 + (count - containing + 0.5) / (containing + 0.5))
    scored = []
    for (item, doc), length in zip(found, lengths, strict=True):
        score = 0.0
        norm = K1 * (1 - B + B * length / average)
        for each in terms:
            frequency = doc.frequency(each)
            if frequency:
                score += rarity[each] * frequency * (K1 + 1) / (frequency + norm)
        scored.append((-score, -doc.changed, -doc.id, item))
    scored.sort(key=lambda entry: entry[:3])
    ordered = [entry[3] for entry in scored]
    return ordered if limit < 0 else ordered[:limit]


def snippet(text: str, node: Node, width: int = 60) -> str | None:
    """A part of the text around the first positive term, with the match in brackets."""
    parts: list[str] = []
    origins: list[int] = []
    for index, character in enumerate(text):
        part = fold_char(character)
        parts.append(part)
        origins.extend([index] * len(part))
    folded = "".join(parts)
    best: tuple[int, int] | None = None
    for item in positive(node):
        if item.number is not None:
            continue
        found = folded.find(item.text)
        if found >= 0 and (best is None or found < best[0]):
            best = (found, found + len(item.text))
    if best is None:
        return None
    start, end = origins[best[0]], origins[best[1] - 1] + 1
    left = max(0, start - width // 2)
    right = min(len(text), end + width // 2)
    prefix = ELLIPSIS if left > 0 else ""
    suffix = ELLIPSIS if right < len(text) else ""
    return f"{prefix}{text[left:start]}[{text[start:end]}]{text[end:right]}{suffix}"
