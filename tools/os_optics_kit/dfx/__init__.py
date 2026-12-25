"""DFX: opt-in design-for-manufacture (DFM), design-for-assembly (DFA) and design-for-test (DFT) screening of a
Project (``os-optics-kit dfx``).

Read-only and never part of ``project run``/``check``, ``cases verify``, studies or ``present``: nothing outside this
package imports it, except ``export manufacturing``, which reads a requirements file with ``requirements``. Modules:

* ``model``: subjects, metric definitions, measurements, units and outcomes (the shared records);
* ``metrics``: the catalog of every metric (the union of the family modules' ``METRICS``);
* ``surface_metrics``: slope, local radii, reference-sphere departure and inflections of rotationally symmetric
  surfaces over a radial domain, each certified (exact to rounding level or carrying a certified bound);
* ``thickness``: the smallest glass thickness of a lens part over its outline region and along its outline, certified
  the same way;
* ``interval``: the validated numerics behind them (outward-rounded intervals, derivative enclosures, certified
  extrema in one or more variables, certified sign changes);
* ``air_gaps``: the smallest gap between neighbouring lenses and mirrors, along a common axis or, by ``distance``, in
  space; ``clearance``: the walls and gaps of one Project as findings (``dfx geometry``, ``optimize``);
* ``dfm`` (geometry), ``incidence`` (the angles of a saved run's rays on each surface and its coating), ``mounting``
  (clear apertures against what the mounts leave open), ``screening`` (requested tolerances against published
  capability), ``dfa`` (optical-body interference, unit envelopes, assembly-plan findings), ``insertion`` (straight
  insertion in the plan's order), ``dft`` (test-method coverage and accuracy): measurements;
* ``requirements``: the structured requirements file and the lens spec's declarations, per part and surface;
* ``profile``: the capability profile (rules, limits, scopes, policies, methods, processes, sources), its validation,
  layering and limit resolution; ``table``: its CSV / Markdown table form and import;
* ``evaluate``: measurements + profile + selection -> report (pure); ``report``: JSON, Markdown, CSV;
* ``inputs`` and ``command``: reading the inputs and the ``dfx`` command.

The bundled default profile (``data/public-screening.json``) holds public-data screening limits: published typical
capabilities and stated assumptions, never a supplier's approval.
"""
