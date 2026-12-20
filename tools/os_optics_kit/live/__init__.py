"""Opt-in live telemetry: a file channel beside a run, written by ``os-optics-kit live run``, read by ``view --live``.

Nothing here runs unless ``live`` or ``view --live`` is used; ordinary ``os-optics project run`` is untouched, except
where a product's ``os-optics`` command is ``live.auto`` and its environment asks for a feed (OS_OPTICS_KIT_LIVE_AUTO).
The channel module is pure standard library (it never imports the Engine).
"""
