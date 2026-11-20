"""WS /ws/live: the dashboard's live feed. See backend/live.py for the frames."""

from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

router = APIRouter(tags=["live"])


@router.websocket("/ws/live")
async def live_feed(websocket: WebSocket):
    # CORS does not protect WebSockets, so check the Origin ourselves. Non-browser clients send none and are allowed.
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in websocket.app.state.settings.cors_origins:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    poller = websocket.app.state.live
    await poller.manager.connect(websocket, poller.snapshot_frame())
    try:
        while True:
            await websocket.receive_text()  # the client sends nothing we need; this notices when it disconnects
    except WebSocketDisconnect:
        pass
    finally:
        poller.manager.disconnect(websocket)
