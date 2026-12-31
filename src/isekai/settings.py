from __future__ import annotations

import re
from typing import Any

from nonebot import get_driver

_ID_SPLIT_PATTERN = re.compile(r"[,\s]+")
_TRUTHY_VALUES = {"1", "true", "yes", "on"}


def parse_id_set(value: Any) -> frozenset[int]:
    if value is None:
        return frozenset()
    if isinstance(value, str):
        tokens = _ID_SPLIT_PATTERN.split(value.strip().strip("[]"))
    elif isinstance(value, (list, tuple, set, frozenset)):
        tokens = [str(item).strip() for item in value]
    else:
        tokens = [str(value).strip()]
    result: set[int] = set()
    for token in tokens:
        if not token:
            continue
        try:
            parsed = int(token)
        except ValueError:
            continue
        if parsed > 0:
            result.add(parsed)
    return frozenset(result)


def _config_value(name: str) -> Any:
    return getattr(get_driver().config, name, None)


def admin_user_ids() -> frozenset[int]:
    configured = parse_id_set(_config_value("isekai_admin_user_ids"))
    if configured:
        return configured
    superusers = getattr(get_driver().config, "superusers", set())
    return parse_id_set(superusers)


def allowed_group_ids() -> frozenset[int]:
    return parse_id_set(_config_value("isekai_allowed_group_ids"))


def season_auto_reset_enabled() -> bool:
    value = _config_value("isekai_season_auto_reset_enabled")
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in _TRUTHY_VALUES
