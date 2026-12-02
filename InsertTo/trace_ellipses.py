"""Fit complete ellipses to closed physical outlines, independently of Fusion."""
from bisect import bisect_right
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Ellipse:
    """Centre and positive principal-axis endpoints in source pixel coordinates."""
    center: tuple
    major: tuple
    minor: tuple


def _dot(a, b):
    return a.real * b.real + a.imag * b.imag


def _point_distance(p, a, b):
    d = b - a
    squared = _dot(d, d)
    t = min(1., max(0., _dot(p - a, d) / squared)) if squared else 0.
    return abs(p - (a + t * d))


def _angle_delta(first, last):
    return math.remainder(last - first, math.tau)


@dataclass
class _Fit:
    center: complex
    axis: complex
    major: float
    minor: float
    error_bound: float = 0.

    def local(self, point):
        return (point - self.center) * self.axis.conjugate()

    def at(self, angle):
        return complex(self.major * math.cos(angle), self.minor * math.sin(angle))

    def projection(self, point):
        """Return a point on the ellipse and its measured physical distance."""
        angle = math.atan2(point.imag / self.minor, point.real / self.major)
        for _ in range(3):
            c, s = math.cos(angle), math.sin(angle)
            v = complex(self.major * c, self.minor * s)
            tangent = complex(-self.major * s, self.minor * c)
            offset = v - point
            gradient = _dot(offset, tangent)
            curvature = _dot(tangent, tangent) - _dot(offset, v)
            if curvature <= 0 or abs(gradient) < 1e-14 * curvature:
                break
            angle -= min(.35, max(-.35, gradient / curvature))
        return angle, abs(point - self.at(angle))

    def near(self, bounds, padding):
        rx = math.hypot(self.major * self.axis.real, self.minor * self.axis.imag)
        ry = math.hypot(self.major * self.axis.imag, self.minor * self.axis.real)
        x, y = self.center.real, self.center.imag
        return (x - rx - padding <= bounds[2] and y - ry - padding <= bounds[3] and
                x + rx + padding >= bounds[0] and y + ry + padding >= bounds[1])

    def clear(self, edges, padding):
        # The inverse affine map has Lipschitz constant 1/minor. Exact radial
        # extrema on the unit-disk segment thus exclude all physical contacts.
        margin = padding / self.minor
        for a, b in edges:
            p, q = self.local(a), self.local(b)
            u = complex(p.real / self.major, p.imag / self.minor)
            v = complex(q.real / self.major, q.imag / self.minor)
            if max(abs(u), abs(v)) >= 1 - margin and _point_distance(0j, u, v) <= 1 + margin:
                return False
        return True


def moment_ellipse(points):
    """Area moments are invariant to how densely different edges are sampled."""
    origin = points[0]
    area = x1 = y1 = xx = yy = xy = 0.
    for p, q in zip(points, points[1:] + points[:1]):
        p, q = p - origin, q - origin
        x, y, u, v = p.real, p.imag, q.real, q.imag
        w = x * v - y * u
        area += w
        x1 += (x + u) * w
        y1 += (y + v) * w
        xx += (x * x + x * u + u * u) * w
        yy += (y * y + y * v + v * v) * w
        xy += (2 * x * y + x * v + u * y + 2 * u * v) * w
    if not area:
        return None
    x, y = x1 / (3 * area), y1 / (3 * area)
    xx = xx / (6 * area) - x * x
    yy = yy / (6 * area) - y * y
    xy = xy / (12 * area) - x * y
    separation = math.hypot(xx - yy, 2 * xy)
    small = 2 * (xx + yy - separation)
    if small <= 0:
        return None
    angle = .5 * math.atan2(2 * xy, xx - yy)
    return _Fit(origin + complex(x, y), complex(math.cos(angle), math.sin(angle)),
                math.sqrt(2 * (xx + yy + separation)), math.sqrt(small))


def _certify(fit, p, q, first, last, limit, pitch, depth=0):
    # Pair linear interpolation on the raw segment with interpolation of its
    # ellipse parameter. The ellipse's second derivative norm is <= major,
    # hence the maximum error between it and its chord is <= major*dt²/8.
    # This point-to-point correspondence bounds *both* directed distances.
    delta = _angle_delta(first[0], last[0])
    sag = fit.major * delta * delta / 8
    bound = max(first[1], last[1]) + sag
    if bound <= limit and (sag <= .025 * pitch or depth >= 5):
        return bound
    if max(first[1], last[1]) > limit or depth >= 10:
        return math.inf
    middle = (p + q) / 2
    projection = fit.projection(middle)
    if abs(_angle_delta(first[0], projection[0]) + _angle_delta(projection[0], last[0]) - delta) > 1e-8:
        return math.inf
    left = _certify(fit, p, middle, first, projection, limit, pitch, depth + 1)
    if left > limit:
        return math.inf
    return max(left, _certify(fit, middle, q, projection, last, limit, pitch, depth + 1))


def _visible_facets(fit, local, pitch):
    # Inspect the raw edge in both source directions at several angular spans.
    # Long facets and straight shelves have a measurable bow on the analytic
    # ellipse while the actual samples stay on their chord.
    # Consecutive resolved straight sides are strong corner evidence. Work in
    # the affine circle coordinates to avoid exaggerating turns under stretch.
    straights = []
    for p, q in zip(local, local[1:] + local[:1]):
        d = q - p
        d = complex(d.real * fit.minor / fit.major, d.imag)
        if not d:
            continue
        if straights:
            angle = (straights[-1].conjugate() * d)
            if angle.real > 0 and abs(angle.imag) <= .001 * abs(angle):
                straights[-1] += d
                continue
        straights.append(d)
    for u, v in zip(straights, straights[1:] + straights[:1]):
        angle = u.conjugate() * v
        if min(abs(u), abs(v)) > max(1.7 * pitch, .12 * fit.minor):
            if abs(math.atan2(angle.imag, angle.real)) > math.radians(12):
                return True

    lengths = [0.]
    for p, q in zip(local, local[1:] + local[:1]):
        lengths.append(lengths[-1] + abs(q - p))
    perimeter = lengths[-1]
    if not perimeter:
        return True

    def point_at(distance):
        distance %= perimeter
        i = bisect_right(lengths, distance) - 1
        p, q = local[i], local[(i + 1) % len(local)]
        return p + (q - p) * ((distance - lengths[i]) / (lengths[i + 1] - lengths[i]))

    # Resample for this evidence test only. The error certificate still uses
    # every original segment, independent of this bounded sample size.
    samples = [point_at(perimeter * i / 160) for i in range(160)]
    angles = [fit.projection(p)[0] for p in samples]
    count = len(samples)
    for i, p in enumerate(samples):
        for span in (6, 10, 16, 23):
            j = (i + span) % count
            q = samples[j]
            delta = _angle_delta(angles[i], angles[j])
            if abs(delta) < .22 or abs(q - p) < 3 * pitch:
                continue
            ideal_mid = fit.at(angles[i] + delta / 2)
            bow = _point_distance(ideal_mid, fit.at(angles[i]), fit.at(angles[j]))
            if bow <= .15 * pitch:
                continue
            if all(_point_distance(samples[(i + k) % count], p, q) <= .045 * pitch
                   for k in range(1, span)):
                return True
    return False


def fit_ellipse(points, pitch, tolerance):
    if len(points) < 20:
        return None
    fit = moment_ellipse(points)
    if (fit is None or fit.minor < 2.45 * pitch or fit.major - fit.minor < .55 * pitch
            or fit.minor * fit.minor / fit.major < .65 * pitch):
        return None
    limit = min(tolerance, max(.50 * pitch, .002 * fit.minor), .14 * fit.minor)
    local = [fit.local(p) for p in points]
    for p in local:
        unit_radius = math.hypot(p.real / fit.major, p.imag / fit.minor)
        if abs(unit_radius - 1) * fit.minor > limit:
            return None

    projections = [fit.projection(p) for p in local]
    angles = [_angle_delta(first[0], last[0])
              for first, last in zip(projections, projections[1:] + projections[:1])]
    if abs(abs(sum(angles)) - math.tau) > 1e-5 or max(map(abs, angles)) > .70:
        return None
    squared = perimeter = 0.
    for i, p in enumerate(local):
        j = (i + 1) % len(local)
        first, last = projections[i], projections[j]
        bound = _certify(fit, p, local[j], first, last, limit, pitch)
        if bound > limit:
            return None
        fit.error_bound = max(fit.error_bound, bound)
        length = abs(local[j] - p)
        squared += (first[1] ** 2 + last[1] ** 2) * length / 2
        perimeter += length
    # Independently resolve both axes above the shape's own boundary noise.
    if not perimeter or fit.major - fit.minor < 3.2 * math.sqrt(squared / perimeter):
        return None
    if _visible_facets(fit, local, pitch):
        return None
    return fit
