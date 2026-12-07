"""
Realistic Live2D-Style Head-Portrait Animator for Desktop Companion.

Upgrades static head-and-neck reference portraits (`assets/avatars/<id>.png`)
into lifelike interactive characters featuring:
1. True 2.5D depth-layered parallax head turn (neck/back -> face -> eyes/brows -> mouth -> front bangs)
2. Smooth progressive 4-frame eyelid squash blinking + expressive eyebrows (happy/thinking)
3. Seamless skin-matched mouth cover + multi-shape speech lip-sync (closed, small "o", mid, wide)
4. Sinusoidal strip-warped hair & Heatblast fire (0% shift at root -> 100% fluid ripple at tip)
5. Natural eye micro-saccades & gentle breathing micro-motion when idle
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
class BrowSpec:
    cx: float
    cy: float
    width: float
    thickness: float
    tilt_deg: float = 0.0
    color: str = "#451a03"
    skin_color: str = "#f1c69d"


@dataclass(frozen=True)
class MouthSpec:
    cx: float
    cy: float
    mw: float
    mh: float
    skin_color: str = "#f1c69d"
    interior_color: str = "#7f1d1d"
    tongue_color: str = "#ef4444"
    teeth_color: str = "#ffffff"
    outline_color: str = "#111827"


@dataclass(frozen=True)
class StripWaveSpec:
    """Defines a hair or flame region sliced into horizontal strips for fluid sinusoidal ripple."""
    rect: Tuple[int, int, int, int]  # x0, y0, x1, y1 in 512 space
    root_at_bottom: bool = False     # True for top spikes/flames (bottom=0%, top=100%), False for hanging hair
    amp_px: float = 7.0
    freq: float = 1.8
    phase_offset: float = 0.0
    num_strips: int = 10


@dataclass(frozen=True)
class HeadProfile:
    eyes: Tuple[EyeSpec, ...]
    mouth: MouthSpec
    brows: Tuple[BrowSpec, ...] = ()
    hair_waves: Tuple[StripWaveSpec, ...] = ()
    neck_rect: Optional[Tuple[int, int, int, int]] = None
    front_bangs_rect: Optional[Tuple[int, int, int, int]] = None
    has_fire: bool = False
    has_visor_shimmer: bool = False
    clip_sparkle: Optional[Tuple[float, float]] = None


HEAD_PROFILES: Dict[str, HeadProfile] = {
    "ben_tennyson": HeadProfile(
        eyes=(
            EyeSpec(213, 272, 22, 17, iris_color="#22c55e", iris_ring_color="#166534", lid_color="#efc39a"),
            EyeSpec(301, 272, 22, 17, iris_color="#22c55e", iris_ring_color="#166534", lid_color="#efc39a"),
        ),
        brows=(
            BrowSpec(212, 244, 42, 6.0, tilt_deg=8.0, color="#451a03", skin_color="#efc39a"),
            BrowSpec(302, 244, 42, 6.0, tilt_deg=-8.0, color="#451a03", skin_color="#efc39a"),
        ),
        mouth=MouthSpec(256, 366, 40, 17, skin_color="#efc39a", interior_color="#7f1d1d", tongue_color="#ef4444"),
        hair_waves=(
            StripWaveSpec((170, 10, 330, 118), root_at_bottom=True, amp_px=7.5, freq=1.6, phase_offset=0.0, num_strips=10),
            StripWaveSpec((125, 325, 198, 430), root_at_bottom=False, amp_px=8.0, freq=1.9, phase_offset=0.8, num_strips=10),
            StripWaveSpec((320, 325, 395, 430), root_at_bottom=False, amp_px=8.0, freq=1.9, phase_offset=2.1, num_strips=10),
        ),
        neck_rect=(120, 415, 392, 512),
        front_bangs_rect=(140, 110, 370, 232),
    ),
    "gwen_classic": HeadProfile(
        eyes=(
            EyeSpec(218, 286, 28, 25, iris_color="#22c55e", iris_ring_color="#15803d", lid_color="#f5cdb0"),
            EyeSpec(356, 286, 26, 25, iris_color="#22c55e", iris_ring_color="#15803d", lid_color="#f5cdb0"),
        ),
        brows=(
            BrowSpec(214, 244, 46, 5.5, tilt_deg=-6.0, color="#9a3412", skin_color="#f5cdb0"),
            BrowSpec(354, 244, 44, 5.5, tilt_deg=6.0, color="#9a3412", skin_color="#f5cdb0"),
        ),
        mouth=MouthSpec(292, 386, 36, 15, skin_color="#f5cdb0", interior_color="#7f1d1d", tongue_color="#fb7185"),
        hair_waves=(
            StripWaveSpec((125, 335, 210, 455), root_at_bottom=False, amp_px=9.0, freq=1.7, phase_offset=0.3, num_strips=10),
            StripWaveSpec((332, 335, 420, 455), root_at_bottom=False, amp_px=9.0, freq=1.7, phase_offset=1.8, num_strips=10),
        ),
        neck_rect=(190, 430, 360, 512),
        front_bangs_rect=(110, 80, 415, 238),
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
        mouth=MouthSpec(322, 392, 26, 12, skin_color="#1c1917", interior_color="#f97316", tongue_color="#fef08a", teeth_color="#fef08a", outline_color="#1c1917"),
        hair_waves=(
            StripWaveSpec((105, 8, 395, 215), root_at_bottom=True, amp_px=10.5, freq=2.8, phase_offset=0.0, num_strips=14),
        ),
        neck_rect=(60, 410, 470, 512),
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
        brows=(
            BrowSpec(206, 128, 44, 5.0, tilt_deg=10.0, color="#450a0a", skin_color="#b91c1c"),
            BrowSpec(307, 128, 44, 5.0, tilt_deg=-10.0, color="#450a0a", skin_color="#b91c1c"),
        ),
        mouth=MouthSpec(256, 268, 46, 17, skin_color="#d62839", interior_color="#7f1d1d", tongue_color="#ef4444"),
        neck_rect=(40, 345, 475, 512),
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
        mouth=MouthSpec(354, 376, 24, 10, skin_color="#22c55e", interior_color="#064e3b", tongue_color="#34d399", teeth_color="#dcfce7"),
        neck_rect=(60, 395, 420, 512),
        has_visor_shimmer=True,
    ),
}


_STRIP_CACHE: Dict[Tuple[str, int, int], QtGui.QPixmap] = {}
_LAYER_CACHE: Dict[Tuple[str, str], QtGui.QPixmap] = {}
_SMOOTH_BLINK: Dict[str, float] = {}


def _get_sub_pixmap(key: Tuple[str, str], base_pm: QtGui.QPixmap, rect: Tuple[int, int, int, int]) -> QtGui.QPixmap:
    if key not in _LAYER_CACHE:
        x0, y0, x1, y1 = rect
        _LAYER_CACHE[key] = base_pm.copy(x0, y0, max(1, x1 - x0), max(1, y1 - y0))
    return _LAYER_CACHE[key]


def _get_strip_pixmaps(cid: str, wave_idx: int, base_pm: QtGui.QPixmap, spec: StripWaveSpec) -> List[Tuple[QtGui.QPixmap, int, int]]:
    """Slice a hair/flame region into cached horizontal strips: (pixmap, x0, strip_y0)."""
    x0, y0, x1, y1 = spec.rect
    total_h = max(1, y1 - y0)
    n = max(2, spec.num_strips)
    strip_h = max(1, total_h // n)
    out: List[Tuple[QtGui.QPixmap, int, int]] = []
    for i in range(n):
        sy0 = y0 + i * strip_h
        sy1 = y1 if i == n - 1 else min(y1, sy0 + strip_h)
        if sy1 <= sy0:
            continue
        ck = (cid, wave_idx, i)
        if ck not in _STRIP_CACHE:
            _STRIP_CACHE[ck] = base_pm.copy(x0, sy0, max(1, x1 - x0), sy1 - sy0)
        out.append((_STRIP_CACHE[ck], x0, sy0))
    return out


def _update_smooth_blink(cid: str, blinking: bool) -> float:
    """Progressive 4-frame eyelid squash: smoothly ramps 0.0 (open) <-> 1.0 (closed)."""
    cur = _SMOOTH_BLINK.get(cid, 0.0)
    target = 1.0 if blinking else 0.0
    step = 0.34 if blinking else 0.28
    if cur < target:
        cur = min(target, cur + step)
    elif cur > target:
        cur = max(target, cur - step)
    _SMOOTH_BLINK[cid] = cur
    return cur


def _compute_micro_saccade(phase: float, look_x: float, look_y: float) -> Tuple[float, float]:
    """Subtle organic eye glances when idle so the character never stares stiffly."""
    if abs(look_x) > 0.25 or abs(look_y) > 0.25:
        return 0.0, 0.0
    # Stepped smooth micro-glances every ~2.5s
    sx = math.sin(phase * 0.55) * 0.06 + math.sin(phase * 1.9) * 0.025
    sy = math.cos(phase * 0.43) * 0.04
    return sx, sy


def _paint_eye(
    p: QtGui.QPainter,
    eye: EyeSpec,
    look_x: float,
    look_y: float,
    blink_amount: float,
) -> None:
    p.save()
    p.translate(eye.cx, eye.cy)
    if eye.tilt_deg:
        p.rotate(eye.tilt_deg)

    full_rect = QtCore.QRectF(-eye.rx, -eye.ry, eye.rx * 2.0, eye.ry * 2.0)

    # First softly mask the underlying static eye socket with eyelid skin tone when blinking progresses
    if blink_amount > 0.05:
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(eye.lid_color))
        p.drawEllipse(full_rect.adjusted(-1.5, -1.5, 1.5, 1.5))

    open_ratio = max(0.0, 1.0 - blink_amount)
    if open_ratio <= 0.10:
        # Fully closed smooth curved lash line
        p.setPen(QtGui.QPen(QtGui.QColor(eye.outline_color), 3.0, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        lash_rect = QtCore.QRectF(-eye.rx * 0.92, -eye.ry * 0.15, eye.rx * 1.84, eye.ry * 0.7)
        p.drawArc(lash_rect, 195 * 16, 150 * 16)
        p.restore()
        return

    # Progressive squash height for smooth 4-frame eyelid closing/opening
    cur_ry = max(2.0, eye.ry * open_ratio)
    squash_offset_y = eye.ry * (1.0 - open_ratio) * 0.22
    eye_rect = QtCore.QRectF(-eye.rx, -cur_ry + squash_offset_y, eye.rx * 2.0, cur_ry * 2.0)

    clip_path = QtGui.QPainterPath()
    clip_path.addEllipse(eye_rect)
    p.save()
    p.setClipPath(clip_path)

    # Sclera
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(eye.sclera_color))
    p.drawRect(full_rect.adjusted(-3, -3, 3, 3))

    # Track cursor inside eye bounds
    lx = max(-1.0, min(1.0, float(look_x)))
    ly = max(-1.0, min(1.0, float(look_y)))
    iris_r = min(eye.rx, eye.ry) * eye.iris_radius_ratio
    max_ox = max(2.0, eye.rx - iris_r * 0.95)
    max_oy = max(1.5, eye.ry - iris_r * 0.9)
    ix = lx * max_ox
    iy = ly * max_oy + squash_offset_y * 0.5

    if eye.glow:
        glow_col = QtGui.QColor(eye.iris_color)
        glow_col.setAlpha(120)
        p.setBrush(glow_col)
        p.drawEllipse(QtCore.QPointF(ix, iy), iris_r * 1.45, iris_r * 1.45)

    p.setBrush(QtGui.QColor(eye.iris_ring_color))
    p.drawEllipse(QtCore.QPointF(ix, iy), iris_r, iris_r)
    p.setBrush(QtGui.QColor(eye.iris_color))
    p.drawEllipse(QtCore.QPointF(ix, iy), iris_r * 0.82, iris_r * 0.82)
    p.setBrush(QtGui.QColor(eye.pupil_color))
    p.drawEllipse(QtCore.QPointF(ix, iy), iris_r * 0.44, iris_r * 0.44)

    # Specular glint
    p.setBrush(QtGui.QColor(255, 255, 255, 230))
    p.drawEllipse(QtCore.QPointF(ix - iris_r * 0.30, iy - iris_r * 0.30), max(1.8, iris_r * 0.24), max(1.8, iris_r * 0.24))

    p.restore()

    # Crisp eye outline + upper lash thickness during partial blink
    pen_w = 2.4 + blink_amount * 1.1
    p.setPen(QtGui.QPen(QtGui.QColor(eye.outline_color), pen_w))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    p.drawEllipse(eye_rect)
    p.restore()


def _paint_expressive_brow(p: QtGui.QPainter, brow: BrowSpec, state: str, phase: float) -> None:
    """Draw reactive eyebrow subtle lift (happy) or furrow (thinking)."""
    if state not in ("happy", "thinking", "talking"):
        return
    dy = 0.0
    extra_tilt = 0.0
    if state == "happy":
        dy = -4.5 - abs(math.sin(phase * 2.5)) * 1.5
    elif state == "thinking":
        dy = 2.8
        extra_tilt = 7.0 if brow.tilt_deg >= 0 else -7.0
    elif state == "talking":
        dy = -1.8 * abs(math.sin(phase * 2.4))

    p.save()
    p.translate(brow.cx, brow.cy + dy)
    p.rotate(brow.tilt_deg + extra_tilt)
    p.setPen(QtGui.QPen(QtGui.QColor(brow.color), brow.thickness, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
    p.drawLine(QtCore.QPointF(-brow.width * 0.45, 0.0), QtCore.QPointF(brow.width * 0.45, 0.0))
    p.restore()


def _paint_lipsync_mouth(p: QtGui.QPainter, mouth: MouthSpec, phase: float) -> None:
    """Seamless skin-matched cover + multi-shape speech lip-sync (closed, small 'o', mid, wide)."""
    # Multi-harmonic speech cadence produces natural syllable variations
    syllable = 0.5 + 0.35 * math.sin(phase * 4.3) + 0.25 * math.sin(phase * 7.1 + 0.9)
    syllable = max(0.0, min(1.0, syllable))

    p.save()
    p.translate(mouth.cx, mouth.cy)

    # Mask static mouth underneath with exact jaw/chin skin tone
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(mouth.skin_color))
    p.drawEllipse(QtCore.QPointF(0.0, 0.0), mouth.mw * 0.62, mouth.mh * 0.72)

    if syllable < 0.18:
        # Shape 0: Closed expressive smile curve
        p.setPen(QtGui.QPen(QtGui.QColor(mouth.outline_color), 2.5, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawArc(QtCore.QRectF(-mouth.mw * 0.38, -mouth.mh * 0.35, mouth.mw * 0.76, mouth.mh * 0.7), 195 * 16, 150 * 16)
    elif syllable < 0.45:
        # Shape 1: Small rounded 'o' vowel shape
        ow = mouth.mw * 0.42
        oh = mouth.mh * 0.68
        p.setPen(QtGui.QPen(QtGui.QColor(mouth.outline_color), 2.3))
        p.setBrush(QtGui.QColor(mouth.interior_color))
        p.drawEllipse(QtCore.QPointF(0.0, 0.0), ow * 0.5, oh * 0.5)
    else:
        # Shape 2 & 3: Mid-to-wide open mouth with upper teeth & tongue
        mw = mouth.mw * (0.72 + 0.28 * syllable)
        mh = mouth.mh * (0.55 + 0.50 * syllable)
        m_rect = QtCore.QRectF(-mw * 0.5, -mh * 0.5, mw, mh)

        clip_m = QtGui.QPainterPath()
        clip_m.addRoundedRect(m_rect, mh * 0.44, mh * 0.44)
        p.save()
        p.setClipPath(clip_m)

        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(mouth.interior_color))
        p.drawRect(m_rect)

        # Upper teeth row
        p.setBrush(QtGui.QColor(mouth.teeth_color))
        p.drawRect(QtCore.QRectF(-mw * 0.45, -mh * 0.5, mw * 0.90, mh * 0.30))

        # Tongue
        p.setBrush(QtGui.QColor(mouth.tongue_color))
        p.drawEllipse(QtCore.QRectF(-mw * 0.30, mh * 0.05, mw * 0.60, mh * 0.50))
        p.restore()

        p.setPen(QtGui.QPen(QtGui.QColor(mouth.outline_color), 2.3))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(m_rect, mh * 0.44, mh * 0.44)

    p.restore()


def _paint_strip_wave(
    cid: str,
    wave_idx: int,
    base_pm: QtGui.QPixmap,
    spec: StripWaveSpec,
    p: QtGui.QPainter,
    phase: float,
    parallax_dx: float,
    parallax_dy: float,
) -> None:
    """Draw a hair/flame region sliced into horizontal strips with progressive sinusoidal ripple."""
    strips = _get_strip_pixmaps(cid, wave_idx, base_pm, spec)
    n = len(strips)
    if n == 0:
        return
    for i, (spm, sx0, sy0) in enumerate(strips):
        # 0.0 at root -> 1.0 at tip
        t = ((n - 1 - i) / max(1, n - 1)) if spec.root_at_bottom else (i / max(1, n - 1))
        ripple = math.sin(phase * spec.freq + spec.phase_offset - t * 2.4) * spec.amp_px * (t ** 1.25)
        p.drawPixmap(QtCore.QPointF(sx0 + parallax_dx + ripple, sy0 + parallax_dy), spm)


def _paint_heatblast_fire(p: QtGui.QPainter, phase: float) -> None:
    """Paint living flickering flame tongues & rising embers around Heatblast's head crest."""
    p.save()
    p.setPen(QtCore.Qt.PenStyle.NoPen)

    tongues = [
        (170, 170, 38, 128, -18.0, 0.0),
        (215, 162, 46, 150, -10.0, 1.1),
        (262, 168, 44, 140, -2.0, 2.2),
        (308, 182, 38, 120, 8.0, 3.0),
        (344, 212, 30, 94, 16.0, 0.6),
    ]
    for bx, by, fw, fh, base_ang, off in tongues:
        wave = math.sin(phase * 3.8 + off)
        flicker = 0.86 + 0.22 * math.sin(phase * 5.1 + off * 1.4)
        cur_h = fh * flicker

        p.save()
        p.translate(bx, by)
        p.rotate(base_ang + wave * 9.5)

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
    """Render a head-and-neck portrait with 2.5D parallax layers, smooth blinking, lip-sync, and strip-rippled hair/fire."""
    cid = str(character_id or "").strip().lower()
    profile = HEAD_PROFILES.get(cid)

    w = bounds.width()
    h = bounds.height()
    cx = bounds.center().x()
    cy = bounds.center().y()

    bob = math.sin(phase) * (h * 0.014)
    if state == "talking":
        bob -= abs(math.sin(phase * 3.0)) * (h * 0.020)
    elif state == "happy":
        bob -= abs(math.sin(phase * 2.5)) * (h * 0.024)

    # State aura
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

    scale = min(w, h) * 0.94 / 512.0
    lx = max(-1.0, min(1.0, float(look_x)))
    ly = max(-1.0, min(1.0, float(look_y)))
    sacc_x, sacc_y = _compute_micro_saccade(phase, lx, ly)
    eye_lx = max(-1.0, min(1.0, lx + sacc_x))
    eye_ly = max(-1.0, min(1.0, ly + sacc_y))

    blink_amt = _update_smooth_blink(cid, blinking)

    p.save()
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)

    p.translate(cx + lx * (w * 0.018), cy + bob + ly * (h * 0.012))
    p.rotate(lx * 2.4)
    p.scale(scale, scale)
    p.translate(-256.0, -256.0)

    # 1. Animated Heatblast fire behind crest
    if profile and profile.has_fire:
        _paint_heatblast_fire(p, phase)

    # 2. Depth Layer: Neck/Collar (moves slightly less/opposite for 3D turn)
    if profile and profile.neck_rect:
        neck_pm = _get_sub_pixmap((cid, "neck"), base_pm, profile.neck_rect)
        nx0, ny0, _, _ = profile.neck_rect
        p.drawPixmap(QtCore.QPointF(nx0 - lx * 4.0, ny0 - ly * 2.0), neck_pm)

    # 3. Face Base
    p.drawPixmap(0, 0, base_pm)

    if profile:
        # 4. Sinusoidal Strip-Warped Hair & Flames (0% at root -> 100% ripple at tip)
        for idx, wave_spec in enumerate(profile.hair_waves):
            p_dx = lx * (5.5 if wave_spec.root_at_bottom else 2.0)
            p_dy = ly * 2.5
            _paint_strip_wave(cid, idx, base_pm, wave_spec, p, phase, p_dx, p_dy)

        # 5. Depth Layer: Front Bangs (shifts forward most on head turn)
        if profile.front_bangs_rect:
            bang_pm = _get_sub_pixmap((cid, "bangs"), base_pm, profile.front_bangs_rect)
            bx0, by0, _, _ = profile.front_bangs_rect
            p.drawPixmap(QtCore.QPointF(bx0 + lx * 5.0, by0 + ly * 2.5), bang_pm)

        # 6. Depth Layer: Eyes & Expressive Brows (forward parallax)
        eye_px = lx * 4.5
        eye_py = ly * 2.8
        p.save()
        p.translate(eye_px, eye_py)
        for eye in profile.eyes:
            _paint_eye(p, eye, eye_lx, eye_ly, blink_amt)
        for brow in profile.brows:
            _paint_expressive_brow(p, brow, state, phase)
        p.restore()

        # 7. Depth Layer: Seamless Lip-Sync Mouth (forward parallax)
        if state == "talking":
            p.save()
            p.translate(lx * 4.2, ly * 2.4)
            _paint_lipsync_mouth(p, profile.mouth, phase)
            p.restore()

        # 8. Gwen clip sparkle / XLR8 visor shimmer
        if profile.clip_sparkle:
            sx, sy = profile.clip_sparkle
            glint = 0.4 + 0.6 * abs(math.sin(phase * 1.8))
            p.save()
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(255, 255, 255, int(170 * glint)))
            p.drawEllipse(QtCore.QPointF(sx - 6 + lx * 5.0, sy - 6 + ly * 2.5), 3.5 * glint, 3.5 * glint)
            p.restore()

        if profile.has_visor_shimmer:
            shimmer_x = 240 + ((phase * 65.0) % 140.0)
            p.save()
            p.setPen(QtGui.QPen(QtGui.QColor(190, 242, 100, 95), 3.5))
            p.drawLine(QtCore.QPointF(shimmer_x, 260), QtCore.QPointF(shimmer_x - 22, 345))
            p.restore()

    p.restore()
