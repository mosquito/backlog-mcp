---
name: autopilot
description: "Carry out an epic from the backlog without supervision: record the mandate and goals, take ready child tasks in order, claim, implement, verify, commit and close each one, file off-topic bugs, stop only for decisions that belong to the user, and finish with a short report."
---

# Carry out an epic

Use this when the user asks you to do an epic, or a set of tasks, from start to end. The epic and
its child tasks come from the `planning` skill. The task bodies are the agreed definition: the
request, the facts, the constraints and the acceptance criteria.

## 1. Load the context

Read `project_board(project=<absolute local path>)`, every `global_memory` entry, and the
relevant project notes from `memory_list` and `memory_get`. Call `search` for agreements about
the area of the epic. Read the epic with `task_get`: its body, every comment and its links.
The `contains` links are the child tasks. Read each child with `task_get`.

## 2. Record the mandate and the goals

Add a comment on the epic before the first change:

- the mandate, in the user's words: what you may do, for example "implement, commit, no push";
- the goals: the child tasks to close and the acceptance criteria of the epic;
- the branch you work on;
- the stop conditions from section 5.

Claim the epic with `task_claim(task=<epic>, expected=<current>, assigned=<principal>:<marker>)`.
Keep the same marker for the whole epic.

## 3. Take the next task

Take the ready child with the highest priority: open, unassigned, and every `depends_on` target
closed. Skip a task that another agent holds; never take over active work. When no child is
ready, go to section 6.

## 4. Do one task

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
   exact text.
8. Add a comment with the result, the changed files, the commit hashes, the verification and the
   known limitations.
9. Read the comments added since step 1. Act on them before you change the status.
10. Set `done` and release the claim with `task_claim(..., assigned=null)`.

A task that asks to consider an option and that you think should not be done is not yours to
decline. Write the reasons in a comment, leave the task open, and continue with other tasks.

## 5. Decide or stop

Make ordinary decisions inside the agreed scope yourself, and record each one in a comment on
the task. Stop work on a task, write the question as a comment, and continue with other ready
tasks when:

- the work grows past the task or the epic;
- the change would alter a requirement, an acceptance criterion or a public interface that the
  task does not name;
- the next step is outward-facing or hard to reverse: push, deploy, publish, delete data;
- a note or a comment contradicts the task;
- a criterion cannot be met without changing the task.

A question is not consent. Silence is not consent. Wait for the user's answer before you act on
the question.

## 6. Findings on the way

A bug that is not part of the current task goes into a new task. Trace it first and file it only
when it is confirmed. Write what was done, what happened and what was expected. Tag it `bug`,
link it `related_to` the task where you found it, and do not fix it in this epic.

Save new lasting knowledge from the user as a note at once. See `backlog://guide/memory`.

## 7. Finish the epic

When no child is ready:

1. Read the epic and every child again. Check that each closed child meets its criteria and that
   each open child has a comment that says what it waits for.
2. Run the full test suite on the branch. Check `git status` for changes without a commit.
3. Read the new comments on the epic. When every child is closed, set the epic `done`.
   Otherwise leave it open. Release your claim on the epic.
4. Give a short report: the closed tasks with their commits, the open tasks with their open
   question, the bugs you filed, and the limitations. Keep it to a few lines; the details are in
   the task comments.
