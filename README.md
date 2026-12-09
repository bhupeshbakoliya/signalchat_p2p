# SignalChat P2P Preliminary Networking Lab

A small Python WebRTC text-data connectivity lab. Railway hosts the FastAPI signaling service. Cloudflare Realtime supplies STUN/TURN. P2P application data travels over WebRTC DataChannels; Railway forwards only SDP/ICE negotiation messages.

## Scope

Included:
- `GET /health`: Railway health check.
- `GET /ice-config`: returns Cloudflare-generated short-lived ICE credentials, or STUN-only configuration when TURN is not configured.
- `WS /ws/{room_id}`: two-peer room signaling for offers, answers, ICE messages, hangup and ping.
- Two-peer Python `aiortc` terminal client for text DataChannel testing.
- Per-IP in-memory rate limit on `/ice-config`.

Not included: accounts, contact directory, persistent database, chat history, application-level E2EE, GUI, file/media transfer.

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
cp .env.example .env
# Optionally fill TURN_KEY_ID and TURN_KEY_API_TOKEN in .env.
# Never commit .env.
p2p-signal-server
```

Check:
- `http://127.0.0.1:8080/health`
- `http://127.0.0.1:8080/ice-config`

Open two terminals:

```bash
p2p-peer --server http://127.0.0.1:8080 --room demo-1234 --name alice
p2p-peer --server http://127.0.0.1:8080 --room demo-1234 --name bob
```

When the DataChannel opens, type text and press Enter. Use `/quit` to exit.

For a TURN-only allocation test, use `--force-relay` on both clients. This requires Cloudflare TURN credentials to be configured on the server.

## Railway deployment

1. Push the contents of this project directory (the directory containing `Dockerfile`, `pyproject.toml`, `railway.json`, and `p2p/`) to GitHub.
2. Railway: New Project -> Deploy from GitHub Repo -> select this repository.
3. Generate a public domain under service Settings -> Networking.
4. Add Railway service variables:
   - `TURN_KEY_ID`: Cloudflare Realtime TURN key ID (`uid` / dashboard Token ID).
   - `TURN_KEY_API_TOKEN`: Cloudflare TURN key secret (`secret` shown once when the TURN key is created). This is not a general Cloudflare account API token.
   - `TURN_CREDENTIAL_TTL=3600`
   - `P2P_STUN_URLS=stun:stun.cloudflare.com:3478`
   - `P2P_MAX_PEERS_PER_ROOM=2`
   - `P2P_ROOM_TTL_SECONDS=3600`
   - `ICE_CONFIG_RATE_LIMIT_PER_MINUTE=20`
5. Railway injects `PORT`; the app binds to `0.0.0.0:$PORT`.
6. Verify `https://YOUR-DOMAIN/health` and `https://YOUR-DOMAIN/ice-config`.
7. Client signaling URL: `wss://YOUR-DOMAIN/ws/ROOM_ID`.

## Preliminary security and scaling limits

- `/ice-config` is unauthenticated in this lab and uses an in-memory per-IP rate limit. Add authentication, stronger abuse controls and monitoring before production.
- Room IDs are temporary rendezvous identifiers, not authentication. Anyone who knows a room ID may try to join it.
- Rooms and rate limits are in memory. Use one Railway replica for this preliminary test; restarts clear room state.
- TURN credentials are short-lived and returned to clients. The long-lived TURN key ID/secret stay on Railway.
- The signaling service forwards only negotiation messages. Send application text through the WebRTC DataChannel, not the signaling WebSocket.
- This is a connectivity prototype, not yet a secure messenger. It does not implement the SignalChat E2EE protocol.

## Tests

```bash
pytest -q
```

## Cloudflare TURN pricing

Cloudflare's standalone Realtime TURN service is billed at $0.05 per real-time GB outbound. Its free TURN usage applies when used together with Cloudflare Realtime SFU; STUN is separate. Check current Cloudflare pricing before sustained relay testing.
