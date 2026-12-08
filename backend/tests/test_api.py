from fastapi.testclient import TestClient
from backend.app.main import create_app


def test_api_demo_live_and_schedule(tmp_path):
    app = create_app(tmp_path / 'api.db', bot_token='', allowed=[], jobs=False)
    with TestClient(app) as client:
        assert client.get('/api/health').json()['ok']
        live = client.get('/api/events').json()['entries']
        assert len(live) == 186
        assert all(e['verificationStatus'] != 'verified' for e in live)
        demo = client.get('/api/events?dataset=demo').json()['entries']
        assert any(e['verificationStatus'] == 'verified' for e in demo)
        plan = client.post('/api/weekly-plan', headers={'X-Media-Intel': 'local'}, json={'dataset': 'demo', 'cities': ['spb'], 'services': ['local']}).json()
        assert plan['eventCount'] == 1
        assert 'ДЕМО' in plan['text']
        status = client.get('/api/telegram/status').json()
        assert not status['configured']
        assert 'test-token' not in str(status)
        assert client.put('/api/telegram/schedule', headers={'X-Media-Intel': 'local'}, json={'hour': 10, 'minute': 30}).json()['schedule'] == {'hour': 10, 'minute': 30}
        assert client.put('/api/telegram/schedule', headers={'X-Media-Intel': 'local'}, json={'hour': 27}).status_code == 422
        assert client.post('/api/weekly-plan', json={}).status_code == 403
        assert client.post('/api/weekly-plan', headers={'X-Media-Intel': 'local', 'Origin': 'https://evil.example'}, json={}).status_code == 403
