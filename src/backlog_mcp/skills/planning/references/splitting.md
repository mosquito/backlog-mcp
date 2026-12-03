# Where to cut work into tasks

## Cut along outcomes, not along layers

"Store the retry count", "read the retry count in the client" and "show the retry count in the
console" are three layers of one outcome. Filed separately, none of them can be verified alone.
File one task, "retry failed uploads three times", and let it touch three files.

Cut when the parts are useful on their own, or when different agents can do them at the same
time.

## Shared contracts come first

When several tasks use the same format, interface or schema, file the contract as its own task.
The other tasks depend on it and stay independent of each other. Do not chain tasks one after
another when no real dependency exists.

## Research is its own task

If nobody knows how to do the work yet, the first task is to find out. Give it an outcome that
can be delivered: "Measure which query makes the list page slow", not "look into performance".
Write the findings in comments. File the tasks that the findings make clear, and link them
`caused_by` the research task.

## Consider is not implement

"Cover what the SDK has" can mean "review each feature". Then each child task closes in one of
two ways: implemented, tested and documented, or declined with the reason written. The user
decides a decline.

## Bugs

File the report, not the guess: what was done, what happened, what was expected, and the error
text. Trace a suspected bug before you file it. When the cause is found, the fix may be several
tasks; the report stays one task.

## Size

If a task cannot be finished in one session, it is too large. If another agent cannot verify a
task, it is too vague. If two tasks always have to be done together, they are one task.

## Keep the plan together

Link every task `part_of` its epic. `task_get` on the epic then lists the whole plan, including
the closed parts.
