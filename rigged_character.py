"""
Articulated Cutout Skeletal Rigging Renderer for Desktop Companion.

Loads multi-part character rigs (`assets/avatars/rigs/<id>/rig.json`) and
drives independent, character-specific human-like joint rotations for head,
torso, arms, hands, legs, and tails at 60 FPS using QPainter.

Supports actions: idle, talking, happy, thinking/think, dance, play, sleep, sit, jump.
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
# Per-(character_id, part_name) smoothed pose state for fluid transitions
_POSE_SMOOTH_CACHE: Dict[Tuple[str, str], Tuple[float, float, float]] = {}

VALID_ACTIONS = ("idle", "talking", "happy", "thinking", "think", "dance", "play", "sleep", "sit", "jump")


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


def _normalize_action(state: str) -> str:
    s = (state or "idle").strip().lower()
    if s == "think":
        return "thinking"
    return s


def compute_joint_pose(
    kind: str,
    phase: float,
    state: str,
    look_x: float,
    look_y: float,
    character_id: str = "ben_tennyson",
) -> Tuple[float, float, float]:
    """Return (angle_deg, dx, dy) in 512-space for a specific body part and character style."""
    cid = (character_id or "ben_tennyson").strip().lower()
    act = _normalize_action(state)
    breath = math.sin(phase)
    sway = math.sin(phase * 0.7)

    # ---------------------------------------------------------
    # 1. DANCE: Character-specific rhythm & groove
    # ---------------------------------------------------------
    if act == "dance":
        beat = math.sin(phase * 3.8)
        half_beat = math.sin(phase * 1.9)
        bounce = -abs(math.sin(phase * 3.8)) * 18.0
        if cid == "fourarms":
            # Synchronized 4-arm power flex & stomp
            if kind == "torso":
                return half_beat * 5.0, half_beat * 5.0, bounce * 0.85
            if kind == "head":
                return half_beat * 7.0 + beat * 4.0, half_beat * 6.0, bounce * 0.9
            if kind == "arm_ul":
                return -22.0 + beat * 18.0, half_beat * 4.0, bounce * 0.8
            if kind == "arm_ur":
                return 22.0 - beat * 18.0, half_beat * 4.0, bounce * 0.8
            if kind == "arm_ll":
                return 16.0 - beat * 20.0, half_beat * 4.0, bounce * 0.75
            if kind == "arm_lr":
                return -16.0 + beat * 20.0, half_beat * 4.0, bounce * 0.75
            if kind == "leg_l":
                return -6.0 + beat * 8.0, 0.0, max(0.0, -beat) * -10.0
            if kind == "leg_r":
                return 6.0 - beat * 8.0, 0.0, max(0.0, beat) * -10.0
        elif cid == "xlr8":
            # High-tempo footwork shuffle + rapid tail whip
            fast = math.sin(phase * 5.2)
            if kind == "torso":
                return 6.0 + fast * 4.5, math.sin(phase * 2.6) * 8.0, -abs(fast) * 14.0
            if kind == "head":
                return 8.0 + fast * 6.0, math.sin(phase * 2.6) * 9.0, -abs(fast) * 15.0
            if kind == "arm_l":
                return 18.0 + fast * 26.0, 0.0, -abs(fast) * 12.0
            if kind == "arm_r":
                return -18.0 - fast * 26.0, 0.0, -abs(fast) * 12.0
            if kind == "leg_l":
                return -8.0 + fast * 14.0, 0.0, -max(0.0, fast) * 12.0
            if kind == "leg_r":
                return 8.0 - fast * 14.0, 0.0, -max(0.0, -fast) * 12.0
            if kind == "tail":
                return math.sin(phase * 6.0) * 24.0, 0.0, -abs(fast) * 10.0
        elif cid == "gwen_classic":
            # Graceful rhythmic sway with raised mana arm
            if kind == "torso":
                return half_beat * 6.0, half_beat * 4.0, bounce * 0.7
            if kind == "head":
                return -half_beat * 5.0 + look_x * 6.0, half_beat * 5.0, bounce * 0.75
            if kind == "arm_l":
                return 14.0 + beat * 16.0, half_beat * 3.0, bounce * 0.65
            if kind == "arm_r":
                return -22.0 + math.sin(phase * 3.8 + 0.8) * 18.0, half_beat * 3.0, bounce * 0.65
            if kind == "leg_l":
                return -4.0 + half_beat * 6.0, 0.0, 0.0
            if kind == "leg_r":
                return 4.0 + half_beat * 6.0, 0.0, 0.0
        elif cid == "heatblast":
            # Fiery rock-groove stomp
            if kind == "torso":
                return half_beat * 5.5, 0.0, bounce * 0.9
            if kind == "head":
                return beat * 7.0, 0.0, bounce * 0.95
            if kind == "arm_l":
                return 22.0 + beat * 22.0, 0.0, bounce * 0.8
            if kind == "arm_r":
                return -22.0 + beat * 22.0, 0.0, bounce * 0.8
            if kind == "leg_l":
                return -5.0 + beat * 9.0, 0.0, 0.0
            if kind == "leg_r":
                return 5.0 - beat * 9.0, 0.0, 0.0
        else:
            # Ben Tennyson: Heroic shoulder groove + Omnitrix wrist-pump
            if kind == "torso":
                return half_beat * 4.5, half_beat * 4.0, bounce * 0.8
            if kind == "head":
                return half_beat * 6.0 + beat * 3.5, half_beat * 5.0, bounce * 0.85
            if kind == "arm_l":
                return 14.0 + beat * 20.0, half_beat * 3.0, bounce * 0.7
            if kind == "arm_r":
                return -24.0 + math.sin(phase * 3.8 + 0.6) * 24.0, half_beat * 3.0, bounce * 0.7
            if kind == "leg_l":
                return -4.0 + beat * 7.0, 0.0, 0.0
            if kind == "leg_r":
                return 4.0 - beat * 7.0, 0.0, 0.0

    # ---------------------------------------------------------
    # 2. PLAY: Character-specific interactive play
    # ---------------------------------------------------------
    if act == "play":
        p_wave = math.sin(phase * 3.0)
        p_alt = math.sin(phase * 3.0 + 1.5)
        if cid == "ben_tennyson":
            # Tapping & activating the Omnitrix dial on left wrist (viewer right)
            if kind == "torso":
                return -3.0 + p_wave * 2.0, 0.0, breath * 2.5
            if kind == "head":
                return 8.0 + p_wave * 4.0, 2.0, breath * 2.5
            if kind == "arm_r":
                return -34.0 + p_wave * 6.0, 0.0, breath * 2.0
            if kind == "arm_l":
                return 26.0 + abs(p_wave) * 12.0, 4.0, -abs(p_wave) * 6.0
            if kind in ("leg_l", "leg_r"):
                return (-3.0 if kind == "leg_l" else 3.0), 0.0, 0.0
        elif cid == "fourarms":
            # Heavyweight 4-arm shadow-boxing combo
            jab = math.sin(phase * 4.8)
            hook = math.cos(phase * 4.8)
            if kind == "torso":
                return jab * 6.0, jab * 6.0, -abs(jab) * 8.0
            if kind == "head":
                return jab * 5.0, jab * 6.0, -abs(jab) * 8.0
            if kind == "arm_ul":
                return -18.0 + jab * 28.0, jab * 5.0, -abs(jab) * 6.0
            if kind == "arm_ur":
                return 18.0 - hook * 28.0, jab * 5.0, -abs(jab) * 6.0
            if kind == "arm_ll":
                return 12.0 - hook * 24.0, jab * 4.0, -abs(jab) * 5.0
            if kind == "arm_lr":
                return -12.0 + jab * 24.0, jab * 4.0, -abs(jab) * 5.0
            if kind in ("leg_l", "leg_r"):
                return (-5.0 if kind == "leg_l" else 5.0) + jab * 4.0, 0.0, 0.0
        elif cid == "xlr8":
            # Speed dash lean back-and-forth
            dash = math.sin(phase * 3.6) * 18.0
            if kind == "torso":
                return 10.0, dash, -abs(math.sin(phase * 7.2)) * 8.0
            if kind == "head":
                return 6.0, dash + 3.0, -abs(math.sin(phase * 7.2)) * 9.0
            if kind in ("arm_l", "arm_r"):
                return (22.0 if kind == "arm_l" else -16.0) + math.sin(phase * 6.0) * 18.0, dash, 0.0
            if kind in ("leg_l", "leg_r"):
                return math.sin(phase * 7.0) * (16.0 if kind == "leg_l" else -16.0), dash * 0.7, 0.0
            if kind == "tail":
                return math.sin(phase * 7.5) * 20.0, dash * 0.9, 0.0
        else:
            # Gwen (mana juggling) & Heatblast (fireball juggling)
            if kind == "torso":
                return p_wave * 3.5, 0.0, -abs(p_wave) * 6.0
            if kind == "head":
                return p_wave * 6.0, 0.0, -abs(p_wave) * 7.0
            if kind == "arm_l":
                return 24.0 + p_wave * 18.0, 0.0, -abs(p_wave) * 5.0
            if kind == "arm_r":
                return -24.0 + p_alt * 18.0, 0.0, -abs(p_alt) * 5.0
            if kind in ("leg_l", "leg_r"):
                return (-3.0 if kind == "leg_l" else 3.0) + p_wave * 4.0, 0.0, 0.0

    # ---------------------------------------------------------
    # 3. SIT: Lowered torso, outward seated legs, relaxed arms
    # ---------------------------------------------------------
    if act == "sit":
        drop = 48.0 if cid != "xlr8" else 38.0
        if kind == "torso":
            return sway * 1.2, 0.0, drop + breath * 2.0
        if kind == "head":
            return look_x * 8.0 + sway * 1.5, look_x * 3.5, drop + breath * 1.8 + look_y * 2.5
        if kind in ("arm_l", "arm_ll"):
            return 12.0 + math.sin(phase * 0.7) * 3.0, 0.0, drop + breath * 1.5
        if kind in ("arm_r", "arm_lr"):
            return -12.0 - math.sin(phase * 0.7) * 3.0, 0.0, drop + breath * 1.5
        if kind == "arm_ul":
            return -8.0, 0.0, drop + breath * 1.5
        if kind == "arm_ur":
            return 8.0, 0.0, drop + breath * 1.5
        if kind == "leg_l":
            return 28.0 if cid != "xlr8" else 22.0, -4.0, drop * 0.85
        if kind == "leg_r":
            return -28.0 if cid != "xlr8" else -20.0, 4.0, drop * 0.85
        if kind == "tail":
            return -14.0 + math.sin(phase * 1.6) * 8.0, 0.0, drop * 0.88

    # ---------------------------------------------------------
    # 4. SLEEP: Slow deep breath, drooped head, resting arms
    # ---------------------------------------------------------
    if act == "sleep":
        slow_b = math.sin(phase * 0.45)
        drop = 22.0
        if kind == "torso":
            return 3.0 + slow_b * 1.5, 0.0, drop + slow_b * 4.0
        if kind == "head":
            return 14.0 + slow_b * 2.5, 4.0, drop + 5.0 + slow_b * 3.5
        if kind in ("arm_l", "arm_ll"):
            return -14.0 if cid == "fourarms" else -8.0, 0.0, drop + slow_b * 3.0
        if kind in ("arm_r", "arm_lr"):
            return 14.0 if cid == "fourarms" else 8.0, 0.0, drop + slow_b * 3.0
        if kind == "arm_ul":
            return 12.0, 0.0, drop + slow_b * 3.0
        if kind == "arm_ur":
            return -12.0, 0.0, drop + slow_b * 3.0
        if kind == "leg_l":
            return 10.0, 0.0, drop * 0.85
        if kind == "leg_r":
            return -10.0, 0.0, drop * 0.85
        if kind == "tail":
            return -18.0 + slow_b * 4.0, 0.0, drop * 0.85

    # ---------------------------------------------------------
    # 5. JUMP: Parabolic upward leap + raised arms
    # ---------------------------------------------------------
    if act == "jump":
        leap = abs(math.sin(phase * 2.8))
        lift = -leap * 46.0
        if kind == "torso":
            return math.sin(phase * 2.8) * 3.0, 0.0, lift
        if kind == "head":
            return look_x * 6.0, 0.0, lift - leap * 4.0
        if kind in ("arm_l", "arm_ul"):
            return 34.0 * leap + 10.0, 0.0, lift
        if kind in ("arm_r", "arm_ur"):
            return -34.0 * leap - 10.0, 0.0, lift
        if kind in ("arm_ll", "arm_lr"):
            return (18.0 if kind == "arm_ll" else -18.0) * leap, 0.0, lift
        if kind == "leg_l":
            return 14.0 * leap, 0.0, lift * 0.88
        if kind == "leg_r":
            return -14.0 * leap, 0.0, lift * 0.88
        if kind == "tail":
            return -22.0 * leap, 0.0, lift * 0.85

    # ---------------------------------------------------------
    # 6. TALKING, THINKING, HAPPY, IDLE
    # ---------------------------------------------------------
    if act == "talking":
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

    elif act == "thinking":
        if kind == "torso":
            return -2.0 + breath * 1.0, 0.0, breath * 2.0
        if kind == "head":
            return 8.5 + look_x * 6.0, look_x * 3.0, breath * 1.5
        if kind in ("arm_r", "arm_ur"):
            return -26.0 + math.sin(phase * 1.2) * 3.0, 0.0, breath * 1.5
        if kind in ("arm_l", "arm_ll", "arm_lr", "arm_ul"):
            return 5.0 + sway * 3.0, 0.0, breath * 1.5
        if kind == "leg_l":
            return -2.0, 0.0, 0.0
        if kind == "leg_r":
            return 2.0, 0.0, 0.0
        if kind == "tail":
            return math.sin(phase * 1.5) * 6.0, 0.0, 0.0

    elif act == "happy":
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


def _paint_action_vfx(
    cid: str,
    p: QtGui.QPainter,
    bounds: QtCore.QRectF,
    phase: float,
    act: str,
) -> None:
    """Paint character-specific visual FX overlays for dance, play, sleep, jump, etc."""
    w = bounds.width()
    h = bounds.height()
    cx = bounds.center().x()
    cy = bounds.center().y()

    if act == "sleep":
        # Floating Zzz bubbles drifting upward
        p.save()
        font = QtGui.QFont("Segoe UI", max(8, int(w * 0.075)), QtGui.QFont.Weight.Bold)
        p.setFont(font)
        for idx, z_txt in enumerate(("z", "Z", "Z")):
            prog = ((phase * 0.35 + idx * 0.33) % 1.0)
            zx = cx + w * (0.14 + idx * 0.07 + math.sin(phase + idx) * 0.025)
            zy = bounds.top() + h * (0.30 - prog * 0.24)
            alpha = int(230 * (1.0 - prog))
            p.setPen(QtGui.QColor(147, 197, 253, alpha))
            p.drawText(QtCore.QPointF(zx, zy), z_txt)
        p.restore()
        return

    if act in ("play", "dance"):
        p.save()
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        if cid == "gwen_classic":
            # Orbiting pink mana orbs
            for i in range(3):
                ang = phase * 3.0 + i * 2.09
                ox = cx + math.cos(ang) * w * 0.36
                oy = cy - h * 0.05 + math.sin(ang * 1.3) * h * 0.16
                p.setBrush(QtGui.QColor(236, 72, 153, 210))
                p.drawEllipse(QtCore.QPointF(ox, oy), w * 0.035, w * 0.035)
        elif cid == "heatblast":
            # Rising molten flame sparks
            for i in range(4):
                prog = ((phase * 0.8 + i * 0.25) % 1.0)
                fx = cx + math.sin(phase * 2.5 + i * 1.7) * w * 0.28
                fy = bounds.bottom() - h * (0.15 + prog * 0.72)
                p.setBrush(QtGui.QColor(251, 146, 60, int(220 * (1.0 - prog))))
                p.drawEllipse(QtCore.QPointF(fx, fy), w * 0.03, w * 0.03)
        elif cid == "ben_tennyson":
            # Green Omnitrix pulse ring
            pulse_r = w * (0.14 + 0.16 * ((phase * 0.9) % 1.0))
            alpha = int(190 * (1.0 - ((phase * 0.9) % 1.0)))
            p.setPen(QtGui.QPen(QtGui.QColor(34, 197, 94, alpha), 2.2))
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.drawEllipse(QtCore.QPointF(cx + w * 0.12, cy + h * 0.06), pulse_r, pulse_r)
        elif cid == "xlr8":
            # Cyan speed streaks
            p.setPen(QtGui.QPen(QtGui.QColor(56, 189, 248, 175), 2.0, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
            for i in range(3):
                sy = cy - h * 0.15 + i * h * 0.14
                sx = bounds.left() + w * (0.06 + ((phase * 1.2 + i * 0.3) % 0.25))
                p.drawLine(QtCore.QPointF(sx, sy), QtCore.QPointF(sx + w * 0.18, sy))
        p.restore()


def paint_rigged_character(
    rig: CharacterRig,
    p: QtGui.QPainter,
    bounds: QtCore.QRectF,
    phase: float = 0.0,
    state: str = "idle",
    look_x: float = 0.0,
    look_y: float = 0.0,
    accent_color: str = "#22c55e",
    smooth: bool = True,
) -> None:
    """Render an articulated character rig with independent joint movement and smooth transitions."""
    w = bounds.width()
    h = bounds.height()
    cx = bounds.center().x()
    cy = bounds.center().y()
    scale = min(w, h) * 0.94 / rig.canvas_size
    act = _normalize_action(state)

    # State aura glow
    if act in ("talking", "thinking", "happy", "dance", "play", "jump"):
        aura_col = QtGui.QColor(accent_color)
        aura_col.setAlpha(int(52 + 30 * abs(math.sin(phase * 2.4))))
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
        t_ang, t_dx, t_dy = compute_joint_pose(
            part.kind, phase, act, look_x, look_y, character_id=rig.character_id
        )
        if smooth:
            key = (rig.character_id, part.name)
            prev = _POSE_SMOOTH_CACHE.get(key)
            if prev is not None:
                alpha_lerp = 0.28
                ang = prev[0] + (t_ang - prev[0]) * alpha_lerp
                dx = prev[1] + (t_dx - prev[1]) * alpha_lerp
                dy = prev[2] + (t_dy - prev[2]) * alpha_lerp
            else:
                ang, dx, dy = t_ang, t_dx, t_dy
            _POSE_SMOOTH_CACHE[key] = (ang, dx, dy)
        else:
            ang, dx, dy = t_ang, t_dx, t_dy

        p.save()
        p.translate(part.anchor[0] + dx, part.anchor[1] + dy)
        p.rotate(ang)
        p.drawPixmap(
            QtCore.QPointF(-part.pivot[0], -part.pivot[1]),
            part.pixmap,
        )
        p.restore()

    p.restore()
    _paint_action_vfx(rig.character_id, p, bounds, phase, act)
