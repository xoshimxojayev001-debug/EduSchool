#!/usr/bin/env python3
"""
"Zukko va Ali" seriyasi uchun Reels video generatori.

ovoz-matnlari.md va post-matnlari.md fayllarini o'qib, har bir qism uchun
1080x1920 (9:16), 30 fps MP4 video yasaydi:
  - Ali va Zukko personajlari (gapirganda og'zi qimirlaydi, ko'z qisadi)
  - so'zma-so'z chiqadigan subtitrli gap pufakchasi
  - har bir 🎬 sahnada fon almashadi
  - yakunda "Obuna bo'ling" kartasi
  - yengil fon musiqasi va effekt tovushlari
  - ovoz yozish uchun .srt subtitr fayli

Foydalanish:
  python3 render.py 1            # 1-qism
  python3 render.py 1 2 3        # bir nechta qism
  python3 render.py --all        # 50 qismning hammasi
  python3 render.py 1 --no-music # musiqasiz (o'z ovozingizni qo'shish uchun)
"""
import argparse
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FONT_DIR = os.path.join(HERE, "fonts")
EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"

W, H, FPS = 1080, 1920, 30
SR = 44100


# --------------------------------------------------------------------------- #
# Matnlarni o'qish
# --------------------------------------------------------------------------- #
def parse_scripts():
    text = open(os.path.join(ROOT, "ovoz-matnlari.md"), encoding="utf-8").read()
    episodes = {}
    for block in re.split(r"^### ", text, flags=re.M)[1:]:
        head, *rest = block.split("\n")
        m = re.match(r"(\d+)-qism\.\s*(.+)", head)
        if not m:
            continue
        num, title = int(m.group(1)), m.group(2).strip()
        title = re.sub(r"\s*\(.*?finali\)\s*$", "", title)
        scene = 0
        lines = []
        for ln in rest:
            ln = ln.strip()
            if ln.startswith("🎬"):
                scene += 1
                continue
            mm = re.match(r"\*\*(.+?):\*\*\s*(.+)", ln)
            if mm:
                lines.append({"speaker": mm.group(1).strip(), "text": mm.group(2).strip(), "scene": scene})
        episodes[num] = {"num": num, "title": title, "lines": lines}
    return episodes


def parse_emojis():
    path = os.path.join(ROOT, "post-matnlari.md")
    out = {}
    if not os.path.exists(path):
        return out
    text = open(path, encoding="utf-8").read()
    for m in re.finditer(r"^### (\d+)-qism\s*\n```text\n(.+)", text, flags=re.M):
        first = m.group(2).strip().split(" ")[0].replace("\ufe0f", "")
        out[int(m.group(1))] = first
    return out


# --------------------------------------------------------------------------- #
# Yordamchi funksiyalar
# --------------------------------------------------------------------------- #
def font(weight, size):
    return ImageFont.truetype(os.path.join(FONT_DIR, f"Nunito-{weight}.ttf"), size)


def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def ease_out_back(t):
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


def ease_in_out(t):
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, t)))


SEASONS = {
    1: {"name": "Buyuk ajdodlar", "accent": "#F2B53A",
        "bg": [("#0E3355", "#2A8AA8"), ("#3E2410", "#C27C2C"), ("#1C2F55", "#7A4FA0"), ("#0F4D4A", "#D9A441")]},
    2: {"name": "Koinot sirlari", "accent": "#7C8CFF",
        "bg": [("#050816", "#1B1F4B"), ("#0B0420", "#3A1460"), ("#02121F", "#0E4D6E"), ("#14051F", "#5E1A4A")]},
    3: {"name": "Inson tanasi", "accent": "#FF6B8B",
        "bg": [("#3B0A24", "#C2405F"), ("#2A0E3A", "#8E3B8A"), ("#3A1010", "#D06048"), ("#102A3A", "#3A8EB0")]},
    4: {"name": "Tabiat olami", "accent": "#6BD66B",
        "bg": [("#0B3B24", "#3FA34D"), ("#06324A", "#2A9DB5"), ("#3A2A0A", "#C9A13B"), ("#103A3A", "#58B08C")]},
    5: {"name": "Kelajak", "accent": "#4FE3FF",
        "bg": [("#0A0F2E", "#2B3FBF"), ("#120A2E", "#7A2BBF"), ("#02202A", "#0FA3A3"), ("#1A0A2A", "#D0407A")]},
}


def gradient(top, bottom):
    t = np.linspace(0, 1, H)[:, None]
    t = t ** 1.3
    a, b = np.array(hex2rgb(top), float), np.array(hex2rgb(bottom), float)
    col = a * (1 - t) + b * t
    # yengil vinyetka
    x = np.linspace(-1, 1, W)[None, :]
    y = np.linspace(-1, 1, H)[:, None]
    vig = 1 - 0.22 * (x ** 2 * 0.8 + y ** 2 * 0.4)
    img = (col[:, None, :] * np.ones((1, W, 1))) * vig[:, :, None]
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


# --------------------------------------------------------------------------- #
# Personajlar (2x o'lchamda chizilib, kichraytiriladi — silliq chiziqlar uchun)
# --------------------------------------------------------------------------- #
S = 2  # supersampling


def _r(box):
    return [v * S for v in box]


OUT = (34, 30, 48)


def draw_ali(mouth=0, blink=False):
    w, h = 420, 640
    im = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ow = 5 * S
    skin = (242, 196, 154)
    blazer = (47, 111, 214)
    pants = (43, 53, 80)
    # oyoqlar va poyabzal
    d.rounded_rectangle(_r((150, 470, 202, 600)), 20 * S, fill=pants, outline=OUT, width=ow)
    d.rounded_rectangle(_r((218, 470, 270, 600)), 20 * S, fill=pants, outline=OUT, width=ow)
    d.ellipse(_r((128, 584, 206, 628)), fill=(30, 30, 40), outline=OUT, width=ow)
    d.ellipse(_r((214, 584, 292, 628)), fill=(30, 30, 40), outline=OUT, width=ow)
    # qo'llar
    d.rounded_rectangle(_r((72, 312, 124, 470)), 24 * S, fill=blazer, outline=OUT, width=ow)
    d.rounded_rectangle(_r((296, 312, 348, 470)), 24 * S, fill=blazer, outline=OUT, width=ow)
    d.ellipse(_r((74, 452, 122, 500)), fill=skin, outline=OUT, width=ow)
    d.ellipse(_r((298, 452, 346, 500)), fill=skin, outline=OUT, width=ow)
    # bo'yin va gavda
    d.rectangle(_r((188, 262, 232, 312)), fill=skin, outline=OUT, width=ow)
    d.rounded_rectangle(_r((108, 296, 312, 492)), 54 * S, fill=blazer, outline=OUT, width=ow)
    # ko'ylak, galstuk, ryukzak tasmasi, nishon
    d.polygon(_r((172, 298, 248, 298, 210, 384)), fill=(255, 255, 255), outline=OUT)
    d.polygon(_r((202, 312, 218, 312, 222, 356, 210, 372, 198, 356)), fill=(20, 170, 170), outline=OUT)
    d.rounded_rectangle(_r((126, 302, 146, 440)), 8 * S, fill=(242, 169, 59), outline=OUT, width=3 * S)
    d.rounded_rectangle(_r((274, 302, 294, 440)), 8 * S, fill=(242, 169, 59), outline=OUT, width=3 * S)
    d.rounded_rectangle(_r((236, 400, 270, 428)), 6 * S, fill=(255, 255, 255), outline=OUT, width=3 * S)
    d.ellipse(_r((246, 406, 260, 420)), fill=(20, 170, 170))
    # quloqlar, soch, yuz
    d.ellipse(_r((88, 168, 126, 220)), fill=skin, outline=OUT, width=ow)
    d.ellipse(_r((294, 168, 332, 220)), fill=skin, outline=OUT, width=ow)
    d.ellipse(_r((98, 50, 322, 228)), fill=(28, 26, 31), outline=OUT, width=ow)
    d.ellipse(_r((110, 92, 310, 292)), fill=skin, outline=OUT, width=ow)
    d.polygon(_r((112, 150, 118, 100, 160, 74, 260, 74, 302, 100, 308, 150, 290, 122, 262, 146,
                  236, 118, 206, 148, 178, 116, 150, 146, 130, 122)), fill=(28, 26, 31))
    # qoshlar
    d.rounded_rectangle(_r((146, 160, 190, 170)), 5 * S, fill=(28, 26, 31))
    d.rounded_rectangle(_r((230, 160, 274, 170)), 5 * S, fill=(28, 26, 31))
    # ko'zlar
    if blink:
        d.arc(_r((148, 188, 192, 214)), 200, 340, fill=OUT, width=6 * S)
        d.arc(_r((228, 188, 272, 214)), 200, 340, fill=OUT, width=6 * S)
    else:
        for cx in (170, 250):
            d.ellipse(_r((cx - 22, 176, cx + 22, 222)), fill=(255, 255, 255), outline=OUT, width=4 * S)
            d.ellipse(_r((cx - 13, 186, cx + 13, 214)), fill=(70, 40, 22))
            d.ellipse(_r((cx - 7, 192, cx + 7, 208)), fill=(15, 10, 8))
            d.ellipse(_r((cx - 1, 189, cx + 7, 197)), fill=(255, 255, 255))
    # yonoqlar va burun
    cheeks = Image.new("RGBA", im.size, (0, 0, 0, 0))
    cd = ImageDraw.Draw(cheeks)
    cd.ellipse(_r((130, 226, 166, 248)), fill=(255, 120, 120, 90))
    cd.ellipse(_r((254, 226, 290, 248)), fill=(255, 120, 120, 90))
    im.alpha_composite(cheeks)
    d.arc(_r((200, 214, 220, 238)), 300, 80, fill=(200, 140, 105), width=4 * S)
    # og'iz
    if mouth == 0:
        d.arc(_r((180, 236, 240, 270)), 20, 160, fill=OUT, width=5 * S)
    else:
        hh = 18 if mouth == 1 else 30
        d.ellipse(_r((190, 248, 230, 248 + hh)), fill=(150, 40, 50), outline=OUT, width=4 * S)
        d.ellipse(_r((198, 248 + hh * 0.5, 222, 248 + hh - 2)), fill=(240, 110, 120))
    return im.resize((w, h), Image.LANCZOS)


def draw_zukko(mouth=0, blink=False, glow=1.0):
    w, h = 340, 420
    im = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ow = 5 * S
    teal = (22, 180, 175)
    gold = (255, 200, 61)
    # antenna
    d.line(_r((170, 78, 170, 34)), fill=OUT, width=7 * S)
    g = int(180 + 75 * glow)
    d.ellipse(_r((154, 10, 186, 42)), fill=(255, g, 61 + int(60 * glow)), outline=OUT, width=4 * S)
    # quloqchalar
    d.rounded_rectangle(_r((4, 180, 36, 262)), 14 * S, fill=teal, outline=OUT, width=ow)
    d.rounded_rectangle(_r((304, 180, 336, 262)), 14 * S, fill=teal, outline=OUT, width=ow)
    # tana
    body = (20, 70, 320, 370)
    d.ellipse(_r(body), fill=(246, 250, 252))
    d.chord(_r(body), 25, 155, fill=teal)
    # ikat naqshi
    for i, x in enumerate(range(92, 260, 28)):
        col = gold if i % 2 == 0 else (255, 255, 255)
        d.polygon(_r((x, 322, x + 12, 334, x, 346, x - 12, 334)), fill=col, outline=OUT)
    d.ellipse(_r(body), outline=OUT, width=ow)
    # yaltiroq
    hl = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(hl).ellipse(_r((60, 96, 150, 150)), fill=(255, 255, 255, 170))
    im.alpha_composite(hl.filter(ImageFilter.GaussianBlur(6 * S)))
    # ekran-yuz
    d.rounded_rectangle(_r((62, 122, 278, 276)), 52 * S, fill=(14, 30, 40), outline=OUT, width=ow)
    cyan = (79, 243, 255)
    if blink:
        d.rounded_rectangle(_r((104, 186, 148, 196)), 5 * S, fill=cyan)
        d.rounded_rectangle(_r((192, 186, 236, 196)), 5 * S, fill=cyan)
    else:
        d.rounded_rectangle(_r((106, 158, 146, 218)), 18 * S, fill=cyan)
        d.rounded_rectangle(_r((194, 158, 234, 218)), 18 * S, fill=cyan)
        d.ellipse(_r((114, 166, 128, 180)), fill=(255, 255, 255))
        d.ellipse(_r((202, 166, 216, 180)), fill=(255, 255, 255))
    if mouth == 0:
        d.arc(_r((140, 222, 200, 254)), 20, 160, fill=cyan, width=6 * S)
    else:
        hh = 12 if mouth == 1 else 22
        d.rounded_rectangle(_r((146, 230, 194, 230 + hh)), 8 * S, fill=cyan)
    # ekran ustidagi nur
    sc = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sc).ellipse(_r((84, 130, 170, 152)), fill=(255, 255, 255, 22))
    im.alpha_composite(sc)
    return im.resize((w, h), Image.LANCZOS)


def build_sprites():
    ali = {(m, b): draw_ali(m, b) for m in (0, 1, 2) for b in (False, True)}
    zuk = {(m, b): draw_zukko(m, b) for m in (0, 1, 2) for b in (False, True)}
    return ali, zuk


def soft_shadow(w, h, alpha=110):
    im = Image.new("RGBA", (w + 60, h + 60), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((30, 30, 30 + w, 30 + h), fill=(0, 0, 0, alpha))
    return im.filter(ImageFilter.GaussianBlur(12))


def render_emoji(ch, size):
    f = ImageFont.truetype(EMOJI_FONT, 109)
    im = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((90, 90), ch, font=f, embedded_color=True, anchor="mm")
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    r = size / max(im.size)
    return im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))), Image.LANCZOS)


# --------------------------------------------------------------------------- #
# Vaqt jadvali
# --------------------------------------------------------------------------- #
def split_chunks(text, max_words=20):
    sents = re.findall(r"[^.!?…]+[.!?…]*[\"»”)]?\s*", text)
    chunks, cur = [], ""
    for s in sents:
        s = s.strip()
        if not s:
            continue
        if cur and len((cur + " " + s).split()) > max_words:
            chunks.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        chunks.append(cur)
    # juda uzun bitta gapni vergul bo'yicha bo'lamiz
    out = []
    for c in chunks:
        words = c.split()
        while len(words) > max_words + 6:
            cut = max_words
            for i in range(max_words, 8, -1):
                if words[i - 1].endswith(","):
                    cut = i
                    break
            out.append(" ".join(words[:cut]))
            words = words[cut:]
        out.append(" ".join(words))
    return out


def build_timeline(ep):
    items, t = [], 0.35
    for li in ep["lines"]:
        for ch in split_chunks(li["text"]):
            n = len(ch.split())
            dur = max(2.3, 0.95 + n * 0.37)
            items.append({"speaker": li["speaker"], "text": ch, "scene": li["scene"], "start": t, "dur": dur})
            t += dur + 0.12
    cta = {"start": t, "dur": 3.6}
    return items, cta, t + cta["dur"]


# --------------------------------------------------------------------------- #
# Gap pufakchasi
# --------------------------------------------------------------------------- #
BUBBLE_X, BUBBLE_Y, BUBBLE_W, BUBBLE_MAXH = 70, 430, 940, 470
SPEAKER_STYLE = {
    "ALI": {"label": "ALI", "color": (47, 111, 214)},
    "ZUKKO": {"label": "ZUKKO", "color": (14, 160, 156)},
    "ZUKKO VA ALI": {"label": "ZUKKO VA ALI", "color": (220, 120, 30)},
}
ALI_HEAD = (300, 960)
ZUK_HEAD = (770, 960)


def layout_text(text, max_w, max_h):
    words = text.split()
    for size in range(62, 36, -2):
        f = font(800, size)
        lh = int(size * 1.28)
        lines, cur, cur_w = [], [], 0
        space = f.getlength(" ")
        for wd in words:
            ww = f.getlength(wd)
            if cur and cur_w + space + ww > max_w:
                lines.append(cur)
                cur, cur_w = [wd], ww
            else:
                cur_w = cur_w + (space if cur else 0) + ww
                cur.append(wd)
        if cur:
            lines.append(cur)
        if len(lines) * lh <= max_h:
            break
    pos = []
    for li, ln in enumerate(lines):
        x = 0
        for wd in ln:
            pos.append((wd, x, li * lh))
            x += f.getlength(wd) + space
    return f, lh, len(lines), pos


def build_bubble(item):
    style = SPEAKER_STYLE.get(item["speaker"], SPEAKER_STYLE["ZUKKO"])
    pad_x, pad_top, pad_bot = 48, 70, 46
    f, lh, nlines, pos = layout_text(item["text"], BUBBLE_W - 2 * pad_x, BUBBLE_MAXH - pad_top - pad_bot)
    bh = pad_top + nlines * lh + pad_bot - int(lh * 0.18)
    tail_h = 70
    im = Image.new("RGBA", (BUBBLE_W + 40, bh + tail_h + 40), (0, 0, 0, 0))
    # soya
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((20, 34, 20 + BUBBLE_W, 34 + bh), 46, fill=(0, 0, 0, 90))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(14)))
    d = ImageDraw.Draw(im)
    # dum — gapirayotgan tomonga
    sp = item["speaker"]
    if sp == "ALI":
        tx = ALI_HEAD[0] - BUBBLE_X + 20
    elif sp == "ZUKKO":
        tx = ZUK_HEAD[0] - BUBBLE_X + 20
    else:
        tx = None
    if tx is not None:
        d.polygon([(tx - 40, 20 + bh - 4), (tx + 40, 20 + bh - 4), (tx + (10 if sp == "ALI" else -10), 20 + bh + tail_h)],
                  fill=(255, 255, 255))
    d.rounded_rectangle((20, 20, 20 + BUBBLE_W, 20 + bh), 46, fill=(255, 255, 255))
    # ism yorlig'i
    lf = font(900, 34)
    lw = int(lf.getlength(style["label"])) + 48
    d.rounded_rectangle((52, 0, 52 + lw, 54), 27, fill=style["color"])
    d.text((52 + lw / 2, 27), style["label"], font=lf, fill=(255, 255, 255), anchor="mm")
    return {"img": im, "font": f, "pos": pos, "ox": 20 + pad_x, "oy": 20 + pad_top - 18, "h": bh}


# --------------------------------------------------------------------------- #
# Sarlavha qatlami
# --------------------------------------------------------------------------- #
def build_header(ep, season, emoji_img):
    im = Image.new("RGBA", (W, 420), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    acc = hex2rgb(SEASONS[season]["accent"])
    pf = font(900, 34)
    label = f"ZUKKO VA ALI  •  {ep['num']}-QISM"
    lw = int(pf.getlength(label)) + 56
    d.rounded_rectangle((70, 150, 70 + lw, 206), 28, fill=acc)
    d.text((70 + lw / 2, 178), label, font=pf, fill=(20, 20, 30), anchor="mm")
    # sarlavha (2 qatorgacha)
    tf = font(900, 62)
    words, lines, cur = ep["title"].split(), [], ""
    for wd in words:
        test = (cur + " " + wd).strip()
        if tf.getlength(test) > 760 and cur:
            lines.append(cur)
            cur = wd
        else:
            cur = test
    lines.append(cur)
    if len(lines) > 2:
        tf = font(900, 50)
        lines = [" ".join(words[: len(words) // 2]), " ".join(words[len(words) // 2:])]
    y = 226
    for ln in lines[:2]:
        d.text((73, y + 4), ln, font=tf, fill=(0, 0, 0, 120))
        d.text((70, y), ln, font=tf, fill=(255, 255, 255))
        y += int(tf.size * 1.12)
    return im


# --------------------------------------------------------------------------- #
# Fon zarrachalari
# --------------------------------------------------------------------------- #
def make_particles(season, seed):
    rnd = random.Random(seed)
    n = 110 if season == 2 else 26
    ps = []
    for _ in range(n):
        if season == 2:
            ps.append({"x": rnd.uniform(0, W), "y": rnd.uniform(0, H), "r": rnd.uniform(1.2, 3.6),
                       "sp": rnd.uniform(4, 14), "ph": rnd.uniform(0, 6.28), "tw": rnd.uniform(1, 3)})
        else:
            ps.append({"x": rnd.uniform(0, W), "y": rnd.uniform(0, H), "r": rnd.uniform(14, 60),
                       "sp": rnd.uniform(10, 30), "ph": rnd.uniform(0, 6.28), "tw": rnd.uniform(0.3, 0.8)})
    return ps


def draw_particles(frame, ps, season, t):
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for p in ps:
        y = (p["y"] - p["sp"] * t) % (H + 120) - 60
        x = p["x"] + math.sin(t * 0.5 + p["ph"]) * (6 if season == 2 else 24)
        if season == 2:
            a = int(140 + 115 * math.sin(t * p["tw"] + p["ph"]))
            r = p["r"]
            d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, max(40, a)))
        else:
            a = int(22 + 14 * math.sin(t * p["tw"] + p["ph"]))
            r = p["r"]
            d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, a))
    frame.alpha_composite(layer)


# --------------------------------------------------------------------------- #
# Tovush
# --------------------------------------------------------------------------- #
def synth_audio(total, items, cta, path, music=True):
    n = int(total * SR) + SR
    t = np.arange(n) / SR
    out = np.zeros(n)
    if music:
        # yumshoq akkordlar: C - Am - F - G (major7)
        chords = [[261.63, 329.63, 392.0, 493.88], [220.0, 261.63, 329.63, 392.0],
                  [174.61, 220.0, 261.63, 329.63], [196.0, 246.94, 293.66, 392.0]]
        bass = [65.41, 55.0, 87.31, 98.0]
        seg = 4.0
        for k in range(int(total / seg) + 2):
            s0 = int(k * seg * SR)
            s1 = min(n, int((k + 1) * seg * SR + 0.6 * SR))
            if s0 >= n:
                break
            tt = np.arange(s1 - s0) / SR
            env = np.minimum(1, tt / 0.8) * np.minimum(1, np.maximum(0, (seg + 0.6 - tt) / 0.9))
            c = chords[k % 4]
            sig = np.zeros_like(tt)
            for f0 in c:
                for det in (-0.6, 0.6):
                    f = f0 + det
                    sig += np.sin(2 * np.pi * f * tt) + 0.25 * np.sin(4 * np.pi * f * tt)
            sig = sig / 14.0
            sig += 0.5 * np.sin(2 * np.pi * bass[k % 4] * tt) * np.exp(-tt * 0.6)
            # arpedjio "pip"lari
            for j in range(8):
                st = j * 0.5
                f = c[(j * 3) % 4] * 2
                idx = (tt >= st)
                tj = tt[idx] - st
                sig[idx] += 0.18 * np.sin(2 * np.pi * f * tj) * np.exp(-tj * 7)
            out[s0:s1] += 0.07 * sig * env
        # fade in/out
        out *= np.minimum(1, t / 1.0) * np.clip((total - t) / 1.5, 0, 1)
    # gap pufakchasi chiqqanda "pop"
    for it in items:
        s0 = int(it["start"] * SR)
        tt = np.arange(int(0.09 * SR)) / SR
        f = 520 + 2600 * tt
        pop = 0.16 * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 45)
        out[s0:s0 + len(pop)] += pop[: n - s0]
    # sahna almashganda "vush"
    rng = np.random.default_rng(1)
    last = 0
    for it in items:
        if it["scene"] != last:
            last = it["scene"]
            s0 = max(0, int((it["start"] - 0.25) * SR))
            L = int(0.55 * SR)
            noise = rng.standard_normal(L)
            noise = np.convolve(noise, np.ones(30) / 30, mode="same")
            env = np.sin(np.linspace(0, np.pi, L)) ** 2
            out[s0:s0 + L] += (0.55 * noise * env)[: n - s0]
    # CTA "ding"
    s0 = int(cta["start"] * SR)
    tt = np.arange(int(1.2 * SR)) / SR
    ding = sum(np.sin(2 * np.pi * f * tt) for f in (1046.5, 1318.5, 1568.0)) / 3
    out[s0:s0 + len(tt)] += (0.22 * ding * np.exp(-tt * 3.5))[: n - s0]
    out = out[: int(total * SR)]
    peak = np.max(np.abs(out)) or 1
    out = out / peak * 0.7
    stereo = np.stack([out, out], axis=1)
    data = (stereo * 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(data.tobytes())


def write_srt(items, path):
    def ts(x):
        ms = int(round(x * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    with open(path, "w", encoding="utf-8") as f:
        for i, it in enumerate(items, 1):
            f.write(f"{i}\n{ts(it['start'])} --> {ts(it['start'] + it['dur'])}\n{it['speaker']}: {it['text']}\n\n")


# --------------------------------------------------------------------------- #
# Asosiy render
# --------------------------------------------------------------------------- #
def render_episode(num, out_dir, music=True):
    episodes = parse_scripts()
    emojis = parse_emojis()
    ep = episodes[num]
    nxt = episodes.get(num + 1)
    season = (num - 1) // 10 + 1
    pal = SEASONS[season]
    items, cta, total = build_timeline(ep)

    bgs = [gradient(a, b).convert("RGBA") for a, b in pal["bg"]]
    ali, zuk = build_sprites()
    ps = make_particles(season, num)
    emoji_img = render_emoji(emojis.get(num, "✨"), 150)
    header = build_header(ep, season, emoji_img)
    shadow_ali = soft_shadow(300, 60)
    shadow_zuk = soft_shadow(220, 46, 90)
    bubbles = [build_bubble(it) for it in items]
    ground = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(ground).ellipse((-200, 1430, W + 200, 1900), fill=(0, 0, 0, 70))
    ground = ground.filter(ImageFilter.GaussianBlur(30))

    # CTA kartasi
    cta_img = Image.new("RGBA", (W - 140, 470), (0, 0, 0, 0))
    cd = ImageDraw.Draw(cta_img)
    cd.rounded_rectangle((0, 0, W - 140, 470), 50, fill=(255, 255, 255))
    cd.text(((W - 140) / 2, 110), "Obuna bo'ling!", font=font(900, 82), fill=(20, 20, 35), anchor="mm")
    bell = render_emoji("🔔", 90)
    cta_img.alpha_composite(bell, ((W - 140) // 2 - bell.width // 2, 175))
    if nxt:
        cd.text(((W - 140) / 2, 320), "Keyingi qismda:", font=font(800, 40), fill=(110, 110, 130), anchor="mm")
        nt = nxt["title"]
        nf = font(900, 46)
        while nf.getlength(nt) > W - 220 and nf.size > 30:
            nf = font(900, nf.size - 2)
        cd.text(((W - 140) / 2, 385), nt, font=nf, fill=hex2rgb(pal["bg"][0][1]), anchor="mm")
    else:
        cd.text(((W - 140) / 2, 340), "Davomi bor...", font=font(900, 54), fill=(110, 110, 130), anchor="mm")

    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, f"qism-{num:02d}")
    wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    synth_audio(total, items, cta, wav, music)
    write_srt(items, base + ".srt")

    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-i", wav, "-c:v", "libx264", "-preset", "medium", "-crf", "22",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
           base + ".mp4"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    rnd = random.Random(num)
    blinks_a = [rnd.uniform(0, total) for _ in range(int(total / 3))]
    blinks_z = [rnd.uniform(0, total) for _ in range(int(total / 3.5))]
    white = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    nframes = int(total * FPS)
    scene_changes = [(it["start"], it["scene"]) for i, it in enumerate(items)
                     if i == 0 or it["scene"] != items[i - 1]["scene"]]

    for fi in range(nframes):
        t = fi / FPS
        # joriy gap
        cur = None
        for i, it in enumerate(items):
            if it["start"] <= t < it["start"] + it["dur"] + 0.12:
                cur = i
        # fon (sahna bo'yicha) va o'tish
        sc, sc_start = 0, 0.0
        prev_sc = 0
        for st, s in scene_changes:
            if t >= st - 0.3:
                prev_sc, sc, sc_start = sc, s, st - 0.3
        bg = bgs[sc % len(bgs)]
        tr = (t - sc_start) / 0.6
        if sc != prev_sc and 0 <= tr < 1:
            frame = Image.blend(bgs[prev_sc % len(bgs)], bg, ease_in_out(tr))
        else:
            frame = bg.copy()
        draw_particles(frame, ps, season, t)
        frame.alpha_composite(ground)

        # sarlavha va emoji
        frame.alpha_composite(header, (0, 0))
        ey = int(150 + 10 * math.sin(t * 2.2))
        em = emoji_img.rotate(6 * math.sin(t * 1.6), resample=Image.BICUBIC, expand=True)
        frame.alpha_composite(em, (W - 70 - em.width, ey))

        speaker = items[cur]["speaker"] if cur is not None and t < cta["start"] else None
        talk_phase = int(t * 9)
        mouth_states = [1, 2, 1, 0, 2, 1, 2, 0]

        def mouth_for(who):
            if speaker is None or who not in speaker:
                return 0
            it = items[cur]
            if t > it["start"] + it["dur"] - 0.35:
                return 0
            return mouth_states[(talk_phase + (3 if who == "ZUKKO" else 0)) % len(mouth_states)]

        # Ali
        a_blink = any(0 <= t - b < 0.13 for b in blinks_a)
        a_talk = speaker is not None and "ALI" in speaker
        a_bob = math.sin(t * (7 if a_talk else 2)) * (7 if a_talk else 3)
        a_spr = ali[(mouth_for("ALI"), a_blink)]
        ax, ay = 300 - a_spr.width // 2, int(1520 - a_spr.height + a_bob)
        frame.alpha_composite(shadow_ali, (300 - shadow_ali.width // 2, 1490))
        frame.alpha_composite(a_spr, (ax, ay))

        # Zukko
        z_blink = any(0 <= t - b < 0.13 for b in blinks_z)
        z_talk = speaker is not None and "ZUKKO" in speaker
        z_float = math.sin(t * 2.0) * 22 + (math.sin(t * 9) * 5 if z_talk else 0)
        z_spr = zuk[(mouth_for("ZUKKO"), z_blink)]
        sc_k = 1.04 if z_talk else 1.0
        if sc_k != 1.0:
            z_spr = z_spr.resize((int(z_spr.width * sc_k), int(z_spr.height * sc_k)), Image.BILINEAR)
        zx, zy = 770 - z_spr.width // 2, int(1185 - z_spr.height / 2 + z_float)
        sw = 1 - (z_float + 22) / 120
        zs = shadow_zuk.resize((max(10, int(shadow_zuk.width * sw)), shadow_zuk.height))
        frame.alpha_composite(zs, (770 - zs.width // 2, 1478))
        # antenna nuri
        glow_a = int(60 + 50 * math.sin(t * 4))
        gl = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        ImageDraw.Draw(gl).ellipse((20, 20, 100, 100), fill=(255, 220, 90, glow_a))
        gl = gl.filter(ImageFilter.GaussianBlur(12))
        frame.alpha_composite(gl, (770 - 60, int(zy + 26 * sc_k - 60 + 0)))
        frame.alpha_composite(z_spr, (zx, zy))

        # gap pufakchasi
        if cur is not None and t < cta["start"]:
            it, b = items[cur], bubbles[cur]
            el = t - it["start"]
            img = b["img"].copy()
            d = ImageDraw.Draw(img)
            nw = len(b["pos"])
            reveal = min(nw, int(nw * min(1.0, el / max(0.6, it["dur"] * 0.78))) + 1)
            for k, (wd, x, y) in enumerate(b["pos"]):
                col = (25, 25, 40) if k < reveal else (200, 203, 214)
                d.text((b["ox"] + x, b["oy"] + y), wd, font=b["font"], fill=col)
            pop = min(1.0, el / 0.25)
            out_t = (it["start"] + it["dur"] + 0.12) - t
            s = 0.55 + 0.45 * ease_out_back(pop) if pop < 1 else 1.0
            if out_t < 0.12:
                s *= max(0.6, out_t / 0.12)
            if s != 1.0:
                img = img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.BILINEAR)
            bx = BUBBLE_X - 20 + int((b["img"].width - img.width) / 2)
            by = BUBBLE_Y - 20 + int((b["img"].height - img.height) * 0.8)
            frame.alpha_composite(img, (bx, by))

        # CTA
        if t >= cta["start"]:
            k = min(1.0, (t - cta["start"]) / 0.35)
            s = ease_out_back(k)
            ci = cta_img.resize((max(1, int(cta_img.width * s)), max(1, int(cta_img.height * s))), Image.BILINEAR)
            frame.alpha_composite(ci, ((W - ci.width) // 2, 470 + (cta_img.height - ci.height) // 2))

        # sahna o'tish chaqnashi
        for st, s_ in scene_changes[1:]:
            dt = t - (st - 0.3)
            if 0 <= dt < 0.35:
                frame = Image.blend(frame, white, 0.32 * (1 - dt / 0.35))

        # progress chizig'i
        d = ImageDraw.Draw(frame)
        d.rounded_rectangle((70, 96, W - 70, 106), 5, fill=(255, 255, 255, 70))
        d.rounded_rectangle((70, 96, 70 + int((W - 140) * t / total), 106), 5, fill=hex2rgb(pal["accent"]))

        proc.stdin.write(frame.convert("RGB").tobytes())

    proc.stdin.close()
    proc.wait()
    os.unlink(wav)
    return base + ".mp4", total


def main():
    ap = argparse.ArgumentParser(description="Zukko va Ali video generatori")
    ap.add_argument("episodes", nargs="*", type=int)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--no-music", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "videolar"))
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = ap.parse_args()
    eps = list(range(1, 51)) if args.all else args.episodes
    if not eps:
        ap.error("qism raqamini yoki --all ni kiriting")
    with ProcessPoolExecutor(max_workers=min(args.jobs, len(eps))) as ex:
        futs = {n: ex.submit(render_episode, n, args.out, not args.no_music) for n in eps}
        for n, f in futs.items():
            path, total = f.result()
            print(f"✅ {n}-qism: {path} ({total:.1f} s)", flush=True)


if __name__ == "__main__":
    sys.exit(main())
