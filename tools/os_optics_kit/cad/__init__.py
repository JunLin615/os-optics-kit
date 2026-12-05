"""CAD import (STEP, IGES, STL) for OS Optics Projects: the ``os-optics-kit cad`` command.

Modules:

* ``model``: the records the readers produce and the importer consumes (pure Python);
* ``stl``: the STL reader (ASCII and binary, pure Python);
* ``meshes``: triangle-mesh checks, welding and the facet-solid model (pure Python, Engine checks when installed);
* ``occ``: the STEP and IGES backend (Open CASCADE through ``OCP``, a dependency of the kit on the platforms it has
  wheels for): reading, units, assemblies, shells to solids, tessellation, analytic B-Rep faces;
* ``optics``: optical elements recognized from analytic faces (lenses, cylindrical lenses, cemented groups, axicons,
  mirrors, windows, prisms) as declared Engine models;
* ``assemble``: the Project: components, poses, materials, a probe beam, placement into an existing Project.

Nothing here imports ``OCP`` or ``os_optics`` at module import time.
"""
