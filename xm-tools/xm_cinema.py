# SPDX-License-Identifier: GPL-3.0-or-later
# XM_Cinema — Copyright (C) 2026 XM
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
    "name": "XM_Cinema",
    "author": "XM",
    "version": (0, 3, 1),
    "blender": (4, 2, 0),
    "location": "3D 视图 > 侧栏 (N) > XM_Cinema",
    "description": "电影感气氛图 / 小短片：镜头表 + 一键运镜、自由灯光 + 灯组批量管理、室外天空 / 时间 / 天气 / 地面 / 云影、体积雾和远景雾、调色 / 颗粒 / 眩光 / 色散 / 暗角 / 像素化、批量渲染",
    "category": "Render",
    "doc_url": "https://caoluofei.github.io/xm-tools/",
}

import bpy
import math
import os
import random
from mathutils import Vector, Matrix
from bpy.props import (FloatProperty, FloatVectorProperty, IntProperty, BoolProperty,
                       StringProperty, EnumProperty, PointerProperty, CollectionProperty)
from bpy.types import Operator, Panel, PropertyGroup, UIList

ROOT = "XM_Cinema"            # 总集合
CAM_COLL = "XMC_镜头"          # 摄像机 + 瞄准点
LIGHT_COLL = "XMC_灯光"        # 灯组都放在它下面
GROUP_PREFIX = "灯组 "
_BUSY = [False]               # 重建时间线时屏蔽属性回调，防止套娃


# ================================================================ 小工具

def _valid_icons():
    try:
        return {i.identifier for i in
                bpy.types.UILayout.bl_rna.functions['prop'].parameters['icon'].enum_items}
    except Exception:
        return None


_ICONS = _valid_icons()


def ic(name):
    """不同版本图标名字不一样，找不到就不显示，避免面板画到一半报错。"""
    return name if (_ICONS is None or name in _ICONS) else 'NONE'


def P(context):
    return context.scene.xmc


def ensure_coll(name, parent=None):
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
    par = parent if parent is not None else bpy.context.scene.collection
    if c.name not in [x.name for x in par.children]:
        try:
            par.children.link(c)
        except Exception:
            pass
    return c


def root_coll():
    return ensure_coll(ROOT)


def cam_coll():
    return ensure_coll(CAM_COLL, root_coll())


def light_root():
    return ensure_coll(LIGHT_COLL, root_coll())


def link_only(ob, coll):
    for c in list(ob.users_collection):
        c.objects.unlink(ob)
    coll.objects.link(ob)


def scene_meshes(context):
    return [o for o in context.scene.objects
            if o.type == 'MESH' and not o.name.startswith("XMC_") and o.visible_get()]


def bounds(objs):
    pts = []
    for o in objs:
        try:
            pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
        except Exception:
            pass
    if not pts:
        return Vector((0, 0, 0)), 1.0
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return (mn + mx) / 2, max((mx - mn).length / 2, 0.05)


def subject(context):
    """主体：优先选中的网格，没有就是场景里所有网格。返回 (中心, 半径)。"""
    sel = [o for o in context.selected_objects if o.type == 'MESH']
    return bounds(sel or scene_meshes(context))


def look_at(ob, target):
    d = Vector(target) - ob.location
    if d.length > 1e-6:
        ob.rotation_euler = d.to_track_quat('-Z', 'Y').to_euler()


def smooth(t):
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def fcurves_of(idb):
    """4.x 用 action.fcurves，5.x 是分层动作，要从 channelbag 里拿。"""
    ad = idb.animation_data
    if not ad or not ad.action:
        return []
    act = ad.action
    if hasattr(act, "fcurves"):
        try:
            return list(act.fcurves)
        except Exception:
            pass
    try:
        from bpy_extras import anim_utils
        cb = anim_utils.action_get_channelbag_for_slot(act, ad.action_slot)
        return list(cb.fcurves) if cb else []
    except Exception:
        out = []
        for layer in getattr(act, "layers", []):
            for strip in layer.strips:
                for cb in getattr(strip, "channelbags", []):
                    out += list(cb.fcurves)
        return out


def set_linear(idb):
    for fc in fcurves_of(idb):
        for k in fc.keyframe_points:
            k.interpolation = 'LINEAR'


def clear_anim(idb):
    if idb is None:
        return
    ad = idb.animation_data
    if ad and ad.action:
        act = ad.action
        idb.animation_data_clear()
        if act.users == 0:
            bpy.data.actions.remove(act)


def _sock(socks, name, stype=None):
    for s in socks:
        if s.name == name and (stype is None or s.type == stype):
            return s
    return None


def set_in(node, name, value, attr=None, stype=None):
    """5.x 参数是输入接口，4.x 是节点属性，两边都试一下。"""
    s = _sock(node.inputs, name, stype)
    if s is not None:
        try:
            s.default_value = value
            return True
        except Exception:
            try:
                s.default_value = (*value, 1.0)
                return True
            except Exception:
                pass
    if attr and hasattr(node, attr):
        try:
            setattr(node, attr, value)
            return True
        except Exception:
            pass
    return False


# ================================================================ 镜头 / 运镜

LENSES = [("14", "14mm 超广", ""), ("24", "24mm 广角", ""), ("35", "35mm 叙事", ""),
          ("50", "50mm 人眼", ""), ("85", "85mm 特写", ""), ("135", "135mm 长焦", "")]

MOVES = [
    ("STATIC", "固定", "机位不动"),
    ("PUSH", "推近", "慢慢推向主体"),
    ("PULL", "拉远", "从近处慢慢退出来"),
    ("TRUCK_L", "横移 ←", "整台机器往左平移"),
    ("TRUCK_R", "横移 →", "整台机器往右平移"),
    ("CRANE_UP", "升起", "摇臂从低处升起，镜头一直盯着主体"),
    ("CRANE_DOWN", "降下", "摇臂从高处降下来"),
    ("ORBIT_L", "环绕 ↺", "绕着主体转"),
    ("ORBIT_R", "环绕 ↻", "绕着主体反方向转"),
    ("VERTIGO", "希区柯克变焦", "一边推近一边拉广角，主体大小不变、背景在变形"),
]

ASPECTS = [("239", "2.39:1 宽银幕", "", 2.39), ("185", "1.85:1 电影", "", 1.85),
           ("178", "16:9 视频", "", 16 / 9), ("133", "4:3 复古", "", 4 / 3),
           ("100", "1:1 方图", "", 1.0), ("056", "9:16 竖屏", "", 9 / 16)]


def shot_ranges(p):
    f = 1
    out = []
    for s in p.shots:
        out.append((f, f + s.length - 1))
        f += s.length
    return out


def shot_aim(cam):
    return cam.get("xmc_aim") and bpy.data.objects.get(cam["xmc_aim"])


def rebuild(scene):
    """按镜头表重排时间线：标记点切机位、每个镜头的运镜、景深、晃动全部重新生成。"""
    if _BUSY[0]:
        return
    _BUSY[0] = True
    try:
        _rebuild(scene)
    finally:
        _BUSY[0] = False


def _rebuild(scene):
    p = scene.xmc
    for m in list(scene.timeline_markers):
        if m.name.startswith("XMC "):
            scene.timeline_markers.remove(m)
    ranges = shot_ranges(p)
    for i, (s, (f0, f1)) in enumerate(zip(p.shots, ranges)):
        cam = s.camera
        if cam is None or cam.type != 'CAMERA':
            continue
        aim = shot_aim(cam)
        mk = scene.timeline_markers.new("XMC %02d %s" % (i + 1, s.name), frame=f0)
        mk.camera = cam
        _animate(scene, s, cam, aim, f0, f1)
    if ranges:
        scene.frame_start = 1
        scene.frame_end = ranges[-1][1]
        if p.shots[0].camera:
            scene.camera = p.shots[0].camera


def _base(ob, animated):
    """基准位置：物体没动画时就用它现在的位置（你手动挪过就以挪过的为准）。"""
    if not animated or "xmc_base" not in ob:
        ob["xmc_base"] = list(ob.location)
    return Vector(ob["xmc_base"])


def _animate(scene, s, cam, aim, f0, f1):
    cam_anim = bool(cam.animation_data and cam.animation_data.action)
    aim_anim = bool(aim and aim.animation_data and aim.animation_data.action)
    B = _base(cam, cam_anim)
    A = _base(aim, aim_anim) if aim else B + Vector((0, 5, 0))
    for o in (cam, aim, cam.data):
        clear_anim(o)
    cam.location = B
    if aim:
        aim.location = A

    lens0 = float(s.lens)
    cam.data.lens = lens0
    dof = cam.data.dof
    dof.use_dof = s.dof
    dof.aperture_fstop = s.fstop
    if aim:
        dof.focus_object = aim

    D = max((B - A).length, 1e-3)
    u = (B - A) / D
    up = Vector((0, 0, 1))
    right = u.cross(up)
    if right.length < 1e-4:
        right = Vector((1, 0, 0))
    right.normalize()
    k = s.amount

    def pose(t):
        e = smooth(t)
        c, a, lens = B.copy(), A.copy(), lens0
        m = s.move
        if m == 'PUSH':
            c = A + u * D * (1 - 0.55 * k * e)
        elif m == 'PULL':
            c = A + u * D * (1 - 0.55 * k * (1 - e))
        elif m in ('TRUCK_L', 'TRUCK_R'):
            sgn = -1 if m == 'TRUCK_L' else 1
            off = right * D * 0.35 * k * (e - 0.5) * 2 * sgn
            c, a = B + off, A + off
        elif m in ('CRANE_UP', 'CRANE_DOWN'):
            sgn = 1 if m == 'CRANE_UP' else -1
            c = B + up * D * 0.4 * k * (e - 0.5) * 2 * sgn
        elif m in ('ORBIT_L', 'ORBIT_R'):
            sgn = 1 if m == 'ORBIT_L' else -1
            ang = math.radians(70 * k) * (e - 0.5) * 2 * sgn
            c = A + Matrix.Rotation(ang, 3, 'Z') @ (B - A)
        elif m == 'VERTIGO':
            dist = D * (1 - 0.6 * k * e)
            c = A + u * dist
            lens = lens0 * dist / D
        return c, a, lens

    moving = s.move != 'STATIC'
    if moving:
        n = max(2, min(40, (f1 - f0) // 4 + 1))
        for j in range(n + 1):
            t = j / n
            f = f0 + (f1 - f0) * t
            c, a, lens = pose(t)
            cam.location = c
            cam.keyframe_insert("location", frame=f)
            if aim and s.move in ('TRUCK_L', 'TRUCK_R'):
                aim.location = a
                aim.keyframe_insert("location", frame=f)
            if s.move == 'VERTIGO':
                cam.data.lens = lens
                cam.data.keyframe_insert("lens", frame=f)
        set_linear(cam)
        set_linear(cam.data)
        if aim:
            set_linear(aim)
        c, a, lens = pose(0)
        cam.location, cam.data.lens = c, lens
        if aim:
            aim.location = a

    if s.shake > 0 and aim:
        # 手持感：晃瞄准点 = 镜头轻微摇摆；再晃一点点机身 = 呼吸感
        rnd = random.Random(hash(cam.name) & 0xffff)
        for ob, amp in ((aim, D * 0.012 * s.shake), (cam, D * 0.004 * s.shake)):
            if not (ob.animation_data and ob.animation_data.action):
                ob.keyframe_insert("location", frame=f0)
            for fc in fcurves_of(ob):
                if fc.data_path != "location":
                    continue
                mod = fc.modifiers.new('NOISE')
                mod.scale = 18 + rnd.random() * 10
                mod.strength = amp
                mod.phase = rnd.random() * 100
                mod.depth = 1


def shot_update(self, context):
    if not _BUSY[0]:
        rebuild(context.scene)


def jump_to_shot(context, i):
    p = P(context)
    if not (0 <= i < len(p.shots)):
        return
    f0, f1 = shot_ranges(p)[i]
    s = p.shots[i]
    context.scene.frame_set(int(f0 + (f1 - f0) * s.key))
    if s.camera:
        context.scene.camera = s.camera


def index_update(self, context):
    if not _BUSY[0]:
        jump_to_shot(context, self.shot_index)


def poll_cam(self, ob):
    return ob.type == 'CAMERA'


class XMC_Shot(PropertyGroup):
    name: StringProperty(name="名字", default="镜头", update=shot_update)
    camera: PointerProperty(name="摄像机", type=bpy.types.Object, poll=poll_cam, update=shot_update)
    length: IntProperty(name="时长(帧)", default=96, min=1, max=10000, update=shot_update)
    lens: EnumProperty(name="焦段", items=LENSES, default="35", update=shot_update)
    dof: BoolProperty(name="景深", default=True, update=shot_update)
    fstop: FloatProperty(name="光圈 F", default=2.0, min=0.5, max=32, step=10,
                         description="越小背景越虚", update=shot_update)
    move: EnumProperty(name="运镜", items=MOVES, default="PUSH", update=shot_update)
    amount: FloatProperty(name="幅度", default=0.5, min=0.0, max=1.0, update=shot_update)
    shake: FloatProperty(name="手持晃动", default=0.0, min=0.0, max=1.0, update=shot_update)
    key: FloatProperty(name="气氛图取第几帧", default=0.5, min=0.0, max=1.0, subtype='FACTOR',
                       description="批量出气氛图时取这个镜头的哪个时刻（0 = 开头，1 = 结尾）")


# ================================================================ 灯光

# 名字, 灯类型, 方位角(相对镜头,0=镜头这边), 仰角, 距离×半径, 亮度(W, 按半径 1m 算), 大小×半径, 颜色, 说明
LIGHT_TYPES = {
    'KEY':    ("主光", 'AREA', -40, 35, 3.0, 250, 1.2, (1.0, 0.93, 0.85), "侧前方的主照明"),
    'FILL':   ("补光", 'AREA', 55, 10, 3.5, 50, 2.5, (0.80, 0.88, 1.0), "另一侧的柔和暗补光"),
    'RIM':    ("轮廓光", 'AREA', 150, 30, 2.5, 400, 0.6, (0.85, 0.92, 1.0), "从背后勾边"),
    'TOP':    ("顶光", 'AREA', 0, 85, 2.5, 200, 1.0, (1.0, 0.97, 0.92), "正上方压下来，很有压迫感"),
    'UNDER':  ("底光", 'AREA', 10, -35, 2.0, 120, 0.8, (0.6, 1.0, 0.7), "从下往上打，恐怖片专用"),
    'WARM':   ("实景暖灯", 'POINT', -100, 5, 1.6, 60, 0.05, (1.0, 0.55, 0.20), "像油灯 / 篝火的小暖光"),
    'NEON_A': ("霓虹 粉", 'AREA', -120, 10, 2.0, 250, 0.15, (1.0, 0.10, 0.55), "细长的粉紫霓虹灯管"),
    'NEON_B': ("霓虹 青", 'AREA', 120, 10, 2.0, 250, 0.15, (0.05, 0.75, 1.0), "细长的青蓝霓虹灯管"),
    'BEAM':   ("神光光束", 'SPOT', 170, 60, 4.0, 1500, 0.05, (1.0, 0.95, 0.85), "窄聚光，开雾才看得到光柱"),
    'SUN':    ("太阳", 'SUN', -60, 25, 5.0, 4, 0.0, (1.0, 0.92, 0.80), "平行光，强度按勒克斯算"),
    'MOON':   ("月光", 'SUN', 140, 35, 5.0, 1.5, 0.0, (0.55, 0.68, 1.0), "冷蓝色逆光"),
}
LIGHT_ITEMS = [(k, v[0], v[8]) for k, v in LIGHT_TYPES.items()]

# 一键氛围：(灯, 亮度倍数, 颜色覆盖或 None) 列表, 雾密度, 雾颜色, 调色, 世界亮度, 世界颜色
MOODS = {
    'NOIR':    ("黑色电影", [('KEY', 1.6, (1.0, 0.98, 0.95)), ('RIM', 0.7, None)],
                0.0, (1, 1, 1), 'NOIR', 0.01, (1, 1, 1)),
    'NEON':    ("赛博霓虹", [('NEON_A', 1.2, None), ('NEON_B', 1.2, None), ('TOP', 0.15, (0.6, 0.4, 1.0))],
                0.02, (0.55, 0.45, 1.0), 'TEAL', 0.02, (0.15, 0.1, 0.3)),
    'GOLDEN':  ("黄昏逆光", [('SUN', 1.0, (1.0, 0.62, 0.30)), ('FILL', 0.6, (0.45, 0.6, 1.0)),
                            ('RIM', 1.2, (1.0, 0.6, 0.3))],
                0.015, (1.0, 0.75, 0.5), 'WARM', 0.15, (0.6, 0.7, 1.0)),
    'MOON':    ("冷月夜", [('MOON', 1.0, None), ('WARM', 0.8, None), ('FILL', 0.15, (0.4, 0.5, 1.0))],
                0.02, (0.4, 0.5, 0.8), 'COLD', 0.03, (0.2, 0.3, 0.6)),
    'HORROR':  ("恐怖底光", [('UNDER', 1.3, None), ('RIM', 0.5, (0.5, 1.0, 0.6))],
                0.03, (0.4, 0.55, 0.45), 'HORROR', 0.005, (0.3, 0.4, 0.35)),
    'EPIC':    ("史诗神光", [('BEAM', 1.0, None), ('RIM', 0.8, None), ('FILL', 0.25, (0.5, 0.6, 1.0))],
                0.05, (0.8, 0.85, 1.0), 'TEAL', 0.02, (0.3, 0.35, 0.5)),
    'STUDIO':  ("经典三点光", [('KEY', 1.0, None), ('FILL', 1.0, None), ('RIM', 1.0, None)],
                0.0, (1, 1, 1), 'NONE', 0.05, (1, 1, 1)),
}
MOOD_ITEMS = [(k, v[0], "") for k, v in MOODS.items()]


def light_groups():
    return [c for c in light_root().children]


def group_lights(c):
    return [o for o in c.all_objects if o.type == 'LIGHT']


def active_group(context):
    p = P(context)
    c = bpy.data.collections.get(p.active_group)
    if c is None or c.name not in [g.name for g in light_root().children]:
        gs = light_groups()
        c = gs[0] if gs else new_group("主灯组")
        p.active_group = c.name
    return c


def new_group(name):
    c = bpy.data.collections.new(GROUP_PREFIX + name)
    light_root().children.link(c)
    c["xmc_power"] = 1.0
    return c


def view_dir(context):
    """现在镜头朝哪看（方位角 0 = 镜头这一侧）。没摄像机就用视图。"""
    cam = context.scene.camera
    if cam:
        d = cam.matrix_world.to_quaternion() @ Vector((0, 0, -1))
    else:
        rv3d = getattr(context, "region_data", None)
        d = (rv3d.view_rotation @ Vector((0, 0, -1))) if rv3d else Vector((0, 1, 0))
    d.z = 0
    if d.length < 1e-4:
        d = Vector((0, 1, 0))
    return d.normalized()


def add_light(context, kind, coll, mult=1.0, color=None):
    name, ltype, az, el, dist, power, size, col, _ = LIGHT_TYPES[kind]
    center, rad = subject(context)
    back = -view_dir(context)                     # 从主体指向镜头
    base_az = math.degrees(math.atan2(back.y, back.x))
    a, e = math.radians(base_az + az), math.radians(el)
    pos = center + Vector((math.cos(a) * math.cos(e), math.sin(a) * math.cos(e), math.sin(e))) * rad * dist
    ld = bpy.data.lights.new("XMC_" + name, ltype)
    ld.color = color or col
    if ltype == 'SUN':
        ld.energy = power * mult
        ld.angle = math.radians(1.5)
    else:
        ld.energy = power * mult * rad * rad      # 主体越大灯越亮，看起来一致
    if ltype == 'AREA':
        if kind.startswith('NEON'):
            ld.shape = 'RECTANGLE'
            ld.size, ld.size_y = rad * 2.2, rad * size
        else:
            ld.shape = 'DISK'
            ld.size = rad * size
    elif ltype in ('POINT', 'SPOT'):
        ld.shadow_soft_size = rad * size
    if ltype == 'SPOT':
        ld.spot_size = math.radians(18)
        ld.spot_blend = 0.4
    ob = bpy.data.objects.new("XMC_" + name, ld)
    coll.objects.link(ob)
    ob.location = pos
    look_at(ob, center)
    ob["xmc_kind"] = kind
    return ob


# ================================================================ 雾 / 世界

def world_nodes(scene):
    w = scene.world
    if w is None:
        w = bpy.data.worlds.new("XMC_World")
        scene.world = w
    try:
        w.use_nodes = True
    except Exception:
        pass
    return w.node_tree


def apply_world(scene):
    p = scene.xmc
    if not p.world_on:
        return
    nt = world_nodes(scene)
    N = nt.nodes
    out = next((n for n in N if n.type == 'OUTPUT_WORLD'), None) or N.new('ShaderNodeOutputWorld')
    if p.env_mode == 'OUTDOOR':
        try:
            apply_outdoor(scene, nt, out)
        except Exception as e:
            print("XM_Cinema 室外环境出错：", e)
    else:
        for n in list(N):
            if n.name.startswith("XMC_Sky"):
                N.remove(n)
        bg = N.get("XMC_BG")
        if bg is None:
            bg = N.new('ShaderNodeBackground')
            bg.name, bg.location = "XMC_BG", (out.location.x - 250, out.location.y + 80)
        bg.inputs['Color'].default_value = (*p.world_color, 1.0)
        bg.inputs['Strength'].default_value = p.world_strength
        nt.links.new(bg.outputs[0], out.inputs['Surface'])
        for name in ("XMC_地面", "XMC_云影"):
            ob = bpy.data.objects.get(name)
            if ob:
                ob.hide_render = ob.hide_viewport = True
        og = bpy.data.collections.get(GROUP_PREFIX + "室外")
        if og:
            og.hide_render = og.hide_viewport = True
    vol = N.get("XMC_Fog")
    _fog_box(p)
    if p.env_mode == 'OUTDOOR' and vol is not None:
        N.remove(vol)
        vol = None
    if p.fog > 0 and p.env_mode != 'OUTDOOR':
        if vol is None:
            vol = N.new('ShaderNodeVolumePrincipled')
            vol.name, vol.location = "XMC_Fog", (out.location.x - 250, out.location.y - 200)
        vol.inputs['Color'].default_value = (*p.fog_color, 1.0)
        vol.inputs['Density'].default_value = p.fog * p.fog * 0.6
        vol.inputs['Anisotropy'].default_value = 0.5   # 向前散射：逆光时光柱更明显
        nt.links.new(vol.outputs[0], out.inputs['Volume'])
        try:
            scene.eevee.volumetric_tile_size = '4'
            scene.eevee.volumetric_end = 500
        except Exception:
            pass
    elif vol is not None:
        N.remove(vol)


def _fog_box(p):
    """室外的雾：一个包住场景的体积盒子（世界体积和物理天空一起用会出问题）。"""
    ob = bpy.data.objects.get("XMC_雾")
    if p.env_mode != 'OUTDOOR' or p.fog <= 0:
        if ob:
            ob.hide_render = ob.hide_viewport = True
        return
    rad = float(p.get("_rad", 1.0))
    zmin = float(p.get("_zmin", 0.0))
    if ob is None:
        me = bpy.data.meshes.new("XMC_雾")
        v = [(x, y, z) for z in (0, 1) for y in (-1, 1) for x in (-1, 1)]
        f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        me.from_pydata(v, [], f)
        ob = bpy.data.objects.new("XMC_雾", me)
        root_coll().objects.link(ob)
        ob.display_type = 'BOUNDS'
    ob.hide_render = ob.hide_viewport = False
    ob.hide_select = True
    c = bounds([o for o in bpy.context.scene.objects if o.type == 'MESH' and not o.name.startswith("XMC_")
                and o.visible_get()])[0] if bpy.context.scene.objects else Vector((0, 0, 0))
    ob.location = (c.x, c.y, zmin - rad * 0.2)
    ob.scale = (rad * 30, rad * 30, rad * 14)
    m, nt = _mat("XMC_雾")
    N, L = nt.nodes, nt.links.new
    o = N.new('ShaderNodeOutputMaterial'); o.location = (300, 0)
    v = N.new('ShaderNodeVolumePrincipled'); v.location = (0, 0)
    v.inputs['Color'].default_value = (*p.fog_color, 1.0)
    v.inputs['Density'].default_value = p.fog * p.fog * 0.6 / max(rad, 0.05)
    v.inputs['Anisotropy'].default_value = 0.6
    L(v.outputs[0], o.inputs['Volume'])
    ob.data.materials.clear()
    ob.data.materials.append(m)


def world_update(self, context):
    apply_world(context.scene)


# ================================================================ 室外：时间、天气、天空、地面、云影

WEATHERS = [
    ('CLEAR', "晴天", "干净的蓝天，太阳硬朗"),
    ('HAZY', "薄雾", "空气有点脏，远处发白，很有纵深"),
    ('OVERCAST', "阴天", "太阳躲在云后面，影子又软又淡"),
    ('FOGGY', "大雾", "雾气很重，只看得清近处"),
    ('GOLDEN', "黄金时刻", "日落前，暖金色的低角度阳光"),
    ('BLUE', "蓝调时刻", "太阳刚落山，天是深蓝色"),
    ('NIGHT', "月夜", "月光加星空，适合配霓虹和路灯"),
    ('BACKLIT', "逆光街头", "太阳转到人物背后、对着镜头：头发和肩膀一圈暖色轮廓光，背景被光雾吃掉，正面冷色补光"),
]
# 时间, 阴天程度, 远景雾, 体积雾, 云影, 调色
WEATHER_SET = {
    'CLEAR':    (10.0, 0.0, 0.2, 0.0, 0.35, 'TEAL'),
    'HAZY':     (15.0, 0.15, 0.6, 0.2, 0.2, 'WARM'),
    'OVERCAST': (13.0, 0.85, 0.45, 0.0, 0.0, 'BLEACH'),
    'FOGGY':    (9.0, 0.7, 0.8, 0.6, 0.0, 'COLD'),
    'GOLDEN':   (17.6, 0.0, 0.3, 0.12, 0.3, 'WARM'),
    'BLUE':     (18.9, 0.0, 0.35, 0.2, 0.0, 'COLD'),
    'NIGHT':    (23.0, 0.0, 0.3, 0.25, 0.0, 'COLD'),
    'BACKLIT':  (16.9, 0.0, 0.45, 0.2, 0.0, 'WARM'),
}

GROUNDS = [('NONE', "不要地面", ""), ('DIRT', "土地", ""), ('GRASS', "草地", ""),
           ('ASPHALT', "湿柏油路", "有水洼，会反光，夜景和霓虹最出片"), ('SAND', "沙地", ""),
           ('CONCRETE', "水泥地", "")]


def kelvin(k):
    """色温 → RGB（近似黑体），亮度归一。"""
    t = k / 100.0
    r = 255 if t <= 66 else 329.7 * ((t - 60) ** -0.1332)
    g = 99.47 * math.log(t) - 161.12 if t <= 66 else 288.12 * ((t - 60) ** -0.0755)
    b = 255 if t >= 66 else (0 if t <= 19 else 138.52 * math.log(t - 10) - 305.04)
    c = [min(max(v, 0), 255) / 255 for v in (r, g, b)]
    m = max(c)
    return tuple(v / m for v in c)


def sun_state(p):
    """按时间算太阳：返回 (仰角度数, 方位角度数, 朝太阳的方向向量)。"""
    t = p.time_of_day
    elev = 62 * math.sin(math.pi * (t - 6) / 12)            # 6 点升、12 点最高、18 点落
    az = p.sun_heading + (t - 12) * 13                       # 一天里从一边扫到另一边
    e, a = math.radians(elev), math.radians(az)
    d = Vector((math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)))
    return elev, az, d


def sun_look(p):
    """按太阳高度给：阳光颜色、阳光强度、天空强度、夜晚程度、远景雾颜色。"""
    elev, _, _ = sun_state(p)
    day = smooth((elev + 4) / 14)                            # 地平线下 4° 开始亮，10° 完全白天
    night = 1 - smooth((elev + 10) / 10)
    k = 1900 + 4100 * smooth(elev / 35)                      # 低角度暖、高角度白
    col = kelvin(k)
    oc = p.overcast
    if oc > 0:                                               # 阴天：颜色往中性灰白靠
        col = tuple(c + (0.9 - c) * oc * 0.8 for c in col)
    energy = (0.9 + 2.3 * smooth(elev / 30)) * smooth((elev + 1) / 7) * (1 - 0.85 * oc) * p.sun_power
    sky = 0.18 * day * (0.45 + 0.55 * smooth(elev / 30)) * (1 - 0.4 * oc) * p.sky_power
    # 远景雾颜色：白天蓝白、低太阳偏暖、夜里深蓝
    warm = 1 - smooth(elev / 25)
    haze = tuple((0.55 + 0.35 * warm * r) * (0.25 + 0.75 * day) for r in (1.0, 0.75, 0.55))
    haze = tuple(h * (1 - warm) + h * warm for h in haze)
    blue = (0.50 * day + 0.012, 0.62 * day + 0.016, 0.85 * day + 0.03)
    haze = tuple(b * (1 - warm * day) + h * warm * day for b, h in zip(blue, haze))
    if oc > 0:
        g = sum(haze) / 3
        haze = tuple(h + (g - h) * oc for h in haze)
    return col, energy, sky, day, night, haze


def _outdoor_group():
    g = bpy.data.collections.get(GROUP_PREFIX + "室外")
    if g is None or g.name not in [c.name for c in light_root().children]:
        g = new_group("室外")
    return g


def _managed_light(group, name, ltype):
    ob = bpy.data.objects.get(name)
    if ob is None or ob.type != 'LIGHT':
        ld = bpy.data.lights.new(name, ltype)
        ob = bpy.data.objects.new(name, ld)
        group.objects.link(ob)
        ob["xmc_kind"] = "OUTDOOR"
    return ob


def _subject_all():
    objs = [o for o in bpy.context.scene.objects
            if o.type == 'MESH' and not o.name.startswith("XMC_") and o.visible_get()]
    if not objs:
        return Vector((0, 0, 0)), 1.0, 0.0
    c, r = bounds(objs)
    zmin = min((o.matrix_world @ Vector(v)).z for o in objs for v in o.bound_box)
    return c, r, zmin


def apply_outdoor(scene, nt, out):
    p = scene.xmc
    N, L = nt.nodes, nt.links.new
    elev, az, d = sun_state(p)
    col, energy, sky_s, day, night, haze = sun_look(p)
    center, rad, zmin = _subject_all()
    p["_rad"], p["_zmin"] = rad, zmin

    for n in ("XMC_BG",):
        if N.get(n):
            N.remove(N[n])

    def node(name, typ, loc):
        n = N.get(name)
        if n is None or n.bl_idname != typ:
            if n:
                N.remove(n)
            n = N.new(typ)
            n.name = name
        n.location = loc
        return n
    x0, y0 = out.location.x, out.location.y
    sky = node("XMC_SkyTex", 'ShaderNodeTexSky', (x0 - 900, y0 + 200))
    for t in ('MULTIPLE_SCATTERING', 'NISHITA'):
        try:
            sky.sky_type = t
            break
        except Exception:
            continue
    sky.sun_disc = False                    # 太阳圆盘交给真的太阳灯，免得两个太阳
    sky.sun_elevation = math.radians(max(elev, 0.5))
    sky.sun_rotation = math.radians(az)
    sky.altitude = 100.0
    for a, v in (('air_density', 1.0), ('aerosol_density', 1.0 + 4 * p.haze), ('dust_density', 1.0 + 4 * p.haze)):
        if hasattr(sky, a):
            try:
                setattr(sky, a, v)
            except Exception:
                pass
    bg_day = node("XMC_SkyDay", 'ShaderNodeBackground', (x0 - 650, y0 + 200))
    L(sky.outputs[0], bg_day.inputs['Color'])
    bg_day.inputs['Strength'].default_value = sky_s
    # 阴天：叠一层灰白的天光
    bg_oc = node("XMC_SkyOvercast", 'ShaderNodeBackground', (x0 - 650, y0 + 50))
    bg_oc.inputs['Color'].default_value = (0.7, 0.74, 0.8, 1)
    bg_oc.inputs['Strength'].default_value = 0.45 * p.overcast * (0.15 + 0.85 * day)
    # 夜空 + 星星
    tc = node("XMC_SkyCoord", 'ShaderNodeTexCoord', (x0 - 1300, y0 - 200))
    nz = node("XMC_SkyStarNoise", 'ShaderNodeTexNoise', (x0 - 1100, y0 - 200))
    nz.inputs['Scale'].default_value = 500.0
    try:
        nz.inputs['Detail'].default_value = 0.0
    except Exception:
        pass
    L(tc.outputs['Generated'], nz.inputs['Vector'])
    mr = node("XMC_SkyStarMask", 'ShaderNodeMapRange', (x0 - 900, y0 - 200))
    mr.inputs['From Min'].default_value = 0.78
    mr.inputs['From Max'].default_value = 0.81
    L(nz.outputs['Fac'], mr.inputs['Value'])
    stars = node("XMC_SkyStarMul", 'ShaderNodeMath', (x0 - 750, y0 - 200))
    stars.operation = 'MULTIPLY'
    stars.inputs[1].default_value = 0.6 * night * (1 if p.stars else 0) * (1 - p.overcast)
    L(mr.outputs['Result'], stars.inputs[0])
    nb = node("XMC_SkyNightAdd", 'ShaderNodeMath', (x0 - 600, y0 - 200))
    nb.operation = 'ADD'
    nb.inputs[1].default_value = 0.0
    L(stars.outputs[0], nb.inputs[0])
    bg_night = node("XMC_SkyNight", 'ShaderNodeBackground', (x0 - 450, y0 - 150))
    comb = node("XMC_SkyNightCol", 'ShaderNodeMix', (x0 - 500, y0 - 300))
    comb.data_type = 'RGBA'
    comb.blend_type = 'ADD'
    _sock(comb.inputs, 'Factor', 'VALUE').default_value = 1.0
    _sock(comb.inputs, 'A', 'RGBA').default_value = (0.006, 0.009, 0.02, 1)
    L(nb.outputs[0], _sock(comb.inputs, 'B', 'RGBA'))
    L(_sock(comb.outputs, 'Result', 'RGBA'), bg_night.inputs['Color'])
    bg_night.inputs['Strength'].default_value = 1.0 * (1 - day * 0.95)
    a1 = node("XMC_SkyAdd1", 'ShaderNodeAddShader', (x0 - 300, y0 + 100))
    a2 = node("XMC_SkyAdd2", 'ShaderNodeAddShader', (x0 - 150, y0 + 50))
    L(bg_day.outputs[0], a1.inputs[0])
    L(bg_oc.outputs[0], a1.inputs[1])
    L(a1.outputs[0], a2.inputs[0])
    L(bg_night.outputs[0], a2.inputs[1])
    L(a2.outputs[0], out.inputs['Surface'])

    # 太阳和月亮：放在「室外」灯组里，灯组面板里一样能开关、调亮暗
    g = _outdoor_group()
    g.hide_render = g.hide_viewport = False
    sun = _managed_light(g, "XMC_太阳", 'SUN')
    sun.data.color = col
    sun.data.energy = energy
    sun.data.angle = math.radians(0.6 + 30 * p.overcast)
    sun.hide_render = sun.hide_viewport = energy <= 0.001
    sun.location = center + d * rad * 6
    sun.rotation_euler = (-d).to_track_quat('-Z', 'Y').to_euler()
    moon = _managed_light(g, "XMC_月亮", 'SUN')
    ma = math.radians(p.sun_heading + 160)
    md = Vector((math.sin(ma) * 0.75, math.cos(ma) * 0.75, 0.66))
    moon.data.color = (0.55, 0.68, 1.0)
    moon.data.energy = 0.35 * night * (1 - 0.8 * p.overcast)
    moon.data.angle = math.radians(1.0)
    moon.hide_render = moon.hide_viewport = night < 0.02
    moon.location = center + md * rad * 6
    moon.rotation_euler = (-md).to_track_quat('-Z', 'Y').to_euler()

    _apply_ground(p, center, rad, zmin)
    _apply_clouds(p, center, rad, zmin, d)
    # 远景雾要用深度通道
    try:
        bpy.context.view_layer.use_pass_z = True
    except Exception:
        pass
    # 对着太阳看时，空气被阳光照透，雾是暖的、亮的
    cam = scene.camera
    if cam is not None:
        f = cam.matrix_world.to_quaternion() @ Vector((0, 0, -1))
        dh, fh = Vector((d.x, d.y, 0)), Vector((f.x, f.y, 0))
        if dh.length > 1e-4 and fh.length > 1e-4:
            toward = max(0.0, dh.normalized().dot(fh.normalized())) ** 2 * smooth((elev + 2) / 6)
            glow = tuple(c * (0.9 + 0.5 * p.sun_power / 2) for c in col)
            haze = tuple(h + (g - h) * toward * 0.75 for h, g in zip(haze, glow))
    p["_haze"] = list(haze)


def _mat(name):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    try:
        m.use_nodes = True
    except Exception:
        pass
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    return m, nt


GROUND_LOOK = {   # 颜色A, 颜色B, 粗糙度, 凹凸, 纹理大小(×半径)
    'DIRT':     ((0.13, 0.09, 0.06), (0.23, 0.17, 0.11), 0.95, 0.35, 0.6),
    'GRASS':    ((0.03, 0.07, 0.02), (0.08, 0.15, 0.04), 0.85, 0.3, 0.4),
    'ASPHALT':  ((0.015, 0.015, 0.017), (0.04, 0.04, 0.045), 0.55, 0.15, 0.8),
    'SAND':     ((0.42, 0.33, 0.22), (0.55, 0.45, 0.32), 0.9, 0.2, 1.2),
    'CONCRETE': ((0.22, 0.22, 0.21), (0.33, 0.32, 0.30), 0.8, 0.12, 1.0),
}


def _apply_ground(p, center, rad, zmin):
    ob = bpy.data.objects.get("XMC_地面")
    if p.ground == 'NONE':
        if ob:
            ob.hide_render = ob.hide_viewport = True
        return
    if ob is None:
        me = bpy.data.meshes.new("XMC_地面")
        me.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
        ob = bpy.data.objects.new("XMC_地面", me)
        root_coll().objects.link(ob)
    ob.hide_render = ob.hide_viewport = False
    ob.hide_select = True
    ob.location = (center.x, center.y, zmin)
    ob.scale = (rad * 120, rad * 120, 1)
    ca, cb, rough, bump, sc = GROUND_LOOK[p.ground]
    m, nt = _mat("XMC_地面_" + p.ground)
    N, L = nt.nodes, nt.links.new
    o = N.new('ShaderNodeOutputMaterial'); o.location = (600, 0)
    bs = N.new('ShaderNodeBsdfPrincipled'); bs.location = (300, 0)
    tc = N.new('ShaderNodeTexCoord'); tc.location = (-900, 0)
    mp = N.new('ShaderNodeMapping'); mp.location = (-700, 0)
    mp.inputs['Scale'].default_value = (1 / (rad * sc),) * 3
    L(tc.outputs['Object'], mp.inputs['Vector'])
    # Object 坐标被地面的缩放压扁了，用 Generated 更稳：换成世界坐标
    geo = N.new('ShaderNodeNewGeometry'); geo.location = (-900, -200)
    L(geo.outputs['Position'], mp.inputs['Vector'])
    big = N.new('ShaderNodeTexNoise'); big.location = (-450, 150)
    big.inputs['Scale'].default_value = 0.8
    big.inputs['Detail'].default_value = 6
    L(mp.outputs['Vector'], big.inputs['Vector'])
    fine = N.new('ShaderNodeTexNoise'); fine.location = (-450, -150)
    fine.inputs['Scale'].default_value = 25
    fine.inputs['Detail'].default_value = 8
    L(mp.outputs['Vector'], fine.inputs['Vector'])
    mx = N.new('ShaderNodeMix'); mx.data_type = 'RGBA'; mx.location = (0, 150)
    _sock(mx.inputs, 'A', 'RGBA').default_value = (*ca, 1)
    _sock(mx.inputs, 'B', 'RGBA').default_value = (*cb, 1)
    L(big.outputs['Fac'], _sock(mx.inputs, 'Factor', 'VALUE'))
    L(_sock(mx.outputs, 'Result', 'RGBA'), bs.inputs['Base Color'])
    bp = N.new('ShaderNodeBump'); bp.location = (0, -200)
    bp.inputs['Strength'].default_value = bump
    bp.inputs['Distance'].default_value = rad * 0.01
    L(fine.outputs['Fac'], bp.inputs['Height'])
    L(bp.outputs['Normal'], bs.inputs['Normal'])
    if p.ground == 'ASPHALT':
        # 水洼：大噪点低的地方变成光滑的水面，颜色也更深
        mr = N.new('ShaderNodeMapRange'); mr.location = (-150, 0)
        mr.inputs['From Min'].default_value = 0.42
        mr.inputs['From Max'].default_value = 0.47
        mr.inputs['To Min'].default_value = 0.03
        mr.inputs['To Max'].default_value = rough
        L(big.outputs['Fac'], mr.inputs['Value'])
        L(mr.outputs['Result'], bs.inputs['Roughness'])
    else:
        bs.inputs['Roughness'].default_value = rough
    L(bs.outputs[0], o.inputs['Surface'])
    ob.data.materials.clear()
    ob.data.materials.append(m)


def _apply_clouds(p, center, rad, zmin, d):
    ob = bpy.data.objects.get("XMC_云影")
    if p.clouds <= 0 or p.time_of_day < 5.5 or p.time_of_day > 19:
        if ob:
            ob.hide_render = ob.hide_viewport = True
        return
    if ob is None:
        me = bpy.data.meshes.new("XMC_云影")
        me.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
        ob = bpy.data.objects.new("XMC_云影", me)
        root_coll().objects.link(ob)
        for a in ('visible_camera', 'visible_diffuse', 'visible_glossy', 'visible_transmission',
                  'visible_volume_scatter'):
            try:
                setattr(ob, a, False)
            except Exception:
                pass
        ob.display_type = 'WIRE'
    ob.hide_render = False
    ob.hide_viewport = False                 # 线框显示；摄像机看不到它，只投影
    ob.hide_select = True
    ob.location = (center.x, center.y, zmin + rad * 12)
    ob.scale = (rad * 160, rad * 160, 1)
    m, nt = _mat("XMC_云影")
    for a, v in (('blend_method', 'HASHED'), ('surface_render_method', 'DITHERED'), ('use_transparent_shadow', True)):
        try:
            setattr(m, a, v)
        except Exception:
            pass
    N, L = nt.nodes, nt.links.new
    o = N.new('ShaderNodeOutputMaterial'); o.location = (600, 0)
    geo = N.new('ShaderNodeNewGeometry'); geo.location = (-900, 0)
    mp = N.new('ShaderNodeMapping'); mp.location = (-700, 0)
    mp.inputs['Scale'].default_value = (1 / (rad * 6),) * 3
    try:   # 云慢慢飘
        drv = mp.inputs['Location'].driver_add("default_value", 0).driver
        drv.type = 'SCRIPTED'
        drv.expression = "frame*%.5f" % (0.004 * p.cloud_speed)
    except Exception:
        pass
    L(geo.outputs['Position'], mp.inputs['Vector'])
    nz = N.new('ShaderNodeTexNoise'); nz.location = (-450, 0)
    nz.inputs['Scale'].default_value = 1.0
    nz.inputs['Detail'].default_value = 5
    L(mp.outputs['Vector'], nz.inputs['Vector'])
    mr = N.new('ShaderNodeMapRange'); mr.location = (-200, 0)
    cut = 0.62 - 0.22 * p.clouds
    mr.inputs['From Min'].default_value = cut
    mr.inputs['From Max'].default_value = cut + 0.08
    mr.inputs['To Min'].default_value = 0.0
    mr.inputs['To Max'].default_value = 0.85
    L(nz.outputs['Fac'], mr.inputs['Value'])
    tr = N.new('ShaderNodeBsdfTransparent'); tr.location = (100, 100)
    df = N.new('ShaderNodeBsdfDiffuse'); df.location = (100, -100)
    df.inputs['Color'].default_value = (0, 0, 0, 1)
    ms = N.new('ShaderNodeMixShader'); ms.location = (350, 0)
    L(mr.outputs['Result'], ms.inputs['Fac'])
    L(tr.outputs[0], ms.inputs[1])
    L(df.outputs[0], ms.inputs[2])
    L(ms.outputs[0], o.inputs['Surface'])
    ob.data.materials.clear()
    ob.data.materials.append(m)


class XMC_OT_weather(Operator):
    bl_idname = "xmc.weather"
    bl_label = "套用天气"
    bl_description = "时间、阴晴、远景雾、体积雾、云影和调色一起配好；套用以后每一项都还能自己再调"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = P(context)
        t, oc, hz, fog, cl, grade = WEATHER_SET[p.weather]
        _BUSY[0] = True
        try:
            p.env_mode = 'OUTDOOR'
            p.time_of_day, p.overcast, p.haze, p.fog, p.clouds = t, oc, hz, fog, cl
            p.sun_power = p.sky_power = 1.0
            p.stars = p.weather == 'NIGHT'
            p.grade = grade
            p.fog_color = (0.75, 0.8, 0.9) if p.weather != 'GOLDEN' else (1.0, 0.8, 0.6)
            if p.ground == 'NONE':
                p.ground = 'ASPHALT' if p.weather == 'NIGHT' else 'DIRT'
        finally:
            _BUSY[0] = False
        if p.weather == 'BACKLIT':
            _BUSY[0] = True
            try:
                aim_sun(context, 'BACK')
                p.sun_power, p.sky_power = 2.6, 0.55
                p.bloom, p.bloom_threshold = 0.6, 0.8
                p.saturation, p.grain, p.vignette = 1.0, 0.25, 0.3
                p.grade_amount = 0.6
                if p.shots:
                    p.shots[p.shot_index].fstop = 2.0
            finally:
                _BUSY[0] = False
            rebuild(context.scene)
            _backlit_fill(context)
        apply_world(context.scene)
        apply_post(context.scene)
        return {'FINISHED'}


def _view_forward(context):
    """当前镜头朝哪看（水平方向）。没有摄像机就用 3D 视图。"""
    cam = context.scene.camera
    if cam:
        f = cam.matrix_world.to_quaternion() @ Vector((0, 0, -1))
    else:
        rv3d = getattr(context, "region_data", None)
        f = (rv3d.view_rotation @ Vector((0, 0, -1))) if rv3d else Vector((0, 1, 0))
    f.z = 0
    return f.normalized() if f.length > 1e-4 else Vector((0, 1, 0))


def aim_sun(context, mode):
    """按镜头方向转太阳：BACK 逆光（太阳在主体背后、对着镜头），SIDE 侧光，FRONT 顺光。"""
    p = P(context)
    f = _view_forward(context)
    target = math.degrees(math.atan2(f.x, f.y))           # 朝太阳的方位 = 镜头前方
    target += {'BACK': 8, 'SIDE': 80, 'FRONT': 160}[mode]  # 稍微偏一点，避免太正、太平
    p.sun_heading = (target - (p.time_of_day - 12) * 13) % 360


def _backlit_fill(context):
    """逆光时正面会太黑：在镜头这一侧加一盏冷色大面积补光（只加一次）。"""
    g = _outdoor_group()
    for o in group_lights(g):
        if o.get("xmc_kind") == "BACKLIT_FILL":
            return
    ob = add_light(context, 'FILL', g, 0.3, (0.62, 0.74, 1.0))
    ob["xmc_kind"] = "BACKLIT_FILL"


class XMC_OT_sun_aim(Operator):
    bl_idname = "xmc.sun_aim"
    bl_label = "转太阳"
    bl_options = {'REGISTER', 'UNDO'}
    mode: StringProperty()

    @classmethod
    def description(cls, context, props):
        return {'BACK': "逆光：太阳转到主体背后、对着镜头，出轮廓光和光雾",
                'SIDE': "侧光：太阳从侧面打，明暗对比最强",
                'FRONT': "顺光：太阳在镜头这一侧，主体被照亮、影子往后倒"}.get(props.mode, "")

    def execute(self, context):
        aim_sun(context, self.mode)
        return {'FINISHED'}


def outdoor_update(self, context):
    if _BUSY[0]:
        return
    apply_world(context.scene)
    apply_post(context.scene)


def _haze(scene, p, ng, rl, src, x):
    """远景雾（大气透视）：按深度把远处往雾色上推，天空本身不动。"""
    N, L = ng.nodes, ng.links.new
    dep = rl.outputs.get('Depth') or rl.outputs.get('Z')
    if dep is None or not dep.enabled:
        return src
    rad = float(p.get("_rad", 1.0))
    col = p.get("_haze", [0.5, 0.6, 0.8])
    start, rng = rad * 3, rad * 90
    a = _math(N, 'SUBTRACT', "XMC_HazeA", (x, -300), v1=start)
    L(dep, a.inputs[0])
    b = _math(N, 'DIVIDE', "XMC_HazeB", (x + 120, -300), v1=rng, clamp=True)
    L(a.outputs[0], b.inputs[0])
    c = _math(N, 'POWER', "XMC_HazeC", (x + 240, -300), v1=0.7)
    L(b.outputs[0], c.inputs[0])
    sk = _math(N, 'LESS_THAN', "XMC_HazeSky", (x + 120, -450), v1=rad * 5000)   # 天空的深度是无限远
    L(dep, sk.inputs[0])
    f = _math(N, 'MULTIPLY', "XMC_HazeF", (x + 360, -350))
    L(c.outputs[0], f.inputs[0])
    L(sk.outputs[0], f.inputs[1])
    f2 = _math(N, 'MULTIPLY', "XMC_HazeF2", (x + 480, -350), v1=0.92 * p.haze)
    L(f.outputs[0], f2.inputs[0])
    _, fac, A, B, out = _mix(N, 'MIX', "XMC_HazeMix", (x + 600, 0))
    L(f2.outputs[0], fac)
    L(src, A)
    B.default_value = (*col[:3], 1.0)
    return out


# ================================================================ 画面（合成器后期）

GRADES = {   # lift, gamma, gain, 饱和度
    'NONE':   ((1, 1, 1), (1, 1, 1), (1, 1, 1), 1.0),
    'TEAL':   ((0.93, 1.0, 1.08), (1.0, 1.0, 1.0), (1.08, 1.0, 0.90), 1.1),
    'COLD':   ((0.92, 0.98, 1.10), (0.98, 1.0, 1.04), (0.92, 1.0, 1.10), 0.85),
    'WARM':   ((1.08, 1.02, 0.88), (1.03, 1.0, 0.95), (1.10, 1.02, 0.85), 0.8),
    'BLEACH': ((1.0, 1.0, 1.0), (0.95, 0.95, 0.95), (1.05, 1.05, 1.05), 0.45),
    'HORROR': ((0.94, 1.05, 0.95), (1.0, 1.03, 0.97), (0.95, 1.05, 0.90), 0.65),
    'NOIR':   ((0.95, 0.95, 0.95), (0.95, 0.95, 0.95), (1.08, 1.08, 1.08), 0.0),
}
GRADE_ITEMS = [('NONE', "不调色", ""), ('TEAL', "青橙大片", "暗部偏青、亮部偏橙，好莱坞标配"),
               ('COLD', "冷蓝科幻", ""), ('WARM', "暖黄怀旧", ""), ('BLEACH', "漂白低饱和", "战争片那种冷硬感"),
               ('HORROR', "阴森绿调", ""), ('NOIR', "黑白", "")]

FLARES = [('NONE', "不要", ""), ('ANAMORPHIC', "变形宽银幕拉丝", "高光拉出一条横向蓝色光线，科幻片最爱"),
          ('GHOSTS', "镜头光斑", "逆光时画面里飘一串光圈"), ('STAR', "星芒", "高光变成十字星")]


def comp_tree(scene):
    """合成器节点树：兼容 4.x（scene.node_tree）和 5.x（compositing_node_group）。"""
    if hasattr(scene, "compositing_node_group"):
        ng = scene.compositing_node_group
        if ng is None:
            ng = bpy.data.node_groups.new("XMC_Compositor", 'CompositorNodeTree')
            scene.compositing_node_group = ng
        if not any(getattr(i, "item_type", "") == 'SOCKET' and i.in_out == 'OUTPUT'
                   for i in ng.interface.items_tree):
            ng.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
        out = next((n for n in ng.nodes if n.type == 'GROUP_OUTPUT'), None)
        if out is None:
            out = ng.nodes.new('NodeGroupOutput')
        out_sock = out.inputs[0]
    else:
        scene.use_nodes = True
        ng = scene.node_tree
        out = next((n for n in ng.nodes if n.type == 'COMPOSITE'), None) \
            or ng.nodes.new('CompositorNodeComposite')
        out_sock = out.inputs['Image']
    rl = next((n for n in ng.nodes if n.type == 'R_LAYERS'), None)
    if rl is None:
        rl = ng.nodes.new('CompositorNodeRLayers')
        rl.location = (-400, 0)
    out.location = (3200, 0)
    return ng, rl, out_sock


def _new(N, name, loc, *types):
    for t in types:
        try:
            n = N.new(t)
            n.name, n.label, n.location = name, name, loc
            return n
        except Exception:
            continue
    raise RuntimeError("没有节点：" + "/".join(types))


def _mix(N, blend, name, loc):
    """返回 (节点, 系数, A, B, 输出)。4.x 是 MixRGB，5.x 是通用 Mix。"""
    try:
        n = N.new('CompositorNodeMixRGB')
        n.blend_type = blend
        n.name, n.location = name, loc
        return n, n.inputs[0], n.inputs[1], n.inputs[2], n.outputs[0]
    except Exception:
        n = N.new('ShaderNodeMix')
        n.data_type = 'RGBA'
        n.blend_type = blend
        n.clamp_result = False
        n.name, n.location = name, loc
        return (n, _sock(n.inputs, 'Factor', 'VALUE'), _sock(n.inputs, 'A', 'RGBA'),
                _sock(n.inputs, 'B', 'RGBA'), _sock(n.outputs, 'Result', 'RGBA'))


def _math(N, op, name, loc, v0=None, v1=None, clamp=False):
    n = _new(N, name, loc, 'CompositorNodeMath', 'ShaderNodeMath')
    n.operation, n.use_clamp = op, clamp
    if v0 is not None:
        n.inputs[0].default_value = v0
    if v1 is not None:
        n.inputs[1].default_value = v1
    return n


def _blur(node, px):
    s = node.inputs.get('Size')
    if s is not None and s.type == 'VECTOR':
        try:
            s.default_value = (px, px)
        except Exception:
            s.default_value = (px, px, 0)
    else:
        try:
            node.filter_type = 'GAUSS'
        except Exception:
            pass
        node.size_x = node.size_y = int(round(px))


def _vec(node, sock, attrs, val):
    s = node.inputs.get(sock)
    if s is not None:
        try:
            s.default_value = val
        except Exception:
            s.default_value = (*val, 0.0)
    else:
        for a, v in zip(attrs, val):
            setattr(node, a, v)


def long_px(scene):
    r = scene.render
    return max(r.resolution_x, r.resolution_y) * r.resolution_percentage / 100.0


def _glare(N, name, x, kind, p):
    g = _new(N, name, (x, 0), 'CompositorNodeGlare')
    five = 'Type' in g.inputs
    if kind == 'BLOOM':
        if five:
            set_in(g, 'Type', 'Bloom')
            set_in(g, 'Quality', 'High')
            set_in(g, 'Threshold', p.bloom_threshold)
            set_in(g, 'Strength', p.bloom)
            set_in(g, 'Size', 0.6 + 0.4 * p.bloom_size)
        else:
            try:
                g.glare_type = 'BLOOM'
            except Exception:
                g.glare_type = 'FOG_GLOW'
            g.quality = 'HIGH'
            g.threshold = p.bloom_threshold
            g.mix = -1.0 + min(p.bloom, 2.0)
            g.size = int(round(6 + 3 * p.bloom_size))
        return g
    # 眩光
    amt = p.flare
    if five:
        set_in(g, 'Quality', 'High')
        set_in(g, 'Threshold', p.flare_threshold)
        set_in(g, 'Strength', amt)
        if kind == 'ANAMORPHIC':
            set_in(g, 'Type', 'Streaks')
            set_in(g, 'Streaks', 2)
            set_in(g, 'Streaks Angle', 0.0)
            set_in(g, 'Fade', 0.985)
            set_in(g, 'Tint', (0.35, 0.6, 1.0, 1.0))
            set_in(g, 'Saturation', 1.5)
        elif kind == 'GHOSTS':
            set_in(g, 'Type', 'Ghosts')
            set_in(g, 'Color Modulation', 0.4)
        else:
            set_in(g, 'Type', 'Streaks')
            set_in(g, 'Streaks', 4)
            set_in(g, 'Streaks Angle', math.radians(45))
            set_in(g, 'Fade', 0.92)
    else:
        g.quality = 'HIGH'
        g.threshold = p.flare_threshold
        g.mix = -1.0 + min(amt, 2.0)
        if kind == 'ANAMORPHIC':
            g.glare_type = 'STREAKS'
            g.streaks, g.angle_offset, g.fade = 2, 0.0, 0.985
        elif kind == 'GHOSTS':
            g.glare_type = 'GHOSTS'
            g.color_modulation = 0.4
        else:
            g.glare_type = 'STREAKS'
            g.streaks, g.angle_offset, g.fade = 4, math.radians(45), 0.92
    return g


def _grain_image(scene, p):
    """生成一张和画面一样大的灰色噪点图（中间值 0.5），粗细靠先小后放大。"""
    import numpy as np
    r = scene.render
    w = max(16, int(r.resolution_x * r.resolution_percentage / 100))
    h = max(16, int(r.resolution_y * r.resolution_percentage / 100))
    cell = max(1, int(round(1 + p.grain_size * 2)))
    key = "%dx%d/%d" % (w, h, cell)
    img = bpy.data.images.get("XMC_Grain")
    if img and img.get("xmc_key") == key:
        return img
    if img:
        bpy.data.images.remove(img)
    img = bpy.data.images.new("XMC_Grain", w, h, float_buffer=True, alpha=False)
    rng = np.random.default_rng(7)
    small = rng.normal(0.0, 1.0, ((h + cell - 1) // cell, (w + cell - 1) // cell)).astype(np.float32)
    g = np.repeat(np.repeat(small, cell, 0), cell, 1)[:h, :w]
    g = np.clip(0.5 + g * 0.18, 0, 1)
    px = np.empty((h, w, 4), np.float32)
    px[..., 0] = px[..., 1] = px[..., 2] = g
    px[..., 3] = 1.0
    try:   # 先设色彩空间：生成的图改色彩空间会把像素清空
        img.colorspace_settings.name = 'Non-Color'
    except Exception:
        pass
    img.pixels.foreach_set(px.ravel())
    img.pack()
    img["xmc_key"] = key
    return img


def _grain(scene, p, ng, src, x):
    N, L = ng.nodes, ng.links.new
    img = _grain_image(scene, p)
    im = _new(N, "XMC_GrainImg", (x, -350), 'CompositorNodeImage')
    im.image = img
    tr = _new(N, "XMC_GrainMove", (x + 200, -350), 'CompositorNodeTranslate')
    if not (set_in(tr, 'Extension X', 'Repeat') and set_in(tr, 'Extension Y', 'Repeat')):
        try:
            tr.wrap_axis = 'BOTH'
        except Exception:
            pass
    # 每一帧把噪点图挪一下，动起来就是会跳动的胶片颗粒
    for sock, mul in (('X', 7919), ('Y', 4271)):
        try:
            d = tr.inputs[sock].driver_add("default_value").driver
            d.type = 'SCRIPTED'
            d.expression = "(frame*%d) %% 997" % mul
        except Exception as e:
            print("XM_Cinema 颗粒动画驱动失败：", e)
    L(im.outputs['Image'], tr.inputs['Image'])
    _, fac, a, b, out = _mix(N, 'OVERLAY', "XMC_GrainMix", (x + 400, 0))
    fac.default_value = p.grain
    L(src, a)
    L(tr.outputs['Image'], b)
    return out


def _vignette(scene, p, ng, rl, src, x):
    N, L = ng.nodes, ng.links.new
    zero = _math(N, 'MULTIPLY', "XMC_VigZero", (x, -650), v1=0.0)
    L(rl.outputs['Alpha'], zero.inputs[0])
    el = _new(N, "XMC_VigEllipse", (x + 150, -650), 'CompositorNodeEllipseMask')
    s = 1.25 - 0.5 * p.vig_size
    _vec(el, 'Position', ('x', 'y'), (0.5, 0.5))
    _vec(el, 'Size', ('mask_width', 'mask_height'), (s, s))
    el.inputs['Value'].default_value = 1.0
    L(zero.outputs[0], el.inputs['Mask'])
    bl = _new(N, "XMC_VigBlur", (x + 300, -650), 'CompositorNodeBlur')
    _blur(bl, min(2000.0, long_px(scene) * 0.25))
    L(el.outputs['Mask'], bl.inputs['Image'])
    f = _math(N, 'MULTIPLY_ADD', "XMC_VigFac", (x + 450, -650), v1=p.vignette)
    f.inputs[2].default_value = 1.0 - p.vignette
    L(bl.outputs['Image'], f.inputs[0])
    _, fac, a, b, out = _mix(N, 'MULTIPLY', "XMC_VigMix", (x + 600, 0))
    fac.default_value = 1.0
    L(src, a)
    L(f.outputs[0], b)
    return out


def _grade(p, ng, src, x):
    N, L = ng.nodes, ng.links.new
    lift, gamma, gain, sat = GRADES[p.grade]
    k = p.grade_amount

    def lerp(c):
        return tuple(1 + (v - 1) * k for v in c)
    cb = _new(N, "XMC_Grade", (x, 0), 'CompositorNodeColorBalance')
    if 'Lift' in cb.inputs:
        set_in(cb, 'Type', 'Lift/Gamma/Gain')
        for nm, c in (('Lift', lerp(lift)), ('Gamma', lerp(gamma)), ('Gain', lerp(gain))):
            set_in(cb, nm, (*c, 1.0), stype='RGBA')
    else:
        cb.correction_method = 'LIFT_GAMMA_GAIN'
        cb.lift, cb.gamma, cb.gain = lerp(lift), lerp(gamma), lerp(gain)
    L(src, cb.inputs['Image'])
    hs = _new(N, "XMC_Sat", (x + 200, 0), 'CompositorNodeHueSat')
    s = (1 + (sat - 1) * k) * p.saturation
    if not set_in(hs, 'Saturation', s):
        hs.color_saturation = s
    L(cb.outputs['Image'], hs.inputs['Image'])
    return hs.outputs['Image']


def _bayer_image(scene, cell):
    """和画面一样大的 4×4 拜耳点阵图，每个点阵格子正好等于一个像素块。"""
    import numpy as np
    r = scene.render
    w = max(16, int(r.resolution_x * r.resolution_percentage / 100))
    h = max(16, int(r.resolution_y * r.resolution_percentage / 100))
    key = "%dx%d/%d" % (w, h, cell)
    img = bpy.data.images.get("XMC_Dither")
    if img and img.get("xmc_key") == key:
        return img
    if img:
        bpy.data.images.remove(img)
    # 存成 0～1（打包成图片会丢掉负数），用「线性光」混合时再变回 -1～1
    B = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32) / 16 + 1 / 32
    ys = (np.arange(h) // cell) % 4
    xs = (np.arange(w) // cell) % 4
    d = B[ys[:, None], xs[None, :]]
    img = bpy.data.images.new("XMC_Dither", w, h, float_buffer=True, alpha=False)
    px = np.empty((h, w, 4), np.float32)
    px[..., 0] = px[..., 1] = px[..., 2] = d
    px[..., 3] = 1.0
    try:   # 先设色彩空间：生成的图改色彩空间会把像素清空
        img.colorspace_settings.name = 'Non-Color'
    except Exception:
        pass
    img.pixels.foreach_set(px.ravel())
    img.pack()
    img["xmc_key"] = key
    return img


def _pixelate(p, ng, src, x):
    """像素化：转到显示亮度 → 切成像素块 → 叠点阵抖动 → 压色阶 → 转回线性。
    抖动让两个色阶之间用棋盘格点过渡，这就是像素画的颗粒质感。"""
    N, L = ng.nodes, ng.links.new
    scene = bpy.context.scene
    size = max(2, int(round(long_px(scene) / max(16, p.pixel_res))))

    def gam(name, g, loc, s_in):
        n = _new(N, name, loc, 'CompositorNodeGamma', 'ShaderNodeGamma')
        set_in(n, 'Gamma', g)
        L(s_in, n.inputs[0])
        return n.outputs[0]
    cur = gam("XMC_PxGamA", 1 / 2.2, (x - 150, 0), src)
    if p.pixel_pop > 0:
        hs = _new(N, "XMC_PxPop", (x - 100, 120), 'CompositorNodeHueSat')
        set_in(hs, 'Saturation', 1 + 0.35 * p.pixel_pop)
        set_in(hs, 'Value', 1 + 0.05 * p.pixel_pop)
        L(cur, hs.inputs['Image'])
        cur = hs.outputs['Image']
    px = _new(N, "XMC_Pixelate", (x, 0), 'CompositorNodePixelate')
    if not set_in(px, 'Size', size):
        try:
            px.pixel_size = size
        except Exception:
            pass
    L(cur, px.inputs[0])
    cur = px.outputs[0]
    if p.pixel_steps > 0:
        if p.pixel_dither > 0:
            im = _new(N, "XMC_DitherImg", (x, -300), 'CompositorNodeImage')
            im.image = _bayer_image(scene, size)
            _, fac, a, b, out = _mix(N, 'LINEAR_LIGHT', "XMC_DitherAdd", (x + 150, 0))
            fac.default_value = 0.5 * p.pixel_dither / max(1, p.pixel_steps - 1)
            L(cur, a)
            L(im.outputs['Image'], b)
            cur = out
        po = _new(N, "XMC_Posterize", (x + 300, 0), 'CompositorNodePosterize')
        if not set_in(po, 'Steps', float(p.pixel_steps)):
            po.inputs[1].default_value = p.pixel_steps
        L(cur, po.inputs['Image'])
        cur = po.outputs['Image']
    return gam("XMC_PxGamB", 2.2, (x + 450, 0), cur)


def remove_post(ng):
    for n in list(ng.nodes):
        if n.name.startswith("XMC_"):
            ng.nodes.remove(n)


def apply_post(scene):
    """后期链：渲染 → 远景雾 → 色散 → 泛光 → 眩光 → 调色 → 暗角 → 颗粒 → 像素化 → 输出。
    哪一步出错就跳过哪一步，整条出错就直连，保证不会黑屏。"""
    p = scene.xmc
    try:
        ng, rl, out_sock = comp_tree(scene)
    except Exception as e:
        print("XM_Cinema 拿不到合成器：", e)
        return
    remove_post(ng)
    src = rl.outputs['Image']
    if not p.post_on:
        ng.links.new(src, out_sock)
        return
    N, L = ng.nodes, ng.links.new
    steps = []
    if p.env_mode == 'OUTDOOR' and p.haze > 0:
        steps.append(lambda src, x: _haze(scene, p, ng, rl, src, x))
    if p.ca > 0:
        def ca(src, x):
            n = _new(N, "XMC_Lens", (x, 0), 'CompositorNodeLensdist')
            set_in(n, 'Distortion', p.barrel * 0.05, 'distortion')
            set_in(n, 'Dispersion', p.ca * 0.12, 'dispersion')
            set_in(n, 'Fit', True, 'use_fit')
            L(src, n.inputs['Image'])
            return n.outputs['Image']
        steps.append(ca)
    if p.bloom > 0:
        def bloom(src, x):
            g = _glare(N, "XMC_Bloom", x, 'BLOOM', p)
            L(src, g.inputs['Image'])
            return g.outputs['Image']
        steps.append(bloom)
    if p.flare_type != 'NONE' and p.flare > 0:
        def flare(src, x):
            g = _glare(N, "XMC_Flare", x, p.flare_type, p)
            L(src, g.inputs['Image'])
            return g.outputs['Image']
        steps.append(flare)
    if p.grade != 'NONE' or abs(p.saturation - 1) > 1e-3:
        steps.append(lambda src, x: _grade(p, ng, src, x))
    if p.vignette > 0:
        steps.append(lambda src, x: _vignette(scene, p, ng, rl, src, x))
    if p.grain > 0:
        steps.append(lambda src, x: _grain(scene, p, ng, src, x))
    if p.pixel_on:
        steps.append(lambda src, x: _pixelate(p, ng, src, x))
    x = 0
    for fn in steps:
        try:
            src = fn(src, x)
        except Exception as e:
            print("XM_Cinema 后期出错，已跳过一步：", e)
        x += 400
    L(src, out_sock)
    try:
        scene.render.use_compositing = True
    except Exception:
        pass


def post_update(self, context):
    apply_post(context.scene)


def apply_look(scene):
    p = scene.xmc
    vs = scene.view_settings
    try:
        vs.view_transform = 'AgX'
    except Exception:
        return
    items = vs.bl_rna.properties['look'].enum_items.keys()
    want = {'BASE': "Base Contrast", 'MEDHI': "Medium High Contrast", 'HIGH': "High Contrast",
            'PUNCHY': "Punchy", 'LOW': "Low Contrast"}[p.contrast]
    hit = next((k for k in items if k.endswith(want)), None)
    if hit:
        vs.look = hit
    vs.exposure = p.exposure


def apply_render(scene):
    p = scene.xmc
    r = scene.render
    ratio = next(a[3] for a in ASPECTS if a[0] == p.aspect)
    if ratio >= 1:
        r.resolution_x, r.resolution_y = p.res, int(round(p.res / ratio / 2) * 2)
    else:
        r.resolution_y, r.resolution_x = p.res, int(round(p.res * ratio / 2) * 2)
    r.fps = int(p.fps)
    r.use_motion_blur = p.motion_blur
    try:
        r.motion_blur_shutter = p.shutter
    except Exception:
        pass
    if p.engine == 'CYCLES':
        try:
            r.engine = 'CYCLES'
            scene.cycles.samples = p.samples
            scene.cycles.use_denoising = True
            try:
                prefs = bpy.context.preferences.addons['cycles'].preferences
                for t in ('OPTIX', 'CUDA', 'HIP', 'METAL', 'ONEAPI'):
                    try:
                        prefs.compute_device_type = t
                        prefs.get_devices()
                        if any(d.type != 'CPU' for d in prefs.devices):
                            for d in prefs.devices:
                                d.use = True
                            scene.cycles.device = 'GPU'
                            break
                    except Exception:
                        continue
            except Exception:
                pass
        except Exception:
            pass
    else:
        for e in ('BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE'):
            try:
                r.engine = e
                break
            except Exception:
                continue
        try:
            scene.eevee.taa_render_samples = p.samples
            scene.eevee.use_shadows = True
            scene.eevee.use_raytracing = True
        except Exception:
            pass
    for cam in [s.camera for s in p.shots if s.camera]:
        cam.data.passepartout_alpha = 0.92
        cam.data.show_passepartout = True
    apply_look(scene)


def render_update(self, context):
    apply_render(context.scene)
    if self.grain > 0:
        apply_post(context.scene)


# ================================================================ 属性

class XMC_Props(PropertyGroup):
    shots: CollectionProperty(type=XMC_Shot)
    shot_index: IntProperty(default=0, update=index_update)
    new_lens: EnumProperty(name="新镜头焦段", items=LENSES, default="35")

    light_kind: EnumProperty(name="灯", items=LIGHT_ITEMS, default='KEY')
    mood: EnumProperty(name="氛围", items=MOOD_ITEMS, default='NEON')
    mood_replace: BoolProperty(name="替换现有灯光", default=False,
                               description="勾上就先关掉其他灯组（不删，只是隐藏），只留新氛围")
    active_group: StringProperty(name="当前灯组")
    group_color: FloatVectorProperty(name="统一颜色", subtype='COLOR', size=3, min=0, max=1,
                                     default=(1.0, 0.85, 0.7))

    world_on: BoolProperty(name="管理世界环境", default=True, update=world_update)
    env_mode: EnumProperty(name="场景", items=[('INDOOR', "室内 / 纯色背景", ""), ('OUTDOOR', "室外", "物理天空、太阳、天气、地面")],
                           default='OUTDOOR', update=outdoor_update)
    weather: EnumProperty(name="天气", items=WEATHERS, default='GOLDEN')
    time_of_day: FloatProperty(name="时间", default=17.6, min=0.0, max=24.0, update=outdoor_update,
                               description="几点钟。6 点日出、12 点最高、18 点日落")
    sun_heading: FloatProperty(name="太阳方位", default=200.0, min=0.0, max=360.0, update=outdoor_update,
                               description="中午时太阳在哪个方向（0 = +Y，90 = +X）")
    sun_power: FloatProperty(name="太阳强度", default=1.0, min=0, max=5, update=outdoor_update)
    sky_power: FloatProperty(name="天光强度", default=1.0, min=0, max=5, update=outdoor_update,
                             description="天空给的环境光。调低阴影更黑、对比更强")
    overcast: FloatProperty(name="阴天", default=0.0, min=0, max=1, update=outdoor_update,
                            description="越大太阳越软越暗、天越灰")
    haze: FloatProperty(name="远景雾", default=0.4, min=0, max=1, update=outdoor_update,
                        description="大气透视：越远越淡越偏天色，室外的纵深感靠它")
    clouds: FloatProperty(name="云影", default=0.3, min=0, max=1, update=outdoor_update,
                          description="天上的云投到地上的大块阴影")
    cloud_speed: FloatProperty(name="云速", default=1.0, min=0, max=10, update=outdoor_update)
    stars: BoolProperty(name="星星", default=True, update=outdoor_update)
    ground: EnumProperty(name="地面", items=GROUNDS, default='NONE', update=outdoor_update)
    world_color: FloatVectorProperty(name="环境颜色", subtype='COLOR', size=3, min=0, max=1,
                                     default=(0.2, 0.22, 0.3), update=world_update)
    world_strength: FloatProperty(name="环境亮度", default=0.05, min=0, max=5, update=world_update)
    fog: FloatProperty(name="雾浓度", default=0.0, min=0.0, max=1.0, update=world_update,
                       description="体积雾。有了雾，聚光灯 / 逆光才会出现光柱")
    fog_color: FloatVectorProperty(name="雾颜色", subtype='COLOR', size=3, min=0, max=1,
                                   default=(0.8, 0.85, 1.0), update=world_update)

    post_on: BoolProperty(name="电影后期", default=True, update=post_update)
    grade: EnumProperty(name="调色", items=GRADE_ITEMS, default='TEAL', update=post_update)
    grade_amount: FloatProperty(name="调色强度", default=1.0, min=0, max=2, update=post_update)
    saturation: FloatProperty(name="饱和度", default=1.0, min=0, max=2, update=post_update)
    contrast: EnumProperty(name="对比度", items=[('LOW', "低（柔和）", ""), ('BASE', "标准", ""),
                                               ('MEDHI', "中高", ""), ('HIGH', "高", ""),
                                               ('PUNCHY', "浓烈", "")],
                           default='MEDHI', update=post_update)
    exposure: FloatProperty(name="曝光", default=0.0, min=-5, max=5, update=post_update)
    bloom: FloatProperty(name="泛光", default=0.3, min=0, max=3, update=post_update,
                         description="亮的地方往外晕开一圈光")
    bloom_threshold: FloatProperty(name="泛光门槛", default=1.5, min=0, max=20, update=post_update)
    bloom_size: FloatProperty(name="泛光范围", default=0.6, min=0, max=1, update=post_update)
    flare_type: EnumProperty(name="眩光", items=FLARES, default='ANAMORPHIC', update=post_update)
    flare: FloatProperty(name="眩光强度", default=0.5, min=0, max=3, update=post_update)
    flare_threshold: FloatProperty(name="眩光门槛", default=2.0, min=0, max=50, update=post_update)
    ca: FloatProperty(name="色散", default=0.3, min=0, max=1, update=post_update,
                      description="画面边缘出现红蓝色边，像真镜头")
    barrel: FloatProperty(name="镜头畸变", default=0.0, min=-1, max=1, update=post_update)
    vignette: FloatProperty(name="暗角", default=0.35, min=0, max=1, update=post_update)
    vig_size: FloatProperty(name="暗角范围", default=0.5, min=0, max=1, update=post_update)
    grain: FloatProperty(name="胶片颗粒", default=0.25, min=0, max=1, update=post_update)
    grain_size: FloatProperty(name="颗粒粗细", default=0.3, min=0, max=1, update=post_update)
    pixel_on: BoolProperty(name="像素化", default=False, update=post_update,
                           description="整个画面变成像素画，色块大小按长边格数算，换分辨率也一样")
    pixel_res: IntProperty(name="长边格数", default=240, min=16, max=1920, update=post_update,
                           description="画面长边切成多少格。越少像素块越大（320 像素风，160 很复古，64 超粗）")
    pixel_steps: IntProperty(name="色阶", default=6, min=0, max=64, update=post_update,
                             description="每个颜色通道留几级。越少越像老游戏机；0 = 不压色")
    pixel_dither: FloatProperty(name="网点抖动", default=0.8, min=0, max=1.5, update=post_update,
                                description="色阶之间用棋盘格点阵过渡，像素画的质感主要靠它")
    pixel_pop: FloatProperty(name="鲜艳度", default=0.5, min=0, max=1, update=post_update,
                             description="像素化前稍微提一点饱和，色块更鲜明")

    aspect: EnumProperty(name="画幅", items=[a[:3] for a in ASPECTS], default='239', update=render_update)
    res: IntProperty(name="长边像素", default=1920, min=256, max=8192, update=render_update)
    fps: EnumProperty(name="帧率", items=[('24', "24 电影", ""), ('25', "25", ""), ('30', "30", ""),
                                         ('60', "60", "")], default='24', update=render_update)
    engine: EnumProperty(name="渲染器", items=[('EEVEE', "EEVEE（快）", ""), ('CYCLES', "Cycles（真实）", "")],
                         default='EEVEE', update=render_update)
    samples: IntProperty(name="采样", default=64, min=1, max=4096, update=render_update)
    motion_blur: BoolProperty(name="动态模糊", default=True, update=render_update)
    shutter: FloatProperty(name="快门", default=0.5, min=0.05, max=2.0, update=render_update,
                           description="0.5 = 电影的 180° 快门；越大拖影越长")
    out_dir: StringProperty(name="输出文件夹", default="//XM_Cinema/", subtype='DIR_PATH')


# ================================================================ 操作：镜头

class XMC_OT_shot_add(Operator):
    bl_idname = "xmc.shot_add"
    bl_label = "从当前视角新建镜头"
    bl_description = "在你现在看的位置放一台摄像机，镜头一直盯着画面中心（或者选中的物体）"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = P(context)
        rv3d = context.region_data
        if rv3d is None and context.screen:
            for a in context.screen.areas:
                if a.type == 'VIEW_3D':
                    rv3d = a.spaces.active.region_3d
                    break
        sel = [o for o in context.selected_objects if o.type == 'MESH']
        if rv3d is not None:
            eye = rv3d.view_matrix.inverted().translation.copy()
            aim_pt = rv3d.view_location.copy()
            if rv3d.view_perspective == 'CAMERA' and context.scene.camera:
                eye = context.scene.camera.matrix_world.translation.copy()
        else:
            c, r = subject(context)
            eye, aim_pt = c + Vector((0, -4 * r, r)), c
        if sel:
            aim_pt = bounds(sel)[0]
        n = len(p.shots) + 1
        cd = bpy.data.cameras.new("XMC_Cam_%02d" % n)
        cd.sensor_width = 36
        cam = bpy.data.objects.new("XMC_Cam_%02d" % n, cd)
        aim = bpy.data.objects.new("XMC_Aim_%02d" % n, None)
        aim.empty_display_type = 'SPHERE'
        aim.empty_display_size = max(0.05, (eye - aim_pt).length * 0.02)
        for o in (cam, aim):
            cam_coll().objects.link(o)
        cam.location, aim.location = eye, aim_pt
        con = cam.constraints.new('TRACK_TO')
        con.target = aim
        con.track_axis, con.up_axis = 'TRACK_NEGATIVE_Z', 'UP_Y'
        cam["xmc_aim"] = aim.name
        _BUSY[0] = True
        try:
            s = p.shots.add()
            s.name = "镜头 %02d" % n
            s.camera = cam
            s.lens = p.new_lens
            s.move = 'PUSH' if n % 2 else 'ORBIT_L'
            p.shot_index = len(p.shots) - 1
        finally:
            _BUSY[0] = False
        rebuild(context.scene)
        apply_render(context.scene)
        jump_to_shot(context, p.shot_index)
        self.report({'INFO'}, "新建了 %s，小球是瞄准点，拖它就能改镜头看哪" % s.name)
        return {'FINISHED'}


class XMC_OT_shot_capture(Operator):
    bl_idname = "xmc.shot_capture"
    bl_label = "记住现在的摆位"
    bl_description = "把摄像机和瞄准点现在的位置记成这个镜头的起点（手动挪过以后点一下）"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = P(context)
        if not p.shots:
            return {'CANCELLED'}
        cam = p.shots[p.shot_index].camera
        if cam is None:
            return {'CANCELLED'}
        for o in (cam, shot_aim(cam)):
            if o:
                o["xmc_base"] = list(o.matrix_world.translation)
        rebuild(context.scene)
        return {'FINISHED'}


class XMC_OT_shot_to_view(Operator):
    bl_idname = "xmc.shot_to_view"
    bl_label = "摆到当前视角"
    bl_description = "把这个镜头的摄像机挪到你现在看的位置"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = P(context)
        rv3d = context.region_data
        if not p.shots or rv3d is None:
            return {'CANCELLED'}
        cam = p.shots[p.shot_index].camera
        aim = shot_aim(cam) if cam else None
        if cam is None:
            return {'CANCELLED'}
        cam["xmc_base"] = list(rv3d.view_matrix.inverted().translation)
        if aim:
            aim["xmc_base"] = list(rv3d.view_location)
        rebuild(context.scene)
        return {'FINISHED'}


class XMC_OT_shot_remove(Operator):
    bl_idname = "xmc.shot_remove"
    bl_label = "删除镜头"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = P(context)
        if not p.shots:
            return {'CANCELLED'}
        cam = p.shots[p.shot_index].camera
        if cam:
            aim = shot_aim(cam)
            for o in (cam, aim):
                if o:
                    bpy.data.objects.remove(o, do_unlink=True)
        _BUSY[0] = True
        p.shots.remove(p.shot_index)
        p.shot_index = max(0, min(p.shot_index, len(p.shots) - 1))
        _BUSY[0] = False
        rebuild(context.scene)
        return {'FINISHED'}


class XMC_OT_shot_move(Operator):
    bl_idname = "xmc.shot_move"
    bl_label = "调整顺序"
    bl_options = {'REGISTER', 'UNDO'}
    up: BoolProperty()

    def execute(self, context):
        p = P(context)
        i = p.shot_index
        j = i - 1 if self.up else i + 1
        if 0 <= j < len(p.shots):
            _BUSY[0] = True
            p.shots.move(i, j)
            p.shot_index = j
            _BUSY[0] = False
            rebuild(context.scene)
        return {'FINISHED'}


class XMC_OT_shot_view(Operator):
    bl_idname = "xmc.shot_view"
    bl_label = "看这个镜头"
    bl_description = "跳到这个镜头，切到摄像机视角"

    def execute(self, context):
        jump_to_shot(context, P(context).shot_index)
        for a in context.screen.areas:
            if a.type == 'VIEW_3D':
                a.spaces.active.region_3d.view_perspective = 'CAMERA'
        return {'FINISHED'}


class XMC_OT_play(Operator):
    bl_idname = "xmc.play"
    bl_label = "从头播放整片"

    def execute(self, context):
        rebuild(context.scene)
        context.scene.frame_set(1)
        for a in context.screen.areas:
            if a.type == 'VIEW_3D':
                a.spaces.active.region_3d.view_perspective = 'CAMERA'
        bpy.ops.screen.animation_play()
        return {'FINISHED'}


# ================================================================ 操作：灯光

class XMC_OT_light_add(Operator):
    bl_idname = "xmc.light_add"
    bl_label = "加灯"
    bl_description = "按镜头方向自动摆好、对准主体，加进当前灯组"
    bl_options = {'REGISTER', 'UNDO'}
    kind: StringProperty()

    def execute(self, context):
        ob = add_light(context, self.kind or P(context).light_kind, active_group(context))
        for o in context.selected_objects:
            o.select_set(False)
        ob.select_set(True)
        context.view_layer.objects.active = ob
        return {'FINISHED'}


class XMC_OT_mood(Operator):
    bl_idname = "xmc.mood"
    bl_label = "一键氛围"
    bl_description = "新建一个灯组，摆好整套灯，顺便配好雾和调色"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = P(context)
        name, lights, fog, fog_col, grade, wstr, wcol = MOODS[p.mood]
        if p.mood_replace:
            for g in light_groups():
                g.hide_viewport = g.hide_render = True
        g = new_group(name)
        for kind, mult, col in lights:
            add_light(context, kind, g, mult, col)
        p.active_group = g.name
        p.fog, p.fog_color = fog, fog_col
        p.world_strength, p.world_color = wstr, wcol
        if grade != 'NONE':
            p.grade = grade
        apply_world(context.scene)
        apply_post(context.scene)
        return {'FINISHED'}


class XMC_OT_group_new(Operator):
    bl_idname = "xmc.group_new"
    bl_label = "新建灯组"
    bl_options = {'REGISTER', 'UNDO'}
    name: StringProperty(name="名字", default="新灯组")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        P(context).active_group = new_group(self.name).name
        return {'FINISHED'}


class XMC_OT_group_op(Operator):
    bl_idname = "xmc.group_op"
    bl_label = "灯组操作"
    bl_options = {'REGISTER', 'UNDO'}
    group: StringProperty()
    op: StringProperty()

    @classmethod
    def description(cls, context, props):
        return {'ACTIVE': "设为当前灯组（新加的灯会放进来）", 'TOGGLE': "开 / 关整组",
                'SOLO': "只看这一组，别的组先关掉", 'SELECT': "选中整组的灯，可以一起挪",
                'DOWN': "整组变暗一半", 'UP': "整组变亮一倍", 'COLOR': "整组换成上面的统一颜色",
                'GRAB': "把选中的灯搬进这一组", 'DELETE': "删除整组和里面的灯",
                'EXPAND': "展开 / 收起"}.get(props.op, "")

    def execute(self, context):
        p = P(context)
        g = bpy.data.collections.get(self.group)
        if g is None:
            return {'CANCELLED'}
        lights = group_lights(g)
        op = self.op
        if op == 'ACTIVE':
            p.active_group = g.name
        elif op == 'EXPAND':
            g["xmc_open"] = not g.get("xmc_open", True)
        elif op == 'TOGGLE':
            v = not g.hide_render
            g.hide_render = g.hide_viewport = v
        elif op == 'SOLO':
            for o in light_groups():
                o.hide_render = o.hide_viewport = (o != g)
        elif op == 'SELECT':
            for o in context.selected_objects:
                o.select_set(False)
            for o in lights:
                o.select_set(True)
            if lights:
                context.view_layer.objects.active = lights[0]
        elif op in ('UP', 'DOWN'):
            k = 2.0 if op == 'UP' else 0.5
            for o in lights:
                o.data.energy *= k
        elif op == 'COLOR':
            for o in lights:
                o.data.color = p.group_color
        elif op == 'GRAB':
            n = 0
            for o in context.selected_objects:
                if o.type == 'LIGHT':
                    link_only(o, g)
                    n += 1
            self.report({'INFO'}, "搬进来 %d 盏灯" % n)
        elif op == 'DELETE':
            for o in lights:
                bpy.data.objects.remove(o, do_unlink=True)
            bpy.data.collections.remove(g)
        return {'FINISHED'}


class XMC_OT_light_op(Operator):
    bl_idname = "xmc.light_op"
    bl_label = "灯操作"
    bl_options = {'REGISTER', 'UNDO'}
    light: StringProperty()
    op: StringProperty()

    @classmethod
    def description(cls, context, props):
        return {'SELECT': "选中这盏灯", 'DELETE': "删掉这盏灯", 'AIM': "重新对准主体",
                'TOGGLE': "开 / 关这盏灯"}.get(props.op, "")

    def execute(self, context):
        ob = bpy.data.objects.get(self.light)
        if ob is None:
            return {'CANCELLED'}
        if self.op == 'SELECT':
            for o in context.selected_objects:
                o.select_set(False)
            ob.select_set(True)
            context.view_layer.objects.active = ob
        elif self.op == 'DELETE':
            bpy.data.objects.remove(ob, do_unlink=True)
        elif self.op == 'AIM':
            look_at(ob, subject(context)[0])
        elif self.op == 'TOGGLE':
            v = not ob.hide_render
            ob.hide_render = v
            ob.hide_viewport = v
        return {'FINISHED'}


# ================================================================ 操作：渲染

def out_dir(p):
    d = p.out_dir
    if d.startswith("//") and not bpy.data.filepath:
        d = os.path.join(os.path.expanduser("~"), "Desktop", "XM_Cinema")
    d = bpy.path.abspath(d)
    os.makedirs(d, exist_ok=True)
    return d


def _set_png(scene):
    s = scene.render.image_settings
    try:
        s.media_type = 'IMAGE'
    except Exception:
        pass
    s.file_format = 'PNG'
    s.color_mode = 'RGB'


def _set_video(scene):
    """mp4 (H.264)。设置失败就退回 PNG 序列。"""
    r = scene.render
    try:
        try:
            r.image_settings.media_type = 'VIDEO'
        except Exception:
            pass
        r.image_settings.file_format = 'FFMPEG'
        r.ffmpeg.format = 'MPEG4'
        r.ffmpeg.codec = 'H264'
        r.ffmpeg.constant_rate_factor = 'HIGH'
        return ".mp4"
    except Exception:
        _set_png(scene)
        return "/"


class XMC_OT_render(Operator):
    bl_idname = "xmc.render"
    bl_label = "渲染"
    bl_description = "渲染时 Blender 会卡住不动，是正常的，渲完自动恢复"
    mode: StringProperty()   # STILL 当前镜头气氛图 / STILLS 全部气氛图 / SHOTS 每个镜头一段视频 / FILM 整片

    def execute(self, context):
        sc = context.scene
        p = P(context)
        if not p.shots:
            self.report({'WARNING'}, "先新建至少一个镜头")
            return {'CANCELLED'}
        rebuild(sc)
        apply_render(sc)
        apply_post(sc)
        d = out_dir(p)
        r = sc.render
        keep = (r.filepath, sc.frame_start, sc.frame_end, sc.frame_current, sc.camera)
        ranges = shot_ranges(p)
        idx = [p.shot_index] if self.mode == 'STILL' else range(len(p.shots))
        done = 0
        try:
            if self.mode in ('STILL', 'STILLS'):
                _set_png(sc)
                for i in idx:
                    s = p.shots[i]
                    if not s.camera:
                        continue
                    f0, f1 = ranges[i]
                    sc.frame_set(int(f0 + (f1 - f0) * s.key))
                    sc.camera = s.camera
                    r.filepath = os.path.join(d, "%02d_%s.png" % (i + 1, bpy.path.clean_name(s.name)))
                    bpy.ops.render.render(write_still=True)
                    done += 1
            elif self.mode == 'SHOTS':
                ext = _set_video(sc)
                for i in idx:
                    s = p.shots[i]
                    if not s.camera:
                        continue
                    sc.frame_start, sc.frame_end = ranges[i]
                    sc.camera = s.camera
                    r.filepath = os.path.join(d, "%02d_%s%s" % (i + 1, bpy.path.clean_name(s.name),
                                                                ext if ext != "/" else "_"))
                    bpy.ops.render.render(animation=True)
                    done += 1
            else:
                ext = _set_video(sc)
                sc.frame_start, sc.frame_end = 1, ranges[-1][1]
                r.filepath = os.path.join(d, "XM_Cinema_整片" + (ext if ext != "/" else "_"))
                bpy.ops.render.render(animation=True)
                done = 1
        finally:
            r.filepath = keep[0]
            sc.frame_start, sc.frame_end = keep[1], keep[2]
            sc.frame_set(keep[3])
            sc.camera = keep[4]
        self.report({'INFO'}, "渲好了 %d 个，在 %s" % (done, d))
        try:
            if os.name == 'nt':
                os.startfile(d)
        except Exception:
            pass
        return {'FINISHED'}


class XMC_OT_refresh(Operator):
    bl_idname = "xmc.refresh"
    bl_label = "全部刷新"
    bl_description = "镜头、雾、后期、渲染设置全部按面板重新应用一遍"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        sc = context.scene
        rebuild(sc)
        apply_render(sc)
        apply_world(sc)
        apply_post(sc)
        return {'FINISHED'}


# ================================================================ 面板

class XMC_UL_shots(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text="%02d" % (index + 1))
        row.prop(item, "name", text="", emboss=False)
        row.label(text=dict((k, n) for k, n, _ in MOVES)[item.move])
        row.label(text="%df" % item.length)


class _Base:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "XM_Cinema"


class XMC_PT_main(_Base, Panel):
    bl_label = "XM_Cinema 电影"

    def draw(self, context):
        col = self.layout.column(align=True)
        row = col.row(align=True)
        row.scale_y = 1.4
        row.operator("xmc.shot_add", icon=ic('VIEW_CAMERA'))
        row = col.row(align=True)
        row.operator("xmc.play", icon=ic('PLAY'))
        row.operator("xmc.refresh", text="", icon=ic('FILE_REFRESH'))


class XMC_PT_shots(_Base, Panel):
    bl_label = "镜头表"
    bl_parent_id = "XMC_PT_main"

    def draw(self, context):
        p = P(context)
        lay = self.layout
        lay.prop(p, "new_lens", text="新镜头焦段")
        row = lay.row()
        row.template_list("XMC_UL_shots", "", p, "shots", p, "shot_index", rows=4)
        c = row.column(align=True)
        c.operator("xmc.shot_move", text="", icon=ic('TRIA_UP')).up = True
        c.operator("xmc.shot_move", text="", icon=ic('TRIA_DOWN')).up = False
        c.separator()
        c.operator("xmc.shot_remove", text="", icon=ic('X'))
        if not p.shots:
            lay.label(text="转到想要的角度，点上面「新建镜头」", icon=ic('INFO'))
            return
        s = p.shots[p.shot_index]
        f0, f1 = shot_ranges(p)[p.shot_index]
        box = lay.box()
        row = box.row(align=True)
        row.label(text="第 %d - %d 帧（%.1f 秒）" % (f0, f1, s.length / max(1, context.scene.render.fps)))
        row.operator("xmc.shot_view", text="", icon=ic('HIDE_OFF'))
        box.prop(s, "camera")
        box.prop(s, "length")
        row = box.row(align=True)
        row.prop(s, "lens", text="")
        row.prop(s, "dof", toggle=True)
        if s.dof:
            box.prop(s, "fstop")
        box.label(text="运镜", icon=ic('CON_FOLLOWPATH'))
        box.prop(s, "move", text="")
        if s.move != 'STATIC':
            box.prop(s, "amount", slider=True)
        box.prop(s, "shake", slider=True)
        box.prop(s, "key", slider=True)
        row = box.row(align=True)
        row.operator("xmc.shot_to_view", icon=ic('RESTRICT_VIEW_OFF'))
        row.operator("xmc.shot_capture", icon=ic('PINNED'))


class XMC_PT_lights(_Base, Panel):
    bl_label = "灯光"
    bl_parent_id = "XMC_PT_main"

    def draw(self, context):
        p = P(context)
        lay = self.layout
        box = lay.box()
        box.label(text="一键氛围", icon=ic('SHADING_RENDERED'))
        row = box.row(align=True)
        row.prop(p, "mood", text="")
        row.operator("xmc.mood", text="生成")
        box.prop(p, "mood_replace")

        row = lay.row(align=True)
        row.prop(p, "light_kind", text="")
        row.operator("xmc.light_add", text="加灯", icon=ic('ADD')).kind = ""
        row = lay.row(align=True)
        row.operator("xmc.group_new", icon=ic('NEWFOLDER'))
        row.prop(p, "group_color", text="")

        groups = light_groups() if bpy.data.collections.get(LIGHT_COLL) else []
        if not groups:
            lay.label(text="还没有灯，点「生成」或「加灯」", icon=ic('INFO'))
        for g in groups:
            b = lay.box()
            active = g.name == p.active_group
            row = b.row(align=True)
            op = row.operator("xmc.group_op", text="", emboss=False,
                              icon=ic('DISCLOSURE_TRI_DOWN' if g.get("xmc_open", True) else 'DISCLOSURE_TRI_RIGHT'))
            op.group, op.op = g.name, 'EXPAND'
            op = row.operator("xmc.group_op", text=g.name.replace(GROUP_PREFIX, ""),
                              depress=active, icon=ic('LIGHT' if active else 'OUTLINER_COLLECTION'))
            op.group, op.op = g.name, 'ACTIVE'
            for o, icn in (('TOGGLE', 'HIDE_ON' if g.hide_render else 'HIDE_OFF'), ('SOLO', 'SOLO_ON'),
                           ('SELECT', 'RESTRICT_SELECT_OFF'), ('DOWN', 'REMOVE'), ('UP', 'ADD'),
                           ('COLOR', 'COLOR'), ('GRAB', 'IMPORT'), ('DELETE', 'TRASH')):
                op = row.operator("xmc.group_op", text="", icon=ic(icn))
                op.group, op.op = g.name, o
            if not g.get("xmc_open", True):
                continue
            ls = group_lights(g)
            if not ls:
                b.label(text="空的。选中灯再点 ⬇ 图标可以搬进来")
            for o in ls:
                col = b.column(align=True)
                row = col.row(align=True)
                op = row.operator("xmc.light_op", text="", emboss=False,
                                  icon=ic('HIDE_ON' if o.hide_render else 'HIDE_OFF'))
                op.light, op.op = o.name, 'TOGGLE'
                op = row.operator("xmc.light_op", text=o.name.replace("XMC_", ""), emboss=False,
                                  depress=o.select_get())
                op.light, op.op = o.name, 'SELECT'
                row.prop(o.data, "color", text="")
                op = row.operator("xmc.light_op", text="", icon=ic('PIVOT_CURSOR'))
                op.light, op.op = o.name, 'AIM'
                op = row.operator("xmc.light_op", text="", icon=ic('X'))
                op.light, op.op = o.name, 'DELETE'
                row = col.row(align=True)
                row.prop(o.data, "energy", text="亮度")
                if o.data.type == 'AREA':
                    row.prop(o.data, "size", text="大小")
                elif o.data.type == 'SPOT':
                    row.prop(o.data, "spot_size", text="角度")


class XMC_PT_atmos(_Base, Panel):
    bl_label = "环境"
    bl_parent_id = "XMC_PT_main"

    def draw(self, context):
        p = P(context)
        lay = self.layout
        lay.prop(p, "env_mode", expand=True)
        if p.env_mode == 'OUTDOOR':
            b = lay.box()
            r = b.row(align=True)
            r.prop(p, "weather", text="")
            r.operator("xmc.weather", text="套用", icon=ic('WORLD'))
            elev, _, _ = sun_state(p)
            h = int(p.time_of_day) % 24
            b.prop(p, "time_of_day", text="时间 %02d:%02d  太阳 %+d°" % (h, int((p.time_of_day % 1) * 60), round(elev)),
                   slider=True)
            r = b.row(align=True)
            r.operator("xmc.sun_aim", text="逆光", icon=ic('LIGHT_SUN')).mode = 'BACK'
            r.operator("xmc.sun_aim", text="侧光").mode = 'SIDE'
            r.operator("xmc.sun_aim", text="顺光").mode = 'FRONT'
            b.prop(p, "sun_heading", slider=True)
            r = b.row(align=True)
            r.prop(p, "sun_power")
            r.prop(p, "sky_power")
            r = b.row(align=True)
            r.prop(p, "overcast", slider=True)
            r.prop(p, "haze", slider=True)
            r = b.row(align=True)
            r.prop(p, "clouds", slider=True)
            r.prop(p, "cloud_speed")
            r = b.row(align=True)
            r.prop(p, "ground", text="")
            r.prop(p, "stars", toggle=True)
            b.label(text="太阳和月亮在灯光面板的「室外」灯组里", icon=ic('INFO'))
        else:
            lay.prop(p, "world_on")
            col = lay.column()
            col.enabled = p.world_on
            row = col.row(align=True)
            row.prop(p, "world_color", text="")
            row.prop(p, "world_strength")
        c = lay.column()
        c.prop(p, "fog", slider=True)
        if p.fog > 0:
            c.prop(p, "fog_color")


class XMC_PT_post(_Base, Panel):
    bl_label = "画面"
    bl_parent_id = "XMC_PT_main"

    def draw_header(self, context):
        self.layout.prop(P(context), "post_on", text="")

    def draw(self, context):
        p = P(context)
        lay = self.layout
        lay.enabled = p.post_on
        b = lay.box()
        b.label(text="调色", icon=ic('COLOR'))
        b.prop(p, "grade", text="")
        r = b.row(align=True)
        r.prop(p, "grade_amount", text="强度", slider=True)
        r.prop(p, "saturation", slider=True)
        r = b.row(align=True)
        r.prop(p, "contrast", text="")
        r.prop(p, "exposure")
        b = lay.box()
        b.label(text="光", icon=ic('LIGHT_SUN'))
        b.prop(p, "bloom", slider=True)
        if p.bloom > 0:
            r = b.row(align=True)
            r.prop(p, "bloom_threshold", text="门槛")
            r.prop(p, "bloom_size", text="范围", slider=True)
        b.prop(p, "flare_type")
        if p.flare_type != 'NONE':
            r = b.row(align=True)
            r.prop(p, "flare", text="强度", slider=True)
            r.prop(p, "flare_threshold", text="门槛")
        b = lay.box()
        b.label(text="镜头和胶片", icon=ic('CAMERA_DATA'))
        r = b.row(align=True)
        r.prop(p, "ca", slider=True)
        r.prop(p, "barrel", slider=True)
        r = b.row(align=True)
        r.prop(p, "vignette", slider=True)
        r.prop(p, "vig_size", text="范围", slider=True)
        r = b.row(align=True)
        r.prop(p, "grain", slider=True)
        r.prop(p, "grain_size", text="粗细", slider=True)
        b = lay.box()
        b.prop(p, "pixel_on", icon=ic('TEXTURE'))
        if p.pixel_on:
            r = b.row(align=True)
            r.prop(p, "pixel_res")
            r.prop(p, "pixel_steps")
            r = b.row(align=True)
            r.prop(p, "pixel_dither", slider=True)
            r.prop(p, "pixel_pop", slider=True)
        lay.label(text="后期效果要在「渲染」视图或渲染图里才看得到", icon=ic('INFO'))


class XMC_PT_output(_Base, Panel):
    bl_label = "输出"
    bl_parent_id = "XMC_PT_main"

    def draw(self, context):
        p = P(context)
        lay = self.layout
        r = lay.row(align=True)
        r.prop(p, "aspect", text="")
        r.prop(p, "res", text="")
        r = lay.row(align=True)
        r.prop(p, "engine", text="")
        r.prop(p, "samples")
        r = lay.row(align=True)
        r.prop(p, "fps", text="")
        r.prop(p, "motion_blur", toggle=True)
        if p.motion_blur:
            lay.prop(p, "shutter")
        lay.prop(p, "out_dir", text="")
        col = lay.column(align=True)
        col.scale_y = 1.3
        col.operator("xmc.render", text="出这个镜头的气氛图", icon=ic('RENDER_STILL')).mode = 'STILL'
        col.operator("xmc.render", text="批量出全部气氛图", icon=ic('IMAGE_DATA')).mode = 'STILLS'
        col = lay.column(align=True)
        col.operator("xmc.render", text="每个镜头各渲一段视频", icon=ic('SEQUENCE')).mode = 'SHOTS'
        col.operator("xmc.render", text="渲染整片", icon=ic('RENDER_ANIMATION')).mode = 'FILM'
        foot = lay.row()
        foot.alignment = 'CENTER'
        foot.enabled = False
        foot.label(text="免费插件 · 作者 XM")


classes = (XMC_Shot, XMC_Props,
           XMC_OT_shot_add, XMC_OT_shot_capture, XMC_OT_shot_to_view, XMC_OT_shot_remove,
           XMC_OT_shot_move, XMC_OT_shot_view, XMC_OT_play,
           XMC_OT_light_add, XMC_OT_mood, XMC_OT_group_new, XMC_OT_group_op, XMC_OT_light_op,
           XMC_OT_render, XMC_OT_refresh, XMC_OT_weather, XMC_OT_sun_aim,
           XMC_UL_shots, XMC_PT_main, XMC_PT_shots, XMC_PT_lights, XMC_PT_atmos, XMC_PT_post,
           XMC_PT_output)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.xmc = PointerProperty(type=XMC_Props)


def unregister():
    del bpy.types.Scene.xmc
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
