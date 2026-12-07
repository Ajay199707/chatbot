"""
Articulated Cutout Skeletal Rigging Renderer for Desktop Companion.

Loads multi-part character rigs (`assets/avatars/rigs/<id>/rig.json`) and
drives independent human-like joint rotations for head, torso, arms, hands,
legs, and tails at 60 FPS using QPainter.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
from typing import Dict, List, Optional, Tuple

from PySide6 import QtCore, QtGui


@dataclass
class RigPart:
    name: str
    kind: str
    parent: str
    pixmap: QtGui.QPixmap
    anchor: Tuple[float, float]
    pivot: Tuple[float, float]


@dataclass
class CharacterRig:
    character_id: str
    canvas_size: float
    parts: List[RigPart]


_RIG_CACHE: Dict[str, Optional[CharacterRig]] = {}


def _resolve_rigs_dir() -> List[Path]:
    candidates: List[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "assets" / "avatars" / "rigs")
    candidates.append(Path(__file__).resolve().parent / "assets" / "avatars" / "rigs")
    return candidates


def load_character_rig(character_id: str) -> Optional[CharacterRig]:
    """Load and cache an articulated character rig if available."""
    cid = str(character_id or "").strip().lower()
    if not cid:
        return None
    if cid in _RIG_CACHE:
        return _RIG_CACHE[cid]

    for base in _resolve_rigs_dir():
        rig_dir = base / cid
        meta_path = rig_dir / "rig.json"
        if not meta_path.is_file():
            continue
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            canvas_size = float(raw.get("canvas_size", 512) or 512)
            parts: List[RigPart] = []
            for p_raw in raw.get("parts", []):
                p_file = rig_dir / str(p_raw.get("file", ""))
                if not p_file.is_file():
                    continue
                pm = QtGui.QPixmap(str(p_file))
                if pm.isNull():
                    continue
                anc = p_raw.get("anchor", [256, 256])
                piv = p_raw.get("pivot", [0, 0])
                parts.append(
                    RigPart(
                        name=str(p_raw.get("name", "")),
                        kind=str(p_raw.get("kind", "")),
                        parent=str(p_raw.get("parent", "")),
                        pixmap=pm,
                        anchor=(float(anc[0]), float(anc[1])),
                        pivot=(float(piv[0]), float(piv[1])),
                    )
                )
            if parts:
                rig = CharacterRig(character_id=cid, canvas_size=canvas_size, parts=parts)
                _RIG_CACHE[cid] = rig
                return rig
        except Exception:
            pass

    _RIG_CACHE[cid] = None
    return None


def compute_joint_pose(
    kind: str,
    phase: float,
    state: str,
    look_x: float,
    look_y: float,
) -> Tuple[float, float, float]:
    """Return (angle_deg, dx, dy) in 512-space for a specific body part."""
    breath = math.sin(phase)
    sway = math.sin(phase * 0.7)

    if state == "talking":
        t_fast = math.sin(phase * 3.4)
        t_alt = math.sin(phase * 2.6 + 1.1)
        if kind == "torso":
            return sway * 2.2, 0.0, breath * 2.5 - abs(t_fast) * 4.0
        if kind == "head":
            return look_x * 9.0 + t_fast * 4.5, look_x * 4.0, breath * 2.0 - abs(t_fast) * 4.5
        if kind in ("arm_l", "arm_ll"):
            return 10.0 + t_fast * 18.0, 0.0, breath * 2.0
        if kind in ("arm_r", "arm_lr"):
            return -12.0 + t_alt * 22.0, 0.0, breath * 2.0
        if kind == "arm_ul":
            return -8.0 + t_alt * 16.0, 0.0, breath * 2.0
        if kind == "arm_ur":
            return 8.0 - t_fast * 16.0, 0.0, breath * 2.0
        if kind == "leg_l":
            return -2.5 + t_fast * 3.5, 0.0, 0.0
        if kind == "leg_r":
            return 2.5 - t_fast * 3.5, 0.0, 0.0
        if kind == "tail":
            return math.sin(phase * 4.0) * 14.0, 0.0, 0.0

    elif state == "thinking":
        if kind == "torso":
            return -2.0 + breath * 1.0, 0.0, breath * 2.0
        if kind == "head":
            return 8.5 + look_x * 6.0, look_x * 3.0, breath * 1.5
        if kind in ("arm_r", "arm_ur"):
            return -24.0 + math.sin(phase * 1.2) * 3.0, 0.0, breath * 1.5
        if kind in ("arm_l", "arm_ll", "arm_lr", "arm_ul"):
            return 5.0 + sway * 3.0, 0.0, breath * 1.5
        if kind == "leg_l":
            return -2.0, 0.0, 0.0
        if kind == "leg_r":
            return 2.0, 0.0, 0.0
        if kind == "tail":
            return math.sin(phase * 1.5) * 6.0, 0.0, 0.0

    elif state == "happy":
        joy = abs(math.sin(phase * 3.0))
        if kind == "torso":
            return sway * 3.0, 0.0, -joy * 8.0
        if kind == "head":
            return look_x * 8.0 + math.sin(phase * 2.5) * 6.0, 0.0, -joy * 9.0
        if kind in ("arm_l", "arm_ul"):
            return 26.0 + math.sin(phase * 3.2) * 10.0, 0.0, -joy * 6.0
        if kind in ("arm_r", "arm_ur"):
            return -26.0 - math.sin(phase * 3.2) * 10.0, 0.0, -joy * 6.0
        if kind in ("arm_ll", "arm_lr"):
            return (16.0 if kind == "arm_ll" else -16.0) + math.sin(phase * 3.2) * 8.0, 0.0, -joy * 5.0
        if kind == "leg_l":
            return -6.0 * joy, 0.0, -joy * 4.0
        if kind == "leg_r":
            return 6.0 * joy, 0.0, -joy * 4.0
        if kind == "tail":
            return math.sin(phase * 5.0) * 16.0, 0.0, -joy * 4.0

    # Idle: natural human weight-shift, breathing, independent arm sway, cursor gaze
    if kind == "torso":
        return sway * 1.4, 0.0, breath * 3.2
    if kind == "head":
        return look_x * 9.5 + sway * 1.2, look_x * 4.5, breath * 2.6 + look_y * 3.0
    if kind in ("arm_l", "arm_ll"):
        return 3.5 + math.sin(phase * 0.9) * 5.5, 0.0, breath * 2.6
    if kind in ("arm_r", "arm_lr"):
        return -3.5 + math.sin(phase * 0.9 + 1.4) * 5.5, 0.0, breath * 2.6
    if kind == "arm_ul":
        return -4.0 + math.sin(phase * 0.8 + 0.5) * 6.5, 0.0, breath * 2.6
    if kind == "arm_ur":
        return 4.0 + math.sin(phase * 0.8 + 2.0) * 6.5, 0.0, breath * 2.6
    if kind == "leg_l":
        return -1.5 + math.sin(phase * 0.5) * 2.4, 0.0, 0.0
    if kind == "leg_r":
        return 1.5 - math.sin(phase * 0.5) * 2.4, 0.0, 0.0
    if kind == "tail":
        return math.sin(phase * 1.8) * 10.0, 0.0, breath * 2.0

    return 0.0, 0.0, 0.0


def paint_rigged_character(
    rig: CharacterRig,
    p: QtGui.QPainter,
    bounds: QtCore.QRectF,
    phase: float = 0.0,
    state: str = "idle",
    look_x: float = 0.0,
    look_y: float = 0.0,
    accent_color: str = "#22c55e",
) -> None:
    """Render an articulated character rig with independent joint movement."""
    w = bounds.width()
    h = bounds.height()
    cx = bounds.center().x()
    cy = bounds.center().y()
    scale = min(w, h) * 0.94 / rig.canvas_size

    # State aura glow
    if state in ("talking", "thinking", "happy"):
        aura_col = QtGui.QColor(accent_color)
        aura_col.setAlpha(int(50 + 28 * abs(math.sin(phase * 2.4))))
        grad = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), max(w, h) * 0.45)
        grad.setColorAt(0.0, aura_col)
        grad.setColorAt(1.0, QtGui.QColor(0, 0, 0, 0))
        p.save()
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QtCore.QPointF(cx, cy), w * 0.45, h * 0.45)
        p.restore()

    origin_x = cx - (rig.canvas_size * 0.5) * scale
    origin_y = cy - (rig.canvas_size * 0.5) * scale

    p.save()
    p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
    p.translate(origin_x, origin_y)
    p.scale(scale, scale)

    for part in rig.parts:
        angle, dx, dy = compute_joint_pose(part.kind, phase, state, look_x, look_y)
        p.save()
        p.translate(part.anchor[0] + dx, part.anchor[1] + dy)
        p.rotate(angle)
        p.drawPixmap(
            QtCore.QPointF(-part.pivot[0], -part.pivot[1]),
            part.pixmap,
        )
        p.restore()

    p.restore()
