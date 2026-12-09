"""Tests de l'API (EF-12) : contrat, tri, filtres, erreurs."""
import pandas as pd
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    pd.DataFrame({
        "topic_id": [1, 2, 3, 4], "label": ["a · b", "c · d", "e · f", "g · h"],
        "keywords": ["a, b", "c, d", "e, f", "g, h"],
        "t0_us_x": [10, 20, 30, 40], "n_posts_total": [20, 30, 40, 50], "t0_us_y": [10, 20, 30, 40],
        "n_posts_6h": [30, 90, 50, 200], "is_viral": [0, 1, 0, 1], "p_viral_M1": [0.1, 0.8, 0.4, None],
    }).to_csv(tmp_path / "t.csv", index=False)
    monkeypatch.setenv("TOPICS_CSV", str(tmp_path / "t.csv"))
    from api import main
    main._load.cache_clear()
    return TestClient(main.app)


def test_health(client):
    r = client.get("/health").json()
    assert r["status"] == "ok" and r["n_topics"] == 3          # la ligne sans probabilité est écartée


def test_topics_sorted_by_probability(client):
    ps = [t["p_viral"] for t in client.get("/topics").json()]
    assert ps == sorted(ps, reverse=True) and ps[0] == 0.8


def test_filters_and_alert_flag(client):
    assert [t["topic_id"] for t in client.get("/topics", params={"only_alerts": True}).json()] == [2]
    assert len(client.get("/topics", params={"min_p": 0.3}).json()) == 2
    assert len(client.get("/topics", params={"limit": 1}).json()) == 1
    assert client.get("/topics/2").json()["alert"] is True and client.get("/topics/1").json()["alert"] is False


def test_unknown_topic_and_bad_params(client):
    assert client.get("/topics/999").status_code == 404
    assert client.get("/topics", params={"min_p": 2}).status_code == 422


def test_missing_file_gives_503(monkeypatch):
    monkeypatch.setenv("TOPICS_CSV", "/nonexistent.csv")
    from api import main
    main._load.cache_clear()
    assert TestClient(main.app).get("/health").status_code == 503


def test_openapi_published(client):
    assert client.get("/openapi.json").json()["info"]["title"] == "PFA Viralité Bluesky"
