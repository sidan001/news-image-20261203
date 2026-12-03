#!/usr/bin/env python3
"""Generate a deterministic 1024x1024 newspaper front-page infographic for 3 December 2026.

Pure Python standard library implementation (Python 3.11+ / 3.13 compatible),
with optional Pillow TrueType support when system fonts are present. Runs
completely offline, touches nothing outside its output file, and produces
byte-identical PNG output under 1 MiB covering 28 dated world news stories.
"""

from __future__ import annotations

import math
import os
import struct
import zlib
from pathlib import Path

try:
    from PIL import Image as _PILImage
    from PIL import ImageDraw as _PILImageDraw
    from PIL import ImageFont as _PILImageFont

    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False

WIDTH = 1024
HEIGHT = 1024


# ---------------------------------------------------------------------------
# Color utilities
# ---------------------------------------------------------------------------

def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def lerp_rgb(
    c0: tuple[int, int, int], c1: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    if t <= 0.0:
        return c0
    if t >= 1.0:
        return c1
    return (
        int(c0[0] + (c1[0] - c0[0]) * t + 0.5),
        int(c0[1] + (c1[1] - c0[1]) * t + 0.5),
        int(c0[2] + (c1[2] - c0[2]) * t + 0.5),
    )


# ---------------------------------------------------------------------------
# Pure-Python Anti-Aliased Canvas (RGB bytearray)
# ---------------------------------------------------------------------------

class Canvas:
    """1024x1024 RGB canvas with analytical SDF anti-aliased primitives."""

    def __init__(self, width: int, height: int, bg: tuple[int, int, int]) -> None:
        self.w = width
        self.h = height
        row = bytes(bg) * width
        self.buf = bytearray(row * height)

    def fill_rect(
        self,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        color: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        ix0 = max(0, x0)
        iy0 = max(0, y0)
        ix1 = min(self.w, x1)
        iy1 = min(self.h, y1)
        if ix0 >= ix1 or iy0 >= iy1 or alpha <= 0.0:
            return
        if alpha >= 0.999:
            row = bytes(color) * (ix1 - ix0)
            stride = self.w * 3
            span = (ix1 - ix0) * 3
            buf = self.buf
            for y in range(iy0, iy1):
                base = y * stride + ix0 * 3
                buf[base : base + span] = row
            return
        inv = 1.0 - alpha
        r_a = color[0] * alpha
        g_a = color[1] * alpha
        b_a = color[2] * alpha
        buf = self.buf
        stride = self.w * 3
        for y in range(iy0, iy1):
            base = y * stride + ix0 * 3
            end = y * stride + ix1 * 3
            for idx in range(base, end, 3):
                buf[idx] = int(buf[idx] * inv + r_a + 0.5)
                buf[idx + 1] = int(buf[idx + 1] * inv + g_a + 0.5)
                buf[idx + 2] = int(buf[idx + 2] * inv + b_a + 0.5)

    def fill_vgradient(
        self,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        c_top: tuple[int, int, int],
        c_bot: tuple[int, int, int],
    ) -> None:
        ix0 = max(0, x0)
        iy0 = max(0, y0)
        ix1 = min(self.w, x1)
        iy1 = min(self.h, y1)
        if ix0 >= ix1 or iy0 >= iy1:
            return
        h = max(1, y1 - y0 - 1)
        span_px = ix1 - ix0
        span = span_px * 3
        stride = self.w * 3
        buf = self.buf
        for y in range(iy0, iy1):
            c = lerp_rgb(c_top, c_bot, (y - y0) / h)
            row = bytes(c) * span_px
            base = y * stride + ix0 * 3
            buf[base : base + span] = row

    def fill_rounded_rect(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        radius: float,
        color: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        r = max(0.0, min(radius, (x1 - x0) * 0.5, (y1 - y0) * 0.5))
        if r <= 0.5:
            self.fill_rect(
                int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)), color, alpha
            )
            return

        ix_l = int(math.ceil(x0 + r))
        ix_r = int(math.floor(x1 - r))
        iy_t = int(math.ceil(y0 + r))
        iy_b = int(math.floor(y1 - r))
        if iy_t < iy_b:
            self.fill_rect(int(math.ceil(x0)), iy_t, int(math.floor(x1)), iy_b, color, alpha)
        if ix_l < ix_r:
            self.fill_rect(ix_l, int(math.ceil(y0)), ix_r, iy_t, color, alpha)
            self.fill_rect(ix_l, iy_b, ix_r, int(math.floor(y1)), color, alpha)

        cx = (x0 + x1) * 0.5
        cy = (y0 + y1) * 0.5
        bx = (x1 - x0) * 0.5 - r
        by = (y1 - y0) * 0.5 - r

        def eval_box(px0: int, py0: int, px1: int, py1: int) -> None:
            px0 = max(0, px0)
            py0 = max(0, py0)
            px1 = min(self.w, px1)
            py1 = min(self.h, py1)
            buf = self.buf
            w = self.w
            cr, cg, cb = color
            for y in range(py0, py1):
                dy = abs((y + 0.5) - cy) - by
                dy_pos = dy if dy > 0.0 else 0.0
                row_off = y * w
                for x in range(px0, px1):
                    dx = abs((x + 0.5) - cx) - bx
                    dx_pos = dx if dx > 0.0 else 0.0
                    outside = math.hypot(dx_pos, dy_pos)
                    inside = dx if dx > dy else dy
                    if inside > 0.0:
                        inside = 0.0
                    sd = outside + inside - r
                    cov = 0.5 - sd
                    if cov <= 0.0:
                        continue
                    if cov > 1.0:
                        cov = 1.0
                    a = cov * alpha
                    idx = (row_off + x) * 3
                    if a >= 0.999:
                        buf[idx] = cr
                        buf[idx + 1] = cg
                        buf[idx + 2] = cb
                    else:
                        inv = 1.0 - a
                        buf[idx] = int(buf[idx] * inv + cr * a + 0.5)
                        buf[idx + 1] = int(buf[idx + 1] * inv + cg * a + 0.5)
                        buf[idx + 2] = int(buf[idx + 2] * inv + cb * a + 0.5)

        min_x = int(math.floor(x0)) - 1
        max_x = int(math.ceil(x1)) + 1
        min_y = int(math.floor(y0)) - 1
        max_y = int(math.ceil(y1)) + 1
        eval_box(min_x, min_y, ix_l, iy_t)
        eval_box(ix_r, min_y, max_x, iy_t)
        eval_box(min_x, iy_b, ix_l, max_y)
        eval_box(ix_r, iy_b, max_x, max_y)
        eval_box(ix_l, min_y, ix_r, int(math.ceil(y0)))
        eval_box(ix_l, int(math.floor(y1)), ix_r, max_y)
        eval_box(min_x, iy_t, int(math.ceil(x0)), iy_b)
        eval_box(int(math.floor(x1)), iy_t, max_x, iy_b)

    def fill_top_rounded_bar(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        radius: float,
        color: tuple[int, int, int],
    ) -> None:
        r = max(0.0, min(radius, (x1 - x0) * 0.5))
        cx = (x0 + x1) * 0.5
        cy = y0 + r + 20.0
        bx = (x1 - x0) * 0.5 - r
        by = 20.0
        px0 = max(0, int(math.floor(x0)) - 1)
        px1 = min(self.w, int(math.ceil(x1)) + 1)
        py0 = max(0, int(math.floor(y0)) - 1)
        py1 = min(self.h, int(math.ceil(y1)))
        buf = self.buf
        w = self.w
        cr, cg, cb = color
        for y in range(py0, py1):
            py = y + 0.5
            dy = abs(py - cy) - by
            dy_pos = dy if dy > 0.0 else 0.0
            row_off = y * w
            for x in range(px0, px1):
                dx = abs((x + 0.5) - cx) - bx
                dx_pos = dx if dx > 0.0 else 0.0
                outside = math.hypot(dx_pos, dy_pos)
                inside = dx if dx > dy else dy
                if inside > 0.0:
                    inside = 0.0
                sd = outside + inside - r
                cov = 0.5 - sd
                if cov <= 0.0:
                    continue
                if cov > 1.0:
                    cov = 1.0
                idx = (row_off + x) * 3
                if cov >= 0.999:
                    buf[idx] = cr
                    buf[idx + 1] = cg
                    buf[idx + 2] = cb
                else:
                    inv = 1.0 - cov
                    buf[idx] = int(buf[idx] * inv + cr * cov + 0.5)
                    buf[idx + 1] = int(buf[idx + 1] * inv + cg * cov + 0.5)
                    buf[idx + 2] = int(buf[idx + 2] * inv + cb * cov + 0.5)

    def stroke_rounded_rect(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        radius: float,
        width: float,
        color: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        r = max(0.0, min(radius, (x1 - x0) * 0.5, (y1 - y0) * 0.5))
        cx = (x0 + x1) * 0.5
        cy = (y0 + y1) * 0.5
        bx = (x1 - x0) * 0.5 - r
        by = (y1 - y0) * 0.5 - r
        hw = width * 0.5
        pad = int(math.ceil(hw)) + 2

        min_x = max(0, int(math.floor(x0)) - pad)
        max_x = min(self.w, int(math.ceil(x1)) + pad)
        min_y = max(0, int(math.floor(y0)) - pad)
        max_y = min(self.h, int(math.ceil(y1)) + pad)

        in_x0 = int(math.ceil(x0 + r + hw)) + 1
        in_x1 = int(math.floor(x1 - r - hw)) - 1
        in_y0 = int(math.ceil(y0 + r + hw)) + 1
        in_y1 = int(math.floor(y1 - r - hw)) - 1

        buf = self.buf
        w = self.w
        cr, cg, cb = color
        for y in range(min_y, max_y):
            dy = abs((y + 0.5) - cy) - by
            dy_pos = dy if dy > 0.0 else 0.0
            skip_mid = in_y0 <= y < in_y1 and in_x0 < in_x1
            row_off = y * w
            x_ranges = (
                ((min_x, in_x0), (in_x1, max_x)) if skip_mid else ((min_x, max_x),)
            )
            for rx0, rx1 in x_ranges:
                for x in range(rx0, rx1):
                    dx = abs((x + 0.5) - cx) - bx
                    dx_pos = dx if dx > 0.0 else 0.0
                    outside = math.hypot(dx_pos, dy_pos)
                    inside = dx if dx > dy else dy
                    if inside > 0.0:
                        inside = 0.0
                    sd = abs(outside + inside - r) - hw
                    cov = 0.5 - sd
                    if cov <= 0.0:
                        continue
                    if cov > 1.0:
                        cov = 1.0
                    a = cov * alpha
                    idx = (row_off + x) * 3
                    inv = 1.0 - a
                    buf[idx] = int(buf[idx] * inv + cr * a + 0.5)
                    buf[idx + 1] = int(buf[idx + 1] * inv + cg * a + 0.5)
                    buf[idx + 2] = int(buf[idx + 2] * inv + cb * a + 0.5)

    def fill_circle(
        self,
        cx: float,
        cy: float,
        r: float,
        color: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        if r <= 0.0 or alpha <= 0.0:
            return
        px0 = max(0, int(math.floor(cx - r)) - 1)
        px1 = min(self.w, int(math.ceil(cx + r)) + 1)
        py0 = max(0, int(math.floor(cy - r)) - 1)
        py1 = min(self.h, int(math.ceil(cy + r)) + 1)
        buf = self.buf
        w = self.w
        cr, cg, cb = color
        for y in range(py0, py1):
            dy = (y + 0.5) - cy
            dy2 = dy * dy
            row_off = y * w
            for x in range(px0, px1):
                dx = (x + 0.5) - cx
                d = math.sqrt(dx * dx + dy2)
                cov = 0.5 - (d - r)
                if cov <= 0.0:
                    continue
                if cov > 1.0:
                    cov = 1.0
                a = cov * alpha
                idx = (row_off + x) * 3
                if a >= 0.999:
                    buf[idx] = cr
                    buf[idx + 1] = cg
                    buf[idx + 2] = cb
                else:
                    inv = 1.0 - a
                    buf[idx] = int(buf[idx] * inv + cr * a + 0.5)
                    buf[idx + 1] = int(buf[idx + 1] * inv + cg * a + 0.5)
                    buf[idx + 2] = int(buf[idx + 2] * inv + cb * a + 0.5)

    def stroke_circle(
        self,
        cx: float,
        cy: float,
        r: float,
        width: float,
        color: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        hw = width * 0.5
        outer = r + hw + 1.5
        px0 = max(0, int(math.floor(cx - outer)))
        px1 = min(self.w, int(math.ceil(cx + outer)))
        py0 = max(0, int(math.floor(cy - outer)))
        py1 = min(self.h, int(math.ceil(cy + outer)))
        buf = self.buf
        w = self.w
        cr, cg, cb = color
        for y in range(py0, py1):
            dy = (y + 0.5) - cy
            dy2 = dy * dy
            row_off = y * w
            for x in range(px0, px1):
                dx = (x + 0.5) - cx
                d = math.sqrt(dx * dx + dy2)
                sd = abs(d - r) - hw
                cov = 0.5 - sd
                if cov <= 0.0:
                    continue
                if cov > 1.0:
                    cov = 1.0
                a = cov * alpha
                idx = (row_off + x) * 3
                inv = 1.0 - a
                buf[idx] = int(buf[idx] * inv + cr * a + 0.5)
                buf[idx + 1] = int(buf[idx + 1] * inv + cg * a + 0.5)
                buf[idx + 2] = int(buf[idx + 2] * inv + cb * a + 0.5)

    def draw_line(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        width: float,
        color: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        hw = width * 0.5
        pad = hw + 1.5
        px0 = max(0, int(math.floor(min(x0, x1) - pad)))
        px1 = min(self.w, int(math.ceil(max(x0, x1) + pad)))
        py0 = max(0, int(math.floor(min(y0, y1) - pad)))
        py1 = min(self.h, int(math.ceil(max(y0, y1) + pad)))
        dx = x1 - x0
        dy = y1 - y0
        len2 = dx * dx + dy * dy
        inv_len2 = 1.0 / len2 if len2 > 1e-9 else 0.0
        buf = self.buf
        w = self.w
        cr, cg, cb = color
        for y in range(py0, py1):
            py = y + 0.5
            row_off = y * w
            for x in range(px0, px1):
                px = x + 0.5
                t = ((px - x0) * dx + (py - y0) * dy) * inv_len2
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                qx = px - (x0 + t * dx)
                qy = py - (y0 + t * dy)
                sd = math.sqrt(qx * qx + qy * qy) - hw
                cov = 0.5 - sd
                if cov <= 0.0:
                    continue
                if cov > 1.0:
                    cov = 1.0
                a = cov * alpha
                idx = (row_off + x) * 3
                inv = 1.0 - a
                buf[idx] = int(buf[idx] * inv + cr * a + 0.5)
                buf[idx + 1] = int(buf[idx + 1] * inv + cg * a + 0.5)
                buf[idx + 2] = int(buf[idx + 2] * inv + cb * a + 0.5)

    def draw_polyline(
        self,
        pts: list[tuple[float, float]],
        width: float,
        color: tuple[int, int, int],
        alpha: float = 1.0,
        clip_circle: tuple[float, float, float] | None = None,
    ) -> None:
        if len(pts) < 2:
            return
        hw = width * 0.5
        pad = hw + 1.5
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        px0 = max(0, int(math.floor(min(xs) - pad)))
        px1 = min(self.w, int(math.ceil(max(xs) + pad)))
        py0 = max(0, int(math.floor(min(ys) - pad)))
        py1 = min(self.h, int(math.ceil(max(ys) + pad)))

        segs = []
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            dx = x1 - x0
            dy = y1 - y0
            len2 = dx * dx + dy * dy
            inv = 1.0 / len2 if len2 > 1e-9 else 0.0
            segs.append((x0, y0, dx, dy, inv))

        buf = self.buf
        w = self.w
        cr, cg, cb = color
        for y in range(py0, py1):
            py = y + 0.5
            row_off = y * w
            for x in range(px0, px1):
                px = x + 0.5
                clip_cov = 1.0
                if clip_circle is not None:
                    ccx, ccy, ccr = clip_circle
                    clip_cov = 0.5 - (math.hypot(px - ccx, py - ccy) - ccr)
                    if clip_cov <= 0.0:
                        continue
                    if clip_cov > 1.0:
                        clip_cov = 1.0
                min_d2 = 1e12
                for x0, y0, dx, dy, inv in segs:
                    t = ((px - x0) * dx + (py - y0) * dy) * inv
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    qx = px - (x0 + t * dx)
                    qy = py - (y0 + t * dy)
                    d2 = qx * qx + qy * qy
                    if d2 < min_d2:
                        min_d2 = d2
                sd = math.sqrt(min_d2) - hw
                cov = 0.5 - sd
                if cov <= 0.0:
                    continue
                if cov > 1.0:
                    cov = 1.0
                a = cov * alpha * clip_cov
                idx = (row_off + x) * 3
                inv_a = 1.0 - a
                buf[idx] = int(buf[idx] * inv_a + cr * a + 0.5)
                buf[idx + 1] = int(buf[idx + 1] * inv_a + cg * a + 0.5)
                buf[idx + 2] = int(buf[idx + 2] * inv_a + cb * a + 0.5)

    def fill_polygon(
        self,
        pts: list[tuple[float, float]],
        color: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        n = len(pts)
        if n < 3 or alpha <= 0.0:
            return
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        px0 = max(0, int(math.floor(min(xs))) - 1)
        px1 = min(self.w, int(math.ceil(max(xs))) + 1)
        py0 = max(0, int(math.floor(min(ys))) - 1)
        py1 = min(self.h, int(math.ceil(max(ys))) + 1)

        edges = []
        for i in range(n):
            x0, y0 = pts[i]
            x1, y1 = pts[(i + 1) % n]
            dx = x1 - x0
            dy = y1 - y0
            len2 = dx * dx + dy * dy
            inv = 1.0 / len2 if len2 > 1e-9 else 0.0
            edges.append((x0, y0, x1, y1, dx, dy, inv))

        buf = self.buf
        w = self.w
        cr, cg, cb = color
        for y in range(py0, py1):
            py = y + 0.5
            row_off = y * w
            for x in range(px0, px1):
                px = x + 0.5
                min_d2 = 1e12
                inside = False
                for x0, y0, x1, y1, dx, dy, inv in edges:
                    t = ((px - x0) * dx + (py - y0) * dy) * inv
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    qx = px - (x0 + t * dx)
                    qy = py - (y0 + t * dy)
                    d2 = qx * qx + qy * qy
                    if d2 < min_d2:
                        min_d2 = d2
                    if (y0 > py) != (y1 > py):
                        ix = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
                        if px < ix:
                            inside = not inside
                d = math.sqrt(min_d2)
                sd = -d if inside else d
                cov = 0.5 - sd
                if cov <= 0.0:
                    continue
                if cov > 1.0:
                    cov = 1.0
                a = cov * alpha
                idx = (row_off + x) * 3
                if a >= 0.999:
                    buf[idx] = cr
                    buf[idx + 1] = cg
                    buf[idx + 2] = cb
                else:
                    inv_a = 1.0 - a
                    buf[idx] = int(buf[idx] * inv_a + cr * a + 0.5)
                    buf[idx + 1] = int(buf[idx + 1] * inv_a + cg * a + 0.5)
                    buf[idx + 2] = int(buf[idx + 2] * inv_a + cb * a + 0.5)

    def blit_mask(
        self,
        ox: int,
        oy: int,
        mw: int,
        mh: int,
        mask: bytes,
        color: tuple[int, int, int],
        alpha: float = 1.0,
    ) -> None:
        buf = self.buf
        w = self.w
        h = self.h
        cr, cg, cb = color
        scale = alpha / 255.0
        y_start = max(0, -oy)
        y_end = min(mh, h - oy)
        x_start = max(0, -ox)
        x_end = min(mw, w - ox)
        for my in range(y_start, y_end):
            m_row = my * mw
            c_row = (oy + my) * w + ox
            for mx in range(x_start, x_end):
                v = mask[m_row + mx]
                if v == 0:
                    continue
                a = v * scale
                idx = (c_row + mx) * 3
                if a >= 0.999:
                    buf[idx] = cr
                    buf[idx + 1] = cg
                    buf[idx + 2] = cb
                else:
                    inv = 1.0 - a
                    buf[idx] = int(buf[idx] * inv + cr * a + 0.5)
                    buf[idx + 1] = int(buf[idx + 1] * inv + cg * a + 0.5)
                    buf[idx + 2] = int(buf[idx + 2] * inv + cb * a + 0.5)

    def encode_png(self) -> bytes:
        """Encode canvas to a deterministic RGB PNG with Sub row filtering."""
        w = self.w
        h = self.h
        stride = w * 3
        raw = bytearray()
        buf = self.buf
        for y in range(h):
            row = bytes(buf[y * stride : (y + 1) * stride])
            filtered = bytearray(stride + 1)
            filtered[0] = 1
            filtered[1] = row[0]
            filtered[2] = row[1]
            filtered[3] = row[2]
            for i in range(3, stride):
                filtered[i + 1] = (row[i] - row[i - 3]) & 0xFF
            raw.extend(filtered)

        def chunk(tag: bytes, data: bytes) -> bytes:
            crc = zlib.crc32(tag)
            crc = zlib.crc32(data, crc) & 0xFFFFFFFF
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        compressed = zlib.compress(bytes(raw), level=9)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", compressed)
            + chunk(b"IEND", b"")
        )


# ---------------------------------------------------------------------------
# Known-Good Pure-Python SDF Vector Font (Uniform Single-Baseline Normalized)
# ---------------------------------------------------------------------------

def _build_glyphs() -> dict[str, tuple[float, list[tuple]]]:
    g: dict[str, tuple[float, list[tuple]]] = {}

    # ---- UPPERCASE A-Z (strictly baseline 0.00 to cap 1.00) ----
    g["A"] = (0.68, [
        ("C", 0.06, 0.00, 0.34, 1.00),
        ("C", 0.34, 1.00, 0.62, 0.00),
        ("B", 0.16, 0.32, 0.52, 0.32),
    ])
    g["B"] = (0.64, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("C", 0.10, 1.00, 0.35, 1.00),
        ("A", 0.35, 0.76, 0.21, 0.24, -90, 90),
        ("C", 0.10, 0.52, 0.37, 0.52),
        ("A", 0.37, 0.26, 0.23, 0.26, -90, 90),
        ("C", 0.10, 0.00, 0.37, 0.00),
    ])
    g["C"] = (0.68, [
        ("A", 0.38, 0.50, 0.30, 0.50, 42, 318),
    ])
    g["D"] = (0.70, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("C", 0.10, 1.00, 0.30, 1.00),
        ("A", 0.30, 0.50, 0.32, 0.50, -90, 90),
        ("C", 0.10, 0.00, 0.30, 0.00),
    ])
    g["E"] = (0.58, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("B", 0.07, 1.00, 0.52, 1.00),
        ("B", 0.07, 0.51, 0.46, 0.51),
        ("B", 0.07, 0.00, 0.53, 0.00),
    ])
    g["F"] = (0.55, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("B", 0.07, 1.00, 0.50, 1.00),
        ("B", 0.07, 0.51, 0.44, 0.51),
    ])
    g["G"] = (0.72, [
        ("A", 0.39, 0.50, 0.31, 0.50, 40, 326),
        ("B", 0.39, 0.45, 0.66, 0.45),
        ("B", 0.65, 0.45, 0.65, 0.00),
    ])
    g["H"] = (0.70, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("B", 0.60, 0.00, 0.60, 1.00),
        ("B", 0.10, 0.51, 0.60, 0.51),
    ])
    g["I"] = (0.28, [
        ("B", 0.14, 0.00, 0.14, 1.00),
    ])
    g["J"] = (0.50, [
        ("B", 0.39, 1.00, 0.39, 0.27),
        ("A", 0.21, 0.27, 0.18, 0.27, 195, 360),
    ])
    g["K"] = (0.65, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("C", 0.11, 0.40, 0.58, 1.00),
        ("C", 0.27, 0.60, 0.60, 0.00),
    ])
    g["L"] = (0.54, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("B", 0.07, 0.00, 0.50, 0.00),
    ])
    g["M"] = (0.86, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("C", 0.10, 1.00, 0.43, 0.16),
        ("C", 0.43, 0.16, 0.76, 1.00),
        ("B", 0.76, 0.00, 0.76, 1.00),
    ])
    g["N"] = (0.72, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("C", 0.10, 1.00, 0.62, 0.00),
        ("B", 0.62, 0.00, 0.62, 1.00),
    ])
    g["O"] = (0.74, [
        ("A", 0.37, 0.50, 0.31, 0.50, 0, 360),
    ])
    g["P"] = (0.62, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("C", 0.10, 1.00, 0.35, 1.00),
        ("A", 0.35, 0.73, 0.22, 0.27, -90, 90),
        ("C", 0.10, 0.46, 0.35, 0.46),
    ])
    g["Q"] = (0.74, [
        ("A", 0.37, 0.50, 0.31, 0.50, 0, 360),
        ("C", 0.44, 0.24, 0.68, -0.06),
    ])
    g["R"] = (0.65, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("C", 0.10, 1.00, 0.35, 1.00),
        ("A", 0.35, 0.74, 0.22, 0.26, -90, 90),
        ("C", 0.10, 0.48, 0.35, 0.48),
        ("C", 0.36, 0.48, 0.59, 0.00),
    ])
    g["S"] = (0.62, [
        ("A", 0.31, 0.75, 0.22, 0.25, 22, 248),
        ("Q", 0.23, 0.52, 0.31, 0.49, 0.40, 0.46),
        ("A", 0.31, 0.25, 0.24, 0.25, -158, 68),
    ])
    g["T"] = (0.60, [
        ("B", 0.04, 1.00, 0.56, 1.00),
        ("B", 0.30, 0.00, 0.30, 1.00),
    ])
    g["U"] = (0.70, [
        ("B", 0.10, 1.00, 0.10, 0.32),
        ("A", 0.35, 0.32, 0.25, 0.32, 180, 360),
        ("B", 0.60, 0.32, 0.60, 1.00),
    ])
    g["V"] = (0.66, [
        ("C", 0.06, 1.00, 0.33, 0.00),
        ("C", 0.33, 0.00, 0.60, 1.00),
    ])
    g["W"] = (0.94, [
        ("C", 0.05, 1.00, 0.24, 0.00),
        ("C", 0.24, 0.00, 0.47, 0.80),
        ("C", 0.47, 0.80, 0.70, 0.00),
        ("C", 0.70, 0.00, 0.89, 1.00),
    ])
    g["X"] = (0.64, [
        ("C", 0.07, 1.00, 0.57, 0.00),
        ("C", 0.57, 1.00, 0.07, 0.00),
    ])
    g["Y"] = (0.62, [
        ("C", 0.06, 1.00, 0.31, 0.48),
        ("C", 0.56, 1.00, 0.31, 0.48),
        ("B", 0.31, 0.48, 0.31, 0.00),
    ])
    g["Z"] = (0.60, [
        ("B", 0.06, 1.00, 0.54, 1.00),
        ("C", 0.54, 1.00, 0.06, 0.00),
        ("B", 0.06, 0.00, 0.54, 0.00),
    ])

    # ---- LOWERCASE a-z (strictly baseline 0.00 to x-height 0.70) ----
    g["a"] = (0.58, [
        ("A", 0.29, 0.50, 0.20, 0.20, 0, 150),
        ("B", 0.49, 0.50, 0.49, 0.00),
        ("C", 0.49, 0.38, 0.26, 0.38),
        ("A", 0.26, 0.19, 0.20, 0.19, 90, 292),
        ("Q", 0.34, 0.00, 0.45, 0.04, 0.49, 0.16),
    ])
    g["b"] = (0.60, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("A", 0.31, 0.35, 0.22, 0.35, -135, 135),
        ("Q", 0.15, 0.60, 0.11, 0.54, 0.10, 0.46),
        ("Q", 0.15, 0.09, 0.11, 0.16, 0.10, 0.24),
    ])
    g["c"] = (0.52, [
        ("A", 0.29, 0.35, 0.23, 0.35, 42, 318),
    ])
    g["d"] = (0.60, [
        ("B", 0.50, 0.00, 0.50, 1.00),
        ("A", 0.29, 0.35, 0.22, 0.35, 45, 315),
        ("Q", 0.45, 0.60, 0.49, 0.54, 0.50, 0.46),
        ("Q", 0.45, 0.09, 0.49, 0.16, 0.50, 0.24),
    ])
    g["e"] = (0.57, [
        ("A", 0.29, 0.35, 0.23, 0.35, 0, 322),
        ("C", 0.07, 0.37, 0.52, 0.37),
    ])
    g["f"] = (0.39, [
        ("B", 0.18, 0.00, 0.18, 0.84),
        ("A", 0.30, 0.84, 0.12, 0.16, 70, 180),
        ("B", 0.05, 0.68, 0.35, 0.68),
    ])
    g["g"] = (0.58, [
        ("A", 0.28, 0.35, 0.21, 0.35, 0, 360),
        ("B", 0.49, 0.70, 0.49, -0.05),
        ("A", 0.28, -0.05, 0.21, 0.20, 200, 360),
    ])
    g["h"] = (0.58, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("A", 0.30, 0.48, 0.20, 0.22, 0, 165),
        ("B", 0.50, 0.48, 0.50, 0.00),
    ])
    g["i"] = (0.28, [
        ("B", 0.14, 0.00, 0.14, 0.70),
        ("D", 0.14, 0.92, 1.28),
    ])
    g["j"] = (0.30, [
        ("B", 0.17, 0.70, 0.17, -0.08),
        ("A", 0.04, -0.08, 0.13, 0.18, 255, 360),
        ("D", 0.17, 0.92, 1.28),
    ])
    g["k"] = (0.54, [
        ("B", 0.10, 0.00, 0.10, 1.00),
        ("C", 0.11, 0.26, 0.47, 0.69),
        ("C", 0.24, 0.42, 0.49, 0.00),
    ])
    g["l"] = (0.28, [
        ("B", 0.14, 0.00, 0.14, 1.00),
    ])
    g["m"] = (0.86, [
        ("B", 0.10, 0.00, 0.10, 0.70),
        ("A", 0.27, 0.49, 0.17, 0.21, 0, 165),
        ("B", 0.44, 0.49, 0.44, 0.00),
        ("A", 0.61, 0.49, 0.17, 0.21, 0, 165),
        ("B", 0.78, 0.49, 0.78, 0.00),
    ])
    g["n"] = (0.58, [
        ("B", 0.10, 0.00, 0.10, 0.70),
        ("A", 0.30, 0.48, 0.20, 0.22, 0, 165),
        ("B", 0.50, 0.48, 0.50, 0.00),
    ])
    g["o"] = (0.58, [
        ("A", 0.29, 0.35, 0.23, 0.35, 0, 360),
    ])
    g["p"] = (0.60, [
        ("B", 0.10, -0.25, 0.10, 0.70),
        ("A", 0.31, 0.35, 0.22, 0.35, -135, 135),
        ("Q", 0.15, 0.60, 0.11, 0.54, 0.10, 0.46),
        ("Q", 0.15, 0.09, 0.11, 0.16, 0.10, 0.24),
    ])
    g["q"] = (0.60, [
        ("B", 0.50, -0.25, 0.50, 0.70),
        ("A", 0.29, 0.35, 0.22, 0.35, 45, 315),
        ("Q", 0.45, 0.60, 0.49, 0.54, 0.50, 0.46),
        ("Q", 0.45, 0.09, 0.49, 0.16, 0.50, 0.24),
    ])
    g["r"] = (0.40, [
        ("B", 0.11, 0.00, 0.11, 0.70),
        ("A", 0.28, 0.49, 0.17, 0.21, 75, 172),
    ])
    g["s"] = (0.50, [
        ("A", 0.25, 0.525, 0.17, 0.175, 20, 246),
        ("Q", 0.18, 0.37, 0.25, 0.35, 0.32, 0.33),
        ("A", 0.25, 0.175, 0.18, 0.175, -160, 68),
    ])
    g["t"] = (0.39, [
        ("B", 0.17, 0.90, 0.17, 0.15),
        ("A", 0.29, 0.15, 0.12, 0.15, 180, 275),
        ("B", 0.05, 0.68, 0.34, 0.68),
    ])
    g["u"] = (0.58, [
        ("B", 0.10, 0.70, 0.10, 0.22),
        ("A", 0.29, 0.22, 0.19, 0.22, 180, 345),
        ("B", 0.49, 0.70, 0.49, 0.00),
    ])
    g["v"] = (0.52, [
        ("C", 0.05, 0.69, 0.26, 0.00),
        ("C", 0.26, 0.00, 0.47, 0.69),
    ])
    g["w"] = (0.78, [
        ("C", 0.05, 0.69, 0.21, 0.00),
        ("C", 0.21, 0.00, 0.39, 0.58),
        ("C", 0.39, 0.58, 0.57, 0.00),
        ("C", 0.57, 0.00, 0.73, 0.69),
    ])
    g["x"] = (0.52, [
        ("C", 0.06, 0.69, 0.46, 0.00),
        ("C", 0.46, 0.69, 0.06, 0.00),
    ])
    g["y"] = (0.52, [
        ("C", 0.05, 0.69, 0.26, 0.03),
        ("C", 0.47, 0.69, 0.17, -0.22),
        ("Q", 0.17, -0.22, 0.12, -0.25, 0.06, -0.24),
    ])
    g["z"] = (0.49, [
        ("B", 0.06, 0.69, 0.43, 0.69),
        ("C", 0.43, 0.69, 0.06, 0.00),
        ("B", 0.06, 0.00, 0.44, 0.00),
    ])

    # ---- DIGITS 0-9 (strictly baseline 0.00 to 1.00) ----
    g["0"] = (0.62, [
        ("A", 0.31, 0.50, 0.24, 0.50, 0, 360),
    ])
    g["1"] = (0.48, [
        ("C", 0.10, 0.79, 0.28, 1.00),
        ("B", 0.28, 1.00, 0.28, 0.00),
        ("B", 0.10, 0.00, 0.44, 0.00),
    ])
    g["2"] = (0.60, [
        ("A", 0.30, 0.74, 0.22, 0.26, -25, 170),
        ("Q", 0.50, 0.62, 0.40, 0.40, 0.08, 0.00),
        ("B", 0.08, 0.00, 0.54, 0.00),
    ])
    g["3"] = (0.60, [
        ("A", 0.29, 0.75, 0.21, 0.25, -90, 160),
        ("A", 0.30, 0.25, 0.23, 0.25, -165, 90),
    ])
    g["4"] = (0.62, [
        ("C", 0.44, 1.00, 0.06, 0.30),
        ("B", 0.06, 0.30, 0.56, 0.30),
        ("B", 0.44, 1.00, 0.44, 0.00),
    ])
    g["5"] = (0.60, [
        ("B", 0.51, 1.00, 0.13, 1.00),
        ("C", 0.13, 1.00, 0.11, 0.55),
        ("Q", 0.11, 0.55, 0.20, 0.65, 0.33, 0.63),
        ("A", 0.30, 0.31, 0.23, 0.31, -155, 82),
    ])
    g["6"] = (0.60, [
        ("A", 0.31, 0.30, 0.23, 0.30, 0, 360),
        ("Q", 0.08, 0.30, 0.08, 0.96, 0.34, 1.00),
        ("Q", 0.34, 1.00, 0.46, 1.00, 0.51, 0.88),
    ])
    g["7"] = (0.58, [
        ("B", 0.06, 1.00, 0.53, 1.00),
        ("C", 0.53, 1.00, 0.20, 0.00),
    ])
    g["8"] = (0.62, [
        ("A", 0.31, 0.75, 0.21, 0.25, 0, 360),
        ("A", 0.31, 0.25, 0.24, 0.25, 0, 360),
    ])
    g["9"] = (0.60, [
        ("A", 0.29, 0.70, 0.23, 0.30, 0, 360),
        ("Q", 0.52, 0.70, 0.52, 0.04, 0.26, 0.00),
        ("Q", 0.26, 0.00, 0.14, 0.00, 0.09, 0.12),
    ])

    # ---- PUNCTUATION & SYMBOLS ----
    g[" "] = (0.28, [])
    g["."] = (0.26, [("D", 0.13, 0.06, 1.32)])
    g[","] = (0.26, [
        ("D", 0.13, 0.07, 1.28),
        ("Q", 0.14, 0.06, 0.14, -0.07, 0.07, -0.15),
    ])
    g[":"] = (0.28, [
        ("D", 0.14, 0.58, 1.28),
        ("D", 0.14, 0.07, 1.28),
    ])
    g["'"] = (0.22, [
        ("B", 0.11, 0.74, 0.11, 1.00),
    ])
    g["-"] = (0.36, [
        ("B", 0.06, 0.39, 0.30, 0.39),
    ])
    g["–"] = (0.48, [
        ("B", 0.06, 0.39, 0.42, 0.39),
    ])
    g["·"] = (0.34, [
        ("D", 0.17, 0.45, 1.35),
    ])
    g["/"] = (0.44, [
        ("C", 0.38, 1.04, 0.06, -0.08),
    ])
    g["+"] = (0.56, [
        ("B", 0.08, 0.46, 0.48, 0.46),
        ("B", 0.28, 0.24, 0.28, 0.68),
    ])
    g["|"] = (0.28, [
        ("B", 0.14, -0.10, 0.14, 1.05),
    ])
    g["$"] = (0.62, [
        ("A", 0.31, 0.72, 0.21, 0.22, 22, 260),
        ("A", 0.31, 0.28, 0.22, 0.23, -158, 82),
        ("B", 0.31, -0.10, 0.31, 1.08),
    ])
    g["¥"] = (0.62, [
        ("C", 0.07, 1.00, 0.31, 0.49),
        ("C", 0.55, 1.00, 0.31, 0.49),
        ("B", 0.31, 0.49, 0.31, 0.00),
        ("B", 0.10, 0.42, 0.52, 0.42),
        ("B", 0.10, 0.23, 0.52, 0.23),
    ])
    g["("] = (0.34, [
        ("Q", 0.26, 1.05, 0.06, 0.48, 0.26, -0.12),
    ])
    g[")"] = (0.34, [
        ("Q", 0.08, 1.05, 0.28, 0.48, 0.08, -0.12),
    ])
    g["!"] = (0.28, [
        ("B", 0.14, 1.00, 0.14, 0.28),
        ("D", 0.14, 0.06, 1.30),
    ])
    return g


GLYPHS = _build_glyphs()

KERNING: dict[tuple[str, str], float] = {
    ("A", "V"): -0.06, ("A", "W"): -0.05, ("A", "Y"): -0.07, ("A", "T"): -0.06,
    ("F", "A"): -0.06, ("L", "T"): -0.06, ("L", "V"): -0.06, ("L", "W"): -0.05,
    ("L", "Y"): -0.07, ("P", "A"): -0.06, ("T", "A"): -0.06, ("T", "O"): -0.04,
    ("T", "o"): -0.06, ("T", "r"): -0.05, ("T", "e"): -0.06, ("T", "h"): -0.02,
    ("T", "i"): -0.02, ("T", "a"): -0.06, ("V", "A"): -0.06, ("W", "A"): -0.05,
    ("W", "O"): -0.04, ("W", "a"): -0.06, ("W", "e"): -0.05, ("W", "o"): -0.05,
    ("Y", "A"): -0.07, ("Y", "e"): -0.06, ("Y", "o"): -0.06, ("r", "."): -0.06,
    ("r", ","): -0.06, ("f", "o"): -0.02, ("f", "a"): -0.02, ("y", "."): -0.05,
    ("y", ","): -0.05, ("w", "."): -0.04, ("v", "."): -0.04, ("1", "6"): -0.03,
    ("1", "9"): -0.02, ("2", "0"): -0.02, ("6", "0"): -0.01, ("o", "v"): -0.02,
    ("K", "i"): -0.02, ("B", "u"): -0.02, ("W", "h"): -0.02,
}


def _compile_glyph(prims: list[tuple]) -> tuple[list[tuple], list[tuple], list[tuple]]:
    """Expand Bezier/arc primitives into flat bars, capsules, and dots."""
    bars: list[tuple] = []
    caps: list[tuple] = []
    dots: list[tuple] = []

    def add_bar(x0: float, y0: float, x1: float, y1: float) -> None:
        dx = x1 - x0
        dy = y1 - y0
        length = math.hypot(dx, dy)
        if length < 1e-6:
            return
        ux = dx / length
        uy = dy / length
        # Align vertical stems touching baseline (0.00) or cap/x-height (0.70/1.00)
        # so their outer edge matches horizontal bars and curves flush.
        is_vert = abs(dx) < 1e-6
        ext0 = is_vert and y0 in (0.0, 0.70, 1.00)
        ext1 = is_vert and y1 in (0.0, 0.70, 1.00)
        bars.append((x0, y0, ux, uy, length * 0.5, ext0, ext1))

    def add_cap(x0: float, y0: float, x1: float, y1: float) -> None:
        dx = x1 - x0
        dy = y1 - y0
        len2 = dx * dx + dy * dy
        inv = 1.0 / len2 if len2 > 1e-9 else 0.0
        caps.append((x0, y0, dx, dy, inv))

    for p in prims:
        kind = p[0]
        if kind == "B":
            add_bar(p[1], p[2], p[3], p[4])
        elif kind == "C":
            add_cap(p[1], p[2], p[3], p[4])
        elif kind == "D":
            dots.append((p[1], p[2], p[3]))
        elif kind == "Q":
            _, x0, y0, cx, cy, x1, y1 = p
            steps = 10
            px, py = x0, y0
            for i in range(1, steps + 1):
                t = i / steps
                mt = 1.0 - t
                nx = mt * mt * x0 + 2.0 * mt * t * cx + t * t * x1
                ny = mt * mt * y0 + 2.0 * mt * t * cy + t * t * y1
                add_cap(px, py, nx, ny)
                px, py = nx, ny
        elif kind == "A":
            _, cx, cy, rx, ry, a0, a1 = p
            steps = max(10, int(abs(a1 - a0) / 15.0) + 1)
            r0 = math.radians(a0)
            px = cx + rx * math.cos(r0)
            py = cy + ry * math.sin(r0)
            for i in range(1, steps + 1):
                rad = math.radians(a0 + (a1 - a0) * (i / steps))
                nx = cx + rx * math.cos(rad)
                ny = cy + ry * math.sin(rad)
                add_cap(px, py, nx, ny)
                px, py = nx, ny
    return bars, caps, dots


COMPILED_GLYPHS = {ch: _compile_glyph(prims) for ch, (_, prims) in GLYPHS.items()}

PIL_REGULAR_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
)

PIL_BOLD_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
)


class FontEngine:
    """Self-contained SDF font renderer with optional Pillow /usr/share/fonts support."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, int, int], tuple[int, int, int, int, bytes]] = {}
        self._pil_reg: str | None = None
        self._pil_bold: str | None = None
        self._pil_fonts: dict[tuple[bool, int], object] = {}
        if _HAS_PIL:
            for p in PIL_REGULAR_PATHS:
                if os.path.isfile(p):
                    self._pil_reg = p
                    break
            for p in PIL_BOLD_PATHS:
                if os.path.isfile(p):
                    self._pil_bold = p
                    break

    def _get_pil_font(self, bold: bool, size: float):
        sz = max(6, int(round(size)))
        key = (bold, sz)
        font = self._pil_fonts.get(key)
        if font is None:
            path = self._pil_bold if bold else self._pil_reg
            if path is not None:
                try:
                    font = _PILImageFont.truetype(path, size=sz)
                except OSError:
                    font = None
            if font is None:
                font = _PILImageFont.load_default()
            self._pil_fonts[key] = font
        return font

    @staticmethod
    def _pil_width(ttf, text: str) -> float:
        if hasattr(ttf, "getlength"):
            return float(ttf.getlength(text))
        bbox = ttf.getbbox(text)
        return float(bbox[2] - bbox[0]) if bbox else 0.0

    def _rasterize(
        self, ch: str, size: float, weight: float
    ) -> tuple[int, int, int, int, bytes]:
        key = (ch, int(round(size * 4)), int(round(weight * 1000)))
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        if ch not in COMPILED_GLYPHS:
            res = (0, 0, 0, 0, b"")
            self._cache[key] = res
            return res

        bars, caps, dots = COMPILED_GLYPHS[ch]
        if not bars and not caps and not dots:
            res = (0, 0, 0, 0, b"")
            self._cache[key] = res
            return res

        adv = GLYPHS[ch][0]
        r_px = max(0.58, size * weight * 0.5)
        pad = int(math.ceil(r_px)) + 2

        min_x = int(math.floor(-0.10 * size)) - pad
        max_x = int(math.ceil((adv + 0.14) * size)) + pad
        min_y = int(math.floor(-1.14 * size)) - pad
        max_y = int(math.ceil(0.32 * size)) + pad

        mw = max(1, max_x - min_x)
        mh = max(1, max_y - min_y)
        mask = bytearray(mw * mh)

        s_bars = []
        for x0, y0, ux, uy, half_l, ext0, ext1 in bars:
            bx0 = x0 * size
            by0 = -y0 * size
            bux = ux
            buy = -uy
            hl = half_l * size
            if ext0:
                bx0 -= bux * r_px
                by0 -= buy * r_px
                hl += r_px * 0.5
            if ext1:
                hl += r_px * 0.5
            s_bars.append((bx0, by0, bux, buy, hl))

        s_caps = [
            (x0 * size, -y0 * size, dx * size, -dy * size, inv / (size * size))
            for (x0, y0, dx, dy, inv) in caps
        ]
        s_dots = [
            (cx * size, -cy * size, r_px * r_mul)
            for (cx, cy, r_mul) in dots
        ]

        aa_width = 0.92 if size < 18.0 else 1.05
        inv_aa = 1.0 / aa_width

        for iy in range(mh):
            py = min_y + iy + 0.5
            row_off = iy * mw
            for ix in range(mw):
                px = min_x + ix + 0.5
                min_sd = 1e9

                for x0, y0, ux, uy, half_l in s_bars:
                    vx = px - x0
                    vy = py - y0
                    proj = vx * ux + vy * uy
                    perp = abs(vx * (-uy) + vy * ux)
                    lx = abs(proj - half_l) - half_l
                    ly = perp - r_px
                    if lx > 0.0 and ly > 0.0:
                        sd = math.sqrt(lx * lx + ly * ly)
                    else:
                        sd = lx if lx > ly else ly
                    if sd < min_sd:
                        min_sd = sd

                for x0, y0, dx, dy, inv in s_caps:
                    t = ((px - x0) * dx + (py - y0) * dy) * inv
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    qx = px - (x0 + t * dx)
                    qy = py - (y0 + t * dy)
                    sd = math.sqrt(qx * qx + qy * qy) - r_px
                    if sd < min_sd:
                        min_sd = sd

                for cx, cy, rd in s_dots:
                    sd = math.hypot(px - cx, py - cy) - rd
                    if sd < min_sd:
                        min_sd = sd

                cov = 0.5 - min_sd * inv_aa
                if cov > 0.0:
                    if cov >= 1.0:
                        mask[row_off + ix] = 255
                    else:
                        mask[row_off + ix] = int((cov ** 0.88) * 255.0 + 0.5)

        res = (min_x, min_y, mw, mh, bytes(mask))
        self._cache[key] = res
        return res

    def measure(
        self, text: str, size: float, tracking: float = 0.03, bold: bool = False
    ) -> float:
        if not text:
            return 0.0
        if _HAS_PIL:
            ttf = self._get_pil_font(bold, size)
            return self._pil_width(ttf, text)
        x = 0.0
        prev = ""
        for i, ch in enumerate(text):
            if prev:
                x += KERNING.get((prev, ch), 0.0) * size
            adv = GLYPHS.get(ch, GLYPHS[" "])[0]
            x += adv * size
            if i < len(text) - 1:
                x += tracking * size
            prev = ch
        return x

    def draw(
        self,
        canvas: Canvas,
        text: str,
        x: float,
        baseline_y: float,
        size: float,
        weight: float,
        color: tuple[int, int, int],
        tracking: float = 0.03,
        align: str = "left",
        alpha: float = 1.0,
    ) -> float:
        if not text:
            return 0.0
        bold = weight >= 0.115
        total_w = self.measure(text, size, tracking=tracking, bold=bold)
        draw_x = x
        if align == "center":
            draw_x -= total_w * 0.5
        elif align == "right":
            draw_x -= total_w

        by = int(round(baseline_y))
        if _HAS_PIL:
            ttf = self._get_pil_font(bold, size)
            pad_x = 12
            asc = int(math.ceil(size * 1.35)) + 6
            desc = int(math.ceil(size * 0.45)) + 6
            mw = max(1, int(math.ceil(total_w)) + pad_x * 2)
            mh = asc + desc
            img = _PILImage.new("L", (mw, mh), 0)
            drawer = _PILImageDraw.Draw(img)
            if isinstance(ttf, _PILImageFont.FreeTypeFont):
                drawer.text((pad_x, asc), text, font=ttf, fill=255, anchor="ls")
            else:
                bbox = ttf.getbbox(text) if hasattr(ttf, "getbbox") else (0, 0, 0, 10)
                top_y = asc - (bbox[3] - bbox[1])
                drawer.text((pad_x, top_y), text, font=ttf, fill=255)
            canvas.blit_mask(
                int(round(draw_x)) - pad_x, by - asc, mw, mh, img.tobytes(), color, alpha
            )
            return total_w

        cur_x = draw_x
        prev = ""
        for i, ch in enumerate(text):
            if prev:
                cur_x += KERNING.get((prev, ch), 0.0) * size
            ox, oy, mw, mh, mask = self._rasterize(ch, size, weight)
            if mw > 0 and mh > 0:
                canvas.blit_mask(
                    int(round(cur_x)) + ox, by + oy, mw, mh, mask, color, alpha
                )
            adv = GLYPHS.get(ch, GLYPHS[" "])[0]
            cur_x += adv * size
            if i < len(text) - 1:
                cur_x += tracking * size
            prev = ch
        return total_w

    def fit_size(
        self,
        text: str,
        target_size: float,
        max_width: float,
        tracking: float = 0.03,
        bold: bool = False,
        min_size: float = 10.0,
    ) -> float:
        sz = target_size
        while (
            sz > min_size
            and self.measure(text, sz, tracking=tracking, bold=bold) > max_width
        ):
            sz = round(sz - 0.5, 2)
        return sz

    def wrap(
        self,
        text: str,
        max_width: float,
        size: float,
        tracking: float = 0.03,
        bold: bool = False,
    ) -> list[str]:
        words = text.split()
        if not words:
            return []
        if self.measure(text, size, tracking=tracking, bold=bold) <= max_width:
            return [text]

        lines: list[str] = []
        cur = words[0]
        for word in words[1:]:
            cand = cur + " " + word
            if self.measure(cand, size, tracking=tracking, bold=bold) <= max_width:
                cur = cand
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)

        if len(lines) in (2, 3) and (
            len(lines[-1].split()) == 1
            or self.measure(lines[-1], size, tracking=tracking, bold=bold) < max_width * 0.24
        ):
            n = len(words)
            if len(lines) == 2:
                best2: list[str] | None = None
                best_cost = 1e18
                for i in range(1, n):
                    l1 = " ".join(words[:i])
                    l2 = " ".join(words[i:])
                    w1 = self.measure(l1, size, tracking=tracking, bold=bold)
                    w2 = self.measure(l2, size, tracking=tracking, bold=bold)
                    if w1 <= max_width and w2 <= max_width:
                        cost = (max_width - w1) ** 2 + (max_width - w2) ** 2
                        if cost < best_cost:
                            best_cost = cost
                            best2 = [l1, l2]
                if best2 is not None:
                    return best2
            else:
                best3: list[str] | None = None
                best_cost = 1e18
                for i in range(1, n - 1):
                    l1 = " ".join(words[:i])
                    w1 = self.measure(l1, size, tracking=tracking, bold=bold)
                    if w1 > max_width:
                        break
                    for j in range(i + 1, n):
                        l2 = " ".join(words[i:j])
                        w2 = self.measure(l2, size, tracking=tracking, bold=bold)
                        if w2 > max_width:
                            break
                        l3 = " ".join(words[j:])
                        w3 = self.measure(l3, size, tracking=tracking, bold=bold)
                        if w3 <= max_width:
                            cost = (
                                (max_width - w1) ** 2
                                + (max_width - w2) ** 2
                                + (max_width - w3) ** 2
                            )
                            if cost < best_cost:
                                best_cost = cost
                                best3 = [l1, l2, l3]
                if best3 is not None:
                    return best3
        return lines


# ---------------------------------------------------------------------------
# Bespoke Editorial Illustrations
# ---------------------------------------------------------------------------

def draw_masthead_globe(canvas: Canvas, cx: float, cy: float, r: float) -> None:
    """Minimal vector wireframe globe with 6 lead-story location markers."""
    navy_ring = hex_rgb("#2C405B")
    wire = hex_rgb("#5A7AA3")
    wire_soft = hex_rgb("#3C5678")
    globe_fill = hex_rgb("#1A283E")
    gold = hex_rgb("#F2C772")
    crimson = hex_rgb("#E55348")

    canvas.fill_circle(cx, cy, r + 5, hex_rgb("#1E2E46"), alpha=0.6)
    canvas.fill_circle(cx, cy, r, globe_fill, alpha=1.0)

    for lat_deg in (-42, -18, 12, 40):
        ly = cy + r * math.sin(math.radians(lat_deg))
        rx = r * math.cos(math.radians(lat_deg))
        pts = [
            (cx + rx * math.cos(math.radians(t)), ly + rx * 0.14 * math.sin(math.radians(t)))
            for t in range(0, 181, 10)
        ]
        canvas.draw_polyline(pts, 1.1, wire_soft, alpha=0.9, clip_circle=(cx, cy, r - 0.5))

    for rx_scale in (-0.72, -0.34, 0.0, 0.34, 0.72):
        pts = []
        for deg in range(-90, 91, 9):
            rad = math.radians(deg)
            px = cx + r * rx_scale * math.cos(rad)
            py = cy + r * math.sin(rad)
            pts.append((px, py))
        canvas.draw_polyline(pts, 1.1, wire_soft, alpha=0.9, clip_circle=(cx, cy, r - 0.5))

    eq_pts = [
        (cx + r * math.cos(math.radians(t)), cy + r * 0.13 * math.sin(math.radians(t)))
        for t in range(0, 181, 8)
    ]
    canvas.draw_polyline(eq_pts, 1.3, wire, alpha=0.95, clip_circle=(cx, cy, r - 0.5))

    canvas.stroke_circle(cx, cy, r, 1.5, hex_rgb("#5A769B"), alpha=0.95)
    canvas.stroke_circle(cx, cy, r + 6, 1.0, navy_ring, alpha=0.7)

    pins = [
        (-0.56, -0.26, gold),
        (-0.36, -0.22, gold),
        (-0.08, 0.05, crimson),
        (0.22, -0.14, crimson),
        (0.52, -0.26, crimson),
        (0.70, -0.16, gold),
    ]
    for dx, dy, col in pins:
        px = cx + dx * r
        py = cy + dy * r
        canvas.fill_circle(px, py, 4.6, col, alpha=0.25)
        canvas.fill_circle(px, py, 2.4, col, alpha=1.0)


def draw_icon_buffett(
    canvas: Canvas,
    _font: FontEngine,
    x: float,
    y: float,
    w: float,
    h: float,
    accent: tuple[int, int, int],
) -> None:
    soft = hex_rgb("#E2CFA8")
    dark = hex_rgb("#634315")
    gx0, gx1 = x + 10, x + w - 10
    gy0, gy1 = y + 14, y + h - 27
    for frac in (0.30, 0.60, 0.88):
        ly = gy0 + (gy1 - gy0) * frac
        canvas.draw_line(gx0, ly, gx1, ly, 1.0, soft, alpha=0.8)
    pts = []
    for i in range(18):
        t = i / 17.0
        px = gx0 + (gx1 - gx0) * t
        py = gy1 - (gy1 - gy0 - 4) * (0.08 + 0.92 * (t ** 2.15))
        pts.append((px, py))
    poly = pts + [(gx1, gy1), (gx0, gy1)]
    canvas.fill_polygon(poly, accent, alpha=0.16)
    canvas.draw_polyline(pts, 2.8, accent, alpha=1.0)
    ex, ey = pts[-1]
    canvas.fill_circle(ex, ey, 5.2, accent, alpha=0.25)
    canvas.fill_circle(ex, ey, 3.0, dark, alpha=1.0)
    canvas.draw_line(gx0, gy1, gx1, gy1, 1.4, dark, alpha=0.55)


def draw_icon_beijing(
    canvas: Canvas,
    _font: FontEngine,
    x: float,
    y: float,
    w: float,
    h: float,
    accent: tuple[int, int, int],
) -> None:
    gold = hex_rgb("#D4962A")
    deep = hex_rgb("#871C21")
    cx = x + w * 0.5
    base_y = y + h - 26

    upper_roof = [
        (cx - 25, base_y - 28),
        (cx - 16, base_y - 36),
        (cx + 16, base_y - 36),
        (cx + 25, base_y - 28),
        (cx + 20, base_y - 25),
        (cx - 20, base_y - 25),
    ]
    canvas.fill_polygon(upper_roof, accent, alpha=1.0)

    lower_roof = [
        (cx - 31, base_y - 15),
        (cx - 21, base_y - 23),
        (cx + 21, base_y - 23),
        (cx + 31, base_y - 15),
        (cx + 25, base_y - 12),
        (cx - 25, base_y - 12),
    ]
    canvas.fill_polygon(lower_roof, deep, alpha=0.95)

    for offset in (-18, -6, 6, 18):
        canvas.draw_line(
            cx + offset, base_y - 12, cx + offset, base_y - 2, 2.8, accent, alpha=0.9
        )
    canvas.fill_rounded_rect(cx - 29, base_y - 3, cx + 29, base_y + 2, 1.5, deep, alpha=0.9)

    star = []
    scx, scy = cx, base_y - 44
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        rad = 6.5 if i % 2 == 0 else 2.7
        star.append((scx + rad * math.cos(ang), scy + rad * math.sin(ang)))
    canvas.fill_polygon(star, gold, alpha=1.0)


def draw_icon_nvidia(
    canvas: Canvas,
    _font: FontEngine,
    x: float,
    y: float,
    w: float,
    h: float,
    accent: tuple[int, int, int],
) -> None:
    dark = hex_rgb("#104F35")
    glow = hex_rgb("#48B884")
    cx = x + w * 0.5
    cy = y + (h - 22) * 0.5 + 1
    s = 18.0

    for offset in (-11, -3.7, 3.7, 11):
        canvas.draw_line(cx + offset, cy - s, cx + offset, cy - s - 8, 2.0, accent, alpha=0.85)
        canvas.draw_line(cx + offset, cy + s, cx + offset, cy + s + 8, 2.0, accent, alpha=0.85)
        canvas.draw_line(cx - s, cy + offset, cx - s - 8, cy + offset, 2.0, accent, alpha=0.85)
        canvas.draw_line(cx + s, cy + offset, cx + s + 8, cy + offset, 2.0, accent, alpha=0.85)

    canvas.fill_rounded_rect(cx - s, cy - s, cx + s, cy + s, 4.5, dark, alpha=1.0)
    canvas.stroke_rounded_rect(
        cx - s + 3.2, cy - s + 3.2, cx + s - 3.2, cy + s - 3.2, 2.8, 1.3, glow, alpha=0.9
    )
    canvas.fill_rounded_rect(cx - 8, cy - 8, cx + 8, cy + 8, 2.2, accent, alpha=1.0)
    canvas.fill_circle(cx, cy, 3.2, hex_rgb("#E8FAF1"), alpha=0.95)


def draw_icon_yen(
    canvas: Canvas,
    font: FontEngine,
    x: float,
    y: float,
    w: float,
    h: float,
    accent: tuple[int, int, int],
) -> None:
    crimson = hex_rgb("#C83228")
    gx0, gx1 = x + 10, x + w - 10
    gy0, gy1 = y + 14, y + h - 27
    thresh_y = gy0 + 19.0

    dash_x = gx0
    while dash_x < gx1:
        end_x = min(gx1, dash_x + 5.5)
        canvas.draw_line(dash_x, thresh_y, end_x, thresh_y, 1.5, crimson, alpha=0.88)
        dash_x += 9.0

    font.draw(
        canvas,
        "160",
        gx0,
        thresh_y - 4,
        size=10.5,
        weight=0.125,
        color=crimson,
        tracking=0.04,
    )

    rel_pts = [
        (0.00, 0.79), (0.16, 0.73), (0.30, 0.81), (0.46, 0.62),
        (0.60, 0.66), (0.74, 0.44), (0.86, 0.25), (1.00, 0.08),
    ]
    pts = [(gx0 + (gx1 - gx0) * rx, gy0 + (gy1 - gy0) * ry) for rx, ry in rel_pts]
    poly = pts + [(gx1, gy1), (gx0, gy1)]
    canvas.fill_polygon(poly, accent, alpha=0.14)
    canvas.draw_polyline(pts, 2.6, accent, alpha=1.0)

    bx, by = pts[-1]
    canvas.fill_circle(bx, by, 5.2, crimson, alpha=0.28)
    canvas.fill_circle(bx, by, 3.0, crimson, alpha=1.0)
    canvas.draw_line(gx0, gy1, gx1, gy1, 1.3, accent, alpha=0.45)


def draw_icon_un(
    canvas: Canvas,
    _font: FontEngine,
    x: float,
    y: float,
    w: float,
    h: float,
    accent: tuple[int, int, int],
) -> None:
    deep = hex_rgb("#7C3705")
    olive = hex_rgb("#D99B52")
    cx = x + w * 0.5
    base_y = y + h - 26

    for side in (-1, 1):
        arc = []
        for deg in range(-50, 75, 10):
            rad = math.radians(deg)
            px = cx + side * (26.0 * math.cos(rad))
            py = (base_y - 22.0) + 24.0 * math.sin(rad)
            arc.append((px, py))
        canvas.draw_polyline(arc, 1.6, olive, alpha=0.75)

    canvas.draw_line(cx, base_y - 39, cx, base_y - 2, 2.4, deep, alpha=0.95)
    canvas.fill_rounded_rect(cx - 13, base_y - 4, cx + 13, base_y + 1, 1.5, deep, alpha=0.95)
    canvas.fill_circle(cx, base_y - 40, 3.0, accent, alpha=1.0)

    beam_y = base_y - 32
    canvas.draw_line(cx - 19, beam_y, cx + 19, beam_y, 2.2, accent, alpha=1.0)

    for px in (cx - 17, cx + 17):
        pan_y = beam_y + 15
        canvas.draw_line(px, beam_y, px - 7, pan_y, 1.2, deep, alpha=0.85)
        canvas.draw_line(px, beam_y, px + 7, pan_y, 1.2, deep, alpha=0.85)
        pan_pts = [
            (px - 9, pan_y),
            (px + 9, pan_y),
            (px + 5.5, pan_y + 5.0),
            (px - 5.5, pan_y + 5.0),
        ]
        canvas.fill_polygon(pan_pts, accent, alpha=0.95)


def draw_icon_mauritania(
    canvas: Canvas,
    _font: FontEngine,
    x: float,
    y: float,
    w: float,
    h: float,
    accent: tuple[int, int, int],
) -> None:
    deep = hex_rgb("#11414D")
    wave_light = hex_rgb("#6BAAB8")
    gx0, gx1 = x + 9, x + w - 9
    base_y = y + h - 27

    cx = x + w * 0.5
    cy = base_y - 22
    ang = math.radians(-24)
    ca, sa = math.cos(ang), math.sin(ang)

    def rot(lx: float, ly: float) -> tuple[float, float]:
        return (cx + lx * ca - ly * sa, cy + lx * sa + ly * ca)

    hull = [rot(-18, -2), rot(18, -2), rot(12, 7.5), rot(-13, 7.5)]
    canvas.fill_polygon(hull, deep, alpha=0.95)
    m0 = rot(-2, -2)
    m1 = rot(-2, -14)
    canvas.draw_line(m0[0], m0[1], m1[0], m1[1], 1.9, deep, alpha=0.9)

    waves = [
        (base_y - 14, 4.0, 0.2, wave_light, 1.9),
        (base_y - 7, 4.8, 1.7, accent, 2.2),
        (base_y, 4.2, 3.2, deep, 2.4),
    ]
    for wy, amp, phase, col, stroke in waves:
        pts = []
        for i in range(25):
            t = i / 24.0
            px = gx0 + (gx1 - gx0) * t
            py = wy + math.sin(t * math.pi * 3.0 + phase) * amp
            pts.append((px, py))
        canvas.draw_polyline(pts, stroke, col, alpha=0.95)


# ---------------------------------------------------------------------------
# Infographic Data & Layout Assembly
# ---------------------------------------------------------------------------

STORIES = [
    {
        "num": "01",
        "region": "US",
        "field": "BUSINESS",
        "headline": "Warren Buffett dies at 96",
        "body": (
            "Berkshire Hathaway's founder died on 1 Dec. "
            "Tributes poured in from world leaders and investors."
        ),
        "badge": "AGE 96",
        "accent": hex_rgb("#8C6223"),
        "tint": hex_rgb("#FAF3E6"),
        "tint_border": hex_rgb("#E8D9BC"),
        "icon": draw_icon_buffett,
    },
    {
        "num": "02",
        "region": "EAST ASIA",
        "field": "DIPLOMACY",
        "headline": "Kim Jong Un visits China",
        "body": (
            "Xi Jinping welcomed Kim Jong Un to Beijing on a state visit, "
            "pledging stronger economic and diplomatic ties."
        ),
        "badge": "STATE VISIT",
        "accent": hex_rgb("#B8292F"),
        "tint": hex_rgb("#FCEEEF"),
        "tint_border": hex_rgb("#EED0D3"),
        "icon": draw_icon_beijing,
    },
    {
        "num": "03",
        "region": "US-CHINA",
        "field": "TECH",
        "headline": "Nvidia chips reach China",
        "body": (
            "Nvidia's most advanced servers reached Chinese firms. "
            "CEO Jensen Huang returned to Capitol Hill as its top lawyer was grilled by lawmakers."
        ),
        "badge": "AI CHIPS",
        "accent": hex_rgb("#1A7A52"),
        "tint": hex_rgb("#EAF6F0"),
        "tint_border": hex_rgb("#C7E3D5"),
        "icon": draw_icon_nvidia,
    },
    {
        "num": "04",
        "region": "EAST ASIA",
        "field": "MARKETS",
        "headline": "Yen breaks 160 per dollar",
        "body": (
            "The yen broke through 160 per US dollar, its weakest since July. "
            "Japan's finance minister warned of bold action to steady the currency."
        ),
        "badge": "¥160 / $1",
        "accent": hex_rgb("#1E4E8C"),
        "tint": hex_rgb("#ECF2FA"),
        "tint_border": hex_rgb("#C8D8EE"),
        "icon": draw_icon_yen,
    },
    {
        "num": "05",
        "region": "MIDDLE EAST",
        "field": "HUMAN RIGHTS",
        "headline": "UN: possible war crimes in Lebanon",
        "body": (
            "A UN investigation found reasonable grounds to believe Israel "
            "may have committed war crimes and crimes against humanity in Lebanon."
        ),
        "badge": "UN PROBE",
        "accent": hex_rgb("#B45309"),
        "tint": hex_rgb("#FDF3E7"),
        "tint_border": hex_rgb("#EED5B7"),
        "icon": draw_icon_un,
    },
    {
        "num": "06",
        "region": "AFRICA",
        "field": "MIGRATION",
        "headline": "Migrant boat capsizes off Mauritania",
        "body": (
            "At least 50 migrants died and dozens went missing after a boat "
            "capsized off Mauritania, amid a surge in deaths at sea."
        ),
        "badge": "50+ DEAD",
        "accent": hex_rgb("#1D6373"),
        "tint": hex_rgb("#EBF5F7"),
        "tint_border": hex_rgb("#C4DFE5"),
        "icon": draw_icon_mauritania,
    },
]

BRIEFS = [
    {"num": "07", "region": "EUROPE", "field": "SECURITY", "headline": "Rubio warns on Ukraine war as Poland urges shootdowns"},
    {"num": "08", "region": "US", "field": "AUTOS", "headline": "Ford recalls 704,000+ US vehicles over carbon monoxide risk"},
    {"num": "09", "region": "US", "field": "FOOD POLICY", "headline": "US proposes school lunch rules, defines ultraprocessed food"},
    {"num": "10", "region": "US", "field": "POLITICS", "headline": "Senate passes Epstein-files lawsuit bill, sending it to Trump"},
    {"num": "11", "region": "MIDDLE EAST", "field": "DEFENCE", "headline": "Trump authorizes US military aid to Syria"},
    {"num": "12", "region": "LATIN AMERICA", "field": "JUSTICE", "headline": "Paraguay ex-first lady charged with laundering in bank collapse"},
    {"num": "13", "region": "CARIBBEAN", "field": "HEALTH", "headline": "Haiti opens new public hospital in triumph over violent gangs"},
    {"num": "14", "region": "SOUTH ASIA", "field": "DISASTER", "headline": "Death toll from Pakistan building collapse hits 16"},
    {"num": "15", "region": "EUROPE", "field": "ENERGY", "headline": "Russia seeks local truce to repair Ukraine nuclear power line"},
    {"num": "16", "region": "MIDDLE EAST", "field": "RELIGION", "headline": "Israeli attacks on West Bank churches draw UN condemnation"},
    {"num": "17", "region": "INDIAN OCEAN", "field": "SANCTIONS", "headline": "EU navy boards vessel in crackdown on Russia's shadow fleet"},
    {"num": "18", "region": "AFRICA", "field": "DIPLOMACY", "headline": "UAE withdraws from US-led Sudan peace group"},
    {"num": "19", "region": "EAST ASIA", "field": "SPACE", "headline": "Pentagon says China recently tested a space weapon"},
    {"num": "20", "region": "US", "field": "WEATHER", "headline": "Extreme rain hits southern California with floods, mudslides"},
    {"num": "21", "region": "AFRICA", "field": "WILDLIFE", "headline": "Forty-one elephants die of suspected thirst in Botswana"},
    {"num": "22", "region": "CASPIAN", "field": "SHIPPING", "headline": "Iranian cargo ship sinks in Caspian Sea, 11 missing"},
    {"num": "23", "region": "US", "field": "LAW", "headline": "US Supreme Court appears divided on assault weapons ban"},
    {"num": "24", "region": "OCEANIA", "field": "SPORT", "headline": "Australia beat England by 33 runs as Marsh hits 105 in T20"},
    {"num": "25", "region": "SOUTH ASIA", "field": "POLITICS", "headline": "Indian lawmakers vote to expand parliament"},
    {"num": "26", "region": "SOUTHEAST ASIA", "field": "JUSTICE", "headline": "Thaksin's lese-majeste acquittal upheld in Thailand"},
    {"num": "27", "region": "SOUTHEAST ASIA", "field": "CRIME", "headline": "Military officers among 22 nabbed in Malaysia drug bust"},
    {"num": "28", "region": "EUROPE", "field": "AI", "headline": "OpenAI models crack UK's 'hardest' cybersecurity test"},
]

REGION_COLORS: dict[str, tuple[int, int, int]] = {
    "US": hex_rgb("#1E4E8C"),
    "EUROPE": hex_rgb("#5B3FA0"),
    "MIDDLE EAST": hex_rgb("#B45309"),
    "AFRICA": hex_rgb("#1D6373"),
    "EAST ASIA": hex_rgb("#B8292F"),
    "SOUTH ASIA": hex_rgb("#9A6A10"),
    "SOUTHEAST ASIA": hex_rgb("#2F7D4A"),
    "LATIN AMERICA": hex_rgb("#A23B72"),
    "CARIBBEAN": hex_rgb("#0E7C86"),
    "OCEANIA": hex_rgb("#3F6E1E"),
    "INDIAN OCEAN": hex_rgb("#245E9E"),
    "CASPIAN": hex_rgb("#6B4F2A"),
    "US-CHINA": hex_rgb("#1A7A52"),
}


def render_infographic() -> Canvas:
    all_items = STORIES + BRIEFS
    assert len(all_items) == 28
    regions = {item["region"] for item in all_items if "-" not in item["region"]}
    assert len(regions) >= 9
    fields = {item["field"] for item in all_items}
    assert len(fields) >= 14

    bg_paper = hex_rgb("#F5F0E6")
    masthead_top = hex_rgb("#101928")
    masthead_bot = hex_rgb("#19263B")
    crimson_rule = hex_rgb("#C83228")
    gold_accent = hex_rgb("#F2C772")
    ivory = hex_rgb("#FFFDF8")
    ink_dark = hex_rgb("#101724")

    card_bg = hex_rgb("#FFFDF9")
    card_shadow = hex_rgb("#DDD5C6")
    card_border = hex_rgb("#DAD2C1")
    divider_col = hex_rgb("#E3DBCB")
    ink_headline = hex_rgb("#101724")
    ink_body = hex_rgb("#1F2937")
    ink_muted = hex_rgb("#4B5563")

    footer_bg = hex_rgb("#EAE3D5")
    footer_rule = hex_rgb("#D2C8B6")
    footer_ink = hex_rgb("#333C4B")

    canvas = Canvas(WIDTH, HEIGHT, bg_paper)
    font = FontEngine()

    # ------------------------------------------------------------------
    # 1. Masthead Banner (y = 0 .. 88)
    # ------------------------------------------------------------------
    margin = 16
    canvas.fill_vgradient(0, 0, WIDTH, 84, masthead_top, masthead_bot)
    canvas.fill_rect(0, 84, WIDTH, 88, crimson_rule)

    title_size = font.fit_size(
        "THE WORLD IN ONE IMAGE", 40.0, 585.0, tracking=0.068, bold=True, min_size=26.0
    )
    title_w = font.draw(
        canvas,
        "THE WORLD IN ONE IMAGE",
        margin,
        51,
        size=title_size,
        weight=0.136,
        color=ivory,
        tracking=0.068,
    )

    date_text = "3 DECEMBER 2026"
    pill_x0 = margin + title_w + 18
    max_date_w = (968 - 37 - 12) - pill_x0 - 26
    date_size = font.fit_size(
        date_text, 17.0, max_date_w, tracking=0.085, bold=True, min_size=11.0
    )
    date_w = font.measure(date_text, size=date_size, tracking=0.085, bold=True)
    pill_y0 = 19
    pill_x1 = pill_x0 + date_w + 26
    pill_y1 = 50
    canvas.fill_rounded_rect(pill_x0, pill_y0, pill_x1, pill_y1, 5.5, crimson_rule)
    font.draw(
        canvas,
        date_text,
        pill_x0 + 13,
        41,
        size=date_size,
        weight=0.13,
        color=ivory,
        tracking=0.085,
    )

    sub_text = (
        f"DAILY GLOBAL BRIEFING  ·  {len(all_items)} STORIES  ·  "
        f"{len(regions)} REGIONS  ·  {len(fields)} FIELDS"
    )
    sub_size = font.fit_size(
        sub_text, 12.0, 895.0, tracking=0.088, bold=True, min_size=9.0
    )
    font.draw(
        canvas,
        sub_text,
        margin,
        74,
        size=sub_size,
        weight=0.118,
        color=gold_accent,
        tracking=0.088,
    )

    draw_masthead_globe(canvas, cx=968.0, cy=42.0, r=31.0)

    # ------------------------------------------------------------------
    # 2. Lead Cards (2 cols x 3 rows, y = 96 .. 508)
    # ------------------------------------------------------------------
    card_w = 488
    col_xs = (16, 520)
    grid_y0 = 96
    card_h = 132
    gap_y = 8

    for idx, story in enumerate(STORIES):
        col = idx % 2
        row = idx // 2
        cx0 = col_xs[col]
        cy0 = grid_y0 + row * (card_h + gap_y)
        cx1 = cx0 + card_w
        cy1 = cy0 + card_h

        accent = story["accent"]
        tint = story["tint"]
        tint_border = story["tint_border"]

        canvas.fill_rounded_rect(
            cx0 + 2, cy0 + 3, cx1 + 2, cy1 + 3, 10.0, card_shadow, alpha=0.72
        )
        canvas.fill_rounded_rect(cx0, cy0, cx1, cy1, 10.0, card_bg)
        canvas.fill_top_rounded_bar(cx0, cy0, cx1, cy0 + 5, 10.0, accent)
        canvas.stroke_rounded_rect(cx0, cy0, cx1, cy1, 10.0, 1.2, card_border)

        pad = 14
        pan_w = 86
        pan_h = 94
        pan_x0 = cx1 - pad - pan_w
        pan_y0 = cy0 + 19
        pan_x1 = pan_x0 + pan_w
        pan_y1 = pan_y0 + pan_h
        canvas.fill_rounded_rect(pan_x0, pan_y0, pan_x1, pan_y1, 8.0, tint)
        canvas.stroke_rounded_rect(pan_x0, pan_y0, pan_x1, pan_y1, 8.0, 1.0, tint_border)

        story["icon"](canvas, font, pan_x0, pan_y0, pan_w, pan_h, accent)

        canvas.fill_rounded_rect(
            pan_x0 + 5, pan_y1 - 22, pan_x1 - 5, pan_y1 - 5, 4.0, accent, alpha=0.15
        )
        badge_sz = font.fit_size(
            story["badge"], 10.4, pan_w - 14, tracking=0.05, bold=True, min_size=7.0
        )
        font.draw(
            canvas,
            story["badge"],
            (pan_x0 + pan_x1) * 0.5,
            pan_y1 - 10,
            size=badge_sz,
            weight=0.125,
            color=accent,
            tracking=0.05,
            align="center",
        )

        text_x0 = cx0 + pad
        text_x1 = pan_x0 - 12
        text_w = text_x1 - text_x0  # 362 px

        pill_bx1 = text_x0 + 28
        canvas.fill_rounded_rect(text_x0, cy0 + 13, pill_bx1, cy0 + 30, 4.5, accent)
        font.draw(
            canvas,
            story["num"],
            (text_x0 + pill_bx1) * 0.5,
            cy0 + 25.5,
            size=11.0,
            weight=0.13,
            color=ivory,
            tracking=0.04,
            align="center",
        )

        card_date_w = font.draw(
            canvas,
            "3 DEC 2026",
            text_x1,
            cy0 + 25.5,
            size=10.2,
            weight=0.118,
            color=ink_muted,
            tracking=0.06,
            align="right",
        )
        cat_text = f"{story['region']} · {story['field']}"
        avail_cat_w = max(40.0, (text_x1 - card_date_w) - (pill_bx1 + 8) - 8.0)
        cat_sz = font.fit_size(
            cat_text, 10.8, avail_cat_w, tracking=0.075, bold=True, min_size=7.5
        )
        font.draw(
            canvas,
            cat_text,
            pill_bx1 + 8,
            cy0 + 25.5,
            size=cat_sz,
            weight=0.12,
            color=accent,
            tracking=0.075,
        )

        hl_size = font.fit_size(
            story["headline"], 18.8, text_w, tracking=0.03, bold=True, min_size=12.0
        )
        font.draw(
            canvas,
            story["headline"],
            text_x0,
            cy0 + 51,
            size=hl_size,
            weight=0.132,
            color=ink_headline,
            tracking=0.03,
        )

        div_y = cy0 + 60
        canvas.fill_rect(text_x0, div_y, text_x1, div_y + 1, divider_col)
        canvas.fill_rect(text_x0, div_y - 1, text_x0 + 28, div_y + 2, accent)

        body_size = 13.8
        body_lines = font.wrap(
            story["body"], max_width=text_w, size=body_size, tracking=0.025, bold=False
        )
        while len(body_lines) > 3 and body_size > 10.0:
            body_size = round(body_size - 0.5, 2)
            body_lines = font.wrap(
                story["body"], max_width=text_w, size=body_size, tracking=0.025, bold=False
            )
        body_y0 = cy0 + (79 if len(body_lines) >= 3 else 84)
        body_leading = 18.5 if len(body_lines) >= 3 else 20.0
        for li, line in enumerate(body_lines[:3]):
            ly = body_y0 + li * body_leading
            font.draw(
                canvas,
                line,
                text_x0,
                ly,
                size=body_size,
                weight=0.102,
                color=ink_body,
                tracking=0.025,
            )

    # ------------------------------------------------------------------
    # 3. Section Header (y = 518 .. 541)
    # ------------------------------------------------------------------
    canvas.fill_rect(16, 518, 1008, 520, ink_dark)
    font.draw(
        canvas,
        "ALSO ON 3 DECEMBER 2026",
        16,
        537,
        size=13.2,
        weight=0.135,
        color=ink_dark,
        tracking=0.08,
    )
    font.draw(
        canvas,
        "STORIES 07–28",
        1008,
        537,
        size=11.0,
        weight=0.12,
        color=ink_muted,
        tracking=0.07,
        align="right",
    )

    # ------------------------------------------------------------------
    # 4. Compact Briefs List (2 cols x 11 rows, y = 545 .. 985)
    # ------------------------------------------------------------------
    col_w = 488
    brief_col_xs = (16, 520)
    row_pitch = 40
    list_y0 = 545
    list_y1 = list_y0 + 11 * row_pitch  # 985
    canvas.fill_rect(512, list_y0, 513, list_y1, footer_rule)

    for idx, brief in enumerate(BRIEFS):
        col = idx // 11
        row = idx % 11
        x0 = brief_col_xs[col]
        top = list_y0 + row * row_pitch
        r_color = REGION_COLORS[brief["region"]]

        num_w = font.draw(
            canvas,
            brief["num"],
            x0,
            top + 13,
            size=11.5,
            weight=0.135,
            color=r_color,
            tracking=0.03,
        )
        b_date_w = font.draw(
            canvas,
            "3 DEC",
            x0 + col_w,
            top + 13,
            size=10.5,
            weight=0.12,
            color=ink_muted,
            tracking=0.06,
            align="right",
        )
        avail_tag_w = (x0 + col_w - b_date_w) - (x0 + num_w + 7) - 10.0
        reg_field_sz = 10.5
        while reg_field_sz > 7.5:
            rw = font.measure(brief["region"], reg_field_sz, tracking=0.08, bold=True)
            fw = font.measure(
                "  ·  " + brief["field"], reg_field_sz, tracking=0.065, bold=False
            )
            if rw + fw <= avail_tag_w:
                break
            reg_field_sz = round(reg_field_sz - 0.5, 2)

        reg_w = font.draw(
            canvas,
            brief["region"],
            x0 + num_w + 7,
            top + 13,
            size=reg_field_sz,
            weight=0.128,
            color=r_color,
            tracking=0.08,
        )
        font.draw(
            canvas,
            "  ·  " + brief["field"],
            x0 + num_w + 7 + reg_w,
            top + 13,
            size=reg_field_sz,
            weight=0.105,
            color=ink_muted,
            tracking=0.065,
        )

        hl_max_w = col_w - 4
        hl_sz = font.fit_size(
            brief["headline"], 15.0, hl_max_w, tracking=0.02, bold=True, min_size=11.5
        )
        font.draw(
            canvas,
            brief["headline"],
            x0,
            top + 32,
            size=hl_sz,
            weight=0.134,
            color=ink_headline,
            tracking=0.02,
        )

        if row < 10:
            canvas.fill_rect(x0, top + row_pitch - 1, x0 + col_w, top + row_pitch, divider_col)

    # ------------------------------------------------------------------
    # 5. Sources Footer Band (y = 992 .. 1024)
    # ------------------------------------------------------------------
    canvas.fill_rect(0, 992, WIDTH, HEIGHT, footer_bg)
    canvas.fill_rect(0, 992, WIDTH, 993, footer_rule)

    src_label_w = font.draw(
        canvas,
        "SOURCES:",
        16,
        1012,
        size=11.0,
        weight=0.13,
        color=ink_dark,
        tracking=0.07,
    )
    date_foot_w = font.draw(
        canvas,
        "ALL 28 STORIES DATED 3 DEC 2026",
        1008,
        1012,
        size=11.0,
        weight=0.125,
        color=crimson_rule,
        tracking=0.075,
        align="right",
    )
    sources_str = "REUTERS · ASSOCIATED PRESS · BLOOMBERG · UNITED NATIONS · FINANCIAL TIMES"
    avail_src_w = (1008 - date_foot_w) - (16 + src_label_w + 8) - 16.0
    src_sz = font.fit_size(
        sources_str, 10.8, avail_src_w, tracking=0.058, bold=False, min_size=8.0
    )
    font.draw(
        canvas,
        sources_str,
        16 + src_label_w + 8,
        1012,
        size=src_sz,
        weight=0.105,
        color=footer_ink,
        tracking=0.058,
    )

    return canvas


def write_entry_png(png_bytes: bytes) -> Path:
    """Try writing /output/entry.png directly; fall back to ./output/entry.png on OSError."""
    preferred = Path("/output/entry.png")
    try:
        with open(preferred, "wb") as f:
            f.write(png_bytes)
        return preferred
    except OSError:
        fallback = Path("output/entry.png")
        fallback.parent.mkdir(parents=True, exist_ok=True)
        with open(fallback, "wb") as f:
            f.write(png_bytes)
        return fallback


def main() -> None:
    canvas = render_infographic()
    png_bytes = canvas.encode_png()
    assert len(png_bytes) < 1024 * 1024, f"PNG exceeds 1 MiB: {len(png_bytes)} bytes"
    write_entry_png(png_bytes)


if __name__ == "__main__":
    main()
