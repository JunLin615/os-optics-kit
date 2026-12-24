"""Validated numerics of the DFX checker (``dfx.interval``): enclosures contain every point value, derivative jets
contain the derivative, certified maxima bracket a dense brute force, sign changes are counted conservatively, and a
search cut short by its budget says so. Pure Python: no Engine."""

from __future__ import annotations

import math
import random
import unittest

from os_optics_kit.dfx import interval as iv
from os_optics_kit.dfx.interval import Interval


def _random_interval(rng: random.Random, low: float = -3.0, high: float = 3.0) -> Interval:
    a, b = sorted(rng.uniform(low, high) for _ in range(2))
    return Interval(a, b)


def _points(rng: random.Random, x: Interval, n: int = 12) -> list[float]:
    return [x.lo, x.hi] + [rng.uniform(x.lo, x.hi) for _ in range(n)]


# functions written once, evaluated on floats, intervals and jets, with their derivatives written by hand
def _f1(x):
    return x * x * x - 2.0 * x + 0.5


def _d1(x):
    return 3 * x * x - 2.0


def _f2(x):  # needs |x| < 1.6
    return iv.sqrt(2.6 - x * x) * x / (1.0 + x * x)


def _d2(x):
    s = math.sqrt(2.6 - x * x)
    return ((-x / s) * x + s) / (1 + x * x) - s * x * 2 * x / (1 + x * x) ** 2


def _f3(x):
    return iv.atan2(iv.fabs(x) + 0.25, 1.0 + x * x) + iv.atan(x) * 0.5


def _d3(x):
    y, z = abs(x) + 0.25, 1 + x * x
    dy = math.copysign(1.0, x)
    return (z * dy - y * 2 * x) / (z * z + y * y) + 0.5 / (1 + x * x)


def _f4(x):
    return iv.degrees(x ** 5 - 0.3 * x ** 4) / (2.5 + x * x)


def _d4(x):
    top = math.degrees(x ** 5 - 0.3 * x ** 4)
    dtop = math.degrees(5 * x ** 4 - 1.2 * x ** 3)
    return dtop / (2.5 + x * x) - top * 2 * x / (2.5 + x * x) ** 2


CASES = ((_f1, _d1, (-3.0, 3.0)), (_f2, _d2, (-1.5, 1.5)), (_f3, _d3, (-3.0, 3.0)), (_f4, _d4, (-2.0, 2.0)))


class ContainmentTests(unittest.TestCase):
    def test_arithmetic_contains_every_point(self):
        rng = random.Random(20261206)
        for _ in range(400):
            a, b = _random_interval(rng), _random_interval(rng)
            n = rng.randrange(0, 7)
            for x in _points(rng, a, 4):
                for y in _points(rng, b, 4):
                    self.assertTrue((a + b).contains(x + y))
                    self.assertTrue((a - b).contains(x - y))
                    self.assertTrue((a * b).contains(x * y))
                    if y != 0.0:
                        self.assertTrue((a / b).contains(x / y), (a, b, x, y))
                    self.assertTrue((a ** n).contains(x ** n), (a, n, x))
                    self.assertTrue(iv.fabs(a).contains(abs(x)))
                    self.assertTrue(iv.atan(a).contains(math.atan(x)))
                    if x >= 0.0:
                        self.assertTrue(iv.sqrt(Interval(max(a.lo, 0.0), max(a.hi, 0.0))).contains(math.sqrt(x)))
                    if y >= 0.0:
                        right = Interval(max(b.lo, 0.0), max(b.hi, 0.0))
                        self.assertTrue(iv.atan2(a, right).contains(math.atan2(x, y)))

    def test_rounding_is_outward(self):
        tenth = Interval.from_text("0.1")
        self.assertLess(tenth.lo, tenth.hi)  # 0.1 is not a binary number
        self.assertEqual(Interval.from_text("0.5"), Interval(0.5))  # 0.5 is
        third = Interval(1.0) / 3.0
        self.assertLess(third.lo, third.hi)
        self.assertTrue(third.contains(1.0 / 3.0))
        # a zero end stays exactly zero: no spurious widening across zero
        self.assertEqual((Interval(0.0, 2.0) * Interval(0.0, 3.0)).lo, 0.0)
        self.assertEqual(Interval(1.0) + Interval(-1.0), Interval(0.0))
        self.assertEqual(iv.sqrt(Interval(4.0)), Interval(2.0))

    def test_division_by_an_interval_holding_zero(self):
        self.assertEqual((Interval(1.0, 2.0) / Interval(0.0, 1.0)).hi, math.inf)
        self.assertEqual((Interval(1.0, 2.0) / Interval(0.0, 1.0)).lo, 1.0)
        whole = Interval(1.0, 2.0) / Interval(-1.0, 1.0)
        self.assertEqual((whole.lo, whole.hi), (-math.inf, math.inf))
        self.assertEqual(Interval(0.0) / Interval(-1.0, 1.0), Interval(0.0))

    def test_jets_contain_values_and_derivatives(self):
        rng = random.Random(7)
        for f, d, (low, high) in CASES:
            for _ in range(60):
                x = _random_interval(rng, low, high)
                jet = f(iv.variable(x.lo, x.hi))
                for t in _points(rng, x, 8):
                    self.assertTrue(jet.v.contains(f(t)), (f.__name__, x, t))
                    self.assertTrue(jet.d.contains(d(t)), (f.__name__, x, t, d(t), jet.d))

    def test_nested_jets_contain_the_second_derivative(self):
        rng = random.Random(11)

        def g(x):
            return x ** 4 - 3.0 * x * x + iv.sqrt(4.0 + x * x)

        def g2(x):
            return 12 * x * x - 6.0 + 4.0 / (4 + x * x) ** 1.5

        for _ in range(100):
            x = _random_interval(rng)
            second = g(iv.variable(x.lo, x.hi, order=2)).d.d
            for t in _points(rng, x, 6):
                self.assertTrue(second.contains(g2(t)), (x, t))

    def test_min_and_max(self):
        rng = random.Random(13)

        def g(x):
            return iv.fmin(iv.sqrt(1.0 + x * x), 1.2) + iv.fmax(x, 0.25 * x)

        def dg(x):
            return (x / math.sqrt(1 + x * x) if math.sqrt(1 + x * x) < 1.2 else 0.0) + (1.0 if x > 0 else 0.25)

        for _ in range(200):
            x = _random_interval(rng, -2.0, 2.0)
            jet = g(iv.variable(x.lo, x.hi))
            for t in _points(rng, x, 6):
                self.assertTrue(jet.v.contains(g(t)))
                self.assertTrue(jet.d.contains(dg(t)), (x, t))
        self.assertEqual(iv.fmin(Interval(1.0, 3.0), 2.0), Interval(1.0, 2.0))
        self.assertEqual(iv.fmax(Interval(1.0, 3.0), Interval(2.0, 4.0)), Interval(2.0, 4.0))

    def test_sqrt_margin(self):
        self.assertEqual(iv.sqrt(-1e-13, 1e-12), 0.0)
        with self.assertRaises(ValueError):
            iv.sqrt(-1e-6, 1e-12)
        self.assertEqual(iv.sqrt(Interval(-1e-13, 4.0), 1e-12), Interval(0.0, 2.0))
        with self.assertRaises(ValueError):
            iv.sqrt(Interval(-2.0, -1.0), 1e-12)

    def test_sqrt_of_an_unbounded_interval_is_unbounded(self):
        self.assertEqual(iv.sqrt(Interval(0.0, math.inf), 1e-12), Interval(0.0, math.inf))


def _dense(f, a: float, b: float, n: int = 200001) -> float:
    return max(f(a + (b - a) * i / (n - 1)) for i in range(n))


class CertifiedMaximumTests(unittest.TestCase):
    def test_brackets_a_dense_search(self):
        rng = random.Random(3)
        for _ in range(12):
            c = [rng.uniform(-1, 1) for _ in range(5)]

            def f(x, c=c):
                return (((c[4] * x + c[3]) * x + c[2]) * x + c[1]) * x + c[0] + 0.2 * iv.atan(4.0 * x)

            found = iv.certified_max(f, -1.5, 1.5)
            dense = _dense(f, -1.5, 1.5, 20001)
            # no sampled value exceeds the bound; the attained value is a real value at least as large as the grid's
            self.assertLessEqual(dense, found.bound)
            self.assertLessEqual(found.value, found.bound)
            self.assertGreaterEqual(found.value, dense - found.tolerance)
            self.assertTrue(found.tight)
            self.assertAlmostEqual(f(found.r), found.value, places=15)
            low = iv.certified_min(f, -1.5, 1.5)
            dense_low = -_dense(lambda x, f=f: -f(x), -1.5, 1.5, 20001)
            self.assertGreaterEqual(dense_low, low.bound)
            self.assertGreaterEqual(low.value, low.bound)
            self.assertLessEqual(low.value, dense_low + low.tolerance)

    def test_narrow_spike_between_samples_is_found(self):
        # a spike far narrower than any sampling interval: the certified bound cannot ignore it
        def f(x):
            return 1.0 / (1.0 + 1e8 * (x - 0.123456) ** 2) + 0.1 * x

        found = iv.certified_max(f, 0.0, 1.0, seed=(f(1.0), 1.0))
        self.assertTrue(found.tight)
        self.assertGreater(found.value, 1.0)
        self.assertAlmostEqual(found.r, 0.123456, places=6)

    def test_box_maximum(self):
        def f(x, y):
            return -(x - 0.3) ** 2 - (y - 0.7) ** 2 + x * y

        found = iv.certified_max_box(f, [(0.0, 1.0), (0.0, 1.0)])
        dense = max(f(i / 400, j / 400) for i in range(401) for j in range(401))
        self.assertLessEqual(found.value, dense + 1e-12)
        self.assertLessEqual(dense, found.bound)
        self.assertTrue(found.tight)
        low = iv.certified_min_box(f, [(0.0, 1.0), (0.0, 1.0)])
        self.assertLessEqual(low.bound, min(f(i / 400, j / 400) for i in range(401) for j in range(401)))

    def test_a_box_monotonic_along_one_side_is_searched_on_that_face(self):
        # a maximum held along a whole line (independent of x) is no cluster of boxes: a sub-box whose partial
        # derivative does not change sign is kept as the face the maximum lies on, so x is never split again
        def f(x, y):
            return 1.0 - (y - 0.3) ** 2 + 0.0 * x

        def g(x, y):  # increasing in x everywhere: the maximum lies on x = 2
            return x ** 3 - (y - 0.3) ** 2

        for fn, at in ((f, None), (g, 2.0)):
            found = iv.certified_max_box(fn, [(0.0, 2.0), (0.0, 1.0)], budget=200)
            self.assertTrue(found.tight)
            self.assertFalse(found.exhausted)
            self.assertAlmostEqual(found.x[1], 0.3, places=5)
            if at is not None:
                self.assertEqual(found.x[0], at)

    def test_a_small_budget_gives_a_bound_not_a_value(self):
        def f(x):
            return iv.sqrt(x) * (1.0 - x)

        found = iv.certified_max(f, 0.0, 1.0, budget=2)
        self.assertFalse(found.tight)
        self.assertTrue(found.exhausted)
        self.assertGreater(found.bound, found.value)
        self.assertLessEqual(2 / (3 * math.sqrt(3)), found.bound)

    def test_rounding_noise_is_a_bound_not_a_value(self):
        # adding and taking away 10^12 leaves about four decimals: evaluated at 1/3, f lies above its true maximum there
        def f(x):
            return (x + 1e12) - 1e12

        self.assertGreater(f(1 / 3), 1 / 3)
        found = iv.certified_max(f, 0.0, 1 / 3)
        self.assertFalse(found.tight)
        self.assertLessEqual(found.value, 1 / 3)
        self.assertLessEqual(1 / 3, found.bound)
        self.assertLess(found.bound - found.value, 1e-3)

    def test_monotonic_and_constant_functions_are_exact_at_once(self):
        found = iv.certified_max(lambda x: x * x + 1.0, 0.0, 3.0)
        self.assertEqual((found.value, found.r, found.tight), (10.0, 3.0, True))
        self.assertLessEqual(found.bound - found.value, found.tolerance)
        self.assertLess(found.boxes, 3)
        constant = iv.certified_max(lambda x: 2.5, 0.0, 3.0)
        self.assertEqual((constant.value, constant.r, constant.tight), (2.5, 0.0, True))


class SignChangeTests(unittest.TestCase):
    def test_simple_roots(self):
        found = iv.sign_changes(lambda x: x - 0.7, 0.0, 2.0)
        self.assertEqual(found.count, (1, 1))
        self.assertTrue(found.exact)
        self.assertAlmostEqual(found.roots[0], 0.7, places=12)
        two = iv.sign_changes(lambda x: (x - 0.5) * (x - 0.50001), 0.0, 2.0)
        self.assertEqual(two.count, (2, 2))
        self.assertAlmostEqual(two.roots[0], 0.5, places=12)
        self.assertAlmostEqual(two.roots[1], 0.50001, places=12)

    def test_touching_zero_is_no_sign_change(self):
        self.assertEqual(iv.sign_changes(lambda x: (x - 1.0) ** 2, 0.0, 2.0).count, (0, 0))
        # a zero at the domain's end is not inside it
        self.assertEqual(iv.sign_changes(lambda x: x - 2.0, 0.0, 2.0).count, (0, 0))
        self.assertEqual(iv.sign_changes(lambda x: x * x * x, 0.0, 2.0).count, (0, 0))

    def test_an_undecidable_double_root_gives_an_interval(self):
        # (x - 1)^2 written so that interval arithmetic cannot see it is never negative
        found = iv.sign_changes(lambda x: x * x - 2.0 * x + 1.0, 0.0, 2.0)
        self.assertEqual(found.count, (0, 2))
        self.assertFalse(found.exact)
        self.assertEqual(len(found.undecided), 1)
        lo, hi = found.undecided[0]
        self.assertTrue(lo <= 1.0 <= hi)

    def test_a_flat_triple_root_is_still_one_change(self):
        found = iv.sign_changes(lambda x: (x - 1.0) ** 3, 0.0, 2.0)
        self.assertEqual(found.count, (1, 1))
        self.assertAlmostEqual(found.roots[0], 1.0, places=12)

    def test_out_of_budget_is_not_a_proof(self):
        found = iv.sign_changes(lambda x: iv.atan(1e6 * (x - 0.3)) * iv.atan(1e6 * (x - 0.31)), 0.0, 1.0, budget=3)
        self.assertFalse(found.exact)
        self.assertIsNone(found.count[1])

    def test_counts_contain_the_truth(self):
        rng = random.Random(5)
        for _ in range(40):
            roots = sorted(rng.uniform(0.05, 0.95) for _ in range(rng.randrange(0, 4)))

            def g(x, roots=roots):
                value = 1.0 + 0.0 * x
                for r in roots:
                    value = value * (x - r)
                return value

            found = iv.sign_changes(g, 0.0, 1.0)
            low, high = found.count
            self.assertLessEqual(low, len(roots))
            self.assertTrue(high is None or len(roots) <= high)
            for r in found.roots:
                self.assertTrue(any(abs(r - t) < 1e-9 for t in roots), (r, roots))


if __name__ == "__main__":
    unittest.main()
