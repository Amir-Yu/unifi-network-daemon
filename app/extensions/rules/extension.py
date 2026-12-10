"""Rules: runs the declarative rules from rules.yml, each with its own switch."""

from app.extensions.base import Extension, Field
from app.core.ui_state import UiState
from app.extensions.rules.view import (
    COLUMNS,
    RuleGroup,
    build_row,
    fires_by_rule,
    group_by_prefix,
    sort_name,
    sorted_rows,
)
from app.rules.yaml_rule import YamlRule

_FLAG = Field("enabled", "bool", "Enabled")  # reuses bool coercion for toggle


class RulesExtension(Extension):
    id = "rules"
    name = "Rules"
    description = "Runs the rules defined in rules.yml"
    order = 30
    tab_template = "rules/tab.html"

    def __init__(self, yaml_rules: list[YamlRule]):
        self.yaml_rules = list(yaml_rules)

    def find(self, name: str) -> YamlRule | None:
        return next((r for r in self.yaml_rules if r.name == name), None)

    def tick(self, clients, ctx) -> list:
        actions = []
        for rule in self.yaml_rules:
            if not ctx.state.rule_enabled(rule.name):
                continue
            for a in rule.evaluate(clients, ctx):
                a.rule = a.rule or rule.name
                actions.append(a)
        return actions

    def handle(self, host, command, payload) -> dict:
        if command != "toggle":
            return super().handle(host, command, payload)
        name = payload.get("name")
        if self.find(name) is None:
            raise ValueError(f"unknown rule {name!r}")
        enabled = _FLAG.coerce(payload.get("enabled"))
        host.mutate(lambda: host.state.set_rule_enabled(name, enabled))
        return {"name": name, "enabled": enabled}

    def status_line(self, host) -> str:
        return f"{len(self.yaml_rules)} rules"

    def pin_label(self, host, key: str) -> str | None:
        """Tab-bar label for a pinned rule, or None when it no longer exists."""
        return key if self.find(key) is not None else None

    def tab_context(self, host, args) -> dict:
        state, rows = host.state, host.snapshot.rows()
        fires = fires_by_rule(state.log)
        built = [
            build_row(i, r, state, rows, fires) for i, r in enumerate(self.yaml_rules)
        ]
        ui = UiState(state)
        pins = set(ui.pins())
        for b in built:
            b["pinned"] = f"rules/{b['name']}" in pins
        if "rule" in args:  # a pinned tab: one rule's detail, nothing else
            one = next((b for b in built if b["name"] == args["rule"]), None)
            return {"detail_only": True, "rule": one}
        view = ui.view("rules")
        view["sort"] = sort_name(view["sort"])
        shown = sorted_rows(built, view["sort"], view["dir"])
        grouped = view["group_by"] == "prefix"
        groups = group_by_prefix(shown) if grouped else [RuleGroup("All", shown)]
        return {
            "detail_only": False,
            "rules": shown,
            "groups": groups,
            "grouped": grouped,
            "collapsed": view["collapsed"],
            "columns": COLUMNS,
            "view": view,
        }
