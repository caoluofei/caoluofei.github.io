# SPDX-License-Identifier: GPL-3.0-or-later
# XM_Studio — Copyright (C) 2026 XM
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
    "name": "XM_Studio",
    "author": "XM",
    "version": (2, 12, 1),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 (N) > XM_Studio",
    "description": "导入雕刻模型，自动上材质（程序化/顶点色/SP 贴图）、三点光+轮廓光、相机取景，一键多角度渲染 / 转台",
    "category": "Render",
    "doc_url": "https://caoluofei.github.io/xm-tools/",
}

import bpy
import math
import os
import re
from mathutils import Vector
from bpy.props import (FloatProperty, FloatVectorProperty, IntProperty,
                       BoolProperty, StringProperty, EnumProperty, PointerProperty)
from bpy_extras.io_utils import ImportHelper

COLL_NAME = "XM_Studio"
RIG_NAME = "XM_Rig"
MAT_NAME = "XM_Clay"

# 机位角度（绕模型水平旋转，0 = 正面，从 -Y 方向看）
ANGLES = [
    ("FRONT", "正面", 0.0),
    ("Q_A", "3/4 A", 35.0),
    ("SIDE_A", "侧面 A", 90.0),
    ("Q_B", "3/4 B", -35.0),
    ("SIDE_B", "侧面 B", -90.0),
    ("BACK", "背面", 180.0),
]
ANGLE_DEG = {k: d for k, _, d in ANGLES}

# 灯光：名字, 方位角, 仰角, 亮度系数, 大小系数(×半径), 颜色
LIGHT_SPECS = [
    ("XM_Key",  -45.0, 40.0, 1.00, 1.6, (1.00, 0.96, 0.90)),
    ("XM_Fill",  60.0, 10.0, 0.25, 2.0, (0.90, 0.95, 1.00)),
    ("XM_RimA", -145.0, 30.0, 1.40, 0.8, (0.90, 0.95, 1.00)),
    ("XM_RimB",  150.0, 20.0, 1.00, 0.8, (1.00, 1.00, 1.00)),
]


# ---------------------------------------------------------------- 工具函数

def sph(az_deg, el_deg, d):
    """以模型中心为原点的球坐标 -> 位置。方位角 0 = 正前方(-Y)。"""
    az = math.radians(az_deg)
    el = math.radians(el_deg)
    return Vector((d * math.cos(el) * math.sin(az),
                   -d * math.cos(el) * math.cos(az),
                   d * math.sin(el)))


def world_bounds(objs):
    mn = Vector((1e18, 1e18, 1e18))
    mx = Vector((-1e18, -1e18, -1e18))
    for ob in objs:
        for c in ob.bound_box:
            v = ob.matrix_world @ Vector(c)
            mn.x, mn.y, mn.z = min(mn.x, v.x), min(mn.y, v.y), min(mn.z, v.z)
            mx.x, mx.y, mx.z = max(mx.x, v.x), max(mx.y, v.y), max(mx.z, v.z)
    return mn, mx


def get_collection(context):
    coll = bpy.data.collections.get(COLL_NAME)
    if coll is None:
        coll = bpy.data.collections.new(COLL_NAME)
    if context.scene.collection.children.get(COLL_NAME) is None:
        context.scene.collection.children.link(coll)
    return coll


def clear_studio():
    coll = bpy.data.collections.get(COLL_NAME)
    if not coll:
        return
    for ob in list(coll.objects):
        data = ob.data
        bpy.data.objects.remove(ob, do_unlink=True)
        if data is not None and data.users == 0:
            if isinstance(data, bpy.types.Light):
                bpy.data.lights.remove(data)
            elif isinstance(data, bpy.types.Camera):
                bpy.data.cameras.remove(data)
            elif isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)


def get_rig():
    return bpy.data.objects.get(RIG_NAME)


def get_bsdf(mat):
    try:
        if not mat.use_nodes:
            mat.use_nodes = True
    except Exception:
        pass
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if bsdf is None:
        nt.nodes.clear()
        out = nt.nodes.new('ShaderNodeOutputMaterial')
        bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
        nt.links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
    return bsdf


def apply_clay_values(p):
    mat = bpy.data.materials.get(MAT_NAME)
    if mat is None:
        return
    bsdf = get_bsdf(mat)
    nt = mat.node_tree
    if p.use_vcol:
        src, _ = _ensure_vcol(nt, p)
        _link_once(nt, src, bsdf.inputs['Base Color'])
    else:
        _unlink_into(nt, bsdf.inputs['Base Color'])
    _dv(bsdf.inputs['Base Color'], (*p.clay_color, 1.0))
    _dv(bsdf.inputs['Roughness'], p.roughness)
    for name in ('Specular IOR Level', 'Specular'):
        if name in bsdf.inputs:
            _dv(bsdf.inputs[name], 0.4)
            break
    _dv(mat, (*p.clay_color, 1.0), 'diffuse_color')


def make_clay(p):
    mat = bpy.data.materials.get(MAT_NAME) or bpy.data.materials.new(MAT_NAME)
    get_bsdf(mat)
    apply_clay_values(p)
    return mat


SURF_VER = 4

# 材质按钮：(key, 名字, 说明, 图标)
MAT_ITEMS = [
    ('CLAY', "黏土", "干净的单色黏土", 'SHADING_SOLID'),
    ('MARBLE', "大理石", "古典大理石：石纹、脏迹、磨损", 'MATERIAL'),
    ('PRIMER', "灰补土", "GK 喷完灰色补土的样子", 'SHADING_TEXTURE'),
    ('REDWAX', "红蜡", "红蜡树脂打印件，半透明", 'COLLECTION_COLOR_01'),
    ('BRONZE', "青铜", "青铜雕像：凸起处磨亮，凹处铜锈", 'COLLECTION_COLOR_08'),
    ('FOSSIL', "化石", "骨质化石：裂纹和泥土", 'COLLECTION_COLOR_03'),
    ('OBSIDIAN', "黑曜石", "近黑色，带光泽", 'COLLECTION_COLOR_06'),
    ('PORCELAIN', "白瓷", "白色高光泽陶瓷", 'COLLECTION_COLOR_05'),
    ('JADE', "玉石", "绿色半透明玉石", 'COLLECTION_COLOR_04'),
    ('TEXTURE', "贴图", "按文件夹自动连接 Substance Painter 导出的贴图", 'IMAGE_DATA'),
    ('NONE', "原材质", "恢复模型导入时自带的材质", 'X'),
]
# 枚举的数字编号要固定，老文件里存的是数字，插了新按钮也不能错位
MAT_IDS = {k: i for i, k in enumerate(
    ['CLAY', 'MARBLE', 'PRIMER', 'REDWAX', 'BRONZE', 'FOSSIL', 'OBSIDIAN',
     'PORCELAIN', 'JADE', 'NONE', 'TEXTURE'])}


def _valid_icons():
    try:
        return {i.identifier for i in
                bpy.types.UILayout.bl_rna.functions['prop'].parameters['icon'].enum_items}
    except Exception:
        return None


_ICONS = _valid_icons()


def _icon(name):
    """不同 Blender 版本图标名字不一样，找不到就不显示图标，避免面板画到一半报错。"""
    return name if (_ICONS is None or name in _ICONS) else 'NONE'


MAT_ITEMS = [(k, n, d, _icon(ic)) for k, n, d, ic in MAT_ITEMS]
SURF_STYLES = [k for k, _, _, _ in MAT_ITEMS if k not in ('CLAY', 'NONE', 'TEXTURE')]

# 每个预设：可调的默认值 + 内部常量（以 _ 开头，不在面板里显示）
_COMMON = dict(cav_sharp=0.0, sss_depth=1.0, scale=1.0, vein_scale=1.0, dirt_scale=1.0, bump_scale=1.0, pit_scale=1.0,
               _metal=0.0, _cav_rough=0.15, _edge_rough=0.0, _crack=0.0, _pit=1.0,
               _sss_radius=(1.0, 0.9, 0.8), _sss_scale=0.03, _coat=0.0)
PRESETS = {
    'MARBLE': dict(_COMMON, base=(0.70, 0.65, 0.56), cav_color=(0.38, 0.26, 0.15), cav=0.5,
                   edge_color=(0.82, 0.78, 0.70), edge=0.4, vein=0.3, bump=0.3, sss=0.15, rough=0.45),
    'PRIMER': dict(_COMMON, base=(0.17, 0.17, 0.18), cav_color=(0.08, 0.08, 0.09), cav=0.3,
                   edge_color=(0.26, 0.26, 0.27), edge=0.2, vein=0.0, bump=0.2, sss=0.0, rough=0.75,
                   bump_scale=3.0, _pit=0.0, _cav_rough=0.0),
    'REDWAX': dict(_COMMON, base=(0.30, 0.025, 0.015), cav_color=(0.22, 0.02, 0.01), cav=0.3,
                   edge_color=(0.55, 0.10, 0.05), edge=0.3, vein=0.0, bump=0.05, sss=0.6, rough=0.3,
                   sss_depth=2.5,
                   _pit=0.0, _cav_rough=0.0, _sss_radius=(1.0, 0.3, 0.15), _sss_scale=0.05),
    'BRONZE': dict(_COMMON, base=(0.40, 0.24, 0.11), cav_color=(0.09, 0.20, 0.15), cav=0.5,
                   edge_color=(0.85, 0.60, 0.36), edge=0.5, vein=0.0, bump=0.25, sss=0.0, rough=0.35,
                   cav_sharp=0.7,
                   _metal=1.0, _cav_rough=0.55, _edge_rough=-0.2, _pit=0.5),
    'FOSSIL': dict(_COMMON, base=(0.58, 0.48, 0.34), cav_color=(0.20, 0.14, 0.08), cav=0.7,
                   edge_color=(0.76, 0.68, 0.54), edge=0.3, vein=0.6, bump=0.5, sss=0.0, rough=0.8,
                   _crack=1.0, _pit=1.2, _cav_rough=0.1),
    'OBSIDIAN': dict(_COMMON, base=(0.015, 0.015, 0.02), cav_color=(0.0, 0.0, 0.0), cav=0.2,
                     edge_color=(0.08, 0.08, 0.10), edge=0.25, vein=0.15, bump=0.03, sss=0.0,
                     rough=0.08, _pit=0.0, _cav_rough=0.1, _coat=1.0),
    'PORCELAIN': dict(_COMMON, base=(0.88, 0.88, 0.86), cav_color=(0.60, 0.58, 0.55), cav=0.12,
                      edge_color=(0.95, 0.95, 0.94), edge=0.05, vein=0.0, bump=0.0, sss=0.2,
                      rough=0.12, _pit=0.0, _cav_rough=0.05, _coat=1.0),
    'JADE': dict(_COMMON, base=(0.08, 0.30, 0.15), cav_color=(0.02, 0.12, 0.06), cav=0.3,
                 edge_color=(0.25, 0.55, 0.35), edge=0.2, vein=0.4, bump=0.03, sss=1.0, rough=0.15,
                 sss_depth=2.0,
                 vein_scale=0.6, _pit=0.0, _cav_rough=0.05, _sss_radius=(0.4, 1.0, 0.6),
                 _sss_scale=0.08, _coat=0.5),
}
# 这几种材质不透光：隐藏透光面板，透光强制为 0
NO_SSS = {'BRONZE', 'FOSSIL', 'PRIMER'}

# 每个预设里滑条的叫法：凹处 / 边缘 / 纹路
LABELS = {
    'MARBLE': ("脏迹", "磨损", "石纹"),
    'PRIMER': ("凹处加深", "边缘提亮", "纹路"),
    'REDWAX': ("凹处加深", "边缘透光", "纹路"),
    'BRONZE': ("铜锈", "磨亮", "纹路"),
    'FOSSIL': ("泥土", "磨损", "裂纹"),
    'OBSIDIAN': ("凹处", "边缘高光", "纹理"),
    'PORCELAIN': ("凹处", "边缘", "纹路"),
    'JADE': ("凹处", "边缘", "絮状纹"),
}


def mat_name(style):
    return "XM_" + style.capitalize()


def mat_settings(p, style):
    return getattr(p, "m_" + style.lower())


def _sock(sockets, name, stype=None):
    for sk in sockets:
        if sk.name == name and (stype is None or sk.type == stype):
            return sk
    return None


def _math(nt, op, name=None, loc=(0, 0), v1=None, clamp=False):
    n = nt.nodes.new('ShaderNodeMath')
    n.operation = op
    n.use_clamp = clamp
    n.location = loc
    if name:
        n.name = name
    if v1 is not None:
        n.inputs[1].default_value = v1
    return n


def _maprange(nt, name, loc, fmin, fmax, tmin, tmax):
    n = nt.nodes.new('ShaderNodeMapRange')
    n.name = name
    n.location = loc
    n.clamp = True
    n.inputs['From Min'].default_value = fmin
    n.inputs['From Max'].default_value = fmax
    n.inputs['To Min'].default_value = tmin
    n.inputs['To Max'].default_value = tmax
    return n


def _mixcol(nt, name, loc):
    n = nt.nodes.new('ShaderNodeMix')
    n.data_type = 'RGBA'
    n.name = name
    n.location = loc
    return n


def _noise(nt, name, loc, scale, detail, rough=0.55, distort=0.0):
    n = nt.nodes.new('ShaderNodeTexNoise')
    n.name = name
    n.location = loc
    n.inputs['Scale'].default_value = scale
    n.inputs['Detail'].default_value = detail
    n.inputs['Roughness'].default_value = rough
    if 'Distortion' in n.inputs:
        n.inputs['Distortion'].default_value = distort
    return n


def build_surface(style):
    """通用程序化表面：底色 + 纹路/裂纹 + 凹处(AO) + 凸起边缘(Pointiness) + 起伏坑点。
    所有预设共用这一套节点，只是数值不同。"""
    name = mat_name(style)
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    try:
        mat.use_nodes = True
    except Exception:
        pass
    nt = mat.node_tree
    nt.nodes.clear()
    L = nt.links.new

    out = nt.nodes.new('ShaderNodeOutputMaterial')
    out.location = (1700, 0)
    bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.name = "XM_BSDF"
    bsdf.location = (1350, 0)
    L(bsdf.outputs['BSDF'], out.inputs['Surface'])

    tc = nt.nodes.new('ShaderNodeTexCoord')
    tc.location = (-1800, 0)
    mp = nt.nodes.new('ShaderNodeMapping')
    mp.name = "XM_Map"
    mp.location = (-1600, 0)
    L(tc.outputs['Object'], mp.inputs['Vector'])

    # 纹路：|noise-0.5| 细线
    nv = _noise(nt, "XM_VeinNoise", (-1350, 650), 1.2, 12, 0.6, 2.5)
    L(mp.outputs['Vector'], nv.inputs['Vector'])
    sub = _math(nt, 'SUBTRACT', loc=(-1150, 650), v1=0.5)
    L(nv.outputs['Fac'], sub.inputs[0])
    ab = _math(nt, 'ABSOLUTE', loc=(-980, 650))
    L(sub.outputs[0], ab.inputs[0])
    vr = _maprange(nt, "XM_VeinRange", (-800, 650), 0.0, 0.025, 1.0, 0.0)
    L(ab.outputs[0], vr.inputs['Value'])
    vw = _math(nt, 'MULTIPLY', "XM_VeinW", (-620, 650), 1.0)
    L(vr.outputs['Result'], vw.inputs[0])

    # 裂纹：Voronoi 到边缘的距离
    vc = nt.nodes.new('ShaderNodeTexVoronoi')
    vc.name = "XM_Crack"
    vc.location = (-1350, 400)
    vc.feature = 'DISTANCE_TO_EDGE'
    vc.inputs['Scale'].default_value = 3.0
    L(mp.outputs['Vector'], vc.inputs['Vector'])
    cr = _maprange(nt, "XM_CrackRange", (-1150, 400), 0.0, 0.03, 1.0, 0.0)
    L(vc.outputs['Distance'], cr.inputs['Value'])
    cw = _math(nt, 'MULTIPLY', "XM_CrackW", (-620, 400), 0.0)
    L(cr.outputs['Result'], cw.inputs[0])

    lines = _math(nt, 'MAXIMUM', loc=(-440, 550))
    L(vw.outputs[0], lines.inputs[0])
    L(cw.outputs[0], lines.inputs[1])
    va = _math(nt, 'MULTIPLY', "XM_VeinAmt", (-260, 550), 0.3, True)
    L(lines.outputs[0], va.inputs[0])

    # 凹处：AO + 大块斑驳
    ao = nt.nodes.new('ShaderNodeAmbientOcclusion')
    ao.name = "XM_AO"
    ao.location = (-1350, 0)
    cav = _maprange(nt, "XM_CavRange", (-1150, 0), 0.7, 1.0, 1.0, 0.0)
    L(ao.outputs['AO'], cav.inputs['Value'])
    nd = _noise(nt, "XM_DirtNoise", (-1350, -250), 2.5, 6, 0.6, 0.5)
    L(mp.outputs['Vector'], nd.inputs['Vector'])
    pr = _maprange(nt, "XM_PatchRange", (-1150, -250), 0.4, 0.7, 0.0, 0.8)
    L(nd.outputs['Fac'], pr.inputs['Value'])
    add = _math(nt, 'ADD', loc=(-950, -100))
    L(cav.outputs['Result'], add.inputs[0])
    L(pr.outputs['Result'], add.inputs[1])
    da0 = _math(nt, 'MULTIPLY', "XM_DirtAmt", (-780, -100), 0.5, True)
    L(add.outputs[0], da0.inputs[0])
    # 边缘锐度：加一点碎噪声再卡阈值，铜锈/泥土的边缘就会变硬、变碎
    bn = _noise(nt, "XM_CavBreakNoise", (-780, -350), 18.0, 8, 0.65)
    L(mp.outputs['Vector'], bn.inputs['Vector'])
    bs = _math(nt, 'SUBTRACT', loc=(-600, -350), v1=0.5)
    L(bn.outputs['Fac'], bs.inputs[0])
    bm = _math(nt, 'MULTIPLY', "XM_CavBreakAmt", (-450, -350), 0.0)
    L(bs.outputs[0], bm.inputs[0])
    ba = _math(nt, 'ADD', loc=(-450, -150))
    L(da0.outputs[0], ba.inputs[0])
    L(bm.outputs[0], ba.inputs[1])
    da = _maprange(nt, "XM_CavSharp", (-280, -150), 0.0, 1.0, 0.0, 1.0)
    L(ba.outputs[0], da.inputs['Value'])

    # 凸起边缘
    geo = nt.nodes.new('ShaderNodeNewGeometry')
    geo.location = (-1350, -550)
    er = _maprange(nt, "XM_EdgeRange", (-1150, -550), 0.5, 0.56, 0.0, 1.0)
    L(geo.outputs['Pointiness'], er.inputs['Value'])
    wa = _math(nt, 'MULTIPLY', "XM_WearEdge", (-950, -550), 0.3, True)
    L(er.outputs['Result'], wa.inputs[0])

    # 颜色：底色 -> 纹路 -> 凹处 -> 边缘
    m1 = _mixcol(nt, "XM_MixVein", (-50, 400))
    L(va.outputs[0], _sock(m1.inputs, 'Factor'))
    m2 = _mixcol(nt, "XM_MixDirt", (250, 200))
    L(_sock(m1.outputs, 'Result', 'RGBA'), _sock(m2.inputs, 'A', 'RGBA'))
    L(da.outputs[0], _sock(m2.inputs, 'Factor'))
    m3 = _mixcol(nt, "XM_MixWear", (550, 100))
    L(_sock(m2.outputs, 'Result', 'RGBA'), _sock(m3.inputs, 'A', 'RGBA'))
    L(wa.outputs[0], _sock(m3.inputs, 'Factor'))
    L(_sock(m3.outputs, 'Result', 'RGBA'), bsdf.inputs['Base Color'])

    # 金属度：凹处的锈不是金属
    inv = _math(nt, 'SUBTRACT', loc=(700, -150), clamp=True)
    inv.inputs[0].default_value = 1.0
    L(da.outputs[0], inv.inputs[1])
    met = _math(nt, 'MULTIPLY', "XM_Metal", (880, -150), 0.0, True)
    L(inv.outputs[0], met.inputs[0])
    L(met.outputs[0], bsdf.inputs['Metallic'])

    # 粗糙度 = 基础 + 凹处变化 + 边缘变化
    rc = _math(nt, 'MULTIPLY', "XM_RoughCav", (700, -330), 0.15)
    L(da.outputs[0], rc.inputs[0])
    re = _math(nt, 'MULTIPLY', "XM_RoughEdge", (700, -480), 0.0)
    L(wa.outputs[0], re.inputs[0])
    rs = _math(nt, 'ADD', loc=(880, -400))
    L(rc.outputs[0], rs.inputs[0])
    L(re.outputs[0], rs.inputs[1])
    rt = _math(nt, 'ADD', "XM_RoughBase", (1050, -400), 0.45, True)
    L(rs.outputs[0], rt.inputs[0])
    L(rt.outputs[0], bsdf.inputs['Roughness'])

    # 表面：细小起伏 + 坑点 - 裂纹
    nb = _noise(nt, "XM_BumpNoise", (-50, -800), 60, 4, 0.5)
    L(mp.outputs['Vector'], nb.inputs['Vector'])
    vo = nt.nodes.new('ShaderNodeTexVoronoi')
    vo.name = "XM_Pits"
    vo.location = (-50, -1050)
    vo.inputs['Scale'].default_value = 35
    L(mp.outputs['Vector'], vo.inputs['Vector'])
    pit = _maprange(nt, "XM_PitRange", (150, -1050), 0.0, 0.12, -1.0, 0.0)
    L(vo.outputs['Distance'], pit.inputs['Value'])
    h1 = _math(nt, 'ADD', loc=(400, -900))
    L(nb.outputs['Fac'], h1.inputs[0])
    L(pit.outputs['Result'], h1.inputs[1])
    cd = _math(nt, 'MULTIPLY', "XM_CrackDepth", (400, -1100), 0.0)
    L(cr.outputs['Result'], cd.inputs[0])
    h2 = _math(nt, 'SUBTRACT', loc=(600, -950))
    L(h1.outputs[0], h2.inputs[0])
    L(cd.outputs[0], h2.inputs[1])
    bump = nt.nodes.new('ShaderNodeBump')
    bump.name = "XM_Bump"
    bump.location = (900, -800)
    L(h2.outputs[0], bump.inputs['Height'])
    L(bump.outputs['Normal'], bsdf.inputs['Normal'])

    mat["xm_ver"] = SURF_VER
    mat["xm_style"] = style
    return mat


def _link_once(nt, out_sock, in_sock):
    """已经连着就不动，避免视窗渲染重新开始。"""
    if any(lk.from_socket == out_sock for lk in in_sock.links):
        return
    nt.links.new(out_sock, in_sock)


def _unlink_into(nt, in_sock):
    for lk in list(in_sock.links):
        nt.links.remove(lk)


def vcol_name():
    """所有模型都用同一个顶点色名字就填它；不一样就留空（用各自的默认颜色属性）。"""
    names = set()
    for ob in studio_meshes():
        ca = getattr(ob.data, "color_attributes", None)
        if not ca or len(ca) == 0:
            continue
        n = getattr(ca, "default_color_name", "") or ca[0].name
        names.add(n)
    return names.pop() if len(names) == 1 else ""


def has_vcol(meshes):
    return any(getattr(ob.data, "color_attributes", None) and len(ob.data.color_attributes)
               for ob in meshes)


def _ensure_vcol(nt, p):
    """返回 (调过饱和度/明暗的顶点色输出, 压暗版节点)。"""
    vc = nt.nodes.get("XM_VCol")
    if vc is None:
        vc = nt.nodes.new('ShaderNodeVertexColor')
        vc.name = "XM_VCol"
        vc.label = "Polypaint"
        vc.location = (-400, 900)
    name = vcol_name()
    if vc.layer_name != name:
        vc.layer_name = name
    hsv = nt.nodes.get("XM_VColHSV")
    if hsv is None:
        hsv = nt.nodes.new('ShaderNodeHueSaturation')
        hsv.name = "XM_VColHSV"
        hsv.location = (-250, 1050)
    _link_once(nt, vc.outputs['Color'], hsv.inputs['Color'])
    _dv(hsv.inputs['Saturation'], p.vcol_sat)
    _dv(hsv.inputs['Value'], p.vcol_val)
    src = hsv.outputs['Color']
    vd = nt.nodes.get("XM_VColDark")
    if vd is None:
        vd = _mixcol(nt, "XM_VColDark", (-50, 1050))
        vd.blend_type = 'MULTIPLY'
        _sock(vd.inputs, 'Factor').default_value = 1.0
        _sock(vd.inputs, 'B', 'RGBA').default_value = (0.62, 0.62, 0.62, 1.0)
    _link_once(nt, src, _sock(vd.inputs, 'A', 'RGBA'))
    return src, vd


def _dv(target, val, attr='default_value'):
    """只有数值真的变了才写入。每写一次 Blender 都会让视图渲染重新开始，
    少写一次就少卡一次。"""
    try:
        cur = getattr(target, attr)
        if hasattr(cur, '__len__'):
            if len(cur) == len(val) and all(abs(a - b) < 1e-6 for a, b in zip(cur, val)):
                return
        elif abs(cur - val) < 1e-6:
            return
    except Exception:
        pass
    setattr(target, attr, val)


def _set_first(node, names, value):
    for n in names:
        if n in node.inputs:
            _dv(node.inputs[n], value)
            return True
    return False


def apply_surface(p, style=None):
    """套用参数；如果节点被手动改坏了（缺节点），自动重建再套一次。"""
    style = style or p.mat_style
    try:
        _apply_surface(p, style)
    except (KeyError, AttributeError, TypeError):
        if style in PRESETS and bpy.data.materials.get(mat_name(style)) is not None:
            build_surface(style)
            _apply_surface(p, style)


def _apply_surface(p, style):
    if style not in PRESETS:
        return
    mat = bpy.data.materials.get(mat_name(style))
    if mat is None:
        return
    if mat.node_tree is None or mat.get("xm_ver") != SURF_VER:
        mat = build_surface(style)
    m = mat_settings(p, style)
    pre = PRESETS[style]
    N = mat.node_tree.nodes
    rig = get_rig()
    radius = rig.get("xm_radius", 1.0) if rig else 1.0
    base = tuple(m.base)
    crack = pre['_crack']

    s = 1.0 / radius * m.scale
    _dv(N["XM_Map"].inputs['Scale'], (s, s, s))
    m1 = N["XM_MixVein"]
    sa, sb = _sock(m1.inputs, 'A', 'RGBA'), _sock(m1.inputs, 'B', 'RGBA')
    _dv(sa, (*base, 1.0))
    line_col = tuple(c * 0.5 for c in m.cav_color) if crack > 0 else tuple(c * 0.62 for c in base)
    _dv(sb, (*line_col, 1.0))
    nt = mat.node_tree
    if p.use_vcol:
        # Polypaint 当底色，纹路用顶点色压暗，脏迹/磨损照样叠在上面
        src, vd = _ensure_vcol(nt, p)
        _link_once(nt, src, sa)
        if crack > 0:
            _unlink_into(nt, sb)
        else:
            _link_once(nt, _sock(vd.outputs, 'Result', 'RGBA'), sb)
    else:
        _unlink_into(nt, sa)
        _unlink_into(nt, sb)
    _dv(N["XM_VeinW"].inputs[1], 1.0 - crack)
    _dv(N["XM_CrackW"].inputs[1], crack)
    _dv(N["XM_VeinAmt"].inputs[1], m.vein * (1.0 if crack > 0 else 0.6))
    _dv(N["XM_VeinNoise"].inputs['Scale'], 1.2 * m.vein_scale)
    _dv(N["XM_Crack"].inputs['Scale'], 3.0 * m.vein_scale)

    _dv(N["XM_AO"].inputs['Distance'], radius * 0.15)
    _dv(N["XM_DirtAmt"].inputs[1], m.cav * 1.4)
    _dv(N["XM_DirtNoise"].inputs['Scale'], 2.5 * m.dirt_scale)
    w = 0.5 - 0.47 * m.cav_sharp
    _dv(N["XM_CavSharp"].inputs['From Min'], 0.5 - w)
    _dv(N["XM_CavSharp"].inputs['From Max'], 0.5 + w)
    _dv(N["XM_CavBreakAmt"].inputs[1], 0.35 * m.cav_sharp)
    _dv(N["XM_CavBreakNoise"].inputs['Scale'], 18.0 * m.dirt_scale)
    _dv(_sock(N["XM_MixDirt"].inputs, 'B', 'RGBA'), (*m.cav_color, 1.0))

    _dv(N["XM_WearEdge"].inputs[1], m.edge * 0.7)
    _dv(_sock(N["XM_MixWear"].inputs, 'B', 'RGBA'), (*m.edge_color, 1.0))

    _dv(N["XM_Metal"].inputs[1], pre['_metal'])
    _dv(N["XM_RoughBase"].inputs[1], m.rough)
    _dv(N["XM_RoughCav"].inputs[1], pre['_cav_rough'])
    _dv(N["XM_RoughEdge"].inputs[1], pre['_edge_rough'])

    bump = N["XM_Bump"]
    _dv(bump.inputs['Strength'], m.bump * 0.6)
    _dv(bump.inputs['Distance'], radius * 0.004)
    _dv(N["XM_BumpNoise"].inputs['Scale'], 60.0 * m.bump_scale)
    _dv(N["XM_Pits"].inputs['Scale'], 35.0 * m.pit_scale)
    _dv(N["XM_PitRange"].inputs['To Min'], -(0.3 + m.edge * 1.2) * pre['_pit'])
    _dv(N["XM_CrackDepth"].inputs[1], crack * m.vein * 1.5)

    bsdf = N["XM_BSDF"]
    _set_first(bsdf, ('Subsurface Weight', 'Subsurface'), 0.0 if style in NO_SSS else m.sss)
    if 'Subsurface Scale' in bsdf.inputs:
        _dv(bsdf.inputs['Subsurface Scale'], radius * pre['_sss_scale'] * m.sss_depth)
    if 'Subsurface Radius' in bsdf.inputs:
        _dv(bsdf.inputs['Subsurface Radius'], pre['_sss_radius'])
    try:
        meth = 'BURLEY' if p.fast_sss else 'RANDOM_WALK'
        if bsdf.subsurface_method != meth:
            bsdf.subsurface_method = meth
    except Exception:
        pass
    _set_first(bsdf, ('Specular IOR Level', 'Specular'), 0.5)
    _set_first(bsdf, ('Coat Weight', 'Clearcoat'), pre['_coat'])
    _set_first(bsdf, ('Coat Roughness', 'Clearcoat Roughness'), 0.03)
    _dv(mat, (*base, 1.0), 'diffuse_color')


_SUSPEND = [False]


def set_fast_preview(mat, on):
    """快速预览：断开凹处检测(AO)和凸起检测(Pointiness)，这两个在 5.x 视窗里最卡。"""
    if mat is None or mat.node_tree is None:
        return
    nt = mat.node_tree
    N = nt.nodes
    cr, er = N.get("XM_CavRange"), N.get("XM_EdgeRange")
    ao = N.get("XM_AO")
    geo = next((n for n in N if n.type == 'NEW_GEOMETRY'), None)
    if cr is None or er is None or ao is None or geo is None:
        return
    if on:
        for sk in (cr.inputs['Value'], er.inputs['Value']):
            for lk in list(sk.links):
                nt.links.remove(lk)
        _dv(cr.inputs['Value'], 1.0)
        _dv(er.inputs['Value'], 0.5)
    else:
        if not cr.inputs['Value'].is_linked:
            nt.links.new(ao.outputs['AO'], cr.inputs['Value'])
        if not er.inputs['Value'].is_linked:
            ev = N.get("XM_EV_Pointiness")
            src = ev.outputs['Fac'] if ev is not None else geo.outputs['Pointiness']
            nt.links.new(src, er.inputs['Value'])


def apply_fast_preview_all(on):
    for st in PRESETS:
        set_fast_preview(bpy.data.materials.get(mat_name(st)), on)


@bpy.app.handlers.persistent
def _xm_render_pre(*args):
    # F12 / 批量渲染时自动换回完整效果
    try:
        sc = bpy.context.scene
        if sc and sc.xm_props.fast_preview:
            apply_fast_preview_all(False)
        # EEVEE 下新换的材质也要把 Pointiness 换掉（已经换过的什么都不做）
        if sc and sc.xm_props.use_eevee and is_eevee(sc):
            ensure_eevee_materials(sc)
    except Exception:
        pass


@bpy.app.handlers.persistent
def _xm_render_post(*args):
    try:
        sc = bpy.context.scene
        if sc and sc.xm_props.fast_preview:
            apply_fast_preview_all(True)
    except Exception:
        pass


def load_preset(p, style, force=False):
    """第一次用某个预设、或者点'重置'时，填入默认值。"""
    if style not in PRESETS:
        return
    m = mat_settings(p, style)
    if m.inited and not force:
        return
    _SUSPEND[0] = True
    try:
        for k, v in PRESETS[style].items():
            if not k.startswith('_'):
                setattr(m, k, v)
        m.inited = True
    finally:
        _SUSPEND[0] = False


def studio_meshes():
    rig = get_rig()
    if rig is None:
        return []
    names = rig.get("xm_meshes", [])
    return [bpy.data.objects[n] for n in names
            if n in bpy.data.objects and bpy.data.objects[n].type == 'MESH']


def _remember_slots(ob):
    """第一次处理这个模型时，记下它自带的材质（SP 的 Texture Set 就是按材质名分的）。
    原材质加上假用户，保存文件时不会被清掉，以后点"原材质"能换回来。"""
    if "xm_orig_slots" in ob:
        return
    names = []
    for m in ob.data.materials:
        if m is None or m.name.startswith("XM_"):
            names.append("")
        else:
            names.append(m.name)
            m.use_fake_user = True
    ob["xm_orig_slots"] = "\n".join(names)


def orig_slots(ob):
    s = ob.get("xm_orig_slots", "")
    return s.split("\n") if s else []


def set_slots(me, mats):
    """原地替换材质槽，不用 materials.clear()——clear 会把每个面用哪个材质的记录清零，
    多材质模型就全变成第一个材质了。"""
    n = len(me.materials)
    for i, m in enumerate(mats):
        if i < n:
            me.materials[i] = m
        else:
            me.materials.append(m)


def _restore_slots(ob):
    names = orig_slots(ob)
    if not any(names):
        return
    set_slots(ob.data, [bpy.data.materials.get(n) if n else None for n in names])


def assign_material(meshes, p, reload=False):
    style = p.mat_style
    for ob in meshes:
        _remember_slots(ob)
    if style == 'NONE':
        for ob in meshes:
            _restore_slots(ob)
        return
    if style == 'TEXTURE':
        assign_textures(meshes, p, reload)
        return
    if style in PRESETS:
        load_preset(p, style)
        mat = bpy.data.materials.get(mat_name(style))
        if mat is None or mat.node_tree is None or mat.get("xm_ver") != SURF_VER:
            mat = build_surface(style)
        apply_surface(p, style)
        set_fast_preview(mat, p.fast_preview)
    else:
        mat = make_clay(p)
    for ob in meshes:
        set_slots(ob.data, [mat] * max(1, len(ob.data.materials)))


# ---------------------------------------------------------------- SP 贴图

TEX_EXTS = ('.png', '.jpg', '.jpeg', '.tga', '.tif', '.tiff', '.exr', '.bmp')
# (通道, 文件名结尾)。SP 默认 PBR Metallic Roughness：网格名_TextureSet_BaseColor.png
TEX_SUFFIXES = [
    ('orm', ('occlusionroughnessmetallic', 'occlusion_roughness_metallic', 'orm')),
    ('base', ('basecolor', 'base_color', 'albedo', 'diffuse', 'diff', 'color', 'col')),
    ('metal', ('metallic', 'metalness', 'metal')),
    ('rough', ('roughness', 'rough')),
    ('normal_dx', ('normal_directx', 'normaldirectx', 'normal_dx', 'normaldx')),
    ('normal', ('normal_opengl', 'normalopengl', 'normal_gl', 'normalgl', 'normal', 'nrm')),
    ('emit', ('emissive', 'emission', 'emit')),
    ('alpha', ('opacity', 'alpha')),
    ('height', ('height', 'displacement', 'disp')),
    ('ao', ('mixed_ao', 'ambient_occlusion', 'ambientocclusion', 'occlusion', 'ao')),
]
_TEX_SUF = sorted(((suf, ch) for ch, sufs in TEX_SUFFIXES for suf in sufs),
                  key=lambda x: -len(x[0]))
_TEX_CACHE = {}


def _parse_tex(fname):
    stem, ext = os.path.splitext(fname)
    if ext.lower() not in TEX_EXTS:
        return None
    udim = False
    mu = re.match(r'^(.*?)[._](1\d{3})$', stem)
    if mu:
        stem, udim = mu.group(1), True
    low = stem.lower()
    for suf, ch in _TEX_SUF:
        if low == suf:
            return "", ch, udim
        for sep in ('_', '-', '.', ' '):
            if low.endswith(sep + suf):
                return stem[:len(stem) - len(suf) - 1], ch, udim
    return None


def scan_textures(folder):
    """{TextureSet 名: {通道: (路径, 是否UDIM)}}，同一文件夹结果会缓存。"""
    if not folder or not os.path.isdir(folder):
        return {}
    try:
        key = (folder, os.path.getmtime(folder))
    except OSError:
        return {}
    if key in _TEX_CACHE:
        return _TEX_CACHE[key]
    groups = {}
    for f in sorted(os.listdir(folder)):
        r = _parse_tex(f)
        if r is None:
            continue
        name, ch, udim = r
        g = groups.setdefault(name, {})
        if ch not in g or (udim and '1001' in f):
            g[ch] = (os.path.join(folder, f), udim)
    groups = {k: v for k, v in groups.items()
              if any(c in v for c in ('base', 'normal', 'normal_dx', 'orm'))}
    _TEX_CACHE.clear()
    _TEX_CACHE[key] = groups
    return groups


def tex_folder(p):
    return bpy.path.abspath(p.tex_dir) if p.tex_dir else ""


def find_tex_dir(model_path):
    d = os.path.dirname(model_path)
    for sub in ("", "textures", "Textures", "texture", "tex", "maps", "Maps"):
        f = os.path.join(d, sub) if sub else d
        if scan_textures(f):
            return f
    return ""


def _norm(s):
    s = re.sub(r'\.\d{3}$', '', s or "")
    return re.sub(r'[^a-z0-9]', '', s.lower())


def match_group(slot, groups):
    """材质槽名 -> 贴图组。SP 的文件名是 网格名_TextureSet名，TextureSet 名就是材质名。"""
    if len(groups) == 1:
        return next(iter(groups))
    ns = _norm(slot)
    if not ns:
        return None
    for k in groups:
        if _norm(k) == ns:
            return k
    hits = [k for k in groups if _norm(k).endswith(ns)]
    if hits:
        return min(hits, key=len)
    return None


def build_tex_mat(key, maps, reload=False):
    name = "XM_Tex_" + (key or "Default")
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    try:
        mat.use_nodes = True
    except Exception:
        pass
    nt = mat.node_tree
    nt.nodes.clear()
    L = nt.links.new
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    out.location = (600, 0)
    bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.name = "XM_BSDF"
    bsdf.location = (250, 0)
    L(bsdf.outputs['BSDF'], out.inputs['Surface'])
    _set_first(bsdf, ('Specular IOR Level', 'Specular'), 0.5)
    pos = [400]

    def img(ch, color):
        path, udim = maps[ch]
        im = bpy.data.images.load(path, check_existing=True)
        if reload:
            try:
                im.reload()
            except Exception:
                pass
        if udim:
            try:
                im.source = 'TILED'
            except Exception:
                pass
        if not color:
            try:
                im.colorspace_settings.name = 'Non-Color'
            except Exception:
                pass
        n = nt.nodes.new('ShaderNodeTexImage')
        n.name = "XM_Tex_" + ch
        n.label = ch
        n.image = im
        n.location = (-600, pos[0])
        pos[0] -= 300
        return n

    if 'base' in maps:
        L(img('base', True).outputs['Color'], bsdf.inputs['Base Color'])
    if 'metal' in maps:
        L(img('metal', False).outputs['Color'], bsdf.inputs['Metallic'])
    if 'rough' in maps:
        L(img('rough', False).outputs['Color'], bsdf.inputs['Roughness'])
    if 'orm' in maps and ('metal' not in maps or 'rough' not in maps):
        # UE 打包贴图：R=AO（Cycles 用不上） G=粗糙度 B=金属度
        t = img('orm', False)
        sp = nt.nodes.new('ShaderNodeSeparateColor')
        sp.location = (-300, pos[0] + 300)
        L(t.outputs['Color'], sp.inputs['Color'])
        if 'rough' not in maps:
            L(sp.outputs['Green'], bsdf.inputs['Roughness'])
        if 'metal' not in maps:
            L(sp.outputs['Blue'], bsdf.inputs['Metallic'])
    nch = 'normal' if 'normal' in maps else ('normal_dx' if 'normal_dx' in maps else None)
    if nch:
        t = img(nch, False)
        nm = nt.nodes.new('ShaderNodeNormalMap')
        nm.location = (-50, pos[0] + 300)
        src = t.outputs['Color']
        if nch == 'normal_dx':
            # DirectX 法线：绿通道翻过来
            sp = nt.nodes.new('ShaderNodeSeparateColor')
            sp.location = (-300, pos[0] + 400)
            inv = nt.nodes.new('ShaderNodeMath')
            inv.operation = 'SUBTRACT'
            inv.location = (-300, pos[0] + 200)
            inv.inputs[0].default_value = 1.0
            cb = nt.nodes.new('ShaderNodeCombineColor')
            cb.location = (-150, pos[0] + 300)
            L(src, sp.inputs['Color'])
            L(sp.outputs['Green'], inv.inputs[1])
            L(sp.outputs['Red'], cb.inputs['Red'])
            L(inv.outputs[0], cb.inputs['Green'])
            L(sp.outputs['Blue'], cb.inputs['Blue'])
            src = cb.outputs['Color']
        L(src, nm.inputs['Color'])
        L(nm.outputs['Normal'], bsdf.inputs['Normal'])
    if 'emit' in maps:
        es = _sock(bsdf.inputs, 'Emission Color') or _sock(bsdf.inputs, 'Emission')
        if es is not None:
            L(img('emit', True).outputs['Color'], es)
            _set_first(bsdf, ('Emission Strength',), 1.0)
    if 'alpha' in maps:
        L(img('alpha', False).outputs['Color'], bsdf.inputs['Alpha'])
    mat["xm_style"] = 'TEXTURE'
    return mat


def assign_textures(meshes, p, reload=False):
    """返回 (连上的槽数, 总槽数)。没对上的槽用黏土。"""
    groups = scan_textures(tex_folder(p))
    built = {}
    ok = total = 0
    for ob in meshes:
        slots = orig_slots(ob) or [""]
        mats = []
        for sl in slots:
            total += 1
            key = match_group(sl, groups) if groups else None
            if key is None:
                mats.append(make_clay(p))
                continue
            if key not in built:
                built[key] = build_tex_mat(key, groups[key], reload)
            mats.append(built[key])
            ok += 1
        set_slots(ob.data, mats)
    return ok, total


def hdri_dir():
    try:
        return bpy.utils.system_resource('DATAFILES', path="studiolights/world")
    except Exception:
        return ""


_HDRI_ITEMS = []


def hdri_items(self, context):
    _HDRI_ITEMS.clear()
    d = hdri_dir()
    names = []
    if d and os.path.isdir(d):
        names = sorted(f for f in os.listdir(d) if f.lower().endswith(('.exr', '.hdr')))
    for f in names:
        _HDRI_ITEMS.append((f, os.path.splitext(f)[0], ""))
    if not _HDRI_ITEMS:
        _HDRI_ITEMS.append(("NONE", "（没找到 HDRI）", ""))
    return _HDRI_ITEMS


def apply_world(scene, p):
    """背景：相机看到的是纯色；HDRI 打开时，只用它来照明和反射。"""
    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("World")
        scene.world = world
    try:
        world.use_nodes = True
    except Exception:
        pass
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new('ShaderNodeOutputWorld')
    bg_col = nt.nodes.new('ShaderNodeBackground')
    bg_col.inputs['Color'].default_value = (*p.bg_color, 1.0)
    bg_col.inputs['Strength'].default_value = 1.0

    path = ""
    if p.use_hdri and p.hdri_file and p.hdri_file != "NONE":
        path = os.path.join(hdri_dir(), p.hdri_file)
    if p.hdri_custom:
        path = bpy.path.abspath(p.hdri_custom)

    if p.use_hdri and path and os.path.isfile(path):
        coord = nt.nodes.new('ShaderNodeTexCoord')
        mapping = nt.nodes.new('ShaderNodeMapping')
        mapping.inputs['Rotation'].default_value[2] = math.radians(p.hdri_rotation)
        env = nt.nodes.new('ShaderNodeTexEnvironment')
        try:
            env.image = bpy.data.images.load(path, check_existing=True)
        except Exception:
            env.image = None
        bg_hdri = nt.nodes.new('ShaderNodeBackground')
        bg_hdri.inputs['Strength'].default_value = p.hdri_strength
        lp = nt.nodes.new('ShaderNodeLightPath')
        mix = nt.nodes.new('ShaderNodeMixShader')
        nt.links.new(coord.outputs['Generated'], mapping.inputs['Vector'])
        nt.links.new(mapping.outputs['Vector'], env.inputs['Vector'])
        nt.links.new(env.outputs['Color'], bg_hdri.inputs['Color'])
        nt.links.new(lp.outputs['Is Camera Ray'], mix.inputs['Fac'])
        nt.links.new(bg_hdri.outputs['Background'], mix.inputs[1])
        nt.links.new(bg_col.outputs['Background'], mix.inputs[2])
        nt.links.new(mix.outputs['Shader'], out.inputs['Surface'])
    else:
        nt.links.new(bg_col.outputs['Background'], out.inputs['Surface'])


BD_NAME = "XM_Backdrop"
BD_MAT = "XM_Backdrop_Mat"


def backdrop_profile(depth, back, height, bevel, segs, floor_z):
    """侧面轮廓（Y-Z 平面）：地面 -> 圆弧倒角 -> 后墙。"""
    bevel = max(0.0, min(bevel, height * 0.98, (back + depth) * 0.98))
    if bevel < 1e-6:
        return [(-depth, floor_z), (back, floor_z), (back, floor_z + height)]
    prof = [(-depth, floor_z), (back - bevel, floor_z)]
    for i in range(1, segs):
        t = i / segs * math.pi / 2
        prof.append((back - bevel + bevel * math.sin(t),
                     floor_z + bevel - bevel * math.cos(t)))
    prof.append((back, floor_z + bevel))
    if height > bevel + 1e-6:
        prof.append((back, floor_z + height))
    return prof


def apply_backdrop_mat(p):
    mat = bpy.data.materials.get(BD_MAT)
    if mat is None:
        return
    bsdf = get_bsdf(mat)
    _dv(bsdf.inputs['Base Color'], (*p.bd_color, 1.0))
    _dv(bsdf.inputs['Roughness'], 0.85)
    for name in ('Specular IOR Level', 'Specular'):
        if name in bsdf.inputs:
            _dv(bsdf.inputs[name], 0.2)
            break
    _dv(mat, (*p.bd_color, 1.0), 'diffuse_color')


def update_backdrop(context):
    """按参数重建背景板（无缝摄影棚背景：地面 + 圆角 + 后墙）。"""
    scene = context.scene
    p = scene.xm_props
    rig = get_rig()
    ob = bpy.data.objects.get(BD_NAME)
    if rig is None:
        return
    if not p.bd_enable:
        if ob is not None:
            me = ob.data
            bpy.data.objects.remove(ob, do_unlink=True)
            if me is not None and me.users == 0:
                bpy.data.meshes.remove(me)
        return
    r = rig.get("xm_radius", 1.0)
    floor_z = rig.get("xm_floor", -r) + p.bd_floor * r
    prof = backdrop_profile(p.bd_depth * r, p.bd_back * r, p.bd_height * r,
                            p.bd_bevel * r, p.bd_segments, floor_z)
    w = p.bd_width * r
    n = len(prof)
    verts = [(-w / 2, y, z) for y, z in prof] + [(w / 2, y, z) for y, z in prof]
    faces = [(i, n + i, n + i + 1, i + 1) for i in range(n - 1)]

    if ob is None:
        me = bpy.data.meshes.new(BD_NAME)
        ob = bpy.data.objects.new(BD_NAME, me)
        get_collection(context).objects.link(ob)
        ob.parent = rig
        ob.location = (0, 0, 0)
        ob.hide_select = True
    me = ob.data
    me.clear_geometry()
    me.from_pydata(verts, [], faces)
    me.update()
    try:
        me.shade_smooth()
    except Exception:
        for poly in me.polygons:
            poly.use_smooth = True

    mat = bpy.data.materials.get(BD_MAT) or bpy.data.materials.new(BD_MAT)
    get_bsdf(mat)
    if not me.materials:
        me.materials.append(mat)
    apply_backdrop_mat(p)


LIGHT_UI = [('KEY', "主光", "XM_Key"), ('FILL', "补光", "XM_Fill"),
            ('RIMA', "轮廓 A", "XM_RimA"), ('RIMB', "轮廓 B", "XM_RimB")]
_LIGHT_SPEC = {s[0]: s for s in LIGHT_SPECS}


def light_settings(p, key):
    return getattr(p, "l_" + key.lower())


def load_light_defaults(p, key=None, force=False):
    """第一次用、或者点'重置'时，按内置的三点光+轮廓光填入默认值。"""
    _SUSPEND[0] = True
    try:
        for k, _, name in LIGHT_UI:
            if key is not None and k != key:
                continue
            s = light_settings(p, k)
            if s.inited and not force:
                continue
            _, az, el, factor, size, color = _LIGHT_SPEC[name]
            s.enabled = True
            s.power = factor
            s.color = color
            s.az = az
            s.el = el
            s.size = size
            s.dist = 1.0
            s.inited = True
    finally:
        _SUSPEND[0] = False


def apply_lights(p):
    """每盏灯用自己的参数：开关、强度、颜色、水平/高度角、柔和度、距离。
    距离变了会按平方补偿亮度，所以拉远拉近亮度不变，只改变光的软硬和方向感。"""
    rig = get_rig()
    if rig is None:
        return
    load_light_defaults(p)
    d = rig.get("xm_d", 1.0)
    r = rig.get("xm_radius", 1.0)
    for k, _, name in LIGHT_UI:
        ob = bpy.data.objects.get(name)
        if ob is None or ob.type != 'LIGHT':
            continue
        s = light_settings(p, k)
        dist = d * s.dist
        ob.location = sph(s.az, s.el, dist)
        ob.data.energy = s.power * p.light_power * dist * dist if s.enabled else 0.0
        ob.data.color = s.color
        ob.data.size = r * s.size
        ob.hide_render = not s.enabled
        ob.hide_viewport = not s.enabled


apply_light_power = apply_lights


def angle_settings(p, key):
    return getattr(p, "a_" + key.lower())


def apply_view(scene):
    """按当前角度自己的参数摆相机（俯仰/远近/水平微调/焦距）。"""
    p = scene.xm_props
    rig = get_rig()
    cam = bpy.data.objects.get("XM_Cam")
    if rig is None or cam is None:
        return
    a = angle_settings(p, p.cur_angle)
    cam.data.lens = a.lens
    r = scene.render
    ang = cam.data.angle
    rx, ry = max(r.resolution_x, 1), max(r.resolution_y, 1)
    if rx >= ry:
        h, v = ang, 2 * math.atan(math.tan(ang / 2) * ry / rx)
    else:
        v, h = ang, 2 * math.atan(math.tan(ang / 2) * rx / ry)
    fov = min(h, v)
    dist = rig.get("xm_radius", 1.0) / math.sin(fov / 2) * a.margin
    cam.location = sph(0.0, a.elev, dist)

    # 景深：F 值按"20cm 手办"换算，模型导进来多大都一样的虚化效果
    dof = cam.data.dof
    dof.use_dof = p.dof_enable
    if p.dof_enable:
        radius = rig.get("xm_radius", 1.0)
        dof.aperture_fstop = max(1e-5, p.dof_fstop * DOF_REF_RADIUS / radius)
        if p.dof_target is not None:
            dof.focus_object = p.dof_target
        else:
            dof.focus_object = None
            dof.focus_distance = max(dist * 0.05, dist + p.dof_offset * radius)
    rig.rotation_euler.z = math.radians(ANGLE_DEG[p.cur_angle] + a.turn + p.facing_offset)


place_camera = apply_view
DOF_REF_RADIUS = 0.1


def set_view_angle(scene, key):
    rig = get_rig()
    if rig is None:
        return
    try:
        rig.driver_remove("rotation_euler", 2)
    except Exception:
        pass
    scene.xm_props.cur_angle = key
    apply_view(scene)


def setup_gpu():
    """尽量自动打开 GPU 渲染，失败就用 CPU。"""
    try:
        prefs = bpy.context.preferences.addons['cycles'].preferences
        for t in ('OPTIX', 'CUDA', 'HIP', 'METAL', 'ONEAPI'):
            try:
                prefs.compute_device_type = t
            except Exception:
                continue
            prefs.get_devices()
            gpus = [d for d in prefs.devices if d.type != 'CPU']
            if gpus:
                for d in prefs.devices:
                    d.use = True
                return True
        prefs.compute_device_type = 'NONE'
    except Exception:
        pass
    return False


def apply_render_settings(scene, p):
    if p.use_eevee:
        apply_eevee_settings(scene, p)
        set_output_png(scene)
        try:
            scene.render.image_settings.color_mode = 'RGBA' if p.transparent else 'RGB'
        except Exception:
            pass
        return
    r = scene.render
    r.engine = 'CYCLES'
    apply_resolution(scene, p)
    r.resolution_percentage = 100
    r.film_transparent = p.transparent
    apply_sampling(scene, p)
    if setup_gpu():
        scene.cycles.device = 'GPU'
    else:
        scene.cycles.device = 'CPU'
    apply_color_view(scene, p)
    scene.view_settings.exposure = p.exposure
    force_follow_scene(scene)
    set_output_png(scene)
    try:
        r.image_settings.color_mode = 'RGBA' if p.transparent else 'RGB'
    except Exception:
        pass


# ---------------------------------------------------------------- EEVEE 一键
# 针对 Blender 5.x 的 EEVEE（4.2 以后的新 EEVEE）。目标：转台视频出得快、画面干净，
# 观感尽量贴近 Cycles。Cycles 专用、EEVEE 不支持的节点（Pointiness 凸起检测）
# 会被换成一份预先算好的网格属性，切回 Cycles 时再换回去。

INS_SECONDS = 8   # 转一圈 8 秒：Reels 里看着不急，也不拖
# ins 画面：key, 名字, 说明, 画面比例, 长边像素
INS_FORMATS = [
    ('REELS', "竖屏 9:16", "Reels / 快拍，1080×1920，占满手机屏幕", '9_16', 1920),
    ('FEED', "帖子 4:5", "主页帖子，1080×1350，信息流里最占地方", '4_5', 1350),
    ('SQUARE', "方块 1:1", "方块帖子，1080×1080，主页格子里不会被裁", '1_1', 1080),
]
EV_POINT_ATTR = "xm_pointiness"
EV_POINT_NODE = "XM_EV_Pointiness"
EEVEE_QUALITY = [
    ('FAST', "快速", "32 采样，适合先出一版看动作和构图", 32),
    ('CLEAN', "干净", "64 采样 + 软阴影抖动，转台视频推荐", 64),
    ('FINE', "精细", "128 采样，暗部和软阴影最细腻，慢一倍", 128),
]


def eevee_engine_id():
    """5.x 叫 BLENDER_EEVEE；4.2～4.4 叫 BLENDER_EEVEE_NEXT。"""
    try:
        ids = [e.identifier for e in
               bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items]
    except Exception:
        ids = []
    for k in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'):
        if k in ids:
            return k
    return 'BLENDER_EEVEE'


def is_eevee(scene):
    return scene.render.engine.startswith('BLENDER_EEVEE')


def _try_set(obj, attr, val):
    try:
        setattr(obj, attr, val)
        return True
    except Exception:
        return False


def apply_eevee_settings(scene, p):
    """渲染参数：光线追踪反射、屏幕空间全局光（相当于 AO + 一次反弹）、抖动软阴影、
    体积、色彩管理。数值按'雕塑 + 影棚灯'调过，和 Cycles 出图摆在一起差别尽量小。"""
    r = scene.render
    r.engine = eevee_engine_id()
    ev = scene.eevee
    rig = get_rig()
    radius = rig.get("xm_radius", 1.0) if rig else 1.0
    d = rig.get("xm_d", radius * 4.0) if rig else 10.0
    samples = next((s for k, _, _, s in EEVEE_QUALITY if k == p.ev_quality), 64)

    for attr, val in (
            # 采样：转台每帧独立，关掉视窗的时间重投影不影响最终渲染
            ('taa_render_samples', samples),
            ('taa_samples', 16),
            # 反射 / 折射：屏幕空间光追，全分辨率，降噪全开
            ('use_raytracing', True),
            ('ray_tracing_method', 'SCREEN'),
            # 全局光：屏幕空间 GI，接近 Cycles 的 AO + 漫反射反弹
            ('use_fast_gi', True),
            ('fast_gi_method', 'GLOBAL_ILLUMINATION'),
            ('fast_gi_resolution', '1'),
            ('fast_gi_quality', 0.6),
            ('fast_gi_step_count', 12),
            ('fast_gi_ray_count', 4),
            ('fast_gi_distance', 0.0),
            ('fast_gi_thickness_near', radius * 0.08),
            ('fast_gi_bias', 0.03),
            # 阴影：多条阴影光线 + 更细的阴影贴图，软阴影边缘更像 Cycles
            ('use_shadows', True),
            ('shadow_ray_count', 3),
            ('shadow_step_count', 12),
            ('shadow_resolution_scale', 1.0),
            ('shadow_pool_size', '1024'),
            ('use_shadow_jitter_viewport', False),
            ('light_threshold', 0.001),
            # 画面边缘：留一圈额外画面，屏幕空间效果在画框边上不会突然断掉
            ('use_overscan', True),
            ('overscan_size', 10.0),
            # 亮点：间接光钳一下，防止金属/瓷器出现闪烁的白点
            ('clamp_surface_direct', 0.0),
            ('clamp_surface_indirect', 10.0),
            # 体积：小格子、多采样、体积阴影，范围按模型大小定
            ('volumetric_tile_size', '2'),
            ('volumetric_samples', 128),
            ('volumetric_ray_depth', 16),
            ('use_volumetric_shadows', True),
            ('volumetric_shadow_samples', 32),
            ('volumetric_start', max(radius * 0.01, 0.001)),
            ('volumetric_end', d * 4.0),
            ('volumetric_light_clamp', 0.0),
            # 景深：散景抖动，和 Cycles 的景深更接近
            ('use_bokeh_jittered', True),
            ('bokeh_overblur', 5.0),
            # 间接光的探针分辨率（没有烘焙探针时也会用到世界探针）
            # 屏幕空间 GI 看不到画面外的反弹光（背景布、地面），稍微补一点
            ('indirect_light_intensity', 1.15),
            ('gi_diffuse_bounces', 3),
            ('gi_cubemap_resolution', '1024'),
    ):
        _try_set(ev, attr, val)

    rt = getattr(ev, 'ray_tracing_options', None)
    if rt is not None:
        for attr, val in (('resolution_scale', '1'),
                          ('trace_max_roughness', 0.6),
                          ('screen_trace_quality', 0.6),
                          ('screen_trace_thickness', radius * 0.05),
                          ('use_denoise', True),
                          ('denoise_spatial', True),
                          ('denoise_temporal', True),
                          ('denoise_bilateral', True)):
            _try_set(rt, attr, val)

    # 转台要干净：不开运动模糊（相机匀速转，模糊只会让细节糊掉）
    _try_set(r, 'use_motion_blur', False)
    _try_set(r, 'filter_size', 1.5)

    # 世界：HDRI 里的太阳也投抖动软阴影
    w = scene.world
    if w is not None:
        for attr, val in (('probe_resolution', '2048'),
                          ('use_sun_shadow', True),
                          ('use_sun_shadow_jitter', True),
                          ('sun_shadow_maximum_resolution', radius * 0.002)):
            _try_set(w, attr, val)

    apply_eevee_lights(scene, radius)

    # 色彩管理：和 Cycles 那边完全一样（AgX/Filmic、曝光、保存时跟随场景）
    r.resolution_percentage = 100
    r.film_transparent = p.transparent
    apply_color_view(scene, p)
    scene.view_settings.exposure = p.exposure
    force_follow_scene(scene)


def apply_eevee_lights(scene, radius):
    """场景里的灯：开抖动软阴影，阴影贴图精度跟着模型大小走，雕刻细节里的小阴影不糊。"""
    for ob in scene.objects:
        if ob.type != 'LIGHT':
            continue
        L = ob.data
        for attr, val in (('use_shadow', True),
                          ('use_shadow_jitter', True),
                          ('shadow_jitter_overblur', 10.0),
                          ('shadow_filter_radius', 1.0),
                          ('shadow_maximum_resolution', radius * 0.0015),
                          ('use_soft_falloff', True)):
            _try_set(L, attr, val)


# ---- 材质：Cycles -> EEVEE

def bake_pointiness(me):
    """算一份和 Cycles Pointiness 一样含义的凸起值（0.5 = 平，>0.5 凸，<0.5 凹），
    存成网格属性。用 numpy 算，几百万面的雕刻也只要几秒。"""
    import numpy as np
    nv = len(me.vertices)
    ne = len(me.edges)
    if nv == 0:
        return
    co = np.empty(nv * 3, dtype=np.float32)
    me.vertices.foreach_get('co', co)
    co = co.reshape(-1, 3)
    nrm = np.empty(nv * 3, dtype=np.float32)
    try:
        me.vertex_normals.foreach_get('vector', nrm)
    except Exception:
        me.vertices.foreach_get('normal', nrm)
    nrm = nrm.reshape(-1, 3)
    raw = np.full(nv, 0.5, dtype=np.float32)
    if ne:
        ev = np.empty(ne * 2, dtype=np.int32)
        me.edges.foreach_get('vertices', ev)
        a, b = ev[0::2], ev[1::2]
        dv = co[b] - co[a]
        ln = np.linalg.norm(dv, axis=1)
        ln[ln == 0] = 1.0
        dv /= ln[:, None]
        acc = np.zeros((nv, 3), dtype=np.float64)
        for i in range(3):
            acc[:, i] = (np.bincount(a, dv[:, i], nv) - np.bincount(b, dv[:, i], nv))
        cnt = np.bincount(a, minlength=nv) + np.bincount(b, minlength=nv)
        has = cnt > 0
        acc[has] /= cnt[has, None]
        dot = np.einsum('ij,ij->i', acc, nrm)
        raw[has] = (np.arccos(np.clip(dot[has], -1.0, 1.0)) / math.pi).astype(np.float32)
        # 和 Cycles 一样，再和相邻顶点平均一次，去掉单个顶点的噪声
        s = raw + np.bincount(a, raw[b], nv) + np.bincount(b, raw[a], nv)
        raw = (s / (cnt + 1)).astype(np.float32)
    at = me.attributes.get(EV_POINT_ATTR)
    if at is not None and (at.domain != 'POINT' or at.data_type != 'FLOAT'):
        me.attributes.remove(at)
        at = None
    if at is None:
        at = me.attributes.new(EV_POINT_ATTR, 'FLOAT', 'POINT')
    at.data.foreach_set('value', raw)
    me.update()


def _users_of(mat):
    return [o for o in bpy.data.objects if o.type == 'MESH'
            and any(s.material == mat for s in o.material_slots)]


def _pointiness_links(nt):
    out = []
    for lk in nt.links:
        n = lk.from_node
        if n.type == 'NEW_GEOMETRY' and lk.from_socket.identifier == 'Pointiness':
            out.append(lk)
    return out


def _walk_trees(nt, seen=None):
    """材质节点树 + 里面用到的节点组。"""
    seen = seen if seen is not None else set()
    if nt is None or nt in seen:
        return
    seen.add(nt)
    yield nt
    for n in nt.nodes:
        if n.type == 'GROUP' and getattr(n, 'node_tree', None):
            yield from _walk_trees(n.node_tree, seen)


def convert_material_eevee(mat):
    """返回改了几处。只改 EEVEE 才读的开关 + 把 Pointiness 换成属性，Cycles 下效果不变。"""
    if mat is None or mat.node_tree is None:
        return 0
    changed = 0
    has_trans = has_alpha = has_sss = False
    for nt in _walk_trees(mat.node_tree):
        # 1) Pointiness（EEVEE 不支持，恒等于 0.5）-> 烘焙好的网格属性
        links = _pointiness_links(nt)
        if links:
            at = nt.nodes.get(EV_POINT_NODE)
            if at is None:
                at = nt.nodes.new('ShaderNodeAttribute')
                at.name = at.label = EV_POINT_NODE
                at.attribute_type = 'GEOMETRY'
                at.attribute_name = EV_POINT_ATTR
                g = links[0].from_node
                at.location = (g.location.x, g.location.y - 260)
            for lk in links:
                to = lk.to_socket
                nt.links.remove(lk)
                nt.links.new(at.outputs['Fac'], to)
                changed += 1
        # 2) 看材质里有没有透射 / 透明 / 次表面，决定 EEVEE 的开关
        for n in nt.nodes:
            t = n.type
            if t in ('BSDF_GLASS', 'BSDF_REFRACTION'):
                has_trans = True
            elif t == 'BSDF_TRANSPARENT':
                has_alpha = True
            elif t == 'SUBSURFACE_SCATTERING':
                has_sss = True
            elif t == 'BSDF_PRINCIPLED':
                for nm, flag in (('Transmission Weight', 't'), ('Transmission', 't'),
                                 ('Alpha', 'a'), ('Subsurface Weight', 's'), ('Subsurface', 's')):
                    sk = n.inputs.get(nm)
                    if sk is None:
                        continue
                    on = sk.is_linked or (
                        sk.default_value < 0.999 if flag == 'a' else sk.default_value > 0.001)
                    if not on:
                        continue
                    if flag == 't':
                        has_trans = True
                    elif flag == 'a':
                        has_alpha = True
                    else:
                        has_sss = True

    # 透明：抖动混合 + 透明阴影，镂空/贴图透明在转台里不会排序错乱
    if has_alpha or has_trans:
        _try_set(mat, 'surface_render_method', 'DITHERED')
        _try_set(mat, 'use_transparent_shadow', True)
        changed += 1
    # 玻璃 / 透射：开光追折射，厚度按实心物体算
    if has_trans:
        _try_set(mat, 'use_raytrace_refraction', True)
        _try_set(mat, 'thickness_mode', 'SPHERE')
        changed += 1
    # 次表面（红蜡 / 玉石 / 白瓷 / 皮肤）：用阴影图估算厚度，透光更接近 Cycles 的随机游走
    if has_sss:
        _try_set(mat, 'use_thickness_from_shadow', True)
        changed += 1
    _try_set(mat, 'use_backface_culling', False)
    return changed


def revert_material_eevee(mat):
    """切回 Cycles：属性节点换回 Geometry > Pointiness。"""
    if mat is None or mat.node_tree is None:
        return
    for nt in _walk_trees(mat.node_tree):
        at = nt.nodes.get(EV_POINT_NODE)
        if at is None:
            continue
        geo = next((n for n in nt.nodes if n.type == 'NEW_GEOMETRY'), None)
        if geo is None:
            geo = nt.nodes.new('ShaderNodeNewGeometry')
            geo.location = (at.location.x, at.location.y + 260)
        for lk in list(at.outputs['Fac'].links):
            to = lk.to_socket
            nt.links.remove(lk)
            nt.links.new(geo.outputs['Pointiness'], to)
        nt.nodes.remove(at)


def _mat_uses_pointiness(mat):
    if mat is None or mat.node_tree is None:
        return False
    for nt in _walk_trees(mat.node_tree):
        if _pointiness_links(nt) or nt.nodes.get(EV_POINT_NODE):
            return True
    return False


def convert_scene_materials_eevee(scene):
    """场景里所有物体用到的材质都转一遍。返回 (材质数, 烘焙的网格数)。"""
    mats = set()
    for ob in scene.objects:
        if ob.type in ('MESH', 'CURVE', 'SURFACE', 'META', 'FONT', 'CURVES', 'VOLUME'):
            for s in ob.material_slots:
                if s.material:
                    mats.add(s.material)
    # 快速预览会断开凸起检测，渲染前恢复完整效果再转换
    apply_fast_preview_all(False)
    baked = set()
    for mat in mats:
        if _mat_uses_pointiness(mat):
            for ob in _users_of(mat):
                me = ob.data
                if me.name in baked or me.library is not None:
                    continue
                try:
                    bake_pointiness(me)
                    baked.add(me.name)
                except Exception as e:
                    print("XM_Studio: 凸起烘焙失败", ob.name, e)
    n = 0
    for mat in mats:
        if mat.library is None and convert_material_eevee(mat):
            n += 1
    return len(mats), len(baked)


def revert_scene_materials(scene):
    for mat in bpy.data.materials:
        if mat.library is None:
            revert_material_eevee(mat)


def ensure_eevee_materials(scene):
    """渲染前检查：还有没换掉的 Pointiness 才动手，已经转换过就直接跳过。"""
    todo = set()
    for ob in scene.objects:
        if ob.type != 'MESH':
            continue
        for sl in ob.material_slots:
            m = sl.material
            if m and m.node_tree and any(_pointiness_links(nt) for nt in _walk_trees(m.node_tree)):
                todo.add(m)
    for m in todo:
        for ob in _users_of(m):
            if ob.data.attributes.get(EV_POINT_ATTR) is None and ob.data.library is None:
                try:
                    bake_pointiness(ob.data)
                except Exception:
                    pass
        convert_material_eevee(m)


def set_output_png(scene):
    im = scene.render.image_settings
    _try_set(im, 'media_type', 'IMAGE')
    _try_set(im, 'file_format', 'PNG')


def set_output_video(scene):
    """MP4（H.264，高画质）。5.x 先把输出类型切到视频；4.x 直接选 FFMPEG。"""
    r = scene.render
    im = r.image_settings
    _try_set(im, 'media_type', 'VIDEO')
    if not _try_set(im, 'file_format', 'FFMPEG'):
        return False
    _try_set(im, 'color_mode', 'RGB')
    ff = r.ffmpeg
    _try_set(ff, 'format', 'MPEG4')
    _try_set(ff, 'codec', 'H264')
    _try_set(ff, 'constant_rate_factor', 'HIGH')
    _try_set(ff, 'ffmpeg_preset', 'GOOD')
    _try_set(ff, 'audio_codec', 'NONE')
    return True


ASPECTS = [
    ("1_1", "1:1 方图", 1, 1),
    ("3_4", "3:4 竖（小红书）", 3, 4),
    ("4_3", "4:3 横", 4, 3),
    ("9_16", "9:16 竖（手机全屏）", 9, 16),
    ("16_9", "16:9 横（视频/封面）", 16, 9),
    ("2_3", "2:3 竖", 2, 3),
    ("3_2", "3:2 横", 3, 2),
    ("4_5", "4:5 竖（ins 帖子）", 4, 5),   # 只能加在最后，老文件存的是序号
]


def apply_sampling(scene, p):
    """采样 / 噪点阈值 / 降噪：面板一改就同步到场景。"""
    cy = scene.cycles
    cy.samples = p.samples
    try:
        cy.use_adaptive_sampling = True
        cy.adaptive_threshold = p.noise_threshold
    except Exception:
        pass
    cy.use_denoising = p.denoise
    if p.denoise and p.hq_denoise:
        for attr, val in (('denoiser', 'OPENIMAGEDENOISE'),
                          ('denoising_input_passes', 'RGB_ALBEDO_NORMAL'),
                          ('denoising_prefilter', 'ACCURATE'),
                          ('denoising_quality', 'HIGH')):
            try:
                setattr(cy, attr, val)
            except Exception:
                pass


def apply_resolution(scene, p):
    w, h = next(((a, b) for k, _, a, b in ASPECTS if k == p.aspect), (1, 1))
    if w >= h:
        rx, ry = p.res, round(p.res * h / w)
    else:
        rx, ry = round(p.res * w / h), p.res
    scene.render.resolution_x = rx
    scene.render.resolution_y = ry


def apply_color_view(scene, p):
    if p.color_view == 'KEEP':
        return
    try:
        scene.view_settings.view_transform = p.color_view
    except Exception:
        pass


def force_follow_scene(scene):
    """保存图片时用和渲染窗口一模一样的色彩管理。"""
    try:
        scene.render.image_settings.color_management = 'FOLLOW_SCENE'
    except Exception:
        pass


def comp_nodes(scene):
    """拿到合成器节点树，兼容 4.x（scene.node_tree）和 5.x（compositing_node_group）。"""
    if hasattr(scene, "compositing_node_group"):
        ng = scene.compositing_node_group
        if ng is None:
            ng = bpy.data.node_groups.new("XM_Compositor", 'CompositorNodeTree')
            scene.compositing_node_group = ng
        has_out = any(getattr(i, "item_type", "") == 'SOCKET' and i.in_out == 'OUTPUT'
                      for i in ng.interface.items_tree)
        if not has_out:
            ng.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
        out = next((n for n in ng.nodes if n.type == 'GROUP_OUTPUT'), None)
        if out is None:
            out = ng.nodes.new('NodeGroupOutput')
            out.location = (600, 0)
        out_sock = out.inputs[0]
    else:
        scene.use_nodes = True
        ng = scene.node_tree
        out = next((n for n in ng.nodes if n.type == 'COMPOSITE'), None)
        if out is None:
            out = ng.nodes.new('CompositorNodeComposite')
            out.location = (600, 0)
        out_sock = out.inputs['Image']
    rl = next((n for n in ng.nodes if n.type == 'R_LAYERS'), None)
    if rl is None:
        rl = ng.nodes.new('CompositorNodeRLayers')
        rl.location = (-300, 0)
    return ng, rl, out_sock


def _set_input_or_attr(node, sock_name, attr_name, value):
    if sock_name in node.inputs:
        node.inputs[sock_name].default_value = value
    elif hasattr(node, attr_name):
        setattr(node, attr_name, value)


def _set_distort(node, v):
    for name in ('Distortion', 'Distort'):
        if name in node.inputs:
            node.inputs[name].default_value = v
            return


def _set_blur(node, px):
    # 5.x：Size 是向量输入（像素）；4.x：Size 是倍数，像素在 size_x / size_y 里
    if 'Size' in node.inputs and node.inputs['Size'].type == 'VECTOR':
        sk = node.inputs['Size']
        try:
            sk.default_value = (px, px)
        except Exception:
            sk.default_value = (px, px, 0.0)
    else:
        try:
            node.filter_type = 'GAUSS'
        except Exception:
            pass
        node.size_x = int(round(px))
        node.size_y = int(round(px))


def _cnode(N, *types):
    """4.x 合成器用 CompositorNodeXxx，5.x 有些节点改成了通用的 ShaderNodeXxx。"""
    for t in types:
        try:
            return N.new(t)
        except Exception:
            continue
    raise RuntimeError("没有节点类型：" + "/".join(types))


def _cmath(N, op, name, loc, v0=None, v1=None, clamp=False):
    n = _cnode(N, 'CompositorNodeMath', 'ShaderNodeMath')
    n.operation = op
    n.name = name
    n.location = loc
    n.use_clamp = clamp
    if v0 is not None:
        n.inputs[0].default_value = v0
    if v1 is not None:
        n.inputs[1].default_value = v1
    return n


def _vec_input(node, sock, attrs, val):
    if sock in node.inputs:
        sk = node.inputs[sock]
        try:
            sk.default_value = val
        except Exception:
            sk.default_value = (*val, 0.0)
    else:
        for a, v in zip(attrs, val):
            setattr(node, a, v)


def _ca_edge_mask(ng, sep, scene, p):
    """中间 0、边缘 1 的柔和椭圆遮罩。用 Alpha×0 当底图，保证遮罩和渲染图一样大。"""
    N, L = ng.nodes, ng.links.new
    zero = _cmath(N, 'MULTIPLY', "XM_CA_Zero", (0, -550), v1=0.0)
    L(sep.outputs['Alpha'], zero.inputs[0])
    el = N.new('CompositorNodeEllipseMask')
    el.name = "XM_CA_Ellipse"
    el.location = (200, -550)
    size = 0.2 + 0.8 * p.ca_center
    _vec_input(el, 'Position', ('x', 'y'), (0.5, 0.5))
    _vec_input(el, 'Size', ('mask_width', 'mask_height'), (size, size))
    el.inputs['Value'].default_value = 1.0
    L(zero.outputs[0], el.inputs['Mask'])
    r = scene.render
    long_px = max(r.resolution_x, r.resolution_y) * (r.resolution_percentage / 100.0)
    bl = N.new('CompositorNodeBlur')
    bl.name = "XM_CA_MaskBlur"
    bl.location = (400, -550)
    _set_blur(bl, long_px * 0.1)
    L(el.outputs['Mask'], bl.inputs['Image'])
    inv = _cmath(N, 'SUBTRACT', "XM_CA_MaskInv", (600, -550), v0=1.0, clamp=True)
    L(bl.outputs['Image'], inv.inputs[1])
    return inv.outputs[0]


def _remove_ca_nodes(ng):
    for n in list(ng.nodes):
        if n.name.startswith(("XM_CA_", "XM_Glow", "XM_Vig")) or n.name == "XM_Lens":
            ng.nodes.remove(n)


def apply_post(scene, p):
    """后期链：渲染层 -> 色散 -> 雾光 -> 暗角 -> 输出。
    哪一步出错就跳过哪一步，整条链出错就直连，保证不会黑屏。"""
    try:
        _apply_post(scene, p)
    except Exception as e:
        print("XM_Studio 后期出错，已自动关闭：", e)
        try:
            ng, rl, out_sock = comp_nodes(scene)
            _remove_ca_nodes(ng)
            ng.links.new(rl.outputs['Image'], out_sock)
        except Exception:
            pass


apply_ca = apply_post


def _apply_post(scene, p):
    try:
        ng, rl, out_sock = comp_nodes(scene)
    except Exception:
        return
    _remove_ca_nodes(ng)
    src = rl.outputs['Image']
    for fn, on in ((_post_ca, p.ca_enable), (_post_glow, p.glow_enable),
                   (_post_vig, p.vig_enable)):
        if not on:
            continue
        try:
            src = fn(scene, p, ng, rl, src)
        except Exception as e:
            print("XM_Studio 后期效果出错，已跳过：", fn.__name__, e)
    ng.links.new(src, out_sock)
    if src != rl.outputs['Image']:
        try:
            scene.render.use_compositing = True
        except Exception:
            pass


def _long_px(scene):
    r = scene.render
    return max(r.resolution_x, r.resolution_y) * (r.resolution_percentage / 100.0)


def _cmix(N, blend, name, loc):
    """颜色混合节点：4.x 是 CompositorNodeMixRGB，5.x 换成了通用的 ShaderNodeMix。
    返回 (节点, 系数, A, B, 输出)。"""
    try:
        n = N.new('CompositorNodeMixRGB')
        n.blend_type = blend
        n.name, n.location = name, loc
        return n, n.inputs[0], n.inputs[1], n.inputs[2], n.outputs[0]
    except Exception:
        n = N.new('ShaderNodeMix')
        n.data_type = 'RGBA'
        n.blend_type = blend
        n.name, n.location = name, loc
        return (n, _sock(n.inputs, 'Factor'), _sock(n.inputs, 'A', 'RGBA'),
                _sock(n.inputs, 'B', 'RGBA'), _sock(n.outputs, 'Result', 'RGBA'))


def _post_ca(scene, p, ng, rl, src_img):
    if p.ca_mode == 'LENS':
        # 镜头畸变节点的 Dispersion：按波长连续偏移，彩虹渐变色边。畸变设成 0，只要色散
        n = ng.nodes.new('CompositorNodeLensdist')
        n.name = "XM_Lens"
        n.location = (250, 0)
        _set_distort(n, 0.0)
        _set_input_or_attr(n, 'Dispersion', 'dispersion', min(1.0, p.ca_amount * 0.6))
        _set_input_or_attr(n, 'Jitter', 'use_jitter', p.ca_jitter)
        _set_input_or_attr(n, 'Fit', 'use_fit', True)
        ng.links.new(src_img, n.inputs['Image'])
        return n.outputs['Image']
    # 通道错位：红通道放大一点、绿通道放大一半、蓝通道不动，红蓝再轻微模糊
    N, L = ng.nodes, ng.links.new
    sep = N.new('CompositorNodeSeparateColor')
    sep.name = "XM_CA_Sep"
    sep.location = (0, 0)
    comb = N.new('CompositorNodeCombineColor')
    comb.name = "XM_CA_Comb"
    comb.location = (750, 0)
    L(src_img, sep.inputs['Image'])

    k = p.ca_amount * 0.15
    r = scene.render
    px = p.ca_soft * max(r.resolution_x, r.resolution_y) * (r.resolution_percentage / 100.0) * 0.0015
    mask = None
    if px > 0.05 and p.ca_edge_only:
        try:
            mask = _ca_edge_mask(ng, sep, scene, p)
        except Exception as e:
            print("XM_Studio 色散边缘遮罩失败，改为整张模糊：", e)
            mask = None
    for ch, f, y, blur_it in (('Red', 1.0 + 2 * k, 250, True),
                              ('Green', 1.0 + k, 0, False),
                              ('Blue', 1.0, -250, True)):
        src = sep.outputs[ch]
        if f != 1.0:
            sc = N.new('CompositorNodeScale')
            sc.name = "XM_CA_Scale" + ch
            sc.location = (250, y)
            try:
                sc.space = 'RELATIVE'
            except Exception:
                pass
            sc.inputs['X'].default_value = f
            sc.inputs['Y'].default_value = f
            L(src, sc.inputs['Image'])
            src = sc.outputs['Image']
        if blur_it and px > 0.05:
            bl = N.new('CompositorNodeBlur')
            bl.name = "XM_CA_Blur" + ch
            bl.location = (500, y)
            _set_blur(bl, px)
            L(src, bl.inputs['Image'])
            if mask is not None:
                # 清晰 + (模糊 - 清晰) × 遮罩：中间保持锐利，只有边缘变柔
                d = _cmath(N, 'SUBTRACT', "XM_CA_D" + ch, (650, y + 60))
                L(bl.outputs['Image'], d.inputs[0])
                L(src, d.inputs[1])
                mm = _cmath(N, 'MULTIPLY', "XM_CA_M" + ch, (650, y - 60))
                L(d.outputs[0], mm.inputs[0])
                L(mask, mm.inputs[1])
                ad = _cmath(N, 'ADD', "XM_CA_A" + ch, (700, y))
                L(src, ad.inputs[0])
                L(mm.outputs[0], ad.inputs[1])
                src = ad.outputs[0]
            else:
                src = bl.outputs['Image']
        L(src, comb.inputs[ch])
    L(sep.outputs['Alpha'], comb.inputs['Alpha'])
    L(sep.outputs['Alpha'], comb.inputs['Alpha'])
    return comb.outputs['Image']


def _post_glow(scene, p, ng, rl, src):
    """雾光：只有比门槛亮的高光会晕开。"""
    g = ng.nodes.new('CompositorNodeGlare')
    g.name = "XM_Glow"
    g.location = (1000, 0)
    if 'Type' in g.inputs:
        g.inputs['Type'].default_value = 'Fog Glow'
        g.inputs['Quality'].default_value = 'High'
        g.inputs['Threshold'].default_value = p.glow_threshold
        g.inputs['Strength'].default_value = p.glow_amount
        g.inputs['Size'].default_value = p.glow_size
    else:
        g.glare_type = 'FOG_GLOW'
        g.quality = 'HIGH'
        g.threshold = p.glow_threshold
        g.mix = -1.0 + p.glow_amount
        g.size = int(round(6 + 3 * p.glow_size))
    ng.links.new(src, g.inputs['Image'])
    return g.outputs['Image']


def _post_vig(scene, p, ng, rl, src):
    """暗角：椭圆遮罩大幅模糊，四周按强度压暗。"""
    N, L = ng.nodes, ng.links.new
    zero = _cmath(N, 'MULTIPLY', "XM_VigZero", (1000, -400), v1=0.0)
    L(rl.outputs['Alpha'], zero.inputs[0])
    el = N.new('CompositorNodeEllipseMask')
    el.name = "XM_VigEllipse"
    el.location = (1150, -400)
    size = 1.3 - 0.6 * p.vig_size
    _vec_input(el, 'Position', ('x', 'y'), (0.5, 0.5))
    _vec_input(el, 'Size', ('mask_width', 'mask_height'), (size, size))
    el.inputs['Value'].default_value = 1.0
    L(zero.outputs[0], el.inputs['Mask'])
    bl = N.new('CompositorNodeBlur')
    bl.name = "XM_VigBlur"
    bl.location = (1300, -400)
    _set_blur(bl, min(2000.0, _long_px(scene) * (0.08 + 0.25 * p.vig_soft)))
    L(el.outputs['Mask'], bl.inputs['Image'])
    inv = _cmath(N, 'SUBTRACT', "XM_VigInv", (1450, -400), v0=1.0, clamp=True)
    L(bl.outputs['Image'], inv.inputs[1])
    f = _cmath(N, 'MULTIPLY_ADD', "XM_VigFac", (1600, -400), v1=-p.vig_amount)
    f.inputs[2].default_value = 1.0
    L(inv.outputs[0], f.inputs[0])
    _, fac, a, b, out = _cmix(N, 'MULTIPLY', "XM_VigMix", (1750, 0))
    fac.default_value = 1.0
    L(src, a)
    L(f.outputs[0], b)
    return out


def out_dir(p):
    d = p.out_dir
    if d.startswith("//") and not bpy.data.filepath:
        d = os.path.join(os.path.expanduser("~"), "Desktop", "xm_renders")
    d = bpy.path.abspath(d)
    os.makedirs(d, exist_ok=True)
    return d


def do_setup(context, meshes):
    scene = context.scene
    p = scene.xm_props
    meshes = [o for o in meshes if o.type == 'MESH']
    if not meshes:
        return False, "没有找到网格模型"

    context.view_layer.update()
    mn, mx = world_bounds(meshes)
    center = (mn + mx) / 2
    radius = max((mx - mn).length / 2, 1e-4)

    clear_studio()
    coll = get_collection(context)

    # 平滑着色
    for ob in meshes:
        me = ob.data
        try:
            me.shade_smooth()
        except Exception:
            for poly in me.polygons:
                poly.use_smooth = True

    # 中心 rig（相机和灯都挂在它下面，转它就能换角度 / 做转台）
    rig = bpy.data.objects.new(RIG_NAME, None)
    coll.objects.link(rig)
    rig.empty_display_type = 'SPHERE'
    rig.empty_display_size = radius * 0.15
    rig.location = center
    d = radius * 4.0
    rig["xm_radius"] = radius
    rig["xm_d"] = d
    rig["xm_meshes"] = [o.name for o in meshes]
    assign_material(meshes, p)
    rig["xm_floor"] = mn.z - center.z

    # 灯光
    for name, az, el, factor, size, color in LIGHT_SPECS:
        ld = bpy.data.lights.new(name, 'AREA')
        ld.size = radius * size
        ld.color = color
        ob = bpy.data.objects.new(name, ld)
        coll.objects.link(ob)
        ob.parent = rig
        ob.location = sph(az, el, d)
        ob["xm_factor"] = factor
        c = ob.constraints.new('TRACK_TO')
        c.target = rig
        c.track_axis = 'TRACK_NEGATIVE_Z'
        c.up_axis = 'UP_Y'
    apply_light_power(p)

    # 相机
    cd = bpy.data.cameras.new("XM_Cam")
    cd.lens = 85
    cd.clip_start = radius * 0.01
    cd.clip_end = radius * 200
    cam = bpy.data.objects.new("XM_Cam", cd)
    coll.objects.link(cam)
    cam.parent = rig
    c = cam.constraints.new('TRACK_TO')
    c.target = rig
    c.track_axis = 'TRACK_NEGATIVE_Z'
    c.up_axis = 'UP_Y'
    scene.camera = cam

    if not p.get("xm_hdri_init"):
        try:
            p.hdri_file = "studio.exr"
        except Exception:
            pass
        p["xm_hdri_init"] = 1
    apply_world(scene, p)
    apply_render_settings(scene, p)
    if not p.get("xm_ang_init"):
        p.a_back.render = False
        p["xm_ang_init"] = 1
    set_view_angle(scene, 'FRONT')
    update_backdrop(context)

    # 视图切到相机
    try:
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                area.spaces.active.region_3d.view_perspective = 'CAMERA'
    except Exception:
        pass
    return True, "打光完成！按 F12 渲染当前角度"


# ---------------------------------------------------------------- 像素界面
# 图标全部在这里用代码画出来，直接写进 Blender 的预览图标，插件不需要额外的图片文件。

UI_STYLES = [
    ('BLENDER', "Blender 原版", "用 Blender 自带图标"),
    ('EVA', "EVA 警告", "黑底橙色，警示条纹"),
    ('CANDY', "软糖", "紫底粉色和薄荷绿"),
    ('GB', "Game Boy", "四色绿，复古掌机"),
]
PX_STYLE = {
    'EVA': dict(main='#ff6a00', acc='#1a1a1a', outline='#000000', bg='#000000', text='#ff6a00',
                shadow='#5a1e00', stripe=('#ff6a00', '#000000'), sub='#39ff14', gb=False),
    'CANDY': dict(main='#ff8fc0', acc='#fff0f7', outline='#1a1424', bg='#3d2f5c', text='#ffd6ea',
                  shadow='#ff5fa2', stripe=('#8ff0d0', '#3d2f5c'), sub='#8ff0d0', gb=False),
    'GB': dict(main='#a9bd8c', acc='#3a4733', outline='#6f8650', bg='#3a4733', text='#a9bd8c',
               shadow='#161c16', stripe=('#6f8650', '#3a4733'), sub='#a9bd8c', gb=True),
}
_BAYER = [[0, 2], [3, 1]]
_VEIN = {(3, 9), (4, 9), (5, 8), (6, 8), (7, 9), (8, 10), (9, 10), (10, 9), (11, 8), (12, 8),
         (8, 11), (8, 12), (9, 13), (6, 5), (7, 6), (7, 7)}
_PX_MATS = {
    'CLAY': (['#3b4250', '#5d6778', '#8590a3', '#b4bdcc'], False, None, None),
    'MARBLE': (['#8a8274', '#b9b2a3', '#ddd7ca', '#f4f1ea'], True, 'vein', '#5e5446'),
    'PRIMER': (['#2a2a2d', '#3e3e42', '#55555a', '#6c6c72'], False, 'speck', '#828288'),
    'REDWAX': (['#4a0a06', '#7d140b', '#b22a16', '#e0583a'], True, None, None),
    'BRONZE': (['#3d2410', '#6b4220', '#a5723a', '#e3b46c'], True, 'patina', '#3f8a6c'),
    'FOSSIL': (['#5a4630', '#8a7050', '#b49b74', '#d8c6a0'], False, 'crack', '#3e2f1f'),
    'OBSIDIAN': (['#07070b', '#141420', '#24243a', '#3e3e62'], True, None, None),
    'PORCELAIN': (['#9aa4b0', '#cdd5de', '#e9eef3', '#ffffff'], True, 'blue', '#3a62b8'),
    'JADE': (['#0d3b22', '#1c6b3e', '#33a160', '#7fe0a0'], True, 'cloud', '#a8f0c4'),
    'TEXTURE': (['#3a2f2a', '#6a4f3e', '#a07a5a', '#d8b48a'], False, 'checker', None),
}
_PX_FONT = {
    'X': ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    'M': ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    'S': ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    'T': ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    'U': ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    'D': ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    'I': ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    'O': ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
}
_GB4 = ['#161c16', '#3a4733', '#6f8650', '#a9bd8c']
_PCOLL = {}


def _hx(c):
    c = c.lstrip('#')
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (255,)


def _grid(w, h, fill=(0, 0, 0, 0)):
    return [[fill] * w for _ in range(h)]


def _px_sphere(key, outline):
    tones_h, spec, feat, fc = _PX_MATS[key]
    tones = [_hx(c) for c in tones_h]
    g = _grid(16, 16)
    cx = cy = 7.5
    r = 6.6
    lx, ly, lz = -0.55, -0.6, 0.58
    ins = [[(x - cx) ** 2 + (y - cy) ** 2 <= r * r for x in range(16)] for y in range(16)]
    for y in range(16):
        for x in range(16):
            if not ins[y][x]:
                continue
            nx, ny = (x - cx) / r, (y - cy) / r
            nz = math.sqrt(max(0.0, 1 - nx * nx - ny * ny))
            d = max(0.0, nx * lx + ny * ly + nz * lz)
            idx = max(0, min(3, int(d * 3.0 + _BAYER[y % 2][x % 2] / 4.0 - 0.2)))
            col = tones[idx]
            if feat == 'vein' and (x, y) in _VEIN:
                col = _hx(fc)
            elif feat == 'speck' and (x * 7 + y * 13) % 11 == 0:
                col = _hx(fc)
            elif feat == 'patina' and x + y > 15 and ((x * 7 + y * 11) ^ (x * y)) % 5 < 3:
                col = _hx(fc) if idx <= 1 else _hx('#5fb894')
            elif feat == 'crack' and ((x == y - 2 and 5 < x < 11) or (y == 9 and 8 < x < 13)
                                      or (x == 4 and 6 < y < 10)):
                col = _hx(fc)
            elif feat == 'blue' and y in (8, 9) and 3 < x < 13 and (x + y) % 2 == 0:
                col = _hx(fc)
            elif feat == 'cloud' and idx >= 2 and (x * 5 + y * 3) % 7 == 0:
                col = _hx(fc)
            elif feat == 'checker':
                base = _hx('#d8b48a') if ((x - 1) // 4 + (y - 1) // 4) % 2 == 0 else _hx('#4f7fc0')
                k = (0.45, 0.65, 0.85, 1.0)[idx]
                col = tuple(int(c * k) for c in base[:3]) + (255,)
            g[y][x] = col
    for y in range(16):
        for x in range(16):
            if not ins[y][x] and any(0 <= x + dx < 16 and 0 <= y + dy < 16 and ins[y + dy][x + dx]
                                     for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                g[y][x] = outline
    if spec:
        for x, y in ((5, 4), (4, 5), (5, 5)):
            g[y][x] = (255, 255, 255, 255)
    return g


def _px_none(col):
    g = _grid(16, 16)
    for i in range(3, 13):
        for o in (0, 1):
            for x, y in ((i + o - 1, i), (15 - i - o, i)):
                if 0 <= x < 16:
                    g[y][x] = col
    return g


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


def _px_badge(st):
    """48×48 方形徽章：上下警示条纹 + 大字 XM + 小字 STUDIO。"""
    n = 48
    g = _grid(n, n, _hx(st['bg']))
    a, b = _hx(st['stripe'][0]), _hx(st['stripe'][1])
    for y in list(range(0, 5)) + list(range(n - 5, n)):
        for x in range(n):
            g[y][x] = a if ((x + y) // 4) % 2 == 0 else b
    _px_text(g, (n - 33) // 2, 9, "XM", _hx(st['text']), 3, _hx(st['shadow']))
    _px_text(g, (n - 35) // 2, 35, "STUDIO", _hx(st['sub']), 1)
    return g


def _to_gb(g):
    pal = [_hx(c) for c in _GB4]
    out = []
    for row in g:
        nr = []
        for c in row:
            if c[3] == 0:
                nr.append(c)
            else:
                lum = (0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]) / 255
                nr.append(pal[min(3, int(lum * 4.0))])
        out.append(nr)
    return out


def _flat(g, s):
    """网格 -> Blender 像素（从最下面一行开始），每个像素放大 s 倍。"""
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
    return pr


def _px_build(style):
    import bpy.utils.previews
    pc = bpy.utils.previews.new()
    if style not in PX_STYLE:
        # Blender 原版主题：只做材质小球，描边用黑色
        for k in _PX_MATS:
            _px_store(pc, "mat_" + k, _px_sphere(k, _hx('#000000')), 2, 4)
        _px_store(pc, "mat_NONE", _px_none(_hx('#c8c8c8')), 2, 4)
        _PCOLL[style] = pc
        return
    st = PX_STYLE[style]
    fix = _to_gb if st['gb'] else (lambda g: g)
    ol, main, acc = _hx(st['outline']), _hx(st['main']), _hx(st['acc'])
    for k in _PX_MATS:
        _px_store(pc, "mat_" + k, fix(_px_sphere(k, ol)), 2, 4)
    _px_store(pc, "mat_NONE", fix(_px_none(main)), 2, 4)
    _px_store(pc, "badge", fix(_px_badge(st)), 1, 3)
    _PCOLL[style] = pc


def ui_style():
    try:
        return bpy.context.preferences.addons[__name__].preferences.ui_style
    except Exception:
        return 'BLENDER'


def px_icon(name):
    """当前风格下这个图标的 icon_value。材质小球任何风格都有；徽章只在像素风格下有；没生成出来就返回 0。"""
    style = ui_style()
    if style not in PX_STYLE and not name.startswith("mat_"):
        return 0
    try:
        if style not in _PCOLL:
            _px_build(style)
        pr = _PCOLL[style].get(name)
        return pr.icon_id if pr else 0
    except Exception as e:
        print("XM_Studio 像素图标生成失败：", e)
        return 0


def px_free():
    import bpy.utils.previews
    for pc in _PCOLL.values():
        try:
            bpy.utils.previews.remove(pc)
        except Exception:
            pass
    _PCOLL.clear()


def head_icon(layout, key, fallback):
    """面板标题一律用 Blender 原生图标：矢量的，缩放后也清楚，大家也认得"""
    layout.label(icon=fallback)


# ---------------------------------------------------------------- 界面配色（改 Blender 主题）
# 切到某个风格时整个 Blender 的按钮、滑条、面板一起换色；切回 Blender 原版时原样恢复。

_THEME_PAL = {
    'EVA': dict(region='#101010', panel='#161616', sub='#121212', header='#1d1d1d', poutline='#3a2410',
                title='#ff8a2a', ptext='#d8d8d8', btn='#262626', sel='#ff6a00', outline='#3d2a1a',
                text='#dcdcdc', text_sel='#000000', item='#ff6a00', field='#1c1c1c', tab='#1a1a1a',
                fill='#8f3b00'),
    'CANDY': dict(region='#241d30', panel='#2d2440', sub='#282038', header='#3a2f52', poutline='#5a4a7a',
                  title='#ffb3d6', ptext='#ece4ff', btn='#44385f', sel='#ff8fc0', outline='#5a4a7a',
                  text='#f0e8ff', text_sel='#2a1f3a', item='#8ff0d0', field='#352a4a', tab='#2d2440',
                  fill='#9a4f7a'),
    'GB': dict(region='#1b221b', panel='#202a20', sub='#1c241c', header='#2a352a', poutline='#344234',
               title='#a9bd8c', ptext='#b9c6a8', btn='#2f3b2f', sel='#7b9157', outline='#1a211a',
               text='#bccab0', text_sel='#141a14', item='#a9bd8c', field='#252f25', tab='#202a20',
               fill='#3f5230'),
}


def _theme_targets():
    T = []
    W = lambda w: "user_interface." + w
    gen = dict(inner='btn', inner_sel='sel', outline='outline', text='text', text_sel='text_sel', item='item')
    for w in ('wcol_regular', 'wcol_tool', 'wcol_toggle', 'wcol_radio', 'wcol_menu', 'wcol_toolbar_item'):
        T += [(W(w), a, k) for a, k in gen.items()]
    for w in ('wcol_num', 'wcol_numslider', 'wcol_text'):
        T += [(W(w), a, k) for a, k in dict(inner='field', inner_sel='btn', outline='outline',
                                             item='fill' if w == 'wcol_numslider' else 'sel',
                                             text='text', text_sel='text').items()]
    T += [(W('wcol_option'), a, k) for a, k in dict(inner='field', inner_sel='sel', outline='outline',
                                                    item='text_sel', text='text', text_sel='text').items()]
    T += [(W('wcol_box'), 'inner', 'sub'), (W('wcol_box'), 'outline', 'poutline')]
    T += [(W('wcol_menu_back'), a, k) for a, k in dict(inner='panel', outline='outline', text='text').items()]
    for w in ('wcol_menu_item', 'wcol_pulldown', 'wcol_list_item'):
        T += [(W(w), a, k) for a, k in dict(inner_sel='sel', text='text', text_sel='text_sel').items()]
    T += [(W('wcol_tab'), a, k) for a, k in dict(inner='tab', inner_sel='panel', outline='outline',
                                                 text='text', text_sel='title').items()]
    for w in ('wcol_regular', 'wcol_tool', 'wcol_toggle', 'wcol_radio', 'wcol_menu', 'wcol_num',
              'wcol_numslider', 'wcol_text', 'wcol_option', 'wcol_tab'):
        T.append((W(w), 'show_shaded', None))
    # 5.x：面板颜色全局一套
    T += [('user_interface', a, k) for a, k in dict(panel_header='header', panel_back='panel',
                                                    panel_sub_back='sub', panel_outline='poutline',
                                                    panel_title='title', panel_text='ptext').items()]
    T += [('regions.sidebars', 'back', 'region'), ('regions.sidebars', 'tab_back', 'region')]
    # 4.x：每个编辑器各自的面板颜色
    for sp in ('view_3d.space', 'properties.space'):
        T += [(sp + '.panelcolors', a, k) for a, k in dict(header='header', back='panel',
                                                           sub_back='sub', outline='poutline').items()]
        T.append((sp, 'button', 'region'))
    return T


def _resolve(root, path):
    o = root
    for part in path.split('.'):
        o = getattr(o, part, None)
        if o is None:
            return None
    return o


def _theme():
    return bpy.context.preferences.themes[0]


def _capture_theme():
    th = _theme()
    out = {}
    for path, attr, _ in _theme_targets():
        o = _resolve(th, path)
        if o is None or not hasattr(o, attr):
            continue
        v = getattr(o, attr)
        out[path + "|" + attr] = list(v) if hasattr(v, '__len__') else v
    return out


def _set_theme_value(o, attr, val):
    try:
        setattr(o, attr, val)
    except Exception:
        pass


def apply_ui_theme(style, prefs):
    import json
    th = _theme()
    if style not in _THEME_PAL:
        restore_ui_theme(prefs)
        return
    if not prefs.theme_backup:
        prefs.theme_backup = json.dumps(_capture_theme())
    pal = _THEME_PAL[style]
    for path, attr, key in _theme_targets():
        o = _resolve(th, path)
        if o is None or not hasattr(o, attr):
            continue
        if key is None:
            _set_theme_value(o, attr, False)
            continue
        cur = getattr(o, attr)
        c = _hx(pal[key])
        rgb = [c[0] / 255.0, c[1] / 255.0, c[2] / 255.0]
        if len(cur) == 4:
            rgb.append(cur[3] if cur[3] < 0.999 else 1.0)
        _set_theme_value(o, attr, rgb[:len(cur)])


def restore_ui_theme(prefs):
    import json
    th = _theme()
    if prefs.theme_backup:
        try:
            data = json.loads(prefs.theme_backup)
        except Exception:
            data = None
        if data:
            for key, val in data.items():
                path, attr = key.split("|")
                o = _resolve(th, path)
                if o is not None and hasattr(o, attr):
                    _set_theme_value(o, attr, val)
            prefs.theme_backup = ""
            return
    # 备份丢了：退回 Blender 默认主题
    try:
        bpy.ops.preferences.reset_default_theme()
    except Exception as e:
        print("XM_Studio 恢复主题失败：", e)


def _upd_ui_style(self, context):
    apply_ui_theme(self.ui_style, self)
    for win in context.window_manager.windows:
        for area in win.screen.areas:
            area.tag_redraw()


class XM_Prefs(bpy.types.AddonPreferences):
    bl_idname = __name__
    ui_style: EnumProperty(name="界面风格", items=UI_STYLES, default='BLENDER', update=_upd_ui_style,
                           description="图标和整个 Blender 的界面颜色一起换；切回 Blender 原版会恢复原来的颜色")
    theme_backup: StringProperty(default="", options={'HIDDEN'})

    def draw(self, context):
        self.layout.prop(self, "ui_style")
        self.layout.label(text="换风格会改整个 Blender 的界面颜色；停用插件前先切回 Blender 原版", icon='INFO')


class XM_OT_set_mat(bpy.types.Operator):
    """切换材质"""
    bl_idname = "xm.set_mat"
    bl_label = "切换材质"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}
    style: StringProperty()

    @classmethod
    def description(cls, context, props):
        return next((d for k, _, d, _ in MAT_ITEMS if k == props.style), "")

    def execute(self, context):
        context.scene.xm_props.mat_style = self.style
        return {'FINISHED'}


# ---------------------------------------------------------------- 属性

def _upd_clay(self, context):
    apply_clay_values(self)


def _upd_surf(self, context):
    if _SUSPEND[0]:
        return
    apply_surface(context.scene.xm_props)


def _upd_mat_style(self, context):
    meshes = studio_meshes()
    if not meshes:
        # 模型改过名/重新导入过：退回到当前选中的模型，并记住它们
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        rig = get_rig()
        if rig is not None and meshes:
            rig["xm_meshes"] = [o.name for o in meshes]
    assign_material(meshes, self)


def _upd_vcol(self, context):
    if self.mat_style == 'CLAY':
        apply_clay_values(self)
    elif self.mat_style in PRESETS:
        apply_surface(self)


def _upd_tex(self, context):
    if self.mat_style == 'TEXTURE':
        assign_material(studio_meshes(), self)


def _upd_light(self, context):
    apply_light_power(self)


def _upd_light_item(self, context):
    if _SUSPEND[0]:
        return
    apply_lights(context.scene.xm_props)


def _upd_world(self, context):
    apply_world(context.scene, self)


def _upd_expo(self, context):
    context.scene.view_settings.exposure = self.exposure


def _upd_cam(self, context):
    apply_view(context.scene)


class XM_Light(bpy.types.PropertyGroup):
    inited: BoolProperty(default=False)
    enabled: BoolProperty(name="开启", default=True, update=_upd_light_item)
    power: FloatProperty(name="强度", min=0.0, soft_max=4.0, default=1.0, update=_upd_light_item,
                         description="这盏灯自己的亮度倍数，最终亮度 = 这个 × 总强度")
    color: FloatVectorProperty(name="颜色", subtype='COLOR', size=3, min=0.0, max=1.0,
                               default=(1.0, 1.0, 1.0), update=_upd_light_item)
    az: FloatProperty(name="水平角度", soft_min=-180.0, soft_max=180.0, default=0.0,
                      update=_upd_light_item, description="0 = 相机方向，正数往右，±180 = 模型背后")
    el: FloatProperty(name="高度角度", min=-89.0, max=89.0, default=30.0, update=_upd_light_item,
                      description="0 = 跟模型中心一样高，正数从上往下打")
    size: FloatProperty(name="柔和度", min=0.01, soft_max=5.0, default=1.0, update=_upd_light_item,
                        description="灯的大小（按模型尺寸算），越大阴影越软")
    dist: FloatProperty(name="距离", min=0.3, soft_max=3.0, default=1.0, update=_upd_light_item,
                        description="1 = 默认距离。亮度会自动补偿，拉远光更硬、拉近光更软")


class XM_Angle(bpy.types.PropertyGroup):
    elev: FloatProperty(name="相机俯仰", min=-60.0, max=80.0, default=8.0, update=_upd_cam)
    margin: FloatProperty(name="取景远近", min=0.2, max=3.0, default=0.9,
                          description="小于 1 更近、大于 1 更远", update=_upd_cam)
    turn: FloatProperty(name="水平微调(°)", soft_min=-60.0, soft_max=60.0, default=0.0,
                        update=_upd_cam)
    lens: FloatProperty(name="焦距(mm)", min=10.0, max=300.0, default=85.0, update=_upd_cam)
    render: BoolProperty(name="批量渲染时包含", default=True)


def _upd_fast(self, context):
    apply_fast_preview_all(self.fast_preview)


def _upd_sampling(self, context):
    apply_sampling(context.scene, self)


def _upd_ev_quality(self, context):
    sc = context.scene
    if self.use_eevee and is_eevee(sc):
        n = next((v for k, _, _, v in EEVEE_QUALITY if k == self.ev_quality), 64)
        _try_set(sc.eevee, 'taa_render_samples', n)


_INS_SYNC = [False]


def _upd_ins_format(self, context):
    """点 ins 比例时，上面的「画面比例 / 长边像素」马上跟着变，相机也马上重新取景。"""
    if _INS_SYNC[0]:
        return
    f = next((f for f in INS_FORMATS if f[0] == self.ins_format), None)
    if f is None:
        return
    _INS_SYNC[0] = True
    try:
        self.aspect = f[3]
        self.res = f[4]
    finally:
        _INS_SYNC[0] = False
    _upd_res(self, context)


def _sync_ins_from_aspect(p):
    """反过来：上面手动选了 9:16 / 4:5 / 1:1，下面的 ins 按钮也跟着亮。"""
    if _INS_SYNC[0]:
        return
    k = next((f[0] for f in INS_FORMATS if f[3] == p.aspect), None)
    if k and p.ins_format != k:
        _INS_SYNC[0] = True
        try:
            p.ins_format = k
        finally:
            _INS_SYNC[0] = False


def _upd_res(self, context):
    _sync_ins_from_aspect(self)
    apply_resolution(context.scene, self)
    place_camera(context.scene)
    if self.ca_enable or self.glow_enable or self.vig_enable:
        apply_post(context.scene, self)


def _upd_backdrop(self, context):
    update_backdrop(context)


def _upd_bd_color(self, context):
    apply_backdrop_mat(self)


def _upd_color(self, context):
    apply_color_view(context.scene, self)


def _upd_ca(self, context):
    apply_ca(context.scene, self)


def _upd_transparent(self, context):
    context.scene.render.film_transparent = self.transparent


def _col(name, default):
    return FloatVectorProperty(name=name, subtype='COLOR', size=3, min=0.0, max=1.0,
                               default=default, update=_upd_surf)


def _fac(name, default, desc=""):
    return FloatProperty(name=name, min=0.0, max=1.0, default=default, subtype='FACTOR',
                         description=desc, update=_upd_surf)


def _tile(name, desc):
    return FloatProperty(name=name, min=0.05, soft_max=10.0, default=1.0,
                         description=desc, update=_upd_surf)


class XM_Mat(bpy.types.PropertyGroup):
    inited: BoolProperty(default=False)
    base: _col("颜色", (0.7, 0.65, 0.56))
    cav_color: _col("凹处颜色", (0.38, 0.26, 0.15))
    edge_color: _col("边缘颜色", (0.82, 0.78, 0.7))
    cav: _fac("凹处", 0.5, "凹进去的地方的颜色多少（脏迹/铜锈/泥土）")
    cav_sharp: _fac("边缘锐度", 0.0, "凹处颜色的边界：0 = 柔和渐变，1 = 硬边、碎块感")
    edge: _fac("边缘", 0.4, "凸起边缘的变化（磨损/磨亮）")
    vein: _fac("纹路", 0.3, "石纹或裂纹")
    bump: _fac("凹凸强度", 0.3, "表面细小起伏和坑点的深浅")
    sss: _fac("透光感", 0.0, "越大越透，渲染也越慢")
    sss_depth: FloatProperty(name="透光深度", min=0.1, soft_max=8.0, default=1.0, update=_upd_surf,
                             description="光能钻进模型多深。越大薄的地方越透，但颜色也会越淡")
    rough: _fac("粗糙度", 0.45)
    scale: _tile("整体平铺", "所有纹理一起变密/变疏")
    vein_scale: _tile("纹路平铺", "越大纹路越密")
    dirt_scale: _tile("斑块平铺", "越大斑块越碎")
    bump_scale: _tile("凹凸平铺", "越大起伏越细")
    pit_scale: _tile("坑点平铺", "越大坑点越小越密")


class XM_Props(bpy.types.PropertyGroup):
    apply_clay: BoolProperty(name="自动上黏土材质", default=True)
    use_vcol: BoolProperty(name="Polypaint 顶点色", default=False, update=_upd_vcol,
                           description="用模型自带的顶点色（ZBrush Polypaint）当底色，凹处/磨损照样叠在上面")
    fast_sss: BoolProperty(name="快速透光", default=False, update=_upd_surf,
                           description="透光改用 Christensen-Burley 算法，红蜡/玉石/白瓷渲染快很多，细节稍微软一点")
    vcol_sat: FloatProperty(name="饱和度", min=0.0, soft_max=3.0, default=1.0, update=_upd_vcol,
                            description="1 = 原样，越大颜色越浓。只影响渲染，不改 Polypaint 本身")
    vcol_val: FloatProperty(name="明暗", min=0.0, soft_max=2.0, default=1.0, update=_upd_vcol,
                            description="1 = 原样，小于 1 变暗")
    tex_dir: StringProperty(name="贴图文件夹", subtype='DIR_PATH', default="", update=_upd_tex,
                            description="Substance Painter 导出贴图的文件夹，按材质名自动对上 Texture Set")
    fast_preview: BoolProperty(name="快速预览", default=False, update=_upd_fast,
                               description="调参数时关掉凹处/凸起检测，视窗不卡。F12 和批量渲染会自动用完整效果")
    mat_style: EnumProperty(name="材质", default='CLAY', update=_upd_mat_style,
                            items=[(k, n, d, ic, MAT_IDS[k]) for k, n, d, ic in MAT_ITEMS])
    m_marble: PointerProperty(type=XM_Mat)
    m_primer: PointerProperty(type=XM_Mat)
    m_redwax: PointerProperty(type=XM_Mat)
    m_bronze: PointerProperty(type=XM_Mat)
    m_fossil: PointerProperty(type=XM_Mat)
    m_obsidian: PointerProperty(type=XM_Mat)
    m_porcelain: PointerProperty(type=XM_Mat)
    m_jade: PointerProperty(type=XM_Mat)
    clay_color: FloatVectorProperty(name="材质颜色", subtype='COLOR', size=3,
                                    min=0.0, max=1.0, default=(0.42, 0.45, 0.50),
                                    update=_upd_clay)
    roughness: FloatProperty(name="粗糙度", min=0.0, max=1.0, default=0.45, update=_upd_clay)
    cur_light: EnumProperty(name="当前灯", default='KEY',
                            items=[(k, n, "") for k, n, _ in LIGHT_UI])
    l_key: PointerProperty(type=XM_Light)
    l_fill: PointerProperty(type=XM_Light)
    l_rima: PointerProperty(type=XM_Light)
    l_rimb: PointerProperty(type=XM_Light)
    light_power: FloatProperty(name="总强度", min=0.0, soft_max=300.0, default=15.0,
                               update=_upd_light)
    exposure: FloatProperty(name="曝光", soft_min=-5.0, soft_max=5.0, default=0.0,
                            update=_upd_expo)
    bg_color: FloatVectorProperty(name="背景颜色", subtype='COLOR', size=3,
                                  min=0.0, max=1.0, default=(0.02, 0.02, 0.022),
                                  update=_upd_world)
    transparent: BoolProperty(name="透明背景", default=False, update=_upd_transparent)
    color_view: EnumProperty(name="色彩", default='AgX', update=_upd_color, items=[
        ('AgX', "AgX（推荐）", ""),
        ('Standard', "Standard", ""),
        ('Filmic', "Filmic", ""),
        ('KEEP', "不改动（用场景原来的）", ""),
    ])
    use_hdri: BoolProperty(name="HDRI 环境光", default=True, update=_upd_world)
    hdri_file: EnumProperty(name="HDRI", items=hdri_items, update=_upd_world)
    hdri_custom: StringProperty(name="自定义 HDRI", subtype='FILE_PATH', default="",
                                description="留空就用 Blender 自带的；填了就用你自己的 .hdr/.exr",
                                update=_upd_world)
    hdri_strength: FloatProperty(name="HDRI 强度", min=0.0, soft_max=5.0, default=0.6,
                                 update=_upd_world)
    hdri_rotation: FloatProperty(name="HDRI 旋转(°)", default=0.0, update=_upd_world)
    bd_enable: BoolProperty(name="背景板", default=False, update=_upd_backdrop)
    bd_color: FloatVectorProperty(name="背景板颜色", subtype='COLOR', size=3,
                                  min=0.0, max=1.0, default=(0.06, 0.06, 0.065),
                                  update=_upd_bd_color)
    bd_width: FloatProperty(name="宽度", min=1.0, soft_max=40.0, default=14.0,
                            description="以模型大小为单位", update=_upd_backdrop)
    bd_depth: FloatProperty(name="地面往前延伸", min=0.0, soft_max=30.0, default=7.0,
                            update=_upd_backdrop)
    bd_back: FloatProperty(name="后墙距离", min=0.5, soft_max=30.0, default=6.0,
                           update=_upd_backdrop)
    bd_height: FloatProperty(name="高度", min=0.5, soft_max=40.0, default=8.0,
                             update=_upd_backdrop)
    bd_bevel: FloatProperty(name="倒角宽度", min=0.0, soft_max=20.0, default=3.0,
                            update=_upd_backdrop)
    bd_segments: IntProperty(name="倒角段数", min=1, max=128, default=24,
                             update=_upd_backdrop)
    bd_floor: FloatProperty(name="地面高度", soft_min=-5.0, soft_max=5.0, default=0.0,
                            description="0 = 贴着模型最低点；负数往下", update=_upd_backdrop)
    cur_angle: EnumProperty(name="当前角度", items=[(k, n, "") for k, n, _ in ANGLES],
                            default="FRONT")
    a_front: PointerProperty(type=XM_Angle)
    a_q_a: PointerProperty(type=XM_Angle)
    a_side_a: PointerProperty(type=XM_Angle)
    a_q_b: PointerProperty(type=XM_Angle)
    a_side_b: PointerProperty(type=XM_Angle)
    a_back: PointerProperty(type=XM_Angle)
    dof_enable: BoolProperty(name="景深", default=False, update=_upd_cam)
    dof_fstop: FloatProperty(name="光圈 F 值", min=0.1, soft_max=32.0, default=4.0,
                             description="越小越虚。按拍一个 20cm 手办来换算", update=_upd_cam)
    dof_offset: FloatProperty(name="对焦前后", soft_min=-1.5, soft_max=1.5, default=-0.3,
                              description="0 = 对焦在模型中心；负数往前（靠近相机，比如脸），正数往后",
                              update=_upd_cam)
    dof_target: PointerProperty(name="对焦物体", type=bpy.types.Object, update=_upd_cam,
                                description="选了就对焦到这个物体上（比如在脸上放一个空物体）")
    ca_enable: BoolProperty(name="色散", default=False, update=_upd_ca,
                            description="镜头色散：画面边缘出现红蓝色边，按 F12 渲染时生效")
    ca_amount: FloatProperty(name="色散强度", min=0.0, max=1.0, soft_max=0.1, default=0.02,
                             step=0.1, precision=3, update=_upd_ca)
    ca_soft: FloatProperty(name="柔和度", min=0.0, max=1.0, default=0.4, subtype='FACTOR',
                           description="红蓝色边的模糊程度，越大过渡越柔", update=_upd_ca)
    ca_mode: EnumProperty(name="方法", default='CHANNEL', update=_upd_ca, items=[
        ('CHANNEL', "通道错位", "红绿蓝通道分别放大，红蓝两道色边，干净好控制"),
        ('LENS', "镜头色散", "模拟真实镜头按波长偏移，彩虹渐变色边"),
    ])
    ca_jitter: BoolProperty(name="抖动", default=True, update=_upd_ca,
                            description="随机采样：更快、没有一条条色带，但带一点胶片颗粒")
    ca_edge_only: BoolProperty(name="只模糊边缘", default=True, update=_upd_ca,
                               description="画面中间保持锐利，模糊只出现在四周")
    ca_center: FloatProperty(name="中间清晰范围", min=0.0, max=1.0, default=0.5, subtype='FACTOR',
                             description="越大，中间清晰的区域越大", update=_upd_ca)
    glow_enable: BoolProperty(name="雾光", default=False, update=_upd_ca,
                              description="高光处晕开一圈柔光，按 F12 渲染时生效")
    glow_amount: FloatProperty(name="强度", min=0.0, max=1.0, default=0.3, subtype='FACTOR',
                               update=_upd_ca)
    glow_threshold: FloatProperty(name="亮度门槛", min=0.0, soft_max=3.0, default=0.8,
                                  description="只有比这个亮的地方才发光，越大越少", update=_upd_ca)
    glow_size: FloatProperty(name="范围", min=0.0, max=1.0, default=0.6, subtype='FACTOR',
                             update=_upd_ca)
    vig_enable: BoolProperty(name="暗角", default=False, update=_upd_ca,
                             description="画面四周压暗，视线集中到中间，按 F12 渲染时生效")
    vig_amount: FloatProperty(name="强度", min=0.0, max=1.0, default=0.35, subtype='FACTOR',
                              update=_upd_ca)
    vig_size: FloatProperty(name="中间亮区", min=0.0, max=1.0, default=0.4, subtype='FACTOR',
                            description="越小，压暗的范围越往中间走", update=_upd_ca)
    vig_soft: FloatProperty(name="柔和", min=0.0, max=1.0, default=0.6, subtype='FACTOR',
                            update=_upd_ca)
    facing_offset: FloatProperty(name="朝向修正(°)", default=0.0, update=_upd_cam,
                                 description="如果导入后'正面'不是模型的脸，在这里转一下（对所有角度生效）")
    aspect: EnumProperty(name="画面比例", items=[(k, n, "") for k, n, _, _ in ASPECTS],
                         default="1_1", update=_upd_res)
    res: IntProperty(name="长边像素", min=256, max=8192, default=2000, update=_upd_res)
    samples: IntProperty(name="采样", min=8, max=8192, default=256, update=_upd_sampling)
    noise_threshold: FloatProperty(name="噪点阈值", min=0.0005, max=0.5, default=0.01,
                                   precision=4, step=0.1, update=_upd_sampling,
                                   description="越小暗部算得越久、越干净。细节多的图用 0.005")
    denoise: BoolProperty(name="降噪", default=True, update=_upd_sampling)
    hq_denoise: BoolProperty(name="高质量降噪", default=True, update=_upd_sampling,
                             description="OpenImageDenoise + 反照率和法线 + 精确预过滤 + 高质量，保留细小褶皱")
    out_dir: StringProperty(name="输出文件夹", subtype='DIR_PATH', default="//xm_renders/")
    prefix: StringProperty(name="文件名前缀", default="sculpt")
    tt_frames: IntProperty(name="转台帧数", min=24, max=1440, default=120)
    tt_video: BoolProperty(name="直接出 MP4", default=False,
                           description="转台直接输出 H.264 视频，不用再自己拼序列帧（不支持透明背景）")
    ins_format: EnumProperty(name="ins 画面", default='REELS', update=_upd_ins_format,
                             items=[(k, n, d) for k, n, d, _, _ in INS_FORMATS])
    use_eevee: BoolProperty(name="用 EEVEE", default=False,
                            description="点过「EEVEE 一键」后为开。重新打光时也会沿用 EEVEE")
    ev_quality: EnumProperty(name="EEVEE 质量", default='CLEAN', update=_upd_ev_quality,
                             items=[(k, n, d) for k, n, d, _ in EEVEE_QUALITY])


# ---------------------------------------------------------------- 操作

class XM_OT_import_setup(bpy.types.Operator, ImportHelper):
    """导入 OBJ / STL / PLY / FBX，然后自动打光"""
    bl_idname = "xm.import_setup"
    bl_label = "导入模型并一键打光"
    bl_options = {'REGISTER', 'UNDO'}

    filter_glob: StringProperty(default="*.obj;*.stl;*.ply;*.fbx", options={'HIDDEN'})

    def execute(self, context):
        path = self.filepath
        ext = os.path.splitext(path)[1].lower()
        before = {o.name for o in bpy.data.objects}
        wm_ops = dir(bpy.ops.wm)
        try:
            if ext == '.obj':
                bpy.ops.wm.obj_import(filepath=path)
            elif ext == '.stl':
                if "stl_import" in wm_ops:
                    bpy.ops.wm.stl_import(filepath=path)
                else:
                    bpy.ops.import_mesh.stl(filepath=path)
            elif ext == '.ply':
                if "ply_import" in wm_ops:
                    bpy.ops.wm.ply_import(filepath=path)
                else:
                    bpy.ops.import_mesh.ply(filepath=path)
            elif ext == '.fbx':
                bpy.ops.import_scene.fbx(filepath=path)
            else:
                self.report({'ERROR'}, "不支持的格式：" + ext)
                return {'CANCELLED'}
        except Exception as e:
            self.report({'ERROR'}, "导入失败：%s" % e)
            return {'CANCELLED'}

        new = [o for o in bpy.data.objects if o.name not in before and o.type == 'MESH']
        p = context.scene.xm_props
        if not p.prefix or p.prefix == "sculpt":
            p.prefix = os.path.splitext(os.path.basename(path))[0]
        found = find_tex_dir(path)
        if found and not scan_textures(tex_folder(p)):
            p.tex_dir = found
        ok, msg = do_setup(context, new)
        if ok and found and p.mat_style != 'TEXTURE':
            msg += "（模型旁边找到了贴图，点材质里的「贴图」就能用）"
        self.report({'INFO'} if ok else {'ERROR'}, msg)
        return {'FINISHED'} if ok else {'CANCELLED'}


class XM_OT_setup_selected(bpy.types.Operator):
    """给当前选中的模型一键打光（模型已经在场景里时用这个）"""
    bl_idname = "xm.setup_selected"
    bl_label = "给选中模型打光"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ok, msg = do_setup(context, list(context.selected_objects))
        self.report({'INFO'} if ok else {'ERROR'}, msg)
        return {'FINISHED'} if ok else {'CANCELLED'}


class XM_OT_set_angle(bpy.types.Operator):
    """把相机和灯一起转到这个角度"""
    bl_idname = "xm.set_angle"
    bl_label = "切换角度"
    bl_options = {'REGISTER', 'UNDO'}

    angle: EnumProperty(items=[(k, n, "") for k, n, _ in ANGLES])

    def execute(self, context):
        if get_rig() is None:
            self.report({'ERROR'}, "先点一下'打光'")
            return {'CANCELLED'}
        set_view_angle(context.scene, self.angle)
        return {'FINISHED'}


class XM_OT_render_angles(bpy.types.Operator):
    """依次渲染 正面 / 3/4 / 侧面 / 背面，存成 PNG"""
    bl_idname = "xm.render_angles"
    bl_label = "一键渲染多角度"

    def execute(self, context):
        scene = context.scene
        p = scene.xm_props
        rig = get_rig()
        if rig is None:
            self.report({'ERROR'}, "先点一下'打光'")
            return {'CANCELLED'}
        folder = out_dir(p)
        old_path = scene.render.filepath
        old_angle = p.cur_angle
        set_output_png(scene)
        force_follow_scene(scene)
        keys = [k for k, _, _ in ANGLES if angle_settings(p, k).render]
        if not keys:
            self.report({'ERROR'}, "没有勾选要渲染的角度")
            return {'CANCELLED'}
        for k in keys:
            set_view_angle(scene, k)
            scene.render.filepath = os.path.join(folder, "%s_%s.png" % (p.prefix, k.lower()))
            bpy.ops.render.render(write_still=True)
        scene.render.filepath = old_path
        set_view_angle(scene, old_angle)
        self.report({'INFO'}, "渲染完成，保存在：" + folder)
        return {'FINISHED'}


class XM_OT_turntable(bpy.types.Operator):
    """把相机和灯设成绕模型转一圈的转台动画"""
    bl_idname = "xm.turntable"
    bl_label = "设置转台动画"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        p = scene.xm_props
        rig = get_rig()
        if rig is None:
            self.report({'ERROR'}, "先点一下'打光'")
            return {'CANCELLED'}
        try:
            rig.driver_remove("rotation_euler", 2)
        except Exception:
            pass
        n = p.tt_frames
        a = angle_settings(p, p.cur_angle)
        offset = math.radians(ANGLE_DEG[p.cur_angle] + a.turn + p.facing_offset)
        fc = rig.driver_add("rotation_euler", 2)
        fc.driver.type = 'SCRIPTED'
        fc.driver.expression = "(frame - 1) * 2 * pi / %d + %f" % (n, offset)
        scene.frame_start = 1
        scene.frame_end = n
        folder = out_dir(p)
        scene.render.filepath = os.path.join(folder, "%s_turntable_" % p.prefix)
        if p.tt_video and set_output_video(scene):
            what = "MP4 视频"
        else:
            set_output_png(scene)
            what = "PNG 序列"
        eng = "EEVEE" if is_eevee(scene) else "Cycles"
        self.report({'INFO'}, "转台设置好了（%s）：按 Ctrl+F12 渲染动画，输出 %s" % (eng, what))
        return {'FINISHED'}


class XM_OT_eevee(bpy.types.Operator):
    """渲染引擎切到 EEVEE，参数调到接近 Cycles；场景材质自动转换成 EEVEE 版本。适合快速出转台视频"""
    bl_idname = "xm.eevee"
    bl_label = "EEVEE 一键"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        p = scene.xm_props
        p.use_eevee = True
        apply_eevee_settings(scene, p)
        set_output_png(scene)
        try:
            nmat, nbake = convert_scene_materials_eevee(scene)
        except Exception as e:
            self.report({'WARNING'}, "EEVEE 已打开，但材质转换出错：%s" % e)
            return {'FINISHED'}
        if p.fast_preview:
            apply_fast_preview_all(True)
        for area in context.screen.areas if context.screen else []:
            area.tag_redraw()
        msg = "已切到 EEVEE：%d 个材质已检查" % nmat
        if nbake:
            msg += "，%d 个模型烘焙了凸起检测" % nbake
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class XM_OT_cycles(bpy.types.Operator):
    """切回 Cycles，材质里换掉的凸起检测也换回原样"""
    bl_idname = "xm.cycles"
    bl_label = "切回 Cycles"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        p = scene.xm_props
        p.use_eevee = False
        revert_scene_materials(scene)
        if p.fast_preview:
            apply_fast_preview_all(True)
        apply_render_settings(scene, p)
        self.report({'INFO'}, "已切回 Cycles")
        return {'FINISHED'}


class XM_OT_render_turntable(bpy.types.Operator):
    """设置转台并马上开始渲染整段动画（勾了「直接出 MP4」就输出视频）"""
    bl_idname = "xm.render_turntable"
    bl_label = "渲染转台"

    def execute(self, context):
        scene = context.scene
        p = scene.xm_props
        if 'FINISHED' not in bpy.ops.xm.turntable():
            return {'CANCELLED'}
        if p.tt_video:
            # H.264 要求宽高都是偶数
            r = scene.render
            r.resolution_x -= r.resolution_x % 2
            r.resolution_y -= r.resolution_y % 2
        try:
            os.makedirs(bpy.path.abspath(out_dir(p)), exist_ok=True)
        except Exception:
            pass
        bpy.ops.render.render('INVOKE_DEFAULT', animation=True)
        return {'FINISHED'}


class XM_OT_ins_reel(bpy.types.Operator):
    """一键出 ins 短视频：按选好的比例（竖屏 9:16 / 帖子 4:5 / 方块 1:1），宽 1080、30fps、H.264 MP4，EEVEE 干净档，转一圈 8 秒，点完直接开始渲染"""
    bl_idname = "xm.ins_reel"
    bl_label = "一键出 ins 短视频"

    def execute(self, context):
        scene = context.scene
        p = scene.xm_props
        if get_rig() is None:
            self.report({'ERROR'}, "先点一下'打光'")
            return {'CANCELLED'}
        r = scene.render
        # 画面：宽 1080，比例按选择（ins 推荐尺寸），相机按新比例重新取景
        _, _, _, asp, long_px = next(f for f in INS_FORMATS if f[0] == p.ins_format)
        p.aspect = asp
        p.res = long_px
        r.resolution_percentage = 100
        r.fps = 30
        r.fps_base = 1.0
        # 引擎：EEVEE 干净档，够快也够干净
        if p.ev_quality == 'FINE':
            p.ev_quality = 'CLEAN'
        if not (p.use_eevee and is_eevee(scene)):
            bpy.ops.xm.eevee()
        # 转台：一圈 8 秒 = 240 帧；面板上自己的帧数不动
        old_frames, old_video = p.tt_frames, p.tt_video
        p.tt_frames = INS_SECONDS * 30
        p.tt_video = True
        try:
            if 'FINISHED' not in bpy.ops.xm.turntable():
                return {'CANCELLED'}
        finally:
            p.tt_frames, p.tt_video = old_frames, old_video
        set_output_video(scene)
        ff = r.ffmpeg
        _try_set(ff, 'constant_rate_factor', 'HIGH')
        _try_set(ff, 'gopsize', 30)
        _try_set(ff, 'use_max_b_frames', True)
        _try_set(ff, 'max_b_frames', 2)
        r.filepath = os.path.join(out_dir(p), "%s_ins_%s_" % (p.prefix, p.ins_format.lower()))
        try:
            os.makedirs(bpy.path.abspath(out_dir(p)), exist_ok=True)
        except Exception:
            pass
        bpy.ops.render.render('INVOKE_DEFAULT', animation=True)
        return {'FINISHED'}


class XM_OT_copy_angle(bpy.types.Operator):
    """把当前角度的俯仰/远近/焦距复制给所有角度（水平微调不复制）"""
    bl_idname = "xm.copy_angle"
    bl_label = "复制到所有角度"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = context.scene.xm_props
        src = angle_settings(p, p.cur_angle)
        for k, _, _ in ANGLES:
            dst = angle_settings(p, k)
            if dst != src:
                dst.elev, dst.margin, dst.lens = src.elev, src.margin, src.lens
        return {'FINISHED'}


class XM_OT_reset_mat(bpy.types.Operator):
    """把当前材质的参数恢复成预设默认值"""
    bl_idname = "xm.reset_mat"
    bl_label = "恢复默认参数"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = context.scene.xm_props
        load_preset(p, p.mat_style, force=True)
        apply_surface(p)
        return {'FINISHED'}


class XM_OT_set_light(bpy.types.Operator):
    """选择要调整的灯"""
    bl_idname = "xm.set_light"
    bl_label = "选择灯光"
    bl_options = {'INTERNAL'}
    light: StringProperty()

    def execute(self, context):
        context.scene.xm_props.cur_light = self.light
        return {'FINISHED'}


class XM_OT_reset_light(bpy.types.Operator):
    """把当前这盏灯恢复成默认的位置、亮度和颜色"""
    bl_idname = "xm.reset_light"
    bl_label = "重置这盏灯"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = context.scene.xm_props
        load_light_defaults(p, p.cur_light, force=True)
        apply_lights(p)
        return {'FINISHED'}


class XM_OT_reload_tex(bpy.types.Operator):
    """重新扫描贴图文件夹并重新连接（SP 重新导出后点这个）"""
    bl_idname = "xm.reload_tex"
    bl_label = "重新连接贴图"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = context.scene.xm_props
        meshes = studio_meshes()
        if not meshes:
            self.report({'ERROR'}, "先点一下'打光'")
            return {'CANCELLED'}
        _TEX_CACHE.clear()
        ok, total = assign_textures(meshes, p, reload=True)
        if ok == 0:
            self.report({'WARNING'}, "没对上贴图，检查文件夹和材质名")
        else:
            self.report({'INFO'}, "连接了 %d / %d 个材质槽" % (ok, total))
        return {'FINISHED'}


class XM_OT_clear(bpy.types.Operator):
    """删除 XM_Studio 生成的灯光和相机"""
    bl_idname = "xm.clear"
    bl_label = "清除灯光相机"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        clear_studio()
        return {'FINISHED'}


# ---------------------------------------------------------------- 面板

def _split(layout):
    layout.use_property_split = True
    layout.use_property_decorate = False
    return layout


class XM_PT_base:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "XM_Studio"


def xm_credit(lay):
    """面板底部的署名：免费插件 + 官方下载地址"""
    col = lay.column(align=True)
    col.scale_y = 0.8
    col.enabled = False
    col.label(text="免费插件 · 作者 XM · GPL-3.0", icon='URL')
    col.label(text="官方下载：caoluofei.github.io/xm-tools")


class XM_PT_main(XM_PT_base, bpy.types.Panel):
    bl_idname = "XM_PT_main"
    bl_label = "XM_Studio"
    bl_order = 0

    def draw_header(self, context):
        self.layout.label(icon='RESTRICT_RENDER_OFF')

    def draw(self, context):
        p = context.scene.xm_props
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
        col.operator("xm.import_setup", text="导入模型", icon='IMPORT')
        col.operator("xm.setup_selected", text="给选中模型打光", icon='LIGHT_AREA')

        rig = get_rig()
        box = lay.box()
        row = box.row()
        if rig is None:
            row.label(text="还没有打光", icon='INFO')
        else:
            cur = next((n for k, n, _ in ANGLES if k == p.cur_angle), "")
            a = angle_settings(p, p.cur_angle)
            r = context.scene.render
            eng = "EEVEE" if is_eevee(context.scene) else "Cycles"
            row.label(text="%s · %dmm · %d×%d · %s" % (cur, round(a.lens),
                                                       r.resolution_x, r.resolution_y, eng),
                      icon='CHECKMARK')
            row.operator("xm.clear", text="", icon='TRASH', emboss=False)
        try:
            prefs = context.preferences.addons[__name__].preferences
            lay.prop(prefs, "ui_style", text="界面")
        except Exception:
            pass
        xm_credit(lay)


class XM_PT_material(XM_PT_base, bpy.types.Panel):
    bl_label = "材质"
    bl_order = 1

    def draw_header(self, context):
        head_icon(self.layout, "material", 'MATERIAL')

    def draw_header_preset(self, context):
        if context.scene.xm_props.mat_style in PRESETS:
            self.layout.operator("xm.reset_mat", text="", icon='LOOP_BACK', emboss=False)

    def draw(self, context):
        p = context.scene.xm_props
        lay = self.layout
        grid = lay.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
        grid.scale_y = 1.15
        pixel = px_icon("mat_CLAY") != 0
        for k, n, _, ic in MAT_ITEMS:
            if pixel:
                op = grid.operator("xm.set_mat", text=n, icon_value=px_icon("mat_" + k),
                                   depress=(p.mat_style == k))
                op.style = k
            else:
                grid.prop_enum(p, "mat_style", k, text=n, icon=ic)
        st = p.mat_style
        col = _split(lay.column())
        if st == 'CLAY':
            sub = col.column()
            sub.active = not p.use_vcol
            sub.prop(p, "clay_color", text="颜色")
            col.prop(p, "roughness", slider=True)
        elif st == 'TEXTURE':
            col.prop(p, "tex_dir", text="文件夹")
            groups = scan_textures(tex_folder(p))
            if not p.tex_dir:
                col.label(text="选 SP 导出贴图的文件夹", icon='INFO')
            elif not groups:
                col.label(text="这个文件夹里没认出贴图", icon='ERROR')
            else:
                box = lay.box()
                bc = box.column(align=True)
                for k, maps in groups.items():
                    chs = [c for c in ('base', 'metal', 'rough', 'normal', 'normal_dx',
                                       'orm', 'emit', 'alpha') if c in maps]
                    bc.label(text="%s：%s" % (k or "（无名）", " ".join(chs)), icon='IMAGE_DATA')
                meshes = studio_meshes()
                slots = [sl for ob in meshes for sl in (orig_slots(ob) or [""])]
                miss = [sl for sl in slots if match_group(sl, groups) is None]
                if miss:
                    bc.label(text="没对上：" + ", ".join(m or "（无材质）" for m in miss),
                             icon='ERROR')
            lay.operator("xm.reload_tex", icon='FILE_REFRESH')
        elif st in PRESETS:
            m = mat_settings(p, st)
            lc, le, lv = LABELS[st]
            sub = col.column(align=True)
            row = sub.row()
            row.active = not p.use_vcol
            row.prop(m, "base")
            sub.prop(m, "cav_color", text=lc + "颜色")
            sub.prop(m, "edge_color", text=le + "颜色")
            sub = col.column(align=True)
            sub.prop(m, "cav", text=lc, slider=True)
            sub.prop(m, "edge", text=le, slider=True)
            sub.prop(m, "vein", text=lv, slider=True)
            sub.prop(m, "bump", slider=True)
            sub.prop(m, "rough", slider=True)
            lay.prop(p, "fast_preview", icon=_icon('MOD_TIME'))
        else:
            col.label(text="换回模型导入时自带的材质", icon='INFO')


class XM_PT_vcol(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_material"
    bl_label = "Polypaint 顶点色"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        st = context.scene.xm_props.mat_style
        return st == 'CLAY' or st in PRESETS

    def draw_header(self, context):
        self.layout.prop(context.scene.xm_props, "use_vcol", text="")

    def draw(self, context):
        p = context.scene.xm_props
        col = _split(self.layout.column())
        col.active = p.use_vcol
        sub = col.column(align=True)
        sub.prop(p, "vcol_sat")
        sub.prop(p, "vcol_val")
        meshes = studio_meshes()
        if meshes and not has_vcol(meshes):
            col.label(text="模型没有顶点色，导出时记得带 Polypaint", icon='ERROR')


class XM_PT_sss(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_material"
    bl_label = "透光"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        st = context.scene.xm_props.mat_style
        return st in PRESETS and st not in NO_SSS

    def draw(self, context):
        p = context.scene.xm_props
        m = mat_settings(p, p.mat_style)
        col = _split(self.layout.column())
        col.prop(m, "sss", slider=True)
        sub = col.column()
        sub.active = m.sss > 0
        sub.prop(m, "sss_depth")
        sub.prop(p, "fast_sss")
        col.label(text="深度越大越透、颜色越淡；背后打轮廓光才会发亮", icon='INFO')


class XM_PT_tiling(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_material"
    bl_label = "细节与平铺"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return context.scene.xm_props.mat_style in PRESETS

    def draw(self, context):
        p = context.scene.xm_props
        col = _split(self.layout.column())
        m = mat_settings(p, p.mat_style)
        lc, _, lv = LABELS[p.mat_style]
        col.prop(m, "cav_sharp", text=lc + "边缘锐度", slider=True)
        col.prop(m, "scale")
        sub = col.column(align=True)
        sub.prop(m, "vein_scale", text=lv + "平铺")
        sub.prop(m, "dirt_scale")
        sub.prop(m, "bump_scale")
        sub.prop(m, "pit_scale")
        col.label(text="平铺数值越大，纹理越密越细", icon='INFO')


class XM_PT_light(XM_PT_base, bpy.types.Panel):
    bl_label = "灯光与背景"
    bl_order = 2

    def draw_header(self, context):
        head_icon(self.layout, "light", 'LIGHT')

    def draw(self, context):
        p = context.scene.xm_props
        lay = self.layout
        col = _split(lay.column())
        sub = col.column(align=True)
        sub.prop(p, "light_power")
        sub.prop(p, "exposure")
        col.prop(p, "color_view")

        # 四盏灯一排，点哪盏下面就调哪盏
        row = lay.row(align=True)
        row.scale_y = 1.3
        for k, n, _ in LIGHT_UI:
            s = light_settings(p, k)
            op = row.operator("xm.set_light", text=n, depress=(p.cur_light == k),
                              icon='LIGHT_AREA' if s.enabled else 'HIDE_ON')
            op.light = k
        s = light_settings(p, p.cur_light)
        box = lay.box()
        hr = box.row()
        hr.prop(s, "enabled", text=next(n for k, n, _ in LIGHT_UI if k == p.cur_light))
        hr.operator("xm.reset_light", text="", icon='LOOP_BACK', emboss=False)
        bc = _split(box.column())
        bc.active = s.enabled
        sub = bc.column(align=True)
        sub.prop(s, "power", slider=True)
        sub.prop(s, "color")
        sub = bc.column(align=True)
        sub.prop(s, "az")
        sub.prop(s, "el")
        sub = bc.column(align=True)
        sub.prop(s, "size")
        sub.prop(s, "dist")

        col = _split(lay.column())
        col.prop(p, "bg_color")
        col.prop(p, "transparent")


class XM_PT_hdri(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_light"
    bl_label = "HDRI 环境光"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.scene.xm_props, "use_hdri", text="")

    def draw(self, context):
        p = context.scene.xm_props
        col = _split(self.layout.column())
        col.active = p.use_hdri
        col.prop(p, "hdri_file")
        col.prop(p, "hdri_custom", text="自定义")
        sub = col.column(align=True)
        sub.prop(p, "hdri_strength", text="强度")
        sub.prop(p, "hdri_rotation", text="旋转(°)")


class XM_PT_backdrop(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_light"
    bl_label = "背景板"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.scene.xm_props, "bd_enable", text="")

    def draw(self, context):
        p = context.scene.xm_props
        col = _split(self.layout.column())
        col.active = p.bd_enable
        col.prop(p, "bd_color", text="颜色")
        sub = col.column(align=True)
        sub.prop(p, "bd_width")
        sub.prop(p, "bd_height")
        sub = col.column(align=True)
        sub.prop(p, "bd_depth", text="地面延伸")
        sub.prop(p, "bd_back")
        sub.prop(p, "bd_floor")
        sub = col.column(align=True)
        sub.prop(p, "bd_bevel")
        sub.prop(p, "bd_segments")


class XM_PT_camera(XM_PT_base, bpy.types.Panel):
    bl_label = "相机"
    bl_order = 3

    def draw_header(self, context):
        head_icon(self.layout, "camera", 'CAMERA_DATA')

    def draw(self, context):
        p = context.scene.xm_props
        lay = self.layout
        grid = lay.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
        grid.scale_y = 1.2
        for k, n, _ in ANGLES:
            op = grid.operator("xm.set_angle", text=n, depress=(p.cur_angle == k))
            op.angle = k
        a = angle_settings(p, p.cur_angle)
        col = _split(lay.column())
        sub = col.column(align=True)
        sub.prop(a, "elev", text="俯仰")
        sub.prop(a, "margin", text="远近")
        sub.prop(a, "turn", text="水平微调")
        sub.prop(a, "lens", text="焦距")
        col.prop(a, "render", text="批量渲染时包含")
        lay.operator("xm.copy_angle", icon='DUPLICATE')


class XM_PT_camera_more(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_camera"
    bl_label = "朝向修正"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        col = _split(self.layout.column())
        col.prop(context.scene.xm_props, "facing_offset", text="角度")
        col.label(text="导入后正面不是脸时用", icon='INFO')


class XM_PT_dof(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_camera"
    bl_label = "景深"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.scene.xm_props, "dof_enable", text="")

    def draw(self, context):
        p = context.scene.xm_props
        col = _split(self.layout.column())
        col.active = p.dof_enable
        col.prop(p, "dof_fstop", text="光圈 F")
        sub = col.column()
        sub.active = p.dof_target is None
        sub.prop(p, "dof_offset")
        col.prop(p, "dof_target")


class XM_PT_lens(XM_PT_base, bpy.types.Panel):
    bl_label = "镜头效果"
    bl_order = 4
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        head_icon(self.layout, "lens", 'SEQ_CHROMA_SCOPE' if _icon('SEQ_CHROMA_SCOPE') != 'NONE'
                  else 'IMAGE_DATA')

    def draw(self, context):
        p = context.scene.xm_props
        on = [n for n, v in (("色散", p.ca_enable), ("雾光", p.glow_enable),
                             ("暗角", p.vig_enable)) if v]
        self.layout.label(text=("已开：" + "、".join(on)) if on else "都是后期效果，F12 渲染后可见",
                          icon='INFO')


class XM_PT_ca(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_lens"
    bl_label = "色散"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.scene.xm_props, "ca_enable", text="")

    def draw(self, context):
        p = context.scene.xm_props
        lay = self.layout
        lay.active = p.ca_enable
        lay.row().prop(p, "ca_mode", expand=True)
        col = _split(lay.column())
        col.prop(p, "ca_amount", text="强度", slider=True)
        if p.ca_mode == 'LENS':
            col.prop(p, "ca_jitter")
        else:
            col.prop(p, "ca_soft", slider=True)
            col.prop(p, "ca_edge_only")
            sub = col.column()
            sub.active = p.ca_edge_only
            sub.prop(p, "ca_center", slider=True)


class XM_PT_glow(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_lens"
    bl_label = "雾光"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.scene.xm_props, "glow_enable", text="")

    def draw(self, context):
        p = context.scene.xm_props
        col = _split(self.layout.column())
        col.active = p.glow_enable
        col.prop(p, "glow_amount", slider=True)
        col.prop(p, "glow_threshold")
        col.prop(p, "glow_size", slider=True)


class XM_PT_vig(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_lens"
    bl_label = "暗角"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.scene.xm_props, "vig_enable", text="")

    def draw(self, context):
        p = context.scene.xm_props
        col = _split(self.layout.column())
        col.active = p.vig_enable
        col.prop(p, "vig_amount", slider=True)
        col.prop(p, "vig_size", slider=True)
        col.prop(p, "vig_soft", slider=True)


class XM_PT_output(XM_PT_base, bpy.types.Panel):
    bl_label = "输出"
    bl_order = 5

    def draw_header(self, context):
        head_icon(self.layout, "output", 'RENDER_STILL')

    def draw(self, context):
        p = context.scene.xm_props
        lay = self.layout
        col = _split(lay.column())
        sub = col.column(align=True)
        sub.prop(p, "aspect")
        sub.prop(p, "res")
        sub = col.column(align=True)
        sub.prop(p, "out_dir", text="文件夹")
        sub.prop(p, "prefix", text="文件名")
        row = lay.row()
        row.scale_y = 1.6
        row.operator("xm.render_angles", text="渲染多角度", icon='RENDER_RESULT')
        row = lay.row(align=True)
        row.prop(p, "tt_frames", text="转台帧数")
        row.operator("xm.turntable", text="设置转台", icon='FILE_REFRESH')
        lay.prop(p, "tt_video", icon='FILE_MOVIE')
        row = lay.row()
        row.scale_y = 1.6
        row.operator("xm.render_turntable",
                     text="渲染转台视频" if p.tt_video else "渲染转台序列",
                     icon='RENDER_ANIMATION')


class XM_PT_ins(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_output"
    bl_label = "ins 短视频"
    bl_order = 0

    def draw_header(self, context):
        self.layout.label(icon='FILE_MOVIE')

    def draw(self, context):
        p = context.scene.xm_props
        lay = self.layout
        lay.row().prop(p, "ins_format", expand=True)
        row = lay.row()
        row.scale_y = 1.4
        row.operator("xm.ins_reel", text="一键出 ins 短视频（8 秒一圈）", icon='RENDER_ANIMATION')
        col = lay.column(align=True)
        col.scale_y = 0.8
        col.enabled = False
        col.label(text="宽 1080 · 30fps · MP4 · 可无缝循环")


class XM_PT_eevee(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_output"
    bl_label = "EEVEE"
    bl_order = 1

    def draw_header(self, context):
        self.layout.label(icon='SHADING_RENDERED')

    def draw(self, context):
        p = context.scene.xm_props
        lay = self.layout
        ev = is_eevee(context.scene)
        row = lay.row(align=True)
        row.scale_y = 1.4
        row.operator("xm.eevee", text="EEVEE 一键" if not ev else "重新套用 EEVEE",
                     icon='SHADING_RENDERED', depress=ev)
        if ev:
            row.operator("xm.cycles", text="", icon='LOOP_BACK')
            lay.row().prop(p, "ev_quality", expand=True)
        else:
            lay.label(text="快速转台：EEVEE，效果接近 Cycles", icon='INFO')


class XM_PT_quality(XM_PT_base, bpy.types.Panel):
    bl_parent_id = "XM_PT_output"
    bl_label = "渲染质量"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 2

    def draw(self, context):
        p = context.scene.xm_props
        if is_eevee(context.scene):
            col = _split(self.layout.column())
            col.prop(p, "ev_quality")
            col.label(text="当前是 EEVEE，下面是 Cycles 的设置", icon='INFO')
        col = _split(self.layout.column())
        sub = col.column(align=True)
        sub.prop(p, "samples")
        sub.prop(p, "noise_threshold")
        row = col.row(align=True)
        row.prop(p, "denoise", toggle=True)
        sub2 = row.row(align=True)
        sub2.active = p.denoise
        sub2.prop(p, "hq_denoise", toggle=True)


classes = (
    XM_Prefs,
    XM_OT_set_mat,
    XM_Light,
    XM_Angle,
    XM_Mat,
    XM_Props,
    XM_OT_import_setup,
    XM_OT_setup_selected,
    XM_OT_set_angle,
    XM_OT_render_angles,
    XM_OT_turntable,
    XM_OT_render_turntable,
    XM_OT_ins_reel,
    XM_OT_eevee,
    XM_OT_cycles,
    XM_OT_copy_angle,
    XM_OT_reset_mat,
    XM_OT_reload_tex,
    XM_OT_set_light,
    XM_OT_reset_light,
    XM_OT_clear,
    XM_PT_main,
    XM_PT_material,
    XM_PT_vcol,
    XM_PT_sss,
    XM_PT_tiling,
    XM_PT_light,
    XM_PT_hdri,
    XM_PT_backdrop,
    XM_PT_camera,
    XM_PT_dof,
    XM_PT_camera_more,
    XM_PT_lens,
    XM_PT_ca,
    XM_PT_glow,
    XM_PT_vig,
    XM_PT_output,
    XM_PT_ins,
    XM_PT_eevee,
    XM_PT_quality,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    for lst, fn in ((bpy.app.handlers.render_pre, _xm_render_pre),
                    (bpy.app.handlers.render_post, _xm_render_post),
                    (bpy.app.handlers.render_cancel, _xm_render_post)):
        if fn not in lst:
            lst.append(fn)
    bpy.types.Scene.xm_props = PointerProperty(type=XM_Props)


def unregister():
    for lst, fn in ((bpy.app.handlers.render_pre, _xm_render_pre),
                    (bpy.app.handlers.render_post, _xm_render_post),
                    (bpy.app.handlers.render_cancel, _xm_render_post)):
        if fn in lst:
            lst.remove(fn)
    del bpy.types.Scene.xm_props
    px_free()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
