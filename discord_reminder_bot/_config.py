from __future__ import annotations

import os
from functools import cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytz
from loguru import logger


@cache
def get_scheduler_timezone() -> pytz.BaseTzInfo:
    """Load (once) and return the configured timezone.

    The timezone is read from the ``TIMEZONE`` environment variable on the first
    call and cached. This lazy-loading approach allows test fixtures to set
    ``TIMEZONE`` before any code imports this module. Call
    ``get_scheduler_timezone.cache_clear()`` to reload it.

    Returns:
        A valid pytz timezone instance.

    Raises:
        ValueError: If the ``TIMEZONE`` env var is missing or invalid.
    """
    config_timezone: str | None = os.getenv("TIMEZONE")
    if not config_timezone:
        msg = "Missing timezone. Please set the TIMEZONE environment variable."
        raise ValueError(msg)

    # Validate the timezone string
    try:
        ZoneInfo(config_timezone)
    except (ZoneInfoNotFoundError, ModuleNotFoundError) as e:
        msg = f"Invalid timezone: {config_timezone}. Error: {e}"
        raise ValueError(msg) from e

    logger.info(f"Using timezone: {config_timezone}. If this is incorrect, please set the TIMEZONE environment variable.")
    return pytz.timezone(config_timezone)
