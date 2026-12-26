"""Reconcile explicit task requirements with the original files before delivery."""
import math
import re
from pathlib import Path

from authorized_art import task_text
from preview import png_check, render_size
from svgkit import check, digest, parse, read_json, under


def generation_requirement(root, case):
    """A guard for direct requirements. Arbitrary language still needs the operator's review."""
    text = task_text(root)
    flag = case.get("requires_image_generation", False)
    check(type(flag) is bool, "requires_image_generation must be boolean")
    art = r"(?:生图(?:模型|工具)?|图像(?:生成|编辑)?(?:模型|工具)|生成式图像工具|image[- ](?:generation|editing)(?: model| tool)?)"
    forbidden = bool(re.search(r"(?:禁止|严禁|不准|不可|不得)(?:使用|调用|进行)?(?:任何|外部)?" + art
                               + r"|(?:do not|must not|never) (?:use|call|invoke) (?:an? |the )?" + art, text, re.I))
    text = re.sub(r"(?:无需|无须|不要求|不必|不需要|禁止|不得|不允许|不可)(?:实际)?(?:调用|使用|进行)?" + art,
                  "", text, flags=re.I)
    required = flag or bool(re.search(
        r"(?:必须|务必|要求|需|应当|请|须)(?:实际|主动|先)?(?:调用|使用|执行)?(?:一次|指定|可用的)?" + art +
        r"|(?:must|shall|required to) (?:call|invoke|use) (?:an? |the )?" + art, text, re.I))
    reference = bool(re.search(r"(?:仅作|仅供|只作|只供|仅用作|仅限)(?:为)?(?:风格)?参考|参考试稿|reference[- ]only", text, re.I))
    adoption = bool(re.search(r"(?:必须|务必|要求|须)(?:实际)?(?:采用|嵌入|置入)(?:新|该)?生成(?:的|物)|must embed (?:the )?generated", text, re.I))
    reference = reference or case.get("image_generation_mode") == "reference_only"
    check(not (forbidden and (required or adoption) or reference and adoption), "conflicting generation requirements")
    if forbidden:
        return "forbidden"
    if reference:
        return "required_reference" if required else "optional_reference"
    return "required_adoption" if adoption or flag else "required" if required else "unspecified"


def verify_call(root, case, guide, art):
    mode = generation_requirement(root, case)
    adopted = guide.get("generated", {})
    trial = guide.get("reference_trial")
    check(mode != "forbidden" or not (adopted or trial), "generation forbidden in this case")
    check(not mode.endswith("_reference") or not adopted, "trial is for reference only")
    check(mode != "required_reference" or trial, "provide a reference-only tool receipt and its actual image")
    check(mode != "required_adoption" or adopted, "an adopted generated object is required")
    check(mode != "required" or adopted or trial, "task requires an actual call, record it before delivery")
    seen = {}
    for receipt in [*adopted.values(), *([trial] if trial else [])]:
        check(art and isinstance(receipt, str), "supply --art with the original call records")
        ev = read_json(under(art, receipt))
        check(ev.get("status") == "generated" and all(
            isinstance(ev.get(k), str) and ev[k].strip()
            for k in ("event_id", "file", "prompt", "tool", "sha256")
        ), "incomplete or failed call")
        for field in ("error", "is_error", "failed", "exit_code", "returncode"):
            check(ev.get(field) in (None, False, "", 0), "contradictory tool status")
        blob = under(art, ev["file"]).read_bytes()
        check(digest(blob) == ev["sha256"], "different tool output")
        key = ev["event_id"]
        check(seen.setdefault(key, ev) == ev, "same event claims different outputs")
        if trial == receipt:
            check(receipt not in adopted.values(), "cannot adopt a reference-only trial")
            png_check(blob)
            why = guide.get("reference_reason")
            check(isinstance(why, str) and why.strip(), "record the reason the trial was not adopted")
    if not trial:
        return None
    check(all(v["sha256"] != ev["sha256"] for k, v in seen.items() if k != ev["event_id"]),
          "reference trial is also recorded as an adopted master")
    return {**{k: ev[k] for k in ("tool", "event_id", "sha256")}, "adopted": False, "reason": why}


def preview_guide(case, guide):
    contract = case.get("output_contract") or {}
    if "preview_scale" not in contract:
        return guide
    n = contract["preview_scale"]
    check(type(n) in (int, float) and math.isfinite(n) and n > 0, "invalid preview scale")
    preview = {"scale": n}
    check(guide.get("preview", preview) == preview, "preview adapter conflicts with explicit scale")
    return dict(guide, preview=preview)


def check_previews(contract, fetch):
    scale = contract["case"].get("output_contract", {}).get("preview_scale")
    if scale is None:
        return
    preview_guide(contract["case"], {})
    for row in contract["rows"]:
        check("png" in row, "preview scale requires PNG pages")
        required = render_size(parse(fetch(row["svg"])), {"scale": scale})
        png_check(fetch(row["png"]), required)

