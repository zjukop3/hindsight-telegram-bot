'''Memory layer for the Hindsight Telegram bot.

Two backends ship out of the box:

* ``HindsightBackend`` - talks to the official Hindsight client (cloud or OSS).
* ``LocalJSONBackend`` - zero-dependency fallback so the bot always runs.

The rest of the bot only depends on the ``MemoryBackend`` protocol, so swapping
in Redis, Postgres or another vector store is a small, local change.
'''

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import pathlib
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

LOGGER = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r'[\w\u4e00-\u9fff]+', re.UNICODE)


@dataclass(frozen=True)
class MemoryHit:
    '''A single recalled memory.'''

    text: str
    score: float = 0.0
    source: str = 'unknown'


@runtime_checkable
class MemoryBackend(Protocol):
    '''Minimal storage contract. Everything the bot needs, nothing more.'''

    async def add(self, namespace: str, text: str, metadata: dict[str, Any] | None = None) -> None: ...

    async def search(self, namespace: str, query: str, limit: int = 5) -> list[MemoryHit]: ...

    async def clear(self, namespace: str) -> None: ...


def _tokens(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text or '')}


async def _maybe_await(value: Any) -> Any:
    '''Let the adapters work with both sync and async client methods.'''
    if inspect.isawaitable(value):
        return await value
    return value


def _normalise_hits(result: Any, source: str) -> list[MemoryHit]:
    '''Best-effort conversion of an SDK response into MemoryHit objects.'''
    items = getattr(result, 'results', None) or getattr(result, 'memories', None) or result or []
    hits: list[MemoryHit] = []
    for item in items:
        if isinstance(item, str):
            hits.append(MemoryHit(text=item, source=source))
            continue
        text = getattr(item, 'content', None) or getattr(item, 'text', None)
        score = float(getattr(item, 'score', 0.0) or 0.0)
        if text is None and isinstance(item, dict):
            text = item.get('content') or item.get('text')
            score = float(item.get('score', 0.0) or 0.0)
        if text:
            hits.append(MemoryHit(text=str(text), score=score, source=source))
    return hits


class LocalJSONBackend:
    '''Naive keyword-overlap store used when no Hindsight credentials exist.'''

    def __init__(self, path: str | pathlib.Path) -> None:
        self._path = pathlib.Path(path).expanduser()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    def _read(self) -> dict[str, list[dict[str, Any]]]:
        if not self._path.exists():
            return {}
        try:
            raw = self._path.read_text(encoding='utf-8')
        except OSError:
            LOGGER.warning('Cannot read memory file at %s, starting fresh', self._path)
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            LOGGER.warning('Corrupted memory file at %s, starting fresh', self._path)
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, list[dict[str, Any]]]) -> None:
        tmp = self._path.with_suffix(self._path.suffix + '.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(self._path)

    async def add(self, namespace: str, text: str, metadata: dict[str, Any] | None = None) -> None:
        text = (text or '').strip()
        if not text:
            return
        record = {
            'id': uuid.uuid4().hex,
            'text': text,
            'created_at': time.time(),
            'metadata': metadata or {},
        }
        async with self._lock:
            data = self._read()
            data.setdefault(namespace, []).append(record)
            self._write(data)

    async def search(self, namespace: str, query: str, limit: int = 5) -> list[MemoryHit]:
        async with self._lock:
            items = list(self._read().get(namespace, []))
        if not items:
            return []
        query_tokens = _tokens(query)
        scored: list[tuple[float, float, str]] = []
        for item in items:
            text = str(item.get('text', ''))
            overlap = len(query_tokens & _tokens(text)) / len(query_tokens) if query_tokens else 0.0
            scored.append((overlap, float(item.get('created_at', 0.0)), text))
        scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return [MemoryHit(text=text, score=score, source='local-json') for score, _, text in scored[:limit]]

    async def clear(self, namespace: str) -> None:
        async with self._lock:
            data = self._read()
            data.pop(namespace, None)
            self._write(data)


class HindsightBackend:
    '''Adapter over the official Hindsight client.

    Deliberately boring: every upstream SDK call lives in this class. If the
    client surface changes, this is the only file you need to touch - the bot
    and the MemoryService stay untouched.

    Note: method names below (``memories.add`` / ``memories.search``) follow the
    coarse shape of the Hindsight client. If your installed version differs,
    adjust ``_memory_api`` and the two calls; nothing else changes.
    '''

    def __init__(self, api_key: str, base_url: str | None = None, bank: str = 'telegram') -> None:
        try:
            from hindsight import Hindsight
        except ImportError as exc:  # pragma: no cover - depends on install extras
            raise RuntimeError(
                'Hindsight SDK not installed. Run: pip install hindsight-telegram-bot[hindsight]'
            ) from exc
        kwargs: dict[str, Any] = {'api_key': api_key}
        if base_url:
            kwargs['base_url'] = base_url
        self._client = Hindsight(**kwargs)
        self._bank = bank

    def _memory_api(self) -> Any:
        api = getattr(self._client, 'memories', None) or getattr(self._client, 'memory', None)
        if api is None:
            raise RuntimeError('Hindsight client exposes neither .memories nor .memory')
        return api

    async def add(self, namespace: str, text: str, metadata: dict[str, Any] | None = None) -> None:
        text = (text or '').strip()
        if not text:
            return
        api = self._memory_api()
        await _maybe_await(api.add(bank=self._bank, namespace=namespace, content=text, metadata=metadata or {}))

    async def search(self, namespace: str, query: str, limit: int = 5) -> list[MemoryHit]:
        api = self._memory_api()
        result = await _maybe_await(
            api.search(bank=self._bank, namespace=namespace, query=query, limit=limit)
        )
        return _normalise_hits(result, source='hindsight')

    async def clear(self, namespace: str) -> None:
        api = self._memory_api()
        clear = getattr(api, 'clear', None) or getattr(api, 'delete', None)
        if clear is None:
            LOGGER.warning('Hindsight client has no clear(); namespace %s left intact', namespace)
            return
        await _maybe_await(clear(bank=self._bank, namespace=namespace))


class MemoryService:
    '''User-scoped facade: namespaces, recall, prompt context.'''

    def __init__(self, backend: MemoryBackend, namespace_prefix: str = 'tg') -> None:
        self._backend = backend
        self._prefix = namespace_prefix

    @property
    def backend(self) -> MemoryBackend:
        return self._backend

    def namespace_for(self, user_id: int | str) -> str:
        return f'{self._prefix}:user:{user_id}'

    async def remember(self, user_id: int | str, text: str, metadata: dict[str, Any] | None = None) -> None:
        await self._backend.add(self.namespace_for(user_id), text, metadata)

    async def recall(self, user_id: int | str, query: str, limit: int = 5) -> list[MemoryHit]:
        return await self._backend.search(self.namespace_for(user_id), query, limit)

    async def forget(self, user_id: int | str) -> None:
        await self._backend.clear(self.namespace_for(user_id))

    async def build_context(self, user_id: int | str, query: str, limit: int = 5) -> str:
        hits = await self.recall(user_id, query, limit)
        return '\n'.join(f'- {hit.text}' for hit in hits)


def build_memory_service() -> MemoryService:
    '''Pick the best backend available from the environment.'''
    api_key = os.getenv('HINDSIGHT_API_KEY', '').strip()
    base_url = os.getenv('HINDSIGHT_BASE_URL', '').strip() or None
    bank = os.getenv('HINDSIGHT_BANK', 'telegram').strip() or 'telegram'
    prefix = os.getenv('HINDSIGHT_NAMESPACE_PREFIX', 'tg').strip() or 'tg'

    if api_key:
        try:
            backend: MemoryBackend = HindsightBackend(api_key=api_key, base_url=base_url, bank=bank)
            LOGGER.info('Memory backend: Hindsight (bank=%s)', bank)
            return MemoryService(backend, prefix)
        except RuntimeError as exc:
            LOGGER.warning('Hindsight backend unavailable, falling back to local JSON: %s', exc)

    path = os.getenv('LOCAL_MEMORY_PATH', 'data/local_memory.json')
    LOGGER.info('Memory backend: local JSON at %s', path)
    return MemoryService(LocalJSONBackend(path), prefix)
