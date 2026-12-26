"""Associate unmarked source colours with labelled keys before applying role styles."""

from appearance import prop
from originals import coded, declared, encoding, frame_label, paint_values, translate
from relations import SHAPES, _legend_label
from svgkit import check, tag, textof


def _visible(ix, e, role, paint):
    """Ignore SVG's default black fill, invisible paint and open line interiors."""
    line = role == "route" or tag(e) in {"line", "polyline"}
    channels = ("stroke",) if line else ("fill", "stroke")
    return {
        k: paint[k]
        for k in channels
        if paint[k] != "none"
        and not (len(paint[k]) == 9 and paint[k].endswith("00"))
        and float(paint[k + "-opacity"]) > 0
        and any(
            prop(a, k) not in (None, "inherit", "unset")
            for a in (e, *ix.ancestors(e))
        )
    }


def _reuse(ix, roles, ident, terms, mode, rules):
    """An extension without a key needs a prior match on role, stage and full paint."""
    keys = [r["state"] for r in rules if r["role"] == "legend-art" and r.get("label")]
    known = [r for r in rules if r["role"] in {"frame", "route"} and r["state"] in keys]
    if not known:
        return
    for e, role in roles.items():
        if role not in {"frame", "route"} or coded(ix, e):
            continue
        stage = "*"
        if role == "frame":
            ref = frame_label(ix, roles, e)
            stage = declared(ix, e) or (
                ref and translate(ref[1], terms, "label", ident, mode).strip()
            )
        choices = [r for r in known if r["role"] == role and r["stage"] == stage]
        if choices:
            paint = paint_values(ix, e)
            matches = [r for r in choices if r["paint"] == paint]
            check(len(matches) <= 1, f"{ident} {ix.key(e)}: ambiguous prior legend colour")
            if matches:
                ix.legend_states[e] = matches[0]["state"]


def bind(ix, roles, ident, terms, guide, profile):
    # Keep these facts on the working index, never add fabricated data-* attributes.
    ix.legend_states = {}
    mode = guide.get("term_mode", "exact")
    rules = []
    if profile and guide.get("_reuse_palette"):
        rules = profile["protected_paint"]["rules"]
    keys, states, channels, signatures = {}, {}, {}, {}
    for e, role in roles.items():
        if role != "legend-art" or tag(e) not in SHAPES:
            continue
        label = _legend_label(ix, e, roles)
        if label is None:
            continue
        name = translate(textof(label), terms, "legend", str(ident), mode)
        if not name.strip():
            continue
        keys[e] = name
        paint = paint_values(ix, e)
        swatch = _visible(ix, e, role, paint)
        signatures.setdefault(frozenset(swatch.items()), set()).add(name)
        for k, colour in swatch.items():
            channels.setdefault((k, colour), set()).add(name)
        if coded(ix, e):
            states[name] = encoding(ix, e)["state"]
        for r in rules:
            if r["role"] == "legend-art" and r.get("label") == name:
                check(
                    r["paint"] == paint and states.setdefault(name, r["state"]) == r["state"],
                    f"{ident}: changed colour or state for legend {name!r}",
                )
    if not keys:
        _reuse(ix, roles, ident, terms, mode, rules)
        return

    # A shared outline is not a second state. Only distinguishing channels vote.
    targets = {}
    for e, role in roles.items():
        if role not in {"frame", "route"}:
            continue
        paint = paint_values(ix, e)
        ink = _visible(ix, e, role, paint)
        votes = set()
        for k, colour in ink.items():
            options = channels.get((k, colour), set())
            if role == "route" and not options:
                options = channels.get(("fill", colour), set())
            if len(options) == 1:
                votes.update(options)
        check(len(votes) <= 1, f"{ident} {ix.key(e)}: conflicting legend colours")
        if not votes:
            check(
                coded(ix, e) or not any(
                    signature and len(labels) > 1 and signature <= ink.items()
                    for signature, labels in signatures.items()
                ),
                f"{ident} {ix.key(e)}: ambiguous legend colour, confirm the state",
            )
            continue
        name = votes.pop()
        if coded(ix, e):
            explicit = encoding(ix, e)["state"]
            check(
                states.setdefault(name, explicit) == explicit,
                f"{ident} {ix.key(e)}: conflicting states for legend {name!r}",
            )
        else:
            targets[e] = name
    # Include unused keys. Otherwise a page with one observed state could attach
    # the second key to the first state's shared outline, corrupting the profile.
    for e, name in {**keys, **targets}.items():
        if not coded(ix, e):
            ix.legend_states[e] = states.get(name, {"legend-label": name})


def confirmed_transition(profile, stage, enc):
    """Require either an observed frame or an exact swap between two prior keys."""
    rules = profile["protected_paint"]["rules"]
    keys = {
        r["label"]: r["paint"] for r in rules
        if r["role"] == "legend-art" and r.get("label")
        and r["state"] == {"legend-label": r["label"]}
    }
    frames = [r for r in rules if r["role"] == "frame"]
    previous = [r for r in frames if r["stage"] == stage]
    target = keys.get(enc["state"]["legend-label"])
    if not target or not previous or any(
        r["state"].get("legend-label") not in keys for r in previous
    ):
        return False
    seen = [r["paint"] for r in frames if r["state"] == enc["state"]]
    if seen:
        return enc["paint"] in seen
    # If every historical frame showed only one state, carry over all other
    # channels verbatim. A different border, alpha or dash still needs review.
    for before in previous:
        source = keys[before["state"]["legend-label"]]
        expected = dict(before["paint"])
        for k in ("fill", "stroke"):
            if expected[k] == source[k] and "none" not in (source[k], target[k]):
                expected[k] = target[k]
        if expected != before["paint"] and enc["paint"] == expected:
            return True
    return False
