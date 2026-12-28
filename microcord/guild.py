from munch import DefaultMunch

import requests

from .user import User
from .channel import Channel

class Guild:
    def __init__(self, token: str, data: object):
        self.token = token
        self.id = data.id
        self.emojis = data.emojis if data.emojis else None
        self.joined_at = data.joined_at if data.joined_at else None
        self.premium_subscription_count = data.premium_subscription_count
        self.icon = data.icon
        self.preferred_locale = data.preferred_locale
        self.roles = data.roles
        self.member_count = data.member_count
        self.name = data.name

    @property
    def preffered_locale(self):
        """Old, misspelled name of preferred_locale."""
        return self.preferred_locale

    def __repr__(self):
        return f"MicroCord.Guild(emojis={self.emojis}, joined_at={self.joined_at}, premium_subscription_count={self.premium_subscription_count}, icon={self.icon}, preferred_locale={self.preferred_locale}, roles={self.roles}, member_count={self.member_count}, name={self.name}, id={self.id})"
