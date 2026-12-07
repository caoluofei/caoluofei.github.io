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
    "version": (0, 3, 0),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 (N) > XM_Pixel",
    "description": "把模型渲染成像素画：小分辨率、限定调色板、抖动、描边，可以一次出 4 / 8 个方向的精灵表",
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


def levels(l, mask, contrast):
    """自动色阶：模型的亮度拉满 0..1，中间调放到一半，再按对比度拉开"""
    import numpy as np
    if mask.any():
        lo, hi = np.percentile(l[mask], [2, 98])
        l = np.clip((l - lo) / max(hi - lo, 1e-4), 0, 1)
        # 工作室光下大部分表面都偏亮；用伽马把中间调拉回到一半，各级颜色才用得均匀
        med = float(np.median(l[mask]))
        if 0.02 < med < 0.98:
            l = l ** (math.log(0.5) / math.log(med))
    return np.clip((l - 0.5) * contrast + 0.5, 0, 1)


def ramp_map(img, mask, ramp, dither, contrast):
    """按亮度映射到明暗阶梯：先把模型的亮度拉满（自动色阶），再分成 n 级；
    dither>0 时用拜耳矩阵决定交界处的像素往上还是往下取，形成棋盘格过渡"""
    import numpy as np
    h, w = img.shape[:2]
    l = levels(img[..., :3] @ np.array(LUM), mask, contrast)
    n = len(ramp)
    b = (np.array(BAYER4) + 0.5) / 16.0
    tile = np.tile(b, (h // 4 + 1, w // 4 + 1))[:h, :w]
    idx = np.floor(l * (n - 1) + 0.5 + (tile - 0.5) * dither).astype(int)
    return ramp[np.clip(idx, 0, n - 1)]


def pixelize(a, p):
    """渲染图 → 像素图（h, w, 4），值 0..1"""
    import numpy as np
    small = downsample(a, p.supersample)
    mask = small[..., 3] > p.alpha_cut
    if p.engine == 'FAST' and p.color_src == 'SINGLE':
        pal = ramp_of(p)
        rgb = ramp_map(small, mask, pal, p.dither, p.contrast)
    else:
        # 有颜色的时候：保留色相，只按亮度做色阶，再找调色板里最近的颜色
        l0 = small[..., :3] @ np.array(LUM)
        l1 = levels(l0, mask, p.contrast)
        small = small.copy()
        small[..., :3] = np.clip(small[..., :3] * (l1 / np.maximum(l0, 1e-4))[..., None], 0, 1)
        if p.palette == 'AUTO':
            pal = kmeans(small[..., :3][mask], max(2, p.auto_colors))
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
    obs = [o for o in context.selected_objects if o.type in GEOM and not is_helper(o)]
    if not obs:
        obs = [o for o in context.visible_objects if o.type == 'MESH' and not is_helper(o)]
    return obs


def world_corners(obs):
    pts = []
    for o in obs:
        pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    return pts


def world_verts(obs, cap=400000):
    """选中模型的顶点（世界坐标，numpy）。太多时均匀抽一部分，够用来量外形"""
    import numpy as np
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


def frame_camera(context, view):
    """建（或复用）一台正交相机，按视角对准选中的模型，刚好把它框进画面。
    按真实顶点量外形（比包围盒紧）；出多个方向时，取每个方向都装得下的大小。"""
    import numpy as np
    sc = context.scene
    p = sc.xm_pixel
    V = world_verts(targets(context))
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


class XMPX_Color(bpy.types.PropertyGroup):
    color: FloatVectorProperty(name="颜色", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                               default=(0.5, 0.5, 0.5), update=refresh_custom_preview)


class XMPX_Props(bpy.types.PropertyGroup):
    custom_colors: CollectionProperty(type=XMPX_Color)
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
        ('1', "1 张", ""), ('4', "4 方向", "转一圈出 4 张，拼成一排"), ('8', "8 方向", "转一圈出 8 张，拼成一排")],
        update=auto_frame)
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


class XMPX_OT_render(bpy.types.Operator):
    """渲染成像素图，保存 PNG，并在图像编辑器里打开"""
    bl_idname = "xmpx.render"
    bl_label = "生成像素图"

    def execute(self, context):
        import numpy as np
        sc = context.scene
        p = sc.xm_pixel
        cam = sc.camera
        if p.cam_src == 'SCENE':
            restore_scene_camera(sc)
            cam = sc.camera
            if cam is None:
                self.report({'ERROR'}, "场景里还没有相机")
                return {'CANCELLED'}
            # 转方向时绕模型中心转
            V = world_verts(targets(context))
            cam["xm_center"] = ((V.min(0) + V.max(0)) / 2).tolist()
        elif p.auto_frame or cam is None or cam.name != CAM_NAME:
            sync_frame(context=context)
            cam = frame_camera(context, p.view)
        r = sc.render
        keep = dict(engine=r.engine, rx=r.resolution_x, ry=r.resolution_y, pct=r.resolution_percentage,
                    pax=r.pixel_aspect_x, pay=r.pixel_aspect_y,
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
            tmp = os.path.join(tempfile.gettempdir(), "xm_pixel_frame.png")
            frames = []
            wm = context.window_manager
            wm.progress_begin(0, n)
            for k in range(n):
                # 相机绕模型中心转一圈（模型不动）
                rot = Matrix.Translation(center) @ Matrix.Rotation(2 * math.pi * k / n, 4, 'Z') @ Matrix.Translation(-center)
                cam.matrix_world = rot @ keep["cam_m"]
                r.filepath = tmp
                bpy.ops.render.render(write_still=True)
                frames.append(pixelize(load_png(tmp), p))
                wm.progress_update(k + 1)
            wm.progress_end()
        finally:
            for o in hidden:
                o.hide_render = False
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
        sheet = np.concatenate(frames, axis=1)
        folder = out_folder(p)
        os.makedirs(folder, exist_ok=True)
        base = bpy.path.clean_name(p.prefix or (targets(context)[0].name if targets(context) else "pixel"))
        tag = "_%ddir" % len(frames) if len(frames) > 1 else ""
        native = os.path.join(folder, "%s_%dx%d%s.png" % (base, sheet.shape[1] // len(frames), sheet.shape[0], tag))
        img = save_png(sheet, native, IMG_NAME)
        if p.preview_scale > 1:
            big = np.repeat(np.repeat(sheet, p.preview_scale, 0), p.preview_scale, 1)
            save_png(big, native[:-4] + "_x%d.png" % p.preview_scale, IMG_NAME + "_preview")
        for area in context.screen.areas if context.screen else []:
            if area.type == 'IMAGE_EDITOR':
                area.spaces.active.image = img
                break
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


# ---------------------------------------------------------------- 面板

def _split(layout):
    s = layout.split(factor=0.4)
    s.use_property_split = False
    return s


class XMPX_PT_main(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "XM_Pixel"
    bl_label = "XM_Pixel"

    def draw(self, context):
        p = context.scene.xm_pixel
        lay = self.layout
        lay.use_property_split = True
        lay.use_property_decorate = False

        box = lay.box()
        box.label(text="① 相机", icon='CAMERA_DATA')
        box.row().prop(p, "cam_src", expand=True)
        if p.cam_src == 'PIXEL':
            box.row().prop(p, "view", expand=True)
            row = box.row()
            row.prop(p, "auto_frame")
            if not p.auto_frame:
                row.operator("xmpx.camera", icon='VIEW_CAMERA')
        else:
            cam = context.scene.camera
            box.label(text=("用：" + cam.name) if cam else "场景里还没有相机", icon='CHECKMARK' if cam else 'ERROR')

        box = lay.box()
        box.label(text="② 尺寸", icon='TEXTURE')
        ow, oh = out_size(context.scene)
        row = box.row(align=True)
        for n in SIZE_SQUARE:
            op = row.operator("xmpx.size", text=str(n), depress=(p.width == n and (p.cam_src == 'SCENE' or p.height == n)))
            op.w, op.h = n, n
        if p.cam_src == 'PIXEL':
            row = box.row(align=True)
            for name, w, h, _ in SIZE_OTHER:
                op = row.operator("xmpx.size", text="%s %d×%d" % (name, w, h), depress=(p.width, p.height) == (w, h))
                op.w, op.h = w, h
        row = box.row(align=True)
        row.prop(p, "width")
        if p.cam_src == 'SCENE':
            w, h = out_size(context.scene)
            row.label(text="高 %d（跟相机框）" % h)
        else:
            row.prop(p, "height")
        box.prop(p, "supersample")
        box.prop(p, "alpha_cut")

        box = lay.box()
        box.label(text="③ 颜色", icon='COLOR')
        box.template_icon_view(p, "palette", show_labels=True, scale=5.0, scale_popup=4.0)
        if p.palette == 'AUTO':
            box.prop(p, "auto_colors")
        elif p.palette == 'CUSTOM':
            cols = p.custom_colors
            if len(cols) < 2:
                box.label(text="先从一个调色板复制，或者加 2 个以上颜色", icon='INFO')
            grid = box.grid_flow(row_major=True, columns=4, even_columns=True, align=True)
            for i, c in enumerate(cols):
                cell = grid.row(align=True)
                cell.prop(c, "color", text="")
                cell.operator("xmpx.color_remove", text="", icon='X', emboss=False).index = i
            row = box.row(align=True)
            row.operator("xmpx.color_add", icon='ADD')
            row.operator_menu_enum("xmpx.custom_from", "key", text="从调色板复制", icon='DUPLICATE')
        else:
            box.label(text="%s · %d 色" % (PALETTES[p.palette][0], len(PALETTES[p.palette][1])), icon='INFO')
        box.prop(p, "dither", slider=True)
        box.prop(p, "contrast", slider=True)
        box.prop(p, "outline")
        if p.outline:
            sub = box.column()
            sub.prop(p, "outline_custom")
            if p.outline_custom:
                sub.prop(p, "outline_color")

        box = lay.box()
        box.label(text="④ 输出", icon='RENDER_STILL')
        box.row().prop(p, "engine", expand=True)
        if p.engine == 'FAST':
            box.row().prop(p, "color_src", expand=True)
            row = box.row()
            row.prop(p, "cavity")
            row.prop(p, "shadow")
        box.row().prop(p, "directions", expand=True)
        box.prop(p, "preview_scale")
        box.prop(p, "out_dir", text="文件夹")
        box.prop(p, "prefix")

        r = lay.row()
        r.scale_y = 1.6
        r.operator("xmpx.render", icon='RENDER_RESULT')
        lay.operator("xmpx.open", icon='FILE_FOLDER')

        col = lay.column(align=True)
        col.scale_y = 0.8
        col.enabled = False
        col.label(text="免费插件 · 作者 XM · GPL-3.0", icon='URL')
        col.label(text="官方下载：caoluofei.github.io/xm-tools")


classes = (XMPX_Color, XMPX_Props, XMPX_OT_camera, XMPX_OT_size, XMPX_OT_color_add, XMPX_OT_color_remove,
           XMPX_OT_custom_from, XMPX_OT_render, XMPX_OT_open, XMPX_PT_main)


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
    del bpy.types.Scene.xm_pixel
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
