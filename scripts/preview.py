"""Render the exact static SVG. Check dimensions, visibility and non-empty content."""

from __future__ import annotations

import binascii
import io
import math
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

from svgkit import (
    Index,
    check,
    dimensions,
    element,
    num,
    parse,
    tag,
    viewbox,
    without_group,
    xml,
)

try:
    from PIL import Image, ImageChops
except ImportError:
    Image = None


def pixels(data):
    if Image is None:
        return None
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        rgba = im.convert("RGBA")
        # Premultiplication ignores spurious RGB in fully transparent regions.
        return rgba.convert("RGBa").convert("RGBA")


def png_check(data, requested=None, *, allow_blank=False):
    check(data.startswith(b"\x89PNG\r\n\x1a\n"), "not PNG")
    i, chunks, raw = 8, [], []
    w = h = 0
    while i + 12 <= len(data):
        n, name = struct.unpack(">I4s", data[i : i + 8])
        block = data[i + 8 : i + 8 + n]
        check(i + n + 12 <= len(data), "truncated PNG")
        (crc,) = struct.unpack(">I", data[i + 8 + n : i + 12 + n])
        check(crc == binascii.crc32(name + block), f"bad PNG CRC for {name!r}")
        chunks.append(name)
        if name == b"IHDR":
            w, h = struct.unpack(">II", block[:8])
        if name == b"IDAT":
            raw.append(block)
        i += 12 + n
        if name == b"IEND":
            break
    check(
        chunks
        and chunks[0] == b"IHDR"
        and chunks[-1] == b"IEND"
        and i == len(data)
        and raw
        and 0 < w * h <= 40000000,
        "empty, too large or malformed PNG",
    )
    check(not requested or tuple(requested) == (w, h), f"expected PNG {requested}, got {[w, h]}")
    if Image is not None:
        im = pixels(data)
        if not allow_blank:
            check(
                im.getextrema()[3][1] > 0 and any(a != b for a, b in im.getextrema()),
                "blank or uniform PNG",
            )
    else:
        stream = zlib.decompressobj()
        block = stream.decompress(b"".join(raw), h * (w * 8 + 2) + 65536)
        check(stream.eof and len(block) >= h, "corrupt PNG stream")
    return [w, h]


def render_size(root, specification):
    w, h = dimensions(root)
    if not specification:
        specification = {"scale": 2}
    width, height = specification.get("width"), specification.get("height")
    if not (width or height):
        width = round(w * float(specification.get("scale", 2)))
    if not width:
        width = round(height * w / h)
    if not height:
        height = round(width * h / w)
    check(
        all(type(v) is int and v >= 1 for v in (width, height)) and width * height <= 40000000,
        f"invalid preview dimensions {width}×{height}",
    )
    return [width, height]


def run(cmd, data):
    proc = subprocess.run(cmd, input=data, capture_output=True, check=False, timeout=60)
    check(proc.returncode == 0, proc.stderr.decode("utf-8", "replace")[:350])
    return proc.stdout


ENGINES = ("rsvg-convert", "resvg_py", "inkscape", "cairosvg", "sharp", "magick")


def raster(svg, size, engine):
    w, h = size
    if engine == "cairosvg":
        import cairosvg

        return cairosvg.svg2png(bytestring=svg, output_width=w, output_height=h)
    if engine == "resvg_py":
        import resvg_py

        return resvg_py.svg_to_bytes(svg_string=svg.decode("utf-8"))
    if engine == "sharp":
        js = (
            "const sharp=require('sharp'); const a=require('fs').readFileSync(0);"
            "sharp(a,{density:144}).resize(+process.argv[1],+process.argv[2],{fit:'fill'})"
            ".png().toBuffer().then(x=>process.stdout.write(x)).catch(e=>{console.error(e);process.exit(1)})"
        )
        return run(["node", "-e", js, str(w), str(h)], svg)
    check(shutil.which(engine), f"{engine} not installed")
    if engine == "rsvg-convert":
        return run([engine, "-w", str(w), "-h", str(h), "-f", "png"], svg)
    if engine == "inkscape":
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "figure.svg", Path(tmp) / "preview.png"
            src.write_bytes(svg)
            run(
                [
                    engine,
                    str(src),
                    "--export-area-page",
                    "--export-type=png",
                    "--export-filename=" + str(dst),
                    "-w",
                    str(w),
                    "-h",
                    str(h),
                ],
                None,
            )
            return dst.read_bytes()
    if engine == "magick":
        return run(
            [
                engine,
                "-background",
                "none",
                "-density",
                "192",
                "svg:-",
                "-resize",
                f"{w}x{h}!",
                "png32:-",
            ],
            svg,
        )
    raise ValueError(f"unknown renderer {engine}")


def export_grid(root, size, engine):
    # One rasterization of the complete vector scene. Use more samples per
    # output pixel when the scene embeds a downscaled raster icon. Its original
    # PNG remains byte-identical in both the editable SVG and the profile.
    scale = min(4, math.isqrt(24000000 // (size[0] * size[1])))
    if scale < 2 or Image is None or not any(tag(e) == "image" for e in root.iter()):
        return raster(xml(root), size, engine)
    grid = [n * scale for n in size]
    saved = root.get("width"), root.get("height")
    try:
        root.set("width", str(grid[0]))
        root.set("height", str(grid[1]))
        buf = raster(xml(root), grid, engine)
    finally:
        root.set("width", saved[0])
        root.set("height", saved[1])
    with Image.open(io.BytesIO(buf)) as canvas:
        check(canvas.size == tuple(grid), "renderer ignored export grid")
        # Integrate alpha and colour across the same area for each output pixel.
        image = canvas.convert("RGBA").resize(tuple(size), Image.Resampling.BOX)
        sink = io.BytesIO()
        image.save(sink, format="PNG")
        return sink.getvalue()


def render(svg, size, prefer="auto", allow_blank=False, *, same_export_grid=False):
    # Fix the requested pixel grid before rasterization. Engines can otherwise
    # round a half pixel in different directions or silently ignore the height.
    root = parse(svg)
    if not root.get("viewBox"):
        root.set("viewBox", " ".join(map(num, viewbox(root))))
    root.set("width", str(size[0]))
    root.set("height", str(size[1]))
    svg = xml(root)
    check(prefer in (*ENGINES, "auto"), f"unsupported renderer {prefer}")
    errors = []
    for engine in ENGINES if prefer == "auto" else [prefer]:
        try:
            data = raster(svg, size, engine) if allow_blank and not same_export_grid else export_grid(root, size, engine)
            png_check(data, size, allow_blank=allow_blank)
            return data, engine
        except (
            ImportError,
            OSError,
            ValueError,
            TypeError,
            RuntimeError,
            subprocess.SubprocessError,
            zlib.error,
            struct.error,
        ) as exc:
            errors.append(f"{engine}: {str(exc)[:230]}")
    raise ValueError("PNG rendering failed. " + " | ".join(errors))


def slot_mask(root, ident, box, size, engine):
    """Render only the intended slot through the same nested coordinate frames."""
    ix = Index(root)
    target = ix.by_id(ident)
    chain = list(reversed(list(ix.ancestors(target))))
    canvas = parent = None
    for e in chain:
        keys = {"transform"}
        if tag(e) == "svg":
            keys.update({"viewBox", "width", "height", "x", "y", "preserveAspectRatio"})
        node = element(
            "svg" if tag(e) == "svg" else "g", {k: v for k, v in e.attrib.items() if k in keys}
        )
        if parent is None:
            canvas = node
        else:
            parent.append(node)
        parent = node
    rect = {"fill": "#00ff00", **dict(zip(("x", "y", "width", "height"), map(num, box)))}
    parent.append(element("rect", rect))
    region, _ = render(xml(canvas), size, engine, allow_blank=True)
    image = pixels(region)
    return ImageChops.subtract(image.getchannel(1), image.getchannel(0)).point(
        lambda c: 255 if c else 0
    )


def visible_groups(root, png, size, engine, ids, slots=None):
    """Counterfactual rendering catches covered, transparent and off-page artwork."""
    if Image is None:
        raise ValueError("visibility probe needs Pillow; use manual visual checks if absent")
    base = pixels(png)
    out = {}
    for ident in ids:
        alternative, _ = render(without_group(root, ident), size, engine, allow_blank=True, same_export_grid=True)
        comparison = pixels(alternative)
        diff = ImageChops.difference(base, comparison)
        combined = diff.getchannel(0)
        for channel in diff.split()[1:]:
            combined = ImageChops.lighter(combined, channel)
        mask = combined.point(lambda a: 255 if a >= 6 else 0)
        count = mask.histogram()[255]
        bounds = mask.getbbox()
        check(count and bounds, f"no visible contribution from #{ident}")
        out[ident] = {"changed_pixels": count, "bbox_xyxy": bounds}
        # Summarise the measured silhouette in a position-independent 24 x 24
        # occupancy grid. The preview itself is never resampled or modified.
        box_filter = getattr(Image, "Resampling", Image).BOX
        grid = mask.crop(bounds).resize((24, 24), box_filter)
        out[ident]["mask_24"] = (
            grid.point(lambda v: 255 if v >= 64 else 0, mode="1").tobytes().hex()
        )
        if slots and ident in slots:
            from PIL import ImageFilter

            region = slot_mask(root, ident, slots[ident], size, engine)
            check(region.getbbox(), f"slot outside the canvas for #{ident}")
            outside = ImageChops.subtract(mask, region.filter(ImageFilter.MaxFilter(3)))
            check(
                outside.getbbox() is None,
                f"artwork #{ident} spills outside its slot at {outside.getbbox()}",
            )
            out[ident]["slot_xyxy"] = region.getbbox()
        if count < max(8, math.ceil(size[0] * size[1] * 1e-5)):
            out[ident]["warning"] = "tiny visible region, inspect at publication scale"
    return out
