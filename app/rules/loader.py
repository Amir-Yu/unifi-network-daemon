import os

import yaml

from app.rules.yaml_rule import YamlRule


def load_yaml_rules(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        data = yaml.safe_load(f) or {}
    return [YamlRule(spec) for spec in data.get("rules", [])]
