"""生成「手柄当键鼠」的程序图标（icon.ico，多尺寸）+ 一张大图预览。

设计思路：深色圆角底 + 霓虹青光环 + 环内白色手柄剪影。
- 光环呼应直播用的光标特效（同一套 neon 主题），用户一眼能认出来是"那个发光光标"的程序；
- 手柄剪影说明输入设备是手柄，不是鼠标；
- 深色底是为了在浅色桌面壁纸和深色壁纸下都立得住，白色/青色在两边上都有对比。
"""
import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.dirname(HERE)

CYAN = (34, 211, 238)
CYAN_DIM = (34, 211, 238, 130)
WHITE = (245, 250, 252)


def _rounded_gradient(px, radius_ratio=0.225, inset=0.028):
    """深蓝黑渐变 + 圆角遮罩，返回 RGBA 底图。"""
    grad = Image.new("RGBA", (px, px))
    d = ImageDraw.Draw(grad)
    for y in range(px):
        t = y / max(1, px - 1)
        # 上 #14212f 下 #070b11，稍微带一点蓝，配青色
        c = (int(20 - 13 * t), int(33 - 22 * t), int(47 - 30 * t), 255)
        d.line([(0, y), (px, y)], fill=c)

    mask = Image.new("L", (px, px), 0)
    i = int(px * inset)
    ImageDraw.Draw(mask).rounded_rectangle(
        [i, i, px - i - 1, px - i - 1], radius=int(px * radius_ratio), fill=255)
    base = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    base.paste(grad, (0, 0), mask)
    return base, mask


def _pad_mask(px, w_ratio=0.34):
    """手柄剪影的 mask。按 bbox 居中 —— 手柄天然重心偏下，
    直接按几何中心画会看起来"沉"，必须按实际外框对齐。

    横条下沿要压过握把顶端（这里是 +0.22 对 -0.06），重叠够了轮廓才连成一体；
    早先两段离得太开，中间会凹成一个"心形"缺口，看着不像手柄。
    """
    w = px * w_ratio
    cx = cy = px / 2
    tmp = Image.new("L", (px * 2, px * 2), 0)
    d = ImageDraw.Draw(tmp)
    tx, ty = px, px            # 先在 2 倍画布中间画，再按 bbox 挪
    # 中间横条
    d.rounded_rectangle(
        [tx - w * 0.50, ty - w * 0.30, tx + w * 0.50, ty + w * 0.26],
        radius=int(w * 0.24), fill=255)
    # 左右握把（向内侧多压一点，中间的凹口才不会凹成一个尖 V）
    d.ellipse([tx - w * 0.54, ty - w * 0.04, tx + w * 0.04, ty + w * 0.50], fill=255)
    d.ellipse([tx - w * 0.04, ty - w * 0.04, tx + w * 0.54, ty + w * 0.50], fill=255)

    bb = tmp.getbbox()
    m = Image.new("L", (px, px), 0)
    if bb:
        cut = tmp.crop(bb)
        m.paste(cut, (int(cx - cut.width / 2), int(cy - cut.height / 2)))
    return m


def render(px):
    img, base_mask = _rounded_gradient(px)
    cx = cy = px / 2
    R = px * 0.335                      # 光环半径
    ring = px * 0.026                   # 环线宽

    # ---- 光环外发光 ----
    glow = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([cx - R, cy - R, cx + R, cy + R],
               outline=CYAN + (150,), width=max(1, int(ring * 3.2)))
    glow = glow.filter(ImageFilter.GaussianBlur(px * 0.022))
    img.alpha_composite(glow)

    # ---- 环上两段亮弧（呼应特效里那个对向转的弧）----
    arc = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    ad = ImageDraw.Draw(arc)
    box = [cx - R, cy - R, cx + R, cy + R]
    ad.arc(box, 200, 275, fill=CYAN + (255,), width=max(1, int(ring * 1.25)))
    ad.arc(box, 20, 95, fill=CYAN + (255,), width=max(1, int(ring * 1.25)))
    img.alpha_composite(arc)

    # ---- 主环（暗底细线，保证在浅色背景上也有型）----
    d = ImageDraw.Draw(img)
    d.ellipse(box, outline=(8, 18, 26, 210), width=max(1, int(ring * 1.9)))
    d.ellipse(box, outline=CYAN + (235,), width=max(1, int(ring)))

    # ---- 环内手柄剪影 ----
    pad = _pad_mask(px)
    # 剪影下面垫一层淡淡的青色投影，让白色手柄从深底上"浮"起来
    soft = pad.filter(ImageFilter.GaussianBlur(px * 0.022))
    sh = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", (px, px), CYAN + (120,)), (0, 0), soft)
    img.alpha_composite(sh)

    pad_layer = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    pad_layer.paste(Image.new("RGBA", (px, px), WHITE + (255,)), (0, 0), pad)
    img.alpha_composite(pad_layer)

    # ---- 手柄上的按键细节（用底色抠出来，小尺寸下会糊掉但也无妨）----
    det = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    dd = ImageDraw.Draw(det)
    dw = px * 0.34
    # 左十字
    kx, ky = cx - dw * 0.26, cy + dw * 0.01
    arm = dw * 0.050
    dd.rounded_rectangle([kx - arm, ky - arm * 2.2, kx + arm, ky + arm * 2.2],
                         radius=int(arm * 0.5), fill=(10, 20, 30, 240))
    dd.rounded_rectangle([kx - arm * 2.2, ky - arm, kx + arm * 2.2, ky + arm],
                         radius=int(arm * 0.5), fill=(10, 20, 30, 240))
    # 右侧 AB
    ax, ay = cx + dw * 0.26, cy + dw * 0.01
    rr = dw * 0.058
    dd.ellipse([ax - rr, ay - rr * 2.4, ax + rr, ay - rr * 0.4], fill=(10, 20, 30, 240))
    dd.ellipse([ax - rr, ay + rr * 0.4, ax + rr, ay + rr * 2.4], fill=(10, 20, 30, 240))
    img.alpha_composite(det)

    # ---- 圆角外描边 ----
    edge = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    ed = ImageDraw.Draw(edge)
    i = int(px * 0.028)
    ed.rounded_rectangle([i, i, px - i - 1, px - i - 1],
                         radius=int(px * 0.225), outline=CYAN + (95,),
                         width=max(1, int(px * 0.008)))
    img.alpha_composite(edge)

    # 圆角外一律透明
    out = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    out.paste(img, (0, 0), base_mask)
    return out


def main():
    big = render(1024)
    big.save(os.path.join(OUT_DIR, "icon_preview.png"))

    sizes = [256, 128, 96, 64, 48, 32, 16]
    frames = [render(256).resize((s, s), Image.LANCZOS) for s in sizes]
    ico = os.path.join(OUT_DIR, "icon.ico")
    frames[0].save(ico, format="ICO", sizes=[(s, s) for s in sizes],
                   append_images=frames[1:])
    print("已生成 %s（%d 字节）" % (ico, os.path.getsize(ico)))
    print("预览 %s" % os.path.join(OUT_DIR, "icon_preview.png"))


if __name__ == "__main__":
    main()
