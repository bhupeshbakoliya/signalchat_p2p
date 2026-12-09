from fastapi.testclient import TestClient
from p2p.server import app

client = TestClient(app)

def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

def test_ice_config_without_turn_secret(monkeypatch):
    monkeypatch.setattr("p2p.server.TURN_KEY_ID", "")
    monkeypatch.setattr("p2p.server.TURN_KEY_API_TOKEN", "")
    response = client.get("/ice-config")
    assert response.status_code == 200
    assert response.json()["iceServers"][0]["urls"]

def test_ws_join_and_ping():
    with client.websocket_connect("/ws/room-test") as ws:
        joined = ws.receive_json()
        assert joined["type"] == "joined"
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
