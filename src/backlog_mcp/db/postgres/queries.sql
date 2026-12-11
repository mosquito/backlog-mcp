-- name: bump_revision()$
-- The writer increments the change counter in its own transaction.
-- The result tells this node its own increment apart from those of other nodes.
UPDATE backlog_revision SET value = value + 1 WHERE id = 1 RETURNING value;

-- name: revision()$
SELECT value FROM backlog_revision WHERE id = 1;

-- name: register_principal(identity, handle, name)!
INSERT INTO principals(identity, handle, name) VALUES (:identity, :handle, :name)
ON CONFLICT(identity) DO UPDATE SET name = excluded.name
WHERE principals.kind = 'user' AND principals.name != excluded.name;

-- name: claim_task(task_id, expected, assigned, now, principal, computer)!
UPDATE tasks SET assigned = :assigned, updated_at = :now,
    updated_principal = :principal, updated_computer = :computer
WHERE id = :task_id AND assigned IS NOT DISTINCT FROM :expected;

-- name: assigned_tasks(principal, prefix, pattern, limit, offset)
-- Retain case-sensitive principal and marker matching.
SELECT t.*, u.handle || '/' || p.slug AS project
FROM tasks t JOIN projects p ON p.id = t.project_id
JOIN principals u ON u.identity = p.owner
WHERE t.assigned LIKE :pattern ESCAPE '\'
AND substr(t.assigned, 1, length(:prefix)) = :prefix
AND EXISTS (SELECT 1 FROM project_access m
            WHERE m.project_id = t.project_id AND m.principal = :principal)
ORDER BY lower(t.assigned), t.id LIMIT NULLIF(:limit, -1) OFFSET :offset;

-- name: count_assigned(principal, prefix, pattern)^
SELECT COUNT(*) FROM tasks t
WHERE t.assigned LIKE :pattern ESCAPE '\'
AND substr(t.assigned, 1, length(:prefix)) = :prefix
AND EXISTS (SELECT 1 FROM project_access m
            WHERE m.project_id = t.project_id AND m.principal = :principal);

-- name: task_links(task_id, principal)
SELECT t.id AS task, u.handle || '/' || p.slug AS project,
       l.relation, t.title, t.status, l.reason
FROM task_links l JOIN tasks t ON t.id = l.target_id
JOIN projects p ON p.id = t.project_id JOIN principals u ON u.identity = p.owner
JOIN tasks source ON source.id = l.task_id
WHERE l.task_id = :task_id
AND EXISTS (SELECT 1 FROM project_access m
            WHERE m.project_id = p.id AND m.principal = :principal)
AND EXISTS (SELECT 1 FROM project_access m
            WHERE m.project_id = source.project_id AND m.principal = :principal)
ORDER BY l.relation, l.target_id;

-- name: link_pair(task_id, target_id, relation, inverse)
SELECT * FROM task_links
WHERE (task_id = :task_id AND target_id = :target_id AND relation = :relation)
   OR (task_id = :target_id AND target_id = :task_id AND relation = :inverse);

-- name: link_cycle(source, target, relation)^
WITH RECURSIVE reachable(id) AS (
    SELECT CAST(:target AS bigint)
    UNION
    SELECT l.target_id FROM task_links l JOIN reachable r ON l.task_id = r.id
    WHERE l.relation = :relation
)
SELECT id FROM reachable WHERE id = :source LIMIT 1;

-- name: link_tasks(task_id, target_id, relation, inverse, reason, now, principal, computer)!
INSERT INTO task_links (
    task_id, target_id, relation, reason, created_at, updated_at,
    created_principal, created_computer, updated_principal, updated_computer
) VALUES
    (:task_id, :target_id, :relation, :reason, :now, :now,
     :principal, :computer, :principal, :computer),
    (:target_id, :task_id, :inverse, :reason, :now, :now,
     :principal, :computer, :principal, :computer)
ON CONFLICT(task_id, relation, target_id) DO UPDATE SET
    reason = excluded.reason, updated_at = excluded.updated_at,
    updated_principal = excluded.updated_principal, updated_computer = excluded.updated_computer;

-- name: unlink_tasks(task_id, target_id, relation, inverse)!
DELETE FROM task_links
WHERE (task_id = :task_id AND target_id = :target_id AND relation = :relation)
   OR (task_id = :target_id AND target_id = :task_id AND relation = :inverse);

-- name: touch_link_tasks(task_id, target_id, now, principal, computer)!
UPDATE tasks SET updated_at = :now, updated_principal = :principal, updated_computer = :computer
WHERE id IN (:task_id, :target_id);

-- name: membership(project_id, principal)^
-- The highest role of the person over every way of access (direct and through groups).
SELECT role FROM project_access WHERE project_id = :project_id AND principal = :principal
ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'editor' THEN 1 ELSE 2 END LIMIT 1;

-- name: members(project_id)
SELECT m.principal, p.name, p.handle, p.kind, m.role FROM project_members m
JOIN principals p ON p.identity = m.principal
WHERE m.project_id = :project_id ORDER BY m.role, m.principal;

-- name: save_member(project_id, principal, role)!
INSERT INTO project_members(project_id, principal, role) VALUES (:project_id, :principal, :role)
ON CONFLICT(project_id, principal) DO UPDATE SET role = excluded.role;

-- name: principal(identity)^
SELECT identity, name FROM principals WHERE identity = :identity;

-- name: add_project(slug, name, description, preferred_language, created_at, updated_at, owner, created_principal, created_computer, updated_principal, updated_computer)$
INSERT INTO projects (
    slug, name, description, preferred_language, created_at, updated_at, owner,
    created_principal, created_computer, updated_principal, updated_computer
) VALUES (
    :slug, :name, :description, :preferred_language, :created_at, :updated_at, :owner,
    :created_principal, :created_computer, :updated_principal, :updated_computer
) RETURNING id;

-- name: add_task(project_id, title, body, status, priority, tags, created_at, updated_at, closed_at, created_principal, created_computer, updated_principal, updated_computer)$
INSERT INTO tasks (
    project_id, title, body, status, priority, tags, created_at, updated_at, closed_at,
    created_principal, created_computer, updated_principal, updated_computer
) VALUES (
    :project_id, :title, :body, :status, :priority, :tags, :created_at, :updated_at,
    :closed_at, :created_principal, :created_computer, :updated_principal, :updated_computer
) RETURNING id;

-- name: add_note(project_id, title, body, tags, shared, global_scope, created_at, updated_at, created_principal, created_computer, updated_principal, updated_computer)$
INSERT INTO notes (
    project_id, title, body, tags, shared, global_scope, created_at, updated_at, created_principal,
    created_computer, updated_principal, updated_computer
) VALUES (
    :project_id, :title, :body, :tags, :shared, :global_scope, :created_at, :updated_at,
    :created_principal, :created_computer, :updated_principal, :updated_computer
) RETURNING id;

-- name: add_comment(task_id, body, created_at, principal, computer)$
INSERT INTO task_comments (
    task_id, body, created_at, principal, computer
) VALUES (
    :task_id, :body, :created_at, :principal, :computer
) RETURNING id;

-- name: project_roots(ids, principal)
SELECT project_id, computer, root FROM project_roots
WHERE project_id IN (SELECT CAST(value AS bigint) FROM jsonb_array_elements_text(CAST(:ids AS jsonb))) AND principal = :principal
ORDER BY computer, root;

-- name: member_roots(project_id)
SELECT r.principal, r.computer, r.root FROM project_roots r
WHERE r.project_id = :project_id AND EXISTS (SELECT 1 FROM project_access m
    WHERE m.project_id = r.project_id AND m.principal = r.principal)
ORDER BY r.principal, r.computer, r.root;

-- name: project(project_id, principal)^
SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS total_tasks,
(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status IN ('todo', 'doing',
    'blocked')) AS open_tasks FROM projects p WHERE p.id = :project_id AND EXISTS (SELECT 1 FROM
    project_access m WHERE m.project_id = p.id AND m.principal = :principal);

-- name: project_by_slug(slug, handle, principal)
SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS total_tasks,
(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status IN ('todo', 'doing',
    'blocked')) AS open_tasks FROM projects p JOIN principals u ON u.identity = p.owner
WHERE p.slug = :slug AND (CAST(:handle AS text) IS NULL OR u.handle = :handle) AND EXISTS (SELECT 1 FROM
    project_access m WHERE m.project_id = p.id AND m.principal = :principal);

-- name: project_by_root(computer, root, principal)^
SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS total_tasks,
(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status IN ('todo', 'doing',
    'blocked')) AS open_tasks FROM projects p JOIN project_roots r ON r.project_id = p.id
WHERE r.computer = :computer AND r.root = :root AND r.principal = :principal AND EXISTS (SELECT 1
    FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal);

-- name: projects_for_paths(computer, paths, principal)
SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS total_tasks,
(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status IN ('todo', 'doing',
    'blocked')) AS open_tasks FROM projects p JOIN project_roots r ON r.project_id = p.id
WHERE r.computer = :computer AND r.root != '' AND r.root IN (SELECT value FROM jsonb_array_elements_text(CAST(:paths AS jsonb)))
AND r.principal = :principal AND EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id
    AND m.principal = :principal);

-- name: projects(principal, archived, computer)
SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS total_tasks,
(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status IN ('todo', 'doing',
    'blocked')) AS open_tasks FROM projects p WHERE EXISTS (SELECT 1 FROM project_access m WHERE
    m.project_id = p.id AND m.principal = :principal) AND (:archived OR p.archived = 0)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer)) ORDER BY
    p.archived, p.slug;

-- name: computers(principal)
SELECT DISTINCT r.computer FROM project_roots r JOIN projects p ON p.id = r.project_id
WHERE r.principal = :principal AND EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id
    AND m.principal = :principal) ORDER BY r.computer;

-- name: owned_slugs(principal)
SELECT slug FROM projects WHERE owner = :principal;

-- name: add_root(project_id, principal, computer, root)!
INSERT INTO project_roots (project_id, principal, computer, root) VALUES (:project_id, :principal,
    :computer, :root);

-- name: existing_root(project_id, principal, computer, root)^
SELECT project_id FROM project_roots WHERE project_id = :project_id AND principal = :principal AND
    computer = :computer AND root = :root;

-- name: project_contents(project_id)^
SELECT (SELECT COUNT(*) FROM tasks WHERE project_id = :project_id) AS tasks,
(SELECT COUNT(*) FROM notes WHERE project_id = :project_id) AS notes,
(SELECT COUNT(*) FROM notes WHERE project_id = :project_id AND shared = 1) AS shared_notes;

-- name: delete_project_tasks(project_id)!
DELETE FROM tasks WHERE project_id = :project_id;

-- name: delete_project_notes(project_id)!
DELETE FROM notes WHERE project_id = :project_id;

-- name: delete_project_project_roots(project_id)!
DELETE FROM project_roots WHERE project_id = :project_id;

-- name: delete_project(project_id)!
DELETE FROM projects WHERE id = :project_id;

-- name: update_project(changes, project_id)!
UPDATE projects SET name = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'name') THEN name ELSE
    CAST(CAST(:changes AS jsonb) ->> 'name' AS text) END,
    description = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'description') THEN description ELSE
    CAST(CAST(:changes AS jsonb) ->> 'description' AS text) END,
    archived = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'archived') THEN archived ELSE
    CAST(CAST(:changes AS jsonb) ->> 'archived' AS integer) END,
    slug = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'slug') THEN slug ELSE CAST(CAST(:changes AS jsonb) ->> 'slug' AS text) END,
    preferred_language = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'preferred_language') THEN
    preferred_language ELSE CAST(CAST(:changes AS jsonb) ->> 'preferred_language' AS text) END,
    updated_principal = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_principal') THEN
    updated_principal ELSE CAST(CAST(:changes AS jsonb) ->> 'updated_principal' AS text) END,
    updated_computer = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_computer') THEN
    updated_computer ELSE CAST(CAST(:changes AS jsonb) ->> 'updated_computer' AS text) END,
    updated_at = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_at') THEN updated_at ELSE
    CAST(CAST(:changes AS jsonb) ->> 'updated_at' AS double precision) END
WHERE id = :project_id;

-- name: update_task(changes, task_id)!
UPDATE tasks SET title = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'title') THEN title ELSE
    CAST(CAST(:changes AS jsonb) ->> 'title' AS text) END,
    body = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'body') THEN body ELSE CAST(CAST(:changes AS jsonb) ->> 'body' AS text) END,
    status = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'status') THEN status ELSE
    CAST(CAST(:changes AS jsonb) ->> 'status' AS text) END,
    closed_at = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'closed_at') THEN closed_at ELSE
    CAST(CAST(:changes AS jsonb) ->> 'closed_at' AS double precision) END,
    priority = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'priority') THEN priority ELSE
    CAST(CAST(:changes AS jsonb) ->> 'priority' AS integer) END,
    tags = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'tags') THEN tags ELSE CAST(CAST(:changes AS jsonb) ->> 'tags' AS text) END,
    project_id = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'project_id') THEN project_id ELSE
    CAST(CAST(:changes AS jsonb) ->> 'project_id' AS bigint) END,
    updated_principal = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_principal') THEN
    updated_principal ELSE CAST(CAST(:changes AS jsonb) ->> 'updated_principal' AS text) END,
    updated_computer = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_computer') THEN
    updated_computer ELSE CAST(CAST(:changes AS jsonb) ->> 'updated_computer' AS text) END,
    updated_at = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_at') THEN updated_at ELSE
    CAST(CAST(:changes AS jsonb) ->> 'updated_at' AS double precision) END
WHERE id = :task_id;

-- name: update_note(changes, note_id)!
UPDATE notes SET title = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'title') THEN title ELSE
    CAST(CAST(:changes AS jsonb) ->> 'title' AS text) END,
    body = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'body') THEN body ELSE CAST(CAST(:changes AS jsonb) ->> 'body' AS text) END,
    tags = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'tags') THEN tags ELSE CAST(CAST(:changes AS jsonb) ->> 'tags' AS text) END,
    shared = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'shared') THEN shared ELSE
    CAST(CAST(:changes AS jsonb) ->> 'shared' AS integer) END,
    global_scope = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'global_scope') THEN global_scope ELSE
    CAST(CAST(:changes AS jsonb) ->> 'global_scope' AS integer) END,
    project_id = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'project_id') THEN project_id ELSE
    CAST(CAST(:changes AS jsonb) ->> 'project_id' AS bigint) END,
    updated_principal = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_principal') THEN
    updated_principal ELSE CAST(CAST(:changes AS jsonb) ->> 'updated_principal' AS text) END,
    updated_computer = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_computer') THEN
    updated_computer ELSE CAST(CAST(:changes AS jsonb) ->> 'updated_computer' AS text) END,
    updated_at = CASE WHEN NOT (CAST(:changes AS jsonb) ? 'updated_at') THEN updated_at ELSE
    CAST(CAST(:changes AS jsonb) ->> 'updated_at' AS double precision) END
WHERE id = :note_id;

-- name: task(task_id, principal)^
SELECT t.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS project
    FROM tasks t JOIN projects p ON p.id = t.project_id WHERE t.id = :task_id AND EXISTS (SELECT 1
    FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal);

-- name: comment(comment_id, principal)^
SELECT c.id, c.task_id, c.body, c.kind, c.created_at, c.principal, c.computer, t.assigned AS task_assigned, t.project_id, (SELECT handle FROM principals WHERE identity
    = p.owner) || '/' || p.slug AS project FROM task_comments c
JOIN tasks t ON t.id = c.task_id JOIN projects p ON p.id = t.project_id WHERE c.id = :comment_id AND
    EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal);

-- name: count_comments(task_id)^
SELECT COUNT(*) FROM task_comments WHERE task_id = :task_id;

-- name: comments(principal, project_id, computer, statuses, tag, priority, task_id, exclude_deleted, limit)
SELECT c.id, c.task_id, c.body, c.kind, c.created_at, c.principal, c.computer, t.assigned AS task_assigned, t.project_id, (SELECT handle FROM principals WHERE identity
    = p.owner) || '/' || p.slug AS project FROM task_comments c
JOIN tasks t ON t.id = c.task_id JOIN projects p ON p.id = t.project_id WHERE EXISTS (SELECT 1 FROM
    project_access m WHERE m.project_id = p.id AND m.principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR t.project_id = :project_id)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:statuses AS text) IS NULL OR t.status IN (SELECT value FROM jsonb_array_elements_text(CAST(:statuses AS jsonb))))
AND (CAST(:tag AS text) IS NULL OR (',' || t.tags || ',') LIKE :tag)
AND (CAST(:priority AS bigint) IS NULL OR t.priority = :priority)
AND (CAST(:task_id AS bigint) IS NULL OR c.task_id = :task_id)
AND (NOT :exclude_deleted OR t.status != 'deleted') ORDER BY c.created_at, c.id LIMIT NULLIF(:limit, -1);

-- name: tasks(principal, project_id, computer, statuses, tag, priority, ordering, limit, offset)
SELECT t.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS project
    FROM tasks t JOIN projects p ON p.id = t.project_id WHERE EXISTS (SELECT 1 FROM project_access
    m WHERE m.project_id = p.id AND m.principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR t.project_id = :project_id)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:statuses AS text) IS NULL OR t.status IN (SELECT value FROM jsonb_array_elements_text(CAST(:statuses AS jsonb))))
AND (CAST(:tag AS text) IS NULL OR (',' || t.tags || ',') LIKE :tag)
AND (CAST(:priority AS bigint) IS NULL OR t.priority = :priority)
ORDER BY CASE WHEN :ordering = 'backlog' THEN t.priority END,
CASE WHEN :ordering = 'backlog' THEN t.created_at END,
CASE WHEN :ordering = 'backlog' THEN t.id END,
CASE WHEN :ordering = 'recent' THEN t.updated_at END DESC,
CASE WHEN :ordering = 'recent' THEN t.id END DESC LIMIT NULLIF(:limit, -1) OFFSET :offset;

-- name: count_tasks(principal, project_id, computer, statuses, tag, priority)^
SELECT COUNT(*) AS found FROM tasks t JOIN projects p ON p.id = t.project_id WHERE EXISTS (SELECT 1
    FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR t.project_id = :project_id)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:statuses AS text) IS NULL OR t.status IN (SELECT value FROM jsonb_array_elements_text(CAST(:statuses AS jsonb))))
AND (CAST(:tag AS text) IS NULL OR (',' || t.tags || ',') LIKE :tag)
AND (CAST(:priority AS bigint) IS NULL OR t.priority = :priority);

-- name: tags(principal, project_id, computer, statuses, tag, priority)
SELECT t.tags FROM tasks t JOIN projects p ON p.id = t.project_id
WHERE EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id AND m.principal =
    :principal)
AND (CAST(:project_id AS bigint) IS NULL OR t.project_id = :project_id)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:statuses AS text) IS NULL OR t.status IN (SELECT value FROM jsonb_array_elements_text(CAST(:statuses AS jsonb))))
AND (CAST(:tag AS text) IS NULL OR (',' || t.tags || ',') LIKE :tag)
AND (CAST(:priority AS bigint) IS NULL OR t.priority = :priority) AND t.status != 'deleted' AND t.tags != '';

-- name: group_tasks(column, principal, project_id, computer, statuses, tag, priority)
SELECT CASE :column WHEN 'status' THEN t.status WHEN 'priority' THEN CAST(t.priority AS text) END AS key,
COUNT(*) AS found FROM tasks t JOIN projects p ON p.id = t.project_id WHERE EXISTS (SELECT 1 FROM
    project_access m WHERE m.project_id = p.id AND m.principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR t.project_id = :project_id)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:statuses AS text) IS NULL OR t.status IN (SELECT value FROM jsonb_array_elements_text(CAST(:statuses AS jsonb))))
AND (CAST(:tag AS text) IS NULL OR (',' || t.tags || ',') LIKE :tag)
AND (CAST(:priority AS bigint) IS NULL OR t.priority = :priority) GROUP BY key;

-- name: note(note_id, principal)^
SELECT n.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS project
    FROM notes n JOIN projects p ON p.id = n.project_id WHERE n.id = :note_id AND EXISTS (SELECT 1
    FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal)
    AND (n.shared = 1 OR n.created_principal = :principal);

-- name: note_by_title(project_id, title, principal, shared, include_global)^
SELECT n.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS project
    FROM notes n JOIN projects p ON p.id = n.project_id
    WHERE (n.project_id = :project_id OR (:include_global AND n.global_scope = 1)) AND n.title
    = :title AND EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id AND m.principal =
    :principal) AND (n.shared = 1 OR n.created_principal = :principal)
    AND (CAST(:shared AS integer) IS NULL OR n.shared = CAST(:shared AS integer))
    ORDER BY (n.project_id = :project_id) DESC, n.shared, n.updated_at DESC, n.id DESC LIMIT 1;

-- name: append_note(text, suffix, now, principal, computer, note_id)!
UPDATE notes SET body = CASE WHEN body = '' THEN :text ELSE body || :suffix END,
updated_at = :now, updated_principal = :principal, updated_computer = :computer WHERE id = :note_id;

-- name: delete_note(note_id)!
DELETE FROM notes WHERE id = :note_id;

-- name: notes(principal, project_id, computer, shared, tag, limit, offset)
SELECT n.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS project
    FROM notes n JOIN projects p ON p.id = n.project_id WHERE EXISTS (SELECT 1 FROM project_access
    m WHERE m.project_id = p.id AND m.principal = :principal)
AND (n.shared = 1 OR n.created_principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR n.project_id = :project_id OR n.global_scope = 1)
AND (CAST(:computer AS text) IS NULL OR n.global_scope = 1 OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:shared AS integer) IS NULL OR n.shared = CAST(:shared AS integer))
AND (CAST(:tag AS text) IS NULL OR (',' || n.tags || ',') LIKE :tag)
ORDER BY n.global_scope DESC, n.updated_at DESC, n.id DESC
LIMIT NULLIF(:limit, -1) OFFSET :offset;

-- name: count_notes(principal, project_id, computer, shared, tag)^
SELECT COUNT(*) AS found FROM notes n JOIN projects p ON p.id = n.project_id WHERE EXISTS (SELECT 1
    FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal)
AND (n.shared = 1 OR n.created_principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR n.project_id = :project_id OR n.global_scope = 1)
AND (CAST(:computer AS text) IS NULL OR n.global_scope = 1 OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:shared AS integer) IS NULL OR n.shared = CAST(:shared AS integer))
AND (CAST(:tag AS text) IS NULL OR (',' || n.tags || ',') LIKE :tag);

-- name: global_notes(principal)
SELECT n.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS project
FROM notes n JOIN projects p ON p.id = n.project_id
WHERE n.global_scope = 1 AND (n.shared = 1 OR n.created_principal = :principal)
AND EXISTS (SELECT 1 FROM project_access m
    WHERE m.project_id = p.id AND m.principal = :principal)
ORDER BY n.updated_at DESC, n.id DESC;

-- name: linked_tasks(task_id, project_id)
SELECT DISTINCT t.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS
    project FROM tasks t JOIN projects p ON p.id = t.project_id
JOIN task_links l ON l.task_id = t.id JOIN tasks target ON target.id = l.target_id
WHERE target.id = :task_id OR target.project_id = :project_id;

-- name: notification_recipients(project_id)
-- People only: a group is not a recipient, its members are.
SELECT DISTINCT a.principal FROM project_access a
JOIN principals u ON u.identity = a.principal AND u.kind = 'user'
WHERE a.project_id = :project_id;

-- name: board_counts(project_id)^
SELECT COUNT(*) AS total,
       COUNT(*) FILTER (WHERE status IN ('todo', 'doing', 'blocked')) AS open,
       COUNT(*) FILTER (WHERE status IN ('todo', 'doing', 'blocked') AND assigned IS NOT NULL) AS claimed,
       COUNT(*) FILTER (WHERE status IN ('todo', 'doing', 'blocked') AND assigned IS NULL) AS unclaimed,
       COUNT(*) FILTER (WHERE status = 'done') AS done,
       COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled,
       COUNT(*) FILTER (WHERE status = 'deleted') AS deleted
FROM tasks WHERE project_id = :project_id;

-- name: board_blocked_count(project_id, principal)^
SELECT COUNT(*) FROM tasks t
WHERE t.project_id = :project_id AND t.status IN ('todo', 'doing', 'blocked')
AND (t.status = 'blocked' OR EXISTS (
    SELECT 1 FROM task_links l JOIN tasks d ON d.id = l.target_id
    WHERE l.task_id = t.id AND l.relation = 'depends_on'
    AND (d.status NOT IN ('done', 'cancelled', 'deleted')
         OR NOT EXISTS (SELECT 1 FROM project_access m
                        WHERE m.project_id = d.project_id AND m.principal = :principal))
));

-- name: board_ready_count(project_id, principal)^
SELECT COUNT(*) FROM tasks t
WHERE t.project_id = :project_id AND t.assigned IS NULL
AND t.status IN ('todo', 'doing')
AND NOT EXISTS (
    SELECT 1 FROM task_links l JOIN tasks d ON d.id = l.target_id
    WHERE l.task_id = t.id AND l.relation = 'depends_on'
    AND (d.status NOT IN ('done', 'cancelled', 'deleted')
         OR NOT EXISTS (SELECT 1 FROM project_access m
                        WHERE m.project_id = d.project_id AND m.principal = :principal))
);

-- name: board_ready_tasks(project_id, principal)
SELECT t.id, t.title FROM tasks t
WHERE t.project_id = :project_id AND t.assigned IS NULL
AND t.status IN ('todo', 'doing')
AND NOT EXISTS (
    SELECT 1 FROM task_links l JOIN tasks d ON d.id = l.target_id
    WHERE l.task_id = t.id AND l.relation = 'depends_on'
    AND (d.status NOT IN ('done', 'cancelled', 'deleted')
         OR NOT EXISTS (SELECT 1 FROM project_access m
                        WHERE m.project_id = d.project_id AND m.principal = :principal))
)
ORDER BY t.priority, t.created_at, t.id LIMIT 10;

-- name: board_claimed_count(project_id, prefix)^
SELECT COUNT(*) FROM tasks
WHERE project_id = :project_id AND status IN ('todo', 'doing', 'blocked')
AND substr(assigned, 1, length(:prefix)) = :prefix;

-- name: board_claimed_tasks(project_id, prefix)
SELECT id, title FROM tasks
WHERE project_id = :project_id AND status IN ('todo', 'doing', 'blocked')
AND substr(assigned, 1, length(:prefix)) = :prefix
ORDER BY priority, created_at, id LIMIT 10;

-- name: edit_claim(task_id)^
SELECT assigned, previous FROM task_edit_claims WHERE task_id = :task_id;

-- name: save_edit_claim(task_id, assigned, previous)!
INSERT INTO task_edit_claims(task_id, assigned, previous) VALUES (:task_id, :assigned, :previous);

-- name: remove_edit_claim(task_id)!
DELETE FROM task_edit_claims WHERE task_id = :task_id;
-- name: search_projects(match, scan, principal, computer, project_id)
-- Candidates of a quoted text search; Python checks the expression, ranks and limits.
SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS total_tasks,
(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status IN ('todo', 'doing',
    'blocked')) AS open_tasks FROM projects p
WHERE (:scan OR p.id IN (
        SELECT id FROM projects WHERE f_unaccent(slug) ~* :match
        UNION SELECT id FROM projects WHERE f_unaccent(name) ~* :match
        UNION SELECT id FROM projects WHERE f_unaccent(description) ~* :match))
AND EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal)
AND (p.archived = 0)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:project_id AS bigint) IS NULL OR p.id = :project_id);

-- name: search_comments(match, scan, principal, project_id, computer, statuses, tag, priority, task_id, exclude_deleted)
-- Candidates of a quoted text search; Python checks the expression, ranks and limits.
SELECT c.id, c.task_id, c.body, c.kind, c.created_at, c.principal, c.computer,
    t.assigned AS task_assigned, t.project_id, (SELECT handle FROM principals WHERE identity
    = p.owner) || '/' || p.slug AS project FROM task_comments c
JOIN tasks t ON t.id = c.task_id JOIN projects p ON p.id = t.project_id
WHERE (:scan OR c.id IN (
        SELECT id FROM task_comments WHERE f_unaccent(body) ~* :match))
AND EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR t.project_id = :project_id)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:statuses AS text) IS NULL OR t.status IN (SELECT value FROM jsonb_array_elements_text(CAST(:statuses AS jsonb))))
AND (CAST(:tag AS text) IS NULL OR (',' || t.tags || ',') LIKE :tag)
AND (CAST(:priority AS bigint) IS NULL OR t.priority = :priority)
AND (CAST(:task_id AS bigint) IS NULL OR c.task_id = :task_id)
AND (NOT :exclude_deleted OR t.status != 'deleted');

-- name: search_tasks(match, scan, ids, principal, project_id, computer, statuses, tag, priority, exclude_deleted)
-- Candidates of a quoted text search; Python checks the expression, ranks and limits.
SELECT t.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS project
    FROM tasks t JOIN projects p ON p.id = t.project_id
WHERE (:scan OR t.id IN (
        SELECT CAST(value AS bigint) FROM jsonb_array_elements_text(CAST(:ids AS jsonb))
        UNION SELECT id FROM tasks WHERE f_unaccent(title) ~* :match
        UNION SELECT id FROM tasks WHERE f_unaccent(body) ~* :match
        UNION SELECT id FROM tasks WHERE f_unaccent(tags) ~* :match))
AND EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR t.project_id = :project_id)
AND (CAST(:computer AS text) IS NULL OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:statuses AS text) IS NULL OR t.status IN (SELECT value FROM jsonb_array_elements_text(CAST(:statuses AS jsonb))))
AND (CAST(:tag AS text) IS NULL OR (',' || t.tags || ',') LIKE :tag)
AND (CAST(:priority AS bigint) IS NULL OR t.priority = :priority)
AND (NOT :exclude_deleted OR t.status != 'deleted');

-- name: search_notes(match, scan, principal, project_id, computer, shared, tag)
-- Candidates of a quoted text search; Python checks the expression, ranks and limits.
SELECT n.*, (SELECT handle FROM principals WHERE identity = p.owner) || '/' || p.slug AS project
    FROM notes n JOIN projects p ON p.id = n.project_id
WHERE (:scan OR n.id IN (
        SELECT id FROM notes WHERE f_unaccent(title) ~* :match
        UNION SELECT id FROM notes WHERE f_unaccent(body) ~* :match
        UNION SELECT id FROM notes WHERE f_unaccent(tags) ~* :match))
AND EXISTS (SELECT 1 FROM project_access m WHERE m.project_id = p.id AND m.principal = :principal)
AND (n.shared = 1 OR n.created_principal = :principal)
AND (CAST(:project_id AS bigint) IS NULL OR n.project_id = :project_id OR n.global_scope = 1)
AND (CAST(:computer AS text) IS NULL OR n.global_scope = 1 OR EXISTS (SELECT 1 FROM project_roots r
    WHERE r.project_id = p.id AND r.principal = :principal AND r.computer = :computer))
AND (CAST(:shared AS integer) IS NULL OR n.shared = CAST(:shared AS integer))
AND (CAST(:tag AS text) IS NULL OR (',' || n.tags || ',') LIKE :tag);

-- name: principal_kind(identity)$
SELECT kind FROM principals WHERE identity = :identity;

-- name: add_group(identity, handle, name)!
INSERT INTO principals(identity, handle, name, kind) VALUES (:identity, :handle, :name, 'group');

-- name: group_role(group_identity, principal)$
SELECT role FROM group_members WHERE group_identity = :group_identity AND principal = :principal;

-- name: save_group_member(group_identity, principal, role)!
INSERT INTO group_members(group_identity, principal, role) VALUES (:group_identity, :principal, :role)
ON CONFLICT(group_identity, principal) DO UPDATE SET role = excluded.role;

-- name: delete_group_member(group_identity, principal)!
DELETE FROM group_members WHERE group_identity = :group_identity AND principal = :principal;

-- name: count_group_owners(group_identity)$
SELECT COUNT(*) FROM group_members WHERE group_identity = :group_identity AND role = 'owner';

-- name: group_members(group_identity)
SELECT g.principal, p.name, p.handle, g.role FROM group_members g
JOIN principals p ON p.identity = g.principal
WHERE g.group_identity = :group_identity ORDER BY g.role, g.principal;

-- name: groups_of(principal)
SELECT p.identity, p.handle, p.name, g.role FROM group_members g
JOIN principals p ON p.identity = g.group_identity
WHERE g.principal = :principal ORDER BY p.handle;

-- name: delete_member(project_id, principal)!
DELETE FROM project_members WHERE project_id = :project_id AND principal = :principal;

-- name: move_project(project_id, owner, now)!
UPDATE projects SET owner = :owner, updated_at = :now WHERE id = :project_id;

-- name: delete_owner_members(project_id)!
DELETE FROM project_members WHERE project_id = :project_id AND role = 'owner';

-- name: delete_principal_members(principal)!
DELETE FROM project_members WHERE principal = :principal;

-- name: delete_group(identity)!
DELETE FROM principals WHERE identity = :identity AND kind = 'group';

-- name: delete_root(project_id, principal, computer, root)!
DELETE FROM project_roots WHERE project_id = :project_id AND principal = :principal AND
    computer = :computer AND root = :root;

-- name: group_projects(group_identity)
-- Projects that the group owns, then projects shared with it, with the role of the group.
SELECT p.id, u.handle || '/' || p.slug AS full_name, p.name, 'owner' AS role, p.archived
FROM projects p JOIN principals u ON u.identity = p.owner
WHERE p.owner = :group_identity
UNION ALL
SELECT p.id, u.handle || '/' || p.slug AS full_name, p.name, m.role, p.archived
FROM project_members m JOIN projects p ON p.id = m.project_id
JOIN principals u ON u.identity = p.owner
WHERE m.principal = :group_identity
ORDER BY full_name;

-- name: demote_owner_members(project_id)!
UPDATE project_members SET role = 'editor' WHERE project_id = :project_id AND role = 'owner';

-- name: agent_signing_key()$
SELECT private_key FROM agent_signing_key WHERE id = 1;

-- name: save_agent_signing_key(private_key, now)!
INSERT INTO agent_signing_key(id, private_key, created_at) VALUES (1, :private_key, :now)
ON CONFLICT(id) DO NOTHING;

-- name: add_agent_token(jti, principal, computer, name, now, expires_at)!
INSERT INTO agent_tokens(jti, principal, computer, name, created_at, expires_at)
VALUES (:jti, :principal, :computer, :name, :now, :expires_at);

-- name: agent_token(jti)^
SELECT jti, principal, computer, name, created_at, expires_at, revoked_at FROM agent_tokens
WHERE jti = :jti;

-- name: agent_tokens(principal)
SELECT jti, computer, name, created_at, expires_at, revoked_at FROM agent_tokens
WHERE principal = :principal ORDER BY created_at DESC, jti;

-- name: revoke_agent_token(jti, principal, now)!
UPDATE agent_tokens SET revoked_at = :now
WHERE jti = :jti AND principal = :principal AND revoked_at IS NULL;
