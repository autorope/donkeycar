"""
Tests for the Arduino UNO Q bridge client and drive train.

No hardware, no arduino-router and no MCU: a fake socket speaks MsgPack-RPC
back, so these run anywhere.
"""
import queue
import threading
import time
import types

import pytest

msgpack = pytest.importorskip("msgpack")

from donkeycar.parts.unoq_bridge import (  # noqa: E402
    UnoQBridge, UnoQBridgeError, DEFAULT_ADDRESS, _coerce, shared_bridge,
)
from donkeycar.parts.unoq import (  # noqa: E402
    UnoQRcHatController, reset_shared_bridges,
)
from .unoq_fake import wait_until  # noqa: E402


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


def test_context_manager_closes():
    sock = FakeSocket()
    with make_bridge(sock) as b:
        assert "open" in repr(b)
    assert sock.closed


#
# ----- the dri#
# ----- the RC controller -----
#
MCU = {"keep_alive": lambda: [1, 0], "rc_attach": lambda st, th, mode: 0,
       "rc_detach": lambda: 0}


def cfg_stub(**over):
    c = types.SimpleNamespace(
        UNOQ_BRIDGE_ADDRESS=DEFAULT_ADDRESS,
        UNOQ_MAX_FORWARD=2000,
        UNOQ_STOPPED_PWM=1500,
        UNOQ_MAX_REVERSE=1000,
    )
    for k, v in over.items():
        setattr(c, k, v)
    return c


@pytest.fixture
def controller_pair():
    sock = FakeSocket(dict(MCU))
    b = make_bridge(sock)
    c = UnoQRcHatController(cfg_stub(), bridge=b)
    yield c, sock
    c.shutdown()
    b.close()


def test_controller_turns_on_capture_for_the_default_pins(controller_pair):
    """D3, D4 and D6: where the old unoq_rc_hat sketch read a receiver."""
    c, sock = controller_pair
    assert sock.requests_for("rc_attach")[0][3] == [3, 4, 6]


def test_controller_capture_pins_come_from_config():
    sock = FakeSocket(dict(MCU))
    b = make_bridge(sock)
    c = UnoQRcHatController(cfg_stub(UNOQ_RC_STEERING_PIN="UNOQ.A0",
                                     UNOQ_RC_THROTTLE_PIN="UNOQ.D12",
                                     UNOQ_RC_MODE_PIN=None), bridge=b)
    assert sock.requests_for("rc_attach")[0][3] == [14, 12, -1]
    c.shutdown()
    b.close()


@pytest.mark.parametrize("over,message", [
    ({"UNOQ_RC_STEERING_PIN": "UNOQ.D22"}, "Valid: D0"),
    ({"UNOQ_RC_STEERING_PIN": "RPI_GPIO.BOARD.3"}, "must be a UNOQ pin"),
    ({"UNOQ_RC_THROTTLE_PIN": None}, "must name a pin"),
    ({"UNOQ_RC_MODE_PIN": "UNOQ.D3"}, "must differ"),
])
def test_controller_refuses_bad_pin_config_before_any_bridge_traffic(over, message):
    sock = FakeSocket(dict(MCU))
    b = make_bridge(sock)
    with pytest.raises(ValueError) as e:
        UnoQRcHatController(cfg_stub(**over), bridge=b)
    assert message in str(e.value)
    assert sock.sent == []
    b.close()


def test_controller_explains_a_taken_interrupt_line():
    sock = FakeSocket(dict(MCU, rc_attach=lambda st, th, mode: -16))
    b = make_bridge(sock)
    with pytest.raises(RuntimeError) as e:
        UnoQRcHatController(cfg_stub(), bridge=b)
    assert "interrupt line" in str(e.value)
    assert sock.requests_for("$/unregister")      # rc_input given back
    b.close()


def test_controller_shutdown_stops_capture(controller_pair):
    c, sock = controller_pair
    c.shutdown()
    assert len(sock.requests_for("rc_detach")) == 1
    assert sock.requests_for("$/unregister")


def test_controller_turns_capture_on_again_after_an_mcu_reset():
    boot = [1]
    sock = FakeSocket(dict(MCU, keep_alive=lambda: [boot[0], 0]))
    b = make_bridge(sock)
    c = UnoQRcHatController(cfg_stub(), bridge=b)
    boot[0] = 2
    assert wait_until(lambda: len(sock.requests_for("rc_attach")) == 2)
    c.shutdown()
    b.close()


def test_controller_registers_for_pushed_rc(controller_pair):
    c, sock = controller_pair
    assert sock.requests_for("$/register")[0][3] == ["rc_input"]


@pytest.mark.parametrize("steering_us,expected", [
    (1500, 0.0), (2000, 1.0), (1000, -1.0),
])
def test_controller_maps_rc_steering(controller_pair, steering_us, expected):
    c, _ = controller_pair
    c._on_rc_input(steering_us, 1500, 1000)
    assert c.angle == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize("throttle_us,expected", [
    (1500, 0.0), (2000, 1.0), (1000, -1.0),
])
def test_controller_maps_rc_throttle(controller_pair, throttle_us, expected):
    c, _ = controller_pair
    c._on_rc_input(1500, throttle_us, 1000)
    assert c.throttle == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize("throttle_us", [2000, 1000])
def test_controller_stops_the_throttle_when_the_signal_is_lost(controller_pair, caplog, throttle_us):
    """
    A channel with no signal reads 0.  Mapping that as a pulse would come out
    as full reverse, and holding the last throttle would be a car that drives
    off on its own.
    """
    c, _ = controller_pair
    c._on_rc_input(1700, throttle_us, 1000)
    angle = c.angle
    for _ in range(3):
        c._on_rc_input(0, 0, 0)
    assert c.run_threaded()[:2] == (angle, 0.0)
    assert caplog.text.count("RC signal lost") == 1
    c._on_rc_input(1700, throttle_us, 1000)
    assert abs(c.run_threaded()[1]) == pytest.approx(1.0, abs=0.01)


def test_controller_losing_only_steering_keeps_the_throttle(controller_pair):
    c, _ = controller_pair
    c._on_rc_input(1700, 1750, 1000)
    angle = c.angle
    c._on_rc_input(0, 1750, 1000)
    assert c.run_threaded()[:2] == (angle, pytest.approx(0.5, abs=0.01))


def test_controller_stops_the_throttle_when_values_stop_arriving(controller_pair, caplog):
    c, _ = controller_pair
    c.SIGNAL_TIMEOUT_S = 0.05
    c._on_rc_input(1700, 2000, 1000)
    time.sleep(0.1)
    for _ in range(3):
        assert c.run_threaded()[1] == 0.0
    assert caplog.text.count("RC signal lost") == 1
    c._on_rc_input(1700, 2000, 1000)
    assert c.run_threaded()[1] == pytest.approx(1.0, abs=0.01)


def test_controller_applies_a_throttle_deadzone(controller_pair):
    c, _ = controller_pair
    c.DEAD_ZONE = 0.2
    c._on_rc_input(1500, 1510, 1000)
    assert c.throttle == 0.0


def test_controller_run_threaded_reports_latest(controller_pair):
    c, _ = controller_pair
    c._on_rc_input(2000, 2000, 1000)
    angle, throttle, mode, recording = c.run_threaded(None, "user", False)
    assert angle == pytest.approx(1.0, abs=0.01)
    assert throttle == pytest.approx(1.0, abs=0.01)
    assert mode == "user"


def test_controller_survives_a_garbled_frame(controller_pair):
    c, _ = controller_pair
    c._on_rc_input("nonsense", None, 0)   # must not raise
    assert c.angle == 0.0


def test_controller_polling_fallback_parses_get_rc():
    sock = FakeSocket(dict(MCU, get_rc=lambda: "2000, 1000, 1500, 12"))
    b = make_bridge(sock)
    c = UnoQRcHatController(cfg_stub(UNOQ_RC_POLL=True), bridge=b)
    c.read_rc()
    assert c.angle == pytest.approx(1.0, abs=0.01)
    assert c.throttle == pytest.approx(-1.0, abs=0.01)
    c.shutdown()
    b.close()


def test_controller_polling_ignores_a_short_reply():
    sock = FakeSocket(dict(MCU, get_rc=lambda: "garbage"))
    b = make_bridge(sock)
    c = UnoQRcHatController(cfg_stub(UNOQ_RC_POLL=True), bridge=b)
    c.read_rc()
    assert c.angle == 0.0
    c.shutdown()
    b.close()


#
# ----- one connection shared by both parts -----
#
def test_controller_and_pins_share_one_connection(monkeypatch):
    """
    A car uses UNOQ pins for its servo and ESC and the controller for its
    receiver.  Opening two connections to the router for that would be
    wasteful and confusing; one pin writer serves both, too.
    """
    import donkeycar.parts.unoq_bridge as unoq_bridge
    opened = []

    def fake_bridge(address):
        b = make_bridge(FakeSocket(dict(MCU)))
        opened.append(b)
        return b

    monkeypatch.setattr(unoq_bridge, "UnoQBridge", fake_bridge)
    reset_shared_bridges()
    try:
        c = UnoQRcHatController(cfg_stub())
        assert c.bridge is shared_bridge()
        assert c.writer is unoq_bridge.shared_pin_writer()
        assert len(opened) == 1
    finally:
        reset_shared_bridges()


def test_reset_shared_bridges_closes_and_forgets(monkeypatch):
    import donkeycar.parts.unoq_bridge as unoq_bridge
    socks = []

    def fake_bridge(address):
        sock = FakeSocket(dict(MCU))
        socks.append(sock)
        return make_bridge(sock)

    monkeypatch.setattr(unoq_bridge, "UnoQBridge", fake_bridge)
    reset_shared_bridges()
    UnoQRcHatController(cfg_stub())
    reset_shared_bridges()
    assert socks[0].closed
    UnoQRcHatController(cfg_stub())
    assert len(socks) == 2      # a fresh connection after a reset
    reset_shared_bridges()


def test_an_explicit_bridge_bypasses_the_cache():
    sock = FakeSocket(dict(MCU))
    b = make_bridge(sock)
    c = UnoQRcHatController(cfg_stub(), bridge=b)
    assert c.bridge is b
    import donkeycar.parts.unoq_bridge as unoq_bridge
    assert unoq_bridge._shared == {} and unoq_bridge._writers == {}
    c.shutdown()
    b.close()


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
    A part built from config and a direct shared_bridge() caller -- as the pin
    provider will be -- must land on the same connection.
    """
    import donkeycar.parts.unoq_bridge as unoq_bridge
    opened = []

    def fake_bridge(address):
        b = make_bridge(FakeSocket(dict(MCU)))
        opened.append(b)
        return b

    monkeypatch.setattr(unoq_bridge, "UnoQBridge", fake_bridge)
    reset_shared_bridges()
    try:
        c = UnoQRcHatController(cfg_stub())
        assert shared_bridge() is c.bridge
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
