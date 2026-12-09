# Railway + Cloudflare Realtime TURN deployment

## Architecture

- Railway: FastAPI signaling service (`/health`, `/ice-config`, `/ws/{room_id}`). It forwards only WebRTC SDP/ICE negotiation messages.
- Cloudflare Realtime TURN: managed STUN/TURN infrastructure. Railway requests short-lived ICE credentials; Python clients use the returned `iceServers`.
- Python clients: establish a WebRTC DataChannel directly when possible; TURN is used when ICE selects a relay candidate.

Railway does not host Coturn and does not need public UDP ingress in this architecture.

## Deploy

1. Push the project root (with `Dockerfile`, `pyproject.toml`, `railway.json`, and `p2p/`) to GitHub.
2. Railway -> New Project -> Deploy from GitHub Repo -> select the repository.
3. In service Settings -> Networking, generate a public domain.
4. Railway injects `PORT`; the server binds to `0.0.0.0:$PORT`. Healthcheck path is `/health`.

## Railway variables

Set:

- `TURN_KEY_ID`: Cloudflare Realtime TURN key ID (`uid`).
- `TURN_KEY_API_TOKEN`: TURN key secret (`secret`, shown once when the key is created). This is not a general Cloudflare account API token.
- `TURN_CREDENTIAL_TTL=3600`
- `P2P_STUN_URLS=stun:stun.cloudflare.com:3478`
- `P2P_MAX_PEERS_PER_ROOM=2`
- `P2P_ROOM_TTL_SECONDS=3600`
- `ICE_CONFIG_RATE_LIMIT_PER_MINUTE=20`

Never put the TURN secret in GitHub or the desktop client.

## Verify

If Railway gives a domain such as `https://YOUR-APP.up.railway.app`:

- `https://YOUR-APP.up.railway.app/health` should return `{"status":"ok", ...}`.
- `https://YOUR-APP.up.railway.app/ice-config` should return an `iceServers` array. With Cloudflare credentials configured, it includes temporary TURN credentials.
- WebSocket URL pattern: `wss://YOUR-APP.up.railway.app/ws/ROOM_ID`.

Test with two clients on different networks:

```bash
p2p-peer --server https://YOUR-APP.up.railway.app --room test-123 --name alice
p2p-peer --server https://YOUR-APP.up.railway.app --room test-123 --name bob
```

Use `--force-relay` on both clients to test TURN-only connectivity. Do not expose or post the `/ice-config` response; it contains temporary TURN credentials.

## Limitations

- `/ice-config` is unauthenticated in this preliminary lab and protected only by a basic in-memory per-IP rate limit.
- Room IDs are rendezvous identifiers, not identity or authorization.
- Rooms and rate limits are in-memory. Keep one Railway replica for this test.
- The /health endpoint only proves the API is running. It does not prove TURN allocation or P2P connectivity.
- Cloudflare standalone TURN is billed at $0.05 per real-time GB outbound. It is free when used together with Cloudflare Realtime SFU. Check current pricing before sustained testing.
