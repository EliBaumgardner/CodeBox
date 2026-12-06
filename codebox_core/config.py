"""Layered TOML configuration helpers and shared model defaults."""

import os
import tomllib

DEFAULT_AGY_FALLBACK_MODEL = "gemini-4-hydrogen-high"


def overlay(base, top):
    """Return base with every key of top merged over it, recursing into nested dicts."""
    for key, value in top.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = overlay(dict(base[key]), value)
        else:
            base[key] = value
    return base


def load_layered_toml(path, defaults=None):
    """Load a TOML file over defaults, overlaying its sibling .local.toml if present."""
    settings = dict(defaults) if defaults is not None else {}
    if path is None:
        return settings
    layers = [path]
    if path.endswith(".toml"):
        layers.append(path[:-len(".toml")] + ".local.toml")
    for layer in layers:
        if os.path.isfile(layer):
            with open(layer, "rb") as fh:
                overlay(settings, tomllib.load(fh))
    return settings
