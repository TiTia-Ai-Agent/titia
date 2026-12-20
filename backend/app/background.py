"""Everything that runs quietly in the background is registered here, so main.py stays short.
Each function is called every scheduler tick (30 seconds) and must decide for itself whether it is due."""
from . import scheduler


def install():
    from . import heartbeat, kanban
    from .skills import curator
    from .gateway import manager
    for fn in (curator.maybe_run, kanban.tick, heartbeat.maybe_beat, manager.supervise):
        if fn not in scheduler.EXTRA_TICKS:
            scheduler.EXTRA_TICKS.append(fn)
