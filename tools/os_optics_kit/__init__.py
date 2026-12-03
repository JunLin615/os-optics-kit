"""os-optics-kit: tools, cases and the optical-design agent skill for OS Optics.

The tools are modules of this package and subcommands of ``os-optics-kit``; the cases and the skill
(``skills/optical-design/``) ship as package data. The engine (``os_optics``, PyPI ``os-optics``) is imported only
by the functions that need it.
"""

from ._version import __version__

__all__ = ["__version__"]
