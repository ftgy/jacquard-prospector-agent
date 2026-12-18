"""
The dashboard's background research: one task at a time, with its log.

Every "Investigar" button in the page (a niche's job ads or problems, a piece of
software, companies' websites and reviews) starts a task here. One at a time,
because they share the saved runs and the spending of the LiteLLM key; the page
polls status() and shows the log.
"""

import threading
from datetime import datetime, timezone

_task: dict = {"running": False}
_guard = threading.Lock()
LOG_LINES = 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def status() -> dict:
    return {**_task, "log": list(_task.get("log", []))}


def start(kind: str, label: str, work, target: dict | None = None) -> dict:
    """Run `work(log)` on a background thread. `kind` and `target` say what it's
    about (e.g. "jobs", {"niche": 18}), for the page to refresh the right view
    when it ends. RuntimeError if a task is already running."""
    with _guard:
        if _task.get("running"):
            raise RuntimeError(f"Ya hay una tarea en marcha: {_task['label']}. "
                               "Espera a que termine.")
        _task.clear()
        _task.update(running=True, kind=kind, label=label, target=target or {}, log=[],
                     error=None, started_at=_now(), finished_at=None)

    def log(line) -> None:
        _task["log"] = (_task["log"] + [str(line)])[-LOG_LINES:]

    def run():
        from .pains import BudgetStop
        from .service import friendly_api_error
        try:
            work(log)
        except BudgetStop as e:
            _task["error"] = f"Parado por el tope de gasto. {e}"
        except SystemExit as e:  # make_client() with no API key
            _task["error"] = str(e)
        except Exception as e:  # shown in the page instead of a stuck task
            _task["error"] = friendly_api_error(e)
        finally:
            _task.update(running=False, finished_at=_now())

    snapshot = status()
    threading.Thread(target=run, daemon=True).start()
    return snapshot
