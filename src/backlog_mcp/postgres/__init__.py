"""Translate the shared text-search syntax to a PostgreSQL tsquery."""

import re

TOKEN = re.compile(r'\s*("(?:[^"]|"")*"\*?|AND\b|OR\b|NOT\b|[()])')
PRECEDENCE = {"OR": 1, "AND": 2, "NOT": 3, "implicit": 4}


def match_query(query: str) -> str:
    """Support quoted phrases, prefixes, Boolean operators and parentheses.

    Reject SQLite-only expressions rather than silently broadening their matches.
    Values still reach PostgreSQL as bound parameters, never SQL fragments.
    """
    tokens: list[str] = []
    position = 0
    while position < len(query.rstrip()):
        token = TOKEN.match(query, position)
        if token is None:
            raise ValueError(
                "Invalid PostgreSQL text search expression: use quoted phrases, prefixes, "
                "AND, OR, NOT and parentheses; FTS5 column filters, NEAR and anchors need SQLite"
            )
        tokens.append(token[1])
        position = token.end()
    position = 0

    def expression(minimum: int = 0, depth: int = 0) -> str | None:
        nonlocal position
        if position == len(tokens) or depth > 64:
            raise ValueError("Invalid PostgreSQL text search expression")
        token = tokens[position]
        position += 1
        if token == "(":
            left = expression(depth=depth + 1)
            if position == len(tokens) or tokens[position] != ")":
                raise ValueError("Invalid PostgreSQL text search expression")
            position += 1
        elif token.startswith('"'):
            terms = [f"'{word}'" for word in re.findall(r"\w+", token)]
            if terms and token.endswith("*"):
                terms[-1] += ":*"
            left = "(" + " <-> ".join(terms) + ")" if terms else None
        else:
            raise ValueError("Invalid PostgreSQL text search expression")
        while position < len(tokens) and tokens[position] != ")":
            operator = tokens[position]
            implicit = operator == "(" or operator.startswith('"')
            if implicit:
                operator = "implicit"
            precedence = PRECEDENCE[operator]
            if precedence < minimum:
                break
            if not implicit:
                position += 1
            right = expression(precedence + 1, depth + 1)
            if operator == "OR":
                left = f"({left} | {right})" if left and right else left or right
            elif operator == "NOT":
                left = f"({left} & !{right})" if left and right else left
            else:
                left = f"({left} & {right})" if left and right else None
        return left

    result = expression()
    if position != len(tokens):
        raise ValueError("Invalid PostgreSQL text search expression")
    return result or ""
