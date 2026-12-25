"""The catalog of every metric the DFX checker measures: the union of the family modules' ``METRICS``.

A profile's rules refer to metrics by ``metric_id``; ``catalog()`` is what profile validation checks them against.
The family modules (DFM: ``dfm``, ``incidence``, ``mounting``, ``screening``; DFA: ``dfa``, ``insertion``; DFT: ``dft``)
declare their own ``METRICS`` next to the code that measures them.
"""

from __future__ import annotations

from functools import lru_cache

from .model import FAMILIES, SCOPE_ATTRIBUTES, SUBJECT_KINDS, MetricDef


@lru_cache(maxsize=1)
def catalog() -> dict[str, MetricDef]:
    """``metric_id`` -> ``MetricDef`` of every metric, checked for unique ids and known families, subjects, units and
    scope attributes."""

    from . import dfa, dfm, dft, incidence, insertion, mounting, screening

    metrics: dict[str, MetricDef] = {}
    for module in (dfm, incidence, mounting, screening, dfa, insertion, dft):
        for metric in module.METRICS:
            if metric.metric_id in metrics:
                raise AssertionError(f"metric {metric.metric_id} is declared twice")
            if metric.family not in FAMILIES or metric.subject not in SUBJECT_KINDS:
                raise AssertionError(f"metric {metric.metric_id}: unknown family or subject")
            metric.dimension  # noqa: B018 - asserts a known unit
            unknown = [a for a in metric.context if a not in SCOPE_ATTRIBUTES]
            unknown += [a for a in metric.defining_scope if a not in metric.context]
            if unknown:
                raise AssertionError(f"metric {metric.metric_id}: unknown context attributes {unknown}")
            metrics[metric.metric_id] = metric
    return metrics


def metric(metric_id: str) -> MetricDef | None:
    return catalog().get(metric_id)
