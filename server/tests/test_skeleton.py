from fastapi.testclient import TestClient

from app.main import app


def test_health():
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "database": "ok"}


def test_walking_skeleton_is_traceable():
    with TestClient(app) as client:
        response = client.post("/api/v1/skeleton/run")
        assert response.status_code == 200, response.text
        data = response.json()

        assert data["metrics"]["visibility_score"]["value"] == 60.0
        assert data["metrics"]["mention_rate"]["value"] == 100.0
        assert data["metrics"]["top1_rate"]["value"] == 0.0
        assert data["metrics"]["top3_rate"]["value"] == 100.0
        assert data["metrics"]["visibility_score"]["sample_count"] == 1

        snapshot_response = client.get(
            f"/api/v1/snapshots/{data['snapshot_id']}"
        )
        assert snapshot_response.status_code == 200, snapshot_response.text
        snapshot = snapshot_response.json()

        self_items = [
            item
            for item in snapshot["recommendations"]
            if item["brand"] == "协研台"
        ]
        assert len(self_items) == 1
        self_item = self_items[0]
        assert self_item["rank"] == 2
        assert self_item["cited"] is False

        assert snapshot["citations"], "快照必须至少有一条引用"
        assert snapshot["trace"], "快照必须保留检索轨迹"
        selected = [item for item in snapshot["trace"] if item["selected"]]
        cited = [item for item in snapshot["trace"] if item["cited"]]
        assert selected, "至少一个片段进入候选集"
        assert cited, "至少一个片段被答案引用"
        assert all(item["chunk_id"] for item in selected)

        if self_item["rank"] == 1 and self_item["cited"]:
            score = 1.0
        elif self_item["rank"] <= 3:
            score = 0.6
        else:
            score = 0.3
        assert round(score * 100, 1) == data["metrics"]["visibility_score"]["value"]

        metrics_response = client.get(f"/api/v1/runs/{data['run_id']}/metrics")
        assert metrics_response.status_code == 200
        assert metrics_response.json()["brand_name"] == "协研台"
        assert (
            metrics_response.json()["metrics"]["visibility_score"]["value"]
            == 60.0
        )


def test_snapshot_not_found():
    with TestClient(app) as client:
        response = client.get("/api/v1/snapshots/does-not-exist")
        assert response.status_code == 404