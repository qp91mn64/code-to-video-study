# -*- coding: utf-8 -*-
"""成片自检：从 MP4 抽取关键帧拼成联系表，并记录视频信息。

用法（在脚本所在目录运行）：
    python check_video.py

输出：checks/<时间戳>_contact_sheet.png、checks/<时间戳>_check.log
自动检查只管格式和画面是否为空；排版、缺字、重叠要靠人看联系表。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
VIDEO = ROOT / "out" / "matrix_multiplication.mp4"
W, H, FPS, TOTAL = 1920, 1080, 30, 90.0
BG = (16, 20, 28)
FONT_CJK = r"C:\Windows\Fonts\msyh.ttc"

# 关键时间点（秒）：每个场景至少一帧，覆盖各步动画的结果
TIMES = [
    (1.5, "标题"),
    (8.0, "定义：维数"),
    (12.0, "定义：元素公式"),
    (23.0, "计算：第 1 个元素"),
    (24.5, "计算：第 1 个结果"),
    (28.5, "计算：第 2 个结果"),
    (33.6, "计算：第 4 个结果"),
    (36.5, "计算：完成"),
    (44.5, "性质：不可交换"),
    (52.0, "性质：结合律"),
    (57.0, "性质：分配律"),
    (65.5, "与向量：公式"),
    (71.0, "与向量：线性组合"),
    (76.5, "与向量：AB 的列"),
    (82.0, "与向量：AB 的列"),
    (88.5, "小结"),
]


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        exe = shutil.which("ffmpeg")
        if not exe:
            sys.exit("找不到 ffmpeg：请先 pip install imageio-ffmpeg，或把 ffmpeg 放进 PATH。")
        return exe


def run(cmd, log):
    """运行 ffmpeg，输出写进日志文件（不用管道）。"""
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n$ {' '.join(str(c) for c in cmd)}\n")
        fh.flush()
        subprocess.run(cmd, stdout=fh, stderr=fh, check=False)


def main():
    if not VIDEO.exists():
        sys.exit(f"找不到成片：{VIDEO}")
    ff = ffmpeg_exe()
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    checks = ROOT / "checks"
    checks.mkdir(parents=True, exist_ok=True)
    log = checks / f"{stamp}_check.log"
    sheet = checks / f"{stamp}_contact_sheet.png"
    log.write_text(f"成片自检 {stamp}\n视频：{VIDEO.name}\n大小：{VIDEO.stat().st_size} 字节\n", encoding="utf-8")

    # 1. 视频信息与帧数
    run([ff, "-hide_banner", "-i", str(VIDEO)], log)
    run([ff, "-hide_banner", "-i", str(VIDEO), "-map", "0:v:0", "-c", "copy", "-f", "null", "-"], log)
    info = log.read_text(encoding="utf-8")
    dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    seconds = int(dur[1]) * 3600 + int(dur[2]) * 60 + float(dur[3]) if dur else None
    frames = re.search(r"frame=\s*(\d+)", info)
    frames = int(frames[1]) if frames else None

    # 2. 抽帧
    tmp = Path(tempfile.mkdtemp(prefix="matmul_check_"))
    results, thumbs = [], []
    try:
        for t, name in TIMES:
            png = tmp / f"t{t:06.2f}.png"
            run([ff, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t}", "-i", str(VIDEO), "-frames:v", "1", str(png)], log)
            im = Image.open(png).convert("RGB")
            corner = im.getpixel((4, H - 5))
            inked = sum(1 for p in im.resize((480, 270)).getdata() if max(abs(p[i] - BG[i]) for i in range(3)) > 24)
            results.append((t, name, im.size == (W, H), corner, inked))
            thumbs.append((t, name, im.resize((480, 270), Image.LANCZOS)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 3. 联系表
    cols, tw, th, strip = 4, 480, 270, 34
    rows = -(-len(thumbs) // cols)
    canvas = Image.new("RGB", (cols * tw, rows * (th + strip)), (40, 46, 58))
    d = ImageDraw.Draw(canvas)
    f = ImageFont.truetype(FONT_CJK, 22)
    for k, (t, name, th_im) in enumerate(thumbs):
        x, y = (k % cols) * tw, (k // cols) * (th + strip)
        canvas.paste(th_im, (x, y))
        d.text((x + 8, y + th + 4), f"{t:.1f} 秒  {name}", font=f, fill=(232, 235, 240))
    canvas.save(sheet)

    # 4. 判定
    problems = []
    if seconds is None or abs(seconds - TOTAL) > 0.05:
        problems.append(f"时长 {seconds} 秒，应为 {TOTAL} 秒")
    if frames != round(TOTAL * FPS):
        problems.append(f"帧数 {frames}，应为 {round(TOTAL * FPS)}")
    if "Video: h264" not in info or "yuv420p" not in info:
        problems.append("编码不是 H.264 / yuv420p")
    if f"{W}x{H}" not in info or "30 fps" not in info:
        problems.append(f"分辨率或帧率不是 {W}x{H} / {FPS} fps")
    for t, name, size_ok, corner, inked in results:
        if not size_ok:
            problems.append(f"{t} 秒：尺寸不对")
        if max(abs(corner[i] - BG[i]) for i in range(3)) > 4:
            problems.append(f"{t} 秒：背景色偏差 {corner}")
        if inked < 200:
            problems.append(f"{t} 秒：画面几乎是空的")

    lines = ["", "== 抽帧结果 =="]
    for t, name, size_ok, corner, inked in results:
        lines.append(f"{t:5.1f} 秒  {name}  尺寸{'正常' if size_ok else '异常'}  角点色 {corner}  有内容像素 {inked}")
    lines += ["", "== 自动检查 ==", "全部通过" if not problems else "未通过："] + [f"- {p}" for p in problems]
    lines += ["", f"联系表：{sheet.name}", "说明：排版、缺字、重叠不在自动检查范围内，需要看联系表。"]
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
