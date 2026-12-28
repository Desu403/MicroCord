# MicroCord

A minimal Discord library with slash commands and message events, made for simple bots.

## Install

```sh
pip install git+https://github.com/Desu403/MicroCord.git
```

(The `microcord` package on PyPI is a different project.)

## Set up the bot

1. Create an application at https://discord.com/developers/applications and copy the token from its **Bot** page.
2. On the same page, turn on **Message Content Intent**, or the bot can't read messages.
3. Under **OAuth2 → URL Generator**, tick `bot` and `applications.commands`, and open the link to add the bot to your server.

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

## Changes in 2.0

- Uses version 10 of Discord's API and gateway; the old version 6 is out of date
- Slash commands are answered now
- Reconnects by itself and continues where it stopped
- `run()` blocks until the bot stops. An error in one of your functions no longer stops the bot
- `get_channel`, which never did anything, is gone
