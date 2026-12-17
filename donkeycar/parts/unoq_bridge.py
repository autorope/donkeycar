"""
unoq_bridge.py - MsgPack-RPC client for the Arduino UNO Q's router bridge.

On the UNO Q the Arduino-shaped header pins belong to the STM32U585, not the
Qualcomm SoC running Linux, so donkeycar cannot reach a servo, an ESC or an
RC receiver through /dev/i2c-* or any GPIO character device.  It has to ask
the MCU, and the path to the MCU is `arduino-router`, a daemon that owns the
SoC-to-MCU UART (/dev/ttyHS1) and speaks MsgPack-RPC on a unix socket.

Arduino ship a client for this in `arduino_app_bricks`, but that package lives
only inside App Lab's Docker image -- it is not on PyPI and not installed on
the board -- and most of it is AI and cloud features donkeycar never uses.
The wire format is just standard MsgPack-RPC, so this speaks it directly and
depends on nothing but msgpack:

    request      [0, msgid, method, params]
    response     [1, msgid, error, result]
    notification [2, method, params]

Registering a handler so the MCU can push to us is `$/register`, which is the
router's own convention.

Typical use, against the unoq_pins sketch in arduino/:

    bridge = UnoQBridge()
    bridge.call("pin_mode", 7, 1)
    bridge.provide("rc_input", lambda st, th, mode: ...)

"""
from dataclasses import dataclass, field
from typing import (Any, Callable, Dict, List, Optional, Protocol, Sequence,
                    Tuple)
import errno
import json
import logging
import queue
import socket
import threading
import time

logger = logging.getLogger(__name__)

DEFAULT_ADDRESS = "unix:///var/run/arduino-router.sock"

# MsgPack-RPC message types
_REQUEST = 0
_RESPONSE = 1
_NOTIFICATION = 2

_REGISTER = "$/register"
_UNREGISTER = "$/unregister"


class UnoQBridgeError(RuntimeError):
    """A call failed, or the bridge is not usable."""


class UnoQPinError(UnoQBridgeError):
    """
    The MCU refused something for one pin.  `code` is the sketch's negative
    errno (EPERM when writing a pin that was never started).
    """

    def __init__(self, pin: int, code: int, message: str) -> None:
        super().__init__(message)
        self.pin = pin
        self.code = code


def errno_name(code: int) -> str:
    """-16 -> 'EBUSY', for messages; the sketch returns negative errnos."""
    return errno.errorcode.get(-code, str(code))


def _connect(address: str, timeout: float) -> socket.socket:
    """
    Open a socket to the router.
    :param address: "unix:///path/to.sock" or "tcp://host:port"
    :param timeout: connect timeout in seconds
    :return: a connected socket
    :except: UnoQBridgeError if the address is malformed or unreachable
    """
    if address.startswith("unix://"):
        path = address[len("unix://"):]
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(path)
        except OSError as e:
            sock.close()
            raise UnoQBridgeError(
                f"Cannot reach arduino-router at {path}: {e}. "
                "Is the arduino-router service running?") from e
        return sock
    if address.startswith("tcp://"):
        host, _, port_text = address[len("tcp://"):].rpartition(":")
        try:
            port = int(port_text)
        except ValueError:
            port = 0
        if not host or not 0 < port < 65536:
            raise UnoQBridgeError(
                f"Malformed bridge address {address!r}; expected tcp://host:port, "
                "with a port from 1 to 65535")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((host, port))
        except OSError as e:
            sock.close()
            raise UnoQBridgeError(f"Cannot reach arduino-router at {address}: {e}") from e
        return sock
    raise UnoQBridgeError(
        f"Unsupported bridge address {address!r}; expected unix:// or tcp://")


class UnoQBridge:
    """
    A MsgPack-RPC connection to arduino-router.

    Thread safe: a single reader thread demultiplexes responses to waiting
    callers and dispatches inbound requests and notifications to handlers.
    """

    def __init__(self, address: str = DEFAULT_ADDRESS,
                 timeout: float = 5.0,
                 connect: Callable[[str, float], socket.socket] = _connect) -> None:
        """
        :param address: router address, unix:// or tcp://
        :param timeout: default seconds to wait for a call's response
        :param connect: socket factory, injectable for testing
        :except: ImportError if msgpack is missing
        :except: UnoQBridgeError if the router cannot be reached
        """
        try:
            import msgpack
        except ImportError as e:
            raise ImportError(
                "The Arduino UNO Q bridge needs msgpack. "
                "Install it with 'pip install msgpack', or install donkeycar's "
                "unoq extra.") from e
        self._msgpack = msgpack

        self.address = address
        self.timeout = timeout
        self._sock = connect(address, timeout)
        # The reader blocks on recv, so it must not inherit the connect timeout.
        self._sock.settimeout(None)

        self._send_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._next_msgid = 0
        self._pending: Dict[int, Tuple[threading.Event, List[Tuple[Any, Any]]]] = {}
        self._handlers: Dict[str, Callable[..., Any]] = {}
        self._closed = False

        self._reader = threading.Thread(
            target=self._read_loop, name="unoq-bridge", daemon=True)
        self._reader.start()
        logger.info(f"UNO Q bridge connected to {address}")

    #
    # ----- outbound -----
    #
    def _send(self, message: list) -> None:
        payload = self._msgpack.packb(message, use_bin_type=True)
        with self._send_lock:
            if self._closed:
                raise UnoQBridgeError("Bridge is closed")
            try:
                self._sock.sendall(payload)
            except OSError as e:
                raise UnoQBridgeError(f"Bridge send failed: {e}") from e

    def notify(self, method: str, *params: Any) -> None:
        """
        Fire and forget.  No reply is waited for, so this costs almost nothing
        and cannot report a remote error.
        """
        self._send([_NOTIFICATION, method, list(params)])

    def call(self, method: str, *params: Any,
             timeout: Optional[float] = None) -> Any:
        """
        Call a method the MCU provides and wait for its result.
        :param timeout: seconds; defaults to the bridge's timeout
        :return: whatever the method returned
        :except: UnoQBridgeError on a remote error or a timeout
        """
        with self._state_lock:
            if self._closed:
                raise UnoQBridgeError("Bridge is closed")
            self._next_msgid = (self._next_msgid + 1) % (2 ** 32)
            msgid = self._next_msgid
            done = threading.Event()
            slot: List[Tuple[Any, Any]] = []     # filled with (error, result)
            self._pending[msgid] = (done, slot)

        try:
            self._send([_REQUEST, msgid, method, list(params)])
            if not done.wait(self.timeout if timeout is None else timeout):
                raise UnoQBridgeError(
                    f"Timed out calling {method!r} after "
                    f"{self.timeout if timeout is None else timeout}s")
        finally:
            with self._state_lock:
                self._pending.pop(msgid, None)

        error, result = slot[0]
        if error is not None:
            raise UnoQBridgeError(f"Remote error from {method!r}: {error}")
        return result

    #
    # ----- inbound -----
    #
    def provide(self, method: str, handler: Callable[..., Any]) -> None:
        """
        Register a handler the MCU can call or push to.  This is what makes
        the sketch's `Bridge.notify("rc_input", ...)` reach us.
        :except: UnoQBridgeError if the router refuses the registration
        """
        if not callable(handler):
            raise ValueError(f"handler for {method!r} must be callable")
        with self._state_lock:
            self._handlers[method] = handler
        try:
            self.call(_REGISTER, method)
        except UnoQBridgeError:
            with self._state_lock:
                self._handlers.pop(method, None)
            raise

    def unprovide(self, method: str) -> None:
        """
        Stop handling a method.  Safe to call when not registered.

        The local handler is dropped first, so dispatch stops either way.
        Telling the router is best-effort: not every arduino-router build
        implements `$/unregister` (the one on the tested board does not), and
        that is harmless -- it will route a method we no longer answer, and
        an unhandled inbound notification is already ignored.
        """
        with self._state_lock:
            had = self._handlers.pop(method, None) is not None
        if not had:
            return
        try:
            self.call(_UNREGISTER, method)
        except UnoQBridgeError as e:
            logger.debug(
                f"Router would not unregister {method!r} ({e}); "
                "dispatch is stopped locally regardless")

    def _read_loop(self) -> None:
        unpacker = self._msgpack.Unpacker(raw=False, strict_map_key=False)
        while not self._closed:
            try:
                data = self._sock.recv(4096)
            except OSError:
                break
            if not data:
                break
            unpacker.feed(data)
            for message in unpacker:
                try:
                    self._dispatch(message)
                except Exception as e:
                    logger.error(f"Error handling bridge message: {e}")
        if not self._closed:
            logger.warning("UNO Q bridge connection closed by the router")
        # Never leave a caller blocked on a connection that has gone away.
        with self._state_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for done, slot in pending:
            slot.append(("bridge connection closed", None))
            done.set()

    def _dispatch(self, message: Any) -> None:
        if not isinstance(message, (list, tuple)) or not message:
            logger.warning(f"Ignoring malformed bridge message: {message!r}")
            return

        kind = message[0]

        if kind == _RESPONSE and len(message) == 4:
            _, msgid, error, result = message
            with self._state_lock:
                waiter = self._pending.get(msgid)
            if waiter is None:
                # A late reply to a call that already timed out.
                return
            done, slot = waiter
            slot.append((error, result))
            done.set()
            return

        if kind == _NOTIFICATION and len(message) == 3:
            _, method, params = message
            handler = self._handlers.get(method)
            if handler is None:
                return
            handler(*(params or []))
            return

        if kind == _REQUEST and len(message) == 4:
            _, msgid, method, params = message
            handler = self._handlers.get(method)
            if handler is None:
                self._send([_RESPONSE, msgid, f"Method not found: {method!r}", None])
                return
            try:
                self._send([_RESPONSE, msgid, None, handler(*(params or []))])
            except Exception as e:
                self._send([_RESPONSE, msgid, str(e), None])
            return

        logger.warning(f"Ignoring unknown bridge message type: {message!r}")

    #
    # ----- lifecycle -----
    #
    def close(self) -> None:
        """Close the connection.  Idempotent."""
        with self._send_lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()
        logger.info("UNO Q bridge closed")

    def __enter__(self) -> "UnoQBridge":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def __repr__(self) -> str:
        return (f"UnoQBridge(address={self.address!r}, "
                f"{'closed' if self._closed else 'open'})")


#
# ----- one connection per router per process -----
#
# Several parts can need the MCU at once -- the RC controller, and every pin
# the pins.py provider hands out -- and they must not each open a connection
# to the router.  So connections are cached per address, and every user asks
# for the shared one rather than threading a bridge object between parts.
#
_shared: Dict[str, UnoQBridge] = {}
_shared_lock = threading.Lock()


def shared_bridge(address: str = DEFAULT_ADDRESS) -> UnoQBridge:
    """
    The process-wide connection to the router at this address, opened on
    first use.
    :param address: router address, unix:// or tcp://
    :return: the shared connection
    :except: UnoQBridgeError if the router cannot be reached
    """
    with _shared_lock:
        existing = _shared.get(address)
        if existing is not None:
            return existing
        created = UnoQBridge(address)
        _shared[address] = created
        return created


def reset_shared_bridges() -> None:
    """
    Stop the shared pin writers, then close and forget the shared
    connections.  For tests and teardown.
    """
    with _writers_lock:
        writers = list(_writers.values())
        _writers.clear()
        listeners = list(_listeners.values())
        _listeners.clear()
    for w in writers:
        w.close()
    for listener in listeners:
        listener.close()
    with _shared_lock:
        cached = list(_shared.values())
        _shared.clear()
    for b in cached:
        try:
            b.close()
        except Exception as e:
            logger.warning(f"Error closing bridge {b}: {e}")


#
# ----- pin writes that never block the caller -----
#
# A pin write is a ~6-8 ms round trip to the MCU.  Made directly from a part's
# update(), that would block the drive loop (several pins per frame on an
# H-bridge car), and the threaded PWMSteering/PWMThrottle parts would resend
# the same pulse back to back forever.  So pins only record the value they
# want, and one writer thread per connection sends it:
#
#   - only what changed since the MCU last acknowledged it,
#   - latest value wins: a pin written ten times during a round trip sends
#     only the last,
#   - everything that changed in one pin_write_many call,
#   - the next call only after the previous reply, so nothing queues up,
#   - keep_alive() after 100 ms of nothing, so the sketch's 500 ms
#     host-silence failsafe stays quiet while a car holds a steady throttle.
#
# Replies start [boot, trips].  A new boot count means the MCU restarted and
# forgot every pin: the writer replays each pin's setup calls and resends its
# value.  If one of those calls gets no answer, it tries again, and writes no
# values until every pin is set up, so the throttle cannot run without the
# steering.  A new trip count means the failsafe zeroed the PWM pins: the writer
# resends.  A value the MCU refuses for a pin is logged at once and raised
# from that pin's next write(), since the write that caused it has long
# returned.  A call that fails outright (timeout, MCU restarting) is only
# logged: the writer retries and delivers the latest values once the MCU
# answers.
# ARDUINO_UNO_Q_PLAN.md, Decisions 5 and 6.
#
class _Caller(Protocol):
    """What the writer needs from a bridge: UnoQBridge, or a test fake."""

    def call(self, method: str, *params: Any,
             timeout: Optional[float] = None) -> Any: ...


# A setup step: a method and its arguments, e.g. ("pwm_set", (2, 60, 0)).
SetupCall = Tuple[str, Tuple[int, ...]]


@dataclass
class _PinEntry:
    setup: Sequence[SetupCall]
    desired: Optional[int]    # None: an input, never written
    acked: Optional[int]      # None: the MCU's value is unknown, so resend
    error: Optional[UnoQPinError] = field(default=None)
    needs_setup: bool = False   # the MCU restarted and forgot this pin


class UnoQPinWriter:
    """
    Sends pin values to the unoq_pins sketch from a background thread.

    start_pin() and stop_pin() are direct calls, so a refusal raises where it
    was asked for; write() only records the value and returns at once.
    """

    KEEP_ALIVE_S = 0.1     # well inside the sketch's 500 ms failsafe
    RETRY_S = 0.1          # pause after a failed call before trying again

    def __init__(self, bridge: _Caller, timeout: float = 1.0) -> None:
        """
        :param bridge: connection to a router running the unoq_pins sketch
        :param timeout: seconds to wait for each reply
        :except: UnoQBridgeError if the sketch does not answer keep_alive,
                 e.g. because a different sketch is flashed
        """
        self._bridge = bridge
        self._timeout = timeout
        self._pins: Dict[int, _PinEntry] = {}
        self._cond = threading.Condition()
        self._closing = False
        self._failing = False
        self._last_sent = time.monotonic()
        self.batches = 0
        self.keep_alives = 0
        self.writes = 0
        self.resets_seen = 0
        self.trips_seen = 0
        reply = bridge.call("keep_alive", timeout=timeout)
        self._boot: int = reply[0]
        self._trips: int = reply[1]
        self._thread = threading.Thread(target=self._run, name="unoq-pin-writer",
                                        daemon=True)
        self._thread.start()

    #
    # ----- used by the pins -----
    #
    def start_pin(self, pin: int, setup: Sequence[SetupCall], value: Optional[int]) -> None:
        """
        Set a pin up on the MCU now, and remember how, to redo it after an
        MCU reset.
        :param pin: Arduino pin number, 0..21
        :param setup: calls that set the pin up, each answering 0
        :param value: the value the pin has once set up, or None for an
                      input, which is set up again after a reset but never
                      written
        :except: UnoQPinError if the MCU refuses a setup call
        """
        self._run_setup(pin, setup)
        with self._cond:
            self._pins[pin] = _PinEntry(list(setup), value, value)

    def stop_pin(self, pin: int, teardown: Sequence[SetupCall] = ()) -> None:
        """
        Forget a pin, so no more writes go to it, then run its teardown.
        :except: UnoQPinError if the MCU refuses a teardown call
        """
        with self._cond:
            self._pins.pop(pin, None)
        self._run_setup(pin, teardown)

    def write(self, pin: int, value: int) -> None:
        """
        Record the value a started pin should have; the writer thread sends
        it.  Never waits for the MCU.
        :except: UnoQPinError if the pin was not started, or if the MCU
                 refused an earlier write to this pin (raised once).  Writes
                 that are merely delayed, e.g. while the MCU restarts, are
                 not errors.
        """
        with self._cond:
            entry = self._pins.get(pin)
            if entry is None:
                raise UnoQPinError(pin, -errno.EPERM, f"Pin {pin} is not started")
            if entry.desired is None:
                raise UnoQPinError(pin, -errno.EPERM, f"Pin {pin} is an input")
            error, entry.error = entry.error, None
            entry.desired = value
            self.writes += 1
            self._cond.notify()
        if error is not None:
            raise error

    def call(self, method: str, *params: Any) -> Any:
        """
        A direct call on the writer's connection, for reads such as
        digital_read that must wait for the answer.
        :except: UnoQBridgeError on a remote error or a timeout
        """
        return self._bridge.call(method, *params, timeout=self._timeout)

    def close(self) -> None:
        """Stop the writer thread.  Pins keep their last values on the MCU."""
        with self._cond:
            self._closing = True
            self._cond.notify()
        self._thread.join(timeout=2 * self._timeout + 1)

    #
    # ----- the writer thread -----
    #
    def _run(self) -> None:
        while True:
            with self._cond:
                while True:
                    if self._closing:
                        return
                    needs_setup = any(e.needs_setup for e in self._pins.values())
                    if needs_setup:
                        break       # an earlier attempt failed
                    batch = [(pin, e.desired) for pin, e in self._pins.items()
                             if e.desired is not None and e.desired != e.acked]
                    idle_for = time.monotonic() - self._last_sent
                    if batch or idle_for >= self.KEEP_ALIVE_S:
                        break
                    self._cond.wait(self.KEEP_ALIVE_S - idle_for)
            try:
                if needs_setup:
                    self._set_up_again()
                elif batch:
                    self._send_batch(batch)
                else:
                    self._send_keep_alive()
            except Exception as e:      # keep the thread alive whatever happens
                logger.exception(f"UNO Q pin writer: unexpected error: {e}")
                self._pause()

    def _send_batch(self, batch: List[Tuple[int, int]]) -> None:
        flat = [x for pin_value in batch for x in pin_value]
        try:
            reply = self._bridge.call("pin_write_many", flat, timeout=self._timeout)
        except UnoQBridgeError as e:
            self._call_failed(e)
            return
        self._call_succeeded()
        self.batches += 1
        with self._cond:
            for pin, value in batch:
                entry = self._pins.get(pin)
                if entry is not None:
                    entry.acked = value      # resent if desired moved on
        if self._check_counters(reply[0], reply[1]):
            # A batch that finds the MCU restarted reaches pins it has
            # forgotten, so they refuse it (EPERM).  Not the caller's error:
            # they have just been set up again and the values resent.
            return
        failures = list(zip(reply[2::2], reply[3::2]))
        with self._cond:
            for pin, code in failures:
                targets = [p for p, _ in batch] if pin == -1 else [pin]
                for p in targets:
                    entry = self._pins.get(p)
                    if entry is not None:
                        entry.error = UnoQPinError(
                            p, code, f"MCU refused a write to pin {p}: "
                                     f"{errno_name(code)} ({code})")
                        logger.warning(str(entry.error))

    def _send_keep_alive(self) -> None:
        try:
            reply = self._bridge.call("keep_alive", timeout=self._timeout)
        except UnoQBridgeError as e:
            self._call_failed(e)
            return
        self._call_succeeded()
        self.keep_alives += 1
        self._check_counters(reply[0], reply[1])

    def _check_counters(self, boot: int, trips: int) -> bool:
        """
        Act on a reply's boot and trip counts.
        :return: True if the MCU had restarted
        """
        if boot != self._boot:
            logger.warning(f"UNO Q MCU restarted (boot {self._boot} -> {boot}); "
                           f"setting up {len(self._pins)} pins again")
            self.resets_seen += 1
            self._boot, self._trips = boot, trips
            with self._cond:
                for entry in self._pins.values():
                    entry.needs_setup = True
            self._forget_acked()
            self._set_up_again()
            return True
        if trips != self._trips:
            logger.warning("UNO Q MCU stopped its PWM outputs after host "
                           "silence; sending every pin's value again")
            self.trips_seen += 1
            self._trips = trips
            self._forget_acked()
        return False

    def _set_up_again(self) -> None:
        """
        Redo the setup of each pin the MCU forgot.  A pin it refuses gets the
        error; a call with no answer leaves that pin and the rest for _run to
        try again.
        """
        with self._cond:
            pins = [(pin, e) for pin, e in self._pins.items() if e.needs_setup]
        for pin, entry in pins:
            try:
                self._run_setup(pin, entry.setup)
            except UnoQPinError as e:
                logger.warning(str(e))
                with self._cond:
                    entry.error = e
            except UnoQBridgeError as e:
                self._call_failed(e)
                return
            with self._cond:
                entry.needs_setup = False
        self._call_succeeded()

    def _forget_acked(self) -> None:
        with self._cond:
            for entry in self._pins.values():
                entry.acked = None

    def _call_failed(self, e: UnoQBridgeError) -> None:
        """
        Logged once per outage, and not raised to the pins' callers: the
        values stay unacknowledged, so the latest ones are delivered as soon
        as the MCU answers.  Raising would end a threaded part such as
        PWMThrottle, whose update() loop has no try, and the writer would
        then hold its last throttle with keep-alives forever (F15).
        """
        if not self._failing:
            logger.warning(f"UNO Q pin writer: {e}; holding writes until the "
                           f"MCU answers")
            self._failing = True
        self._pause()

    def _call_succeeded(self) -> None:
        self._last_sent = time.monotonic()
        if self._failing:
            logger.info("UNO Q pin writer: the MCU is answering again")
            self._failing = False

    def _pause(self) -> None:
        with self._cond:
            if not self._closing:
                self._cond.wait(self.RETRY_S)

    def _run_setup(self, pin: int, calls: Sequence[SetupCall]) -> None:
        for method, args in calls:
            rc = self._bridge.call(method, *args, timeout=self._timeout)
            if rc != 0:
                raise UnoQPinError(pin, rc, f"MCU refused {method}{tuple(args)}: "
                                            f"{errno_name(rc)} ({rc})")


#
# ----- edges the MCU pushes -----
#
# The unoq_pins sketch counts edges on watched pins and pushes
# pin_edges(pin, count, level) every 10 ms.  The bridge runs notification
# handlers on its socket-reader thread, so a callback that itself called the
# MCU -- InputPin.input(), as many on_input handlers do -- would wait forever
# for a reply that only that thread can read.  So pushes are queued here and
# the callbacks run on their own thread.
#
EdgeCallback = Callable[[int, int], None]     # (count, level)


class _Provider(Protocol):
    def provide(self, method: str, handler: Callable[..., Any]) -> None: ...

    def unprovide(self, method: str) -> None: ...


class UnoQEdgeListener:
    """Routes the sketch's pin_edges pushes to per-pin callbacks."""

    METHOD = "pin_edges"

    def __init__(self, bridge: _Provider) -> None:
        """
        :except: UnoQBridgeError if the router refuses the registration
        """
        self._bridge = bridge
        self._callbacks: Dict[int, EdgeCallback] = {}
        self._lock = threading.Lock()
        self._queue: "queue.Queue[Optional[Tuple[int, int, int]]]" = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="unoq-edges", daemon=True)
        self._thread.start()
        bridge.provide(self.METHOD, self._on_push)

    def register(self, pin: int, callback: EdgeCallback) -> None:
        with self._lock:
            self._callbacks[pin] = callback

    def unregister(self, pin: int) -> None:
        with self._lock:
            self._callbacks.pop(pin, None)

    def close(self) -> None:
        try:
            self._bridge.unprovide(self.METHOD)
        except Exception as e:
            logger.debug(f"unprovide {self.METHOD}: {e}")
        self._queue.put(None)
        self._thread.join(timeout=2)

    def _on_push(self, pin: int, count: int, level: int) -> None:
        self._queue.put((pin, count, level))      # never block the reader

    def _run(self) -> None:
        while (item := self._queue.get()) is not None:
            pin, count, level = item
            with self._lock:
                callback = self._callbacks.get(pin)
            if callback is None:
                continue
            try:
                callback(count, level)
            except Exception as e:
                logger.exception(f"Edge callback for pin {pin} failed: {e}")


_writers: Dict[str, UnoQPinWriter] = {}
_listeners: Dict[str, UnoQEdgeListener] = {}
_writers_lock = threading.Lock()


def shared_edge_listener(address: str = DEFAULT_ADDRESS) -> UnoQEdgeListener:
    """
    The process-wide pin_edges listener on the shared connection.  Only one
    process at a time can receive pin_edges: the router routes a method to
    one provider.
    :except: UnoQBridgeError if the router cannot be reached or refuses
    """
    bridge = shared_bridge(address)
    with _writers_lock:
        existing = _listeners.get(address)
        if existing is None:
            existing = UnoQEdgeListener(bridge)
            _listeners[address] = existing
        return existing


def shared_pin_writer(address: str = DEFAULT_ADDRESS) -> UnoQPinWriter:
    """
    The process-wide pin writer for the router at this address, on the shared
    connection, started on first use.
    :except: UnoQBridgeError if the router or the unoq_pins sketch does not
             answer
    """
    bridge = shared_bridge(address)
    with _writers_lock:
        existing = _writers.get(address)
        if existing is None:
            existing = UnoQPinWriter(bridge)
            _writers[address] = existing
        return existing


#
# ----- command line -----
#
# Talking to the MCU from a shell, for bring-up and field debugging:
#
#   python -m donkeycar.parts.unoq_bridge get_stats
#   python -m donkeycar.parts.unoq_bridge pin_state 7
#   python -m donkeycar.parts.unoq_bridge --listen rc_input --seconds 3
#
def _coerce(value: str) -> Any:
    """
    CLI args arrive as strings; send numbers as numbers, and a JSON list such
    as [2,32768,5,32768] as a list (pin_write_many takes one).
    """
    if value.startswith("["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


if __name__ == "__main__":
    import argparse
    import sys
    import time

    parser = argparse.ArgumentParser(
        description="Call a method the Arduino UNO Q's MCU provides, or watch "
                    "for values it pushes. Requires the arduino-router service "
                    "and a sketch such as arduino/unoq_pins/.")
    parser.add_argument("method", nargs="?",
                        help="method to call, e.g. get_stats or pin_state")
    parser.add_argument("params", nargs="*",
                        help="arguments to the method, e.g. 7 1, or a "
                             "JSON list such as [2,32768]")
    parser.add_argument("-a", "--address", default=DEFAULT_ADDRESS,
                        help=f"router address (default {DEFAULT_ADDRESS})")
    parser.add_argument("-l", "--listen", default=None,
                        help="instead of calling, print values the MCU pushes "
                             "under this name, e.g. rc_input")
    parser.add_argument("-s", "--seconds", type=float, default=3.0,
                        help="how long to listen for (default 3)")
    parser.add_argument("-t", "--timeout", type=float, default=5.0,
                        help="seconds to wait for a reply (default 5)")
    args = parser.parse_args()

    if not args.method and not args.listen:
        parser.error("give a method to call, or --listen NAME")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    try:
        bridge = UnoQBridge(args.address, timeout=args.timeout)
    except (UnoQBridgeError, ImportError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        if args.listen:
            count = 0

            def _show(*values: Any) -> None:
                global count
                count += 1
                print(f"{args.listen}: {', '.join(str(v) for v in values)}")

            bridge.provide(args.listen, _show)
            print(f"listening for {args.listen!r} for {args.seconds}s "
                  f"(Ctrl-C to stop)")
            try:
                time.sleep(args.seconds)
            except KeyboardInterrupt:
                pass
            print(f"{count} pushed in {args.seconds}s "
                  f"({count / args.seconds:.1f} Hz)")
            bridge.unprovide(args.listen)
        else:
            result = bridge.call(args.method,
                                 *[_coerce(p) for p in args.params])
            print(result)
    except UnoQBridgeError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        bridge.close()
