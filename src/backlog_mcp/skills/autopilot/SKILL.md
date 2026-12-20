---
name: autopilot
description: "Carry out an epic from the backlog without supervision: ask every open question before the first change, then work to the end without questions; take ready child tasks in order, claim, implement, verify, commit and close each one, take the safe option at each fork and record it, file off-topic bugs, and finish with a short report that lists those decisions."
---

# Carry out an epic

Use this when the user asks you to do an epic, or a set of tasks, from start to end. The epic and
its child tasks come from the `planning` skill. The task bodies are the agreed definition: the
request, the facts, the constraints and the acceptance criteria.

The work has two phases. Before the first change, you ask the user everything that is unclear.
After that, you work alone to the end and ask nothing.

## Language

Talk to the user in the user's language. Write task titles, bodies and comments in the
project's `preferred_language`; `project_board` returns it. When the project has none, use the
language of its existing tasks.

## 1. Load the context

Read `project_board(project=<absolute local path>)`, every `global_memory` entry, and the
relevant project notes from `memory_list` and `memory_get`. Call `search` for agreements about
the area of the epic. Read the epic with `task_get`: its body, every comment and its links.
The `contains` links are the child tasks. Read each child with `task_get`.

When the `code_mode` tool is listed, prefer it for these reads: one program reads the board, the
memory entries, the epic and every child, and returns only the fields that you need. Read
`code-mode://guide` first.

## 2. Ask everything before you start

This is the only point where you ask. An epic from the `planning` skill has no open questions,
so a question here shows a gap in the plan. Ask it now; do not start with it open.

Read the epic and every child as the agent that must finish them alone. Collect every question
whose answer changes what you do:

- a requirement or an acceptance criterion that is missing, vague, or open to two readings;
- a choice between approaches that the tasks leave open and that changes the result;
- a contradiction between a task, a comment and a note;
- the limits of the mandate: commit, push, pull request, deploy, deletion of data, the branch;
- access that the work needs and that you do not have.

First try to answer each question from the tasks, the notes, `search` and the code. Ask only
the questions that remain. Ask all of them in one message: number them, and give for each the
options and the option that you would take. Then wait for the answers.

A question that the user leaves without an answer is a fork: section 6 applies to it. When
nothing is unclear, say so in one line and start.

## 3. Record the mandate and the goals

Add a comment on the epic before the first change:

- the mandate, in the user's words: what you may do, for example "implement, commit, no push";
- each question from section 2 with the user's answer;
- the goals: the child tasks to close and the acceptance criteria of the epic;
- the branch you work on;
- that from here on you work without questions, by the rules of section 6.

Claim the epic with `task_claim(task=<epic>, expected=<current>, assigned=<principal>:<marker>)`.
Keep the same marker for the whole epic.

## 4. Take the next task

Take the ready child with the highest priority: open, unassigned, and every `depends_on` target
closed. Skip a task that another agent holds; never take over active work. When no child is
ready, go to section 8.

## 5. Do one task

1. Read the task with `task_get` again, including comments added since your last read.
2. Claim it through `task_claim`. On a conflict, read it again and take another task.
3. Set `doing` with `task_update`. When the task has no acceptance criteria in the body or the
   comments, write them in a comment now. Explain for each criterion why it proves the task is
   done: name the request, the decision or the fact that it comes from.
4. For a change that touches more than one place, write the plan as a comment: what you will
   change, in which files, and why. Say what you will not touch.
5. Make the change. Stay inside the task: do not change code that the task does not name, do not
   revert code that you did not write in this task, do not refactor on the way.
6. Verify against each acceptance criterion. Run the project's tests, linters and type checks.
   For a UI change, look at screenshots. A criterion that you cannot check stays open.
7. Commit with one or more focused commits. Do not push and do not open a pull request unless the
   mandate says so. Public text, such as a pull request body, needs the user's approval of the
   exact text: prepare the text, put it in the report, and do not publish it.
8. Add a comment with the result, the changed files, the commit hashes, the verification and the
   known limitations.
9. Read the comments added since step 1. Act on them before you change the status.
10. Set `done` and release the claim with `task_claim(..., assigned=null)`.

A task that asks to consider an option and that you think should not be done is not yours to
decline. Write the reasons in a comment, leave the task open, and continue with other tasks.

## 6. Decide without asking

After the start, do not ask the user anything, and do not stop to wait for an answer. A fork is
a point where the tasks, the notes and the answers from section 2 do not say what to do, and
where the user could want a different result. At a fork, take the safe option and continue.

The safe option:

- stays inside the task and the epic;
- keeps each requirement, acceptance criterion and public interface as it is written;
- can be undone: a local commit can; a push, a deploy, a publication and a deletion of data
  cannot;
- changes less, when two options are equal in the points above.

Sometimes no option is safe:

- each option alters a requirement, an acceptance criterion or a public interface that the task
  does not name;
- the step is outward-facing or hard to reverse, and the mandate does not name it;
- a note or a comment contradicts the task;
- a criterion cannot be met without a change of the task.

Then do not take the step. Do the part of the task that does not depend on it, leave the task
open, and continue with the other ready tasks.

Record each fork in a comment on the task at the moment you decide. Start the comment with
`Decision:` and write:

- the fork and its options;
- the option that you took, and why it is the safe one;
- how to change to the other option later: what to revert, or what the user must allow.

An implementation detail that does not change what the user gets is not a fork. Put it in the
result comment of the task.

A comment or a message from the user during the work is an instruction: act on it. The absence
of an answer never permits an outward-facing step.

## 7. Findings on the way

A bug that is not part of the current task goes into a new task. Trace it first and file it only
when it is confirmed. Write what was done, what happened and what was expected. Tag it `bug`,
link it `related_to` the task where you found it, and do not fix it in this epic.

Save new lasting knowledge from the user as a note at once. See `backlog://guide/memory`.

## 8. Finish the epic

When no child is ready:

1. Read the epic and every child again. Check that each closed child meets its criteria and that
   each open child has a comment that says what it waits for.
2. Run the full test suite on the branch. Check `git status` for changes without a commit.
3. Read the new comments on the epic. When every child is closed, set the epic `done`.
   Otherwise leave it open. Release your claim on the epic.
4. Give the report to the user:
   - the closed tasks with their commits;
   - each `Decision:` that you recorded: the task, the fork, the option that you took, and how
     to change it;
   - each step that you did not take, with what it needs from the user;
   - the bugs that you filed and the limitations.

   Use one or two lines for each item; the details are in the task comments. Do not act on the
   open steps before the user answers.
