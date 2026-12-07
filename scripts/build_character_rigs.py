"""
Build articulated cutout skeletal rigs (PNG body parts + rig.json) from
high-res 512x512 character sprites in assets/avatars/.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image, ImageDraw


AVATARS_DIR = Path(__file__).resolve().parent.parent / "assets" / "avatars"
RIGS_DIR = AVATARS_DIR / "rigs"


def _extract_polygon_part(
    src_arr: np.ndarray,
    poly: List[Tuple[int, int]],
    feather: int = 2,
) -> Tuple[Image.Image, Tuple[int, int]]:
    """Extract a masked region from src_arr and return (cropped RGBA Image, (x0, y0) offset)."""
    h, w, _ = src_arr.shape
    mask_img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask_img)
    draw.polygon(poly, fill=255)
    mask_arr = np.array(mask_img, dtype=np.float32) / 255.0

    part_arr = src_arr.copy()
    part_arr[:, :, 3] = (part_arr[:, :, 3].astype(np.float32) * mask_arr).astype(np.uint8)

    ys, xs = np.where(part_arr[:, :, 3] > 8)
    if len(xs) == 0 or len(ys) == 0:
        return Image.new("RGBA", (4, 4), (0, 0, 0, 0)), (0, 0)

    x0 = max(0, int(xs.min()) - feather)
    y0 = max(0, int(ys.min()) - feather)
    x1 = min(w, int(xs.max()) + 1 + feather)
    y1 = min(h, int(ys.max()) + 1 + feather)
    cropped = Image.fromarray(part_arr[y0:y1, x0:x1])
    return cropped, (x0, y0)


def _rect_poly(x0: int, y0: int, x1: int, y1: int) -> List[Tuple[int, int]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


# Each character spec defines parts in back-to-front z-order:
# (part_name, kind, parent, polygon_points_in_512_space, (anchor_x, anchor_y))
RIG_SPECS: Dict[str, List[Tuple[str, str, str, List[Tuple[int, int]], Tuple[int, int]]]] = {
    "ben_tennyson": [
        ("leg_l", "leg_l", "torso", _rect_poly(170, 298, 256, 510), (224, 304)),
        ("leg_r", "leg_r", "torso", _rect_poly(256, 298, 342, 510), (288, 304)),
        ("arm_l", "arm_l", "torso", [(148, 148), (214, 148), (206, 338), (148, 338)], (206, 168)),
        ("arm_r", "arm_r", "torso", [(298, 148), (365, 148), (365, 338), (306, 338)], (306, 168)),
        ("torso", "torso", "", [(212, 136), (298, 136), (294, 306), (218, 306)], (256, 230)),
        ("head", "head", "torso", _rect_poly(195, 10, 318, 152), (256, 140)),
    ],
    "gwen_classic": [
        ("leg_l", "leg_l", "torso", _rect_poly(168, 290, 246, 510), (222, 298)),
        ("leg_r", "leg_r", "torso", _rect_poly(246, 290, 312, 510), (268, 298)),
        ("arm_l", "arm_l", "torso", [(140, 150), (212, 150), (202, 305), (140, 305)], (204, 172)),
        ("arm_r", "arm_r", "torso", [(284, 85), (385, 85), (385, 285), (288, 285)], (296, 174)),
        ("torso", "torso", "", [(204, 145), (288, 145), (286, 298), (204, 298)], (246, 226)),
        ("head", "head", "torso", _rect_poly(162, 12, 312, 162), (242, 148)),
    ],
    "heatblast": [
        ("leg_l", "leg_l", "torso", _rect_poly(172, 314, 250, 510), (222, 318)),
        ("leg_r", "leg_r", "torso", _rect_poly(250, 314, 342, 510), (284, 318)),
        ("arm_l", "arm_l", "torso", [(125, 145), (214, 145), (200, 385), (125, 385)], (205, 174)),
        ("arm_r", "arm_r", "torso", [(300, 145), (390, 145), (390, 385), (314, 385)], (312, 174)),
        ("torso", "torso", "", [(208, 134), (306, 134), (304, 318), (210, 318)], (256, 224)),
        ("head", "head", "torso", _rect_poly(196, 10, 324, 150), (258, 138)),
    ],
    "fourarms": [
        ("arm_ll", "arm_ll", "torso", [(85, 162), (185, 195), (185, 325), (85, 325)], (188, 226)),
        ("arm_lr", "arm_lr", "torso", [(327, 195), (425, 162), (425, 325), (327, 325)], (324, 226)),
        ("leg_l", "leg_l", "torso", _rect_poly(162, 304, 256, 510), (222, 310)),
        ("leg_r", "leg_r", "torso", _rect_poly(256, 304, 350, 510), (290, 310)),
        ("arm_ul", "arm_ul", "torso", [(10, 10), (178, 105), (178, 192), (10, 160)], (176, 162)),
        ("arm_ur", "arm_ur", "torso", [(334, 105), (502, 10), (502, 160), (334, 192)], (336, 162)),
        ("torso", "torso", "", [(174, 115), (338, 115), (334, 320), (178, 320)], (256, 220)),
        ("head", "head", "torso", _rect_poly(206, 14, 306, 132), (256, 122)),
    ],
    "xlr8": [
        ("tail", "tail", "torso", [(10, 120), (275, 205), (275, 320), (10, 320)], (268, 276)),
        ("leg_l", "leg_l", "torso", _rect_poly(90, 304, 275, 505), (262, 308)),
        ("leg_r", "leg_r", "torso", _rect_poly(295, 290, 445, 505), (342, 314)),
        ("arm_l", "arm_l", "torso", [(255, 160), (348, 160), (330, 308), (245, 308)], (322, 184)),
        ("arm_r", "arm_r", "torso", [(385, 155), (495, 155), (495, 286), (385, 286)], (404, 182)),
        ("torso", "torso", "", [(268, 140), (415, 140), (415, 315), (268, 315)], (346, 225)),
        ("head", "head", "torso", _rect_poly(348, 16, 468, 162), (388, 146)),
    ],
}


def build_all_rigs() -> None:
    RIGS_DIR.mkdir(parents=True, exist_ok=True)
    # Process arms & head first so they exclusively claim their fingers/hands/chin,
    # preventing legs or torso from duplicating stray fingertip pixels.
    priority_order = {"arm_ul": 0, "arm_ur": 0, "arm_ll": 0, "arm_lr": 0, "arm_l": 0, "arm_r": 0, "head": 1, "tail": 2, "leg_l": 3, "leg_r": 3, "torso": 4}

    for cid, parts in RIG_SPECS.items():
        src_path = AVATARS_DIR / f"{cid}.png"
        if not src_path.is_file():
            print(f"Skipping {cid}: {src_path} not found")
            continue
        src_img = Image.open(src_path).convert("RGBA")
        src_arr = np.array(src_img)
        h, w, _ = src_arr.shape
        claimed = np.zeros((h, w), dtype=bool)

        out_dir = RIGS_DIR / cid
        out_dir.mkdir(parents=True, exist_ok=True)

        extracted: Dict[str, Tuple[Image.Image, Tuple[int, int]]] = {}
        ordered_for_claim = sorted(parts, key=lambda p: priority_order.get(p[1], 5))
        for part_name, kind, parent, poly, (ax, ay) in ordered_for_claim:
            mask_img = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mask_img).polygon(poly, fill=255)
            mask_bool = (np.array(mask_img) > 127) & (~claimed)
            claimed |= mask_bool

            part_arr = src_arr.copy()
            part_arr[~mask_bool, 3] = 0
            ys, xs = np.where(part_arr[:, :, 3] > 8)
            if len(xs) == 0 or len(ys) == 0:
                extracted[part_name] = (Image.new("RGBA", (4, 4), (0, 0, 0, 0)), (0, 0))
            else:
                x0 = max(0, int(xs.min()) - 2)
                y0 = max(0, int(ys.min()) - 2)
                x1 = min(w, int(xs.max()) + 3)
                y1 = min(h, int(ys.max()) + 3)
                extracted[part_name] = (Image.fromarray(part_arr[y0:y1, x0:x1]), (x0, y0))

        rig_parts = []
        for part_name, kind, parent, poly, (ax, ay) in parts:
            part_img, (x0, y0) = extracted[part_name]
            part_file = f"{part_name}.png"
            part_img.save(out_dir / part_file, "PNG")
            rig_parts.append({
                "name": part_name,
                "kind": kind,
                "parent": parent,
                "file": part_file,
                "anchor": [ax, ay],
                "pivot": [ax - x0, ay - y0],
            })

        rig_meta = {
            "character_id": cid,
            "canvas_size": 512,
            "parts": rig_parts,
        }
        (out_dir / "rig.json").write_text(json.dumps(rig_meta, indent=2), encoding="utf-8")
        print(f"Built rig for {cid}: {len(rig_parts)} articulated parts -> {out_dir}")


if __name__ == "__main__":
    build_all_rigs()
