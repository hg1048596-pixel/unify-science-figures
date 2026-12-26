"""Suppress coincident stems and protruding butt caps without moving vertices."""
from __future__ import annotations

import math
import re
from decimal import Decimal
from appearance import NUMBER, prop
from originals import coded, layout, marker_refs, protected_tip, STRUCT
from svgkit import check, declarations, tag
from svgroute import route_segments

MARK = 'data-shared-stem'
DASH = 'stroke-dasharray'


def stem(ix, e):
    if tag(e) not in ('path', 'polyline') or not e.get('data-from'):
        return
    if coded(ix, e) or e.get('pathLength') or not e.get('data-to'):
        return
    chain = list(ix.ancestors(e))
    if not chain or any(tag(a) in STRUCT or a.get('data-asset-id') for a in chain):
        return
    ink = prop(e, 'stroke')
    if not ink or ink == 'none' or prop(e, 'fill') != 'none':
        return
    for a in [e, *chain]:
        if any(prop(a,k) not in (None, default) for k, default in (
                ('opacity','1'),('stroke-opacity','1'),('stroke-linecap','butt'),
                ('marker-start','none'),('marker-mid','none'),('stroke-dashoffset','0'),
                ('clip-path','none'), ('mask','none'), ('filter','none'))):
            return
        if prop(a, DASH) is not None:
            return
    seq = route_segments(e)
    if len(seq)<3 or any(c[0]!='L' for c in seq[1:]):
        return
    points=[s[1:] for s in seq]
    lengths=[]
    for (a,b),(x,y) in zip(points, points[1:]):
        if (a==x) == (b==y):
            return
        lengths.append(abs(x-a)+abs(y-b))
    if sum(lengths)>Decimal('1000000') or min(lengths)<Decimal('0.001'):
        return
    key=(chain[0],prop(e,'transform'),prop(e,'vector-effect'),e.get('data-from'),
         ink,prop(e,'stroke-width'),tuple(points[:2]))
    return key, lengths


def _forks(ix, roles):
    by_stem={}
    for e in ix.nodes:
        if roles.get(e)!='route':
            continue
        data=stem(ix,e)
        if not data:
            continue
        key, lengths=data
        first=by_stem.setdefault(key, e)
        if first is e or first.get('data-to') == e.get('data-to'):
            continue
        # A dash of zero length with butt caps leaves no starting dot.
        # The next gap spans exactly one coincident segment. No path shortening.
        yield e, (lengths[0], sum(lengths))


def _number(s):
    if not s or len(s) > 32 or not NUMBER.fullmatch(s):
        raise ValueError("expected a local unit")
    value = Decimal(s)
    if not -16 <= value.as_tuple().exponent <= 8 or abs(value) > 1000000:
        raise ValueError("unsupported scale")
    return value


def _plain(chain):
    # The exporter freezes CSS onto elements. Do not infer geometry through
    # transforms, pathLength, non-scaling strokes, clipping or paint effects.
    defaults = {
        'opacity': '1', 'stroke-opacity': '1', 'fill-opacity': '1',
        'marker': 'none', 'marker-start': 'none', 'marker-mid': 'none',
        'stroke-linecap': 'butt', 'stroke-dashoffset': '0', 'mask': 'none',
        'clip-path': 'none', 'filter': 'none', 'vector-effect': 'none',
        'transform': 'none', 'visibility': 'visible', 'display': 'inline',
        'mix-blend-mode': 'normal', 'paint-order': 'normal',
    }
    allowed = defaults.keys() | {
        'fill', 'stroke', 'stroke-width', 'marker-end', 'stroke-linejoin',
        'stroke-miterlimit', 'color', 'font-family', 'font-size', 'font-weight',
    }
    for obj in chain:
        if ('pathLength' in obj.attrib or obj.get('data-asset-id')
                or prop(obj, DASH) is not None):
            return False
        css = declarations(obj.get('style', ''))
        if any(k not in allowed or '!' in v for k, v in css):
            return False
        if any(prop(obj, k, default) != default for k, default in defaults.items()):
            return False
    return True


def _inherited(chain, key, fallback):
    return next((prop(a, key) for a in chain if prop(a, key) is not None), fallback)


def _triangle(ix, marker, ink):
    """Return the painted length of a single opaque, centered 1:1 triangle."""
    if (tag(marker) != 'marker' or len(marker) != 1
            or marker.get('markerUnits') != 'userSpaceOnUse'
            or marker.get('orient') != 'auto'):
        return
    part = marker[0]
    if tag(part) not in ('path', 'polygon') or len(part):
        return
    chain = [part, *ix.ancestors(part)]
    if (coded(ix, part) or protected_tip(ix, part) or not _plain(chain)
            or _inherited(chain, 'stroke', 'none') != 'none'
            or _inherited(chain, 'fill', 'black').lower() != ink
            or marker_refs(ix, part)):
        return
    size = _number(marker.get('markerWidth'))
    if size <= 0 or size != _number(marker.get('markerHeight')):
        return
    x, y, w, h = map(_number, re.split(r'\s*,\s*|\s+', marker.get('viewBox', '').strip()))
    if (x or y or w <= 0 or w != h or _number(marker.get('refX')) != w
            or _number(marker.get('refY')) != h / 2):
        return
    if route_segments(part) == (('M', 0, 0), ('L', w, h / 2), ('L', 0, h), ('Z', 0, 0)):
        return size


def _quad_length(seq, width, span):
    """A single regular quadratic only. Bound its speed integral and end curvature."""
    _, x, y = seq[0]
    _, a, b, c, d = seq[1]
    u = complex(float(a-x), float(b-y))
    v = complex(float(c-a), float(d-b))
    w, h = float(width), float(span)
    # Exclude reversals, tight bends near the tip and poorly scaled geometry.
    if (min(abs(u), abs(v)) < max(h, 8*w) or abs(u)+abs(v)>10000
            or (u.conjugate()*v).real < 0 or w < 1 or 3.6*w > h):
        return
    # Since dot(u,v) >= 0, longitudinal speed at backward parameter t
    # is at least 2(1-t)|v|. Thus for t <= 1/4 speed is >= 1.5|v|.
    # This interval covers >= 3w of arc. The last 1.8w uses t <= 1.2w/|v|.
    # Bound distance from the tangent by the quadratic remainder |u-v| t^2.
    if abs(u-v)*(1.2*w/abs(v))**2 > 0.18*w:
        return
    # Speed is a convex norm of an affine function. Midpoint and trapezoid
    # sums bound the true length without trusting a renderer's approximation.
    for n in (64, 256, 1024):
        step = (v-u)/n
        lo = 2*math.fsum(abs(u+(i+.5)*step) for i in range(n))/n
        hi = (abs(u)+abs(v)+2*math.fsum(abs(u+i*step) for i in range(1,n)))/n
        if hi-lo < .01*w:
            return Decimal(str((lo+hi)/2)), width*Decimal('1.6'), width, span


def _tip(ix, e):
    if tag(e) not in ('line', 'path', 'polyline') or coded(ix, e):
        return
    refs = marker_refs(ix, e)
    if set(refs) != {'end'}:
        return
    chain = [e, *ix.ancestors(e)]
    if any(tag(a) in STRUCT for a in chain) or not _plain(chain):
        return
    ink = _inherited(chain, 'stroke', 'none').lower()
    if not re.fullmatch(r'#[\da-f]{3}(?:[\da-f]{3})?|black|white|red|green|blue', ink):
        return
    width = _number(_inherited(chain, 'stroke-width', '1').removesuffix('px'))
    span = _triangle(ix, ix.by_id(refs['end']), ink)
    # At distance t behind this tip the triangle is t wide. A 25% margin
    # covers both corners; retain at least half the head's length as overlap.
    gap = width * Decimal('1.25')
    if not span or width < Decimal('0.01') or 2 * gap > span:
        return
    seq = route_segments(e)
    if len(seq) < 2 or (len(seq) > 2 and _inherited(chain, 'fill', 'black') != 'none'):
        return
    if len(seq) == 2 and seq[1][0] == 'Q':
        if _inherited(chain, 'fill', 'black') == 'none':
            return _quad_length(seq, width, span)
        return
    lengths = []
    for (_, a, b), (cmd, *point) in zip(seq, seq[1:]):
        if cmd != 'L':
            return
        dx, dy = abs(point[0] - a), abs(point[1] - b)
        if dx and dy and len(seq) != 2:
            return
        lengths.append((dx * dx + dy * dy).sqrt() if dx and dy else dx + dy)
    if (min(lengths) < Decimal('0.001') or sum(lengths) > 1000000
            or lengths[-1] < span):
        return
    return sum(lengths), gap, width, span


def _plan(ix, roles, audit=None):
    forks = dict(_forks(ix, roles))
    for e in ix.nodes:
        if roles.get(e) != 'route':
            continue
        try:
            tip = _tip(ix, e)
        except (ValueError, ArithmeticError):
            tip = None  # Optional refinement only for provable local geometry.
        if e not in forks and not tip:
            continue
        start, length = forks.get(e, (0, 0))
        parts = [Decimal(0), start] if start else []
        if tip:
            total, gap, width, span = tip
            parts.extend([round(total - start - gap, 9).normalize(), (gap + 1).normalize()])
            kind = 'fork-tip' if start else 'tip'
            if audit is not None and e in audit:
                _check_tail(e, audit[e][1], width, span)
        else:
            parts.extend([length + 1, Decimal(1)])
            kind = 'fork'
        yield e, (kind, ' '.join(format(v, 'f') for v in parts))


def _check_tail(e, dashes, width, span):
    """Check the actual stroke cutoff independently of the dash generator."""
    seq = route_segments(e)
    if len(seq) == 2 and seq[1][0] == 'Q':
        # Independent chord sum, using local differences to avoid cancellation.
        _, a, b, x, y = seq[1]
        ax, ay = float(a-seq[0][1]), float(b-seq[0][2])
        dx, dy = float(x-a)-ax, float(y-b)-ay
        n = 2048
        lengths = [math.fsum(math.hypot(2*ax+dx*(2*i+1)/n, 2*ay+dy*(2*i+1)/n)
                             for i in range(n))/n]
    else:
        lengths = [math.hypot(x - a, y - b) for (_, a, b), (_, x, y) in zip(seq, seq[1:])]
    parts = list(map(float, dashes.split()))
    check(len(parts) in (2, 4) and all(math.isfinite(v) and v >= 0 for v in parts),
          'invalid tip dashes')
    total = math.fsum(lengths)
    tail = total - math.fsum(parts[:-1])
    check(float(width) < tail <= min(float(span), lengths[-1]) / 2 + 1e-8
          and math.fsum(parts) > total, 'uncovered or excessive tip gap')


def schedule(ix, roles):
    for e, (_, dashes) in _plan(ix, roles):
        yield e, dashes


def apply_shared(ix,roles):
    check(not any(MARK in e.attrib for e in ix.nodes), 'reserved stem attribute in source')
    for e,(kind,dashes) in list(_plan(ix,roles)):
        e.set(MARK,kind)
        e.set(DASH,dashes)


def verify_shared(ix, guide):
    roles=layout(ix,guide)
    actual={}
    for e in ix.nodes:
        if MARK not in e.attrib:
            continue
        check(e.get(MARK) in {'fork', 'tip', 'fork-tip'} and DASH in e.attrib
              and prop(e,DASH)==e.get(DASH),
              'unexpected stem override')
        actual[e]=(e.get(MARK), e.get(DASH))
    saved = {e: e.attrib for e in actual}
    try:
        for e, attributes in saved.items():
            e.attrib = {k: v for k, v in attributes.items() if k not in (MARK, DASH)}
        expected=dict(_plan(ix,roles,actual))
        check(actual==expected,'shared stroke missing, modified, or not supported by visible peers')
    finally:
        for e, attributes in saved.items():
            e.attrib = attributes

