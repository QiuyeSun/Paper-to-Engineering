"""Cover image for the ModelScope space (1200 x 675): python3 deploy/modelscope_studio/make_cover.py"""
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, S = 1200, 675, 2  # drawn at 2x, downscaled for smooth edges
OUT = Path(__file__).resolve().parent / "cover.png"
EN = "/System/Library/Fonts/Avenir Next.ttc"
ZH = "/System/Library/Fonts/Hiragino Sans GB.ttc"

img = Image.new("RGB", (W * S, H * S))
px = img.load()
top, bot = (10, 37, 102), (31, 79, 168)  # deep navy -> platform blue, diagonal
for y in range(H * S):
    for x in range(0, W * S):
        t = min(1.0, max(0.0, (x / (W * S)) * 0.45 + (y / (H * S)) * 0.55))
        px[x, y] = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))

# faint network motif on the right: nodes and edges like a power / pipe network
layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
d = ImageDraw.Draw(layer)
random.seed(134)
nodes = []
for _ in range(46):
    x = random.uniform(0.79, 1.02) * W * S
    y = random.uniform(-0.02, 1.02) * H * S
    nodes.append((x, y))
for i, (x1, y1) in enumerate(nodes):
    near = sorted(nodes, key=lambda p: (p[0] - x1) ** 2 + (p[1] - y1) ** 2)[1:3]
    for x2, y2 in near:
        d.line([(x1, y1), (x2, y2)], fill=(160, 195, 255, 70), width=2 * S)
for x, y in nodes:
    r = random.choice((4, 5, 7)) * S
    d.ellipse([x - r, y - r, x + r, y + r], fill=(200, 222, 255, 150))
glow = layer.filter(ImageFilter.GaussianBlur(1.2 * S))
img = Image.alpha_composite(img.convert("RGBA"), glow)

d = ImageDraw.Draw(img)
f_title = ImageFont.truetype(EN, 84 * S, index=2)   # Avenir Next Demi Bold
f_sub = ImageFont.truetype(ZH, 34 * S, index=1)
f_flow = ImageFont.truetype(ZH, 22 * S, index=0)
f_tag = ImageFont.truetype(EN, 22 * S, index=0)
x0 = 84 * S
d.rounded_rectangle([x0, 168 * S, x0 + 64 * S, 174 * S], radius=3 * S, fill=(120, 170, 255))
d.text((x0, 196 * S), "Paper-to-Engineering", font=f_title, fill=(255, 255, 255))
d.text((x0, 318 * S), "大语言模型驱动的多智能体电力系统自主分析框架", font=f_sub, fill=(222, 233, 255))
# pipeline chips
steps = ["文献检索", "原算例复现", "跨算例迁移", "方案推荐"]
cx, cy = x0, 410 * S
for i, s in enumerate(steps):
    tw = d.textlength(s, font=f_flow)
    box = [cx, cy, cx + tw + 36 * S, cy + 46 * S]
    chip = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(chip).rounded_rectangle(box, radius=23 * S, fill=(255, 255, 255, 34), outline=(170, 200, 255, 255), width=2 * S)
    img.alpha_composite(chip)
    d = ImageDraw.Draw(img)
    d.text((cx + 18 * S, cy + 9 * S), s, font=f_flow, fill=(255, 255, 255))
    cx = box[2]
    if i < len(steps) - 1:
        ax = cx + 10 * S
        d.line([(ax, cy + 23 * S), (ax + 18 * S, cy + 23 * S)], fill=(170, 200, 255), width=3 * S)
        d.polygon([(ax + 18 * S, cy + 16 * S), (ax + 27 * S, cy + 23 * S), (ax + 18 * S, cy + 30 * S)], fill=(170, 200, 255))
        cx = ax + 37 * S
d.text((x0, 560 * S), "An LLM-Based Agentic AI Framework for Autonomous Power System Analysis", font=f_tag, fill=(170, 195, 240))
img.convert("RGB").resize((W, H), Image.LANCZOS).save(OUT, optimize=True)
print(OUT)
