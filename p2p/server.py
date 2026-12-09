from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import defaultdict, deque
from typing import Any

import aiohttp
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("signalchat.p2p")

app = FastAPI(title="SignalChat P2P Signaling", version="0.1.0")

MAX_PEERS = int(os.getenv("P2P_MAX_PEERS_PER_ROOM", "2"))
ROOM_TTL = int(os.getenv("P2P_ROOM_TTL_SECONDS", "3600"))
TURN_KEY_ID = os.getenv("TURN_KEY_ID", "").strip()
TURN_KEY_API_TOKEN = os.getenv("TURN_KEY_API_TOKEN", "").strip()
TURN_CREDENTIAL_TTL = int(os.getenv("TURN_CREDENTIAL_TTL", "3600"))
STUN_URLS = [u.strip() for u in os.getenv(
    "P2P_STUN_URLS", "stun:stun.cloudflare.com:3478"
).split(",") if u.strip()]

# Single-process, in-memory rooms and rate limits for this preliminary test.
rooms: dict[str, dict[str, Any]] = {}
room_lock = asyncio.Lock()
ice_requests: dict[str, deque[float]] = defaultdict(deque)
ice_rate_limit_lock = asyncio.Lock()
ICE_REQUESTS_PER_MINUTE = int(os.getenv("ICE_CONFIG_RATE_LIMIT_PER_MINUTE", "20"))


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "service": "p2p-signaling", "rooms": len(rooms)}


async def check_ice_rate_limit(request: Request) -> None:
    client_ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    async with ice_rate_limit_lock:
        requests = ice_requests[client_ip]
        while requests and now - requests[0] >= 60:
            requests.popleft()
        if len(requests) >= ICE_REQUESTS_PER_MINUTE:
            raise HTTPException(status_code=429, detail="Too many ICE configuration requests")
        requests.append(now)


async def cloudflare_ice_servers() -> list[dict[str, Any]]:
    if not TURN_KEY_ID or not TURN_KEY_API_TOKEN:
        return [{"urls": STUN_URLS}]

    url = (
        "https://rtc.live.cloudflare.com/v1/turn/keys/"
        f"{TURN_KEY_ID}/credentials/generate-ice-servers"
    )
    headers = {
        "Authorization": f"Bearer {TURN_KEY_API_TOKEN}",
        "Content-Type": "application/json",
    }
    timeout = aiohttp.ClientTimeout(total=12)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                url, headers=headers, json={"ttl": TURN_CREDENTIAL_TTL}
            ) as response:
                body = await response.text()
                if response.status >= 400:
                    log.error("Cloudflare TURN API returned %s: %s",
                              response.status, body[:500])
                    raise HTTPException(
                        status_code=502,
                        detail="Cloudflare TURN credential generation failed",
                    )
                data = json.loads(body)
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        log.exception("Could not obtain Cloudflare ICE credentials")
        raise HTTPException(
            status_code=502, detail="Could not contact Cloudflare TURN API"
        ) from exc

    servers = data.get("iceServers")
    if not isinstance(servers, list) or not servers:
        log.error("Cloudflare response did not contain iceServers")
        raise HTTPException(status_code=502, detail="Invalid ICE server response")

    # Cloudflare normally includes STUN already. Add configured STUN only if absent.
    has_stun = any(
        any(str(url).startswith("stun:") for url in
            (item.get("urls", []) if isinstance(item.get("urls"), list)
             else [item.get("urls", "")]))
        for item in servers if isinstance(item, dict)
    )
    result = list(servers)
    if STUN_URLS and not has_stun:
        result.append({"urls": STUN_URLS})
    return result


@app.get("/ice-config")
async def ice_config(request: Request) -> dict[str, Any]:
    await check_ice_rate_limit(request)
    return {"iceServers": await cloudflare_ice_servers()}


async def remove_peer(room_id: str, websocket: WebSocket) -> None:
    async with room_lock:
        room = rooms.get(room_id)
        if not room:
            return
        peers = room["peers"]
        peers.pop(websocket, None)
        if not peers:
            rooms.pop(room_id, None)


@app.websocket("/ws/{room_id}")
async def signaling(websocket: WebSocket, room_id: str) -> None:
    room_id = room_id.strip()
    if not room_id or len(room_id) > 96:
        await websocket.close(code=1008, reason="Invalid room ID")
        return

    await websocket.accept()
    async with room_lock:
        now = time.time()
        stale = [
            rid for rid, room in rooms.items()
            if not room["peers"] and now - room["created"] > ROOM_TTL
        ]
        for rid in stale:
            rooms.pop(rid, None)

        room = rooms.setdefault(room_id, {"created": now, "peers": {}})
        if len(room["peers"]) >= MAX_PEERS:
            await websocket.close(code=1013, reason="Room is full")
            return
        peer_name = f"peer-{len(room['peers']) + 1}"
        room["peers"][websocket] = peer_name
        existing = [ws for ws in room["peers"] if ws is not websocket]

    try:
        await websocket.send_json({
            "type": "joined",
            "room": room_id,
            "peer": peer_name,
            "peers": len(existing) + 1,
        })
        for other in existing:
            try:
                await other.send_json({"type": "peer-joined", "peer": peer_name})
            except Exception:
                log.debug("Could not notify existing peer", exc_info=True)

        while True:
            message = await websocket.receive_json()
            if not isinstance(message, dict):
                continue
            kind = message.get("type")
            if kind == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            if kind not in {"offer", "answer", "ice", "hangup"}:
                await websocket.send_json({
                    "type": "error", "message": "Unsupported signaling message"
                })
                continue

            # Only forward signaling payloads; application chat data must use
            # the WebRTC DataChannel, not this server.
            payload = {
                "type": kind,
                "from": peer_name,
                "payload": message.get("payload"),
            }
            async with room_lock:
                recipients = [
                    ws for ws in rooms.get(room_id, {}).get("peers", {})
                    if ws is not websocket
                ]
            for recipient in recipients:
                try:
                    await recipient.send_json(payload)
                except Exception:
                    log.debug("Failed forwarding signaling message", exc_info=True)

    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("Signaling websocket error")
    finally:
        await remove_peer(room_id, websocket)
        async with room_lock:
            others = list(rooms.get(room_id, {}).get("peers", {}))
        for other in others:
            try:
                await other.send_json({"type": "peer-left", "peer": peer_name})
            except Exception:
                pass


def main() -> None:
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run("p2p.server:app", host="0.0.0.0", port=port, proxy_headers=True)


if __name__ == "__main__":
    main()
