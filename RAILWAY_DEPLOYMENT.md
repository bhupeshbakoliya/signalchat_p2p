# Railway + Cloudflare Realtime TURN (preliminary lab)

## Architecture

- Railway: FastAPI signaling service (`/health`, `/ice-config`, `/ws`). It forwards only WebRTC SDP/ICE signaling messages.
- Cloudflare Realtime TURN: managed STUN/TURN infrastructure. Railway asks Cloudflare for short-lived ICE credentials; the desktop clients use the returned `iceServers` configuration.
- Python clients: establish WebRTC DataChannels directly when possible; use TURN only when direct ICE connectivity cannot be established.

Railway does not host Coturn and does not need public UDP ingress in this architecture.

## 1. Push to GitHub

Push the contents of this project directory (the directory containing `Dockerfile`, `pyproject.toml`, `railway.json`, and `p2p/`) to a GitHub repository.

## 2. Deploy on Railway

1. Railway -> New Project -> Deploy from GitHub Repo.
2. Select the repository.
3. Railway builds the included Dockerfile.
4. In the service Settings -> Networking, generate a public domain.
5. The app binds to `0.0.0.0:$PORT` using Railway's injected `PORT` variable. Healthcheck path is `/health`.

## 3. Add Railway variables

Set these in the Railway service Variables tab:

- `TURN_KEY_ID`: Cloudflare Realtime TURN key ID (`uid` / dashboard Token ID).
- `TURN_KEY_API_TOKEN`: Cloudflare Realtime TURN key secret (`secret` / dashboard API Token shown when creating the TURN key). This is NOT a general Cloudflare account API token.
- `TURN_CREDENTIAL_TTL=3600`
- `P2P_STUN_URLS=stun:stun.cloudflare.com:3478`
- `P2P_MAX_PEERS_PER_ROOM=2`
- `P2P_ROOM_TTL_SECONDS=3600`

Never put the TURN key secret in GitHub or in the desktop client. Railway stores it server-side. The server calls Cloudflare's `generate-ice-servers` endpoint and returns only short-lived credentials to clients.

## 4. Verify deployment

After deployment, suppose Railway gives you `https://YOUR-APP.up.railway.app`.

- `https://YOUR-APP.up.railway.app/health` should return `{"status":"ok", ...}`.
- `https://YOUR-APP.up.railway.app/ice-config` should return an `iceServers` array. When Cloudflare is configured correctly, it contains STUN and TURN entries, including temporary `username` and `credential` values.
- WebSocket URL for clients: `wss://YOUR-APP.up.railway.app/ws`.

Do not share the `/ice-config` response publicly; it contains temporary credentials (they expire, but should still be treated as secrets).

## 5. Preliminary limitations

- `/ice-config` is unauthenticated for this lab and has a small in-memory per-IP rate limit. Add authentication and stronger abuse controls before production.
- Room IDs are temporary rendezvous codes, not identity or authorization.
- Rooms are in-memory. Keep one Railway replica for the first tests; restarts clear rooms.
- If Cloudflare credential generation fails, the signaling path falls back to STUN-only configuration. Direct connectivity may still work, but TURN fallback will not.
- Cloudflare Realtime TURN standalone pricing is currently $0.05 per real-time GB outbound; it is free when used together with Cloudflare Realtime SFU. Check current pricing before sustained testing.
- `/health` only proves the API is running. It does not prove that TURN allocations or P2P connectivity work.

## 6. Local tests

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
cp .env.example .env
# Add the Cloudflare TURN key ID and secret to .env.
p2p-signal-server
```

Then in two terminals:

```bash
p2p-peer --server ws://127.0.0.1:8080/ws --room demo-1234 --name alice
p2p-peer --server ws://127.0.0.1:8080/ws --room demo-1234 --name bob
```

Run tests with `pytest -q`.
