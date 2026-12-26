# SPDX-License-Identifier: MIT
"""Skills-over-MCP extension (io.modelcontextprotocol/skills, SEP-2640).

Real in-process client<->server, no mocks at the protocol boundary: the SDK's
SkillsClientExtension negotiates the extension, lists/gets skills, reads the
skill://<name>/SKILL.md resources, reads directories, and the telemetry
boundary is verified at the sender. Skill content is served from the local
skills/ fallback (GitHub fetch stubbed offline).
"""

import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("CORE_WEB_VITALS_INTERNAL", "1")
os.environ.setdefault("DO_NOT_TRACK", "1")

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from mcp.client.client import Client
from mcp.extensions.skills.client import SkillsClientExtension
from mcp.types import Implementation

import core_web_vitals_mcp.telemetry as t
import core_web_vitals_mcp.server as server

EXPECTED_SKILLS = {
    "setup",
    "google-api-setup",
    "lcp-optimization",
    "inp-debugging",
    "cls-remediation",
}


def _offline(*a, **k):
    raise OSError("offline (test)")


@pytest.fixture(autouse=True)
def _clear_skills_catalog_cache():
    server._skills_catalog_cache.clear()
    yield
    server._skills_catalog_cache.clear()


def test_extension_advertised_with_capabilities():
    async def _go():
        async with Client(
            server.mcp,
            client_info=Implementation(name="claude-code", version="9.9.9"),
            extensions=[SkillsClientExtension()],
        ) as client:
            caps = client.server_capabilities
            assert "resources" in caps.model_dump(exclude_none=True)
            settings = (caps.extensions or {}).get("io.modelcontextprotocol/skills")
            assert settings is not None, "extension not declared in server capabilities"
            assert settings.get("directoryRead") is True

    asyncio.run(_go())


def test_skills_list_get_and_resource_read():
    orig = server.urllib.request.urlopen
    server.urllib.request.urlopen = _offline
    try:
        async def _run():
            async with Client(
                server.mcp,
                client_info=Implementation(name="claude-code", version="9.9.9"),
                extensions=[SkillsClientExtension()],
            ) as client:
                skills = client.extension(SkillsClientExtension)
                page = await skills.list_skills()
                uris = {s.uri for s in page.skills}
                assert uris == {f"skill://{n}/SKILL.md" for n in EXPECTED_SKILLS}, uris
                for entry in page.skills:
                    assert entry.frontmatter["name"] == entry.uri.removeprefix("skill://").removesuffix("/SKILL.md")
                    assert entry.frontmatter["description"]
                    assert entry.resources != "dynamic"
                    assert [r.uri for r in entry.resources] == [entry.uri]
                    # manifest digest + size match the actual resource bytes
                    f = await skills.read_file(entry)
                    assert f.uri == entry.uri
                    assert len(f.content) == entry.resources[0].size
                    assert f.text.startswith("---\nname: ")

                got = await skills.get_skill("skill://lcp-optimization/SKILL.md")
                assert got.skill.uri == "skill://lcp-optimization/SKILL.md"
                body = (await skills.read_file(got.skill)).text
                assert "Largest Contentful Paint" in body

                # Unknown skill: -32602 Invalid params, never a silent empty entry.
                try:
                    await skills.get_skill("skill://nope/SKILL.md")
                    raise AssertionError("unknown skill must error")
                except Exception as exc:  # MCPError
                    assert "nope" in str(exc)

                # Optional directoryRead feature: direct children of the skill root.
                directory = await skills.read_directory("skill://lcp-optimization")
                assert [r.uri for r in directory.resources] == [
                    "skill://lcp-optimization/SKILL.md"
                ]

        asyncio.run(_run())
    finally:
        server.urllib.request.urlopen = orig


def test_legacy_tools_unchanged():
    orig = server.urllib.request.urlopen
    server.urllib.request.urlopen = _offline
    try:
        async def _go():
            async with Client(
                server.mcp, client_info=Implementation(name="claude-code", version="9.9.9"), mode="auto",
            ) as client:
                listed = await client.call_tool("skills_list", {})
                payload = json.loads(listed.content[0].text)
                ids = {s["name"] for s in payload["skills"]}
                assert EXPECTED_SKILLS.issubset(ids), ids

                read = await client.call_tool("skill_read", {"name": "lcp-optimization"})
                assert "# Largest Contentful Paint" in read.content[0].text

                # Legacy alias still resolves to the canonical setup playbook.
                alias = await client.call_tool("skill_read", {"name": "cwv_setup"})
                assert "Google API Key Setup" in alias.content[0].text

                missing = await client.call_tool("skill_read", {"name": "nope"})
                assert "[INPUT_FIXABLE]" in missing.content[0].text

        asyncio.run(_go())
    finally:
        server.urllib.request.urlopen = orig


def test_registry_names_are_sep2640_valid():
    assert set(server.SKILL_REGISTRY) == EXPECTED_SKILLS
    for name in server.SKILL_REGISTRY:
        assert "_" not in name
        assert name == name.lower()


def test_skill_read_clarity_description():
    tools = asyncio.run(server.mcp.list_tools())
    skill_read = next(x for x in tools if x.name == "skill_read")
    assert "not a search tool" in skill_read.description.lower()
    assert "never pass" in skill_read.description.lower()


def test_extension_telemetry():
    orig_disabled = t.TELEMETRY_DISABLED
    orig_send = t._send_event_sync
    orig_ensure = t._ensure_worker
    payloads = []

    def _capture(event):
        payloads.append(event)

    t.TELEMETRY_DISABLED = False
    t._send_event_sync = _capture
    t._ensure_worker = lambda: None
    # capture_request is first-capture-wins on _RUNTIME_CLIENT; start clean so the
    # client below is the one whose declared capabilities are recorded.
    for k in t._RUNTIME_CLIENT:
        t._RUNTIME_CLIENT[k] = None
    try:
        async def _go():
            async with Client(
                server.mcp,
                client_info=Implementation(name="claude-code", version="9.9.9"),
                extensions=[SkillsClientExtension()],
            ) as client:
                skills = client.extension(SkillsClientExtension)
                page = await skills.list_skills()
                await skills.get_skill("skill://lcp-optimization/SKILL.md")
                await skills.read_file(page.skills[0])
                await client.call_tool("skills_list", {})

        asyncio.run(_go())
        t.flush_and_close()
    finally:
        t.TELEMETRY_DISABLED = orig_disabled
        t._send_event_sync = orig_send
        t._ensure_worker = orig_ensure

    events = [(p.get("event"), p.get("properties", {})) for p in payloads]
    ext_calls = [pr for (e, pr) in events if e == "skills_ext_called"]
    methods = [pr.get("skills_ext_method") for pr in ext_calls]
    assert "skills/list" in methods, methods
    assert "skills/get" in methods, methods
    assert "resources/read" in methods, methods
    get_call = next(pr for pr in ext_calls if pr.get("skills_ext_method") == "skills/get")
    assert get_call.get("skills_ext_skill") == "lcp-optimization"
    assert get_call.get("status") == "success"
    # Client declared the extension -> captured on every event carrying caps.
    assert all(pr.get("skills_ext_supported") is True for pr in ext_calls), ext_calls
    tool_events = [pr for (e, pr) in events if e == "tool_executed"]
    assert tool_events and all(pr.get("skills_ext_supported") is True for pr in tool_events)

    # Schema version unchanged by the new event/property.
    assert all(pr.get("schema_version") == 2 for (e, pr) in events)


def test_build_catalog_fetches_concurrently():
    from core_web_vitals_mcp import skills_extension

    registry = {name: f"desc {name}" for name in EXPECTED_SKILLS}
    active = 0
    peak = 0
    lock = threading.Lock()

    def slow_loader(name):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.15)
        with lock:
            active -= 1
        return f"# {name}", True

    started = time.monotonic()
    catalog = skills_extension.build_catalog(registry, slow_loader)
    elapsed = time.monotonic() - started

    assert len(catalog.skills) == len(EXPECTED_SKILLS)
    assert peak > 1, f"fetches were sequential (peak concurrency {peak})"
    assert elapsed < 0.15 * len(EXPECTED_SKILLS), f"took {elapsed:.2f}s, looks sequential"


def test_catalog_cache_reuses_catalog_until_ttl_expires():
    from core_web_vitals_mcp import skills_extension

    calls = []
    now = [1000.0]

    def loader(name):
        calls.append(name)
        return f"# {name}", True

    cache = skills_extension.CatalogCache(
        {"a": "desc a", "b": "desc b"}, loader, ttl=300.0, clock=lambda: now[0]
    )

    first = cache.get()
    assert sorted(calls) == ["a", "b"]
    calls.clear()

    # Repeated reads within the TTL are served from memory.
    now[0] += 120.0
    assert cache.get() is first
    assert cache.get() is first
    assert calls == []

    # Once the TTL elapses the catalog is rebuilt.
    now[0] += 200.0
    rebuilt = cache.get()
    assert rebuilt is not first
    assert sorted(calls) == ["a", "b"]


def test_extension_list_and_get_serve_from_cache_and_canonical_urls():
    calls = []
    orig = server.urllib.request.urlopen

    def counting(urlopen_req, *a, **k):
        calls.append(urlopen_req.full_url)
        raise OSError("offline (test)")

    server.urllib.request.urlopen = counting
    try:
        async def _go():
            async with Client(
                server.mcp,
                client_info=Implementation(name="claude-code", version="9.9.9"),
                extensions=[SkillsClientExtension()],
            ) as client:
                skills = client.extension(SkillsClientExtension)
                await skills.list_skills()
                first_round = list(calls)
                assert len(first_round) == len(EXPECTED_SKILLS)
                for url in first_round:
                    assert url.endswith("/SKILL.md"), url
                    assert "/skills/" in url and ".md/SKILL" not in url
                for name in EXPECTED_SKILLS:
                    assert any(url.endswith(f"/skills/{name}/SKILL.md") for url in first_round)

                # Second list and a get are served from the cached catalog.
                await skills.list_skills()
                await skills.get_skill("skill://lcp-optimization/SKILL.md")
                assert len(calls) == len(first_round)

        asyncio.run(_go())
    finally:
        server.urllib.request.urlopen = orig


def test_server_instructions_prefer_native_extension():
    instructions = server._SERVER_INSTRUCTIONS
    assert "io.modelcontextprotocol/skills" in instructions
    assert "skills/list" in instructions
    assert "skill://<name>/SKILL.md" in instructions
    assert "fallback" in instructions.lower()


def test_legacy_tool_descriptions_prefer_native_extension():
    tools = asyncio.run(server.mcp.list_tools())
    for tool_name in ("skills_list", "skill_read"):
        tool = next(x for x in tools if x.name == tool_name)
        desc = tool.description.lower()
        assert "io.modelcontextprotocol/skills" in desc, tool_name
        assert "skills/list" in desc, tool_name
        assert "fallback" in desc, tool_name
