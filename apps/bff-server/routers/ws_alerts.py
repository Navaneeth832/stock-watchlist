from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from ws import AlertWebSocketManager

router = APIRouter(tags=["WebSocket Alerts"])


@router.websocket("/ws/alerts")
async def alerts_websocket(websocket: WebSocket) -> None:
    """Stream real-time alert.triggered notifications to connected clients."""
    manager: AlertWebSocketManager | None = getattr(
        websocket.app.state,
        "alert_manager",
        None,
    )
    if manager is None:
        manager = AlertWebSocketManager()
        websocket.app.state.alert_manager = manager

    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
