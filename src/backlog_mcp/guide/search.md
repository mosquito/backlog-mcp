# Search

Without double quotes, search uses vectors to find related meanings only.
Quoted expressions alone search text only. Add unquoted words to search both:
text search receives only the quoted expressions; vector search receives the whole query
with double quotes removed. Mixed results show text matches first, then vector matches,
without duplicates. Quoted expressions in a mixed query are combined with AND.

## Result pages

The result is one page: `items` holds the matches of all content types in one ranked list,
and `kind` in each item is `task`, `memory`, `comment` or `project`. Text matches come first,
then semantic matches, the best score first. When `nextCursor` is a string, send it as
`cursor` with the same arguments to read the next page.

A match is compact: `snippet` holds the matched text of a text match, or the start of the
body, and `body` is null. Read the record with `task_get` or `memory_get` when you need all of
it. Set `full` to true only when you need the complete body of every match.

A `comment` match can be an entry of the task history: `record` is `comment`, `status` or
`move`.

## Multiple formulations

`query` requires a list of 1–5 strings, even for one formulation. Use 2–5 short rephrasings of the
same intent, for example in both languages, to improve recall:

```json
{"query": ["recover account access", "восстановить доступ к аккаунту"], "kinds": ["tasks", "memory"]}
```

One formulation uses cosine ranking. Multiple semantic formulations
use equal-weight reciprocal rank fusion (RRF, k=60). Each record appears once;
`limit` applies after fusion. The response echoes the formulations in `queries`.
Semantic `score` is cosine similarity for one formulation and an RRF sum for a
multi-formulation request. `min_score` filters cosine matches before fusion.

Quote rules apply separately to each formulation. Text matches remain first with
`match: "fts"` and no score; they do not enter semantic RRF. Semantic results use
`match: "semantic"`. Exact matches are deduplicated across formulations in input order.

Vector search represents each record by its full text, heading, and body paragraphs.
Short paragraphs remain separate. The record's cosine score is its best passage
score. Results remain records, not separate passages.

## Query syntax

A quoted expression finds records where one field contains the quoted text. The text may
start, end or stand inside a word: `"auth"` finds auth, OAuth and authorization.

| Query | Finds |
| --- | --- |
| `token` | Related meanings, using vector similarity. |
| `"token" reset "production"` | Text: token AND production; vector: token reset production |
| `"token"` | Records with the text token in a field: token, tokens, tokenizer. |
| `"TOKEN"` | The same records: letter case is ignored, also in Cyrillic. |
| `"cafe"` | Café too: accents are ignored, and ё is the same as е. |
| `"refresh token"` | The text refresh token, with the space, in this order. |
| `"token" "refresh"` | Both texts, in the same field or in different fields. |
| `"token" AND "refresh"` | Both texts, like the previous example. |
| `"token" OR "password"` | Either text, or both. |
| `"token" NOT "legacy"` | The text token, excluding records with legacy. |
| `("token" OR "password") AND "reset"` | Either token or password, and also reset. |
| `"vm-3.internal"` | The exact text, punctuation included. `%` and `_` are plain characters. |
| `"say ""hello"" now"` | The text say "hello" now. Double an inner quote to escape it. |
| `"token"*` | The same as `"token"`: a star after the quotes changes nothing. |
| `"123"` | Task #123: in tasks, digits alone in quotes are a task number. |
| `"123" OR "122"` | Tasks #123 and #122. |

**Fields:** Tasks and Memory search `title`, `body` and `tags`; Comments search `body`;
Projects search `slug`, `name` and `description`.

**Rules:** Each quoted text has at least 3 characters; a task number in quotes may be shorter.
In memory, comments and projects, digits in quotes are text, like any other quoted text. Use uppercase `AND`, `OR` and `NOT`;
`NOT` excludes, so it needs a quoted expression on its left, as in `"a" NOT "b"`. `NOT` binds
tighter than `AND`, and `AND` tighter than `OR`; quoted expressions side by side are joined
with `AND`. Use parentheses to make grouping explicit.

**Order:** Text matches are ranked by BM25: a text that occurs more often, in a shorter
record, and in the title rather than the tags or the body ranks higher. A text that few
records contain weighs more. Records with the same score are in order of the last change,
newest first.

**Not supported:** `NEAR`, `^`, column filters such as `title:"token"`, and `+`. Use a
quoted phrase instead of `+`, and the Tag filter instead of a filter on tags. An invalid
expression gives an error that starts with `Invalid text search expression`.

**Filters:** Use the Tag filter (`tag` in MCP) for an exact tag, such as `web-ui`.
Choose content types with `kinds`, task statuses with `status`, and scope with `project`,
`all_projects`, `computer`, or `all_computers`. `limit` is 1–200 results in one page.
`min_score` is -1–1 and filters semantic matches only; it never filters text matches.
