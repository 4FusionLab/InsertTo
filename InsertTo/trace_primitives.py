"""Conservative circular fits against the extracted image boundary in physical units."""

from bisect import bisect_right
from dataclasses import dataclass, replace
from functools import cached_property
import math

from .trace_ellipses import Ellipse, fit_ellipse, moment_ellipse


@dataclass(frozen=True)
class Line:
    start: tuple
    end: tuple


@dataclass(frozen=True)
class Arc:
    start: tuple
    mid: tuple
    end: tuple


@dataclass(frozen=True)
class Circle:
    center: tuple
    radius: float  # millimetres; points in all three primitives are source pixels


def _edges(points):
    return zip(points, points[1:] + points[:1])


def _bounds(points):
    xs = [p.real for p in points]
    ys = [p.imag for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _dot(a, b):
    return a.real * b.real + a.imag * b.imag


def _cross(a, b):
    return a.real * b.imag - a.imag * b.real


def _distance(p, a, b):
    delta = b - a
    squared = _dot(delta, delta)
    t = min(1., max(0., _dot(p - a, delta) / squared)) if squared else 0.
    return abs(p - a - t * delta)


def _distances(a, b, first, last):
    """Minimum and maximum distance along [a,b] to the fitted centreline."""
    if first == last:
        return _distance(first, a, b), max(abs(a - first), abs(b - first))
    da, db = _distance(a, first, last), _distance(b, first, last)
    cuts = (_cross(b - a, first - a) * _cross(b - a, last - a) < 0 and
            _cross(last - first, a - first) * _cross(last - first, b - first) < 0)
    low = 0. if cuts else min(da, db, _distance(first, a, b), _distance(last, a, b))
    return low, max(da, db)


def _encloses(points, center):
    x, y = center.real, center.imag
    return sum(a.real + (y - a.imag) * (b.real - a.real) / (b.imag - a.imag) > x
               for a, b in _edges(points) if (a.imag > y) != (b.imag > y)) % 2 == 1


def _confidence(tolerance, radius, pitch):
    # A coarse detail setting may simplify a photo but must not turn a visibly
    # non-circular edge into a circle. Very small radii provide little evidence.
    return min(tolerance, .07 * radius, max(.75 * pitch, .002 * radius))


@dataclass(frozen=True)
class _Band:
    """Boundary of a disk or capsule; arcs use the containing disk for clearance."""
    first: complex
    last: complex
    radius: float

    def follows(self, edges, error):
        for a, b in edges:
            lo, hi = _distances(a, b, self.first, self.last)
            if lo < self.radius - error or hi > self.radius + error:
                return False
        return True

    def clear(self, edges, padding):
        for a, b in edges:
            lo, hi = _distances(a, b, self.first, self.last)
            if lo <= self.radius + padding and hi >= self.radius - padding:
                return False
        return True

    def near(self, bounds, padding):
        left, top, right, bottom = bounds
        margin = self.radius + padding
        return (min(self.first.real, self.last.real) - margin <= right and
                max(self.first.real, self.last.real) + margin >= left and
                min(self.first.imag, self.last.imag) - margin <= bottom and
                max(self.first.imag, self.last.imag) + margin >= top)


def _circle_scanline_turn(u, v, angle, radius, pitch):
    """Two adjacent threshold crossings on consecutive raster scanlines."""
    if max(abs(u), abs(v)) > 1.5 * pitch:
        return False
    # At a five-pixel radius, a genuine circle already turns by ~11 degrees
    # per pixel. Allow six degrees of local interpolation jitter only when the
    # samples demonstrably came from adjacent rows or columns of the image.
    if angle > 2 * math.asin(min(1., pitch / (2 * radius))) + math.radians(6):
        return False
    return any(math.isclose(a, b) and math.isclose(abs(a), pitch)
               for a, b in ((u.real, v.real), (u.imag, v.imag)))


def _smooth_evidence(points, center, radius, pitch, closed):
    """Distinguish a distributed turn from persistent corners and ovality."""
    chain = points + points[:1] if closed else points
    straights = []
    for a, b in zip(chain, chain[1:]):
        delta = b - a
        if not delta:
            continue
        if (straights and _dot(delta, straights[-1]) > 0 and
                abs(_cross(delta, straights[-1])) < .001 * abs(delta) * abs(straights[-1])):
            straights[-1] += delta
        else:
            straights.append(delta)
    pairs = _edges(straights) if closed else zip(straights, straights[1:])
    for u, v in pairs:
        if min(abs(u), abs(v)) > .18 * radius:
            angle = abs(math.atan2(_cross(u, v), _dot(u, v)))
            if angle > math.radians(12) and not (closed and _circle_scanline_turn(u, v, angle, radius, pitch)):
                return False
    lengths = [abs(b - a) for a, b in zip(chain, chain[1:])]
    perimeter = sum(lengths)
    if not perimeter:
        return False
    # Uniform arclength avoids overweighting antialiased or noisy sections.
    count = 128
    step = perimeter / count
    samples = []
    pos = 0.
    edge = 0
    for i in range(count if closed else count + 1):
        offset = i * step
        while edge < len(lengths) - 1 and pos + lengths[edge] <= offset:
            pos += lengths[edge]
            edge += 1
        fraction = min(1., (offset - pos) / lengths[edge]) if lengths[edge] else 0.
        samples.append(chain[edge] + fraction * (chain[edge + 1] - chain[edge]))

    window = max(1, round(max(.07 * radius, 2.5 * pitch) / step))
    if 4 * window >= len(samples):
        return False
    floor = max(math.radians(8), math.atan2(.5 * pitch, window * step))
    def turn(i, w):
        before = samples[i] - samples[(i - w) % len(samples)]
        after = samples[(i + w) % len(samples)] - samples[i]
        return abs(math.atan2(_cross(before, after), _dot(before, after)))

    positions = range(len(samples)) if closed else range(2 * window, len(samples) - 2 * window)
    for i in positions:
        short = turn(i, window)
        if short > window * step / radius + floor and turn(i, 2 * window) < 1.35 * short:
            return False

    if closed:
        radial = [p - center for p in samples]
        residuals = [abs(v) - radius for v in radial]
        # An ellipse produces a coherent second harmonic in the radial error,
        # including when its axes do not line up with the image coordinates.
        phase = [(v / abs(v)) ** 2 for v in radial]
        harmonic = 2 * sum(d * z for d, z in zip(residuals, phase)) / count
        if abs(harmonic) > max(.20 * pitch, .0005 * radius):
            mean = sum(residuals) / count
            unexplained = sum((d - mean - _dot(harmonic, z)) ** 2
                              for d, z in zip(residuals, phase)) / count
            if unexplained < (.6 * abs(harmonic)) ** 2:
                return False
    return True


def _circle(points, bounds, pitch, tolerance):
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    radius = (width + height) / 4
    error = _confidence(tolerance, radius, pitch)
    if radius < 5 * pitch or abs(width - height) > 4 * error:
        return None
    center = complex((left + right) / 2, (top + bottom) / 2)
    if not _encloses(points, center):
        return None
    # Recover a minimax radius. Include internal extrema along the source
    # segments, so a polygon inscribed in a circle cannot pass on vertices alone.
    low, high = math.inf, 0.
    for a, b in _edges(points):
        if abs(b - a) > .39 * radius:
            return None
        lo, hi = _distances(a, b, center, center)
        low, high = min(low, lo), max(high, hi)
        if high - low > 2 * error:
            return None
    radius = (high + low) / 2
    if not _smooth_evidence(points, center, radius, pitch, True):
        return None
    return _Band(center, center, radius)


def _straight_sides(local, start, end, top, bottom, error):
    """Check both measured sides across the central span, including long edges."""
    sides = set()
    for a, b in _edges(local):
        if a.real > b.real:
            a, b = b, a
        lo, hi = max(start, a.real), min(end, b.real)
        if lo > hi:
            continue
        if a.real == b.real:
            y0, y1 = a.imag, b.imag
        else:
            slope = (b.imag - a.imag) / (b.real - a.real)
            y0 = a.imag + slope * (lo - a.real)
            y1 = a.imag + slope * (hi - a.real)
        side = min((top, bottom), key=lambda y: abs(y0 - y))
        if max(abs(y0 - side), abs(y1 - side)) > error:
            return False
        sides.add(side)
    return len(sides) == 2


def _alpha_capsule(points, pixel, pitch, tolerance):
    capsule = _capsule(points, pixel, pitch, tolerance)
    if capsule:
        return capsule
    # A rotated raster can split a long straight side into many small edges.
    # Area moments supply an orientation hypothesis for the same capsule test.
    moments = moment_ellipse(points)
    if moments and moments.major - moments.minor >= 3 * pitch:
        return _capsule(points, pixel, pitch, tolerance, moments.axis)
    return None


def _capsule(points, pixel, pitch, tolerance, measured_axis=None):
    # Recover the four true joins together from the side direction and support
    # extrema, then validate the entire original outline.
    a, b = max(_edges(points), key=lambda edge: abs(edge[1] - edge[0]))
    length = abs(b - a)
    if measured_axis is None and length < 10 * pitch:
        return None
    axis = measured_axis if measured_axis is not None else (b - a) / length
    local = [(p - a) * axis.conjugate() for p in points]
    left, top, right, bottom = _bounds(local)
    radius = (bottom - top) / 2
    straight = right - left - 2 * radius
    if radius < 5 * pitch or straight < 8 * pitch:
        return None
    if measured_axis is None:
        if length < .55 * straight:
            return None
    else:
        inset = radius + .15 * straight
        if not _straight_sides(local, left + inset, right - inset, top, bottom,
                               min(tolerance, .25 * pitch)):
            return None
    first = a + axis * complex(left + radius, (top + bottom) / 2)
    last = first + straight * axis
    band = _Band(first, last, radius)
    if not _encloses(points, (first + last) / 2):
        return None
    if not band.follows(_edges(points), _confidence(tolerance, radius, pitch)):
        return None
    # A polygonal cap can lie inside the radial tolerance while retaining
    # repeatable corners. Apply the same two-window check on each circular half.
    for center, direction in ((first, -axis), (last, axis)):
        beyond = [_dot(p - center, direction) > 0 for p in points]
        start = next((i for i in range(len(points)) if beyond[i] and not beyond[i - 1]), None)
        if start is None:
            return None
        cap = []
        for i in range(start, start + len(points)):
            if not beyond[i % len(points)]:
                break
            cap.append(points[i % len(points)])
        if len(cap) < 6 or not _smooth_evidence(cap, center, radius, pitch, False):
            return None
    # In image coordinates, the sign of the algebraic area defines the
    # winding. The two circular halves share exact tangent points with the sides.
    positive = sum(_cross(p - a, q - a) for p, q in _edges(points)) > 0
    normal = (-1j if positive else 1j) * axis * radius
    p, q, r, s = map(pixel, (first + normal, last + normal, last - normal, first - normal))
    return band, (Line(p, q), Arc(q, pixel(last + axis * radius), r),
                  Line(r, s), Arc(s, pixel(first - axis * radius), p))


class _Boundary:
    """Interpolate witnesses at fixed physical arclengths on a raw outline."""
    def __init__(self, points):
        self.points = points
        self.lengths = [0.]
        for a, b in zip(points, points[1:]):
            self.lengths.append(self.lengths[-1] + abs(b - a))
        self.length = self.lengths[-1]

    def at(self, distance):
        i = min(len(self.points) - 2, bisect_right(self.lengths, distance) - 1)
        a, b = self.points[i:i + 2]
        length = self.lengths[i + 1] - self.lengths[i]
        return a + (b - a) * ((distance - self.lengths[i]) / length) if length else a

    def turn(self, at, window, cyclic=False):
        left, right = at - window, at + window
        if cyclic:
            left %= self.length
            right %= self.length
        p = self.at(at)
        u, v = p - self.at(left), self.at(right) - p
        return math.atan2(_cross(u, v), _dot(u, v))


def _smooth_local_arc(points, center, radius, pitch, error):
    if _smooth_evidence(points, center, radius, pitch, False):
        return True
    # In a JPEG a single threshold crossing can create a kink at a two-pixel
    # window. It must persist above circular curvature at a second, wider scale.
    # This alternative requires tighter radial support and rejects straight
    # facets even when their edges were subdivided in the original polyline.
    band = _Band(center, center, radius)
    if not band.follows(zip(points, points[1:]), min(error, .52 * pitch)):
        return False
    straight = 0j
    previous = 0j
    for a, b in zip(points, points[1:]):
        delta = b - a
        if not delta:
            continue
        if straight and (_dot(straight, delta) <= 0 or
                         abs(_cross(straight, delta)) > .001 * abs(straight) * abs(delta)):
            previous, straight = straight, 0j
        straight += delta
        if min(abs(previous), abs(straight)) > .18 * radius:
            if abs(math.atan2(_cross(previous, straight), _dot(previous, straight))) > math.radians(12):
                return False
    boundary = _Boundary(points)
    window = max(3 * pitch, .07 * radius)
    if 4 * window >= boundary.length:
        return False
    for i in range(129):
        at = 2 * window + (boundary.length - 4 * window) * i / 128
        short = abs(boundary.turn(at, window))
        if short <= window / radius + max(.14, math.atan2(.5 * pitch, window)):
            continue
        wide = abs(boundary.turn(at, 2 * window))
        if wide < 1.4 * short and wide > 2 * window / radius + max(.15, math.atan2(.65 * pitch, 2 * window)):
            return False
    return True


@dataclass(frozen=True)
class _ArcBand(_Band):
    """Clearance to the finite arc, including its endpoint disks."""
    start: complex
    end: complex
    sweep: float

    def covers(self, direction):
        sign = 1 if self.sweep > 0 else -1
        slack = 1e-12 * self.radius * abs(direction)
        after = sign * _cross(self.start - self.first, direction) >= -slack
        before = sign * _cross(direction, self.end - self.first) >= -slack
        return (after and before) if abs(self.sweep) <= math.pi else (after or before)

    @cached_property
    def box(self):
        points = [self.start, self.end]
        points.extend(self.first + u * self.radius for u in (1, 1j, -1, -1j) if self.covers(u))
        return _bounds(points)

    def near(self, bounds, padding):
        l, t, r, b = self.box
        return l - padding <= bounds[2] and t - padding <= bounds[3] and r + padding >= bounds[0] and b + padding >= bounds[1]

    def clear(self, edges, padding):
        # The nearest pair between an arc and a segment is at an endpoint, a
        # shared intersection, or an interior normal perpendicular to the line.
        center, radius = self.first, self.radius
        for a, b in edges:
            if not self.near((min(a.real, b.real), min(a.imag, b.imag),
                              max(a.real, b.real), max(a.imag, b.imag)), padding):
                continue
            if min(_distance(self.start, a, b), _distance(self.end, a, b)) <= padding:
                return False
            u, v = a - center, b - center
            if any(abs(abs(p) - radius) <= padding and self.covers(p) for p in (u, v)):
                return False
            d = b - a
            length2 = _dot(d, d)
            if not length2:
                continue
            at = -_dot(u, d) / length2
            foot = u + at * d
            if 0 < at < 1 and abs(abs(foot) - radius) <= padding and self.covers(foot):
                return False
            squared = radius * radius - _dot(foot, foot)
            if squared >= 0:
                offset = math.sqrt(squared / length2)
                for t in (at - offset, at + offset):
                    if 0 <= t <= 1 and self.covers(u + t * d):
                        return False
        return True

    def clear_of_arc(self, other, padding):
        if not self.near(other.box, padding):
            return True
        shared = {self.start, self.end} & {other.start, other.end}
        if not shared:
            # Chords cover the finite arc with a known sagitta. Include it in
            # the clearance budget instead of testing two full supporting disks.
            sag = min(padding / 4, .05 * other.radius)
            step = 4 * math.asin(math.sqrt(sag / (2 * other.radius)))
            if step * 1024 < abs(other.sweep):
                return False
            steps = max(2, math.ceil(abs(other.sweep) / step))
            start = other.start - other.first
            points = [other.first + start * complex(math.cos(other.sweep * i / steps),
                                                    math.sin(other.sweep * i / steps)) for i in range(steps + 1)]
            return self.clear(zip(points, points[1:]), padding + sag)
        # Shared endpoint is already one intersection. Reflect it across the
        # line of centres to find the only possible second intersection.
        delta = other.first - self.first
        if abs(delta) < 1e-10 * max(self.radius, other.radius):
            return False
        for node in shared:
            u = node - self.first
            second = self.first + 2 * delta * (_dot(u, delta) / _dot(delta, delta)) - u
            if (all(abs(second - p) > 1e-9 * max(self.radius, other.radius) for p in shared)
                    and self.covers(second - self.first) and other.covers(second - other.first)):
                return False
        return True


def _contains_flat(points, radius, pitch):
    # A true circle spanning this chord would bow visibly away from its line.
    # Preserve measurable straight shelves even if the whole arc would still
    # satisfy the coarser UI error budget (for example the foot of a letter D).
    length = max(.44 * radius, 3 * pitch)
    straight_error = min(.055 * pitch, .15 * (length * length / (8 * radius)))
    boundary = _Boundary(points)
    for i, start in enumerate(boundary.lengths):
        if start + length > boundary.length:
            break
        end = boundary.at(start + length)
        if _distance(boundary.at(start + length / 2), points[i], end) > straight_error:
            continue
        stop = bisect_right(boundary.lengths, start + length)
        if all(_distance(points[j], points[i], end) <= straight_error for j in range(i + 1, stop)):
            return True
    return False


def _certify_arc_source(points, center, start, sweep, tolerance):
    """Continuous correspondence from the measured span to the anchored arc."""
    radius = abs(start - center)
    unit = start - center
    def at(t):
        return center + unit * complex(math.cos(t), math.sin(t))

    def paired(p, q, first, last, depth):
        error = max(abs(at(first) - p), abs(at(last) - q))
        # Second derivative bound for the circle relative to its chord.
        if error + radius * (last - first) ** 2 / 8 <= tolerance:
            return True
        if error > tolerance or depth >= 10:
            return False
        mid, angle = (p + q) / 2, (first + last) / 2
        return paired(p, mid, first, angle, depth + 1) and paired(mid, q, angle, last, depth + 1)

    direction = 1 if sweep > 0 else -1
    first = 0.
    previous = points[0] - center
    angle = math.atan2(_cross(unit, previous), _dot(unit, previous))
    for i, (p, q) in enumerate(zip(points, points[1:]), 1):
        next_vector = q - center
        angle += math.atan2(_cross(previous, next_vector), _dot(previous, next_vector))
        last = sweep if i == len(points) - 1 else direction * min(abs(sweep), max(0., direction * angle))
        if not paired(p, q, first, last, 0):
            return False
        first, previous = last, next_vector
    return True


def _circle_through_ends(points, a, b):
    chord = b - a
    middle = (a + b) / 2
    normal = 1j * chord / abs(chord)
    half_squared = abs(chord / 2) ** 2
    # Algebraic least squares on the perpendicular bisector fixes both end
    # nodes. Weight by represented length to remove dependence on corner count.
    total = numerator = 0.
    for i in range(1, len(points) - 1):
        p = points[i] - middle
        weight = abs(points[i] - points[i - 1]) + abs(points[i + 1] - points[i])
        projection = 2 * _dot(p, normal)
        total += weight * projection ** 2
        numerator += weight * projection * (_dot(p, p) - half_squared)
    if total == 0:
        return None
    center = middle + normal * (numerator / total)
    return center, abs(a - center)


def _arc(points, pitch, tolerance, fixed_ends=None):
    a, b = fixed_ends or (points[0], points[-1])
    if abs(b - a) < 4 * pitch:
        return None
    fit = _circle_through_ends(points, a, b)
    if fit is None:
        return None
    center, radius = fit
    band = _Band(center, center, radius)
    if radius < 5 * pitch:
        return None
    error = _confidence(tolerance, radius, pitch)
    if not band.follows(zip(points, points[1:]), error):
        return None

    angles = [math.atan2(_cross(p - center, q - center), _dot(p - center, q - center))
              for p, q in zip(points, points[1:])]
    sweep = sum(angles)
    if not math.radians(50) <= abs(sweep) < math.tau - .05:
        return None
    if max(map(abs, angles)) > .40 or (1 - math.cos(sweep / 2)) * radius < 2 * pitch:
        return None
    # Continuous angular coverage plus the radial band bounds both directed
    # distances. Reject excursions outside the finite arc at its ends.
    position = 0.
    direction = 1 if sweep > 0 else -1
    for angle in angles:
        position += direction * angle
        if not -1e-10 <= position <= abs(sweep) + 1e-10:
            return None
    if _contains_flat(points, radius, pitch) or not _smooth_local_arc(points, center, radius, pitch, error):
        return None
    if fixed_ends:
        angle = math.atan2(_cross(a - center, b - center), _dot(a - center, b - center))
        directed = direction * ((direction * angle) % math.tau)
        if abs(directed - sweep) >= .5 or not _certify_arc_source(points, center, a, directed, error):
            return None
        sweep = directed
    midpoint = center + (a - center) * complex(math.cos(sweep / 2), math.sin(sweep / 2))
    return _ArcBand(center, center, radius, a, b, sweep), midpoint, sweep


def _joins_once(band, sweep, a, b, shared, start, end):
    """An incident anchor line may only meet the circular arc at their node."""
    other = b if a == shared else a
    delta = other - shared
    t = -2 * _dot(shared - band.first, delta) / _dot(delta, delta)
    if not 1e-9 < t <= 1 + 1e-9:
        return True
    v = shared + t * delta - band.first
    u = start - band.first
    angle = math.atan2(_cross(u, v), _dot(u, v))
    along = (math.copysign(1, sweep) * angle) % math.tau
    # A chord joining both endpoints is the straight side of a circular segment.
    if other in (start, end) and abs(t - 1) < 1e-9:
        return True
    return along > abs(sweep) + 1e-9


def _clear_replacement(band, edges, raw_span, old_span, pitch, tolerance):
    # At a pointed join two distinct branches may already be much closer than
    # twice the tolerance. Certify the *actual* local displacement in that case.
    # Radially project each source segment to the fitted arc. Its entire swept
    # region is enclosed by that finite projected arc plus the exact maximum
    # radial deviation of the segment. This bound vanishes at fixed endpoints.
    near = [edge for edge in edges if not band.clear((edge,), 2 * tolerance)]
    if not near:
        return True
    if not band.clear(near, 1e-10 * pitch):
        return False
    center, radius = band.first, band.radius
    for chain in (raw_span, old_span):
        for a, b in zip(chain, chain[1:]):
            pieces = max(1, math.ceil(abs(b - a) / (2 * pitch)))
            for n in range(pieces):
                p = a + (b - a) * (n / pieces)
                q = a + (b - a) * ((n + 1) / pieces)
                u, v = p - center, q - center
                if min(abs(u), abs(v)) <= 1e-10 * pitch:
                    return False
                low, high = _distances(p, q, center, center)
                drift = max(radius - low, high - radius, 0.) + 1e-10 * pitch
                start = center + u * (radius / abs(u))
                end = center + v * (radius / abs(v))
                sweep = math.atan2(_cross(u, v), _dot(u, v))
                if abs(sweep) < 1e-12:
                    if any(_distance(start, x, y) <= drift for x, y in near):
                        return False
                else:
                    part = _ArcBand(center, center, radius, start, end, sweep)
                    if not part.clear(near, drift):
                        return False
    return True


def _arc_intervals(raw, points, order, pitch, tolerance):
    anchors = []
    lengths = sorted(abs(b - a) for a, b in _edges(points))
    minimum_run = max(10 * pitch, 1.8 * lengths[len(lengths) // 2])
    for i, (a, b) in enumerate(_edges(points)):
        low, high = order[i], order[(i + 1) % len(order)]
        span = raw[low:high + 1] if low < high else raw[low:] + raw[:high + 1]
        # A supported straight run makes either endpoint a structural join.
        if abs(b - a) >= minimum_run and all(_distance(p, a, b) <= min(tolerance, .22 * pitch) for p in span):
            anchors.append(i)
    # At a genuine corner the local turn persists on two physical windows.
    # Include sharp inward joins between two otherwise convex curved sections.
    boundary = _Boundary(raw + raw[:1])
    edges = [b - a for a, b in _edges(points)]
    turns = [math.atan2(_cross(edges[i - 1], e), _dot(edges[i - 1], e)) for i, e in enumerate(edges)]
    corners = set()
    for i, turn in enumerate(turns):
        opposed = turn * turns[i - 1] < 0 and turn * turns[(i + 1) % len(turns)] < 0
        if abs(turn) < math.radians(18 if opposed else 38):
            continue
        pos = boundary.lengths[order[i]]
        small = boundary.turn(pos, 2.1 * pitch, True)
        large = boundary.turn(pos, 4.2 * pitch, True)
        if small * large <= 0 or abs(small) < .64 * abs(large):
            continue
        if (abs(small) >= math.radians(26) and abs(large) >= math.radians(34)) or (
                opposed and small * turn > 0 and abs(large) > math.radians(16)):
            corners.add(i)

    count = len(points)
    knots = sorted(corners | set(anchors) | {(i + 1) % count for i in anchors})
    intervals = {}
    if len(knots) > 1:
        intervals.update((pair, False) for pair in _edges(knots))
    # A straight side and a major arc form a circular segment. Baseline
    # tessellation may create additional apparent corners near that side.
    for before, after in _edges(anchors):
        intervals[(before + 1) % count, after] = False

    # A corner can lead through a straight side into a circular lobe, then
    # blend into a free curve. Search a bounded neighbourhood of the structural
    # joins. Floating endpoints require a long sweep and an actual transition
    # at the neighbouring raw data. An entirely smooth loop has no search seed.
    for left, right in _edges(knots):
        span_length = (right - left) % count or count
        if span_length < 6:
            continue
        allowance = min(5, span_length // 3)
        for trim_left in range(allowance + 1):
            for trim_right in range(allowance + 1):
                if not 0 < trim_left + trim_right <= span_length // 2:
                    continue
                start = (left + trim_left) % count
                end = (right - trim_right) % count
                # One physical join must still be a corner or the far end of
                # a substantial approach segment belonging to that corner.
                if (trim_left > 0 and trim_right > 0 and
                        not (trim_left == 1 and abs(edges[left]) >= minimum_run) and
                        not (trim_right == 1 and abs(edges[end]) >= minimum_run)):
                    continue
                intervals.setdefault((start, end), True)

    candidates = sorted(intervals, key=lambda pair: (-((pair[1] - pair[0]) % count), pair))
    return corners, set(knots), [(a, b, 'lobe' if intervals[a, b] else 'full') for a, b in candidates]



def _bounded_lobe(band, sweep, raw, order, knots, start, end, pitch, tolerance):
    count = len(order)
    if abs(sweep) < math.radians(120) or band.radius < 8 * pitch:
        return False
    # A floating endpoint must mark a departure from the same
    # supporting circle. Do not select an arbitrary subarc on an oval.
    confidence = _confidence(tolerance, band.radius, pitch)
    for node, previous in ((start, True), (end, False)):
        if node in knots:
            continue
        low = order[(node - 1) % count] if previous else order[node]
        high = order[node] if previous else order[(node + 1) % count]
        extension = raw[low:high + 1] if low < high else raw[low:] + raw[:high + 1]
        if band.follows(zip(extension, extension[1:]), confidence):
            return False
    return True


def _corner_pair_intervals(knots, corners, count):
    # Preserve the measured joins at both ends. Try at most four interiors
    # per corner pair, after all ordinary, corner-anchored fits have run.
    spans = []
    for left, right in _edges(sorted(knots)):
        length = (right - left) % count
        if left not in corners or right not in corners or length < 8:
            continue
        for before in (1, 2):
            for after in (1, 2):
                size = length - before - after
                if size >= 6:
                    spans.append((-size, (left + before) % count, (right - after) % count))
    return [(start, end, 'interior') for _, start, end in sorted(spans)]


def _stable_interior(points, band, sweep, pitch, tolerance):
    # Neither endpoint is a structural join. Demand a long, well-resolved
    # circular run with independently repeatable centre and radius on both
    # sides. A threshold-distorted corner can stay on its original short edges.
    if abs(sweep) < math.radians(150) or band.radius < 10 * pitch or len(points) < 24:
        return False
    boundary = _Boundary(points)
    # The central window also tests a symmetric oval: its two end estimates
    # can agree with each other while its centre section has different curvature.
    uncertainty = min(tolerance, pitch)
    for lower, upper, factor in ((0., .65, .75), (.35, 1., .75), (.20, .80, 1.25)):
        lo = 0 if lower == 0 else bisect_right(boundary.lengths, lower * boundary.length)
        hi = len(points) if upper == 1 else bisect_right(boundary.lengths, upper * boundary.length) + 1
        section = points[lo:hi]
        allowance = factor * uncertainty
        if len(section) < 8 or abs(section[-1] - section[0]) < 4 * pitch:
            return False
        estimate = _circle_through_ends(section, section[0], section[-1])
        if estimate is None:
            return False
        center, radius = estimate
        if max(abs(center - band.first), abs(radius - band.radius)) > allowance:
            return False
    return True


def _clear_of_remainder(band, sweep, raw, points, order, raw_span, span, start, end, pitch, tolerance):
    count = len(order)
    before, after = (start - 1) % count, end
    covered = span | {before, after}
    old_span = points[start:end + 1] if start < end else points[start:] + points[:end + 1]
    outside = [(a, b) for i, (a, b) in enumerate(_edges(points)) if i not in covered]
    if before != after:
        lo, hi = order[(after + 1) % count], order[before]
        remaining = raw[lo:hi + 1] if lo <= hi else raw[lo:] + raw[:hi + 1]
        outside.extend(zip(remaining, remaining[1:]))
    if not _clear_replacement(band, outside, raw_span, old_span, pitch, tolerance):
        return False
    if any(not _joins_once(band, sweep, points[edge], points[(edge + 1) % count],
                           points[shared], points[start], points[end])
           for edge, shared in ((before, start), (after, end)) if points[edge] != points[(edge + 1) % count]):
        return False
    return True


def _mixed(raw, ring, physical, pixel, pitch, tolerance, isolated, recover_joins=False):
    points = tuple(map(physical, ring))
    indices = {p: i for i, p in enumerate(raw)}
    order = [indices[p] for p in points]
    corners, knots, candidates = _arc_intervals(raw, points, order, pitch, tolerance)
    count = len(ring)
    if recover_joins:
        candidates.extend(_corner_pair_intervals(knots, corners, count))
    accepted, used, occupied = {}, [], set()
    for start, end, kind in candidates:
        length = (end - start) % count
        if length < 3:
            continue
        span = {(start + step) % count for step in range(length)}
        if span & occupied or (span - {start}) & corners:
            continue
        lo, hi = order[start], order[end]
        raw_span = raw[lo:hi + 1] if lo < hi else raw[lo:] + raw[:hi + 1]
        fitted = _arc(raw_span, pitch, tolerance)
        if not fitted:
            continue
        band, midpoint, sweep = fitted
        if kind == 'interior' and not _stable_interior(raw_span, band, sweep, pitch, tolerance):
            continue
        if kind == 'lobe' and not _bounded_lobe(band, sweep, raw, order, knots, start, end, pitch, tolerance):
            continue
        if not _clear_of_remainder(band, sweep, raw, points, order, raw_span, span, start, end, pitch, tolerance):
            continue
        if any(not band.clear_of_arc(other, 2 * tolerance) for other in used) or not isolated(band):
            continue
        used.append(band)
        occupied.update(span)
        accepted[start] = end, Arc(ring[start], pixel(midpoint), ring[end])
    if not accepted:
        return None
    path = []
    pos = initial = min(accepted)
    while True:
        if pos in accepted:
            pos, arc = accepted[pos]
            path.append(arc)
        else:
            following = (pos + 1) % count
            path.append(Line(ring[pos], ring[following]))
            pos = following
        if pos == initial:
            return tuple(path)


@dataclass(frozen=True)
class _StraightBand:
    start: complex
    end: complex

    def near(self, bounds, padding):
        x1, y1, x2, y2 = bounds
        return (min(self.start.real, self.end.real) - padding <= x2 and
                max(self.start.real, self.end.real) + padding >= x1 and
                min(self.start.imag, self.end.imag) - padding <= y2 and
                max(self.start.imag, self.end.imag) + padding >= y1)

    def clear(self, edges, padding):
        return all(_distances(a, b, self.start, self.end)[0] > padding for a, b in edges)


class _MeasuredRing:
    """Map unchanged legacy nodes to corresponding points on the alpha level."""
    def __init__(self, source, ring, crossings, physical):
        mask_positions = {}
        index = 0
        for a, b in _edges(source):
            mask_positions[a] = index
            index += abs(b[0] - a[0]) + abs(b[1] - a[1])
        self.positions = [mask_positions[p] for p in ring]
        self.crossings = tuple(map(physical, crossings))
        self.legacy = tuple(map(physical, ring))
        self.source_indices = {p: i for i, p in enumerate(crossings)}
        self.joins = []
        for point, i in zip(self.legacy, self.positions):
            a, b = self.crossings[i - 1], self.crossings[i]
            direction = b - a
            norm = _dot(direction, direction)
            fraction = min(1., max(0., _dot(point - a, direction) / norm)) if norm else 0.
            self.joins.append(a + fraction * direction)

    def span(self, start, end):
        first, last = self.positions[start], self.positions[end]
        inner = self.crossings[first:last] if first < last else self.crossings[first:] + self.crossings[:last]
        return (self.joins[start],) + inner + (self.joins[end],)

    def anchors(self, source_point, reach):
        crossing = self.source_indices[source_point]
        index = bisect_right(self.positions, crossing)
        count = len(self.positions)
        candidates = {(index + offset) % count for offset in (-2, -1, 0, 1)}
        return sorted((i for i in candidates if abs(self.legacy[i] - self.crossings[crossing]) <= reach),
                      key=lambda i: (abs(self.legacy[i] - self.crossings[crossing]), i))

    def line_certified(self, start, end, tolerance):
        # Distances to the chord are convex along each source segment. Coverage
        # of its interior follows by continuous projection, with paired ends.
        a, b = self.legacy[start], self.legacy[end]
        if max(abs(self.joins[start] - a), abs(self.joins[end] - b)) > tolerance:
            return False
        return all(_distance(p, a, b) <= tolerance for p in self.span(start, end))


def _splice_alpha_arcs(proposal, measured, source, ring, physical, pixel, pitch, tolerance, isolated):
    raw = tuple(map(physical, source))
    points = measured.legacy
    order_by_point = {p: i for i, p in enumerate(source)}
    order = [order_by_point[p] for p in ring]
    accepted, used, occupied = {}, [], set()
    count = len(ring)
    for proposal_arc in proposal:
        if not isinstance(proposal_arc, Arc):
            continue
        starts = measured.anchors(proposal_arc.start, 6 * pitch)
        ends = measured.anchors(proposal_arc.end, 6 * pitch)
        selected = False
        for start in starts:
            for end in ends:
                length = (end - start) % count
                if length < 3 or length == count - 1:
                    continue
                span = {(start + step) % count for step in range(length)}
                if occupied & span:
                    continue
                fitted = _arc(measured.span(start, end), pitch, tolerance, (points[start], points[end]))
                if not fitted:
                    continue
                band, midpoint, sweep = fitted
                lo, hi = order[start], order[end]
                legacy = raw[lo:hi + 1] if lo < hi else raw[lo:] + raw[:hi + 1]
                if not _clear_of_remainder(band, sweep, raw, points, order, legacy, span, start, end, pitch, tolerance):
                    continue
                if any(not band.clear_of_arc(other, 2 * tolerance) for other in used) or not isolated(band):
                    continue
                accepted[start] = end, Arc(ring[start], pixel(midpoint), ring[end])
                occupied.update(span)
                used.append(band)
                selected = True
                break
            if selected:
                break
    if not accepted:
        return None
    if any(not measured.line_certified(i, (i + 1) % count, tolerance) for i in range(count) if i not in occupied):
        return None
    path = []
    pos = first = min(accepted)
    while True:
        if pos in accepted:
            pos, arc = accepted[pos]
            path.append(arc)
        else:
            following = (pos + 1) % count
            path.append(Line(ring[pos], ring[following]))
            pos = following
        if pos == first:
            return tuple(path)


def _alpha_segment(reference, measured, provisional, physical, pixel, pitch, tolerance, isolated):
    # A rotated raster chord may end one scanline past its true intersection
    # with the circular side. Only search next to a single dominant flat;
    # every trial must explain the *whole* outline as two connected curves.
    edges = sorted(((abs(physical(b) - physical(a)), a, b) for a, b in _edges(provisional)), reverse=True)
    length, a, b = edges[0]
    if length < max(12 * pitch, 2.4 * edges[1][0]):
        return None
    first, last = reference.index(a), reference.index(b)
    count = len(measured)
    shifts = sorted(((u, v) for u in (-2, -1, 0, 1, 2) for v in (-2, -1, 0, 1, 2)),
                    key=lambda pair: abs(pair[0]) + abs(pair[1]))
    for u, v in shifts:
        left, right = (first + u) % count, (last + v) % count
        p, q = measured[left], measured[right]
        if max(abs(p - measured[first]), abs(q - measured[last])) > 2.5 * pitch:
            continue
        flat = measured[left:right + 1] if left < right else measured[left:] + measured[:right + 1]
        if any(_distance(x, p, q) > min(tolerance, .5 * pitch) for x in flat):
            continue
        curved = measured[right:left + 1] if right < left else measured[right:] + measured[:left + 1]
        fitted = _arc(curved, pitch, tolerance)
        if fitted and abs(fitted[2]) > math.pi and isolated(fitted[0]) and isolated(_StraightBand(p, q)):
            return (Line(reference[left], reference[right]),
                    Arc(reference[right], pixel(fitted[1]), reference[left]))
    return None


def _alpha_mixed(boundary, source, ring, sx, sy, physical, pixel, pitch, tolerance, isolated):
    # This additional fitting pass is ring-local. Keep the existing sketch
    # representation if a highly detailed contour exceeds its analysis budget.
    if len(boundary.outline) > 16000:
        return None
    from .image_trace import _simplify
    provisional, = _simplify((boundary.outline,), sx, sy, tolerance, False)
    measured_points = tuple(map(physical, boundary.outline))
    proposal = _mixed(measured_points, provisional, physical, pixel, pitch, tolerance, isolated)
    if not proposal:
        return _alpha_segment(boundary.outline, measured_points, provisional, physical, pixel,
                              pitch, tolerance, isolated)
    if len(proposal) == 2 and sum(isinstance(p, Line) for p in proposal) == 1:
        # A circular segment is one complete, certified profile. _mixed has
        # tested the arc and its two meetings with the chord. Independently
        # verify the chord against the measured boundary and other profiles.
        line = next(p for p in proposal if isinstance(p, Line))
        start, end = boundary.outline.index(line.start), boundary.outline.index(line.end)
        portion = measured_points[start:end + 1] if start < end else measured_points[start:] + measured_points[:end + 1]
        a, b = physical(line.start), physical(line.end)
        if all(_distance(p, a, b) <= tolerance for p in portion) and isolated(_StraightBand(a, b)):
            return proposal
    measured = _MeasuredRing(source, ring, boundary.crossings, physical)
    return _splice_alpha_arcs(proposal, measured, source, ring, physical, pixel, pitch, tolerance, isolated)


def _index(boxes, indices):
    """Balanced bounding-box tree for clearance checks on crowded sheets."""
    left = min(boxes[i][0] for i in indices)
    top = min(boxes[i][1] for i in indices)
    right = max(boxes[i][2] for i in indices)
    bottom = max(boxes[i][3] for i in indices)
    bounds = left, top, right, bottom
    if len(indices) <= 12:
        return bounds, indices, ()
    axis = 0 if right - left >= bottom - top else 1
    indices = sorted(indices, key=lambda i: boxes[i][axis] + boxes[i][axis + 2])
    half = len(indices) // 2
    return bounds, (), (_index(boxes, indices[:half]), _index(boxes, indices[half:]))


def _nearby(node, band, padding):
    bounds, indices, children = node
    if band.near(bounds, padding):
        yield from indices
        for child in children:
            yield from _nearby(child, band, padding)


def recognize(analysis, result, sx, sy, tolerance, circles, arcs, ellipses=False):
    """Return typed, closed paths in surviving ring order; retain exact fallback."""
    if not (circles or arcs or ellipses) or tolerance <= 0 or not result.rings:
        return result

    def physical(p):
        return complex(p[0] * sx, p[1] * sy)

    def pixel(p):
        return p.real / sx, p.imag / sy

    # Simplification preserves vertex order, including when a group's area
    # filter omits that group and all its holes. Do not match on shared points.
    raw_rings, source_rings = [], []
    for group in analysis.components:
        for original in group:
            if len(raw_rings) == len(result.rings):
                break
            it = iter(original)
            if all(p in it for p in result.rings[len(raw_rings)]):
                raw_rings.append(tuple(map(physical, original)))
                source_rings.append(original)
    if len(raw_rings) != len(result.rings):
        return result

    pitch = min(sx, sy)
    boxes = list(map(_bounds, raw_rings))
    paths = []
    index = None
    for i, (raw, ring) in enumerate(zip(raw_rings, result.rings)):
        def isolated(band, alpha_shift=0.):
            # Two fitted boundaries may each move by the tolerance. Keep a
            # corridor around each unchanged raw and simplified neighbour.
            nonlocal index
            if index is None:
                index = _index(boxes, range(len(boxes)))
            travel = getattr(band, 'error_bound', tolerance) + alpha_shift
            # Every alpha crossing stays within half a pixel of its original
            # edge midpoint. In each dual cell both boundary paths can be
            # paired within the half-diagonal. Account for both fitted rings
            # against the legacy mask, even when both alpha outlines move.
            raw_clearance = travel + tolerance + alpha_shift
            baseline_clearance = travel if hasattr(band, 'error_bound') else raw_clearance
            for j in _nearby(index, band, raw_clearance):
                if i == j or not band.near(boxes[j], raw_clearance):
                    continue
                if not band.clear(_edges(raw_rings[j]), raw_clearance):
                    return False
                baseline = tuple(map(physical, result.rings[j]))
                if not band.clear(_edges(baseline), baseline_clearance):
                    return False
            return True

        path = None
        if len(raw) >= 16 and len(ring) > 4:
            source = source_rings[i]
            boundary = analysis.alpha_measurements(source)
            reference = tuple(map(physical, boundary.outline)) if boundary else raw
            shift = math.hypot(sx, sy) / 2 if boundary else 0.

            def reference_isolated(band):
                return isolated(band, shift)

            circle = _circle(reference, _bounds(reference) if boundary else boxes[i], pitch, tolerance)
            if circle:
                if circles and reference_isolated(circle):
                    path = (Circle(pixel(circle.first), circle.radius),)
            elif ellipses:
                oval = fit_ellipse(reference, pitch, tolerance)
                if oval and reference_isolated(oval):
                    path = (Ellipse(pixel(oval.center), pixel(oval.center + oval.major * oval.axis),
                                    pixel(oval.center + oval.minor * 1j * oval.axis)),)
            if not circle and not path and arcs:
                if boundary:
                    capsule = _alpha_capsule(reference, pixel, pitch, tolerance)
                    if capsule and reference_isolated(capsule[0]):
                        path = capsule[1]
                    elif not capsule:
                        path = _alpha_mixed(boundary, source, ring, sx, sy, physical, pixel,
                                            pitch, tolerance, reference_isolated)
                else:
                    capsule = _capsule(raw, pixel, pitch, tolerance)
                    if capsule and isolated(capsule[0]):
                        path = capsule[1]
                    elif not capsule:
                        path = _mixed(raw, ring, physical, pixel, pitch, tolerance, isolated,
                                      recover_joins=not analysis.alpha_field)
        paths.append(path)
    if not any(paths):
        return result
    complete = tuple(path or tuple(Line(a, b) for a, b in _edges(ring))
                     for path, ring in zip(paths, result.rings))
    return replace(result, paths=complete, sx=sx, sy=sy, tolerance_mm=tolerance)
