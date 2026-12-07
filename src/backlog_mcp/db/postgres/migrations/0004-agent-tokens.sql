-- The Ed25519 key that signs agent tokens. One row; the server creates it on first use.
CREATE TABLE agent_signing_key (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    private_key TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);

-- Agent tokens issued by people for one computer each. The token itself is never stored:
-- only its jti.
CREATE TABLE agent_tokens (
    jti TEXT PRIMARY KEY,
    principal TEXT NOT NULL REFERENCES principals(identity) ON DELETE CASCADE,
    computer TEXT NOT NULL,
    name TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    revoked_at DOUBLE PRECISION
);
CREATE INDEX agent_tokens_by_principal ON agent_tokens(principal, created_at);
