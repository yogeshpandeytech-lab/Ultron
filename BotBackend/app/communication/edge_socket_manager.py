# app/communication/edge_socket_manager.py
from fastapi import WebSocket

from app.communication.websocket_manager import Connection, websocket_manager


class ConnectionManager:
	"""Compatibility facade for the audio websocket during migration."""

	@property
	def active_connections(self) -> list[WebSocket]:
		return websocket_manager.active_connections

	async def connect(self, websocket: WebSocket) -> Connection:
		connection = await websocket_manager.connect(
			websocket,
			channel="audio",
		)
		await self.send_json(
			{"type": "system", "status": "connected", "message": "NEXUS Core Online."},
			websocket,
		)
		return connection

	def disconnect(self, websocket: WebSocket) -> None:
		websocket_manager.disconnect(websocket)

	def _connection(self, websocket: WebSocket) -> Connection:
		return websocket_manager.get_connection(websocket)

	async def send_json(self, message: dict, websocket: WebSocket) -> None:
		await websocket_manager.send_json(self._connection(websocket), message)

	async def send_audio_bytes(self, audio_bytes: bytes, websocket: WebSocket) -> None:
		await websocket_manager.send_bytes(self._connection(websocket), audio_bytes)


manager = ConnectionManager()