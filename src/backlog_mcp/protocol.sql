-- name: mcp_create_session(session_id, data, now, ttl)!
INSERT INTO mcp_sessions(id, data, version, expires_at)
VALUES (:session_id, :data, 1, :now + :ttl)
ON CONFLICT(id) DO UPDATE SET data = excluded.data, version = 1,
    expires_at = excluded.expires_at WHERE mcp_sessions.expires_at <= :now;

-- name: mcp_session(session_id, now)^
SELECT data, version FROM mcp_sessions WHERE id = :session_id AND expires_at > :now;

-- name: mcp_save_session(session_id, data, expected, now, ttl)!
UPDATE mcp_sessions SET data = :data, version = version + 1, expires_at = :now + :ttl
WHERE id = :session_id AND version = :expected AND expires_at > :now;

-- name: mcp_touch_session(session_id, now, ttl)!
UPDATE mcp_sessions SET expires_at = :now + :ttl WHERE id = :session_id AND expires_at > :now;

-- name: mcp_delete_session(session_id)!
DELETE FROM mcp_sessions WHERE id = :session_id;

-- name: mcp_publish(topic, message, now)$
INSERT INTO mcp_events(topic, message, created_at) VALUES (:topic, :message, :now) RETURNING id;

-- name: mcp_position(topic)$
SELECT MAX(id) FROM mcp_events WHERE topic = :topic;

-- name: mcp_after(topic, cursor)
SELECT id, message FROM mcp_events WHERE topic = :topic AND id > :cursor ORDER BY id;

-- name: mcp_delete_topic(topic)!
DELETE FROM mcp_events WHERE topic = :topic;

-- name: mcp_sweep_sessions(now)!
DELETE FROM mcp_sessions WHERE expires_at <= :now;

-- name: mcp_sweep_events(before)!
DELETE FROM mcp_events WHERE created_at <= :before;
