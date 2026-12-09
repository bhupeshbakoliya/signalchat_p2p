from __future__ import annotations

import argparse
import asyncio
import json
import logging
from urllib.parse import urlparse

import aiohttp
from aiortc import (
    RTCConfiguration,
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
)

log = logging.getLogger("signalchat.peer")


def signaling_sdp(args: argparse.Namespace, pc: RTCPeerConnection) -> str:
    """Return gathered SDP, optionally advertising only TURN relay candidates."""
    sdp = pc.localDescription.sdp if pc.localDescription else ""
    if not args.force_relay:
        return sdp

    lines = sdp.splitlines()
    relay_lines = [
        line for line in lines
        if line.startswith("a=candidate:") and " typ relay" in line
    ]
    if not relay_lines:
        raise RuntimeError(
            "No TURN relay candidate was gathered. Check Cloudflare TURN credentials "
            "and network access to the TURN endpoint."
        )

    # Both peers use --force-relay to exchange relay candidates only. This
    # prevents ICE from negotiating a host/server-reflexive path for this test.
    filtered = [
        line for line in lines
        if not line.startswith("a=candidate:")
        or " typ relay" in line
    ]
    return "\\r\\n".join(filtered) + "\\r\\n"


def websocket_url(server: str, room: str) -> str:
    parsed = urlparse(server)
    scheme = {"http": "ws", "https": "wss", "ws": "ws", "wss": "wss"}.get(parsed.scheme)
    if not scheme:
        raise ValueError("Server must start with http://, https://, ws:// or wss://")
    return f"{scheme}://{parsed.netloc}/ws/{room}"


async def fetch_ice_configuration(session: aiohttp.ClientSession, server: str,
                                  force_relay: bool) -> RTCConfiguration:
    parsed = urlparse(server)
    scheme = "https" if parsed.scheme in {"https", "wss"} else "http"
    url = f"{scheme}://{parsed.netloc}/ice-config"
    async with session.get(url) as response:
        response.raise_for_status()
        data = await response.json()

    ice_servers = []
    for item in data.get("iceServers", []):
        urls = item.get("urls", [])
        if isinstance(urls, str):
            urls = [urls]
        if force_relay:
            urls = [u for u in urls if u.startswith(("turn:", "turns:"))]
            if not urls:
                continue
        if urls:
            ice_servers.append(RTCIceServer(
                urls=urls,
                username=item.get("username"),
                credential=item.get("credential"),
            ))

    if force_relay and not ice_servers:
        raise RuntimeError(
            "No TURN servers were returned. Check Cloudflare credentials on Railway."
        )
    if not ice_servers:
        raise RuntimeError("The signaling server returned no usable ICE servers.")

    return RTCConfiguration(iceServers=ice_servers)


async def run_client(args: argparse.Namespace) -> None:
    timeout = aiohttp.ClientTimeout(
        total=None, connect=20, sock_connect=20, sock_read=None
    )
    async with aiohttp.ClientSession(timeout=timeout) as session:
        configuration = await fetch_ice_configuration(
            session, args.server, args.force_relay
        )
        ws_url = websocket_url(args.server, args.room)
        pc = RTCPeerConnection(configuration=configuration)
        data_channel = None
        offer_started = False
        connected = asyncio.Event()

        def on_channel(channel) -> None:
            nonlocal data_channel
            data_channel = channel

            @channel.on("open")
            def on_open() -> None:
                print("\n[connected] Text data channel is open. Type messages; /quit exits.")
                connected.set()

            @channel.on("message")
            def on_message(message) -> None:
                if isinstance(message, str):
                    print(f"\n[{args.name} received] {message}")
                    print("> ", end="", flush=True)

            @channel.on("close")
            def on_close() -> None:
                print("\n[data channel closed]")

        @pc.on("datachannel")
        def on_datachannel(channel) -> None:
            on_channel(channel)

        @pc.on("connectionstatechange")
        async def on_connectionstatechange() -> None:
            print(f"\n[WebRTC] connection state: {pc.connectionState}")
            if pc.connectionState == "connected":
                try:
                    stats = await pc.getStats()
                    for report in stats.values():
                        if (
                            report.type == "candidate-pair"
                            and getattr(report, "state", None) == "succeeded"
                            and getattr(report, "nominated", False)
                        ):
                            local = stats.get(report.localCandidateId)
                            remote = stats.get(report.remoteCandidateId)
                            local_type = getattr(local, "candidateType", "unknown")
                            remote_type = getattr(remote, "candidateType", "unknown")
                            print(
                                f"[ICE path] local={local_type}, remote={remote_type}; "
                                f"{'TURN relay selected' if 'relay' in (local_type, remote_type) else 'direct path'}"
                            )
                            break
                except Exception:
                    log.debug("Could not inspect selected ICE candidate pair", exc_info=True)
            if pc.connectionState in {"failed", "closed"}:
                connected.clear()

        async with session.ws_connect(ws_url, heartbeat=25) as ws:
            async def input_sender() -> None:
                while not ws.closed:
                    await connected.wait()
                    line = await asyncio.to_thread(input, "> ")
                    if line.strip() == "/quit":
                        await ws.close()
                        return
                    if data_channel is not None and data_channel.readyState == "open":
                        data_channel.send(line)

            sender_task = asyncio.create_task(input_sender())
            print(f"Joined room '{args.room}' as {args.name}. Waiting for another peer...")
            async for message in ws:
                if message.type != aiohttp.WSMsgType.TEXT:
                    if message.type in {aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                        break
                    continue

                event = json.loads(message.data)
                kind = event.get("type")

                if kind == "joined":
                    print(f"Signaling connected. Peers in room: {event.get('peers')}")
                elif kind == "peer-joined" and not offer_started:
                    offer_started = True
                    data_channel = pc.createDataChannel("signalchat-text")
                    on_channel(data_channel)

                    offer = await pc.createOffer()
                    await pc.setLocalDescription(offer)
                    await ws.send_json({
                        "type": "offer",
                        "payload": {
                            "sdp": signaling_sdp(args, pc),
                            "type": pc.localDescription.type,
                        },
                    })
                    print("Sent WebRTC offer.")
                elif kind == "offer":
                    payload = event.get("payload") or {}
                    await pc.setRemoteDescription(RTCSessionDescription(
                        sdp=payload["sdp"], type=payload["type"]
                    ))
                    answer = await pc.createAnswer()
                    await pc.setLocalDescription(answer)
                    require_relay_candidate(args, pc)
                    await ws.send_json({
                        "type": "answer",
                        "payload": {
                            "sdp": pc.localDescription.sdp,
                            "type": pc.localDescription.type,
                        },
                    })
                    print("Received offer and sent answer.")
                elif kind == "answer":
                    payload = event.get("payload") or {}
                    await pc.setRemoteDescription(RTCSessionDescription(
                        sdp=payload["sdp"], type=payload["type"]
                    ))
                    print("Received WebRTC answer.")
                elif kind == "peer-left":
                    print("The other peer left the room.")
                elif kind == "error":
                    print(f"Signaling error: {event.get('message')}")

                # aiortc gathers ICE candidates as part of setLocalDescription;
                # the SDP sent above therefore contains its gathered candidates.

            sender_task.cancel()
            try:
                await sender_task
            except asyncio.CancelledError:
                pass
            await pc.close()


async def interactive_sender(args: argparse.Namespace) -> None:
    # Keep user input independent from the WebSocket receiver task.
    await run_client(args)


def main() -> None:
    parser = argparse.ArgumentParser(description="SignalChat two-peer text P2P test client")
    parser.add_argument("--server", required=True,
                        help="Railway base URL, e.g. https://app.up.railway.app")
    parser.add_argument("--room", required=True, help="Shared room ID")
    parser.add_argument("--name", default="peer", help="Display name")
    parser.add_argument("--force-relay", action="store_true",
                        help="Require a TURN relay candidate to be gathered; direct path may still be selected")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(run_client(args))
    except KeyboardInterrupt:
        print("\nExiting.")


if __name__ == "__main__":
    main()
