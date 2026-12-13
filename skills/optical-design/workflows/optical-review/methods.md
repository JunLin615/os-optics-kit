# optical-review: optional methods

A menu, not a checklist. Pick a method when it answers a question you have; none must be finished or reported.
Experiments a method needs are requested from the lead and run by a commander or a workflow.

## Diagnosis

- **Per-surface contributions**: which surfaces add or cancel each aberration (`tools/fans.md`, `tools/field.md`,
  and a paraxial look at power per element) to see where a design is limited.
- **Sensitivity**: which parameters the goal metric depends on (`tools/sensitivity.md`); a flat design is not
  necessarily a finished one.

## Fair evaluation of a new structure

A new structure judged by a metric tuned for the old one loses unfairly. Before calling it worse:

- evaluate in stages (first-order layout, then aberration balance, then the full target set);
- mask targets the structure has not been given a chance to meet yet, and say which;
- state the design intent it must keep, so recovery optimisation does not erase it;
- give it a recovery optimisation of comparable effort to the incumbent's;
- judge its potential (what would it reach with more effort?) as well as its current value;
- attribute a failure: start point, optimiser, constraint or physics. Stopping investment is not proof that the
  structure cannot work.

## Exploring the space

- **Structure mutation**: split, merge, add, remove or reverse an element; change the stop position.
- **Grafting**: move a group that works in one configuration into another.
- **Parameter-space mapping**: a coarse sweep or study over two or three key parameters (`tools/sweep.md`,
  `tools/study.md`) to see basins, not only the current optimum.
- **Diverse archive** (MAP-Elites style): keeping the best design per region of a behaviour space (for example length by field)
  instead of one global best; useful when routes differ in kind.

## Reporting a method's result

Say what question it answered, on which nodes, under which conditions, and how strong the evidence is
(anecdotal, observed, paired, controlled).
