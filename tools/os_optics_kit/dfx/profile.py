"""The capability profile of the DFX checker: rules, limit rows, scopes, policies, test methods, processes and sources;
its validation, layering and limit resolution.

A profile is a JSON document (``os-optics-kit.dfx-profile`` version 1). Numbers are JSON strings of decimals (``"0.5"``)
or JSON numbers, read exactly as ``Decimal`` and kept as the decimal text they were written in. A ``BASE`` profile is
complete; an ``OVERLAY`` is layered onto a base by id (``merge``): each list entry of an overlay replaces the base's
entry of the same id whole, new ids are appended, and the overlay's ``profile_id``, ``profile_version``, ``status``,
``title``, ``statement`` and ``vendor`` replace the base's when given. The effective profile is validated after the
merge; ``PUBLIC_STATUS_MISMATCH`` is checked per layer (a ``PUBLIC_SCREENING`` layer holds no supplier- or user-stated
limit and no qualified measurement uncertainty).

Scope predicates (a limit row's ``scope``) use a closed grammar: an enum attribute (``model.SCOPE_ATTRIBUTES``) takes
``A|B|C`` (exact tokens; the shape, form, domain, element-shape and characteristic tokens must be known values,
process tokens declared ``process_id`` values), a number attribute an interval ``[a,b]``, ``[a,b)``, ``(a,b]``,
``(a,b)`` in the unit its name ends with, an open end written empty (``[25,)``, ``(,10]``). An empty or absent
predicate constrains nothing.

Limit resolution (``resolve_limit``): among the rule's rows whose every constrained attribute is present in the
measurement's context and satisfies the predicate, the most specific (most constrained attributes) applies. No row ->
``NO_LIMIT_IN_SCOPE``, or ``SCOPE_ATTRIBUTE_UNKNOWN`` naming the attributes when some row fails only because the
context lacks them; ``SCOPE_ATTRIBUTE_UNKNOWN`` too when such a row is at least as specific as the best matching one
(it might apply instead, had the context the attribute); two different rows equally specific -> ``AMBIGUOUS_LIMITS`` (validation refuses such profiles as
``AMBIGUOUS_OVERLAP``, so this is defensive).

A metric's defining scope (``MetricDef.defining_scope``: a slope error's ``slope_window_mm``, a form PV's
``form_definition``) is part of what its limit means: validation refuses a limit row that is not DISABLED and does not
state it (``DEFINITION_NOT_STATED``) or states a number attribute as a range (``DEFINITION_NOT_SINGLE``). Such a row
matches only requests of the same definition; a request that states none finds no limit (NOT_EVALUATED).

The status vocabulary never contains "approved": ``PUBLIC_SCREENING`` (published typical capabilities and stated
assumptions), ``USER_DEFINED``, ``SUPPLIER_STATED``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from . import metrics
from .model import (
    ACCESS_PURPOSES, CHARACTERISTICS, COATING_KINDS, COMPARATORS, DISABLED, DOMAINS, ELEMENT_SHAPES, FAMILIES,
    FORM_DEFINITIONS, NUMBER_EXPONENT_LIMIT, POLICIES, SCOPE_ATTRIBUTES, SURFACE_FORMS, SURFACE_SHAPES, MetricDef, to_decimal,
    unit_dimension, within_number_limit,
)

SCHEMA = "os-optics-kit.dfx-profile"
SCHEMA_VERSION = 1
BASE, OVERLAY = "BASE", "OVERLAY"
KINDS = (BASE, OVERLAY)
PUBLIC_SCREENING, USER_DEFINED, SUPPLIER_STATED = "PUBLIC_SCREENING", "USER_DEFINED", "SUPPLIER_STATED"
STATUSES = (PUBLIC_SCREENING, USER_DEFINED, SUPPLIER_STATED)
EVIDENCE_TYPES = ("DATASHEET", "VENDOR_CAPABILITY", "VENDOR_EDUCATIONAL", "PAPER", "STANDARD_SUMMARY", "CONVENTION",
                  "DERIVED_ASSUMPTION", "SUPPLIER_DOCUMENT", "USER_DECLARATION")
BASES = ("PUBLISHED_TYPICAL", "DATASHEET", "PAPER", "CONVENTION", "DERIVED_SCREENING", "SUPPLIER_STATED",
         "USER_DEFINED")
#: Limit bases a PUBLIC_SCREENING layer may not hold.
NON_PUBLIC_BASES = ("SUPPLIER_STATED", "USER_DEFINED")
PROCESS_KINDS = ("FABRICATION", "INSPECTION", "ASSEMBLY")
COVERAGES = ("FULL_AREAL", "STITCHED_AREAL", "LINE_PROFILE")
UNCERTAINTY_BASES = ("USER_QUALIFIED", "CALIBRATION_REPORT", "SUPPLIER_STATED")
ENVELOPE_FORMS = ("CONVEX", "CONCAVE", "PLANO", "MIXED")
#: The reference sphere a method's departure limits are stated from (``envelope.departure_reference``):
#: VERTEX_AND_RIM is the checker's own (through the vertex and the test-domain rim: compared exactly); MINIMAX_SPHERE
#: is the sphere, piston included, that minimizes the largest |deviation| (the checker's VERTEX_AND_RIM value is an
#: upper bound of it); UNSTATED: the source does not say (departure predicates are UNKNOWN).
DEPARTURE_REFERENCES = ("VERTEX_AND_RIM", "MINIMAX_SPHERE", "UNSTATED")
#: Envelope keys of a DFT method (SPEC §6), in table-column order.
ENVELOPE_KEYS = ("shapes", "forms", "max_test_diameter_mm", "min_test_diameter_mm", "min_r_number",
                 "max_r_number", "max_convex_radius_mm", "max_abs_radius_mm", "max_slope_deg", "max_departure_um",
                 "max_departure_slope_um_per_mm", "departure_reference", "inflection_allowed", "max_sag_mm",
                 "requires")
ENVELOPE_LISTS = {"shapes": SURFACE_SHAPES, "forms": ENVELOPE_FORMS}
ENVELOPE_BOOLS = ("inflection_allowed",)
ENVELOPE_ENUMS = {"departure_reference": DEPARTURE_REFERENCES}
ENVELOPE_NUMBERS = tuple(k for k in ENVELOPE_KEYS if k not in ENVELOPE_LISTS and k not in ENVELOPE_BOOLS
                         and k not in ENVELOPE_ENUMS and k != "requires")
#: The envelope keys a ``requires`` may name (the predicates).
ENVELOPE_PREDICATES = tuple(k for k in ENVELOPE_KEYS if k not in ENVELOPE_ENUMS and k != "requires")
#: (lower, upper) envelope keys of one quantity: an envelope whose lower bound exceeds its upper bound is refused.
ENVELOPE_RANGES = (("min_test_diameter_mm", "max_test_diameter_mm"), ("min_r_number", "max_r_number"))
#: Departure predicates: an envelope that states one states its ``departure_reference``.
DEPARTURE_KEYS = ("max_departure_um", "max_departure_slope_um_per_mm")
#: Known tokens of the enum scope attributes the checker produces (``process`` and ``material`` are open).
ENUM_TOKENS: dict[str, tuple[str, ...]] = {"surface_shape": SURFACE_SHAPES, "surface_form": SURFACE_FORMS,
                                          "domain": DOMAINS, "element_shape": ELEMENT_SHAPES,
                                          "characteristic": CHARACTERISTICS, "form_definition": FORM_DEFINITIONS,
                                          "coating_kind": COATING_KINDS, "access_purpose": ACCESS_PURPOSES}
#: The profile's lists and the id field of their entries, in document order.
LISTS: dict[str, str] = {"sources": "source_id", "processes": "process_id", "methods": "method_id",
                         "rules": "rule_id", "limits": "limit_id"}
TOP_FIELDS = ("schema", "schema_version", "kind", "profile_id", "profile_version", "status", "title", "statement",
              "vendor", *LISTS)
#: Ids: a letter or digit, then letters, digits and ``. _ : / + -`` (at most 120 characters).
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,119}")
DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
DECIMAL_PATTERN = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
INTERVAL_PATTERN = re.compile(r"([\[(])([^,\[\]()]*),([^,\[\]()]*)([\])])")
#: The bundled profiles (``--profile NAME``), files under ``data/``.
DATA_DIR = Path(__file__).resolve().with_name("data")
BUNDLED = {"public-screening": "public-screening.json"}
DEFAULT_PROFILE = "public-screening"
PUBLIC_NOTICE = ("Profile {profile_id} {profile_version}: public-data screening, not supplier approved. Limits are "
                 "published typical capabilities or stated assumptions.")

# Resolution states (``Resolution.state``).
MATCHED = "MATCHED"
NO_LIMIT_IN_SCOPE = "NO_LIMIT_IN_SCOPE"
SCOPE_ATTRIBUTE_UNKNOWN = "SCOPE_ATTRIBUTE_UNKNOWN"
AMBIGUOUS_LIMITS = "AMBIGUOUS_LIMITS"


# --------------------------------------------------------------------------------------------- problems

@dataclass(frozen=True)
class Problem:
    """One validation problem: a stable ``code``, the ``path`` of the offending value (``limits[L-3].value``: a list
    entry is named by its id, or ``#n`` (0-based) when it has no valid id) and a sentence. ``layer``: the name of the
    layer a per-layer problem was found in (``None`` for problems of the merged profile)."""

    code: str
    path: str
    message: str
    layer: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out = {"code": self.code, "path": self.path, "message": self.message}
        if self.layer is not None:
            out["layer"] = self.layer
        return out


class _Problems:
    def __init__(self, layer: str | None = None) -> None:
        self.items: list[Problem] = []
        self.layer = layer

    def add(self, code: str, path: str, message: str) -> None:
        self.items.append(Problem(code, path, message, self.layer))


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def is_decimal(value: Any) -> bool:
    """Whether ``value`` is a finite decimal number: a ``Decimal``, an ``int`` (not ``bool``) or a decimal text."""

    return parse_decimal(value) is not None


def parse_decimal(value: Any) -> Decimal | None:
    """``value`` as a finite ``Decimal`` (``None`` when it is not a finite decimal number or text)."""

    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str) and DECIMAL_PATTERN.fullmatch(value):
        try:
            number = Decimal(value)
        except InvalidOperation:
            return None
        return number if number.is_finite() else None
    return None


def _decimal_text(value: Any) -> str:
    """The decimal text a number is stored as: a text as written, a ``Decimal`` or ``int`` by ``str``."""

    return value if isinstance(value, str) else str(value)


def entry_path(list_name: str, entry: Any, index: int) -> str:
    id_field = LISTS[list_name]
    ident = entry.get(id_field) if isinstance(entry, dict) else None
    if isinstance(ident, str) and ID_PATTERN.fullmatch(ident):
        return f"{list_name}[{ident}]"
    return f"{list_name}[#{index}]"


# --------------------------------------------------------------------------------------------- scope predicates

@dataclass(frozen=True)
class Interval:
    """A number interval; ``None`` ends are open to infinity."""

    lower: Decimal | None
    lower_closed: bool
    upper: Decimal | None
    upper_closed: bool

    def contains(self, value: Decimal) -> bool:
        if self.lower is not None and (value < self.lower or (value == self.lower and not self.lower_closed)):
            return False
        if self.upper is not None and (value > self.upper or (value == self.upper and not self.upper_closed)):
            return False
        return True

    def intersects(self, other: Interval) -> bool:
        lower, lower_closed = self.lower, self.lower_closed
        if other.lower is not None and (lower is None or other.lower > lower):
            lower, lower_closed = other.lower, other.lower_closed
        elif other.lower is not None and other.lower == lower:
            lower_closed = lower_closed and other.lower_closed
        upper, upper_closed = self.upper, self.upper_closed
        if other.upper is not None and (upper is None or other.upper < upper):
            upper, upper_closed = other.upper, other.upper_closed
        elif other.upper is not None and other.upper == upper:
            upper_closed = upper_closed and other.upper_closed
        if lower is None or upper is None or lower < upper:
            return True
        return lower == upper and lower_closed and upper_closed


@dataclass(frozen=True)
class TokenSet:
    tokens: frozenset[str]

    def contains(self, value: str) -> bool:
        return value in self.tokens

    def intersects(self, other: TokenSet) -> bool:
        return bool(self.tokens & other.tokens)


Predicate = Interval | TokenSet


class ScopeError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def parse_predicate(attribute: str, text: Any) -> Predicate | None:
    """The predicate of one scope attribute (``None`` when ``text`` is empty: unconstrained). ``ScopeError``
    ``UNSUPPORTED_CONDITION`` for an unknown attribute or enum token, ``BAD_SCOPE`` for any other grammar problem.
    Process tokens are checked against the declared processes by ``validate``."""

    kind = SCOPE_ATTRIBUTES.get(attribute)
    if kind is None:
        raise ScopeError("UNSUPPORTED_CONDITION", f"{attribute!r} is not a scope attribute (known: "
                         f"{', '.join(SCOPE_ATTRIBUTES)})")
    if text is None or text == "":
        return None
    if not isinstance(text, str):
        raise ScopeError("BAD_SCOPE", f"the {attribute} predicate must be a text, got {type(text).__name__}")
    if kind == "enum":
        tokens = text.split("|")
        if any(not token or token != token.strip() for token in tokens):
            raise ScopeError("BAD_SCOPE", f"the {attribute} predicate {text!r} must be tokens separated by '|' "
                             "without spaces or empty tokens")
        known = ENUM_TOKENS.get(attribute)
        if known is not None:
            unknown = [token for token in tokens if token not in known]
            if unknown:
                raise ScopeError("UNSUPPORTED_CONDITION", f"{attribute} has no value {', '.join(unknown)} (known: "
                                 f"{', '.join(known)})")
        return TokenSet(frozenset(tokens))
    match = INTERVAL_PATTERN.fullmatch(text)
    if match is None:
        raise ScopeError("BAD_SCOPE", f"the {attribute} predicate {text!r} is not an interval such as [0,25), "
                         "[25,) or (,10]")
    opening, low_text, high_text, closing = match.groups()
    ends: list[Decimal | None] = []
    for end in (low_text, high_text):
        if end == "":
            ends.append(None)
            continue
        number = parse_decimal(end)
        if number is None:
            raise ScopeError("BAD_SCOPE", f"the {attribute} interval {text!r} has an end {end!r} that is not a "
                             "decimal number (no spaces)")
        ends.append(number)
    low, high = ends
    if low is None and high is None:
        raise ScopeError("BAD_SCOPE", f"the {attribute} interval {text!r} constrains nothing; leave it empty")
    if (low is None and opening != "(") or (high is None and closing != ")"):
        raise ScopeError("BAD_SCOPE", f"the {attribute} interval {text!r}: an open end is written with '(' or ')'")
    interval = Interval(low, opening == "[", high, closing == "]")
    if low is not None and high is not None and (low > high or (low == high and not (interval.lower_closed
                                                                                     and interval.upper_closed))):
        raise ScopeError("BAD_SCOPE", f"the {attribute} interval {text!r} is empty")
    return interval


def parse_scope(scope: Mapping[str, Any] | None) -> dict[str, Predicate]:
    """The constrained attributes of a (valid) scope and their predicates."""

    out: dict[str, Predicate] = {}
    for attribute, text in (scope or {}).items():
        predicate = parse_predicate(attribute, text)
        if predicate is not None:
            out[attribute] = predicate
    return out


def scope_text(scope: Mapping[str, Any] | None) -> str:
    """``attribute=predicate`` pairs of the constrained attributes, ``;``-separated in ``SCOPE_ATTRIBUTES`` order
    (``""`` when unconstrained)."""

    scope = scope or {}
    return ";".join(f"{name}={scope[name]}" for name in SCOPE_ATTRIBUTES if scope.get(name) not in (None, ""))


def predicates_intersect(a: Mapping[str, Predicate], b: Mapping[str, Predicate]) -> bool:
    """Whether some subject can satisfy both scopes: every attribute both constrain intersects."""

    for attribute in set(a) & set(b):
        first, second = a[attribute], b[attribute]
        if isinstance(first, Interval) and isinstance(second, Interval):
            if not first.intersects(second):
                return False
        elif isinstance(first, TokenSet) and isinstance(second, TokenSet):
            if not first.intersects(second):
                return False
    return True


# --------------------------------------------------------------------------------------------- per-layer checks

def _text(problems: _Problems, entry: Mapping[str, Any], key: str, path: str, *, required: bool) -> None:
    value = entry.get(key)
    if value is None or value == "":
        if required:
            problems.add("MISSING_FIELD", _join(path, key), f"{key} is required")
        return
    if not isinstance(value, str):
        problems.add("BAD_FIELD", _join(path, key), f"{key} must be a text")


def _id(problems: _Problems, entry: Mapping[str, Any], key: str, path: str) -> None:
    value = entry.get(key)
    if value is None or value == "":
        problems.add("MISSING_FIELD", _join(path, key), f"{key} is required")
    elif not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        problems.add("BAD_ID", _join(path, key), f"{key} {value!r} must start with a letter or digit and hold only "
                     "letters, digits and . _ : / + - (at most 120 characters)")


def _enum(problems: _Problems, entry: Mapping[str, Any], key: str, path: str, allowed: Sequence[str], code: str,
          *, required: bool = True) -> None:
    value = entry.get(key)
    if value is None or value == "":
        if required:
            problems.add("MISSING_FIELD", _join(path, key), f"{key} is required (one of {', '.join(allowed)})")
        return
    if value not in allowed:
        problems.add(code, _join(path, key), f"{key} {value!r} is not one of {', '.join(allowed)}")


def _id_list(problems: _Problems, entry: Mapping[str, Any], key: str, path: str, *,
             allowed: Sequence[str] | None = None, code: str = "BAD_FIELD", required: bool = False) -> None:
    value = entry.get(key)
    if value is None:
        if required:
            problems.add("MISSING_FIELD", _join(path, key), f"{key} is required")
        return
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        problems.add("BAD_FIELD", _join(path, key), f"{key} must be a list of texts")
        return
    if required and not value:
        problems.add("MISSING_FIELD", _join(path, key), f"{key} must list at least one value")
    if len(set(value)) != len(value):
        problems.add("BAD_FIELD", _join(path, key), f"{key} lists a value twice")
    for item in value:
        if allowed is not None and item not in allowed:
            problems.add(code, _join(path, key), f"{key}: {item!r} is not one of {', '.join(allowed)}")
        elif allowed is None and not ID_PATTERN.fullmatch(item):
            problems.add("BAD_ID", _join(path, key), f"{key}: {item!r} is not an id")


def _bool(problems: _Problems, entry: Mapping[str, Any], key: str, path: str) -> None:
    value = entry.get(key)
    if value is not None and not isinstance(value, bool):
        problems.add("BAD_FIELD", _join(path, key), f"{key} must be true or false")


def _number(problems: _Problems, entry: Mapping[str, Any], key: str, path: str, *, required: bool,
            positive: bool = False, non_negative: bool = False, code: str = "BAD_NUMBER") -> Decimal | None:
    value = entry.get(key)
    if value is None or value == "":
        if required:
            problems.add("MISSING_FIELD", _join(path, key), f"{key} is required")
        return None
    number = parse_decimal(value)
    if number is None:
        problems.add("BAD_NUMBER", _join(path, key), f"{key} {value!r} is not a finite decimal number")
        return None
    if positive and number <= 0:
        problems.add(code, _join(path, key), f"{key} must be positive, got {value}")
    elif non_negative and number < 0:
        problems.add(code, _join(path, key), f"{key} must not be negative, got {value}")
    return number


def _unknown_keys(problems: _Problems, entry: Mapping[str, Any], allowed: Sequence[str], path: str) -> None:
    for key in entry:
        if key not in allowed:
            problems.add("UNKNOWN_FIELD", _join(path, key), f"{key!r} is not a field here "
                         f"(fields: {', '.join(allowed)})")


SOURCE_FIELDS = ("source_id", "title", "publisher", "url", "accessed", "evidence_type", "locator", "excerpt", "note")
PROCESS_FIELDS = ("process_id", "kind", "title", "default_for_shapes", "materials", "applicability", "source_refs",
                  "note")
METHOD_FIELDS = ("method_id", "title", "characteristics", "coverage", "dedicated_tooling", "envelope",
                 "configurations", "published_specs", "expanded_uncertainty", "source_refs", "note")
CONFIGURATION_FIELDS = ("configuration_id", "title", "envelope", "source_refs", "note")
SPEC_FIELDS = ("quantity", "value", "unit", "source_refs", "note")
UNCERTAINTY_FIELDS = ("value", "unit", "k", "basis", "conditions", "applies_to", "subjects", "source_refs")
#: The metric whose context an expanded uncertainty's ``applies_to`` is evaluated against.
UNCERTAINTY_METRIC = "form_test_uncertainty_ratio"


#: The domains a form test can cover (the clear aperture or a stated diameter): never the polishing overrun.
_FORM_TEST_DOMAINS = ("CLEAR", "MACHINED")


def uncertainty_scope() -> tuple[str, ...]:
    """The scope attributes an expanded uncertainty's ``applies_to`` may constrain: those a form-test measurement
    states (``dft.CONTEXT``)."""

    metric = metrics.catalog().get(UNCERTAINTY_METRIC)
    return tuple(metric.context) if metric is not None else ()


def excludes_nothing(uncertainty: Mapping[str, Any]) -> bool:
    """Whether a (valid) expanded uncertainty states an ``applies_to`` that no form-test surface can fail and names no
    ``subjects``: every enum predicate lists all the known tokens and every interval starts at or below 0 with no
    upper end (each number attribute is a size)."""

    predicates = parse_scope(uncertainty.get("applies_to"))
    if not predicates or uncertainty.get("subjects"):
        return False
    for attribute, predicate in predicates.items():
        if isinstance(predicate, Interval):
            if predicate.upper is not None or (predicate.lower is not None and predicate.lower > 0):
                return False
        else:
            known = _FORM_TEST_DOMAINS if attribute == "domain" else ENUM_TOKENS.get(attribute)
            if known is None or not predicate.tokens >= set(known):
                return False
    return True


RULE_FIELDS = ("rule_id", "family", "metric", "comparator", "enabled", "title", "note")
LIMIT_FIELDS = ("limit_id", "rule_id", "scope", "value", "unit", "policy", "basis", "source_refs", "assumption",
                "note")


def _check_source(p: _Problems, entry: dict, path: str) -> None:
    _unknown_keys(p, entry, SOURCE_FIELDS, path)
    _id(p, entry, "source_id", path)
    _text(p, entry, "title", path, required=True)
    for key in ("publisher", "url", "locator", "excerpt", "note"):
        _text(p, entry, key, path, required=False)
    accessed = entry.get("accessed")
    if accessed not in (None, "") and not (isinstance(accessed, str) and DATE_PATTERN.fullmatch(accessed)):
        p.add("BAD_FIELD", f"{path}.accessed", f"accessed {accessed!r} must be a date YYYY-MM-DD")
    _enum(p, entry, "evidence_type", path, EVIDENCE_TYPES, "BAD_EVIDENCE_TYPE")


def _check_process(p: _Problems, entry: dict, path: str) -> None:
    _unknown_keys(p, entry, PROCESS_FIELDS, path)
    _id(p, entry, "process_id", path)
    _enum(p, entry, "kind", path, PROCESS_KINDS, "BAD_ENUM")
    _text(p, entry, "title", path, required=True)
    _id_list(p, entry, "default_for_shapes", path, allowed=SURFACE_SHAPES, code="BAD_ENUM")
    for key in ("materials", "applicability", "note"):
        _text(p, entry, key, path, required=False)
    _id_list(p, entry, "source_refs", path)


def _check_envelope(p: _Problems, envelope: Any, path: str) -> None:
    if envelope is None:
        return
    if not isinstance(envelope, dict):
        p.add("BAD_ENVELOPE", path, "envelope must be an object")
        return
    for key, value in envelope.items():
        where = _join(path, key)
        if key not in ENVELOPE_KEYS:
            p.add("BAD_ENVELOPE", where, f"{key!r} is not an envelope key (keys: {', '.join(ENVELOPE_KEYS)})")
        elif value is None:
            continue
        elif key in ENVELOPE_LISTS or key == "requires":
            allowed = ENVELOPE_LISTS.get(key) or ENVELOPE_PREDICATES
            if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
                p.add("BAD_ENVELOPE", where, f"{key} must be a non-empty list of {', '.join(allowed)}")
            elif any(v not in allowed for v in value) or len(set(value)) != len(value):
                p.add("BAD_ENVELOPE", where, f"{key} {value!r}: each value one of {', '.join(allowed)}, once")
        elif key in ENVELOPE_BOOLS:
            if not isinstance(value, bool):
                p.add("BAD_ENVELOPE", where, f"{key} must be true or false")
        elif key in ENVELOPE_ENUMS:
            if value not in ENVELOPE_ENUMS[key]:
                p.add("BAD_ENVELOPE", where, f"{key} {value!r} is not one of {', '.join(ENVELOPE_ENUMS[key])}")
        else:
            number = parse_decimal(value)
            if number is None:
                p.add("BAD_NUMBER", where, f"{key} {value!r} is not a finite decimal number")
            elif number < 0:
                p.add("BAD_ENVELOPE", where, f"{key} must not be negative, got {value}")
            elif not within_number_limit(number):
                p.add("BAD_NUMBER", where, f"{key} {value!r} is out of range: an envelope number is 0 or its "
                      f"magnitude is between 1e-{NUMBER_EXPONENT_LIMIT} and 1e{NUMBER_EXPONENT_LIMIT}")
    requires = envelope.get("requires")
    if isinstance(requires, list):
        for key in requires:
            if key in ENVELOPE_KEYS and envelope.get(key) is not None:
                p.add("BAD_ENVELOPE", f"{path}.requires", f"requires names {key}, which the envelope states: a "
                      "required key is one whose absence makes the method undetermined")


def combined_envelope(method_envelope: Mapping[str, Any] | None,
                      configuration_envelope: Mapping[str, Any] | None) -> dict[str, Any]:
    """The envelope of one configuration of a method: the method's envelope with the configuration's keys replacing
    it; ``requires`` is the union of both."""

    out = {k: v for k, v in (method_envelope or {}).items() if v is not None}
    requires = list(out.get("requires") or [])
    for key, value in (configuration_envelope or {}).items():
        if value is None:
            continue
        if key == "requires" and isinstance(value, list):
            requires += [k for k in value if k not in requires]
        else:
            out[key] = value
    if requires:
        out["requires"] = requires
    return out


def _check_departure_reference(p: _Problems, envelope: Any, path: str, what: str) -> None:
    if not isinstance(envelope, dict):
        return
    stated = [k for k in DEPARTURE_KEYS if envelope.get(k) is not None]
    if stated and envelope.get("departure_reference") in (None, ""):
        p.add("MISSING_DEPARTURE_REFERENCE", f"{path}.departure_reference", f"{what} states {', '.join(stated)} but "
              f"not the reference sphere it is measured from (departure_reference: "
              f"{', '.join(DEPARTURE_REFERENCES)}; UNSTATED when the source does not say)")


def _check_ranges(p: _Problems, envelope: Any, path: str, what: str) -> None:
    if not isinstance(envelope, dict):
        return
    for low_key, high_key in ENVELOPE_RANGES:
        low, high = parse_decimal(envelope.get(low_key)), parse_decimal(envelope.get(high_key))
        if low is not None and high is not None and low > high:
            p.add("BAD_ENVELOPE", f"{path}.{high_key}", f"{what} states {low_key} {envelope.get(low_key)} above "
                  f"{high_key} {envelope.get(high_key)}: no surface can meet both")


def configuration_path(path: str, configuration: Any, index: int) -> str:
    ident = configuration.get("configuration_id") if isinstance(configuration, dict) else None
    if isinstance(ident, str) and ID_PATTERN.fullmatch(ident):
        return f"{path}.configurations[{ident}]"
    return f"{path}.configurations[#{index}]"


def _check_configurations(p: _Problems, entry: Mapping[str, Any], path: str) -> None:
    configurations = entry.get("configurations")
    if configurations is None:
        return
    if not isinstance(configurations, list):
        p.add("BAD_FIELD", f"{path}.configurations", "configurations must be a list")
        return
    seen: set[str] = set()
    method_envelope = entry.get("envelope") if isinstance(entry.get("envelope"), dict) else {}
    for index, configuration in enumerate(configurations):
        where = configuration_path(path, configuration, index)
        if not isinstance(configuration, dict):
            p.add("BAD_FIELD", where, "a configuration must be an object")
            continue
        _unknown_keys(p, configuration, CONFIGURATION_FIELDS, where)
        _id(p, configuration, "configuration_id", where)
        ident = configuration.get("configuration_id")
        if isinstance(ident, str):
            if ident in seen:
                p.add("DUPLICATE_ID", f"{path}.configurations[#{index}].configuration_id", f"configuration_id "
                      f"{ident!r} is used twice in this method")
            seen.add(ident)
        _text(p, configuration, "title", where, required=True)
        envelope = configuration.get("envelope")
        _check_envelope(p, envelope, f"{where}.envelope")
        if isinstance(envelope, dict):
            combined = combined_envelope(method_envelope, envelope)
            _check_departure_reference(p, combined, f"{where}.envelope", "the configuration's envelope (with the "
                                       "method's)")
            _check_ranges(p, combined, f"{where}.envelope", "the configuration's envelope (with the method's)")
        _id_list(p, configuration, "source_refs", where)
        _text(p, configuration, "note", where, required=False)


def _check_applies_to(p: _Problems, value: Any, path: str) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        p.add("BAD_SCOPE", path, "applies_to must be an object of scope predicates")
        return
    for attribute, text in value.items():
        where = f"{path}.{attribute}"
        try:
            parse_predicate(attribute, text)
        except ScopeError as exc:
            p.add(exc.code, where, str(exc))
            continue
        scope = uncertainty_scope()
        if attribute not in scope:
            p.add("UNSUPPORTED_CONDITION", where, f"a form-test measurement never states {attribute} (it states: "
                  f"{', '.join(scope)}), so the uncertainty could never apply")


def _check_uncertainty(p: _Problems, value: Any, path: str) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        p.add("BAD_UNCERTAINTY", path, "expanded_uncertainty must be an object or null")
        return
    _unknown_keys(p, value, UNCERTAINTY_FIELDS, path)
    for key in ("value", "unit", "k", "basis"):
        if value.get(key) in (None, ""):
            p.add("BAD_UNCERTAINTY", _join(path, key), f"an expanded uncertainty states its {key}")
    for key in ("value", "k"):
        number = _number(p, value, key, path, required=False, positive=True, code="BAD_UNCERTAINTY")
        if number is not None and not within_number_limit(number):
            p.add("BAD_NUMBER", _join(path, key), f"{key} {value.get(key)!r} is out of range: its magnitude is "
                  f"between 1e-{NUMBER_EXPONENT_LIMIT} and 1e{NUMBER_EXPONENT_LIMIT}")
    unit = value.get("unit")
    if unit not in (None, "") and unit_dimension(str(unit)) != "length":
        p.add("WRONG_UNIT", f"{path}.unit", f"an expanded uncertainty is a length (nm, um, mm), got {unit!r}")
    basis = value.get("basis")
    if basis not in (None, "") and basis not in UNCERTAINTY_BASES:
        p.add("BAD_UNCERTAINTY", f"{path}.basis", f"basis {basis!r} is not one of {', '.join(UNCERTAINTY_BASES)} (a "
              "brochure's repeatability, resolution or accuracy is a published spec, not an expanded uncertainty)")
    _text(p, value, "conditions", path, required=False)
    _check_applies_to(p, value.get("applies_to"), f"{path}.applies_to")
    _id_list(p, value, "subjects", path)
    # A U that states neither applies_to nor subjects is accepted but never used for a number: the DFT ratio row is
    # NOT_EVALUATED UNCERTAINTY_UNBOUND (dft.applicability), whatever its free-text conditions say.
    _id_list(p, value, "source_refs", path)


def _check_method(p: _Problems, entry: dict, path: str) -> None:
    _unknown_keys(p, entry, METHOD_FIELDS, path)
    _id(p, entry, "method_id", path)
    _text(p, entry, "title", path, required=True)
    _id_list(p, entry, "characteristics", path, allowed=CHARACTERISTICS, code="BAD_ENUM", required=True)
    _enum(p, entry, "coverage", path, COVERAGES, "BAD_ENUM")
    _bool(p, entry, "dedicated_tooling", path)
    _check_envelope(p, entry.get("envelope"), f"{path}.envelope")
    _check_departure_reference(p, entry.get("envelope"), f"{path}.envelope", "the method's envelope")
    _check_ranges(p, entry.get("envelope"), f"{path}.envelope", "the method's envelope")
    _check_configurations(p, entry, path)
    specs = entry.get("published_specs")
    if specs is not None:
        if not isinstance(specs, list):
            p.add("BAD_FIELD", f"{path}.published_specs", "published_specs must be a list")
        else:
            for index, spec in enumerate(specs):
                where = f"{path}.published_specs[{index}]"
                if not isinstance(spec, dict):
                    p.add("BAD_FIELD", where, "a published spec must be an object")
                    continue
                _unknown_keys(p, spec, SPEC_FIELDS, where)
                _text(p, spec, "quantity", where, required=True)
                _number(p, spec, "value", where, required=True)
                _text(p, spec, "unit", where, required=True)
                _id_list(p, spec, "source_refs", where)
                _text(p, spec, "note", where, required=False)
    _check_uncertainty(p, entry.get("expanded_uncertainty"), f"{path}.expanded_uncertainty")
    _id_list(p, entry, "source_refs", path)
    _text(p, entry, "note", path, required=False)


def _check_rule(p: _Problems, entry: dict, path: str) -> None:
    _unknown_keys(p, entry, RULE_FIELDS, path)
    _id(p, entry, "rule_id", path)
    _enum(p, entry, "family", path, FAMILIES, "BAD_FAMILY")
    _text(p, entry, "metric", path, required=True)
    _enum(p, entry, "comparator", path, COMPARATORS, "BAD_COMPARATOR")
    _bool(p, entry, "enabled", path)
    _text(p, entry, "title", path, required=True)
    _text(p, entry, "note", path, required=False)


def _check_limit(p: _Problems, entry: dict, path: str) -> None:
    _unknown_keys(p, entry, LIMIT_FIELDS, path)
    _id(p, entry, "limit_id", path)
    _text(p, entry, "rule_id", path, required=True)
    scope = entry.get("scope")
    if scope is not None and not isinstance(scope, dict):
        p.add("BAD_SCOPE", f"{path}.scope", "scope must be an object of attribute predicates")
    elif scope:
        for attribute, text in scope.items():
            try:
                parse_predicate(attribute, text)
            except ScopeError as exc:
                p.add(exc.code, f"{path}.scope.{attribute}", str(exc))
    _enum(p, entry, "policy", path, POLICIES, "BAD_POLICY")
    _enum(p, entry, "basis", path, BASES, "BAD_BASIS")
    disabled = entry.get("policy") == DISABLED
    for key in ("value", "unit"):
        if entry.get(key) in (None, "") and not disabled:
            p.add("INCOMPLETE_THRESHOLD", _join(path, key), f"a limit row that is not DISABLED states its {key}")
    if not entry.get("source_refs") and not disabled and isinstance(entry.get("source_refs", []), list):
        p.add("INCOMPLETE_THRESHOLD", f"{path}.source_refs", "a limit row that is not DISABLED cites its sources")
    value = _number(p, entry, "value", path, required=False)
    if value is not None and not within_number_limit(value):
        p.add("BAD_NUMBER", _join(path, "value"), f"value {entry.get('value')!r} is out of range: a limit value is 0 "
              f"or its magnitude is between 1e-{NUMBER_EXPONENT_LIMIT} and 1e{NUMBER_EXPONENT_LIMIT}")
    unit = entry.get("unit")
    if unit not in (None, "") and (not isinstance(unit, str) or unit_dimension(unit) is None):
        p.add("WRONG_UNIT", f"{path}.unit", f"unit {unit!r} is not a unit of the checker")
    _id_list(p, entry, "source_refs", path)
    _text(p, entry, "assumption", path, required=False)
    if entry.get("basis") == "DERIVED_SCREENING" and entry.get("assumption") in (None, ""):
        p.add("MISSING_ASSUMPTION", f"{path}.assumption", "a DERIVED_SCREENING limit states the assumption it rests on")
    _text(p, entry, "note", path, required=False)


_CHECKERS = {"sources": _check_source, "processes": _check_process, "methods": _check_method,
             "rules": _check_rule, "limits": _check_limit}


def check_layer(document: Any, *, layer: str | None = None, inherited_status: str | None = None,
                public_check: bool = True) -> list[Problem]:
    """The problems of one profile document on its own (structure, fields, enumerations, numbers, scope grammar,
    duplicate ids, ``PUBLIC_STATUS_MISMATCH``). References between entries are checked on the merged profile
    (``check_references``). ``inherited_status``: the effective status an OVERLAY without ``status`` keeps.
    ``public_check`` False skips ``PUBLIC_STATUS_MISMATCH``: an effective (merged) profile takes the last layer's
    status, and each layer was checked on its own before the merge."""

    p = _Problems(layer)
    if not isinstance(document, dict):
        p.add("BAD_FIELD", "", "a profile is a JSON object")
        return p.items
    if document.get("schema") != SCHEMA:
        p.add("BAD_SCHEMA", "schema", f"schema must be {SCHEMA!r}")
        return p.items
    version = document.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:  # 1.0 or true is not the integer 1
        p.add("BAD_SCHEMA_VERSION", "schema_version", f"schema_version must be {SCHEMA_VERSION}")
        return p.items
    _unknown_keys(p, document, TOP_FIELDS, "")
    kind = document.get("kind")
    if kind not in KINDS:
        p.add("BAD_KIND", "kind", f"kind must be one of {', '.join(KINDS)}")
    base = kind == BASE
    _id(p, document, "profile_id", "")
    _text(p, document, "profile_version", "", required=True)
    _enum(p, document, "status", "", STATUSES, "BAD_STATUS", required=base)
    _text(p, document, "title", "", required=base)
    _text(p, document, "statement", "", required=base)
    vendor = document.get("vendor")
    if vendor is not None:
        if not isinstance(vendor, dict):
            p.add("BAD_FIELD", "vendor", "vendor must be an object {name, site}")
        else:
            _unknown_keys(p, vendor, ("name", "site"), "vendor")
            _text(p, vendor, "name", "vendor", required=False)
            _text(p, vendor, "site", "vendor", required=False)
    for list_name, id_field in LISTS.items():
        entries = document.get(list_name)
        if entries is None:
            if base:
                p.add("MISSING_FIELD", list_name, f"a BASE profile holds the list {list_name} (it may be empty)")
            continue
        if not isinstance(entries, list):
            p.add("BAD_FIELD", list_name, f"{list_name} must be a list")
            continue
        seen: set[str] = set()
        for index, entry in enumerate(entries):
            path = entry_path(list_name, entry, index)
            if not isinstance(entry, dict):
                p.add("BAD_FIELD", path, f"an entry of {list_name} must be an object")
                continue
            ident = entry.get(id_field)
            if isinstance(ident, str):
                if ident in seen:
                    p.add("DUPLICATE_ID", f"{list_name}[#{index}].{id_field}", f"{id_field} {ident!r} is used twice")
                seen.add(ident)
            _CHECKERS[list_name](p, entry, path)
    status = document.get("status") or inherited_status
    if status == PUBLIC_SCREENING and public_check:
        for index, entry in enumerate(_entries(document, "limits")):
            if entry.get("basis") in NON_PUBLIC_BASES:
                p.add("PUBLIC_STATUS_MISMATCH", f"{entry_path('limits', entry, index)}.basis", "a PUBLIC_SCREENING "
                      f"profile holds no {entry.get('basis')} limit; give the layer status USER_DEFINED or "
                      "SUPPLIER_STATED")
        for index, entry in enumerate(_entries(document, "methods")):
            if entry.get("expanded_uncertainty") is not None:
                p.add("PUBLIC_STATUS_MISMATCH", f"{entry_path('methods', entry, index)}.expanded_uncertainty",
                      "a PUBLIC_SCREENING profile states no qualified expanded uncertainty (published repeatability "
                      "or accuracy figures go to published_specs)")
    return p.items


def _entries(document: Mapping[str, Any], list_name: str) -> list[dict]:
    entries = document.get(list_name)
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


# --------------------------------------------------------------------------------------------- references

def _limit_identity(limit: Mapping[str, Any]) -> str:
    """A limit row's content without its id: two rows equal here decide every subject alike."""

    return wc.canonical_json({k: v for k, v in limit.items() if k not in ("limit_id", "note")})


def _check_defining_scope(p: _Problems, metric: MetricDef, predicates: Mapping[str, Predicate], path: str) -> None:
    """A limit row that is not DISABLED states the attributes that define its metric's quantity
    (``MetricDef.defining_scope``): ``DEFINITION_NOT_STATED`` when one is absent, ``DEFINITION_NOT_SINGLE`` when a
    number attribute is a range rather than one value ``[w,w]``. Without them a row would be compared with requests
    of any definition (a slope error over any window, a form PV with or without power)."""

    for attribute in metric.defining_scope:
        predicate = predicates.get(attribute)
        if predicate is None:
            p.add("DEFINITION_NOT_STATED", f"{path}.scope.{attribute}", f"a limit of metric {metric.metric_id} "
                  f"holds for one definition of the quantity: state {attribute} in the row's scope (the value the "
                  "row's source states), or set the policy DISABLED")
        elif isinstance(predicate, Interval) and (predicate.lower is None or predicate.lower != predicate.upper):
            p.add("DEFINITION_NOT_SINGLE", f"{path}.scope.{attribute}", f"{attribute} is part of the definition "
                  f"of metric {metric.metric_id}, and a limit stated for one value does not hold for another: state "
                  "the one value the row's source states, as [w,w]")


def check_references(document: Mapping[str, Any]) -> list[Problem]:
    """The problems of a merged (effective) profile across its entries: ``UNKNOWN_SOURCE``, ``UNKNOWN_RULE``,
    ``UNKNOWN_METRIC``, ``BAD_FAMILY``, ``WRONG_UNIT``, ``UNSUPPORTED_CONDITION``, ``UNKNOWN_PROCESS``,
    ``DEFINITION_NOT_STATED``, ``DEFINITION_NOT_SINGLE``, ``AMBIGUOUS_OVERLAP`` and ``AMBIGUOUS_DEFAULT_PROCESS``."""

    p = _Problems()
    catalog = metrics.catalog()
    sources = {e.get("source_id") for e in _entries(document, "sources")}
    processes = {e.get("process_id") for e in _entries(document, "processes")}

    def refs(entry: Mapping[str, Any], path: str) -> None:
        for ref in entry.get("source_refs") or []:
            if isinstance(ref, str) and ref not in sources:
                p.add("UNKNOWN_SOURCE", f"{path}.source_refs", f"source {ref!r} is not declared in sources")

    defaults: dict[str, str] = {}
    for index, process in enumerate(_entries(document, "processes")):
        path = entry_path("processes", process, index)
        refs(process, path)
        for shape in process.get("default_for_shapes") or []:
            if shape in defaults and defaults[shape] != process.get("process_id"):
                p.add("AMBIGUOUS_DEFAULT_PROCESS", f"{path}.default_for_shapes", f"processes {defaults[shape]} and "
                      f"{process.get('process_id')} are both the default for {shape}")
            defaults.setdefault(shape, str(process.get("process_id")))
    for index, method in enumerate(_entries(document, "methods")):
        path = entry_path("methods", method, index)
        refs(method, path)
        for spec_index, spec in enumerate(method.get("published_specs") or []):
            if isinstance(spec, dict):
                refs(spec, f"{path}.published_specs[{spec_index}]")
        if isinstance(method.get("expanded_uncertainty"), dict):
            refs(method["expanded_uncertainty"], f"{path}.expanded_uncertainty")
        for config_index, configuration in enumerate(method.get("configurations") or []):
            if isinstance(configuration, dict):
                refs(configuration, configuration_path(path, configuration, config_index))
    rules: dict[str, dict] = {}
    for index, rule in enumerate(_entries(document, "rules")):
        path = entry_path("rules", rule, index)
        rules[str(rule.get("rule_id"))] = rule
        metric = catalog.get(str(rule.get("metric")))
        if metric is None:
            p.add("UNKNOWN_METRIC", f"{path}.metric", f"metric {rule.get('metric')!r} is not a metric of the checker "
                  "(os-optics-kit dfx metrics lists them)")
        elif rule.get("family") in FAMILIES and rule.get("family") != metric.family:
            p.add("BAD_FAMILY", f"{path}.family", f"rule family {rule.get('family')} differs from the metric's family "
                  f"{metric.family}")
    by_rule: dict[str, list[tuple[str, dict, dict[str, Predicate]]]] = {}
    for index, limit in enumerate(_entries(document, "limits")):
        path = entry_path("limits", limit, index)
        refs(limit, path)
        limit_rule = rules.get(str(limit.get("rule_id")))
        if limit_rule is None:
            p.add("UNKNOWN_RULE", f"{path}.rule_id", f"rule {limit.get('rule_id')!r} is not declared in rules")
            continue
        metric = catalog.get(str(limit_rule.get("metric")))
        unit = limit.get("unit")
        if metric is not None and isinstance(unit, str) and unit and unit_dimension(unit) is not None \
                and unit_dimension(unit) != metric.dimension:
            p.add("WRONG_UNIT", f"{path}.unit", f"unit {unit!r} is not a {metric.dimension} unit (metric "
                  f"{metric.metric_id} is in {metric.unit})")
        scope = limit.get("scope") if isinstance(limit.get("scope"), dict) else {}
        try:
            predicates = parse_scope(scope)
        except ScopeError:
            continue  # reported per layer
        bad_scope = False
        for attribute, predicate in predicates.items():
            if metric is not None and attribute != "process" and attribute not in metric.context:
                bad_scope = True
                p.add("UNSUPPORTED_CONDITION", f"{path}.scope.{attribute}", f"metric {metric.metric_id} measurements "
                      f"never state {attribute} (they state: {', '.join(metric.context) or 'nothing'}), so this row "
                      "could never apply")
            if attribute == "process" and isinstance(predicate, TokenSet):
                unknown = sorted(predicate.tokens - processes)
                if unknown:
                    bad_scope = True
                    p.add("UNKNOWN_PROCESS", f"{path}.scope.process", f"process {', '.join(unknown)} is not declared "
                          "in processes")
        if metric is not None and limit.get("policy") != DISABLED:
            _check_defining_scope(p, metric, predicates, path)
        if not bad_scope:
            by_rule.setdefault(str(limit.get("rule_id")), []).append((path, limit, predicates))
    for rows in by_rule.values():
        for i, (path_a, limit_a, scope_a) in enumerate(rows):
            for path_b, limit_b, scope_b in rows[i + 1:]:
                if len(scope_a) != len(scope_b) or _limit_identity(limit_a) == _limit_identity(limit_b):
                    continue
                if predicates_intersect(scope_a, scope_b):
                    p.add("AMBIGUOUS_OVERLAP", f"{path_b}.scope", f"limit rows {limit_a.get('limit_id')} and "
                          f"{limit_b.get('limit_id')} of rule {limit_a.get('rule_id')} are equally specific and can "
                          "both apply to one subject; make one more specific or their scopes disjoint")
    return p.items


# --------------------------------------------------------------------------------------------- normalize / merge

def _clean_text(entry: dict, key: str) -> None:
    if entry.get(key) in (None, ""):
        entry.pop(key, None)


def _normalize_envelope(envelope: Mapping[str, Any] | None) -> dict:
    out = {}
    for key, value in (envelope or {}).items():
        if value is None:
            continue
        out[key] = _decimal_text(value) if key in ENVELOPE_NUMBERS else (list(value) if isinstance(value, list)
                                                                         else value)
    return out


def _normalize_entry(list_name: str, entry: Mapping[str, Any]) -> dict:
    out = {k: v for k, v in entry.items() if v is not None}
    if list_name == "sources":
        for key in ("publisher", "url", "accessed", "locator", "excerpt", "note"):
            _clean_text(out, key)
    elif list_name == "processes":
        out["default_for_shapes"] = list(out.get("default_for_shapes") or [])
        out["source_refs"] = list(out.get("source_refs") or [])
        for key in ("materials", "applicability", "note"):
            _clean_text(out, key)
    elif list_name == "methods":
        out["dedicated_tooling"] = bool(out.get("dedicated_tooling", False))
        out["envelope"] = _normalize_envelope(out.get("envelope"))
        configurations = []
        for configuration in out.get("configurations") or []:
            item = {k: v for k, v in configuration.items() if v is not None}
            item["envelope"] = _normalize_envelope(item.get("envelope"))
            item["source_refs"] = list(item.get("source_refs") or [])
            _clean_text(item, "note")
            configurations.append(item)
        if configurations:
            out["configurations"] = configurations
        else:
            out.pop("configurations", None)
        specs = []
        for spec in out.get("published_specs") or []:
            item = {k: v for k, v in spec.items() if v is not None}
            item["value"] = _decimal_text(item["value"])
            item["source_refs"] = list(item.get("source_refs") or [])
            _clean_text(item, "note")
            specs.append(item)
        out["published_specs"] = specs
        uncertainty = out.get("expanded_uncertainty")
        if uncertainty is not None:
            item = {k: v for k, v in uncertainty.items() if v is not None}
            item["value"], item["k"] = _decimal_text(item["value"]), _decimal_text(item["k"])
            item["source_refs"] = list(item.get("source_refs") or [])
            _clean_text(item, "conditions")
            applies_to = {k: v for k, v in (item.get("applies_to") or {}).items() if v not in (None, "")}
            if applies_to:
                item["applies_to"] = {k: applies_to[k] for k in SCOPE_ATTRIBUTES if k in applies_to}
            else:
                item.pop("applies_to", None)
            if item.get("subjects"):
                item["subjects"] = list(item["subjects"])
            else:
                item.pop("subjects", None)
            out["expanded_uncertainty"] = item
        out["source_refs"] = list(out.get("source_refs") or [])
        _clean_text(out, "note")
    elif list_name == "rules":
        out["enabled"] = bool(out.get("enabled", True))
        _clean_text(out, "note")
    elif list_name == "limits":
        out["scope"] = {k: v for k, v in (out.get("scope") or {}).items() if v not in (None, "")}
        for key in ("value", "unit", "assumption", "note"):
            _clean_text(out, key)
        if "value" in out:
            out["value"] = _decimal_text(out["value"])
        out["source_refs"] = list(out.get("source_refs") or [])
    return out


def _sort_key(list_name: str, entry: Mapping[str, Any]) -> tuple[str, ...]:
    if list_name == "limits":
        return (str(entry.get("rule_id")), str(entry.get("limit_id")))
    return (str(entry.get(LISTS[list_name])),)


def normalize(document: Mapping[str, Any]) -> dict:
    """The canonical form of a structurally valid profile layer: numbers as decimal texts, absent optional texts
    dropped, list fields and ``envelope`` / ``scope`` always present, ``enabled`` / ``dedicated_tooling`` explicit,
    every list sorted by id (limits by rule, then id). A BASE always has ``vendor`` and every list; an OVERLAY keeps
    only what it gives (an empty list is dropped: it changes nothing). Idempotent."""

    base = document.get("kind") == BASE
    out: dict[str, Any] = {}
    for key in ("schema", "schema_version", "kind", "profile_id", "profile_version", "status", "title", "statement"):
        if document.get(key) not in (None, ""):
            out[key] = document[key]
    vendor = document.get("vendor")
    if base or vendor is not None:
        vendor = vendor or {}
        out["vendor"] = {"name": vendor.get("name") or None, "site": vendor.get("site") or None}
    for list_name in LISTS:
        entries = document.get(list_name)
        if entries is None or (not base and not entries):
            if base:
                out[list_name] = []
            continue
        normalized = [_normalize_entry(list_name, entry) for entry in entries]
        out[list_name] = sorted(normalized, key=lambda e, n=list_name: _sort_key(n, e))  # type: ignore[misc]
    return out


def merge(layers: Sequence[Mapping[str, Any]]) -> tuple[dict, dict[tuple[str, str], int]]:
    """The effective document of normalized ``layers`` (the first a BASE, the rest OVERLAYs) and, per
    ``(list, id)``, the index of the layer its entry comes from. The result is a normalized BASE."""

    merged: dict[str, Any] = {key: value for key, value in layers[0].items() if key not in LISTS}
    lists: dict[str, dict[str, dict]] = {name: {} for name in LISTS}
    origins: dict[tuple[str, str], int] = {}
    for index, layer in enumerate(layers):
        if index:
            for key in ("profile_id", "profile_version", "status", "title", "statement", "vendor"):
                if layer.get(key) is not None:
                    merged[key] = layer[key]
        for list_name, id_field in LISTS.items():
            for entry in layer.get(list_name) or []:
                ident = str(entry.get(id_field))
                lists[list_name][ident] = entry
                origins[(list_name, ident)] = index
    merged["kind"] = BASE
    for list_name in LISTS:
        merged[list_name] = list(lists[list_name].values())
    return normalize(merged), origins


# --------------------------------------------------------------------------------------------- the effective profile

@dataclass(frozen=True)
class Layer:
    """One profile document as read (its record in ``EffectiveProfile.layers`` states the status it has or, for an
    OVERLAY without one, inherits): ``name`` (bundled name, file or directory name), ``sha256`` (of the file bytes;
    ``bundled:<name>`` for a bundled profile; for a table directory the canonical digest of the document it holds),
    ``form`` (BUNDLED | FILE | TABLE) and the raw ``document``."""

    document: Any
    name: str
    sha256: str
    form: str = "FILE"
    path: Path | None = None


@dataclass(frozen=True)
class EffectiveProfile:
    """The validated, merged profile and how it was made."""

    document: dict
    layers: tuple[dict, ...]
    effective_digest: str
    origins: dict[tuple[str, str], int] = field(default_factory=dict)

    @property
    def profile_id(self) -> str:
        return str(self.document["profile_id"])

    @property
    def profile_version(self) -> str:
        return str(self.document["profile_version"])

    @property
    def status(self) -> str:
        return str(self.document["status"])

    @property
    def statement(self) -> str:
        return str(self.document.get("statement") or "")

    @property
    def vendor(self) -> dict:
        return dict(self.document.get("vendor") or {"name": None, "site": None})

    def entries(self, list_name: str) -> list[dict]:
        return list(self.document.get(list_name) or [])

    def by_id(self, list_name: str) -> dict[str, dict]:
        id_field = LISTS[list_name]
        return {str(entry[id_field]): entry for entry in self.entries(list_name)}

    def rule(self, rule_id: str) -> dict | None:
        return self.by_id("rules").get(rule_id)

    def limits_of(self, rule_id: str) -> list[dict]:
        return [limit for limit in self.entries("limits") if limit.get("rule_id") == rule_id]

    def origin(self, list_name: str, ident: str) -> dict | None:
        """The layer record (``layers`` entry) an entry of the effective profile comes from."""

        index = self.origins.get((list_name, ident))
        return None if index is None else self.layers[index]

    def notices(self) -> list[str]:
        """The effective statement, then the public-screening notice of every PUBLIC_SCREENING layer whose limits or
        methods survive the layering, then ``uncertainty_warnings``."""

        out = [self.statement] if self.statement else []
        for index, layer in enumerate(self.layers):
            if layer.get("status") != PUBLIC_SCREENING:
                continue
            if any(i == index and name in ("limits", "methods") for (name, _), i in self.origins.items()):
                out.append(PUBLIC_NOTICE.format(profile_id=layer["profile_id"],
                                                profile_version=layer["profile_version"]))
        return out + self.uncertainty_warnings()

    def uncertainty_warnings(self) -> list[str]:
        """One warning per method whose expanded uncertainty is bound by an ``applies_to`` that excludes no surface: it
        is used as stated, for every surface the method can measure."""

        return [f"Method {method['method_id']}: the applies_to of its expanded uncertainty "
                f"({scope_text(method['expanded_uncertainty']['applies_to'])}) excludes no surface, so the uncertainty "
                "counts for every surface the method can measure. State what it was qualified for, for example "
                "surface_shape, a bounded test_diameter_mm or subjects."
                for method in self.entries("methods") if excludes_nothing(method.get("expanded_uncertainty") or {})]

    def default_process(self, shape: str) -> str | None:
        for process in self.entries("processes"):
            if shape in (process.get("default_for_shapes") or []):
                return str(process["process_id"])
        return None

    def as_report(self) -> dict[str, Any]:
        return {"profile_id": self.profile_id, "profile_version": self.profile_version, "status": self.status,
                "statement": self.statement, "vendor": self.vendor, "layers": [dict(layer) for layer in self.layers],
                "effective_digest": self.effective_digest}


def refusal(problems: Sequence[Problem], what: str, code: str = "PROFILE_INVALID") -> wc.WorkflowError:
    first = problems[0]
    return wc.WorkflowError(code, f"{what}: {len(problems)} problem(s); first: {first.code} at "
                            f"{first.path or '(document)'}: {first.message}",
                            problems=[problem.as_dict() for problem in problems])


def validate_layers(layers: Sequence[Layer]) -> tuple[list[Problem], EffectiveProfile | None]:
    """Problems of the layers (each on its own, then the merged result) and the effective profile when there are
    none. The first layer must be a BASE, the others OVERLAYs."""

    problems: list[Problem] = []
    status: str | None = None
    statuses: list[str | None] = []  # each layer's own status, or the one it inherits
    for index, layer in enumerate(layers):
        found = check_layer(layer.document, layer=layer.name, inherited_status=status)
        kind = layer.document.get("kind") if isinstance(layer.document, dict) else None
        expected = BASE if index == 0 else OVERLAY
        if not found and kind != expected:
            found.append(Problem("BAD_KIND", "kind", f"{'the profile' if index == 0 else 'an overlay'} must be a "
                                 f"{expected} document, got {kind}", layer.name))
        problems.extend(found)
        if isinstance(layer.document, dict) and layer.document.get("status") in STATUSES:
            status = layer.document["status"]
        statuses.append(status)
    if problems:
        return problems, None
    normalized = [normalize(layer.document) for layer in layers]
    merged, origins = merge(normalized)
    problems = check_references(merged)
    if problems:
        return problems, None
    records = tuple({"profile_id": doc["profile_id"], "profile_version": doc["profile_version"], "kind": doc["kind"],
                     "status": layer_status, "sha256": layer.sha256, "name": layer.name, "form": layer.form}
                    for doc, layer, layer_status in zip(normalized, layers, statuses))
    return [], EffectiveProfile(merged, records, wc.canonical_digest(merged), origins)


def validate(document: Mapping[str, Any], base: Mapping[str, Any] | None = None, *,
             effective: bool = False) -> list[Problem]:
    """The problems of one profile document: a BASE on its own, an OVERLAY merged onto ``base`` (default: the bundled
    default profile). ``effective``: the document is a merged profile whose layers were validated on their own, so
    ``PUBLIC_STATUS_MISMATCH`` (a per-layer rule) is not checked again."""

    if effective:
        problems = check_layer(document, layer="profile", public_check=False)
        return problems or check_references(normalize(document))
    layers = [Layer(document, "profile", "")]
    if isinstance(document, dict) and document.get("kind") == OVERLAY:
        layers.insert(0, Layer(base if base is not None else bundled_layer(DEFAULT_PROFILE).document, "base", ""))
    return validate_layers(layers)[0]


def build(layers: Sequence[Layer]) -> EffectiveProfile:
    """The effective profile of ``layers``; ``PROFILE_INVALID`` with every problem when they do not validate."""

    problems, profile = validate_layers(layers)
    if profile is None:
        raise refusal(problems, "the profile does not validate")
    return profile


# --------------------------------------------------------------------------------------------- reading

def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a number")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"the key {key!r} appears twice in one object")
        out[key] = value
    return out


def parse_json(data: bytes, name: str) -> Any:
    """A profile document from its bytes (UTF-8, a BOM allowed; JSON numbers read exactly as ``Decimal``; duplicate
    keys, NaN and infinity refused): ``PROFILE_UNREADABLE``."""

    try:
        return json.loads(data.decode("utf-8-sig"), parse_float=Decimal, parse_constant=_reject_constant,
                          object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, ValueError) as exc:
        raise wc.WorkflowError("PROFILE_UNREADABLE", f"{name} is not a UTF-8 JSON profile: {exc}",
                               profile=name) from None


def bundled_names() -> list[str]:
    return sorted(BUNDLED)


def bundled_layer(name: str) -> Layer:
    data = (DATA_DIR / BUNDLED[name]).read_bytes()
    return Layer(parse_json(data, name), name, f"bundled:{name}", "BUNDLED")


def read_layer(reference: str | Path) -> Layer:
    """A profile layer from a bundled name, a JSON file or a table directory (``table.import_tables``);
    ``PROFILE_UNKNOWN`` (naming the bundled profiles) when it is none of them."""

    text = str(reference)
    if text in BUNDLED:
        return bundled_layer(text)
    path = Path(reference)
    wc.refuse_unreadable(path)  # a closed profile is READ_DENIED, not an unknown one
    if path.is_dir():
        from . import table

        document = table.import_tables(path)
        problems = check_layer(document, layer=path.name)  # before normalize, which expects a well-formed layer
        if problems:
            raise refusal(problems, f"the profile table {path.name} does not validate")
        return Layer(document, path.name, wc.canonical_digest(normalize(document)), "TABLE", path)
    if path.is_file():
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise wc.denied_read(exc) or wc.WorkflowError(
                "PROFILE_UNREADABLE", f"cannot read {path.name}: {exc.strerror or exc}", profile=path.name) from None
        return Layer(parse_json(data, path.name), path.name, wc.sha256_bytes(data), "FILE", path)
    raise wc.WorkflowError("PROFILE_UNKNOWN", f"{text!r} is neither a bundled profile ({', '.join(bundled_names())}) "
                           "nor a profile file or table directory", profile=text, bundled=bundled_names())


def load(profile: str | Path | None = None, overlays: Sequence[str | Path] = ()) -> EffectiveProfile:
    """The effective profile of ``--profile`` (default the bundled ``public-screening``) and ``--overlay`` layers, in
    the order given (a later overlay wins)."""

    layers = [read_layer(DEFAULT_PROFILE if profile is None else profile)]
    layers.extend(read_layer(overlay) for overlay in overlays)
    return build(layers)


# --------------------------------------------------------------------------------------------- limit resolution

@dataclass(frozen=True)
class Resolution:
    """The limit row of a rule that applies to one measurement context: ``state`` MATCHED (``limit`` set),
    NO_LIMIT_IN_SCOPE, SCOPE_ATTRIBUTE_UNKNOWN (``missing``: the attributes the context lacks) or AMBIGUOUS_LIMITS
    (``candidates``: the equally specific rows)."""

    state: str
    limit: dict | None = None
    missing: tuple[str, ...] = ()
    candidates: tuple[str, ...] = ()


def _context_value(attribute: str, value: Any) -> Any:
    if SCOPE_ATTRIBUTES.get(attribute) == "number":
        try:
            return to_decimal(value)
        except (ValueError, TypeError):
            return None
    return None if value is None else str(value)


def resolve_limit(rule_id: str, context: Mapping[str, Any], limits: Sequence[Mapping[str, Any]]) -> Resolution:
    """The limit row of ``rule_id`` among ``limits`` (rows of any rule; others are ignored) for a measurement
    ``context`` (scope attribute -> value; numbers as ``Decimal``)."""

    matched: list[tuple[int, Mapping[str, Any]]] = []
    skipped: list[tuple[int, tuple[str, ...]]] = []  # rows the context cannot decide: (specificity, absent attributes)
    for limit in limits:
        if limit.get("rule_id") != rule_id:
            continue
        predicates = parse_scope(limit.get("scope"))
        absent = []
        fails = False
        for attribute, predicate in predicates.items():
            value = _context_value(attribute, context.get(attribute))
            if value is None:
                absent.append(attribute)
            elif not predicate.contains(value):
                fails = True
        if fails:
            continue
        if absent:
            skipped.append((len(predicates), tuple(absent)))
            continue
        matched.append((len(predicates), limit))
    best = max((specificity for specificity, _ in matched), default=-1)
    missing = {a for specificity, absent in skipped if specificity >= best for a in absent}
    if missing:
        return Resolution(SCOPE_ATTRIBUTE_UNKNOWN, missing=tuple(a for a in SCOPE_ATTRIBUTES if a in missing))
    if not matched:
        return Resolution(NO_LIMIT_IN_SCOPE)
    top = sorted((limit for specificity, limit in matched if specificity == best), key=lambda l: str(l["limit_id"]))
    if len({_limit_identity(limit) for limit in top}) > 1:
        return Resolution(AMBIGUOUS_LIMITS, candidates=tuple(str(limit["limit_id"]) for limit in top))
    return Resolution(MATCHED, limit=dict(top[0]))
