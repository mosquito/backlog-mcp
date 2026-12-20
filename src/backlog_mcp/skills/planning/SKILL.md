---
name: planning
description: "Plan a large feature, an epic or a whole project on the backlog: search for context and notes first, settle open choices with the user, file an epic with child tasks that a different agent can carry out, link real dependencies, set priorities, then review the plan."
---

# Plan an epic on the backlog

Use this when a request is larger than one task: a feature, a component, a migration, an audit
result, or a whole project. The result is an epic task with child tasks. Another agent may carry
them out later with the `autopilot` skill, so write each task for a reader who has only the task.

## Language

Talk to the user in the user's language. Write task titles, bodies and comments in the
project's `preferred_language`; `project_board` returns it. When the project has none, use the
language of its existing tasks.

## 1. Load the context

Read `project_board(project=<absolute local path>)`. Use the returned `full_name` from then on.
Read every `global_memory` entry in full. Then call `memory_list(project=<full_name>)` and read
the relevant entries with `memory_get`.

Call `search` before each decision and for each new question. Write the query as a question in
natural language, and rephrase it when the results are weak. Look for tasks that already cover
part of the work, and for notes with agreements about this area. Update an existing task instead
of filing a duplicate. Use code and documentation for current technical facts.

## 2. Find the shape of the work

- A feature or an audit result is one epic.
- A system with several components gets one epic for each component.
- A whole project is a set of epics. File the epics first, then the tasks of each epic.

Keep the user's words. Write down what the user asked for, what the user decided, and what the
code shows. Keep your own ideas out of the epic and the tasks.

## 3. Settle open choices before filing

When the approach is not decided, list the options with the criteria that separate them. Put
them in the chat, or in a comment on the epic when the epic exists. Wait for the user's
decision. Record each decision as a comment: `User decision (YYYY-MM-DD): «quote»`.

Ask only for decisions that change the plan. Look in notes and code before you ask.

The plan must leave no open question. The `autopilot` skill works without questions after its
start, so a question that the executor would meet is a question for you to settle now. For each
task, check the points that an executor cannot decide alone: a vague requirement, a choice
between approaches, a contradiction with a note, and the limits of the mandate.

## 4. File the epic

Call `task_add` with the tag `epic` and a title that starts with `Epic:`. The body holds:

- the request, in the user's words;
- the goal: the outcome that is true when the epic is done;
- the agreed scope and what is out of scope;
- the mandate: plan only, or plan and carry out;
- the acceptance criteria: the checks that prove the goal is reached;
- the closing rule for child tasks, when the epic asks to consider options: a child closes as
  implemented and verified, or as declined with the reason written by the user's decision.

Write the acceptance criteria when you file the task, in the body or in the first comment.
Derive them from the user's request and decisions, so that another agent can check each one.
When you review a task that has no criteria, write them in a comment and explain why each
criterion proves the task is done.

## 5. File the child tasks

Cut along outcomes, not along layers. See `references/splitting.md`.

Each child task body holds the request, the verified facts with file paths and line numbers, the
constraints and the notes that apply (`note #id`). The acceptance criteria go into the body or
into the first comment. The body does not hold
hypotheses or the agent's proposals. A future executor must understand the goal and know when
the task is done without the chat.

Then link the tasks:

- `task_link(child, "part_of", epic)` for every child. A sub-epic is `part_of` its epic.
- `task_link(later, "depends_on", earlier)` only for a real dependency. When several tasks share
  a contract, file the contract first and let the other tasks depend on it. Tasks without a
  dependency between them stay parallel.
- `related_to` for context in another epic. Say why in a comment.

Set a priority on every task. Use `high` for the work that unblocks the rest, `low` for work that
can wait. A plan where every task is `high` says nothing about order.

When the `code_mode` tool is listed, prefer it here: one program files the child tasks, links
them and returns their ids. Read `code-mode://guide` first.

## 6. Plan each task when asked

When the user asks for detailed plans, start one subagent for each task. Each subagent reads the
task and the code, estimates the size of the change, and writes the plan as a comment on that
task. The plan is a proposal; the task body does not change.

## 7. Review the plan

Read the epic and every child again with `task_get`; one `code_mode` program can read them
all when that tool is listed. Look for contradictions, inaccurate facts,
missing or false dependencies, and tasks that are already done or outdated. Write each finding as
a comment. Check that no task leaves a question open; settle each one with the user as in
section 3.

When a disputed task is resolved, file a new task with a clean body, link the old task
`related_to` the new one, comment `Replaced by #<new>` on the old task, and close it as
`cancelled` with `task_update`. Read new comments before each status change.

## 8. Keep what the user taught you

Save new lasting knowledge from the user at once: constraints, preferences, corrections, reasons
for decisions. Search first and update the existing note. Do not save the plan itself, guesses or
code snapshots. See `backlog://guide/memory`.

## 9. Report

Give a short report: the epic id and title, the child ids in the expected order, the tasks that
are ready now. A finished plan has no open questions. When one remains, name it and the task
that it blocks, and say that the epic is not ready for the `autopilot` skill. Do not start the
implementation unless the mandate says so. For execution, use the `autopilot` skill.
