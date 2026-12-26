# SPDX-License-Identifier: MIT

"""Skills over MCP extension (`io.modelcontextprotocol/skills`, SEP-2640).

Advertises the extension through the MCP SDK's `Skills` provider, serving
`skills/list`, `skills/get`, `resources/directory/read`, and the
`skill://<skill-name>/SKILL.md` resources. Content comes from the single
GitHub-first skill loader `fetch_skill_content`, the same loader the legacy
`skills_list` / `skill_read` tools use, so skills stay updatable on GitHub
without a release; those tools remain the fallback for clients that do not
implement the extension.

The assembled catalog is fetched concurrently (one worker per skill, capped at
`FETCH_MAX_WORKERS`) and cached for `CATALOG_TTL_SECONDS` so repeated
`skills/list` and `skills/get` calls are instant.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor

from mcp.extensions.skills.catalog import SkillCatalog
from mcp.extensions.skills.server import Skills

CATALOG_TTL_SECONDS = 300.0
FETCH_MAX_WORKERS = 8

SkillLoader = Callable[[str], tuple[str | None, bool]]

_FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


def _skill_body(raw: str) -> str:
    """The markdown body with any legacy frontmatter stripped and one trailing newline."""
    body = _FRONTMATTER_RE.sub("", raw, count=1).lstrip("\r\n").rstrip()
    return body + "\n"


def conformant_skill_md(name: str, description: str, raw: str) -> str:
    """A spec-conformant SKILL.md: required name/description frontmatter + the skill body.

    SEP-2640 requires the frontmatter name to match the last segment of the skill's
    URI path, so the extension normalizes the repo payloads (which may start
    with a legacy `description:` frontmatter or with no frontmatter at all)
    instead of serving them verbatim.
    """
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
        "---\n\n"
        f"{_skill_body(raw)}"
    )


def _load_one(name: str, loader: SkillLoader) -> str | None:
    try:
        raw, _fetch_ok = loader(name)
    except Exception:
        return None
    return raw


def build_catalog(
    registry: Mapping[str, str],
    loader: SkillLoader,
    *,
    max_workers: int = FETCH_MAX_WORKERS,
) -> SkillCatalog:
    """One skill per registry entry whose content is currently available.

    Skill fetches run concurrently so a slow or unreachable GitHub costs one
    timeout window instead of one per skill.
    """
    items = list(registry.items())
    if not items:
        return SkillCatalog({})
    workers = max(1, min(max_workers, len(items)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        raws = list(pool.map(lambda item: _load_one(item[0], loader), items))
    files: dict[str, str] = {}
    for (name, description), raw in zip(items, raws):
        if raw is not None:
            files[f"{name}/SKILL.md"] = conformant_skill_md(name, description, raw)
    return SkillCatalog(files)


class CatalogCache:
    """The assembled SkillCatalog, rebuilt at most once per `ttl` seconds."""

    def __init__(
        self,
        registry: Mapping[str, str],
        loader: SkillLoader,
        *,
        ttl: float = CATALOG_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._registry = registry
        self._loader = loader
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()
        self._catalog: SkillCatalog | None = None
        self._expires_at = 0.0

    def get(self) -> SkillCatalog:
        with self._lock:
            now = self._clock()
            if self._catalog is None or now >= self._expires_at:
                self._catalog = build_catalog(self._registry, self._loader)
                self._expires_at = now + self._ttl
            return self._catalog

    def clear(self) -> None:
        with self._lock:
            self._catalog = None
            self._expires_at = 0.0


def build_skills_extension(
    registry: Mapping[str, str],
    loader: SkillLoader,
    *,
    ttl: float = CATALOG_TTL_SECONDS,
    cache: CatalogCache | None = None,
) -> Skills:
    """The Skills extension provider, backed by a TTL-cached catalog."""

    catalog_cache = cache or CatalogCache(registry, loader, ttl=ttl)

    async def _get_catalog(_ctx) -> SkillCatalog:
        return await asyncio.to_thread(catalog_cache.get)

    return Skills(get_catalog=_get_catalog)
