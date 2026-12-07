"""
Living Functional Head-Portrait Animator for Desktop Companion.

Turns static head-and-neck reference portraits (`assets/avatars/<id>.png`) into
live interactive characters with:
- Real-time cursor-tracking eyes (including all 4 eyes on Four Arms)
- Natural eyelid blinking
- Waving hair strands (Ben Tennyson & Gwen Tennyson)
- Living flickering fire & rising embers (Heatblast)
- Visor shimmer (XLR8)
- Animated talking mouth synced with speech/streaming
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Dict, List, Optional, Tuple

from PySide6 import QtCore, QtGui


@dataclass(frozen=True)
class EyeSpec:
    cx: float
    cy: float
    rx: float
    ry: float
    tilt_deg: float = 0.0
    sclera_color: str = "#ffffff"
    iris_color: str = "#22c55e"
    iris_ring_color: str = "#15803d"
    pupil_color: str = "#0f172a"
    lid_color: str = "#f1c69d"
    outline_color: str = "#111827"
    iris_radius_ratio: float = 0.52
    glow: bool = False


@dataclass(frozen=True)
class MouthSpec:
    cx: float
    cy: float
    mw: float
    mh: float
    interior_color: str = "#7f1d1d"
    tongue_color: str = "#f87171"
    outline_color: str = "#111827"


@dataclass(frozen=True)
class HairStrandSpec:
    """Defines a hair region on the 512x512 portrait that waves around its root."""
    rect: Tuple[int, int, int, int]  # x0, y0, x1, y1
    pivot: Tuple[float, float]       # root pivot in 512 space
    amp_deg: float = 4.5
    freq: float = 1.8
    phase_offset: float = 0.0


@dataclass(frozen=True)
class HeadProfile:
    eyes: Tuple[EyeSpec, ...]
    mouth: MouthSpec
    hair_strands: Tuple[HairStrandSpec, ...] = ()
    has_fire: bool = False
    has_visor_shimmer: bool = False
    clip_sparkle: Optional[Tuple[float, float]] = None


HEAD_PROFILES: Dict[str, HeadProfile] = {
    "ben_tennyson": HeadProfile(
        eyes=(
            EyeSpec(213, 272, 22, 17, iris_color="#22c55e", iris_ring_color="#166534", lid_color="#efc39a"),
            EyeSpec(301, 272, 22, 17, iris_color="#22c55e", iris_ring_color="#166534", lid_color="#efc39a"),
        ),
        mouth=MouthSpec(256, 366, 36, 16, interior_color="#7f1d1d", tongue_color="#ef4444"),
        hair_strands=(
            HairStrandSpec((170, 10, 330, 118), (252, 114), amp_deg=4.5, freq=1.6, phase_offset=0.0),
            HairStrandSpec((125, 325, 198, 430), (190, 335), amp_deg=5.8, freq=1.9, phase_offset=0.8),
            HairStrandSpec((320, 325, 395, 430), (328, 335), amp_deg=5.8, freq=1.9, phase_offset=2.1),
        ),
    ),
    "gwen_classic": HeadProfile(
        eyes=(
            EyeSpec(218, 286, 28, 25, iris_color="#22c55e", iris_ring_color="#15803d", lid_color="#f5cdb0"),
            EyeSpec(356, 286, 26, 25, iris_color="#22c55e", iris_ring_color="#15803d", lid_color="#f5cdb0"),
        ),
        mouth=MouthSpec(292, 386, 32, 14, interior_color="#7f1d1d", tongue_color="#fb7185"),
        hair_strands=(
            HairStrandSpec((125, 335, 210, 455), (192, 345), amp_deg=6.5, freq=1.7, phase_offset=0.3),
            HairStrandSpec((332, 335, 420, 455), (345, 345), amp_deg=6.5, freq=1.7, phase_offset=1.8),
        ),
        clip_sparkle=(172, 162),
    ),
    "heatblast": HeadProfile(
        eyes=(
            EyeSpec(
                282, 316, 22, 15, tilt_deg=14.0,
                sclera_color="#fef08a", iris_color="#f97316", iris_ring_color="#ea580c",
                pupil_color="#fffbeb", lid_color="#1c1917", outline_color="#7c2d12",
                iris_radius_ratio=0.45, glow=True,
            ),
            EyeSpec(
                362, 312, 20, 15, tilt_deg=-14.0,
                sclera_color="#fef08a", iris_color="#f97316", iris_ring_color="#ea580c",
                pupil_color="#fffbeb", lid_color="#1c1917", outline_color="#7c2d12",
                iris_radius_ratio=0.45, glow=True,
            ),
        ),
        mouth=MouthSpec(322, 392, 24, 11, interior_color="#f97316", tongue_color="#fef08a", outline_color="#1c1917"),
        has_fire=True,
    ),
    "fourarms": HeadProfile(
        eyes=(
            EyeSpec(
                205, 148, 26, 13, tilt_deg=8.0,
                sclera_color="#fef08a", iris_color="#eab308", iris_ring_color="#ca8a04",
                pupil_color="#18181b", lid_color="#b91c1c", outline_color="#450a0a",
                iris_radius_ratio=0.42, glow=True,
            ),
            EyeSpec(
                308, 148, 26, 13, tilt_deg=-8.0,
                sclera_color="#fef08a", iris_color="#eab308", iris_ring_color="#ca8a04",
                pupil_color="#18181b", lid_color="#b91c1c", outline_color="#450a0a",
                iris_radius_ratio=0.42, glow=True,
            ),
            EyeSpec(
                208, 194, 24, 12, tilt_deg=6.0,
                sclera_color="#fef08a", iris_color="#eab308", iris_ring_color="#ca8a04",
                pupil_color="#18181b", lid_color="#b91c1c", outline_color="#450a0a",
                iris_radius_ratio=0.42, glow=True,
            ),
            EyeSpec(
                305, 194, 24, 12, tilt_deg=-6.0,
                sclera_color="#fef08a", iris_color="#eab308", iris_ring_color="#ca8a04",
                pupil_color="#18181b", lid_color="#b91c1c", outline_color="#450a0a",
                iris_radius_ratio=0.42, glow=True,
            ),
        ),
        mouth=MouthSpec(256, 268, 44, 16, interior_color="#7f1d1d", tongue_color="#ef4444"),
    ),
    "xlr8": HeadProfile(
        eyes=(
            EyeSpec(
                314, 292, 24, 17, tilt_deg=14.0,
                sclera_color="#4ade80", iris_color="#bef264", iris_ring_color="#22c55e",
                pupil_color="#052e16", lid_color="#0f172a", outline_color="#052e16",
                iris_radius_ratio=0.46, glow=True,
            ),
            EyeSpec(
                390, 292, 20, 16, tilt_deg=-12.0,
                sclera_color="#4ade80", iris_color="#bef264", iris_ring_color="#22c55e",
                pupil_color="#052e16", lid_color="#0f172a", outline_color="#052e16",
                iris_radius_ratio=0.46, glow=True,
            ),
        ),
        mouth=MouthSpec(354, 376, 22, 9, interior_color="#064e3b", tongue_color="#34d399"),
        has_visor_shimmer=True,
    ),
}


_STRAND_CACHE: Dict[Tuple[str, int], QtGui.QPixmap] = {}


def _get_hair_strand_pixmap(cid: str, idx: int, base_pm: QtGui.QPixmap, rect: Tuple[int, int, int, int]) -> QtGui.QPixmap:
    key = (cid, idx)
    if key not in _STRAND_CACHE:
        x0, y0, x1, y1 = rect
        _STRAND_CACHE[key] = base_pm.copy(x0, y0, x1 - x0, y1 - y0)
    return _STRAND_CACHE[key]


def _paint_eye(p: QtGui.QPainter, eye: EyeSpec, look_x: float, look_y: float, blinking: bool) -> None:
    p.save()
    p.translate(eye.cx, eye.cy)
    if eye.tilt_deg:
        p.rotate(eye.tilt_deg)

    eye_rect = QtCore.QRectF(-eye.rx, -eye.ry, eye.rx * 2.0, eye.ry * 2.0)

    if blinking:
        # Closed eyelid with crisp lash/crease line
        p.setPen(QtGui.QPen(QtGui.QColor(eye.outline_color), 2.8, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.setBrush(QtGui.QColor(eye.lid_color))
        p.drawEllipse(eye_rect)
        p.drawLine(QtCore.QPointF(-eye.rx * 0.9, 1.0), QtCore.QPointF(eye.rx * 0.9, 1.0))
        p.restore()
        return

    # Clip to eye socket so iris/pupil never spill outside the eye
    clip_path = QtGui.QPainterPath()
    clip_path.addEllipse(eye_rect)
    p.save()
    p.setClipPath(clip_path)

    # Sclera background
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(eye.sclera_color))
    p.drawRect(eye_rect.adjusted(-2, -2, 2, 2))

    # Track cursor smoothly inside eye bounds
    lx = max(-1.0, min(1.0, float(look_x)))
    ly = max(-1.0, min(1.0, float(look_y)))
    iris_r = min(eye.rx, eye.ry) * eye.iris_radius_ratio
    max_ox = max(2.0, eye.rx - iris_r * 0.95)
    max_oy = max(1.5, eye.ry - iris_r * 0.9)
    ix = lx * max_ox
    iy = ly * max_oy

    if eye.glow:
        glow_col = QtGui.QColor(eye.iris_color)
        glow_col.setAlpha(120)
        p.setBrush(glow_col)
        p.drawEllipse(QtCore.QPointF(ix, iy), iris_r * 1.45, iris_r * 1.45)

    # Outer iris ring + inner iris
    p.setBrush(QtGui.QColor(eye.iris_ring_color))
    p.drawEllipse(QtCore.QPointF(ix, iy), iris_r, iris_r)
    p.setBrush(QtGui.QColor(eye.iris_color))
    p.drawEllipse(QtCore.QPointF(ix, iy), iris_r * 0.82, iris_r * 0.82)

    # Pupil
    p.setBrush(QtGui.QColor(eye.pupil_color))
    p.drawEllipse(QtCore.QPointF(ix, iy), iris_r * 0.44, iris_r * 0.44)

    # Crisp white specular glint
    p.setBrush(QtGui.QColor(255, 255, 255, 230))
    p.drawEllipse(QtCore.QPointF(ix - iris_r * 0.30, iy - iris_r * 0.30), max(1.8, iris_r * 0.24), max(1.8, iris_r * 0.24))

    p.restore()

    # Crisp eye outline
    p.setPen(QtGui.QPen(QtGui.QColor(eye.outline_color), 2.4))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    p.drawEllipse(eye_rect)
    p.restore()


def _paint_talking_mouth(p: QtGui.QPainter, mouth: MouthSpec, phase: float) -> None:
    open_factor = 0.25 + 0.75 * abs(math.sin(phase * 4.2))
    mh = max(4.0, mouth.mh * open_factor)
    mw = mouth.mw * (0.85 + 0.15 * math.cos(phase * 4.2))

    p.save()
    p.translate(mouth.cx, mouth.cy)
    m_rect = QtCore.QRectF(-mw * 0.5, -mh * 0.5, mw, mh)
    p.setPen(QtGui.QPen(QtGui.QColor(mouth.outline_color), 2.4))
    p.setBrush(QtGui.QColor(mouth.interior_color))
    p.drawRoundedRect(m_rect, mh * 0.45, mh * 0.45)

    # Tongue / inner highlight when open wide
    if open_factor > 0.5:
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(mouth.tongue_color))
        t_rect = QtCore.QRectF(-mw * 0.28, 0.0, mw * 0.56, mh * 0.42)
        p.drawEllipse(t_rect)
    p.restore()


def _paint_heatblast_fire(p: QtGui.QPainter, phase: float) -> None:
    """Paint living flickering flame tongues & rising embers around Heatblast's head crest."""
    p.save()
    p.setPen(QtCore.Qt.PenStyle.NoPen)

    # 5 layered dancing flame tongues along the head crest
    tongues = [
        (170, 170, 38, 125, -18.0, 0.0),
        (215, 162, 46, 148, -10.0, 1.1),
        (262, 168, 44, 138, -2.0, 2.2),
        (308, 182, 38, 118, 8.0, 3.0),
        (344, 212, 30, 92, 16.0, 0.6),
    ]
    for bx, by, fw, fh, base_ang, off in tongues:
        wave = math.sin(phase * 3.8 + off)
        flicker = 0.86 + 0.22 * math.sin(phase * 5.1 + off * 1.4)
        cur_h = fh * flicker

        p.save()
        p.translate(bx, by)
        p.rotate(base_ang + wave * 9.5)

        # Outer orange-red flame
        path_out = QtGui.QPainterPath()
        path_out.moveTo(-fw * 0.5, 0)
        path_out.cubicTo(-fw * 0.6, -cur_h * 0.45, wave * 18.0 - 8.0, -cur_h * 0.78, wave * 24.0, -cur_h)
        path_out.cubicTo(wave * 18.0 + 10.0, -cur_h * 0.75, fw * 0.58, -cur_h * 0.4, fw * 0.5, 0)
        path_out.closeSubpath()

        grad = QtGui.QLinearGradient(0, 0, 0, -cur_h)
        grad.setColorAt(0.0, QtGui.QColor(234, 88, 12, 145))
        grad.setColorAt(0.55, QtGui.QColor(250, 204, 21, 170))
        grad.setColorAt(1.0, QtGui.QColor(254, 240, 138, 0))
        p.setBrush(grad)
        p.drawPath(path_out)

        # Bright inner core
        path_in = QtGui.QPainterPath()
        in_w = fw * 0.45
        in_h = cur_h * 0.58
        path_in.moveTo(-in_w * 0.5, 0)
        path_in.quadTo(wave * 10.0, -in_h * 0.7, wave * 14.0, -in_h)
        path_in.quadTo(in_w * 0.4, -in_h * 0.5, in_w * 0.5, 0)
        path_in.closeSubpath()
        p.setBrush(QtGui.QColor(254, 249, 195, 165))
        p.drawPath(path_in)
        p.restore()

    # Rising glowing ember sparks
    for i in range(5):
        prog = (phase * 0.45 + i * 0.21) % 1.0
        ex = 155 + i * 48 + math.sin(phase * 2.8 + i * 1.9) * 18.0
        ey = 195 - prog * 175.0
        alpha = int(235 * (1.0 - prog))
        r = 3.2 + (1.0 - prog) * 3.0
        p.setBrush(QtGui.QColor(253, 224, 71, alpha))
        p.drawEllipse(QtCore.QPointF(ex, ey), r, r)

    p.restore()


def paint_living_head(
    character_id: str,
    base_pm: QtGui.QPixmap,
    p: QtGui.QPainter,
    bounds: QtCore.QRectF,
    phase: float = 0.0,
    state: str = "idle",
    blinking: bool = False,
    look_x: float = 0.0,
    look_y: float = 0.0,
    accent_color: str = "#22c55e",
) -> None:
    """Render a head-and-neck portrait with live eyes, blinking, waving hair, fire, and talking mouth."""
    cid = str(character_id or "").strip().lower()
    profile = HEAD_PROFILES.get(cid)

    w = bounds.width()
    h = bounds.height()
    cx = bounds.center().x()
    cy = bounds.center().y()

    bob = math.sin(phase) * (h * 0.016)
    if state == "talking":
        bob -= abs(math.sin(phase * 3.0)) * (h * 0.022)
    elif state == "happy":
        bob -= abs(math.sin(phase * 2.5)) * (h * 0.026)

    # Subtle character aura when active
    if state in ("talking", "thinking", "happy"):
        aura_col = QtGui.QColor(accent_color)
        aura_col.setAlpha(int(55 + 30 * abs(math.sin(phase * 2.4))))
        grad = QtGui.QRadialGradient(QtCore.QPointF(cx, cy + bob), max(w, h) * 0.46)
        grad.setColorAt(0.0, aura_col)
        grad.setColorAt(1.0, QtGui.QColor(0, 0, 0, 0))
        p.save()
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QtCore.QPointF(cx, cy + bob), w * 0.46, h * 0.46)
        p.restore()

    # Map 512x512 portrait space into bounds with gentle 2.5D head tilt toward cursor
    scale = min(w, h) * 0.94 / 512.0
    p.save()
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)

    p.translate(cx + look_x * (w * 0.024), cy + bob + look_y * (h * 0.016))
    p.rotate(look_x * 3.2)
    p.scale(scale, scale)
    p.translate(-256.0, -256.0)

    # 1. Animated Heatblast fire behind/around crest
    if profile and profile.has_fire:
        _paint_heatblast_fire(p, phase)

    # 2. Base head-and-neck portrait
    p.drawPixmap(0, 0, base_pm)

    if profile:
        # 3. Waving hair strands (drawn smoothly over roots)
        for idx, strand in enumerate(profile.hair_strands):
            strand_pm = _get_hair_strand_pixmap(cid, idx, base_pm, strand.rect)
            ang = math.sin(phase * strand.freq + strand.phase_offset) * strand.amp_deg
            px, py = strand.pivot
            x0, y0, _, _ = strand.rect
            p.save()
            p.translate(px, py)
            p.rotate(ang)
            p.drawPixmap(QtCore.QPointF(x0 - px, y0 - py), strand_pm)
            p.restore()

        # 4. Cursor-tracking eyes + blinking
        for eye in profile.eyes:
            _paint_eye(p, eye, look_x, look_y, blinking)

        # 5. Live talking mouth
        if state == "talking":
            _paint_talking_mouth(p, profile.mouth, phase)

        # 6. Gwen clip sparkle / XLR8 visor shimmer
        if profile.clip_sparkle:
            sx, sy = profile.clip_sparkle
            glint = 0.4 + 0.6 * abs(math.sin(phase * 1.8))
            p.save()
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(255, 255, 255, int(170 * glint)))
            p.drawEllipse(QtCore.QPointF(sx - 6, sy - 6), 3.5 * glint, 3.5 * glint)
            p.restore()

        if profile.has_visor_shimmer:
            shimmer_x = 240 + ((phase * 65.0) % 140.0)
            p.save()
            p.setPen(QtGui.QPen(QtGui.QColor(190, 242, 100, 95), 3.5))
            p.drawLine(QtCore.QPointF(shimmer_x, 260), QtCore.QPointF(shimmer_x - 22, 345))
            p.restore()

    p.restore()
