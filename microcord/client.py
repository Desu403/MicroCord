import json
import random
import socket
import threading
import time

import requests
import websocket
from munch import DefaultMunch

from .guild import Guild
from .intents import Intents
from .interaction import USER_AGENT, Interaction
from .message import Message
from .user import User

API = "https://discord.com/api/v10"
GATEWAY_QUERY = "/?v=10&encoding=json"

# Discord closes the connection with one of these when trying again is
# pointless: the bot's settings have to change first.
FATAL_CLOSE_CODES = {
    4004: "Token invalid",
    4010: "Invalid shard",
    4011: "Bot is in too many servers for one connection",
    4012: "Invalid gateway version",
    4013: "Invalid intents",
    4014: "Intents not allowed: turn them on under Bot > Privileged Gateway Intents in the Discord developer portal",
}

# Closing with 1000 or 1001 ends the session on Discord's side. To resume it,
# the connection has to be closed with any other code.
RECONNECT = 4000


class GatewaySocket(websocket.WebSocket):
    def send_close(self, status: int = RECONNECT, reason: bytes = b""):
        """websocket-client answers Discord's close with this, using 1000."""
        super().send_close(status, reason)


class Client:
    def __init__(self, token):
        self.token = token
        self.commands = {}
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bot {self.token}", "User-Agent": USER_AGENT})
        x = self.request("get", f"{API}/users/@me")
        if x.status_code == 401:
            raise SystemExit("[ Error ] Token invalid")
        x.raise_for_status()
        self.id = x.json()["id"]
        self.ready = None
        self.guild_create = None
        self.message_create = None
        self.session_id = None
        self.resume_gateway_url = None
        self.sequence = None
        self.user = None
        self.guilds = None
        self.ws = None
        self.failed_connects = 0

    def request(self, method: str, url: str, **kwargs):
        """An HTTP request that waits and tries again when Discord answers
        429 (too many requests)."""
        for attempt in range(5):
            x = getattr(self.session, method)(url, timeout=30, **kwargs)
            if x.status_code != 429 or attempt == 4:
                break
            try:
                wait = float(x.json()["retry_after"])
            except (ValueError, KeyError, TypeError):
                wait = float(x.headers.get("Retry-After", 5))
            if wait > 60:  # a daily limit: better to say so than to hang
                break
            print(f"[ INFO ] Rate limited, waiting {wait:.1f}s")
            time.sleep(wait)
        return x

    def command(self, name: str = None, description: str = None, json: dict = None, guild_id: int = None):
        def decorator(function):
            payload = json or {"name": name, "type": 1, "description": description}
            if not payload.get("name"):
                raise ValueError("a command needs a name and a description, or json")
            url = f"{API}/applications/{self.id}"
            if guild_id:
                url += f"/guilds/{guild_id}"
            x = self.request("post", f"{url}/commands", json=payload)
            if x.status_code == 403:
                raise SystemExit("[ Error ] Missing slash command access")
            x.raise_for_status()
            self.commands[payload["name"]] = function
            return function
        return decorator

    def event(self, event: str = None):
        def decorator(function):
            if event == "READY": self.ready = function
            if event == "GUILD_CREATE": self.guild_create = function
            if event == "MESSAGE_CREATE": self.message_create = function
            return function
        return decorator

    def send(self, op: int, d):
        self.ws.send(json.dumps({"op": op, "d": d}))

    def call(self, function, *args):
        """Runs a handler in its own thread: a slow or broken one must not
        stop the heartbeat or the other events."""
        def run():
            try:
                function(*args)
            except Exception as e:
                print(f"[ Error ] {function.__name__}: {e!r}")
        threading.Thread(target=run, daemon=True).start()

    def dispatch(self, event: str, d):
        if event == "READY":
            self.session_id = d.session_id
            self.resume_gateway_url = d.resume_gateway_url
            self.user = User(self.token, d.user)
            self.guilds = []
            # In a thread, so a slow request doesn't hold up the gateway.
            self.call(self.on_ready)

        elif event == "GUILD_CREATE" and self.guild_create:
            self.call(self.guild_create, Guild(self.token, d))

        elif event == "MESSAGE_CREATE" and self.message_create:
            self.call(self.message_create, Message(self.token, d))

        elif event == "INTERACTION_CREATE" and d.type == 2 and d.data.name in self.commands:
            self.call(self.commands[d.data.name], Interaction(d))

    def on_ready(self):
        try:
            x = self.request("get", f"{API}/users/@me/guilds")
            x.raise_for_status()
            self.guilds = [Guild(self.token, DefaultMunch.fromDict(g)) for g in x.json()]
        except (requests.RequestException, ValueError) as e:
            print(f"[ Error ] Could not get the server list: {e}")
        if self.ready:
            self.ready()

    def heartbeat(self, ws, interval: float, stop: threading.Event, acknowledged: threading.Event):
        # The first one comes after a random part of the interval, as Discord asks.
        wait = interval * random.random()
        while not stop.wait(wait):
            wait = interval
            try:
                if not acknowledged.is_set():
                    self.drop(ws)  # connection is dead: the main loop reconnects
                    return
                acknowledged.clear()
                ws.send(json.dumps({"op": 1, "d": self.sequence}))
            except Exception:
                return

    def drop(self, ws):
        """Ends a dead connection from the heartbeat thread, keeping the session."""
        try:
            ws.send_close(RECONNECT)
        except (OSError, websocket.WebSocketException):
            pass
        try:
            ws.sock.shutdown(socket.SHUT_RDWR)  # wakes up the waiting recv
        except (OSError, AttributeError):
            pass

    def identify(self):
        self.send(2, {
            "token": self.token,
            "intents": self.intents,
            "properties": {"os": "linux", "browser": "microcord", "device": "microcord"},
        })

    def forget_session(self):
        self.session_id = self.resume_gateway_url = self.sequence = None

    def connect(self):
        """One connection, from start to end. Returns the close code, if any."""
        url = self.resume_gateway_url or "wss://gateway.discord.gg"
        try:
            self.ws = websocket.create_connection(
                url.rstrip("/") + GATEWAY_QUERY, timeout=30, class_=GatewaySocket)
        except (OSError, websocket.WebSocketException):
            # If resuming keeps failing, start over at the normal address.
            self.failed_connects += 1
            if self.failed_connects >= 3:
                self.forget_session()
            raise
        self.failed_connects = 0
        stop = threading.Event()
        acknowledged = threading.Event()  # one per connection
        status = RECONNECT
        try:
            while True:
                opcode, raw = self.ws.recv_data()
                if opcode == websocket.ABNF.OPCODE_CLOSE:
                    return int.from_bytes(raw[:2], "big") if len(raw) >= 2 else None
                i = DefaultMunch.fromDict(json.loads(raw))
                if i.s is not None:
                    self.sequence = i.s

                if i.op == 10:  # hello
                    self.ws.settimeout(None)  # from here the heartbeat watches the connection
                    acknowledged.set()
                    threading.Thread(
                        target=self.heartbeat,
                        args=(self.ws, i.d.heartbeat_interval / 1000, stop, acknowledged),
                        daemon=True,
                    ).start()
                    if self.session_id:
                        self.send(6, {"token": self.token, "session_id": self.session_id, "seq": self.sequence})
                    else:
                        self.identify()
                elif i.op == 11:  # heartbeat received
                    acknowledged.set()
                elif i.op == 1:  # Discord wants a heartbeat now
                    self.send(1, self.sequence)
                elif i.op == 7:  # please reconnect
                    return None
                elif i.op == 9:  # session invalid; d tells if it can be resumed
                    if not i.d:
                        self.forget_session()
                    time.sleep(random.uniform(1, 5))
                    return None
                elif i.op == 0:
                    self.dispatch(i.t, i.d)
        except KeyboardInterrupt:
            status = websocket.STATUS_NORMAL  # really leaving: go offline now
            raise
        finally:
            stop.set()
            self.ws.close(status=status)
            self.ws.shutdown()

    def run(self, intents: int = Intents.DEFAULT):
        """Connects and stays connected until Ctrl+C or a fatal error."""
        self.intents = intents
        wait = 1
        while True:
            started = time.monotonic()
            try:
                code = self.connect()
            except KeyboardInterrupt:
                return
            except (OSError, websocket.WebSocketException) as e:
                print(f"[ Error ] Connection lost: {e}")
                code = None
            if code in FATAL_CLOSE_CODES:
                raise SystemExit(f"[ Error ] {FATAL_CLOSE_CODES[code]}")
            if code in (4007, 4009):
                self.forget_session()
            # Slower and slower while it keeps failing.
            wait = 1 if time.monotonic() - started > 60 else min(wait * 2, 60)
            try:
                time.sleep(wait)
            except KeyboardInterrupt:
                return
