from app.rules import Rule, Action, client_matches, time_in_window


class YamlRule(Rule):
    def __init__(self, spec):
        self.name = spec["name"]
        self.match = spec.get("match", {})
        self.when = spec.get("when")
        self.do = spec["do"]
        self.else_ = spec.get("else")
        self.notify = spec.get("notify", False)

    def spec(self):
        """The rule as written in rules.yml, for display."""
        return {"match": self.match, "when": self.when, "do": self.do,
                "else": self.else_, "notify": self.notify}

    def _window_active(self, ctx):
        if not self.when:
            return True
        start, end = self.when["time_between"]
        return time_in_window(ctx.now, start, end)

    def evaluate(self, clients, ctx):
        actions = []
        active = self._window_active(ctx)
        for client in clients:
            if not client_matches(client, self.match, ctx):
                continue
            mac = (client.get("mac") or "").lower()
            if active:
                actions.append(Action(self.do, mac))
                if self.notify:
                    actions.append(
                        Action("notify", mac,
                               f"rule '{self.name}' -> {self.do} {mac}")
                    )
            elif self.else_:
                actions.append(Action(self.else_, mac))
        return actions
