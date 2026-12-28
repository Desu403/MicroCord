import requests

from .user import User

USER_AGENT = "DiscordBot (https://github.com/Desu403/MicroCord, 2.0.1)"

class Interaction:
    def __init__(self, data: object):
        self.id = data.id
        self.token = data.token
        self.name = data.data.name
        self.author = User(self.token, data.member.user if data.member else data.user)  # no member in DMs

    def __repr__(self):
        return f"MicroCord.Interaction(id={self.id}, name={self.name}, author={self.author})"

    def reply(self, content: str = None, embed: object = None):
        data = {}
        if content is not None:
            data["content"] = content
        if embed:
            data["embeds"] = [embed.to_dict()]
        try:
            x = requests.post(
                f"https://discord.com/api/v10/interactions/{self.id}/{self.token}/callback",
                json={"type": 4, "data": data},
                headers={"User-Agent": USER_AGENT},
                timeout=10,
            )
        except requests.RequestException as e:
            # The original error shows the URL, which holds the interaction's token.
            raise RuntimeError(f"reply failed: {type(e).__name__}") from None
        if not x.ok:
            raise RuntimeError(f"reply failed: HTTP {x.status_code} {x.text}")
