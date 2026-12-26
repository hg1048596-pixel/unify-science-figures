"""Inspect actual raster contribution, including each arrowhead separately from its shaft."""

from __future__ import annotations

import copy

from appearance import prop
from originals import STRUCT, encoding, layout, tree
from preview import Image, pixels, png_check, render, render_size
from svgkit import check, declarations, dimensions, element, tag, textof, xml


def flatten(image):
    white = Image.new("RGB", image.size, "white")
    white.paste(image, mask=image.getchannel("A"))
    return white


def difference(left, right):
    from PIL import ImageChops

    channels = ImageChops.difference(left, right).split()
    return ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])


def luminance(rgb):
    def channel(v):
        x = v / 255
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4

    return sum(channel(x) * w for w, x in zip((0.2126, 0.7152, 0.0722), rgb))


def contrast(visible, background, diff, bbox):
    a, b, _c, _d = bbox
    region = diff.crop(bbox)
    # Estimate local foreground/background contrast from fully covered pixels.
    peak = region.getextrema()[1]
    coords = [
        (i % region.width + a, i // region.width + b)
        for i, v in enumerate(
            region.get_flattened_data()
            if hasattr(region, "get_flattened_data")
            else region.getdata()
        )
        if v >= max(1, peak * 0.85)
    ]
    ratios = []
    for xy in coords[:: max(1, len(coords) // 150)]:
        x, y = sorted(
            (luminance(visible.getpixel(xy)), luminance(background.getpixel(xy)))
        )
        ratios.append((y + 0.05) / (x + 0.05))
    return round(sorted(ratios)[len(ratios) // 2], 2) if ratios else 1


def verify_pixels(svg, png, engine="auto", *, guide=None, style=None):
    check(Image is not None, "real preview checks require Pillow")
    guide = guide or {}
    style = style or {}
    ix = tree(svg)
    root = ix.root
    roles = layout(ix, guide)
    settings = guide.get("preview", style.get("preview", {"scale": 2}))
    if not isinstance(settings, dict):
        settings = {"scale": 2}
    size = render_size(root, settings)
    bitmap, renderer = render(svg, size, engine)
    if png is not None:
        png_check(png, size)
        if bitmap != png:
            check(
                pixels(bitmap).tobytes() == pixels(png).tobytes(),
                "PNG differs from rendering final SVG",
            )
    from printcheck import exported
    imprint = exported(ix, roles, flatten(pixels(png or bitmap)), svg, png or bitmap)
    # Render at display scale for visibility, independent of high-resolution exports.
    w, h = dimensions(root)
    scale = min(1.5, 1900 / max(w, h))
    probe = [max(1, round(w * scale)), max(1, round(h * scale))]
    # A padded parent exposes overflow without changing this SVG's viewport.
    # Changing its own viewBox would move percentage coordinates and realign letterboxing.
    pad = max(32, min(160, round(0.16 * max(probe))))
    outer_size = [n + 2 * pad for n in probe]
    root.set("width", str(probe[0]))
    root.set("height", str(probe[1]))
    root.set("x", str(pad))
    root.set("y", str(pad))
    root.set("overflow", "visible")
    root.set(
        "style", ((root.get("style") or "") + ";overflow:visible !important").strip(";")
    )

    def expanded(node):
        sheet = element(
            "svg", {"width": str(outer_size[0]), "height": str(outer_size[1])}
        )
        sheet.append(node)
        return pixels(render(xml(sheet), outer_size, renderer, allow_blank=True)[0])

    def render_chart():
        return flatten(expanded(root))

    rendered = render_chart()

    def change(e, k, v):
        old = e.get("style")
        try:
            e.set("style", ((old or "") + ";" + k + ":" + v + " !important").strip(";"))
            return render_chart()
        finally:
            if old is None:
                e.attrib.pop("style", None)
            else:
                e.set("style", old)

    def isolated(e):
        # Recreate typography on a transparent field, with its actual transform
        # but without any occluders. A surviving first word cannot prove a whole label.
        group = copy.deepcopy(e)
        for parent in ix.ancestors(e):
            holder = copy.copy(parent)
            holder[:] = [group]
            holder.text = None
            holder.tail = None
            holder.attrib = dict(parent.attrib)
            group = holder
        for node in group.iter():
            for key in (
                "clip-path",
                "mask",
                "opacity",
                "display",
                "visibility",
                "filter",
            ):
                node.attrib.pop(key, None)
            decl = [
                (k, v)
                for k, v in declarations(node.get("style", ""))
                if k
                not in {
                    "clip-path",
                    "mask",
                    "opacity",
                    "display",
                    "visibility",
                    "filter",
                }
            ]
            if decl:
                node.set("style", ";".join(f"{k}:{v}" for k, v in decl))
            else:
                node.attrib.pop("style", None)
        for child in root:
            if tag(child) == "defs":
                group.insert(0, copy.deepcopy(child))
        return expanded(group).getchannel("A")

    def uncovered(e, attr="display", endpoints=()):
        # The expected footprint is the same composition immediately after e is
        # painted. Pixels identical to the underlying paper carry no evidence.
        saved = []
        try:
            current = e
            for parent in ix.ancestors(e):
                following = list(parent)[list(parent).index(current) + 1 :]
                for later in following:
                    if (
                        tag(later) in STRUCT
                        or tag(later) == "style"
                        or later.get("id") in endpoints
                    ):
                        continue
                    saved.append((later, later.get("style")))
                    later.set("style", "display:none !important")
                current = parent
            top = render_chart()
            without = change(e, attr, "none")
            return difference(top, without)
        finally:
            for obj, style0 in saved:
                if style0 is None:
                    obj.attrib.pop("style", None)
                else:
                    obj.set("style", style0)

    def arrow_component(e, part, attr):
        # Branches may share the same terminal arrow or diverge from the same
        # short stem. Isolate only peers with the same endpoint and encoding.
        # All non-route occluders stay in the visible comparison.
        keys = {
            "marker-start": ("data-from",),
            "marker-end": ("data-to",),
            "shaft": ("data-from", "data-to"),
        }.get(part, ())
        peers = []
        try:
            for peer, role in roles.items():
                if role != "route" or peer is e:
                    continue
                if not any(e.get(k) and peer.get(k) == e.get(k) for k in keys):
                    continue
                if encoding(ix, e) != encoding(ix, peer) or any(
                    prop(e, k) != prop(peer, k)
                    and not (k == "stroke-dasharray" and (e.get("data-shared-stem") or peer.get("data-shared-stem")))
                    for k in (
                        "stroke",
                        "stroke-width",
                        "marker-start",
                        "marker-end",
                        "stroke-dasharray",
                    )
                ):
                    continue
                if all(
                    e.get(k) == peer.get(k)
                    for k in (
                        "data-from",
                        "data-to",
                        "d",
                        "points",
                        "x1",
                        "x2",
                        "y1",
                        "y2",
                    )
                ):
                    continue
                peers.append((peer, peer.get("style")))
                peer.set("style", "display:none !important")
            visible = render_chart() if peers else rendered
            other = change(e, attr, "none")
            ends = (
                {e.get(k, "").lstrip("#") for k in ("data-from", "data-to")}
                if part == "shaft"
                else set()
            )
            expected = uncovered(e, attr, ends)
            return visible, other, expected, [ix.key(o) for o, _ in peers]
        finally:
            for peer, style0 in peers:
                if style0 is None:
                    peer.attrib.pop("style", None)
                else:
                    peer.set("style", style0)

    notes = []
    ink = []
    for e in ix.nodes:
        if any(tag(p) in STRUCT or p.get("data-asset-id") for p in ix.ancestors(e)):
            continue
        is_text = tag(e) == "text" and textof(e).strip()
        kind = (
            "label"
            if is_text
            else "master"
            if e.get("data-asset-id")
            else "shaft"
            if roles[e] == "route"
            else None
        )
        if not kind:
            continue
        ref = ix.key(e)
        if is_text:
            ref += " " + textof(e).strip()[:68]
        checks = [(kind, "display")]
        if kind == "shaft":
            # A path and its arrowheads can occupy overlapping pixels. Removing
            # the stroke alone must leave visible evidence beyond the markers.
            if (
                any(
                    prop(e, k) not in (None, "none")
                    for k in ("marker-start", "marker-mid", "marker-end")
                )
                or prop(e, "stroke", "none") != "none"
            ):
                checks[0] = ("shaft", "stroke")
            checks.extend(
                (k, k)
                for k in ("marker-start", "marker-mid", "marker-end")
                if prop(e, k) and prop(e, k) != "none"
            )
        for part, attr in checks:
            if kind == "shaft":
                visible, other, raw, peers = arrow_component(e, part, attr)
            else:
                visible, other = rendered, change(e, attr, "none")
            diff = difference(visible, other)
            mask = diff.point(lambda v: 255 if v >= 5 else 0)
            b = mask.getbbox()
            check(
                b and mask.histogram()[255] >= 2, f"{ref} {part} invisible or occluded"
            )
            box = [x - pad for x in b]
            clipped = box[0] < 0 or box[1] < 0 or box[2] > probe[0] or box[3] > probe[1]
            check(not clipped, f"{ref} {part} clipped outside display {box} vs {probe}")
            score = contrast(visible, other, diff, b)
            if (
                kind == "label"
                and prop(e, "paint-order", "").startswith("stroke")
                and prop(e, "stroke", "none") != "none"
            ):
                underlay = change(e, "fill", "none")
                letter_diff = difference(rendered, underlay)
                letter_bounds = letter_diff.getbbox()
                check(letter_bounds, f"{ref} no readable lettering on its backing")
                score = contrast(rendered, underlay, letter_diff, letter_bounds)
                from PIL import ImageChops

                mask = ImageChops.lighter(
                    mask, letter_diff.point(lambda v: 255 if v >= 5 else 0)
                )
            rec = {
                "element": ref,
                "part": part,
                "box": [round(x / scale, 2) for x in box],
                "contrast": score,
                "changed": mask.histogram()[255],
            }
            check(
                score >= (2.6 if kind == "label" else 1.26),
                f"{ref} {part} weak contrast {score}",
            )
            if kind == "shaft":
                from PIL import ImageChops

                # Intentional overlap with the named end nodes is normal for a
                # shaft. The head itself must stay recognizable even against nodes.
                if peers:
                    rec["shared_routes"] = peers
                center = raw.point(lambda v: 255 if v >= 12 else 0)
                expected = center.histogram()[255]
                lost = ImageChops.subtract(raw, diff).point(
                    lambda v: 255 if v >= 10 else 0
                )
                missing = ImageChops.multiply(center, lost).histogram()[255]
                fraction = 0.32 if part == "shaft" else 0.17
                check(
                    expected >= 2 and missing <= max(1, fraction * expected),
                    f"{ref} {part} occluded: {missing} of {expected} significant pixels lost",
                )
                rec["visible_fraction"] = round(1 - missing / expected, 5)
            if kind == "master":
                from PIL import ImageChops

                raw = uncovered(e)
                # Compare per-pixel magnitude as well as support. A translucent
                # cover can leave an icon detectable while obscuring its content.
                strong = raw.point(lambda v: 255 if v >= 18 else 0)
                count = strong.histogram()[255]
                lost = ImageChops.subtract(raw, diff).point(
                    lambda v: 255 if v >= 15 else 0
                )
                missing = ImageChops.multiply(strong, lost).histogram()[255]
                check(
                    count > 0 and missing <= max(3, 0.025 * count),
                    f"{ref} master partially occluded: {missing} of {count} significant pixels lost",
                )
                rec["visible_fraction"] = round(1 - missing / count, 5)
            if kind == "label":
                from PIL import ImageChops

                full = isolated(e).point(lambda v: 255 if v >= 80 else 0)
                expected = full.histogram()[255]
                missing = ImageChops.subtract(full, mask).histogram()[255]
                check(
                    expected > 0 and missing <= max(2, 0.012 * expected),
                    f"{ref} partially hidden: {missing} of {expected} foreground pixels missing",
                )
                rec["visible_fraction"] = round(1 - missing / expected, 5)
                for prev, area, layer in ink:
                    if (
                        b[0] < area[2]
                        and b[2] > area[0]
                        and b[1] < area[3]
                        and b[3] > area[1]
                    ):
                        overlap = ImageChops.multiply(mask, layer).histogram()[255]
                        if overlap >= 3:
                            raise ValueError(f"text collision {ref} and {prev}")
                ink.append((ref, b, mask))
            notes.append(rec)
    check(notes, "no labels, routes, or referenced assets observed")
    return {"renderer": renderer, "size": size, "measurements": notes, "print": imprint}
