"""Static connector geometry. Keep subpaths, curve controls, arc flags and vertex order."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, localcontext

from appearance import NUMBER, prop
from svgkit import check, length, tag

_ARITY = {
    "M": 2,
    "L": 2,
    "H": 1,
    "V": 1,
    "C": 6,
    "S": 4,
    "Q": 4,
    "T": 2,
    "A": 7,
    "Z": 0,
}
_SPACE = re.compile(r"[ \t\r\n]*")


def canonical_d(d):
    """Absolute commands with exact arithmetic, without flattening curves or merging vertices."""
    check(isinstance(d, str) and len(d) <= 1000000, "missing or excessive route path")
    i = 0
    commands = []
    cmd = None
    x = y = Decimal(0)
    initial = None
    # Bounds prevent untrusted exponent strings from causing expensive decimal expansion.
    with localcontext() as ctx:
        ctx.prec = 160
        while True:
            i = _SPACE.match(d, i).end()
            if i >= len(d):
                break
            explicit = d[i].upper() in _ARITY
            if explicit:
                cmd = d[i]
                i += 1
            check(cmd, "expected route command")
            kind = cmd.upper()
            check(commands or kind == "M", "route must start with M")
            if kind == "Z":
                x, y = initial
                commands.append(("Z", x, y))
                cmd = None
                continue
            vals = []
            for j in range(_ARITY[kind]):
                i = _SPACE.match(d, i).end()
                if (j or not explicit) and d[i : i + 1] == ",":
                    i = _SPACE.match(d, i + 1).end()
                if kind == "A" and j in (3, 4):
                    check(i < len(d) and d[i] in "01", "invalid route arc flag")
                    token = d[i]
                    i += 1
                else:
                    m = NUMBER.match(d, i)
                    check(m, "missing route coordinates")
                    token = m[0]
                    i = m.end()
                try:
                    number = Decimal(token)
                except InvalidOperation as exc:
                    raise ValueError("invalid route number") from exc
                check(
                    len(token) <= 48
                    and -60 <= number.as_tuple().exponent <= 40
                    and abs(number) <= 10**16,
                    "excessive route coordinate or precision",
                )
                vals.append(number)
            if cmd.islower():
                start = 5 if kind == "A" else 0
                for j in range(start, len(vals)):
                    vals[j] += y if kind == "V" or (j - start) % 2 else x
            if kind == "H":
                kind, vals = "L", [vals[0], y]
            elif kind == "V":
                kind, vals = "L", [x, vals[0]]
            elif kind in ("S", "T"):
                kind = "C" if kind == "S" else "Q"
                prev = commands[-1]
                control = (
                    [2 * x - prev[-4], 2 * y - prev[-3]] if prev[0] == kind else [x, y]
                )
                vals = control + vals
            elif kind == "A":
                check(min(vals[:2]) >= 0, "negative arc radius")
            x, y = vals[-2:]
            if kind == "M":
                initial = (x, y)
                cmd = "l" if cmd.islower() else "L"
            commands.append((kind, *vals))
    check(commands, "empty connector")
    return tuple(commands)


def route_segments(e):
    """Each record ends in local (x,y), including Z. First record of each subpath is M."""
    if tag(e) == "line":
        return tuple(
            (k, *(Decimal(str(length(prop(e, a + str(i), "0")))) for a in ("x", "y")))
            for i, k in enumerate(("M", "L"), 1)
        )
    if tag(e) in ("polygon", "polyline"):
        points = e.get("points", "")
        check(not NUMBER.sub("", points).strip(" \r\n\t,"), "invalid route point list")
        return canonical_d("M" + points + ("Z" if tag(e) == "polygon" else ""))
    check(tag(e) == "path" and prop(e, "d") == e.get("d"), "inspect connector geometry")
    return canonical_d(e.get("d"))


def geometry_policy(style, case):
    """Only a source declaration authorizes alternate connector syntax."""
    options = [
        row["geometry_equivalence"]
        for row in (style, case)
        if "geometry_equivalence" in row
    ]
    if any(v is False or v == "exact" for v in options):
        return "exact"
    if options and all(v is True or v == "path-commands" for v in options):
        return "path-commands"
    return "exact"
