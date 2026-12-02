from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import] - reproduces a real `python -m` launch
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from apscheduler.job import Job
from apscheduler.triggers.interval import IntervalTrigger

from discord_reminder_bot import main

if TYPE_CHECKING:
    from collections.abc import Callable

REPO_ROOT: Path = Path(__file__).resolve().parents[1]

FUNC_REFS: list[str] = [
    "__main__:send_to_discord",
    "discord_reminder_bot.main:send_to_discord",
]
"""Both spellings that persisted APScheduler job stores can contain.

The spelling depends on how the bot was launched when the job was created
(``__main__`` for direct/``-m`` launches, the importable name for entry points).
"""


def _job_state(func_ref: str) -> dict[str, object]:
    """Build a serialized APScheduler job state with the given function reference.

    This mirrors the structure that ``Job.__getstate__`` pickles into the
    SQLAlchemy job store (see the JSON dumps of ``apscheduler_jobs``).

    Args:
        func_ref: The textual ``module:function`` reference to store.

    Returns:
        A job state dictionary accepted by ``Job.__setstate__``.
    """
    return {
        "version": 1,
        "id": "d8a4e850245f4b06bcc04e53f13ccbbb",
        "func": func_ref,
        "trigger": IntervalTrigger(seconds=30),
        "executor": "default",
        "args": [],
        "kwargs": {
            "channel_id": 395317861578571776,
            "message": "https://www.webhallen.com/se/member/1988580/supply-drop",
            "author_id": 126462229892694018,
        },
        "name": "send_to_discord",
        "misfire_grace_time": 1,
        "coalesce": True,
        "max_instances": 1,
        "next_run_time": None,
    }


@pytest.mark.parametrize("func_ref", FUNC_REFS)
def test_persisted_job_state_resolves_to_live_callable(func_ref: str) -> None:
    """Loading a job from the store must use the running module's function.

    APScheduler reconstructs stored jobs via ``Job.__setstate__``, which calls
    ``ref_to_obj`` on the stored func reference. If the reference points at a
    separately imported copy of ``discord_reminder_bot.main``, the job runs
    against a second, never-started ``bot`` and fails with "Bot is not ready!".
    Both the old (``__main__``) and new (``discord_reminder_bot.main``) refs must
    therefore resolve to the same live function.
    """
    main._register_module_aliases()

    job = Job.__new__(Job)
    job.__setstate__(_job_state(func_ref))

    assert job.func is main.send_to_discord, f"{func_ref} did not resolve to the live send_to_discord"
    assert job.func.__globals__["bot"] is main.bot, f"{func_ref} resolved to a different bot instance"


def test_both_func_refs_resolve_to_same_live_callables() -> None:
    """``__main__`` and ``discord_reminder_bot.main`` refs must be interchangeable."""
    from apscheduler.util import ref_to_obj

    main._register_module_aliases()

    for name in ("send_to_discord", "send_to_user"):
        live: Callable[..., object] = getattr(main, name)
        legacy = ref_to_obj(f"__main__:{name}")
        canonical = ref_to_obj(f"discord_reminder_bot.main:{name}")

        assert legacy is live, f"__main__:{name} did not resolve to the live callable"
        assert canonical is live, f"discord_reminder_bot.main:{name} did not resolve to the live callable"
        assert legacy is canonical, f"the two references for {name} resolved to different objects"


def _run_probe(tmp_path: Path, name: str, script: str) -> None:
    """Run a launch-mode probe in a clean subprocess.

    Args:
        tmp_path: Temporary directory for the probe and its job store.
        name: File name for the probe script.
        script: Python source to execute as that script.
    """
    script_path: Path = tmp_path / name
    script_path.write_text(script, encoding="utf-8")

    env = {
        "PATH": str(Path(sys.executable).parent),
        "PYTHONPATH": str(REPO_ROOT),
        "BOT_TOKEN": "test-token",
        "SENTRY_DSN": "",
        "SQLITE_LOCATION": str(tmp_path / "jobs.sqlite"),
        "DATA_DIR": str(tmp_path / "data"),
        "TIMEZONE": "UTC",
    }

    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed interpreter/script, no shell
        [sys.executable, str(script_path)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    assert "OK" in result.stdout


def test_register_module_aliases_under_dash_m_launch(tmp_path: Path) -> None:
    """Reproduce ``python -m discord_reminder_bot.main`` in a subprocess.

    Under ``-m`` (Docker/uv) the running module lives only in
    ``sys.modules["__main__"]``. Resolving ``discord_reminder_bot.main:...``
    would import a second copy. ``_register_module_aliases`` (called at the
    start of ``setup_hook``) must make both references point at the live module
    and its bot.
    """
    _run_probe(
        tmp_path,
        "dash_m_probe.py",
        """
import runpy
import sys

import discord

# Stop the module from actually connecting to Discord when executed as __main__.
discord.Client.run = lambda self, token: None

runpy._run_module_as_main("discord_reminder_bot.main")

main_mod = sys.modules["__main__"]
assert main_mod.__name__ == "__main__", main_mod.__name__
assert "discord_reminder_bot.main" not in sys.modules, "expected -m style loading without the canonical module name"

# This is what setup_hook() does before loading jobs from the store.
main_mod._register_module_aliases()

from apscheduler.util import ref_to_obj

legacy = ref_to_obj("__main__:send_to_discord")
canonical = ref_to_obj("discord_reminder_bot.main:send_to_discord")

assert legacy is main_mod.send_to_discord
assert canonical is main_mod.send_to_discord, "canonical ref resolved to a duplicate module"
assert canonical.__globals__["bot"] is main_mod.bot, "canonical ref uses a different bot instance"
print("OK")
""",
    )


def test_register_module_aliases_under_entry_point_launch(tmp_path: Path) -> None:
    """Reproduce a console entry point (e.g. ``poetry run bot``) in a subprocess.

    Entry points import the module, so it exists as
    ``discord_reminder_bot.main`` and ``__main__`` is the generated launcher.
    The canonical reference already resolves correctly; the alias must also
    expose the live callables on ``__main__`` for jobs persisted with that
    spelling.
    """
    _run_probe(
        tmp_path,
        "entry_point_probe.py",
        """
from apscheduler.util import ref_to_obj

from discord_reminder_bot import main

main._register_module_aliases()

legacy = ref_to_obj("__main__:send_to_discord")
canonical = ref_to_obj("discord_reminder_bot.main:send_to_discord")

assert canonical is main.send_to_discord
assert legacy is main.send_to_discord, "__main__ ref did not resolve to the imported module"
assert legacy.__globals__["bot"] is main.bot, "__main__ ref uses a different bot instance"
print("OK")
""",
    )
