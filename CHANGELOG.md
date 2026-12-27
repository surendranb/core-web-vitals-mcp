# Changelog

## [0.2.1] - 2026-12-27

### Fixed

- **Skills catalog caching and parallelism**: `skills/list` and `skills/get` now fetch skills concurrently (up to 8 workers) and serve the assembled catalog from a five-minute TTL cache (`CatalogCache`), instead of rebuilding it with sequential GitHub fetches on every call.
- **Extension-first instructions**: server instructions and the `skills_list` / `skill_read` tool descriptions now direct clients that advertise `io.modelcontextprotocol/skills` to use `skills/list` → `skill://<name>/SKILL.md` (`skills/get`), positioning the legacy tools as the fallback.
- **Single skill layout and loader**: skills live only as `skills/<name>/SKILL.md` (flat `.md` files and the duplicate `cwv_setup.md` removed; `cwv_setup` still resolves to `setup` via alias), and one `fetch_skill_content` loader feeds the extension catalog, `skill://` resources, and legacy tools.

## [0.2.0] - 2026-12-26

### Added

- Skills-over-MCP extension (`io.modelcontextprotocol/skills`): `skills/list`, `skills/get`, `resources/directory/read`, and `skill://<name>/SKILL.md` resources.
- Telemetry for `skills_ext_supported` and `skills_ext_called`.
- GitHub-first skill loading with the bundled `skills/` directory as offline fallback.
