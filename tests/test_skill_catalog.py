"""Full skill catalog for loop writers and duplicate detection by meaning."""
from __future__ import annotations

import json

import numpy as np

from tests.test_skills import _bootstrap_skills, _seed_skill, _tool


def _skill(root, name, description):
    (root / name).mkdir(parents=True)
    (root / name / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\nBody\n", encoding="utf-8",
    )


def _fake_vectors(texts):
    """Same leading word → same direction; enough to rank by meaning."""
    vectors = []
    for text in texts:
        vector = np.zeros(8, dtype="float32")
        vector[sum(map(ord, text.split(":")[0].split()[0])) % 7] = 1.0
        vector[7] += 0.1
        vectors.append(vector / np.linalg.norm(vector))
    return vectors


def test_catalog_lists_every_local_and_plugin_skill(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch)
    from threadkeeper import skill_catalog
    import threadkeeper.skill_audit as audit

    root = pkg["skills_root"]
    for index in range(20):
        _skill(root, f"skill-{index:02d}", f"Use when task {index} happens.")
    plugin = tmp_path / "plugin" / "brainstorming"
    _skill(plugin.parent, "brainstorming", "Use when starting creative work.")
    monkeypatch.setattr(audit, "_external_skill_index", lambda: {"brainstorming": [plugin / "SKILL.md"]})
    block = skill_catalog.catalog_prompt_block(pkg["db"].get_db())
    assert "all 21 installed skills (20 local, 1 plugin)" in block
    assert "skill-19" in block
    assert "brainstorming [PLUGIN]" in block


def test_semantic_neighbors_and_pairs(tmp_path, monkeypatch):
    _bootstrap_skills(tmp_path, monkeypatch)
    from threadkeeper import skill_catalog

    monkeypatch.setattr(skill_catalog, "_vectors", _fake_vectors)
    entries = [
        skill_catalog.CatalogEntry("review-code", "Use when reviewing.", "local", False, 0),
        skill_catalog.CatalogEntry("review-pr", "Use when reviewing a PR.", "local", False, 0),
        skill_catalog.CatalogEntry("deploy-app", "Use when deploying.", "local", False, 0),
    ]
    neighbors = skill_catalog.semantic_neighbors(entries, "review-docs", "Use when reviewing docs.")
    assert {name for name, _ in neighbors[:2]} == {"review-code", "review-pr"}
    pairs = skill_catalog.duplicate_pairs(entries, 0.9)
    assert [(p["left"], p["right"]) for p in pairs] == [("review-code", "review-pr")]


def test_no_embeddings_means_no_duplicate_verdict(tmp_path, monkeypatch):
    _bootstrap_skills(tmp_path, monkeypatch)
    from threadkeeper import skill_catalog

    monkeypatch.setattr(skill_catalog, "_vectors", lambda texts: None)
    entries = [skill_catalog.CatalogEntry("a", "x", "local", False, 0)]
    assert skill_catalog.semantic_neighbors(entries, "b", "y") is None
    assert skill_catalog.duplicate_pairs(entries * 2, 0.5) is None


def test_matching_skills_rank_semantically_without_caching_dialog(tmp_path, monkeypatch):
    _bootstrap_skills(tmp_path, monkeypatch)
    from threadkeeper import embeddings, skill_catalog

    entries = [
        skill_catalog.CatalogEntry("build-ios", "Compile Swift", "local", True, 0),
        skill_catalog.CatalogEntry("translate", "Translate text", "plugin", True, 0),
        skill_catalog.CatalogEntry("sql", "Query a database", "local", False, 100),
    ]
    request = "Собери приложение для телефона"

    def encode(texts):
        return np.array([
            [1.0, 0.0] if text == request or "Compile Swift" in text else [0.0, 1.0]
            for text in texts
        ])

    monkeypatch.setattr(embeddings, "_encode", encode)
    monkeypatch.setattr(skill_catalog, "load_catalog", lambda _: entries)
    block = skill_catalog.matching_catalog_prompt_block(None, [request])
    assert "build-ios [PROTECTED]" in block
    assert "translate [PLUGIN]" not in block
    assert "sql " not in block
    assert all(request not in text for text in skill_catalog._vector_cache)


def test_matching_skills_offline_is_bounded_and_can_be_empty(tmp_path, monkeypatch):
    _bootstrap_skills(tmp_path, monkeypatch)
    from threadkeeper import embeddings, skill_catalog

    entries = [
        skill_catalog.CatalogEntry(f"skill-{i:02}", "Audit database migrations", "local", False, i)
        for i in range(20)
    ]
    monkeypatch.setattr(embeddings, "_encode", lambda texts: None)
    monkeypatch.setattr(skill_catalog, "load_catalog", lambda _: entries)
    match = skill_catalog.matching_catalog_prompt_block
    assert match(None, ["Write a poem about winter"]) == ""
    block = match(None, ["Audit database migrations with skill-19"])
    assert block.count("  - ") == 8
    assert "skill-19 " in block
    assert "skill-18 " not in block
    assert "all 20" not in block
    assert skill_catalog.catalog_prompt_block(None).count("  - ") == 20


def test_matching_skills_use_shared_terms_within_the_same_turn(tmp_path, monkeypatch):
    _bootstrap_skills(tmp_path, monkeypatch)
    from threadkeeper import skill_catalog

    entries = [
        skill_catalog.CatalogEntry("release-check", "Verify PyPI uploads", "local", False, 0),
        skill_catalog.CatalogEntry("make-pdf", "Export PDF", "local", False, 0),
    ]
    monkeypatch.setattr(skill_catalog, "load_catalog", lambda _: entries)
    monkeypatch.setattr(skill_catalog, "_semantic_scores", lambda *_: [[0.45, 0.45], [0.1, 0.1]])
    block = skill_catalog.matching_catalog_prompt_block(None, ["PDF", "Проверь пакет на PyPI"])
    assert "release-check" in block
    assert "make-pdf" not in block


def test_review_routing_requires_readable_source_and_validated_recovery(tmp_path, monkeypatch):
    pkg = _bootstrap_skills(tmp_path, monkeypatch)
    from threadkeeper import skill_audit, skill_catalog
    from threadkeeper.tools import skills

    root = pkg["skills_root"]
    monkeypatch.setattr(skills, "_skill_roots", lambda: [root])
    plugin = tmp_path / "plugin" / "plugin-skill"
    _skill(plugin.parent, plugin.name, "Use for plugin tasks.")
    monkeypatch.setattr(skill_audit, "_external_skill_index", lambda: {plugin.name: [plugin / "SKILL.md"]})
    missing = _seed_skill(pkg, "recover-me")
    body = missing.read_text(encoding="utf-8")
    _seed_skill(pkg, "still-available")
    _seed_skill(pkg, "archived-skill")
    _seed_skill(pkg, "fixture-skill")
    conn = pkg["db"].get_db()
    conn.execute("UPDATE skill_usage SET last_used_at=strftime('%s','now')")
    conn.execute("UPDATE skill_usage SET state='archived' WHERE name='archived-skill'")
    conn.execute("UPDATE skill_usage SET classification='fixture' WHERE name='fixture-skill'")
    conn.commit()
    missing.unlink()

    def assert_routes(excluded):
        before = [tuple(row) for row in conn.execute("SELECT * FROM skill_usage ORDER BY name")]
        normal = skills._review_context_blocks(conn, "missing-thread")
        with monkeypatch.context() as context:
            context.setattr(skill_catalog, "catalog_prompt_block", lambda conn: (_ for _ in ()).throw(OSError()))
            fallback = skills._review_context_blocks(conn, "missing-thread")
        assert ("recover-me" not in normal) == excluded
        assert ("recover-me" not in fallback) == excluded
        assert "still-available" in normal and "still-available" in fallback
        assert "plugin-skill [PLUGIN]" in normal
        assert "archived-skill" not in normal + fallback
        assert "fixture-skill" not in normal + fallback
        assert before == [tuple(row) for row in conn.execute("SELECT * FROM skill_usage ORDER BY name")]

    assert_routes(True)
    before_listing = [tuple(row) for row in conn.execute("SELECT * FROM skill_usage ORDER BY name")]
    assert "owner_action=restore_source" in _tool(pkg, "skill_list")()
    assert before_listing == [tuple(row) for row in conn.execute("SELECT * FROM skill_usage ORDER BY name")]
    assert json.loads(_tool(pkg, "skill_validate")(name="recover-me"))["skill"]["availability"] == "unavailable"
    assert_routes(True)
    missing.write_text(body, encoding="utf-8")
    assert_routes(True)
    assert "owner_action=validate_restore" in _tool(pkg, "skill_list")()
    assert json.loads(_tool(pkg, "skill_validate")(name="recover-me"))["skill"]["availability"] == "available"
    assert_routes(False)

    original_read = type(missing).read_text
    def unreadable(path, *args, **kwargs):
        if path == missing:
            raise PermissionError("unreadable")
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(type(missing), "read_text", unreadable)
    assert_routes(True)
    assert "owner_action=restore_source" in _tool(pkg, "skill_list")()
