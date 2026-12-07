# SPDX-License-Identifier: GPL-3.0-or-later
# XM_Pixel — Copyright (C) 2026 XM
# 免费插件。官方下载：https://caoluofei.github.io/xm-tools/
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 3 of the License, or (at your option)
# any later version. This program is distributed in the hope that it will be
# useful, but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General
# Public License for more details: <https://www.gnu.org/licenses/>.

bl_info = {
    "name": "XM_Pixel",
    "author": "XM",
    "version": (0, 6, 1),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 (N) > XM_Pixel",
    "description": "把模型渲染成像素画：小分辨率、限定调色板、抖动、描边，可以一次出 4 / 8 个方向的精灵表，也能出定格动画 GIF",
    "category": "Render",
    "doc_url": "https://caoluofei.github.io/xm-tools/",
}

import bpy
import math
import os
import tempfile
from mathutils import Vector, Matrix
from bpy.props import (IntProperty, FloatProperty, BoolProperty, EnumProperty,
                       StringProperty, FloatVectorProperty, PointerProperty, CollectionProperty)

CAM_NAME = "XM_PixelCam"
IMG_NAME = "XM_Pixel"

# ---------------------------------------------------------------- 调色板

PALETTES = {
    'CLAY': ("黏土灰", ["#16131c", "#3b3548", "#6b6478", "#9d97a6", "#cbc6cf", "#f4efe4"]),
    'GBSOFT': ("Game Boy 灰绿", ["#1f2a1f", "#4b5e45", "#8fa36f", "#c4d0a2"]),
    'GB': ("Game Boy", ["#0f380f", "#306230", "#8bac0f", "#9bbc0f"]),
    'PICO8': ("PICO-8", ["#000000", "#1d2b53", "#7e2553", "#008751", "#ab5236", "#5f574f", "#c2c3c7", "#fff1e8",
                         "#ff004d", "#ffa300", "#ffec27", "#00e436", "#29adff", "#83769c", "#ff77a8", "#ffccaa"]),
    'EVA': ("EVA 警告", ["#0c0c0c", "#2c2219", "#5a1e00", "#a33d00", "#ff6a00", "#ffa04d", "#e6e2dc", "#39ff14"]),
    'GUMMY': ("软糖", ["#2a1f33", "#5a4a73", "#b9acd6", "#ff5fa2", "#ff8fc0", "#ffd6ea", "#8ff0d0", "#fff8fb"]),
    'MONO': ("黑白 1bit", ["#000000", "#ffffff"]),
}
# 黏土底色时用的明暗阶梯（暗 → 亮）。没写的就把整个调色板按亮度排
RAMPS = {
    'PICO8': ["#000000", "#1d2b53", "#5f574f", "#83769c", "#c2c3c7", "#fff1e8"],
    'EVA': ["#0c0c0c", "#5a1e00", "#a33d00", "#ff6a00", "#ffa04d", "#e6e2dc"],
    'GUMMY': ["#2a1f33", "#5a4a73", "#b9acd6", "#ff8fc0", "#ffd6ea", "#fff8fb"],
}
PAL_DESC = {'CLAY': "6 级灰紫，最接近雕刻黏土的感觉", 'GBSOFT': "4 色低饱和灰绿", 'GB': "4 色，经典 Game Boy 绿",
            'PICO8': "16 色，PICO-8 幻想主机", 'EVA': "8 色，黑橙配荧光绿", 'GUMMY': "8 色，粉紫薄荷",
            'MONO': "只有黑和白", 'AUTO': "从模型自己的颜色里挑（顶点色 / 材质时最好用）",
            'CUSTOM': "自己挑颜色，2～16 个"}

# ---------------------------------------------------------------- 调色板预览图（猴头）
# 32×32 的猴头亮度图（255 = 透明），打包在插件里，按每个调色板实时上色成预览图
THUMB_N = 32
THUMB_B64 = "/////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////0xPRj80/////////////////////////////////3emuby4r6CHXzX///////////////////////////98yubx9/n28ObPqmge/////////////////////3ZWVbXi9v7+/v7+/vXYrnAU//////////////////93C02Cw+b3/v7+/v7++OHJoVYA/////////////////26Z/oi93uno5/7+/v7w4t7CbQr///////////////94blHexXzO5/7+uODy7eHl7MBXAf//////////////JisuUTz+R5m4mf7+oHSqwt3ZmDkAAP/+4/7+////////Miipe4jviWplWKb+12FnoJRgGwB0cAoZMej///////8eZfnKVIh0fo7Pk1zM/nUVOycAAAkFiuTYrm7///////8zonRpSWJi7f6/bG10XQAAAAAAAHavjX62If///////wAALoFlXVe33X57kWAiAAAAAA+UzsqtxF7//////////wBAr6SMfSkYP3BoNAAAAAAAzsz+/rxX/////////////wB/tJu9hkArLQwAAAAA//+slv///////////////////1mxi3QNAAAAAAAA//////////////////////////////XPYAAAAAAA////////////////////////////////HxGQgzcA/////////////////////////////////0WIotXCYf//////////////////////////////////SZSz2tB3//////////////////////////////////9Ij6nOz4YA/////////////////////////////////0eRp8XLlAD/////////////////////////////////KTlJs72cAP////////////////////////////////8ASH5ogYQE////////////////////////////////////AAAAAP///////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////w=="
_PREVIEWS = {"coll": None, "items": [], "last": []}


def custom_rgb(sc=None):
    """自定义调色板的颜色（sRGB 0..1）。不到 2 个颜色时先用黏土灰顶着"""
    sc = sc or bpy.context.scene
    cols = [tuple(c.color) for c in sc.xm_pixel.custom_colors] if sc and hasattr(sc, "xm_pixel") else []
    return cols if len(cols) >= 2 else [hex_rgb(h) for h in PALETTES['CLAY'][1]]


def ramp_for(key, n_auto=8):
    import numpy as np
    if key == 'CUSTOM':
        return np.array(sorted(custom_rgb(), key=lambda c: sum(a * w for a, w in zip(c, LUM))))
    if key == 'AUTO':
        a, b = np.array(hex_rgb("#16131c")), np.array(hex_rgb("#f4efe4"))
        return np.array([a + (b - a) * i / (n_auto - 1) for i in range(n_auto)])
    cols = RAMPS.get(key) or sorted(PALETTES[key][1], key=lambda h: sum(c * w for c, w in zip(hex_rgb(h), LUM)))
    return np.array([hex_rgb(c) for c in cols])


def thumb_pixels(key, up=3):
    """猴头按这个调色板上色，加描边，放大 up 倍（保持像素方块），返回 Blender 预览用的扁平 RGBA"""
    import base64
    import numpy as np
    L = np.frombuffer(base64.b64decode(THUMB_B64), dtype=np.uint8).reshape(THUMB_N, THUMB_N)
    mask = L < 255
    ramp = ramp_for(key)
    if key == 'AUTO':        # 自动：示意成彩色，用几种不同色相
        ramp = np.array([hex_rgb(c) for c in ["#1d2b53", "#7e2553", "#ab5236", "#ffa300", "#ffec27", "#fff1e8"]])
    n = len(ramp)
    b = (np.array(BAYER4) + 0.5) / 16.0
    tile = np.tile(b, (THUMB_N // 4 + 1, THUMB_N // 4 + 1))[:THUMB_N, :THUMB_N]
    idx = np.clip(np.floor(L / 254.0 * (n - 1) + 0.5 + (tile - 0.5) * 0.5).astype(int), 0, n - 1)
    rgb = ramp[idx]
    rgb, mask2 = outline(rgb, mask, ramp[0])
    img = np.zeros((THUMB_N, THUMB_N, 4))
    img[..., :3] = rgb
    img[..., 3] = mask2
    bg = np.array(hex_rgb("#2b2b30"))           # 预览图底色：深灰，浅色调色板也看得清
    img[~mask2, :3] = bg
    img[~mask2, 3] = 1.0
    img = np.repeat(np.repeat(img, up, 0), up, 1)[::-1]   # Blender 的像素从下往上
    return img.ravel().tolist(), img.shape[1]


def refresh_custom_preview(self=None, context=None):
    coll = _PREVIEWS["coll"]
    pv = coll.get('CUSTOM') if coll is not None else None
    if pv is None:
        return
    try:
        pix, size = thumb_pixels('CUSTOM')
        pv.image_pixels_float = pix
        pv.icon_pixels_float = pix
    except Exception:
        pass
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def palette_items(self, context):
    """调色板下拉：每一项带一张猴头预览图"""
    coll = _PREVIEWS["coll"]
    if not _PREVIEWS["items"]:
        keys = list(PALETTES) + ['AUTO', 'CUSTOM']
        items = []
        for i, k in enumerate(keys):
            icon = 0
            if coll is not None:
                pv = coll.get(k)
                if pv is None:
                    try:
                        pix, size = thumb_pixels(k)
                        pv = coll.new(k)
                        pv.image_size = (size, size)
                        pv.image_pixels_float = pix
                        pv.icon_size = (size, size)
                        pv.icon_pixels_float = pix
                    except Exception:
                        pv = None
                icon = pv.icon_id if pv else 0
            name = PALETTES[k][0] if k in PALETTES else {"AUTO": "自动", "CUSTOM": "自定义"}[k]
            items.append((k, name, PAL_DESC.get(k, ""), icon, i))
        if all(it[3] for it in items):        # 图标都准备好了才缓存；界面还没起来时下次再试
            _PREVIEWS["items"] = items
        _PREVIEWS["last"] = items             # Blender 要求返回的列表一直有人引用着
        return items
    return _PREVIEWS["items"]


def hex_rgb(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]


# ---------------------------------------------------------------- 图像处理（numpy）

BAYER4 = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]


def downsample(a, s):
    """s×s 个像素平均成 1 个；颜色按透明度加权，边缘不会发黑"""
    import numpy as np
    h, w = a.shape[0] // s, a.shape[1] // s
    a = a[:h * s, :w * s].reshape(h, s, w, s, 4)
    al = a[..., 3:4]
    wsum = al.sum(axis=(1, 3))
    rgb = (a[..., :3] * al).sum(axis=(1, 3)) / np.maximum(wsum, 1e-6)
    return np.concatenate([rgb, wsum / (s * s)], axis=-1)


def kmeans(rgb, n, iters=12):
    """从不透明的像素里挑 n 个代表色（按亮度均匀取初值，再迭代）"""
    import numpy as np
    if len(rgb) == 0:
        return np.zeros((n, 3))
    lum = rgb @ np.array([0.3, 0.59, 0.11])
    order = np.argsort(lum)
    cent = rgb[order[np.linspace(0, len(rgb) - 1, n).astype(int)]].copy()
    for _ in range(iters):
        d = ((rgb[:, None, :] - cent[None, :, :]) ** 2).sum(-1)
        lab = d.argmin(1)
        for k in range(n):
            m = lab == k
            if m.any():
                cent[k] = rgb[m].mean(0)
    return cent[np.argsort(cent @ np.array([0.3, 0.59, 0.11]))]


def quantize(img, pal, dither):
    """每个像素换成调色板里最近的颜色；dither>0 时先按 4×4 拜耳矩阵加一点偏移，交界处变成棋盘格"""
    import numpy as np
    h, w = img.shape[:2]
    rgb = img[..., :3].copy()
    if dither > 0:
        b = (np.array(BAYER4) + 0.5) / 16.0 - 0.5
        tile = np.tile(b, (h // 4 + 1, w // 4 + 1))[:h, :w]
        rgb = rgb + tile[..., None] * dither * 0.3
    wts = np.array([2.0, 4.0, 3.0])          # 人眼对绿最敏感
    d = (((rgb[:, :, None, :] - pal[None, None, :, :]) ** 2) * wts).sum(-1)
    return pal[d.argmin(-1)]


def outline(rgb, mask, col):
    """透明像素里，紧挨着模型的那一圈涂成描边色"""
    import numpy as np
    m = mask
    grow = np.zeros_like(m)
    grow[1:, :] |= m[:-1, :]
    grow[:-1, :] |= m[1:, :]
    grow[:, 1:] |= m[:, :-1]
    grow[:, :-1] |= m[:, 1:]
    ring = grow & ~m
    rgb = rgb.copy()
    rgb[ring] = col
    return rgb, m | ring


LUM = (0.3, 0.59, 0.11)


def ramp_of(p):
    return ramp_for(p.palette, max(2, p.auto_colors))


def levels(l, mask, contrast, lock=None):
    """自动色阶：模型的亮度拉满 0..1，中间调放到一半，再按对比度拉开。
    lock 是个字典：第一帧算出来的色阶存进去，后面的帧照用，动画就不会一闪一闪"""
    import numpy as np
    if lock is not None and "lo" in lock:
        lo, hi, gam = lock["lo"], lock["hi"], lock["gam"]
    elif mask.any():
        lo, hi = (float(v) for v in np.percentile(l[mask], [2, 98]))
        # 工作室光下大部分表面都偏亮；用伽马把中间调拉回到一半，各级颜色才用得均匀
        med = float(np.median(np.clip((l[mask] - lo) / max(hi - lo, 1e-4), 0, 1)))
        gam = math.log(0.5) / math.log(med) if 0.02 < med < 0.98 else 1.0
        if lock is not None:
            lock.update(lo=lo, hi=hi, gam=gam)
    else:
        return l
    l = np.clip((l - lo) / max(hi - lo, 1e-4), 0, 1) ** gam
    return np.clip((l - 0.5) * contrast + 0.5, 0, 1)


def ramp_map(img, mask, ramp, dither, contrast, lock=None):
    """按亮度映射到明暗阶梯：先把模型的亮度拉满（自动色阶），再分成 n 级；
    dither>0 时用拜耳矩阵决定交界处的像素往上还是往下取，形成棋盘格过渡"""
    import numpy as np
    h, w = img.shape[:2]
    l = levels(img[..., :3] @ np.array(LUM), mask, contrast, lock)
    n = len(ramp)
    b = (np.array(BAYER4) + 0.5) / 16.0
    tile = np.tile(b, (h // 4 + 1, w // 4 + 1))[:h, :w]
    idx = np.floor(l * (n - 1) + 0.5 + (tile - 0.5) * dither).astype(int)
    return ramp[np.clip(idx, 0, n - 1)]


def pixelize(a, p, lock=None):
    """渲染图 → 像素图（h, w, 4），值 0..1"""
    import numpy as np
    small = downsample(a, p.supersample)
    mask = small[..., 3] > p.alpha_cut
    if p.engine == 'FAST' and p.color_src == 'SINGLE':
        pal = ramp_of(p)
        rgb = ramp_map(small, mask, pal, p.dither, p.contrast, lock)
    else:
        # 有颜色的时候：保留色相，只按亮度做色阶，再找调色板里最近的颜色
        l0 = small[..., :3] @ np.array(LUM)
        l1 = levels(l0, mask, p.contrast, lock)
        small = small.copy()
        small[..., :3] = np.clip(small[..., :3] * (l1 / np.maximum(l0, 1e-4))[..., None], 0, 1)
        if p.palette == 'AUTO' and lock is not None and "pal" in lock:
            pal = lock["pal"]
        elif p.palette == 'AUTO':
            pal = kmeans(small[..., :3][mask], max(2, p.auto_colors))
            if lock is not None:
                lock["pal"] = pal
        else:
            pal = np.array(custom_rgb() if p.palette == 'CUSTOM' else [hex_rgb(c) for c in PALETTES[p.palette][1]])
        rgb = quantize(small, pal, p.dither)
    if p.outline:
        col = np.array(p.outline_color[:3]) if p.outline_custom else pal[np.argmin(pal @ np.array([0.3, 0.59, 0.11]))]
        rgb, mask = outline(rgb, mask, col)
    out = np.zeros(small.shape)
    out[..., :3] = rgb
    out[..., 3] = mask.astype(float)
    out[~mask, :3] = 0
    return out


# ---------------------------------------------------------------- GIF（纯 Python，不依赖别的库）

def _lzw(data, mcs):
    """GIF 用的 LZW 压缩。data 是颜色序号的 bytes"""
    clear, eoi = 1 << mcs, (1 << mcs) + 1
    table = {}
    nxt, size = eoi + 1, mcs + 1
    out = bytearray()
    buf = nb = 0

    def emit(code):
        nonlocal buf, nb
        buf |= code << nb
        nb += size
        while nb >= 8:
            out.append(buf & 0xFF)
            buf >>= 8
            nb -= 8

    emit(clear)
    w = data[0]
    for b in data[1:]:
        key = (w << 8) | b
        c = table.get(key)
        if c is not None:
            w = c
            continue
        emit(w)
        if nxt < 4096:
            table[key] = nxt
            nxt += 1
            if nxt > (1 << size) and size < 12:
                size += 1
        else:
            emit(clear)
            table.clear()
            nxt, size = eoi + 1, mcs + 1
        w = b
    emit(w)
    emit(eoi)
    if nb:
        out.append(buf & 0xFF)
    return bytes(out)


def write_gif(path, frames, delays_cs, scale=1):
    """frames：同样大小的 (h, w, 4) 像素图；delays_cs：每帧停多久（1/100 秒）。透明背景，无限循环"""
    import struct
    import numpy as np
    big = [np.repeat(np.repeat(f, scale, 0), scale, 1) for f in frames]
    h, w = big[0].shape[:2]
    # 调色板：0 号留给透明，其余是用到的颜色（像素画颜色很少，一般几十个以内）
    cols = {}
    idx_frames = []
    for f in big:
        rgb = np.round(f[..., :3] * 255).astype(np.uint32)
        key = (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]
        key[f[..., 3] < 0.5] = 0xFFFFFFFF
        uniq, inv = np.unique(key, return_inverse=True)
        lut = np.zeros(len(uniq), dtype=np.uint8)
        for i, k in enumerate(uniq.tolist()):
            if k == 0xFFFFFFFF:
                lut[i] = 0
            else:
                if k not in cols:
                    cols[k] = min(255, len(cols) + 1)
                lut[i] = cols[k]
        idx_frames.append(lut[inv.reshape(h, w)])
    n_bits = max(2, (len(cols)).bit_length())
    table = [(0, 0, 0)] + [((k >> 16) & 255, (k >> 8) & 255, k & 255) for k in cols]
    table += [(0, 0, 0)] * ((1 << n_bits) - len(table))
    out = bytearray(b"GIF89a")
    out += struct.pack("<HHBBB", w, h, 0xF0 | (n_bits - 1), 0, 0)
    for c in table[:1 << n_bits]:
        out += bytes(c)
    out += b"!\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"          # 无限循环
    for idx, d in zip(idx_frames, delays_cs):
        out += b"!\xf9\x04" + bytes([(2 << 2) | 1]) + struct.pack("<H", max(2, int(d))) + b"\x00\x00"
        out += b"," + struct.pack("<HHHHB", 0, 0, w, h, 0)
        out += bytes([n_bits])
        data = _lzw(idx.astype(np.uint8).ravel().tobytes(), n_bits)
        for i in range(0, len(data), 255):
            chunk = data[i:i + 255]
            out += bytes([len(chunk)]) + chunk
        out += b"\x00"
    out += b";"
    with open(path, "wb") as fh:
        fh.write(out)


# ---------------------------------------------------------------- Blender 图像读写

def load_png(path):
    import numpy as np
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    a = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(a)
    bpy.data.images.remove(img)
    return a.reshape(h, w, 4)[::-1]            # Blender 的像素从左下角开始，翻成从上往下


def save_png(arr, path, name=None):
    import numpy as np
    h, w = arr.shape[:2]
    name = name or "XM_Pixel_tmp"
    img = bpy.data.images.get(name)
    if img is not None and tuple(img.size) != (w, h):
        bpy.data.images.remove(img)
        img = None
    if img is None:
        img = bpy.data.images.new(name, w, h, alpha=True)
    img.pixels.foreach_set(np.ascontiguousarray(arr[::-1], dtype=np.float32).ravel())
    img.filepath_raw = path
    img.file_format = 'PNG'
    img.save()
    return img


# ---------------------------------------------------------------- 相机

VIEWS = [('FRONT', "正面", "正对着模型"),
         ('Q34', "3/4", "斜前方，稍微俯视"),
         ('ISO', "等距", "经典等距视角：转 45°，俯视 30°"),
         ('SIDE', "侧面", "横版游戏的视角")]
VIEW_ANG = {'FRONT': (0, 5), 'Q34': (35, 15), 'ISO': (45, 30), 'SIDE': (90, 5)}


GEOM = {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT', 'CURVES', 'POINTCLOUD', 'VOLUME', 'GPENCIL', 'GREASEPENCIL'}


def is_helper(o):
    """背景板、像素相机这类辅助物体，不算模型"""
    return o.name.startswith("XM_Backdrop") or o.name.startswith("XM_Pixel")


def targets(context):
    sel = list(context.selected_objects)
    for o in list(sel):
        if o.type == 'ARMATURE':      # 选的是骨架：把它带着的网格也算上
            sel += [c for c in o.children_recursive if c.type in GEOM]
    obs = list(dict.fromkeys(o for o in sel if o.type in GEOM and not is_helper(o)))
    if not obs:
        obs = [o for o in context.visible_objects if o.type == 'MESH' and not is_helper(o)]
    return obs


def world_corners(obs):
    pts = []
    for o in obs:
        pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    return pts


def world_verts(obs, cap=400000, frames=None):
    """选中模型的顶点（世界坐标，numpy）。太多时均匀抽一部分，够用来量外形。
    frames 给了的话，逐帧取变形后的顶点合在一起（动画的每个 pose 都要框得下）"""
    import numpy as np
    if frames:
        sc = bpy.context.scene
        keep = sc.frame_current
        out = []
        try:
            for f in frames:
                sc.frame_set(f)
                dg = bpy.context.evaluated_depsgraph_get()
                for o in obs:
                    eo = o.evaluated_get(dg)
                    try:
                        me = eo.to_mesh()
                    except Exception:
                        continue
                    n = len(me.vertices)
                    if n:
                        co = np.empty(n * 3, dtype=np.float32)
                        me.vertices.foreach_get("co", co)
                        co = co.reshape(n, 3)[::max(1, n * len(frames) // cap)]
                        m = np.array(eo.matrix_world)
                        out.append(co @ m[:3, :3].T + m[:3, 3])
                    eo.to_mesh_clear()
        finally:
            sc.frame_set(keep)
        if out:
            return np.concatenate(out)
    out = []
    total = sum(len(o.data.vertices) for o in obs if o.type == 'MESH') or 1
    for o in obs:
        if o.type != 'MESH' or not o.data.vertices:
            out.append(np.array([list(o.matrix_world @ Vector(c)) for c in o.bound_box]))
            continue
        n = len(o.data.vertices)
        co = np.empty(n * 3, dtype=np.float32)
        o.data.vertices.foreach_get("co", co)
        co = co.reshape(n, 3)[::max(1, total // cap)]
        m = np.array(o.matrix_world)
        out.append(co @ m[:3, :3].T + m[:3, 3])
    return np.concatenate(out) if out else np.zeros((1, 3))


def frame_camera(context, view, frames=None):
    """建（或复用）一台正交相机，按视角对准选中的模型，刚好把它框进画面。
    按真实顶点量外形（比包围盒紧）；出多个方向时，取每个方向都装得下的大小。"""
    import numpy as np
    sc = context.scene
    p = sc.xm_pixel
    V = world_verts(targets(context), frames=frames)
    lo, hi = V.min(0), V.max(0)
    center = Vector(((lo + hi) / 2).tolist())
    az, el = (math.radians(a) for a in VIEW_ANG[view])
    d = Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))   # 从中心指向相机
    cam = bpy.data.objects.get(CAM_NAME)
    if cam is None or cam.type != 'CAMERA':
        data = bpy.data.cameras.new(CAM_NAME)
        cam = bpy.data.objects.new(CAM_NAME, data)
        sc.collection.objects.link(cam)
    cam.data.type = 'ORTHO'
    dist = float(np.linalg.norm(hi - lo)) * 2 + 1
    rot = (-d).to_track_quat('-Z', 'Y').to_matrix()
    right, up = np.array(rot.col[0]), np.array(rot.col[1])
    rel = V - np.array(center)
    w, h = out_size(sc)
    aspect = w / h
    n = int(p.directions) if p.cam_src == 'PIXEL' else 1
    if n == 1:
        pr, pu = rel @ right, rel @ up
        shift = right * (pr.max() + pr.min()) / 2 + up * (pu.max() + pu.min()) / 2
        width, height = pr.max() - pr.min(), pu.max() - pu.min()
    else:
        # 相机绕竖轴转一圈：左右以中心对称取最大，上下取所有方向的并集
        wmax, umin, umax = 0.0, 1e18, -1e18
        for k in range(n):
            a = 2 * math.pi * k / n
            rz = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
            pr, pu = rel @ (rz @ right), rel @ (rz @ up)
            wmax = max(wmax, float(np.abs(pr).max()))
            umin, umax = min(umin, float(pu.min())), max(umax, float(pu.max()))
        shift = up * (umax + umin) / 2
        width, height = 2 * wmax, umax - umin
    cam.location = center + Vector(shift.tolist()) + d * dist
    cam.rotation_euler = rot.to_euler()
    cam.data.clip_end = dist * 3
    cam.data.ortho_scale = float(max(width, height * aspect)) * 1.06
    cam["xm_center"] = list(center)
    if sc.camera is not None and sc.camera != cam:
        sc["xm_prev_cam"] = sc.camera.name            # 记住原来的相机（比如 XM_Studio 的），切回去时用
    sc.camera = cam
    context.view_layer.update()      # 让 matrix_world 马上生效，后面转圈要用
    return cam


def restore_scene_camera(sc):
    """切回「当前相机」：把场景相机和分辨率还原成进像素模式之前的样子"""
    if sc.camera is None or sc.camera.name == CAM_NAME:
        prev = bpy.data.objects.get(sc.get("xm_prev_cam", ""))
        if prev is None or prev.type != 'CAMERA':
            prev = bpy.data.objects.get("XM_Cam")
        if prev is None or prev.type != 'CAMERA':
            prev = next((o for o in sc.objects if o.type == 'CAMERA' and o.name != CAM_NAME), None)
        if prev is not None:
            sc.camera = prev
    res = sc.get("xm_prev_res")
    if res:
        sc.render.resolution_x, sc.render.resolution_y = int(res[0]), int(res[1])
        del sc["xm_prev_res"]


# ---------------------------------------------------------------- 输出文件夹

def out_folder(p):
    """输出文件夹：填的是绝对路径就用它；是 // 开头的相对路径但文件还没保存，就先放临时文件夹"""
    d = p.out_dir.strip() or "//xm_pixel/"
    if d.startswith("//") and not bpy.data.filepath:
        return os.path.join(tempfile.gettempdir(), "xm_pixel")
    return os.path.normpath(bpy.path.abspath(d))


# ---------------------------------------------------------------- 画幅（让视图里的相机框和输出一致）

def out_size(sc):
    """实际输出的像素格数。用当前相机时，高度按场景画面比例算，跟视图里的相机框一样"""
    p = sc.xm_pixel
    if p.cam_src == 'SCENE':
        r = sc.render
        ratio = (r.resolution_y * r.pixel_aspect_y) / max(1, r.resolution_x * r.pixel_aspect_x)
        return p.width, max(1, round(p.width * ratio))
    return p.width, p.height


def auto_frame(self=None, context=None):
    """换视角、改宽高时，像素相机自动重新对准，不用再点按钮"""
    context = context or bpy.context
    p = context.scene.xm_pixel
    if p.cam_src == 'SCENE':
        restore_scene_camera(context.scene)
        return
    sync_frame(context=context)
    if p.cam_src == 'PIXEL' and p.auto_frame:
        try:
            frame_camera(context, p.view)
        except Exception:
            pass


def sync_frame(self=None, context=None):
    """像素相机模式：把场景分辨率改成跟像素图同样的宽高比，视图里的相机框才跟输出对得上"""
    sc = (context or bpy.context).scene
    p = sc.xm_pixel
    if p.cam_src != 'PIXEL':
        return
    r = sc.render
    if "xm_prev_res" not in sc:
        sc["xm_prev_res"] = [r.resolution_x, r.resolution_y]   # 切回「当前相机」时还原
    long_edge = max(r.resolution_x, r.resolution_y, 512)
    if p.width >= p.height:
        r.resolution_x, r.resolution_y = long_edge, max(1, round(long_edge * p.height / p.width))
    else:
        r.resolution_x, r.resolution_y = max(1, round(long_edge * p.width / p.height)), long_edge
    r.pixel_aspect_x = r.pixel_aspect_y = 1.0


# ---------------------------------------------------------------- 属性

def on_palette(self, context):
    """第一次选「自定义」时，先放一套黏土灰，直接在上面改"""
    if self.palette == 'CUSTOM' and len(self.custom_colors) == 0:
        for h in PALETTES['CLAY'][1]:
            self.custom_colors.add().color = hex_rgb(h)
        refresh_custom_preview()


class XMPX_Pose(bpy.types.PropertyGroup):
    frame: IntProperty(name="帧", description="时间轴上的第几帧")
    hold: IntProperty(name="停留", min=1, max=48, default=2,
                      description="这个 pose 停几拍。定格动画常用一拍二（2）、一拍三（3）；关键的姿势可以停久一点")


class XMPX_Color(bpy.types.PropertyGroup):
    color: FloatVectorProperty(name="颜色", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                               default=(0.5, 0.5, 0.5), update=refresh_custom_preview)


class XMPX_Props(bpy.types.PropertyGroup):
    custom_colors: CollectionProperty(type=XMPX_Color)
    poses: CollectionProperty(type=XMPX_Pose)
    pose_index: IntProperty()
    anim_fps: IntProperty(name="速度", min=1, max=30, default=6,
                          description="一秒换几张图。数字越大动得越快")
    cam_src: EnumProperty(name="相机", default='PIXEL', items=[
        ('PIXEL', "像素相机", "正交相机，没有透视，像素游戏常用；转方向时大小不变"),
        ('SCENE', "当前相机", "直接用场景现在的相机，比如 XM_Studio 摆好的机位（带透视和焦距）")],
        update=auto_frame)
    view: EnumProperty(name="视角", default='Q34', items=VIEWS, update=auto_frame)
    auto_frame: BoolProperty(name="自动对准", default=True,
                             description="换视角、改尺寸、生成像素图时，相机自动框住选中的模型。"
                                         "想自己手动摆相机就关掉")
    width: IntProperty(name="宽", min=8, max=1024, default=64, description="像素图宽多少格", update=auto_frame)
    height: IntProperty(name="高", min=8, max=1024, default=64, description="像素图高多少格", update=auto_frame)
    supersample: IntProperty(name="超采样", min=1, max=8, default=4,
                             description="先按几倍大小渲染再缩小，边缘和细节更稳定")
    palette: EnumProperty(name="调色板", default=0, items=palette_items, update=lambda self, ctx: on_palette(self, ctx))
    auto_colors: IntProperty(name="颜色数", min=2, max=32, default=8)
    dither: FloatProperty(name="抖动", min=0.0, max=1.0, default=0.5, subtype='FACTOR',
                          description="颜色交界处用棋盘格过渡，老游戏机的做法")
    contrast: FloatProperty(name="对比度", min=0.5, max=2.5, default=1.25,
                            description="明暗拉开多少。像素图通常要比 3D 渲染更硬朗")
    alpha_cut: FloatProperty(name="透明阈值", min=0.05, max=0.95, default=0.5, subtype='FACTOR',
                             description="半透明的边缘像素，超过这个值才算模型")
    outline: BoolProperty(name="描边", default=True, description="模型外面加一圈像素描边")
    outline_custom: BoolProperty(name="自定义描边色", default=False,
                                 description="不勾的话用调色板里最暗的颜色")
    outline_color: FloatVectorProperty(name="描边色", subtype='COLOR', size=3, min=0, max=1,
                                       default=(0.086, 0.075, 0.11))
    engine: EnumProperty(name="渲染", default='FAST', items=[
        ('FAST', "快速", "用 Workbench：几秒出图，带工作室光和凹处阴影，最适合像素画"),
        ('SCENE', "当前场景", "用场景现在的渲染设置和灯光，比如 XM_Studio 打好的光")])
    cavity: BoolProperty(name="凹处加深", default=True, description="快速模式下让雕刻的凹槽更明显")
    shadow: BoolProperty(name="投影", default=True, description="快速模式下加一点自投影，体积感更强")
    color_src: EnumProperty(name="底色", default='SINGLE', items=[
        ('SINGLE', "黏土", "统一的浅灰，只看形体和光影"),
        ('MATERIAL', "材质", "用模型自己的材质颜色"),
        ('VERTEX', "顶点色", "用 Polypaint / 顶点色")])
    directions: EnumProperty(name="方向", default='1', items=[
        ('1', "只出一面", "只出相机看到的这一面"),
        ('4', "4 个方向", "相机绕模型转一圈，前后左右各一张"),
        ('8', "8 个方向", "相机绕模型转一圈，每 45° 一张")],
        update=auto_frame)
    mode: EnumProperty(name="出什么", default='STILL', items=[
        ('STILL', "单张图", "当前这一帧，出一张像素图", 'IMAGE_DATA', 0),
        ('ANIM', "动画", "挑几个姿势，出会动的 GIF", 'RENDER_ANIMATION', 1)])

    preview_scale: IntProperty(name="放大预览", min=1, max=32, default=8,
                               description="另存一张放大的 PNG，方便直接发图（像素保持方块）")
    out_dir: StringProperty(name="输出文件夹", subtype='DIR_PATH', default="//xm_pixel/")
    prefix: StringProperty(name="文件名", default="")


# ---------------------------------------------------------------- 操作

class XMPX_OT_camera(bpy.types.Operator):
    """建一台正交相机，按选的视角框住选中的模型"""
    bl_idname = "xmpx.camera"
    bl_label = "对准模型"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        sync_frame(context=context)
        frame_camera(context, context.scene.xm_pixel.view)
        return {'FINISHED'}


def render_grid(op, context, poses=None):
    """渲染核心：返回 grid[方向][pose] = 像素图。poses 是帧号列表（动画用），None 就只渲当前帧。
    渲染期间临时改的设置（引擎、分辨率、相机、隐藏的物体、当前帧）最后都会还原。"""
    sc = context.scene
    p = sc.xm_pixel
    cam = sc.camera
    if p.cam_src == 'SCENE':
        restore_scene_camera(sc)
        cam = sc.camera
        if cam is None:
            op.report({'ERROR'}, "场景里还没有相机")
            return None
        # 转方向时绕模型中心转
        V = world_verts(targets(context), frames=poses)
        cam["xm_center"] = ((V.min(0) + V.max(0)) / 2).tolist()
    elif p.auto_frame or cam is None or cam.name != CAM_NAME:
        sync_frame(context=context)
        cam = frame_camera(context, p.view, frames=poses)
    r = sc.render
    keep = dict(engine=r.engine, rx=r.resolution_x, ry=r.resolution_y, pct=r.resolution_percentage,
                pax=r.pixel_aspect_x, pay=r.pixel_aspect_y, frame=sc.frame_current,
                trans=r.film_transparent, path=r.filepath, fmt=r.image_settings.file_format,
                mode=r.image_settings.color_mode, cam_m=cam.matrix_world.copy())
    shading = None
    # 只渲染要做成像素图的模型：背景板、地面、别的物体先藏起来，背景才是透明的
    solo = set(targets(context))
    hidden = []
    for o in sc.objects:
        if o.type in GEOM and o not in solo and not o.hide_render:
            o.hide_render = True
            hidden.append(o)
    grid = []
    lock = {}          # 第一张定下的色阶和自动调色板，后面所有帧共用
    try:
        ow, oh = out_size(sc)
        r.resolution_x = ow * p.supersample
        r.resolution_y = oh * p.supersample
        r.resolution_percentage = 100
        r.pixel_aspect_x = r.pixel_aspect_y = 1.0
        r.film_transparent = True
        r.image_settings.file_format = 'PNG'
        r.image_settings.color_mode = 'RGBA'
        if p.engine == 'FAST':
            r.engine = 'BLENDER_WORKBENCH'
            s = sc.display.shading
            shading = dict(light=s.light, color=s.color_type, cav=s.show_cavity, shadow=s.show_shadows)
            s.light = 'STUDIO'
            s.color_type = {'SINGLE': 'SINGLE', 'MATERIAL': 'MATERIAL', 'VERTEX': 'VERTEX'}[p.color_src]
            if p.color_src == 'SINGLE':
                shading["single"] = tuple(s.single_color)
                s.single_color = (0.8, 0.8, 0.8)
            s.show_cavity = p.cavity
            if p.cavity:
                s.cavity_type = 'BOTH'
            s.show_shadows = p.shadow
        center = Vector(cam.get("xm_center", (0, 0, 0)))
        n = int(p.directions)
        frames = poses or [None]
        tmp = os.path.join(tempfile.gettempdir(), "xm_pixel_frame.png")
        wm = context.window_manager
        wm.progress_begin(0, n * len(frames))
        for k in range(n):
            # 相机绕模型中心转一圈（模型不动）
            rot = Matrix.Translation(center) @ Matrix.Rotation(2 * math.pi * k / n, 4, 'Z') @ Matrix.Translation(-center)
            cam.matrix_world = rot @ keep["cam_m"]
            # 色阶每个方向各定一次（背面通常比较暗，各自拉满）；自动调色板全程共用一套
            lock = {"pal": lock["pal"]} if "pal" in lock else {}
            row = []
            for j, f in enumerate(frames):
                if f is not None:
                    sc.frame_set(f)
                    cam.matrix_world = rot @ keep["cam_m"]     # 相机自己有动画的话也压住
                r.filepath = tmp
                bpy.ops.render.render(write_still=True)
                row.append(pixelize(load_png(tmp), p, lock))
                wm.progress_update(k * len(frames) + j + 1)
            grid.append(row)
        wm.progress_end()
    finally:
        for o in hidden:
            o.hide_render = False
        if sc.frame_current != keep["frame"]:
            sc.frame_set(keep["frame"])
        cam.matrix_world = keep["cam_m"]
        r.engine = keep["engine"]
        r.resolution_x, r.resolution_y, r.resolution_percentage = keep["rx"], keep["ry"], keep["pct"]
        r.pixel_aspect_x, r.pixel_aspect_y = keep["pax"], keep["pay"]
        r.film_transparent = keep["trans"]
        r.filepath = keep["path"]
        r.image_settings.file_format = keep["fmt"]
        r.image_settings.color_mode = keep["mode"]
        if shading:
            s = sc.display.shading
            s.light, s.color_type, s.show_cavity, s.show_shadows = (
                shading["light"], shading["color"], shading["cav"], shading["shadow"])
            if "single" in shading:
                s.single_color = shading["single"]
    return grid


def save_outputs(context, sheet, name_tag):
    """存原尺寸 PNG 和放大预览，打开到图像编辑器里，返回原尺寸文件路径"""
    import numpy as np
    p = context.scene.xm_pixel
    folder = out_folder(p)
    os.makedirs(folder, exist_ok=True)
    base = bpy.path.clean_name(p.prefix or (targets(context)[0].name if targets(context) else "pixel"))
    native = os.path.join(folder, "%s_%s.png" % (base, name_tag))
    img = save_png(sheet, native, IMG_NAME)
    if p.preview_scale > 1:
        big = np.repeat(np.repeat(sheet, p.preview_scale, 0), p.preview_scale, 1)
        save_png(big, native[:-4] + "_x%d.png" % p.preview_scale, IMG_NAME + "_preview")
    for area in context.screen.areas if context.screen else []:
        if area.type == 'IMAGE_EDITOR':
            area.spaces.active.image = img
            break
    return native


class XMPX_OT_render(bpy.types.Operator):
    """渲染成像素图，保存 PNG，并在图像编辑器里打开"""
    bl_idname = "xmpx.render"
    bl_label = "生成像素图"

    def execute(self, context):
        import numpy as np
        grid = render_grid(self, context)
        if grid is None:
            return {'CANCELLED'}
        frames = [row[0] for row in grid]
        sheet = np.concatenate(frames, axis=1)
        h, w = frames[0].shape[:2]
        tag = "%dx%d" % (w, h) + ("_%ddir" % len(frames) if len(frames) > 1 else "")
        native = save_outputs(context, sheet, tag)
        self.report({'INFO'}, "像素图存好了：%s" % native)
        return {'FINISHED'}


SIZE_SQUARE = [16, 32, 48, 64, 128]
SIZE_OTHER = [("角色", 32, 48, "RPG 角色常用：比一格高一点"),
              ("GB 屏幕", 160, 144, "Game Boy 整个屏幕"),
              ("横版", 320, 180, "16:9 横版场景，放大 6 倍就是 1920×1080")]


class XMPX_OT_size(bpy.types.Operator):
    """套用常用尺寸"""
    bl_idname = "xmpx.size"
    bl_label = "尺寸预设"
    bl_options = {'REGISTER', 'UNDO'}

    w: IntProperty()
    h: IntProperty()

    @classmethod
    def description(cls, context, props):
        for name, w, h, tip in SIZE_OTHER:
            if (w, h) == (props.w, props.h):
                return "%d×%d：%s" % (w, h, tip)
        tips = {16: "小图标、NES 一格", 32: "最常用的角色 / 道具大小", 48: "细节多一点的角色",
                64: "大角色、头像", 128: "BOSS 或展示图"}
        return "%d×%d：%s" % (props.w, props.h, tips.get(props.w, ""))

    def execute(self, context):
        p = context.scene.xm_pixel
        p["width"], p["height"] = self.w, self.h      # 直接写值，避免触发两次自动对准
        auto_frame(context=context)
        return {'FINISHED'}


class XMPX_OT_color_add(bpy.types.Operator):
    """加一个颜色"""
    bl_idname = "xmpx.color_add"
    bl_label = "加颜色"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cols = context.scene.xm_pixel.custom_colors
        if len(cols) >= 16:
            self.report({'WARNING'}, "最多 16 个颜色")
            return {'CANCELLED'}
        c = cols.add()
        c.color = cols[-2].color if len(cols) > 1 else (0.5, 0.5, 0.5)
        refresh_custom_preview()
        return {'FINISHED'}


class XMPX_OT_color_remove(bpy.types.Operator):
    """删掉这个颜色"""
    bl_idname = "xmpx.color_remove"
    bl_label = "删掉颜色"
    bl_options = {'REGISTER', 'UNDO'}

    index: IntProperty()

    def execute(self, context):
        cols = context.scene.xm_pixel.custom_colors
        if 0 <= self.index < len(cols):
            cols.remove(self.index)
        refresh_custom_preview()
        return {'FINISHED'}


class XMPX_OT_custom_from(bpy.types.Operator):
    """把一个现成的调色板复制过来，在它的基础上改"""
    bl_idname = "xmpx.custom_from"
    bl_label = "从调色板复制"
    bl_options = {'REGISTER', 'UNDO'}

    key: EnumProperty(name="调色板", items=[(k, v[0], "") for k, v in PALETTES.items()])

    def execute(self, context):
        cols = context.scene.xm_pixel.custom_colors
        cols.clear()
        for h in PALETTES[self.key][1]:
            cols.add().color = hex_rgb(h)
        refresh_custom_preview()
        return {'FINISHED'}


class XMPX_OT_open(bpy.types.Operator):
    """打开输出文件夹"""
    bl_idname = "xmpx.open"
    bl_label = "打开文件夹"

    def execute(self, context):
        p = context.scene.xm_pixel
        folder = out_folder(p)
        os.makedirs(folder, exist_ok=True)
        bpy.ops.wm.path_open(filepath=folder)
        return {'FINISHED'}


# ---------------------------------------------------------------- 动画（定格）

def _fcurves(action):
    """兼容老动作和 4.4+ 的分层动作，列出所有曲线"""
    if action is None:
        return []
    if hasattr(action, "layers") and len(action.layers):
        out = []
        for layer in action.layers:
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", []):
                    out += list(bag.fcurves)
        return out
    return list(getattr(action, "fcurves", []))


def key_frames(context):
    """选中的模型和带动它们的骨架上，所有关键帧所在的帧"""
    obs = set(targets(context)) | set(context.selected_objects)
    for o in list(obs):
        if o.parent is not None:
            obs.add(o.parent)
        for m in getattr(o, "modifiers", []):
            if m.type == 'ARMATURE' and m.object is not None:
                obs.add(m.object)
    frames = set()
    for o in obs:
        ad = o.animation_data
        if ad and ad.action:
            for fc in _fcurves(ad.action):
                frames.update(int(round(k.co.x)) for k in fc.keyframe_points)
    sc = context.scene
    return sorted(f for f in frames if sc.frame_start <= f <= sc.frame_end)


def set_poses(p, frames):
    p.poses.clear()
    for f in sorted(set(frames)):
        p.poses.add().frame = f


class XMPX_OT_pose_add(bpy.types.Operator):
    """把时间轴上的当前帧加进 pose 列表"""
    bl_idname = "xmpx.pose_add"
    bl_label = "加入当前帧"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = context.scene.xm_pixel
        f = context.scene.frame_current
        if any(ps.frame == f for ps in p.poses):
            self.report({'INFO'}, "第 %d 帧已经在列表里了" % f)
            return {'CANCELLED'}
        set_poses(p, [ps.frame for ps in p.poses] + [f])
        p.pose_index = [ps.frame for ps in p.poses].index(f)
        return {'FINISHED'}


class XMPX_OT_pose_keys(bpy.types.Operator):
    """用关键帧当 pose：动画师 K 过的地方通常就是最重要的姿势"""
    bl_idname = "xmpx.pose_keys"
    bl_label = "用关键帧"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        frames = key_frames(context)
        if not frames:
            self.report({'WARNING'}, "选中的模型和骨架上没找到关键帧")
            return {'CANCELLED'}
        set_poses(context.scene.xm_pixel, frames)
        self.report({'INFO'}, "找到 %d 个关键帧" % len(frames))
        return {'FINISHED'}


class XMPX_OT_pose_remove(bpy.types.Operator):
    """从列表里删掉这个 pose"""
    bl_idname = "xmpx.pose_remove"
    bl_label = "删掉"
    bl_options = {'REGISTER', 'UNDO'}

    index: IntProperty(default=-1)

    def execute(self, context):
        p = context.scene.xm_pixel
        i = self.index if self.index >= 0 else p.pose_index
        if 0 <= i < len(p.poses):
            p.poses.remove(i)
            p.pose_index = min(i, len(p.poses) - 1)
        return {'FINISHED'}


class XMPX_OT_pose_clear(bpy.types.Operator):
    """清空 pose 列表"""
    bl_idname = "xmpx.pose_clear"
    bl_label = "清空"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        context.scene.xm_pixel.poses.clear()
        return {'FINISHED'}


class XMPX_OT_pose_jump(bpy.types.Operator):
    """跳到这一帧看看姿势"""
    bl_idname = "xmpx.pose_jump"
    bl_label = "跳过去"

    frame: IntProperty()

    def execute(self, context):
        context.scene.frame_set(self.frame)
        return {'FINISHED'}


class XMPX_UL_poses(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.operator("xmpx.pose_jump", text="", icon='PLAY' if context.scene.frame_current == item.frame else 'KEYFRAME',
                     emboss=False).frame = item.frame
        row.label(text="第 %d 帧" % item.frame)
        row.operator("xmpx.pose_remove", text="", icon='X', emboss=False).index = index


class XMPX_OT_anim(bpy.types.Operator):
    """把列表里的姿势逐张渲成像素图：出一个会动的 GIF，外加一张把所有图排在一起的精灵表"""
    bl_idname = "xmpx.anim"
    bl_label = "生成动画"

    def execute(self, context):
        import numpy as np
        p = context.scene.xm_pixel
        poses = [ps.frame for ps in p.poses]
        if len(poses) < 2:
            self.report({'ERROR'}, "至少要 2 个 pose")
            return {'CANCELLED'}
        grid = render_grid(self, context, poses)
        if grid is None:
            return {'CANCELLED'}
        sheet = np.concatenate([np.concatenate(row, axis=1) for row in grid], axis=0)
        h, w = grid[0][0].shape[:2]
        tag = "%dx%d_%dpose" % (w, h, len(poses)) + ("_%ddir" % len(grid) if len(grid) > 1 else "")
        native = save_outputs(context, sheet, tag)
        delays = [100.0 / p.anim_fps] * len(poses)
        for k, row in enumerate(grid):
            gif = native[:-4] + ("_dir%d" % (k + 1) if len(grid) > 1 else "") + ".gif"
            write_gif(gif, row, delays, max(1, p.preview_scale))
        self.report({'INFO'}, "GIF 和精灵表存好了：%s" % out_folder(p))
        return {'FINISHED'}


# ---------------------------------------------------------------- 面板

# ---------------------------------------------------------------- 像素图标（跟 XM_Studio 的界面风格走）
# XM_Studio 切到 EVA / CANDY / GB 风格时，这里也换成同一套像素图标；Studio 没装或是原版风格就用 Blender 自带图标。

PX_STYLE = {
    'EVA': dict(main='#ff6a00', acc='#1a1a1a', bg='#000000', text='#ff6a00',
                shadow='#5a1e00', stripe=('#ff6a00', '#000000'), sub='#39ff14', gb=False),
    'CANDY': dict(main='#ff8fc0', acc='#fff0f7', bg='#3d2f5c', text='#ffd6ea',
                  shadow='#ff5fa2', stripe=('#8ff0d0', '#3d2f5c'), sub='#8ff0d0', gb=False),
    'GB': dict(main='#a9bd8c', acc='#3a4733', bg='#3a4733', text='#a9bd8c',
               shadow='#161c16', stripe=('#6f8650', '#3a4733'), sub='#a9bd8c', gb=True),
}
_PX_HEAD = {
    # 相机、输出跟 XM_Studio 同一张图
    'camera': ["................", "................", ".....####.......", "....######......",
               ".##############.", ".#++++++++#####.", ".#+++####++++##.", ".#++##++##+++##.",
               ".#++#++++#+++##.", ".#++#++++#+++##.", ".#++##++##+++##.", ".#+++####++++##.",
               ".##############.", "................", "................", "................"],
    'output': ["................", ".##############.", ".#++++++++++++#.", ".#+++++++++#++#.",
               ".#++++++++###+#.", ".#+++++++++#++#.", ".#+++#++++++++#.", ".#++###+++++++#.",
               ".#+#####++#+++#.", ".##########+#+#.", ".#############+#", ".##############.",
               "................", "................", "................", "................"],
    'size': ["................", ".##############.", ".#++##++##++##+#", ".#++##++##++##+#",
             ".###++##++##++##", ".###++##++##++##", ".#++##++##++##+#", ".#++##++##++##+#",
             ".###++##++##++##", ".###++##++##++##", ".#++##++##++##+#", ".#++##++##++##+#",
             ".###++##++##++##", ".##############.", "................", "................"],
    'color': ["................", ".....######.....", "...##++++++##...", "..#++##++++++#..",
              ".#+++##++##+++#.", ".#++++++++##++#.", "#++##+++++++++#.", "#++##++++###++#.",
              "#+++++++#...#+#.", "#+++++++#...#+#.", ".#++##++###++#..", ".#++##+++++++#..",
              "..#+++++++++#...", "...##+++++##....", ".....#####......", "................"],
}
_PX_FONT = {
    'X': ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    'M': ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    'P': ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    'I': ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    'E': ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    'L': ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
}
_GB4 = ['#161c16', '#3a4733', '#6f8650', '#a9bd8c']
_PCOLL = {}


def _hx(c):
    c = c.lstrip('#')
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (255,)


def _grid(w, h, fill=(0, 0, 0, 0)):
    return [[fill] * w for _ in range(h)]


def _px_text(g, x, y, text, col, s, shadow=None):
    for ch in text:
        for gy, row in enumerate(_PX_FONT[ch]):
            for gx, b in enumerate(row):
                if b != '1':
                    continue
                for yy in range(s):
                    for xx in range(s):
                        if shadow is not None:
                            px_, py_ = x + gx * s + xx + s, y + gy * s + yy + s
                            if 0 <= px_ < len(g[0]) and 0 <= py_ < len(g):
                                g[py_][px_] = shadow
                for yy in range(s):
                    for xx in range(s):
                        g[y + gy * s + yy][x + gx * s + xx] = col
        x += 6 * s


def _px_head(key, main, acc):
    g = _grid(16, 16)
    for y, row in enumerate(_PX_HEAD[key]):
        for x, ch in enumerate(row):
            if ch == '#':
                g[y][x] = main
            elif ch == '+':
                g[y][x] = acc
    return g


def _px_badge(st):
    """48×48 方形徽章：上下警示条纹 + 大字 XM + 小字 PIXEL（跟 XM_Studio 的徽章一套）"""
    n = 48
    g = _grid(n, n, _hx(st['bg']))
    a, b = _hx(st['stripe'][0]), _hx(st['stripe'][1])
    for y in list(range(0, 5)) + list(range(n - 5, n)):
        for x in range(n):
            g[y][x] = a if ((x + y) // 4) % 2 == 0 else b
    _px_text(g, (n - 33) // 2, 9, "XM", _hx(st['text']), 3, _hx(st['shadow']))
    _px_text(g, (n - 29) // 2, 35, "PIXEL", _hx(st['sub']), 1)
    return g


def _to_gb(g):
    pal = [_hx(c) for c in _GB4]
    return [[c if c[3] == 0 else pal[min(3, int((0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]) / 255 * 4.0))]
             for c in row] for row in g]


def _flat(g, s):
    h, w = len(g), len(g[0])
    out = []
    for y in range(h * s - 1, -1, -1):
        row = g[y // s]
        for x in range(w * s):
            c = row[x // s]
            out.extend((c[0] / 255.0, c[1] / 255.0, c[2] / 255.0, c[3] / 255.0))
    return out, (w * s, h * s)


def _px_store(pc, name, g, icon_s, image_s):
    pr = pc.new(name)
    data, size = _flat(g, icon_s)
    pr.icon_size = size
    pr.icon_pixels_float = data
    data, size = _flat(g, image_s)
    pr.image_size = size
    pr.image_pixels_float = data
    for attr in ('is_icon_custom', 'is_image_custom'):
        try:
            setattr(pr, attr, True)
        except Exception:
            pass


def ui_style():
    """读 XM_Studio 设置里的界面风格；没装 Studio 就当原版"""
    try:
        for k, ad in bpy.context.preferences.addons.items():
            if k.split(".")[-1] == "xm_studio" and ad.preferences:
                return ad.preferences.ui_style
    except Exception:
        pass
    return 'BLENDER'


def px_icon(name):
    style = ui_style()
    if style not in PX_STYLE:
        return 0
    try:
        if style not in _PCOLL:
            import bpy.utils.previews
            st = PX_STYLE[style]
            pc = bpy.utils.previews.new()
            fix = _to_gb if st['gb'] else (lambda g: g)
            main, acc = _hx(st['main']), _hx(st['acc'])
            for k in _PX_HEAD:
                _px_store(pc, "head_" + k, fix(_px_head(k, main, acc)), 2, 4)
            _px_store(pc, "badge", fix(_px_badge(st)), 1, 3)
            _PCOLL[style] = pc
        pr = _PCOLL[style].get(name)
        return pr.icon_id if pr else 0
    except Exception as e:
        print("XM_Pixel 像素图标生成失败：", e)
        return 0


def head_icon(layout, key, fallback):
    iv = px_icon("head_" + key)
    if iv:
        layout.label(icon_value=iv)
    else:
        layout.label(icon=fallback)


def _split(layout):
    layout.use_property_split = True
    layout.use_property_decorate = False
    return layout


def xm_credit(lay):
    """面板底部的署名：免费插件 + 官方下载地址（跟 XM_Studio 一样）"""
    col = lay.column(align=True)
    col.scale_y = 0.8
    col.enabled = False
    col.label(text="免费插件 · 作者 XM · GPL-3.0", icon='URL')
    col.label(text="官方下载：caoluofei.github.io/xm-tools")


def palette_name(p):
    if p.palette == 'AUTO':
        return "自动 %d 色" % p.auto_colors
    if p.palette == 'CUSTOM':
        return "自定义 %d 色" % len(p.custom_colors)
    return "%s %d 色" % (PALETTES[p.palette][0], len(PALETTES[p.palette][1]))


class XMPX_PT_base:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "XM_Pixel"


class XMPX_PT_main(XMPX_PT_base, bpy.types.Panel):
    bl_idname = "XMPX_PT_main"
    bl_label = "XM_Pixel"
    bl_order = 0

    def draw_header(self, context):
        self.layout.label(icon='TEXTURE')

    def draw(self, context):
        p = context.scene.xm_pixel
        lay = self.layout
        badge = px_icon("badge")
        if badge:
            row = lay.row()
            row.template_icon(icon_value=badge, scale=4.2)
            col = row.column(align=True)
            col.scale_y = 2.1
        else:
            col = lay.column(align=True)
            col.scale_y = 1.5
        if p.mode == 'ANIM':
            col.operator("xmpx.anim", text="生成动画", icon='RENDER_ANIMATION')
        else:
            col.operator("xmpx.render", text="生成像素图", icon='RENDER_RESULT')
        col.operator("xmpx.open", text="打开文件夹", icon='FILE_FOLDER')
        box = lay.box()
        ow, oh = out_size(context.scene)
        if p.cam_src == 'PIXEL':
            cam = next((n for k, n, _ in VIEWS if k == p.view), "")
        else:
            cam = context.scene.camera.name if context.scene.camera else "没有相机"
        box.label(text="%s · %d×%d · %s" % (cam, ow, oh, palette_name(p)), icon='CHECKMARK')
        xm_credit(lay)


class XMPX_PT_camera(XMPX_PT_base, bpy.types.Panel):
    bl_label = "相机"
    bl_order = 1

    def draw_header(self, context):
        head_icon(self.layout, "camera", 'CAMERA_DATA')

    def draw(self, context):
        p = context.scene.xm_pixel
        lay = self.layout
        lay.row().prop(p, "cam_src", expand=True)
        if p.cam_src == 'PIXEL':
            grid = lay.grid_flow(row_major=True, columns=4, even_columns=True, align=True)
            grid.scale_y = 1.2
            for k, n, _ in VIEWS:
                grid.prop_enum(p, "view", k, text=n)
        else:
            cam = context.scene.camera
            lay.label(text=("用：" + cam.name) if cam else "场景里还没有相机", icon='CHECKMARK' if cam else 'ERROR')
        col = _split(lay.column())
        col.row().prop(p, "directions", expand=True)
        if p.cam_src == 'PIXEL':
            col.prop(p, "auto_frame")
            if not p.auto_frame:
                lay.operator("xmpx.camera", icon='VIEW_CAMERA')


class XMPX_PT_size(XMPX_PT_base, bpy.types.Panel):
    bl_label = "尺寸"
    bl_order = 2

    def draw_header(self, context):
        head_icon(self.layout, "size", 'MESH_GRID')

    def draw(self, context):
        p = context.scene.xm_pixel
        lay = self.layout
        grid = lay.grid_flow(row_major=True, columns=5, even_columns=True, align=True)
        grid.scale_y = 1.2
        for n in SIZE_SQUARE:
            op = grid.operator("xmpx.size", text=str(n), depress=(p.width == n and (p.cam_src == 'SCENE' or p.height == n)))
            op.w, op.h = n, n
        if p.cam_src == 'PIXEL':
            grid = lay.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
            grid.scale_y = 1.2
            for name, w, h, _ in SIZE_OTHER:
                op = grid.operator("xmpx.size", text="%s %d×%d" % (name, w, h), depress=(p.width, p.height) == (w, h))
                op.w, op.h = w, h
        col = _split(lay.column(align=True))
        col.prop(p, "width")
        if p.cam_src == 'SCENE':
            col.label(text="高 %d（跟相机框）" % out_size(context.scene)[1])
        else:
            col.prop(p, "height")


class XMPX_PT_size_more(XMPX_PT_base, bpy.types.Panel):
    bl_parent_id = "XMPX_PT_size"
    bl_label = "边缘"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        p = context.scene.xm_pixel
        col = _split(self.layout.column(align=True))
        col.prop(p, "supersample")
        col.prop(p, "alpha_cut")


class XMPX_PT_color(XMPX_PT_base, bpy.types.Panel):
    bl_label = "颜色"
    bl_order = 3

    def draw_header(self, context):
        head_icon(self.layout, "color", 'COLOR')

    def draw(self, context):
        p = context.scene.xm_pixel
        lay = self.layout
        icons = lambda: lay.template_icon_view(p, "palette", show_labels=True, scale=5.0, scale_popup=4.0)
        if p.palette != 'CUSTOM':
            icons()
        if p.palette == 'AUTO':
            _split(lay.column()).prop(p, "auto_colors")
        elif p.palette == 'CUSTOM':
            cols = p.custom_colors
            if len(cols) < 2:
                lay.label(text="先从一个调色板复制，或者加 2 个以上颜色", icon='INFO')
            grid = lay.grid_flow(row_major=True, columns=4, even_columns=True, align=True)
            for i, c in enumerate(cols):
                cell = grid.row(align=True)
                cell.prop(c, "color", text="")
                cell.operator("xmpx.color_remove", text="", icon='X', emboss=False).index = i
            row = lay.row(align=True)
            row.operator("xmpx.color_add", icon='ADD')
            row.operator_menu_enum("xmpx.custom_from", "key", text="从调色板复制", icon='DUPLICATE')
            icons()   # 自定义时预览图放在颜色下面：取色弹窗往上开，不会挡住
        else:
            lay.label(text=palette_name(p), icon='INFO')
        col = _split(lay.column(align=True))
        col.prop(p, "dither", slider=True)
        col.prop(p, "contrast", slider=True)


class XMPX_PT_outline(XMPX_PT_base, bpy.types.Panel):
    bl_parent_id = "XMPX_PT_color"
    bl_label = "描边"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.scene.xm_pixel, "outline", text="")

    def draw(self, context):
        p = context.scene.xm_pixel
        col = _split(self.layout.column())
        col.active = p.outline
        col.prop(p, "outline_custom")
        sub = col.column()
        sub.active = p.outline_custom
        sub.prop(p, "outline_color")


class XMPX_PT_shade(XMPX_PT_base, bpy.types.Panel):
    bl_parent_id = "XMPX_PT_color"
    bl_label = "光影"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        p = context.scene.xm_pixel
        lay = self.layout
        lay.row().prop(p, "engine", expand=True)
        if p.engine == 'FAST':
            lay.row().prop(p, "color_src", expand=True)
            row = lay.row()
            row.prop(p, "cavity")
            row.prop(p, "shadow")
        else:
            lay.label(text="用场景的灯光和渲染设置", icon='INFO')


class XMPX_PT_output(XMPX_PT_base, bpy.types.Panel):
    bl_idname = "XMPX_PT_output"
    bl_label = "输出"
    bl_order = 4

    def draw_header(self, context):
        head_icon(self.layout, "output", 'RENDER_STILL')

    def draw(self, context):
        p = context.scene.xm_pixel
        lay = self.layout
        row = lay.row()
        row.scale_y = 1.2
        row.prop(p, "mode", expand=True)
        n_dir = int(p.directions)
        if p.mode == 'ANIM':
            row = lay.row(align=True)
            row.operator("xmpx.pose_add", icon='ADD')
            row.operator("xmpx.pose_keys", icon='KEYFRAME_HLT')
            lay.template_list("XMPX_UL_poses", "", p, "poses", p, "pose_index", rows=3)
            n = len(p.poses)
            row = lay.row()
            row.label(text="%d 张 · 播一遍 %.1f 秒" % (n, n / max(1, p.anim_fps)))
            row.operator("xmpx.pose_clear", text="", icon='TRASH', emboss=False)
            _split(lay.column()).prop(p, "anim_fps", text="每秒几张")
            if n_dir == 1:
                what = "1 个 GIF（%d 张）+ 1 张精灵表" % n
            else:
                what = "%d 个 GIF（每个方向一个）+ 精灵表 %d 行 × %d 张" % (n_dir, n_dir, n)
        else:
            n = 1
            what = "1 张像素图" if n_dir == 1 else "1 张精灵表（%d 个方向排一排）" % n_dir
        tip = lay.row()
        tip.alert = p.mode == 'ANIM' and n_dir > 1
        tip.label(text="会出：" + what, icon='FILE_IMAGE')
        row = lay.row()
        row.scale_y = 1.6
        if p.mode == 'ANIM':
            row.enabled = n >= 2
            row.operator("xmpx.anim", text="生成动画" if n >= 2 else "先挑 2 个以上姿势", icon='RENDER_ANIMATION')
        else:
            row.operator("xmpx.render", icon='RENDER_RESULT')
        lay.operator("xmpx.open", icon='FILE_FOLDER')


class XMPX_PT_save(XMPX_PT_base, bpy.types.Panel):
    bl_parent_id = "XMPX_PT_output"
    bl_label = "保存位置"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        p = context.scene.xm_pixel
        col = _split(self.layout.column(align=True))
        col.prop(p, "out_dir", text="文件夹")
        col.prop(p, "prefix", text="文件名")
        col.prop(p, "preview_scale")


PANELS = (XMPX_PT_main, XMPX_PT_camera, XMPX_PT_size, XMPX_PT_size_more, XMPX_PT_color,
          XMPX_PT_outline, XMPX_PT_shade, XMPX_PT_output, XMPX_PT_save)


classes = (XMPX_Pose, XMPX_Color, XMPX_Props, XMPX_OT_camera, XMPX_OT_size, XMPX_OT_color_add, XMPX_OT_color_remove,
           XMPX_OT_custom_from, XMPX_OT_render, XMPX_OT_open, XMPX_OT_pose_add, XMPX_OT_pose_keys,
           XMPX_OT_pose_remove, XMPX_OT_pose_clear, XMPX_OT_pose_jump, XMPX_UL_poses,
           XMPX_OT_anim) + PANELS


def register():
    import bpy.utils.previews
    _PREVIEWS["coll"] = bpy.utils.previews.new()
    _PREVIEWS["items"] = []
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.xm_pixel = PointerProperty(type=XMPX_Props)


def unregister():
    if _PREVIEWS["coll"] is not None:
        bpy.utils.previews.remove(_PREVIEWS["coll"])
        _PREVIEWS["coll"] = None
    _PREVIEWS["items"] = []
    for pc in _PCOLL.values():
        bpy.utils.previews.remove(pc)
    _PCOLL.clear()
    del bpy.types.Scene.xm_pixel
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
