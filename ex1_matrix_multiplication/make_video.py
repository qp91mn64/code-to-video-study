# -*- coding: utf-8 -*-
"""矩阵乘法演示视频生成脚本。

用法（在脚本所在目录运行）：
    python make_video.py                      渲染完整视频 → out/matrix_multiplication.mp4
    python make_video.py --stills 5 12.5 30   只渲染指定时间点（秒）的静帧 → checks/stills/

画面用 Pillow 逐帧绘制，PNG 序列交给 ffmpeg（libx264）编码。
"""
from __future__ import annotations

import argparse
import math
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
W, H, FPS = 1920, 1080, 30

BG = (16, 20, 28)
TEXT = (232, 235, 240)
MUTED = (128, 138, 156)
BLUE = (88, 166, 255)     # A 的行、列
ORANGE = (255, 178, 76)   # B 的列、系数
GREEN = (96, 214, 156)    # 结果
RED = (255, 112, 112)     # “≠”

FONT_CJK = (r"C:\Windows\Fonts\msyh.ttc", 0)
FONT_CJK_BOLD = (r"C:\Windows\Fonts\msyhbd.ttc", 0)
FONT_MATH = (r"C:\Windows\Fonts\cambria.ttc", 1)     # Cambria Math：数字、运算符、符号
FONT_ITALIC = (r"C:\Windows\Fonts\cambriai.ttf", 0)  # Cambria Italic：变量


# ---------- 例子与数值 ----------

A_NUM = [[2, 1], [1, 2]]   # 两列方向差别大，后面的二维示意图才分得清
B_NUM = [[5, 6], [7, 8]]
X_NUM = [2, 1]


def matmul(p, q):
    return [[sum(p[i][k] * q[k][j] for k in range(len(q))) for j in range(len(q[0]))] for i in range(len(p))]


def matvec(p, v):
    return [sum(p[i][k] * v[k] for k in range(len(v))) for i in range(len(p))]


def flat(m):
    return [str(v) for row in m for v in row]


C_NUM = matmul(A_NUM, B_NUM)
BA_NUM = matmul(B_NUM, A_NUM)
AX_NUM = matvec(A_NUM, X_NUM)


def selfcheck():
    """确认画面上要展示的结论对这个例子都成立。"""
    ident = [[1, 0], [0, 1]]
    assert C_NUM == [[17, 20], [19, 22]]
    assert BA_NUM == [[16, 17], [22, 23]] and BA_NUM != C_NUM
    assert AX_NUM == [5, 4]
    assert matmul(matmul(A_NUM, B_NUM), ident) == matmul(A_NUM, matmul(B_NUM, ident))
    plus = [[B_NUM[i][j] + ident[i][j] for j in range(2)] for i in range(2)]
    assert matmul(A_NUM, plus) == [[C_NUM[i][j] + matmul(A_NUM, ident)[i][j] for j in range(2)] for i in range(2)]
    assert [list(col) for col in zip(*C_NUM)] == [matvec(A_NUM, [B_NUM[0][j], B_NUM[1][j]]) for j in range(2)]


# ---------- 基础工具 ----------

@lru_cache(maxsize=None)
def font(kind, size):
    path, index = {"cjk": FONT_CJK, "cjk_bold": FONT_CJK_BOLD, "math": FONT_MATH, "italic": FONT_ITALIC}[kind]
    return ImageFont.truetype(path, size, index=index)


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def mix(c1, c2, t):
    t = clamp(t)
    return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))


def fade(c, a):
    """把颜色按透明度 a 混向背景色。"""
    return mix(BG, c, a)


def ramp(t, t0, t1):
    return clamp((t - t0) / (t1 - t0))


def ease(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def appear(t, t0, dur=0.6):
    return ease(ramp(t, t0, t0 + dur))


def span(t, t_in, t_out, din=0.6, dout=0.5):
    """t_in 淡入、t_out 淡出。"""
    return appear(t, t_in, din) * (1 - appear(t, t_out, dout))


def _runs(markup):
    """把标记拆成 (文本, 类别)。类别：n 正常，i 斜体，s 下标，si 下标斜体。"""
    runs = []
    i = 0
    while i < len(markup):
        ch = markup[i]
        if ch == "_":
            i += 1
            if markup[i] == "{":
                j = markup.index("}", i)
                sub, i = markup[i + 1:j], j + 1
            else:
                sub, i = markup[i], i + 1
            runs += [(c, "si" if c.isascii() and c.isalpha() else "s") for c in sub]
        else:
            runs.append((ch, "i" if ch.isascii() and ch.isalpha() else "n"))
            i += 1
    merged = []
    for text, kind in runs:
        if merged and merged[-1][1] == kind:
            merged[-1] = (merged[-1][0] + text, kind)
        else:
            merged.append((text, kind))
    return merged


def math_layout(segs, size):
    """排版数学文本。segs 是标记字符串，或 [(标记, 颜色), ...]。

    返回 (条目, 总宽度, 各段起止)。条目为 (文本, 字体, x 偏移, 基线下移, 颜色, 段序号)。
    """
    if isinstance(segs, str):
        segs = [(segs, TEXT)]
    items, spans, x = [], [], 0.0
    for k, (markup, color) in enumerate(segs):
        start = x
        for text, kind in _runs(markup):
            sub = kind in ("s", "si")
            f = font("italic" if kind in ("i", "si") else "math", round(size * (0.62 if sub else 1)))
            items.append((text, f, x, 0.20 * size if sub else 0.0, color, k))
            x += f.getlength(text)
        spans.append((start, x))
    return items, x, spans


def _draw_items(d, items, x0, y, size, alpha_of):
    base = y + 0.33 * size
    for text, f, dx, dy, color, k in items:
        a = alpha_of(k)
        if a > 0:
            d.text((x0 + dx, base + dy), text, font=f, fill=fade(color, a), anchor="ls")


def math_text(d, x, y, segs, size, a=1.0, color=TEXT, anchor="m"):
    """画数学文本。anchor：l 左、m 中、r 右；y 是视觉中线。返回宽度。"""
    if isinstance(segs, str):
        segs = [(segs, color)]
    items, width, _ = math_layout(segs, size)
    if a > 0:
        x0 = x - (width / 2 if anchor == "m" else width if anchor == "r" else 0)
        _draw_items(d, items, x0, y, size, lambda k: a)
    return width


def math_parts(d, x, y, parts, size, a=1.0):
    """整体居中排版，各部分按自己的透明度出现。parts：[(片段, 透明度)]，片段同 math_text 的 segs。"""
    segs, part_of = [], []
    for n, (segs_or_markup, _) in enumerate(parts):
        one = [(segs_or_markup, TEXT)] if isinstance(segs_or_markup, str) else segs_or_markup
        segs += one
        part_of += [n] * len(one)
    items, width, _ = math_layout(segs, size)
    _draw_items(d, items, x - width / 2, y, size, lambda k: a * parts[part_of[k]][1])


def text(d, x, y, s, size, color=TEXT, a=1.0, anchor="mm", bold=False):
    if a > 0:
        d.text((x, y), s, font=font("cjk_bold" if bold else "cjk", size), fill=fade(color, a), anchor=anchor)


def box(d, rect, color, a, fill=0.2, radius=14):
    """半透明色块加描边，用来高亮。"""
    if a > 0:
        d.rounded_rectangle(rect, radius=radius, fill=mix(BG, color, fill * a), outline=fade(color, a), width=3)


def arrow(d, p0, p1, color, width=6, head=24, g=1.0):
    """从 p0 指向 p1 的箭头，g 是生长进度 0~1。"""
    if g <= 0:
        return
    x0, y0 = p0
    x1, y1 = x0 + (p1[0] - x0) * g, y0 + (p1[1] - y0) * g
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 1:
        return
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    hlen = min(head, length)
    bx, by = x1 - ux * hlen, y1 - uy * hlen
    hw = hlen * 0.45
    d.line([(x0, y0), (bx, by)], fill=color, width=width)
    d.polygon([(x1, y1), (bx - uy * hw, by + ux * hw), (bx + uy * hw, by - ux * hw)], fill=color)


class Mat:
    """矩阵的几何信息与画法。x、y 是单元格区域左上角，括号在 pad 之外。"""

    def __init__(self, x, y, rows, cols, cw, ch, pad=22, size=None):
        self.x, self.y, self.rows, self.cols, self.cw, self.ch, self.pad = x, y, rows, cols, cw, ch, pad
        self.size = size or round(ch * 0.5)

    @property
    def w(self):
        return self.cols * self.cw

    @property
    def h(self):
        return self.rows * self.ch

    left = property(lambda self: self.x - self.pad)
    right = property(lambda self: self.x + self.w + self.pad)
    top = property(lambda self: self.y)
    bottom = property(lambda self: self.y + self.h)
    cx = property(lambda self: self.x + self.w / 2)
    cy = property(lambda self: self.y + self.h / 2)

    def cell(self, r, c):
        return self.x + (c + 0.5) * self.cw, self.y + (r + 0.5) * self.ch

    def row_box(self, r):
        y = self.y + r * self.ch
        return (self.left + 7, y + 6, self.right - 7, y + self.ch - 6)

    def col_box(self, c):
        x = self.x + c * self.cw
        return (x + 6, self.top + 6, x + self.cw - 6, self.bottom - 6)

    def cell_box(self, r, c):
        x, y = self.x + c * self.cw, self.y + r * self.ch
        return (x + 6, y + 6, x + self.cw - 6, y + self.ch - 6)

    def brackets(self, d, a=1.0, color=TEXT, lw=5):
        if a <= 0:
            return
        col = fade(color, a)
        tick = self.ch * 0.2
        for x, s in ((self.left, 1), (self.right, -1)):
            d.line([(x + s * tick, self.top), (x, self.top), (x, self.bottom), (x + s * tick, self.bottom)],
                   fill=col, width=lw, joint="curve")

    def entries(self, d, values, a=1.0, color=TEXT):
        """values 按行排列。每项是标记字符串，或 (标记, 颜色)，或 (标记, 颜色, 透明度)。"""
        for r in range(self.rows):
            for c in range(self.cols):
                v = values[r * self.cols + c]
                if v is None:
                    continue
                if isinstance(v, str):
                    v = (v, color, 1.0)
                elif len(v) == 2:
                    v = (v[0], v[1], 1.0)
                x, y = self.cell(r, c)
                math_text(d, x, y, v[0], self.size, a * v[2], color=v[1])


# ---------- 场景 ----------

def scene_title(d, t, a):
    text(d, W / 2, H / 2, "矩阵乘法", 132, TEXT, a * appear(t, 0.2, 0.7), bold=True)


def generic(sym, rows, cols):
    """一般矩阵的 4×4 示意排布：两行、两列，加省略号。"""
    return [f"{sym}_11", f"{sym}_12", "⋯", f"{sym}_1{cols}",
            f"{sym}_21", f"{sym}_22", "⋯", f"{sym}_2{cols}",
            "⋮", "⋮", "⋱", "⋮",
            f"{sym}_{rows}1", f"{sym}_{rows}2", "⋯", f"{sym}_{rows}{cols}"]


def scene_definition(d, t, a):
    ga = Mat(162, 232, 4, 4, 104, 84, 22, size=40)
    gb = Mat(752, 232, 4, 4, 104, 84, 22, size=40)
    gc = Mat(1342, 232, 4, 4, 104, 84, 22, size=40)
    a_a, a_b, a_c = appear(t, 0.4), appear(t, 0.9), appear(t, 1.4)

    # 第 1 部分：维数
    a_dim = span(t, 2.2, 6.2)
    h_in = span(t, 3.4, 6.2)
    # 第 2 部分：元素公式
    h = span(t, 7.4, 15.3)

    box(d, ga.row_box(1), BLUE, a * h)
    box(d, gb.col_box(1), ORANGE, a * h)
    box(d, gc.cell_box(1, 1), GREEN, a * h)

    math_text(d, (ga.right + gb.left) / 2, ga.cy, "·", 88, a * appear(t, 0.7))
    math_text(d, (gb.right + gc.left) / 2, ga.cy, "=", 88, a * appear(t, 1.2))

    for m, al, ent, keep in ((ga, a_a, generic("a", "m", "n"), lambda r, c: r == 1),
                             (gb, a_b, generic("b", "n", "p"), lambda r, c: c == 1),
                             (gc, a_c, generic("c", "m", "p"), lambda r, c: r == 1 and c == 1)):
        m.brackets(d, a * al)
        for r in range(4):
            for c in range(4):
                ea = al if keep(r, c) else al * (1 - 0.6 * h)
                x, y = m.cell(r, c)
                math_text(d, x, y, ent[r * 4 + c], m.size, a * ea)

    # 维数标签。只有 A 的 n 和 B 的 n（中间维数）加框变色
    for m, before, inner, after, boxed in ((ga, "m×", "n", "", True), (gb, "", "n", "×p", True), (gc, "m×", "", "p", False)):
        segs = [(before, MUTED), (inner, mix(MUTED, ORANGE, h_in)), (after, MUTED)]
        _, width, spans = math_layout(segs, 52)
        if a * a_dim > 0:
            if boxed:
                x0, x1 = m.cx - width / 2 + spans[1][0], m.cx - width / 2 + spans[1][1]
                box(d, (x0 - 9, 640 - 34, x1 + 9, 640 + 34), ORANGE, a * a_dim * h_in, fill=0.12)
            math_text(d, m.cx, 640, segs, 52, a * a_dim)

    formula = [("c_ij", GREEN), (" = ", TEXT),
               ("a_i1", BLUE), (" · ", TEXT), ("b_1j", ORANGE), (" + ", TEXT),
               ("a_i2", BLUE), (" · ", TEXT), ("b_2j", ORANGE), (" + ⋯ + ", TEXT),
               ("a_in", BLUE), (" · ", TEXT), ("b_nj", ORANGE)]
    math_text(d, W / 2, 770, formula, 64, a * span(t, 8.6, 15.3, 0.8, 0.5))

    text(d, W / 2, 950, "中间维数相等，才能相乘", 46, TEXT, a * span(t, 3.4, 6.2))
    text(d, W / 2, 950, "C 的第 i 行第 j 列 = A 的第 i 行 × B 的第 j 列", 46, TEXT, a * span(t, 8.6, 15.3))


# 计算步骤：(行, 列, 高亮开始, 第一项, 第二项, 结果)
STEPS = [
    (0, 0, 2.0, 2.7, 3.6, 4.7),
    (0, 1, 6.6, 7.1, 7.6, 8.3),
    (1, 0, 9.4, 9.9, 10.4, 11.1),
    (1, 1, 12.2, 12.7, 13.2, 13.9),
]
HL_END = 15.0


def scene_compute(d, t, a):
    ma = Mat(217, 300, 2, 2, 150, 130, 24, size=72)
    mb = Mat(735, 300, 2, 2, 150, 130, 24, size=72)
    mc = Mat(1253, 300, 2, 2, 150, 130, 24, size=72)
    a_a, a_b, a_c = appear(t, 0.3), appear(t, 0.7), appear(t, 1.1)

    # 高亮框：每一步淡入，下一步开始时淡出
    for k, (i, j, ts, *_) in enumerate(STEPS):
        nxt = STEPS[k + 1][2] if k + 1 < len(STEPS) else HL_END
        hk = appear(t, ts, 0.4) * (1 - appear(t, nxt, 0.4))
        box(d, ma.row_box(i), BLUE, a * hk)
        box(d, mb.col_box(j), ORANGE, a * hk)
    for i, j, _, _, _, t3 in STEPS:
        box(d, mc.cell_box(i, j), GREEN, a * span(t, t3, t3 + 1.0, 0.3, 0.6))

    math_text(d, (ma.right + mb.left) / 2, ma.cy, "·", 88, a * appear(t, 0.5))
    math_text(d, (mb.right + mc.left) / 2, ma.cy, "=", 88, a * appear(t, 0.9))
    for m, al, name, vals in ((ma, a_a, "A", A_NUM), (mb, a_b, "B", B_NUM)):
        m.brackets(d, a * al)
        m.entries(d, flat(vals), a * al)
        math_text(d, m.cx, m.top - 62, name, 56, a * al, color=MUTED)
    mc.brackets(d, a * a_c)
    math_text(d, mc.cx, mc.top - 62, "C", 56, a * a_c, color=MUTED)
    for i, j, _, _, _, t3 in STEPS:
        x, y = mc.cell(i, j)
        shown = appear(t, t3 + 0.1, 0.4)
        math_text(d, x, y, "?", mc.size, a * a_c * (1 - shown), color=MUTED)
        math_text(d, x, y, str(C_NUM[i][j]), mc.size, a * a_c * shown, color=GREEN)

    for k, (i, j, _, t1, t2, t3) in enumerate(STEPS):
        nxt = STEPS[k + 1][3] if k + 1 < len(STEPS) else HL_END + 0.3
        la = appear(t, t1, 0.4) * (1 - appear(t, nxt - 0.35, 0.3))
        if la <= 0:
            continue
        parts = [
            ([(str(A_NUM[i][0]), BLUE), (" × ", TEXT), (str(B_NUM[0][j]), ORANGE)], appear(t, t1, 0.4)),
            ([(" + ", TEXT), (str(A_NUM[i][1]), BLUE), (" × ", TEXT), (str(B_NUM[1][j]), ORANGE)], appear(t, t2, 0.4)),
            ([(" = ", TEXT), (str(C_NUM[i][j]), GREEN)], appear(t, t3, 0.4)),
        ]
        math_parts(d, W / 2, 735, parts, 76, a * la)

    text(d, W / 2, 950, "每个元素 = A 的一行 × B 的一列", 46, TEXT, a * appear(t, 2.0))


def scene_properties(d, t, a):
    y1, y2, y3 = 300, 545, 790
    lx, fx = 200, 540
    r1 = appear(t, 0.5, 0.7) * (1 - 0.45 * appear(t, 8.2, 0.6))
    r2 = appear(t, 8.4, 0.7) * (1 - 0.45 * appear(t, 13.4, 0.6))
    r3 = appear(t, 13.6, 0.7)

    # 不满足交换律：同一组 A、B，两个不同的结果
    text(d, lx, y1, "不满足交换律", 44, MUTED, a * r1, anchor="lm")
    math_text(d, fx, y1, [("AB", TEXT), (" ≠ ", RED), ("BA", TEXT)], 80, a * r1, anchor="l")
    n1 = a * r1 * appear(t, 2.2, 0.7)
    x = 930
    for lab, vals in (("AB =", C_NUM), ("BA =", BA_NUM)):
        x += math_text(d, x, y1, lab, 46, n1, anchor="l") + 28
        m = Mat(x, y1 - 66, 2, 2, 84, 66, 16, size=40)
        m.brackets(d, n1, lw=4)
        m.entries(d, flat(vals), n1)
        x = m.right + 84

    # 结合律
    text(d, lx, y2, "结合律", 44, MUTED, a * r2, anchor="lm")
    math_text(d, fx, y2, [("(AB)C", TEXT), (" = ", GREEN), ("A(BC)", TEXT)], 80, a * r2, anchor="l")

    # 分配律
    text(d, lx, y3, "分配律", 44, MUTED, a * r3, anchor="lm")
    left = [("A(B + C)", TEXT), (" = ", GREEN), ("AB + AC", TEXT)]
    right = [("(A + B)C", TEXT), (" = ", GREEN), ("AC + BC", TEXT)]
    w = math_text(d, fx, y3, left, 64, a * r3, anchor="l")
    math_text(d, fx + w + 110, y3, right, 64, a * r3, anchor="l")


def _vectors_ax(d, t, a):
    """矩阵乘向量 = 各列的线性组合。"""
    ma = Mat(250, 300, 2, 2, 120, 104, 22, size=60)
    mx = Mat(622, 300, 2, 1, 120, 104, 22, size=60)
    my = Mat(874, 300, 2, 1, 120, 104, 22, size=60)
    a_a, a_x, a_ops = appear(t, 0.4), appear(t, 0.8), appear(t, 1.2)
    h = appear(t, 3.0)
    a_y = appear(t, 8.6)

    for c in range(2):
        box(d, ma.col_box(c), BLUE, a * h)
    math_text(d, (ma.right + mx.left) / 2, ma.cy, "·", 80, a * a_ops)
    math_text(d, (mx.right + my.left) / 2, ma.cy, "=", 80, a * a_ops)
    ma.brackets(d, a * a_a)
    ma.entries(d, flat(A_NUM), a * a_a)
    mx.brackets(d, a * a_x)
    mx.entries(d, [(str(v), ORANGE) for v in X_NUM], a * a_x)
    my.brackets(d, a * a_y)
    my.entries(d, [(str(v), GREEN) for v in AX_NUM], a * a_y)
    math_text(d, ma.cx, ma.top - 58, "A", 56, a * a_a)
    math_text(d, mx.cx, mx.top - 58, "x", 56, a * a_x, color=ORANGE)
    math_text(d, my.cx, my.top - 58, "Ax", 56, a * a_y, color=GREEN)
    math_text(d, ma.cell(0, 0)[0], ma.bottom + 52, "a_1", 50, a * h, color=BLUE)
    math_text(d, ma.cell(0, 1)[0], ma.bottom + 52, "a_2", 50, a * h, color=BLUE)
    math_text(d, 622, 700, [("Ax", GREEN), (" = ", TEXT), ("x_1", ORANGE), ("a_1", BLUE),
                            (" + ", TEXT), ("x_2", ORANGE), ("a_2", BLUE)], 76, a * appear(t, 1.8, 0.8))

    # 右侧：二维示意。x₁·a₁ 与 x₂·a₂ 首尾相接，结果是 Ax。
    p1 = (X_NUM[0] * A_NUM[0][0], X_NUM[0] * A_NUM[1][0])
    p2 = (p1[0] + X_NUM[1] * A_NUM[0][1], p1[1] + X_NUM[1] * A_NUM[1][1])
    gx, gy = math.ceil(p2[0]) + 1, math.ceil(p2[1]) + 1   # 网格范围：x 取 -1 到 gx，y 取 -1 到 gy
    ox, oy, u = 1238, 680, 88

    def pt(px, py):
        return ox + px * u, oy - py * u

    def beside(p, q, dist):
        """线段 p→q 的中点，沿法线向右下偏移 dist 像素。"""
        dx, dy = q[0] - p[0], q[1] - p[1]
        n = math.hypot(dx, dy)
        return (p[0] + q[0]) / 2 - dy / n * dist, (p[1] + q[1]) / 2 + dx / n * dist

    ag = a * appear(t, 4.2)
    for k in range(-1, gx + 1):
        x = ox + k * u
        d.line([(x, oy - gy * u), (x, oy + u)], fill=mix(BG, MUTED, (0.6 if k == 0 else 0.22) * ag), width=2 if k == 0 else 1)
    for k in range(-1, gy + 1):
        y = oy - k * u
        d.line([(ox - u, y), (ox + gx * u, y)], fill=mix(BG, MUTED, (0.6 if k == 0 else 0.22) * ag), width=2 if k == 0 else 1)

    arrow(d, pt(0, 0), pt(*p1), fade(BLUE, a), g=ease(ramp(t, 5.0, 6.0)))
    arrow(d, pt(*p1), pt(*p2), fade(BLUE, a), g=ease(ramp(t, 6.4, 7.4)))
    arrow(d, pt(0, 0), pt(*p2), fade(GREEN, a), g=ease(ramp(t, 8.0, 9.0)))
    x, y = beside(pt(0, 0), pt(*p1), 50)
    math_text(d, x, y, f"{X_NUM[0]}a_1", 44, a * appear(t, 5.8), color=BLUE)
    x, y = beside(pt(*p1), pt(*p2), 44)
    math_text(d, x, y, "a_2", 44, a * appear(t, 7.2), color=BLUE)
    x, y = pt(*p2)
    math_text(d, x + 31, y - 25, "Ax", 44, a * appear(t, 8.8), color=GREEN)

    text(d, W / 2, 950, "矩阵乘向量 = 各列的线性组合", 46, TEXT, a * span(t, 3.0, 12.4))


def _vectors_ab(d, t, a):
    """AB 的每一列 = A 乘 B 的对应列。"""
    mb = Mat(420, 300, 2, 2, 120, 104, 22, size=60)
    mc = Mat(1140, 300, 2, 2, 120, 104, 22, size=60)
    a_b, a_c = appear(t, 13.0), appear(t, 13.3)
    h = appear(t, 14.2)

    for c in range(2):
        box(d, mb.col_box(c), ORANGE, a * h)
        box(d, mc.col_box(c), GREEN, a * h)
    mb.brackets(d, a * a_b)
    mb.entries(d, flat(B_NUM), a * a_b)
    mc.brackets(d, a * a_c)
    mc.entries(d, flat(C_NUM), a * a_c)
    math_text(d, mb.cx, mb.top - 58, "B", 56, a * a_b)
    math_text(d, mc.cx, mc.top - 58, "C", 56, a * a_c)
    math_text(d, mb.cell(0, 0)[0], mb.bottom + 52, "b_1", 50, a * h, color=ORANGE)
    math_text(d, mb.cell(0, 1)[0], mb.bottom + 52, "b_2", 50, a * h, color=ORANGE)
    math_text(d, mc.cell(0, 0)[0], mc.bottom + 52, "Ab_1", 50, a * h, color=GREEN)
    math_text(d, mc.cell(0, 1)[0], mc.bottom + 52, "Ab_2", 50, a * h, color=GREEN)

    arrow(d, (780, mb.cy), (1040, mb.cy), fade(TEXT, a), width=5, g=ease(ramp(t, 15.4, 16.2)))
    text(d, 910, mb.cy - 46, "左乘 A", 44, TEXT, a * appear(t, 15.8))
    math_text(d, W / 2, 700, [("AB", TEXT), (" = [ ", TEXT), ("Ab_1", GREEN), ("    ", TEXT), ("Ab_2", GREEN), (" ]", TEXT)],
              76, a * appear(t, 16.6, 0.8))
    text(d, W / 2, 950, "AB 的每一列 = A 乘 B 的对应列", 46, TEXT, a * span(t, 14.2, 23.4))


def scene_vectors(d, t, a):
    pa = a * (1 - appear(t, 12.4, 0.6))
    pb = a * appear(t, 13.0, 0.6)
    if pa > 0:
        _vectors_ax(d, t, pa)
    if pb > 0:
        _vectors_ab(d, t, pb)


def scene_summary(d, t, a):
    lines = ["每个元素 = 一行 × 一列", "不可交换 · 可结合 · 可分配", "矩阵乘向量 = 各列的线性组合"]
    for k, line in enumerate(lines):
        text(d, W / 2, 380 + 160 * k, line, 58, TEXT, a * appear(t, 0.3 + 0.6 * k, 0.7))


# (名称, 时长, 场景函数, 标题)
TIMELINE = [
    ("title", 3.0, scene_title, None),
    ("definition", 16.0, scene_definition, "① 定义"),
    ("compute", 19.0, scene_compute, "② 计算"),
    ("properties", 22.0, scene_properties, "③ 性质"),
    ("vectors", 24.0, scene_vectors, "④ 与向量"),
    ("summary", 6.0, scene_summary, None),
]
TOTAL = sum(s[1] for s in TIMELINE)


def render(t):
    """渲染 t 秒处的一帧。"""
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    start = 0.0
    for k, (_, dur, fn, header) in enumerate(TIMELINE):
        last = k == len(TIMELINE) - 1
        if start <= t < start + dur or (last and t >= start + dur):
            lt = t - start
            a = appear(lt, 0.0, 0.5) if last else appear(lt, 0.0, 0.5) * (1 - appear(lt, dur - 0.5, 0.5))
            if header:
                text(d, 120, 96, header, 44, MUTED, a, anchor="lm")
            fn(d, lt, a)
            break
        start += dur
    return im


# ---------- 输出 ----------

def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        exe = shutil.which("ffmpeg")
        if not exe:
            sys.exit("找不到 ffmpeg：请先 pip install imageio-ffmpeg，或把 ffmpeg 放进 PATH。")
        return exe


def render_video(out):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    total = round(TOTAL * FPS)
    frames = Path(tempfile.mkdtemp(prefix="matmul_frames_"))
    try:
        prev_raw = prev_path = None
        for i in range(total):
            im = render(i / FPS)
            raw = im.tobytes()
            path = frames / f"{i:05d}.png"
            if raw == prev_raw:      # 静止画面直接复用上一帧
                shutil.copyfile(prev_path, path)
            else:
                im.save(path, compress_level=1)
                prev_raw, prev_path = raw, path
            if i % 300 == 0:
                print(f"帧 {i}/{total}", flush=True)
        cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "warning", "-y",
               "-framerate", str(FPS), "-i", str(frames / "%05d.png"),
               "-vf", "scale=out_color_matrix=bt709:out_range=tv",
               "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
               "-movflags", "+faststart", str(out)]
        subprocess.run(cmd, check=True)
    finally:
        shutil.rmtree(frames, ignore_errors=True)
    print(f"完成：{out}")


def render_stills(times, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for t in times:
        path = out_dir / f"t{t:06.2f}.png"
        render(t).save(path)
        print(path)


def main():
    ap = argparse.ArgumentParser(description="生成矩阵乘法演示视频")
    ap.add_argument("--stills", nargs="*", type=float, metavar="秒", help="只渲染这些时间点的静帧")
    ap.add_argument("--stills-dir", default=str(ROOT / "checks" / "stills"), help="静帧输出目录")
    args = ap.parse_args()
    selfcheck()
    if args.stills is not None:
        render_stills(args.stills, args.stills_dir)
    else:
        render_video(ROOT / "out" / "matrix_multiplication.mp4")


if __name__ == "__main__":
    main()
