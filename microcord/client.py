import json
import random
import threading
import time

import requests
import websocket
from munch import DefaultMunch

from .guild import Guild
from .intents import Intents
from .interaction import Interaction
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


class Client:
    def __init__(self, token):
        self.token = token
        self.commands = {}
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bot {self.token}"})
        x = self.session.get(f"{API}/users/@me")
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

    def command(self, name: str = None, description: str = None, json: dict = None, guild_id: int = None):
        def decorator(function):
            payload = json or {"name": name, "type": 1, "description": description}
            if not payload.get("name"):
                raise ValueError("a command needs a name and a description, or json")
            url = f"{API}/applications/{self.id}"
            if guild_id:
                url += f"/guilds/{guild_id}"
            x = self.session.post(f"{url}/commands", json=payload)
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
            guilds = self.session.get(f"{API}/users/@me/guilds").json()
            self.guilds = [Guild(self.token, DefaultMunch.fromDict(x)) for x in guilds]
            if self.ready:
                self.call(self.ready)

        elif event == "GUILD_CREATE" and self.guild_create:
            self.call(self.guild_create, Guild(self.token, d))

        elif event == "MESSAGE_CREATE" and self.message_create:
            self.call(self.message_create, Message(self.token, d))

        elif event == "INTERACTION_CREATE" and d.type == 2 and d.data.name in self.commands:
            self.call(self.commands[d.data.name], Interaction(d))

    def heartbeat(self, ws, interval: float, stop: threading.Event):
        # The first one comes after a random part of the interval, as Discord asks.
        wait = interval * random.random()
        while not stop.wait(wait):
            wait = interval
            try:
                if not self.acknowledged:
                    ws.close()  # connection is dead: the main loop reconnects
                    return
                self.acknowledged = False
                ws.send(json.dumps({"op": 1, "d": self.sequence}))
            except Exception:
                return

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
        self.ws = websocket.create_connection(url.rstrip("/") + GATEWAY_QUERY)
        stop = threading.Event()
        try:
            while True:
                opcode, raw = self.ws.recv_data()
                if opcode == websocket.ABNF.OPCODE_CLOSE:
                    return int.from_bytes(raw[:2], "big") if len(raw) >= 2 else None
                i = DefaultMunch.fromDict(json.loads(raw))
                if i.s is not None:
                    self.sequence = i.s

                if i.op == 10:  # hello
                    self.acknowledged = True
                    threading.Thread(
                        target=self.heartbeat,
                        args=(self.ws, i.d.heartbeat_interval / 1000, stop),
                        daemon=True,
                    ).start()
                    if self.session_id:
                        self.send(6, {"token": self.token, "session_id": self.session_id, "seq": self.sequence})
                    else:
                        self.identify()
                elif i.op == 11:  # heartbeat received
                    self.acknowledged = True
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
        finally:
            stop.set()
            self.ws.close()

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
