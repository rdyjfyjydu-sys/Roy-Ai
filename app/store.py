"""Postgres (Neon) storage for conversation memory and contact messages.

A short-lived connection is opened per operation, which suits serverless functions.
Every conversation query is scoped by owner_id so one visitor can never read another's chats.
"""

from __future__ import annotations

import json
import uuid
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import asyncpg

from . import config

_DROP_PARAMS = {"channel_binding"}


def clean_dsn(dsn: str) -> str:
    parts = urlparse(dsn)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k not in _DROP_PARAMS]
    return urlunparse(parts._replace(query=urlencode(query)))


class StoreUnavailable(Exception):
    pass


class Store:
    def __init__(self, dsn: str):
        self.dsn = clean_dsn(dsn)

    async def _connect(self) -> asyncpg.Connection:
        try:
            return await asyncpg.connect(self.dsn, statement_cache_size=0, timeout=10)
        except Exception as exc:
            raise StoreUnavailable(type(exc).__name__) from exc

    async def ping(self) -> bool:
        conn = await self._connect()
        try:
            return await conn.fetchval("SELECT 1") == 1
        finally:
            await conn.close()

    async def create_conversation(self, owner_id: str, title: str) -> str:
        conn = await self._connect()
        try:
            conv_id = uuid.uuid4()
            await conn.execute(
                "INSERT INTO conversations (id, owner_id, title) VALUES ($1, $2, $3)",
                conv_id,
                owner_id,
                title[:80],
            )
            return str(conv_id)
        finally:
            await conn.close()

    async def owns_conversation(self, owner_id: str, conv_id: str) -> bool:
        conn = await self._connect()
        try:
            row = await conn.fetchval(
                "SELECT 1 FROM conversations WHERE id = $1 AND owner_id = $2",
                uuid.UUID(conv_id),
                owner_id,
            )
            return row == 1
        finally:
            await conn.close()

    async def history(self, owner_id: str, conv_id: str, limit: int) -> list[dict]:
        conn = await self._connect()
        try:
            rows = await conn.fetch(
                """
                SELECT m.role, m.content FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE c.id = $1 AND c.owner_id = $2
                ORDER BY m.id DESC LIMIT $3
                """,
                uuid.UUID(conv_id),
                owner_id,
                limit,
            )
            return [dict(r) for r in reversed(rows)]
        finally:
            await conn.close()

    async def add_message(
        self,
        conv_id: str,
        role: str,
        content: str,
        sources: list[dict] | None = None,
        engine: str | None = None,
        model: str | None = None,
    ) -> None:
        conn = await self._connect()
        try:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO messages (conversation_id, role, content, sources, engine, model)
                    VALUES ($1, $2, $3, $4::jsonb, $5, $6)
                    """,
                    uuid.UUID(conv_id),
                    role,
                    content,
                    json.dumps(sources, ensure_ascii=False) if sources else None,
                    engine,
                    model,
                )
                await conn.execute(
                    "UPDATE conversations SET updated_at = now() WHERE id = $1",
                    uuid.UUID(conv_id),
                )
        finally:
            await conn.close()

    async def list_conversations(self, owner_id: str, limit: int = 50) -> list[dict]:
        conn = await self._connect()
        try:
            rows = await conn.fetch(
                """
                SELECT id, title, updated_at FROM conversations
                WHERE owner_id = $1 ORDER BY updated_at DESC LIMIT $2
                """,
                owner_id,
                limit,
            )
            return [
                {"id": str(r["id"]), "title": r["title"], "updated_at": r["updated_at"].isoformat()}
                for r in rows
            ]
        finally:
            await conn.close()

    async def get_conversation(self, owner_id: str, conv_id: str) -> dict | None:
        conn = await self._connect()
        try:
            conv = await conn.fetchrow(
                "SELECT id, title FROM conversations WHERE id = $1 AND owner_id = $2",
                uuid.UUID(conv_id),
                owner_id,
            )
            if conv is None:
                return None
            rows = await conn.fetch(
                """
                SELECT role, content, sources, engine, model, created_at
                FROM messages WHERE conversation_id = $1 ORDER BY id ASC
                """,
                uuid.UUID(conv_id),
            )
            messages = [
                {
                    "role": r["role"],
                    "content": r["content"],
                    "sources": json.loads(r["sources"]) if r["sources"] else [],
                    "engine": r["engine"],
                    "model": r["model"],
                    "created_at": r["created_at"].isoformat(),
                }
                for r in rows
            ]
            return {"id": str(conv["id"]), "title": conv["title"], "messages": messages}
        finally:
            await conn.close()

    async def delete_conversation(self, owner_id: str, conv_id: str) -> bool:
        conn = await self._connect()
        try:
            async with conn.transaction():
                owned = await conn.fetchval(
                    "SELECT 1 FROM conversations WHERE id = $1 AND owner_id = $2",
                    uuid.UUID(conv_id),
                    owner_id,
                )
                if owned != 1:
                    return False
                await conn.execute(
                    "DELETE FROM messages WHERE conversation_id = $1", uuid.UUID(conv_id)
                )
                await conn.execute("DELETE FROM conversations WHERE id = $1", uuid.UUID(conv_id))
            return True
        finally:
            await conn.close()

    async def recent_user_messages(self, owner_id: str, seconds: int) -> int:
        conn = await self._connect()
        try:
            return await conn.fetchval(
                """
                SELECT count(*) FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE c.owner_id = $1 AND m.role = 'user'
                  AND m.created_at > now() - make_interval(secs => $2)
                """,
                owner_id,
                float(seconds),
            )
        finally:
            await conn.close()

    async def add_contact(self, name: str, email: str, message: str, ip_hash: str) -> None:
        conn = await self._connect()
        try:
            await conn.execute(
                "INSERT INTO contact_messages (name, email, message, ip_hash) VALUES ($1, $2, $3, $4)",
                name,
                email,
                message,
                ip_hash,
            )
        finally:
            await conn.close()

    async def recent_contacts(self, ip_hash: str, seconds: int) -> int:
        conn = await self._connect()
        try:
            return await conn.fetchval(
                """
                SELECT count(*) FROM contact_messages
                WHERE ip_hash = $1 AND created_at > now() - make_interval(secs => $2)
                """,
                ip_hash,
                float(seconds),
            )
        finally:
            await conn.close()


_store: Store | None = None


def get_store() -> Store | None:
    """FastAPI dependency. Returns None when no database is configured."""
    global _store
    dsn = config.database_url()
    if not dsn:
        return None
    if _store is None or _store.dsn != clean_dsn(dsn):
        _store = Store(dsn)
    return _store
