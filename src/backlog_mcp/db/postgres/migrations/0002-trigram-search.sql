-- Quoted text search finds substrings. pg_trgm indexes them; unaccent removes accents.
-- Both extensions are trusted: the owner of the database can create them.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- unaccent() is STABLE, and an index needs an IMMUTABLE function. The dictionary is fixed
-- here, so the result depends on the argument only.
CREATE FUNCTION f_unaccent(text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
RETURN unaccent('unaccent'::regdictionary, $1);

CREATE INDEX projects_slug_trigrams ON projects USING gin (f_unaccent(slug) gin_trgm_ops);
CREATE INDEX projects_name_trigrams ON projects USING gin (f_unaccent(name) gin_trgm_ops);
CREATE INDEX projects_description_trigrams ON projects USING gin (f_unaccent(description) gin_trgm_ops);
CREATE INDEX tasks_title_trigrams ON tasks USING gin (f_unaccent(title) gin_trgm_ops);
CREATE INDEX tasks_body_trigrams ON tasks USING gin (f_unaccent(body) gin_trgm_ops);
CREATE INDEX tasks_tags_trigrams ON tasks USING gin (f_unaccent(tags) gin_trgm_ops);
CREATE INDEX notes_title_trigrams ON notes USING gin (f_unaccent(title) gin_trgm_ops);
CREATE INDEX notes_body_trigrams ON notes USING gin (f_unaccent(body) gin_trgm_ops);
CREATE INDEX notes_tags_trigrams ON notes USING gin (f_unaccent(tags) gin_trgm_ops);
CREATE INDEX comments_body_trigrams ON task_comments USING gin (f_unaccent(body) gin_trgm_ops);
