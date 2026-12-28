# MicroCord

A minimal Discord library with slash commands and message events, made for simple bots.

## Install

Needs Python 3.9 or newer.

```sh
pip install git+https://github.com/Desu403/MicroCord.git
```

(The `microcord` package on PyPI is a different project.)

## Set up the bot

1. Create an application at https://discord.com/developers/applications. On its **Bot** page, under **Token**, click **Reset Token** and copy the new token (it is shown only once).
2. On the same page, under **Privileged Gateway Intents**, turn on **Message Content Intent**. MicroCord asks for it by default, and Discord refuses the connection while it is off.
3. On the **Installation** page, set **Install Link** to **Discord Provided Link**. Under **Default Install Settings → Guild Install**, add the scopes `applications.commands` and `bot`, and pick the permissions the bot needs (such as **View Channels**). Open the install link to add the bot to your server.

Never put the token in code that you share. The example reads it from an environment variable.

## Example

```py
import os
import microcord

from microcord.events import ready, message_create

client = microcord.Client(os.environ["DISCORD_TOKEN"])

@client.event(ready)
def on_ready():
    print(f"[ INFO ] Logged in as {client.user}")

@client.event(message_create)
def on_message(msg):
    print(f"[ {msg.author} ] {msg.content}")

# With guild_id (your server's ID) a command shows up at once, only in that server.
# Without it, it works everywhere.
@client.command(name="ping", description="Pings the bot", guild_id=123456789012345678)
def ping_command(interaction):
    embed = microcord.Embed("Pong!", "This bot is running", 0xfafafa)
    interaction.reply(embed=embed)

client.run()
```

By default the bot gets servers and messages. To choose yourself:

```py
from microcord import Intents

client.run(intents=Intents.GUILDS | Intents.GUILD_MESSAGES)
```

`Intents.all()` also needs the Presence and Server Members intents turned on in the developer portal.

## Tests

They run against a fake Discord on your own computer, without a token or internet:

```sh
pip install . "websockets>=13"
python -m unittest discover tests
```

## Changes in 2.0

- Uses version 10 of Discord's API and gateway; the old version 6 is out of date
- Slash commands are answered now
- Reconnects by itself and continues where it stopped
- `run()` blocks until the bot stops. An error in one of your functions no longer stops the bot
- `get_channel`, which never did anything, is gone

2.0.1:

- The session is now really resumed after a reconnect
- `Interaction.reply` reports when Discord refuses a reply, and embeds are sent without empty parts
- Waits and tries again when Discord says requests come too fast
- A failing server list request no longer stops the bot
- `guild.preferred_locale` and `guild.roles` are filled in (`preffered_locale` still works)
