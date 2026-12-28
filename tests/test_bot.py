"""Runs bots against a fake Discord on this computer: no token, no internet.

    python -m unittest discover tests
"""
import contextlib
import io
import json
import os
import re
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import websocket
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

import microcord
import microcord.client
import microcord.interaction
from microcord.events import message_create, ready

README = Path(__file__).resolve().parent.parent / "README.md"
ANN = {"id": "5", "username": "ann", "discriminator": "0"}


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.headers = data, status, {}
        self.ok = status < 400
        self.text = json.dumps(data)

    def json(self):
        return self.data

    def raise_for_status(self):
        if not self.ok:
            raise microcord.client.requests.HTTPError(f"HTTP {self.status_code}")


class FakeAPI:
    """Stands in for requests.Session; `limits` is how many 429s come first."""

    def __init__(self, guild_status=200, limits=0):
        self.headers = {}
        self.posts = []
        self.guild_status = guild_status
        self.limits = limits

    def get(self, url, **kwargs):
        if url.endswith("/guilds"):
            return Response([{"id": "9", "name": "srv"}], self.guild_status)
        return Response({"id": "1"})

    def post(self, url, json=None, **kwargs):
        if self.limits:
            self.limits -= 1
            return Response({"retry_after": 1.5, "global": False}, 429)
        self.posts.append((url, json))
        return Response({})


class FakeTime:
    """The client's waits, without the waiting."""

    def __init__(self):
        self.waits = []
        self.sleep = self.waits.append
        self.monotonic = time.monotonic


class Gateway:
    """A fake gateway. `scripts` holds one function per expected connection."""

    def __init__(self, *scripts):
        self.scripts = scripts
        self.received = []  # one list of payloads per connection
        self.paths = []
        self.closed_with = {}

    def handle(self, ws):
        number = len(self.received)
        payloads = []
        self.received.append(payloads)
        self.paths.append(ws.request.path)
        ws.send(json.dumps({"op": 10, "d": {"heartbeat_interval": 200}}))
        acknowledge = threading.Event()
        acknowledge.set()

        def read():
            try:
                for raw in ws:
                    payload = json.loads(raw)
                    payloads.append(payload)
                    if payload["op"] == 1 and acknowledge.is_set():
                        ws.send(json.dumps({"op": 11}))
            except ConnectionClosed:
                pass

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        time.sleep(0.1)
        self.scripts[min(number, len(self.scripts) - 1)](ws, acknowledge)
        reader.join(5)
        close = ws.protocol.close_rcvd
        self.closed_with[number] = close.code if close else None

    @contextlib.contextmanager
    def running(self):
        with serve(self.handle, "127.0.0.1", 0) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.url = f"ws://127.0.0.1:{server.socket.getsockname()[1]}"
            connect = websocket.create_connection

            def local(url, **kwargs):
                return connect(url.replace("wss://gateway.discord.gg", self.url), **kwargs)

            with mock.patch.object(microcord.client.websocket, "create_connection", local):
                try:
                    yield
                finally:
                    server.shutdown()

    def event(self, ws, name, sequence, data):
        ws.send(json.dumps({"op": 0, "t": name, "s": sequence, "d": data}))

    def ready(self, ws):
        self.event(ws, "READY", 1, {
            "session_id": "sess",
            "resume_gateway_url": self.url,
            "user": {"id": "1", "username": "bot", "discriminator": "0"},
        })


class BotTest(unittest.TestCase):
    def setUp(self):
        self.api = FakeAPI()
        self.time = FakeTime()
        self.replies = []

        def reply(url, json=None, **kwargs):
            self.replies.append((url, json))
            return Response({}, 204)

        for patch in (
            mock.patch.object(microcord.client.requests, "Session", lambda: self.api),
            mock.patch.object(microcord.client, "time", self.time),
            mock.patch.object(microcord.interaction.requests, "post", reply),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.output = io.StringIO()

    def run_bot(self, client):
        """client.run() in the background, so a hang fails instead of blocking."""
        result = []

        def run():
            try:
                client.run()
            except BaseException as e:
                result.append(e)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(8)
        self.assertFalse(thread.is_alive(), "the bot did not stop")
        time.sleep(0.2)  # let the handler threads finish
        return result[0]

    def wait_for(self, condition):
        end = time.monotonic() + 5
        while not condition() and time.monotonic() < end:
            time.sleep(0.02)

    def test_reconnect_and_resume(self):
        got = []

        def first(ws, acknowledge):
            gateway.ready(ws)
            self.wait_for(lambda: "ready" in got)
            message = {"id": "3", "author": ANN}
            gateway.event(ws, "MESSAGE_CREATE", 2, dict(message, content="boom"))
            gateway.event(ws, "MESSAGE_CREATE", 3, dict(message, content="hi"))
            command = {"id": "7", "type": 2, "token": "tk", "data": {"name": "ping"}}
            gateway.event(ws, "INTERACTION_CREATE", 4, dict(command, member={"user": ANN}))
            gateway.event(ws, "INTERACTION_CREATE", 5, dict(command, user=ANN))
            time.sleep(0.6)
            ws.send(json.dumps({"op": 7}))

        def silent(ws, acknowledge):
            acknowledge.clear()  # the client has to notice and leave

        def restart(ws, acknowledge):
            ws.close(1012)

        def refuse(ws, acknowledge):
            ws.close(4014)

        gateway = Gateway(first, silent, restart, refuse)
        with gateway.running(), contextlib.redirect_stdout(self.output):
            client = microcord.Client("T")

            @client.event(ready)
            def on_ready():
                got.append(f"ready {client.user} {client.guilds[0].name}")
                got.append("ready")

            @client.event(message_create)
            def on_message(msg):
                if msg.content == "boom":
                    raise ValueError("user bug")
                got.append(f"{msg.author}: {msg.content}")

            @client.command(name="ping", description="d", guild_id=4)
            def ping(interaction):
                got.append(f"cmd by {interaction.author}")
                interaction.reply("pong")

            error = self.run_bot(client)

        self.assertIn("Privileged", str(error))
        self.assertEqual(
            sorted(got),
            sorted(["ready bot srv", "ready", "ann: hi", "cmd by ann", "cmd by ann"]))
        self.assertIn("user bug", self.output.getvalue())
        self.assertIn("/v10/applications/1/guilds/4/commands", self.api.posts[0][0])
        self.assertEqual(self.replies[0][1], {"type": 4, "data": {"content": "pong"}})

        self.assertEqual(len(gateway.received), 4)
        self.assertTrue(all("v=10" in path for path in gateway.paths))
        first_payloads = gateway.received[0]
        identify = [p for p in first_payloads if p["op"] == 2]
        self.assertEqual(identify[0]["d"]["intents"], 37377)
        self.assertIn(5, [p["d"] for p in first_payloads if p["op"] == 1])
        for later in gateway.received[1:]:
            self.assertEqual([p["op"] for p in later if p["op"] in (2, 6)], [6])
            self.assertEqual(next(p["d"]["seq"] for p in later if p["op"] == 6), 5)
        # 1000 or 1001 would have ended the session
        for number in (0, 1, 2):
            self.assertNotIn(gateway.closed_with[number], (1000, 1001), number)

    def test_server_list_failure(self):
        self.api.guild_status = 500
        got = []

        def session(ws, acknowledge):
            gateway.ready(ws)
            self.wait_for(lambda: got)
            ws.close(4004)

        gateway = Gateway(session)
        with gateway.running(), contextlib.redirect_stdout(self.output):
            client = microcord.Client("T")
            client.event(ready)(lambda: got.append(client.guilds))
            error = self.run_bot(client)
        self.assertIn("Token invalid", str(error))
        self.assertEqual(got, [[]])

    def test_readme_example(self):
        example = re.search(r"## Example\n\n```py\n(.*?)```", README.read_text(), re.S).group(1)

        def session(ws, acknowledge):
            gateway.ready(ws)
            self.wait_for(lambda: "Logged in" in self.output.getvalue())
            gateway.event(ws, "MESSAGE_CREATE", 2, {"id": "3", "content": "hi", "author": ANN})
            gateway.event(ws, "INTERACTION_CREATE", 3, {
                "id": "7", "type": 2, "token": "tk", "data": {"name": "ping"}, "user": ANN})
            self.wait_for(lambda: self.replies)
            ws.close(4004)

        gateway = Gateway(session)
        with gateway.running(), mock.patch.dict(os.environ, DISCORD_TOKEN="T"), \
                contextlib.redirect_stdout(self.output):
            with self.assertRaises(SystemExit):
                exec(compile(example, "README.md", "exec"), {})
            time.sleep(0.2)
        self.assertIn("Logged in as bot", self.output.getvalue())
        self.assertIn("[ ann ] hi", self.output.getvalue())
        self.assertIn("/guilds/123456789012345678/commands", self.api.posts[0][0])
        self.assertEqual(self.replies[0][1]["data"]["embeds"], [
            {"title": "Pong!", "description": "This bot is running", "color": 0xfafafa}])

    def test_rate_limited_registration(self):
        self.api.limits = 2
        with contextlib.redirect_stdout(self.output):
            client = microcord.Client("T")
            client.command(name="ping", description="d")(print)
        self.assertEqual(self.time.waits, [1.5, 1.5])
        self.assertEqual(len(self.api.posts), 1)
        self.assertIn("ping", client.commands)

    def test_refused_reply(self):
        data = microcord.client.DefaultMunch.fromDict(
            {"id": "7", "token": "secret", "data": {"name": "ping"}, "user": ANN})
        interaction = microcord.interaction.Interaction(data)
        refused = lambda url, **kwargs: Response({"message": "Unknown interaction"}, 404)
        with mock.patch.object(microcord.interaction.requests, "post", refused):
            with self.assertRaisesRegex(RuntimeError, "404.*Unknown interaction"):
                interaction.reply("late")

    def test_guild_locale(self):
        data = microcord.client.DefaultMunch.fromDict({"id": "9", "preferred_locale": "nl"})
        guild = microcord.Guild("T", data)
        self.assertEqual((guild.preferred_locale, guild.preffered_locale), ("nl", "nl"))
        self.assertIsNone(guild.member_count)


if __name__ == "__main__":
    unittest.main()
