-- Groups: a group is a principal of kind 'group'. It shares the handle namespace with
-- users, so a group name never equals a user name. A group never authenticates.
ALTER TABLE principals ADD COLUMN kind TEXT NOT NULL DEFAULT 'user'
    CHECK(kind IN ('user', 'group'));

-- People in a group, with their role in the group.
CREATE TABLE group_members (
    group_identity TEXT NOT NULL REFERENCES principals(identity) ON DELETE CASCADE,
    principal TEXT NOT NULL REFERENCES principals(identity) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('owner', 'editor', 'reader')),
    PRIMARY KEY(group_identity, principal)
);
CREATE INDEX group_members_by_principal ON group_members(principal, group_identity);
CREATE INDEX projects_by_owner ON projects(owner);

-- Every way a person reaches a project, one row per way:
-- direct membership; a group that is a member of the project, with the role of the group in
-- the project; a group that owns the project, with the role of the person in the group.
-- A person with several rows has the highest of their roles.
CREATE VIEW project_access AS
SELECT m.project_id, m.principal, m.role FROM project_members m
UNION ALL
SELECT m.project_id, g.principal, m.role FROM project_members m
JOIN group_members g ON g.group_identity = m.principal
UNION ALL
SELECT p.id AS project_id, g.principal, g.role FROM projects p
JOIN group_members g ON g.group_identity = p.owner;
