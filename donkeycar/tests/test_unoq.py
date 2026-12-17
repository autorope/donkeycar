"""
Tests for the Arduino UNO Q bridge client.

No hardware, no arduino-router and no MCU: a fake socket speaks MsgPack-RPC
back, so these run anywhere.
"""
import queue
import socket
import threading

import pytest

msgpack = pytest.importorskip("msgpack")

from donkeycar.parts.unoq_bridge import (  # noqa: E402
    UnoQBridge, UnoQBridgeError, DEFAULT_ADDRESS, _coerce, reset_shared_bridges, shared_bridge,
    shared_pin_writer,
)


class FakeSocket:
    """
    Stands in for a socket to arduino-router.

    Requests are answered from `methods`; anything sent can be inspected in
    `sent`. `push()` injects a message as though the MCU had sent it.
    """

    def __init__(self, methods=None, answer_requests=True):
        self.methods = methods or {}
        self.answer_requests = answer_requests
        self.sent = []
        self._inbound = queue.Queue()
        self.closed = False

    # -- socket surface --
    def settimeout(self, t): pass

    def sendall(self, data):
        if self.closed:
            raise OSError("socket closed")
        unpacker = msgpack.Unpacker(raw=False)
        unpacker.feed(data)
        for msg in unpacker:
            self.sent.append(msg)
            if msg[0] == 0 and self.answer_requests:      # request
                _, msgid, method, params = msg
                if method in self.methods:
                    try:
                        self.push([1, msgid, None, self.methods[method](*params)])
                    except Exception as e:
                        self.push([1, msgid, str(e), None])
                else:
                    self.push([1, msgid, None, None])      # accept, e.g. $/register

    def recv(self, n):
        if self.closed:
            return b""
        item = self._inbound.get()
        return item if item is not None else b""

    def shutdown(self, how): pass

    def close(self):
        self.closed = True
        self._inbound.put(None)

    # -- test helpers --
    def push(self, message):
        self._inbound.put(msgpack.packb(message, use_bin_type=True))

    def requests_for(self, method):
        return [m for m in self.sent if m[0] == 0 and m[2] == method]

    def notifications_for(self, method):
        return [m for m in self.sent if m[0] == 2 and m[1] == method]


def make_bridge(sock, **kw):
    return UnoQBridge(address=DEFAULT_ADDRESS, timeout=2.0,
                      connect=lambda a, t: sock, **kw)


#
# ----- the bridge client -----
#
def test_call_round_trips_a_result():
    sock = FakeSocket({"set_pulse": lambda st, th: 0})
    b = make_bridge(sock)
    assert b.call("set_pulse", 1500, 1500) == 0
    req = sock.requests_for("set_pulse")[0]
    assert req[0] == 0 and req[2] == "set_pulse" and req[3] == [1500, 1500]
    b.close()


def test_call_uses_msgpack_rpc_framing():
    """[0, msgid, method, params] out; [1, msgid, error, result] back."""
    sock = FakeSocket({"ping": lambda v: v})
    b = make_bridge(sock)
    assert b.call("ping", 7) == 7
    kind, msgid, method, params = sock.requests_for("ping")[0]
    assert (kind, method, params) == (0, "ping", [7])
    assert isinstance(msgid, int)
    b.close()


def test_msgids_are_distinct_across_calls():
    sock = FakeSocket({"ping": lambda v: v})
    b = make_bridge(sock)
    for i in range(5):
        b.call("ping", i)
    ids = [m[1] for m in sock.requests_for("ping")]
    assert len(set(ids)) == 5
    b.close()


def test_remote_error_raises():
    def boom():
        raise ValueError("no such pin")
    sock = FakeSocket({"bad": boom})
    b = make_bridge(sock)
    with pytest.raises(UnoQBridgeError, match="no such pin"):
        b.call("bad")
    b.close()


def test_timeout_raises_rather_than_hanging():
    sock = FakeSocket(answer_requests=False)
    b = make_bridge(sock)
    with pytest.raises(UnoQBridgeError, match="Timed out"):
        b.call("never_answers", timeout=0.2)
    b.close()


def test_notify_sends_no_msgid_and_expects_no_reply():
    sock = FakeSocket()
    b = make_bridge(sock)
    b.notify("rc_input", 1500, 1500, 1000)
    assert sock.notifications_for("rc_input")[0] == [2, "rc_input", [1500, 1500, 1000]]
    b.close()


def test_provide_registers_with_the_router():
    """The MCU can only push to us if the router knows we handle it."""
    sock = FakeSocket()
    b = make_bridge(sock)
    b.provide("rc_input", lambda *a: None)
    assert sock.requests_for("$/register")[0][3] == ["rc_input"]
    b.close()


def test_pushed_notification_reaches_the_handler():
    sock = FakeSocket()
    b = make_bridge(sock)
    got = []
    seen = threading.Event()
    b.provide("rc_input", lambda st, th, md: (got.append((st, th, md)), seen.set()))
    sock.push([2, "rc_input", [1600, 1400, 1000]])
    assert seen.wait(2.0)
    assert got == [(1600, 1400, 1000)]
    b.close()


def test_inbound_request_is_answered():
    sock = FakeSocket()
    b = make_bridge(sock)
    b.provide("add", lambda a, c: a + c)
    sock.push([0, 42, "add", [2, 3]])
    for _ in range(200):
        replies = [m for m in sock.sent if m[0] == 1 and m[1] == 42]
        if replies:
            assert replies[0] == [1, 42, None, 5]
            break
        threading.Event().wait(0.01)
    else:
        pytest.fail("inbound request was never answered")
    b.close()


def test_unknown_inbound_notification_is_ignored():
    sock = FakeSocket()
    b = make_bridge(sock)
    sock.push([2, "nobody_handles_this", [1]])
    sock.push([2, "nobody_handles_this", [2]])
    assert b.call("$/register", "x") is None   # still responsive
    b.close()


@pytest.mark.parametrize("bad", [[], "not a list", [99, 1, 2, 3], [1, 2]])
def test_malformed_messages_do_not_kill_the_reader(bad):
    sock = FakeSocket({"ping": lambda: "ok"})
    b = make_bridge(sock)
    sock.push(bad)
    assert b.call("ping") == "ok"
    b.close()


def test_unprovide_stops_dispatch():
    sock = FakeSocket()
    b = make_bridge(sock)
    got = []
    b.provide("rc_input", lambda *a: got.append(a))
    b.unprovide("rc_input")
    sock.push([2, "rc_input", [1500, 1500, 1000]])
    threading.Event().wait(0.2)
    assert got == []
    b.close()


def test_unprovide_survives_a_router_without_unregister():
    """
    The arduino-router build on the tested board has no `$/unregister`.
    Dispatch must still stop, and it must not raise into a part's shutdown.
    """
    def refuse(*_a):
        raise ValueError("method $/unregister not available")
    sock = FakeSocket({"$/unregister": refuse})
    b = make_bridge(sock)
    got = []
    b.provide("rc_input", lambda *a: got.append(a))
    b.unprovide("rc_input")               # must not raise
    sock.push([2, "rc_input", [1500, 1500, 1000]])
    threading.Event().wait(0.2)
    assert got == []
    b.close()


def test_close_is_idempotent_and_blocks_further_calls():
    sock = FakeSocket({"ping": lambda: 1})
    b = make_bridge(sock)
    b.close()
    b.close()
    with pytest.raises(UnoQBridgeError):
        b.call("ping")


def test_unsupported_address_is_rejected():
    with pytest.raises(UnoQBridgeError, match="Unsupported bridge address"):
        UnoQBridge(address="serial:///dev/ttyHS1")


@pytest.mark.parametrize("address", [
    "tcp://localhost", "tcp://localhost:", "tcp://:7500", "tcp://", "tcp://localhost:http",
    "tcp://localhost:0", "tcp://localhost:65536", "tcp://localhost:-1", "tcp://localhost:7500/",
])
def test_malformed_tcp_address_is_rejected(address: str) -> None:
    with pytest.raises(UnoQBridgeError, match="expected tcp://host:port"):
        UnoQBridge(address=address)


def test_well_formed_tcp_address_connects() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with UnoQBridge(address=f"tcp://127.0.0.1:{port}"):
            connection, _ = server.accept()
            connection.close()


def test_context_manager_closes():
    sock = FakeSocket()
    with make_bridge(sock) as b:
        assert "open" in repr(b)
    assert sock.closed


MCU = {"keep_alive": lambda: [1, 0]}


#
# ----- one connection shared by every part -----
#
def test_reset_shared_bridges_closes_and_forgets(monkeypatch):
    import donkeycar.parts.unoq_bridge as unoq_bridge
    socks = []

    def fake_bridge(address):
        sock = FakeSocket(dict(MCU))
        socks.append(sock)
        return make_bridge(sock)

    monkeypatch.setattr(unoq_bridge, "UnoQBridge", fake_bridge)
    reset_shared_bridges()
    shared_pin_writer()
    reset_shared_bridges()
    assert socks[0].closed
    shared_pin_writer()
    assert len(socks) == 2      # a fresh connection after a reset
    reset_shared_bridges()


def test_shared_bridge_is_one_connection_per_address(monkeypatch):
    """
    The pin provider and the RC controller both reach the MCU; each asking
    for the shared connection must get the same one, not open another.
    """
    import donkeycar.parts.unoq_bridge as unoq_bridge
    opened = []

    def fake_bridge(address):
        b = make_bridge(FakeSocket({}))
        opened.append((address, b))
        return b

    monkeypatch.setattr(unoq_bridge, "UnoQBridge", fake_bridge)
    reset_shared_bridges()
    try:
        first = shared_bridge()
        assert shared_bridge() is first
        assert shared_bridge(DEFAULT_ADDRESS) is first
        other = shared_bridge("tcp://127.0.0.1:7500")
        assert other is not first
        assert [a for a, _ in opened] == [DEFAULT_ADDRESS, "tcp://127.0.0.1:7500"]
    finally:
        reset_shared_bridges()


def test_parts_and_shared_bridge_share_one_connection(monkeypatch):
    """
    A car uses UNOQ pins for its servo and ESC and an RC receiver on others.
    Both must land on the same connection, and the same pin writer.
    """
    from donkeycar.parts.controls import UnoQRCReceiver
    import donkeycar.parts.unoq_bridge as unoq_bridge
    opened = []

    def fake_bridge(address):
        b = make_bridge(FakeSocket(dict(MCU, rc_attach=lambda *pins: 0)))
        opened.append(b)
        return b

    monkeypatch.setattr(unoq_bridge, "UnoQBridge", fake_bridge)
    reset_shared_bridges()
    try:
        receiver = UnoQRCReceiver("UNOQ.D3", "UNOQ.D4")
        assert receiver.init()
        assert shared_bridge() is receiver._bridge
        assert shared_pin_writer() is receiver._writer
        assert len(opened) == 1
    finally:
        reset_shared_bridges()


#
# ----- command line argument handling -----
#
@pytest.mark.parametrize("given,expected", [
    ("1500", 1500), ("-1", -1), ("0", 0),
    ("1.5", 1.5), ("-0.25", -0.25),
    ("rc_input", "rc_input"), ("", ""),
    ("[2,32768,5,0]", [2, 32768, 5, 0]), ("[]", []),
    ("[not json", "[not json"),
])
def test_cli_coerces_numeric_arguments(given, expected):
    """
    Shell arguments arrive as strings, but pin_mode needs numbers -- sending
    "1500" instead of 1500 would be a type error at the MCU.
    """
    result = _coerce(given)
    assert result == expected
    assert type(result) is type(expected)
