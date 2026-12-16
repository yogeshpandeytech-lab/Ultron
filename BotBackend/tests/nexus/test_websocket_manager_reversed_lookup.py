"""
Unit tests verifying that WebSocketManager iterates reversed(list(_connections.values()))
to return the freshest active connection for a given device_id or db_connection_id.
"""

from app.communication.websocket_manager import Connection, WebSocketManager


def test_websocket_manager_reversed_lookup_returns_freshest_connection():
    """
    Case: websocket_manager iterates reversed(list(_connections.values()))
    to ensure the freshest active connection is returned rather than stale orphaned ones.
    """
    mgr = WebSocketManager()

    # Simulate older connection for device 'device-alpha'
    old_conn = Connection(
        socket=None,  # type: ignore
        user_id="1",
        channel="nexus",
        device_id="device-alpha",
        db_connection_id=10,
        is_authenticated_device=True,
    )
    # Simulate newer connection for device 'device-alpha' (after reconnect/refresh)
    new_conn = Connection(
        socket=None,  # type: ignore
        user_id="1",
        channel="nexus",
        device_id="device-alpha",
        db_connection_id=10,
        is_authenticated_device=True,
    )

    mgr._connections["conn-old"] = old_conn
    mgr._connections["conn-new"] = new_conn

    # Must return new_conn (freshest), not old_conn
    assert mgr.get_device_connection("device-alpha") is new_conn
    assert mgr.get_connection_by_db_id(10) is new_conn
