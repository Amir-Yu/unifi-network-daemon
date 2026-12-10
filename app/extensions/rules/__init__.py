from app.extensions.rules.extension import RulesExtension
from app.rules.loader import load_yaml_rules


def make(deps):
    return RulesExtension(load_yaml_rules(deps["rules_path"]))


__all__ = ["RulesExtension", "make"]
