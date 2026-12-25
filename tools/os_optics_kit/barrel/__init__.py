"""Provisional lens barrels (``os-optics-kit barrel``): an opaque, absorbing tube generated from the physical envelopes of a
coaxial lens or lens group, and what it takes from the light.

Modules:

* ``envelope``: the housed elements' outer radii and axial extents about their common axis, from the Engine's own bodies;
* ``wall``: the bore as steps along the axis, and the closed facet mesh of the barrel around it;
* ``derive``: the derived Project (the source Project and the barrel), its record, and whether that record still holds;
* ``compare``: the same launched rays traced by the Engine without and with the barrel.

Nothing here imports ``os_optics`` at module import time.
"""
