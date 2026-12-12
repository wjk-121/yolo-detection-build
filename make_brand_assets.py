# -*- coding: utf-8 -*-
"""生成 YOLO 智能检测平台的品牌图标资源（可重复运行，产出进 build/assets/）。

产品定位（以 index.html 首页为准，勿窄化成"安全帽检测"）：
  基于 YOLO 的智能检测平台 —— 支持自定义训练多类型目标检测模型、动态切换
  模型权重，对任意目标识别推理，可扩展各类业务功能，适用于企业项目、
  教学实训与学科竞赛。安全帽只是其中一个比赛项目分支。

因此图标**不出现任何具体被检测物体**，改用通用符号：
  * 四角 bounding box —— YOLO 目标检测最通用、最无歧义的视觉符号
  * 中央 "YOLO" 字标 —— 与网页 brand-logo / favicon 一致
  * 琥珀金 #c9986b —— 与 css/style.css 的 --accent 品牌色一致
  * 深蓝灰底 —— 与 --bg / --card 深色 UI 一致

产出：
  build/assets/YOLO.ico     多尺寸图标（16/32/48/64/128/256，PNG 压缩）
                            16/32 用简化 "Y" 字标，保证小尺寸可辨
                            → 用于安装后的启动入口 / 桌面快捷方式 / 开始菜单
  build/assets/setup.ico    多尺寸「安装包」专用图标
                            → 只给 SetupIconFile（安装包 exe 与安装向导）用，
                              不进客户包。**完全复用 YOLO.ico 的底图**：深蓝灰
                              渐变、金色四角 bounding box、YOLO 字标、品牌短
                              横线、权重节点、琥珀金配色一个不少；唯一的差异是
                              右下角叠加一枚「琥珀金圆 + 白色向下安装箭头」徽章。
                              这样既保持系统视觉特征一致（一眼认出是同一产品），
                              又能明确区分「安装包 exe」与「安装后的启动快捷
                              方式」，不会点错。
  build/assets/wizard.bmp   Inno 安装向导左侧品牌图（164x314）
  build/assets/brand.png    1024 主图（备查／后续做网页 favicon 用）

用便携 runtime 的解释器运行（Pillow 已在 runtime 中，不装新依赖）：
  runtime/python.exe make_brand_assets.py
"""
import io
import os
import struct
from PIL import Image, ImageDraw, ImageFilter, ImageFont

BUILD = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BUILD, "assets")
os.makedirs(OUT, exist_ok=True)

W = 1024
SS = 3                      # 超采样倍率，保证小尺寸图标边缘平滑
S = W * SS

BG1 = (24, 31, 42)         # 接近 --bg #1b222d
BG2 = (46, 58, 74)         # 接近 --card-2 #2a3340
ACCENT = (201, 152, 107)    # --accent #c9986b
ACCENT_LIGHT = (226, 183, 140)
WHITE = (242, 239, 233)     # --text #eceae5


def q(v):
    return int(round(v * SS))


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient(size, c1, c2, diagonal=True):
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = ((x + y) / (2.0 * size)) if diagonal else (y / float(size))
            px[x, y] = lerp(c1, c2, min(1.0, t))
    return img


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1],
                                        radius=radius, fill=255)
    return m


def latin_font(size):
    for p in (r"C:\Windows\Fonts\segoeuib.ttf",
              r"C:\Windows\Fonts\arialbd.ttf",
              r"C:\Windows\Fonts\segoeui.ttf"):
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                pass
    return ImageFont.load_default()


def cn_font(size, bold=False):
    for p in ((r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc")
              if bold else (r"C:\Windows\Fonts\msyh.ttc",
                            r"C:\Windows\Fonts\simhei.ttf")):
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                pass
    return ImageFont.load_default()


def draw_detection_frame(d):
    """四角 bounding box：通用目标检测符号，不绑定任何具体物体。"""
    near, far = q(150), q(874)
    arm, th, rad = q(148), q(22), q(11)
    # 左上
    d.rounded_rectangle([near, near, near + arm, near + th], radius=rad, fill=ACCENT)
    d.rounded_rectangle([near, near, near + th, near + arm], radius=rad, fill=ACCENT)
    # 右上
    d.rounded_rectangle([far - arm, near, far, near + th], radius=rad, fill=ACCENT)
    d.rounded_rectangle([far - th, near, far, near + arm], radius=rad, fill=ACCENT)
    # 左下
    d.rounded_rectangle([near, far - th, near + arm, far], radius=rad, fill=ACCENT)
    d.rounded_rectangle([near, far - arm, near + th, far], radius=rad, fill=ACCENT)
    # 右下
    d.rounded_rectangle([far - arm, far - th, far, far], radius=rad, fill=ACCENT)
    d.rounded_rectangle([far - th, far - arm, far, far], radius=rad, fill=ACCENT)


def draw_install_badge(d, small=False):
    """「安装包」徽章：琥珀金圆 + 白色向下安装箭头 + 托盘。

    绘制在 build_master() 的超采样画布上，所以底图的全部系统特征元素
    （渐变、网格、柔光、金色四角框、YOLO 字标、短横线、节点）原样保留。

    * 大尺寸：徽章圆心 (730,730)、半径 108，最外缘 847 < 四角框右下角
      起始线 852，因此**完全不遮挡**任何一条检测框角线，也不压字标。
    * 小尺寸（16/32px）：徽章适度放大到半径 150，保证缩小后仍看得出
      「有个安装角标」，代价是压住 Y 字标右下角一点——这与常见的
      「应用角标」视觉习惯一致。

    注意：这里所有坐标都要走 q()（超采样倍率 SS），与 build_master()
    的绘制坐标系保持一致。
    """
    if small:
        cx, cy, r, ring = q(752), q(752), q(150), q(12)
    else:
        cx, cy, r, ring = q(730), q(730), q(108), q(9)

    def sc(v):
        return int(round(v * r))

    # 深色描边：让徽章从深蓝灰底图里「浮」出来
    d.ellipse([cx - r - ring, cy - r - ring,
               cx + r + ring, cy + r + ring],
              fill=(16, 22, 31, 242))
    # 琥珀金圆面（与品牌 --accent 同色）
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ACCENT)
    # 左上柔和高光弧，增加立体感
    d.arc([cx - r, cy - r, cx + r, cy + r], 190, 335,
          fill=ACCENT_LIGHT, width=max(2, q(7)))
    # 白色向下箭头（下载 / 安装语义）
    d.rounded_rectangle([cx - sc(0.20), cy - sc(0.56),
                         cx + sc(0.20), cy + sc(0.04)],
                        radius=sc(0.10), fill=WHITE)
    d.polygon([(cx - sc(0.50), cy + sc(0.02)),
               (cx + sc(0.50), cy + sc(0.02)),
               (cx, cy + sc(0.52))], fill=WHITE)
    # 托盘横条
    d.rounded_rectangle([cx - sc(0.54), cy + sc(0.60),
                         cx + sc(0.54), cy + sc(0.74)],
                        radius=sc(0.07), fill=WHITE)


def build_master(small=False, badge=False):
    """small=True 时中央只放一个大 "Y"，供 16/32px 图标使用。

    badge=True 时在共享底图上叠加安装包角标（供 setup.ico 使用），
    其余系统视觉元素与快捷方式图标完全一致。
    """
    base = gradient(S, BG1, BG2)
    d = ImageDraw.Draw(base, "RGBA")
    # 极淡的科技网格
    for i in range(0, S, q(64)):
        d.line([(i, 0), (i, S)], fill=(255, 255, 255, 9), width=max(1, SS))
        d.line([(0, i), (S, i)], fill=(255, 255, 255, 9), width=max(1, SS))
    # 右上琥珀柔光
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([q(480), q(-360), q(1240), q(560)],
                                 fill=(201, 152, 107, 78))
    glow = glow.filter(ImageFilter.GaussianBlur(q(110)))
    base = Image.alpha_composite(base.convert("RGBA"), glow)
    d = ImageDraw.Draw(base, "RGBA")

    draw_detection_frame(d)

    # 中央字标
    text = "Y" if small else "YOLO"
    fsize = q(560) if small else q(212)
    fnt = latin_font(fsize)
    d.text((S // 2, q(490)), text, font=fnt, fill=WHITE, anchor="mm")

    # 字标下方的琥珀金短横线（品牌点缀，也呼应"检测框标签条"）
    # 带角标时略缩右端，避免与右下角徽章的描边轻微相交
    line_right = q(600) if badge else q(632)
    d.rounded_rectangle([q(392), q(650), line_right, q(664)],
                        radius=q(7), fill=ACCENT_LIGHT)
    if not small:
        # 三个小节点：多模型 / 动态切换权重；中间高亮表示当前生效的权重
        for i, x in enumerate((430, 512, 594)):
            color = ACCENT_LIGHT if i == 1 else (201, 152, 107, 150)
            d.ellipse([q(x - 11), q(704), q(x + 11), q(726)], fill=color)

    if badge:
        draw_install_badge(d, small)

    master = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    master.paste(base, (0, 0))
    master.putalpha(rounded_mask(S, q(206)))
    return master.resize((W, W), Image.LANCZOS).convert("RGBA")


def build_setup_master(small=False):
    """安装包图标 = 产品图标原样 + 右下角「安装」角标。

    不再另做一套配色/图形：用户要求安装包图标保留本系统的页面特征元素，
    所以直接委托 build_master(badge=True)，共享深蓝灰渐变、金色四角检测框、
    YOLO 字标、品牌短横线、权重节点与琥珀金配色；差异仅在右下角那枚
    琥珀金圆 + 白色向下安装箭头徽章，既能一眼认出同一产品，也能分清
    「安装包」与「安装后的启动图标」。
    """
    return build_master(small=small, badge=True)


def png_bytes(img, size):
    buf = io.BytesIO()
    img.resize((size, size), Image.LANCZOS).save(buf, "PNG", optimize=True)
    return buf.getvalue()


def make_ico(full, small, path):
    # 16/32 用简化字标，48 及以上用完整 "YOLO"
    plan = [(16, small), (32, small), (48, full),
            (64, full), (128, full), (256, full)]
    blobs = [(s, png_bytes(img, s)) for s, img in plan]
    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries, data = b"", b""
    for size, blob in blobs:
        b = size if size < 256 else 0
        entries += struct.pack("<BBBBHHII", b, b, 0, 0, 1, 32,
                               len(blob), offset)
        data += blob
        offset += len(blob)
    with open(path, "wb") as f:
        f.write(header + entries + data)


def make_wizard(full, path):
    """Inno 安装向导左侧品牌图 164x314（BMP）。"""
    w, h = 164, 314
    bg = gradient(h, BG1, BG2, diagonal=False).resize((w, h))
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    img.paste(bg, (0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    d.rectangle([0, 0, w - 1, 3], fill=ACCENT)
    icon = full.resize((104, 104), Image.LANCZOS)
    img.paste(icon, (30, 52), icon)
    lines = (("YOLO", 174, latin_font(22), (255, 255, 255, 250)),
             ("智能检测平台", 202, cn_font(16, bold=True), (255, 255, 255, 250)),
             ("多模型 · 动态切换权重", 234, cn_font(10), (208, 213, 222, 235)),
             ("企业 / 教学 / 竞赛", 252, cn_font(10), (208, 213, 222, 235)))
    for text, y, fnt, color in lines:
        box = d.textbbox((0, 0), text, font=fnt)
        d.text(((w - (box[2] - box[0])) // 2, y), text, font=fnt, fill=color)
    d.line([(34, 274), (130, 274)], fill=(201, 152, 107, 190), width=2)
    tag = "本地部署 · GPU 加速"
    box = d.textbbox((0, 0), tag, font=cn_font(10))
    d.text(((w - (box[2] - box[0])) // 2, 286), tag, font=cn_font(10),
           fill=(180, 190, 205, 220))
    img.convert("RGB").save(path, "BMP")


def main():
    full = build_master(False)
    small = build_master(True)
    full.save(os.path.join(OUT, "brand.png"))
    make_ico(full, small, os.path.join(OUT, "YOLO.ico"))
    make_wizard(full, os.path.join(OUT, "wizard.bmp"))

    # 安装包 exe 专用图标：保留全部系统特征元素，只多一枚右下角安装角标
    setup_full = build_setup_master(False)
    setup_small = build_setup_master(True)
    make_ico(setup_full, setup_small, os.path.join(OUT, "setup.ico"))

    for n in ("YOLO.ico", "setup.ico", "wizard.bmp", "brand.png"):
        print("  %-14s %8d 字节" % (n, os.path.getsize(os.path.join(OUT, n))))
    print("品牌资源已生成：", OUT)


if __name__ == "__main__":
    main()
