class Embed:
    def __init__(
        self,
        title: str,
        description: str,
        color: int,
    ):
        self.title = title
        self.description = description
        self.color = color
        self.footer = {}
        self.author = {}
        self.fields = []

    def set_footer(self, text: str, icon_url: str = None):
        self.footer = {
            "text": text,
            "icon_url": icon_url,
        }

    def set_author(self, name: str, url: str = None, icon_url: str = None):
        self.author = {
            "name": name,
            "url": url,
            "icon_url": icon_url,
        }

    def add_field(self, name: str, value: str, inline: bool = False):
        self.fields.append({
            "name": name,
            "value": value,
            "inline": inline,
        })

    def to_dict(self):
        data = {
            "title": self.title,
            "description": self.description,
            "color": self.color,
        }
        # Parts that were never set are left out: Discord wants a footer to
        # have text and an author to have a name.
        for key, part in (("footer", self.footer), ("author", self.author)):
            if part:
                data[key] = {k: v for k, v in part.items() if v is not None}
        if self.fields:
            data["fields"] = self.fields
        return data
