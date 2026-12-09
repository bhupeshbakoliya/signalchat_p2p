# SignalChat P2P Preliminary Networking Lab

A small Python WebRTC connectivity lab. Railway hosts only the FastAPI signaling service. Cloudflare Realtime supplies STUN/TURN. Peer-to-peer application data travels over WebRTC DataChannels; the signaling service forwards only SDP/ICE negotiation messages.

## Scope

Included now:
- `GET /health` Railway health check.
- `GET /ice-config` returns Cloudflare-generated short-lived ICE credentials (or STUN-only config if TURN is not configured).
- `WS /ws` two-peer room signaling for `join`, `offer`, `answer`, `ice`, `hangup`, and `ping`.
- Two-peer Python `aiortc` terminal client.

Not included yet: accounts, contact directory, database, chat history, E2EE protocol, GUI, file/media transfer.

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
cp .env.example .env
# Fill TURN_KEY_ID and TURN_KEY_API_TOKEN in .env; never commit .env.
p2p-signal-server
```

Check `http://127.0.0.1:8080/health` and `http://127.0.0.1:8080/ice-config`.

Open two terminals and run:

```bash
p2p-peer --server ws://127.0.0.1:8080/ws --room demo-1234 --name alice
p2p-peer --server ws://127.0.0.1:8080/ws --room demo-1234 --name bob
```

## Railway deployment

1. Push this directory to a GitHub repository.
2. Railway: New Project -> Deploy from GitHub Repo -> select the repository.
3. Generate a public domain under service Settings -> Networking.
4. Add Railway variables:
   - `TURN_KEY_ID` = Cloudflare Realtime TURN key `uid` / Token ID.
   - `TURN_KEY_API_TOKEN` = Cloudflare TURN key `secret` / API Token shown once when the TURN key was created. This is not a general Cloudflare account API token.
   - `TURN_CREDENTIAL_TTL` = `3600`.
   - `P2P_STUN_URLS` = `stun:stun.cloudflare.com:3478`.
   - `P2P_MAX_PEERS_PER_ROOM` = `2`.
5. Redeploy. Railway injects `PORT`; the app binds to `0.0.0.0:$PORT`.
6. Verify `https://YOUR-DOMAIN/health` and `https://YOUR-DOMAIN/ice-config`.

The WebSocket URL is `wss://YOUR-DOMAIN/ws`.

## Important preliminary security limits

- `/ice-config` is unauthenticated for this lab and has a basic in-memory per-IP rate limit. Do not expose it as a production endpoint until authentication, stricter abuse controls, and monitoring are added.
- Room IDs are temporary rendezvous identifiers, not authentication. Anyone who knows a room ID may attempt to join it.
- In-memory rooms disappear on restart and do not work reliably across multiple Railway replicas. Use one replica for this lab.
- TURN credentials are short-lived and returned to clients. The long-lived TURN key ID/secret never leave Railway.
- The signaling server is not a chat-message relay. Do not send chat content through its WebSocket signaling channel.

## Tests

```bash
pytest -q
```

## Cloudflare TURN pricing note

Cloudflare's standalone Realtime TURN service is currently priced at $0.05 per real-time GB outbound. It is free when used together with Cloudflare Realtime SFU. STUN is separate. Check Cloudflare's current pricing before sustained relay testing.
