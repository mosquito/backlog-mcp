"""Agent tokens: JWTs that backlog signs for agents of a person, revocable by `jti`.

A person issues, lists and revokes their own tokens over HTTP. Each token is for one computer:
the `computer` claim and the stored row name it, and the row is the source of truth. The Ed25519
signing key is created on first use and kept in the database, so every server on one database
shares it.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

import jwt
from aiohttp_tiny_mcp import Principal
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from . import computer as computers
from .backlog import Backlog
from .db import QUERIES, Connection, Database

#: The issuer of agent tokens. Externally issued JWTs carry other issuers.
ISSUER = "backlog-mcp/agent"
#: The client id of a principal that an agent token authenticated.
AGENT = "backlog-mcp/agent-token"
#: The longest lifetime of one agent token.
MAX_DAYS = 3650
DAY = 86400.0


@dataclass(frozen=True)
class Keys:
    private: ed25519.Ed25519PrivateKey
    public: ed25519.Ed25519PublicKey


#: The signing keys of each open database, loaded once.
KEYS: WeakKeyDictionary[Database, Keys] = WeakKeyDictionary()


async def keys(backlog: Backlog, connection: Connection) -> Keys:
    """The signing keys of this database; the first call creates and stores them.

    The first read and the creation run in one transaction: requests share the connection, and
    a read outside the transaction can see a key that another request has not committed. The
    cache gets the key only after the commit.
    """
    found = KEYS.get(backlog.database)
    if found is not None:
        return found
    async with backlog.transaction:
        pem = await QUERIES.agent_signing_key(connection)
        if pem is None:
            created = ed25519.Ed25519PrivateKey.generate()
            text = created.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ).decode("ascii")
            # Another server can store its key first; then that key wins.
            await QUERIES.save_agent_signing_key(connection, private_key=text, now=time.time())
            pem = await QUERIES.agent_signing_key(connection)
    private = serialization.load_pem_private_key(str(pem).encode("ascii"), password=None)
    assert isinstance(private, ed25519.Ed25519PrivateKey), "the stored key is Ed25519"
    found = Keys(private, private.public_key())
    KEYS[backlog.database] = found
    return found


def record(row: Any) -> dict[str, Any]:
    """A stored token as the owner sees it: never the token itself."""
    now = time.time()
    state = (
        "revoked"
        if row["revoked_at"] is not None
        else "expired"
        if row["expires_at"] <= now
        else "active"
    )
    return {
        "jti": row["jti"],
        "computer": row["computer"],
        "name": row["name"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "revoked_at": row["revoked_at"],
        "state": state,
    }


async def issue(
    backlog: Backlog,
    connection: Connection,
    principal: str,
    computer: str,
    name: str,
    days: int,
) -> tuple[str, dict[str, Any]]:
    """Sign a new token for `principal` on `computer`; return it once, with its stored record."""
    computer = computers.check(computer)
    name = name.strip()
    if not name or len(name) > 200:
        raise ValueError("a token needs a name of 1 to 200 characters")
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"a token lives from 1 to {MAX_DAYS} days")
    signing = await keys(backlog, connection)
    now = time.time()
    jti = uuid.uuid4().hex
    expires_at = now + days * DAY
    token = jwt.encode(
        {
            "iss": ISSUER,
            "sub": principal,
            "computer": computer,
            "jti": jti,
            "iat": int(now),
            "exp": int(expires_at),
        },
        signing.private,
        algorithm="EdDSA",
    )
    async with backlog.transaction:
        await QUERIES.add_agent_token(
            connection,
            jti=jti,
            principal=principal,
            computer=computer,
            name=name,
            now=now,
            expires_at=float(int(expires_at)),
        )
    row = await QUERIES.agent_token(connection, jti=jti)
    return token, record(row)


async def listing(connection: Connection, principal: str) -> list[dict[str, Any]]:
    return [record(row) async for row in QUERIES.agent_tokens(connection, principal=principal)]


async def revoke(backlog: Backlog, connection: Connection, principal: str, jti: str) -> bool:
    """Revoke an own active token. Return False when the owner has no such active token."""
    row = await QUERIES.agent_token(connection, jti=jti)
    if row is None or row["principal"] != principal or row["revoked_at"] is not None:
        return False
    async with backlog.transaction:
        await QUERIES.revoke_agent_token(connection, jti=jti, principal=principal, now=time.time())
    return True


def computer_of(principal: Principal) -> str:
    """The computer of a principal that an agent token authenticated."""
    return str(principal.claims["computer"])


class AgentTokenVerifier:
    """Verify agent tokens: a valid signature and a stored, active `jti` of the same owner and
    computer."""

    def __init__(self, backlog: Backlog) -> None:
        self.backlog = backlog

    async def verify(self, token: str) -> Principal | None:
        connection = await self.backlog.open()
        signing = await keys(self.backlog, connection)
        try:
            claims = jwt.decode(
                token,
                signing.public,
                algorithms=["EdDSA"],
                issuer=ISSUER,
                options={"require": ["exp", "sub", "jti", "iss", "computer"]},
            )
        except jwt.PyJWTError:
            return None
        row = await QUERIES.agent_token(connection, jti=str(claims["jti"]))
        if (
            row is None
            or row["principal"] != claims["sub"]
            or row["computer"] != claims["computer"]
            or row["revoked_at"] is not None
            or row["expires_at"] <= time.time()
        ):
            return None
        return Principal(
            subject=str(claims["sub"]),
            issuer=ISSUER,
            client_id=AGENT,
            claims=claims,
            expires_at=row["expires_at"],
        )
