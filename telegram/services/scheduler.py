"""
services/scheduler.py — strategy auto-refresh state tracking and status footer.
"""

import asyncio
from config import STRATEGIES


def is_running(bot_data: dict, strategy_id: str) -> bool:
    """Return True if a scheduler task for this strategy is active."""
    task: asyncio.Task | None = bot_data.get(f"sched_task_{strategy_id}")
    return task is not None and not task.done()


def status_footer(bot_data: dict) -> str:
    """
    Build the status block shown above the main menu.
    Shows a green/red dot per schedulable strategy with its auto-refresh state.
    """
    lines = []
    for sid, info in STRATEGIES.items():
        if not info.get("schedulable"):
            continue
        dot    = "🟢" if is_running(bot_data, sid) else "🔴"
        state  = "ON" if is_running(bot_data, sid) else "OFF"
        lines.append(f"{dot}  {sid} — {info['name']}  auto-refresh: {state}")

    if not lines:
        return ""
    return "\n\n" + "\n".join(lines)
