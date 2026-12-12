def _login(client):
    client.post("/api/auth/login", json={"login": "walseg01", "password": "walseg01"})


def test_journal_seed_rows(client):
    _login(client)
    res = client.get("/api/journal/recent")
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 1
    assert any(row["action"] == "seed_segment" for row in items)


def test_slotbook_discover(client):
    _login(client)
    res = client.get("/api/slotbook/faults")
    items = res.json()["items"]
    assert len(items) == 15
    wired = {item["slug"]: item["wired"] for item in items}
    # walseg-09（compress_lie）已按路径甲接线，其余 14 个切口仍为空桩。
    assert wired["compress_lie"] is True
    assert sum(1 for flag in wired.values() if flag) == 1
    lie = next(item for item in items if item["slug"] == "compress_lie")
    assert lie["rule_path"] == "jia_stateless_reject"
    assert lie["canonical_sample"] == "WS-CMP-09"
    slugs = {item["slug"] for item in items}
    assert "torn_magic" in slugs
    assert "mix_read_quarantine" in slugs
