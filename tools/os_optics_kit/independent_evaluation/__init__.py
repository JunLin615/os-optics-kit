"""Evaluate cleared native Projects apart from the search that made them, under conditions the evaluator owns.

    from os_optics_kit import independent_evaluation as ie
    ie.create(manifest, "prescriptions", "evaluation", reader)
    ie.run("evaluation", reader)
    ie.export("evaluation", "results")

* ``contract``: the input manifest, what a reader returns, and which statements about a reading are allowed;
* ``store``: the queue on disk. Equal evaluations are done once, and a stopped run continues where it ended;
* ``clearance``: no Project may name the study. ``clear`` prepares one at the export;
* ``results``: one anonymous document per prescription and condition;
* ``comparison``: a focus, field or pupil grid checked against another on the same designs;
* ``kit_reader``: the reader that asks the installed Kit and Engine. Any object with the same methods can replace it.

The evaluator holds no solver, score or ranking. It knows opaque prescription keys, never who submitted them.
Command line: ``python -m os_optics_kit.independent_evaluation``.
"""

from .clearance import clear
from .comparison import compare
from .contract import MANIFEST, READING, RESULT, Reader, check_manifest, check_reading
from .results import export, result
from .store import create, run, software, status

__all__ = ["MANIFEST", "READING", "RESULT", "Reader", "check_manifest", "check_reading", "clear", "compare", "create",
           "export", "result", "run", "software", "status"]
