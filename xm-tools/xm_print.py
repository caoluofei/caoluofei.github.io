# SPDX-License-Identifier: GPL-3.0-or-later
# XM_Print — Copyright (C) 2026 XM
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
    "name": "XM_Print",
    "author": "XM",
    "version": (1, 2, 1),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 (N) > XM_Print",
    "description": "3D 打印前处理：按高度缩放、检查修复、切件加插销、掏空、防吸盘检测、排液孔和孔塞、分件导出 STL",
    "category": "Mesh",
    "doc_url": "https://caoluofei.github.io/xm-tools/",
}

import bpy
import bmesh
import math
import os
import re
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree
from bpy.props import (FloatProperty, IntProperty, BoolProperty, StringProperty,
                       EnumProperty, PointerProperty)

CUT_TAG = "xm_cut"
PART_TAG = "xm_part"


# ---------------------------------------------------------------- 工具函数

def ensure_mm(scene):
    """场景单位设成毫米：1 个 Blender 单位 = 1mm，导出的 STL 切片软件直接认。"""
    us = scene.unit_settings
    try:
        us.system = 'METRIC'
        us.scale_length = 0.001
        us.length_unit = 'MILLIMETERS'
    except Exception:
        pass
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                sp = area.spaces.active
                sp.clip_start = min(sp.clip_start, 0.1)
                sp.clip_end = max(sp.clip_end, 20000.0)


def mesh_targets(context, remember=True):
    """选中的模型（不算切割面）。只选了切割面时，退回到上一次操作的模型。
    remember=False 用在面板绘制里：画界面时不写场景数据。"""
    obs = [o for o in context.selected_objects if o.type == 'MESH' and not o.get(CUT_TAG)]
    a = context.active_object
    if not obs and a and a.type == 'MESH' and not a.get(CUT_TAG):
        obs = [a]
    p = context.scene.xmp
    if obs:
        names = "\n".join(o.name for o in obs)
        if remember and p.last_targets != names:
            p.last_targets = names
    else:
        obs = [bpy.data.objects[n] for n in p.last_targets.split("\n")
               if n in bpy.data.objects and bpy.data.objects[n].type == 'MESH']
    return obs


def bake_transform(ob):
    """把位置/旋转/缩放写进网格，物体变换归零。之后所有计算都在世界坐标里做。"""
    if ob.matrix_world == Matrix.Identity(4):
        return
    if ob.data.users > 1:
        ob.data = ob.data.copy()
    ob.data.transform(ob.matrix_world)
    ob.matrix_world = Matrix.Identity(4)
    ob.data.update()


def world_bbox(obs):
    """按真实顶点算包围盒。Blender 自带的 bound_box 在网格刚改过时可能还是旧的。"""
    import numpy as np
    mn = Vector((1e18,) * 3)
    mx = Vector((-1e18,) * 3)
    for ob in obs:
        me = ob.data
        n = len(me.vertices)
        if n == 0:
            continue
        co = np.empty(n * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(n, 3)
        m = np.array(ob.matrix_world)
        co = co @ m[:3, :3].T + m[:3, 3]
        lo, hi = co.min(0), co.max(0)
        for i in range(3):
            mn[i] = min(mn[i], lo[i])
            mx[i] = max(mx[i], hi[i])
    return mn, mx


# 面板上显示尺寸用的包围盒缓存：几十万面的雕刻模型每次重画都去扫全部顶点会卡，
# 所以算一次存起来，模型改了（网格或变换有更新）再清掉重算
_BBOX_CACHE = {}


def world_bbox_cached(obs):
    key = tuple(o.name for o in obs)
    hit = _BBOX_CACHE.get(key)
    if hit is None:
        hit = _BBOX_CACHE[key] = world_bbox(obs)
    return hit


@bpy.app.handlers.persistent
def _bbox_invalidate(scene, depsgraph):
    if not _BBOX_CACHE:
        return
    for u in depsgraph.updates:
        if isinstance(u.id, (bpy.types.Object, bpy.types.Mesh)) and (u.is_updated_geometry or u.is_updated_transform):
            _BBOX_CACHE.clear()
            return


def bm_of(ob):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    return bm


def bm_write(bm, ob):
    bm.to_mesh(ob.data)
    ob.data.update()


def link_like(ob, ref):
    for c in ref.users_collection:
        c.objects.link(ob)
    if not ob.users_collection:
        bpy.context.scene.collection.objects.link(ob)


def temp_object(name, bm, ref):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    ob = bpy.data.objects.new(name, me)
    link_like(ob, ref)
    return ob


def remove_object(ob):
    me = ob.data
    bpy.data.objects.remove(ob, do_unlink=True)
    if me is not None and me.users == 0:
        if isinstance(me, bpy.types.Mesh):
            bpy.data.meshes.remove(me)
        elif isinstance(me, bpy.types.Volume):
            bpy.data.volumes.remove(me)


def apply_eval(ob):
    """把物体的修改器结果写回网格（不用 modifier_apply 运算符，不依赖界面上下文）。"""
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    new = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    old = ob.data
    for m in list(ob.modifiers):
        ob.modifiers.remove(m)
    ob.data = new
    if old.users == 0:
        bpy.data.meshes.remove(old)


def boolean(target, cutter, op):
    """布尔运算。先用快的 Manifold 求解器，结果不对再用 Exact。"""
    solvers = [e.identifier for e in bpy.types.BooleanModifier.bl_rna.properties['solver'].enum_items]
    before = len(target.data.polygons)
    for solver in [s for s in ('MANIFOLD', 'EXACT') if s in solvers]:
        mod = target.modifiers.new("XM_Bool", 'BOOLEAN')
        mod.operation = op
        mod.object = cutter
        mod.solver = solver
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        ev = target.evaluated_get(dg)
        n = len(ev.data.polygons)
        if n > 0 and n != before:
            apply_eval(target)
            return True
        target.modifiers.remove(mod)
    return False


def peg_mesh(shape, r, h, center, direction):
    bm = bmesh.new()
    if shape == 'SQUARE':
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=Vector((2 * r, 2 * r, h)), verts=bm.verts)
    else:
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=32,
                              radius1=r, radius2=r, depth=h)
    rot = Vector((0, 0, 1)).rotation_difference(direction).to_matrix().to_4x4()
    bmesh.ops.transform(bm, matrix=Matrix.Translation(center) @ rot, verts=bm.verts)
    return bm


def components(bm):
    """网格里互不相连的块，返回每块的顶点列表。"""
    seen = set()
    out = []
    for v in bm.verts:
        if v.index in seen:
            continue
        stack = [v]
        seen.add(v.index)
        comp = []
        while stack:
            x = stack.pop()
            comp.append(x)
            for e in x.link_edges:
                o = e.other_vert(x)
                if o.index not in seen:
                    seen.add(o.index)
                    stack.append(o)
        out.append(comp)
    return out


def seg_dist(p, a, b):
    ab = b - a
    t = 0.0 if ab.length_squared == 0 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return (a + ab * t - p).length


def out_dir(p):
    d = p.out_dir
    if d.startswith("//") and not bpy.data.filepath:
        d = os.path.join(os.path.expanduser("~"), "Desktop", "xm_print")
    d = bpy.path.abspath(d)
    os.makedirs(d, exist_ok=True)
    return d


def safe_name(s):
    return re.sub(r'[^\w\-]+', '_', s).strip('_') or "part"


# ---------------------------------------------------------------- 检查

def sealed_cavities(ob):
    """找出没有排液孔的封闭空腔。
    掏空后内壁的法线朝向空腔，所以单独算它的有向体积是负数；
    打通排液孔以后内壁和外壳连成一块，就不再单独存在。"""
    bm = bm_of(ob)
    bm.transform(ob.matrix_world)
    bm.verts.index_update()
    out = []
    for comp in components(bm):
        vs = set(v.index for v in comp)
        faces = {f for v in comp for f in v.link_faces}
        vol = 0.0
        for f in faces:
            co = [v.co for v in f.verts]
            for i in range(1, len(co) - 1):
                vol += co[0].dot(co[i].cross(co[i + 1])) / 6.0
        if vol < 0:
            low = min(comp, key=lambda v: v.co.z).co.copy()
            out.append({"vol": -vol, "low": low, "verts": vs})
    bm.free()
    return out


def analyse(ob, min_thick, sample_max=60000):
    """破面（非流形边）、开口边、松散点、太薄的面、体积。"""
    bm = bm_of(ob)
    bm.transform(ob.matrix_world)
    bm.faces.ensure_lookup_table()
    nonman = sum(1 for e in bm.edges if not e.is_manifold)
    holes = sum(1 for e in bm.edges if e.is_boundary)
    loose = sum(1 for v in bm.verts if not v.link_faces)
    thin = []
    if bm.faces:
        tree = BVHTree.FromBMesh(bm)
        n = len(bm.faces)
        step = max(1, n // sample_max)
        eps = min_thick * 0.01
        for i in range(0, n, step):
            f = bm.faces[i]
            no = f.normal
            if no.length_squared == 0:
                continue
            c = f.calc_center_median()
            hit = tree.ray_cast(c - no * eps, -no, min_thick)
            if hit[0] is not None and hit[2] != f.index:
                thin.append(f.index)
        thin_ratio = len(thin) * step / n
    else:
        thin_ratio = 0.0
    try:
        vol = abs(bm.calc_volume(signed=True))
    except Exception:
        vol = 0.0
    bm.free()
    sealed = sealed_cavities(ob) if ob.get("xm_hollow") else []
    return dict(nonman=nonman, holes=holes, loose=loose, thin=thin, thin_ratio=thin_ratio,
                vol=vol, faces=len(ob.data.polygons), sealed=len(sealed))


def select_in_edit(context, ob, faces=None, edges=None):
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in context.selected_objects:
        o.select_set(False)
    ob.select_set(True)
    context.view_layer.objects.active = ob
    me = ob.data
    for p in me.polygons:
        p.select = False
    for e in me.edges:
        e.select = False
    for v in me.vertices:
        v.select = False
    if faces is not None:
        for i in faces:
            me.polygons[i].select = True
    if edges is not None:
        for i in edges:
            me.edges[i].select = True
            for vi in me.edges[i].vertices:
                me.vertices[vi].select = True
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        bpy.ops.mesh.select_mode(type='FACE' if faces is not None else 'EDGE')
    except Exception:
        pass


# ---------------------------------------------------------------- 切件

def split(ob, co, no, bisect_eps):
    """用平面把物体切成两半并封口。返回 (负侧物体, 正侧物体, 负侧封口三角形, 切口边) 或 None。"""
    halves = []
    for keep_neg in (True, False):
        bm = bm_of(ob)
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        ret = bmesh.ops.bisect_plane(bm, geom=geom, dist=bisect_eps, plane_co=co, plane_no=no,
                                     clear_outer=keep_neg, clear_inner=not keep_neg)
        cut_edges = [g for g in ret['geom_cut'] if isinstance(g, bmesh.types.BMEdge) and g.is_valid]
        if not bm.faces or not cut_edges:
            bm.free()
            for b in halves:
                b[0].free()
            return None
        segs = [(e.verts[0].co.copy(), e.verts[1].co.copy()) for e in cut_edges]
        filled = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=cut_edges)
        caps = [f for f in filled['geom'] if isinstance(f, bmesh.types.BMFace)]
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        cap_tris = [[v.co.copy() for v in f.verts] for f in caps]
        halves.append((bm, cap_tris, segs))
    (bm_a, caps_a, segs_a), (bm_b, _, _) = halves
    bm_write(bm_a, ob)
    bm_a.free()
    me_b = ob.data.copy()
    bm_b.to_mesh(me_b)
    bm_b.free()
    ob_b = ob.copy()
    ob_b.data = me_b
    link_like(ob_b, ob)
    return ob, ob_b, caps_a, segs_a


def peg_points(caps, segs, no, count, half):
    """在切口面上找放插销的位置：要在切口面里面，离边缘够远。"""
    verts, polys = [], []
    area_sum, cen = 0.0, Vector()
    for tri in caps:
        base = len(verts)
        verts += tri
        polys.append(list(range(base, base + len(tri))))
        if len(tri) >= 3:
            a = (tri[1] - tri[0]).cross(tri[2] - tri[0]).length / 2
            area_sum += a
            cen += sum(tri, Vector()) / len(tri) * a
    if not polys or area_sum == 0:
        return []
    cen /= area_sum
    tree = BVHTree.FromPolygons(verts, polys)
    pts = [v for s in segs for v in s]

    def inside(p):
        return tree.ray_cast(p + no * 0.5, -no, 1.0)[0] is not None

    def edge_dist(p):
        return min(seg_dist(p, a, b) for a, b in segs)

    cands = [cen]
    if count == 2:
        # 切口形状的主方向（协方差矩阵的最大特征向量），两个插销沿它分开
        m = Matrix(((0, 0, 0), (0, 0, 0), (0, 0, 0)))
        for p in pts:
            d = p - cen
            d -= no * d.dot(no)
            for i in range(3):
                for j in range(3):
                    m[i][j] += d[i] * d[j]
        ax = Vector((1, 0.3, 0.1))
        for _ in range(30):
            ax = m @ ax
            if ax.length == 0:
                break
            ax.normalize()
        ax -= no * ax.dot(no)
        if ax.length > 0:
            ax.normalize()
            ext = max(abs((p - cen).dot(ax)) for p in pts)
            cands = [cen + ax * ext * 0.35, cen - ax * ext * 0.35]
    centers = [sum(t, Vector()) / len(t) for t in caps if len(t) >= 3]
    out = []
    for c in cands:
        if not inside(c):
            c = min(centers, key=lambda q: (q - c).length)
        room = edge_dist(c) - 0.8
        out.append((c, min(half, room)))
    return out


# ---------------------------------------------------------------- 掏空

def hollow(ob, wall, context):
    """用体积往里缩一层「壁厚」做内表面，翻转后跟原模型合并。
    太薄、放不下内腔的地方自动保持实心。"""
    mn, mx = world_bbox([ob])
    size = max(mx - mn)
    vs = max(wall / 2.0, size / 300.0)
    vol = bpy.data.volumes.new("XM_TmpVol")
    vob = bpy.data.objects.new("XM_TmpVol", vol)
    context.scene.collection.objects.link(vob)
    m = vob.modifiers.new("M2V", 'MESH_TO_VOLUME')
    m.object = ob
    m.resolution_mode = 'VOXEL_SIZE'
    m.voxel_size = vs
    m.interior_band_width = wall * 2.0
    mob = bpy.data.objects.new("XM_TmpIn", bpy.data.meshes.new("XM_TmpIn"))
    context.scene.collection.objects.link(mob)
    m2 = mob.modifiers.new("V2M", 'VOLUME_TO_MESH')
    m2.object = vob
    m2.threshold = 0.5
    m2.adaptivity = 0.2
    dg = context.evaluated_depsgraph_get()
    dg.update()
    inner = bpy.data.meshes.new_from_object(mob.evaluated_get(dg))
    remove_object(mob)
    remove_object(vob)
    bm_in = bmesh.new()
    bm_in.from_mesh(inner)
    bpy.data.meshes.remove(inner)
    bm_in.verts.index_update()
    tiny = [v for c in components(bm_in) if len(c) < 60 for v in c]
    if tiny:
        bmesh.ops.delete(bm_in, geom=tiny, context='VERTS')
    if not bm_in.faces:
        bm_in.free()
        return False
    bmesh.ops.reverse_faces(bm_in, faces=bm_in.faces[:])
    tmp = bpy.data.meshes.new("XM_TmpIn2")
    bm_in.to_mesh(tmp)
    bm_in.free()
    bm = bm_of(ob)
    bm.from_mesh(tmp)
    bpy.data.meshes.remove(tmp)
    bm_write(bm, ob)
    bm.free()
    ob["xm_hollow"] = wall
    return True


# ---------------------------------------------------------------- 排液孔和孔塞

def drill(ob, start, direction, length, r, plug, clearance, n_plug):
    """从 start 沿 direction 打一个圆孔。plug=True 时先把要挖掉的那块壁做成塞子：
    用比孔小一圈的圆柱跟零件取交集，塞子外面就跟原来的曲面完全贴合。"""
    center = start + direction * (length / 2)
    plug_ob = None
    if plug and r - clearance > 0.2:
        cyl = peg_mesh('CYL', r - clearance, length, center, direction)
        me = ob.data.copy()
        plug_ob = bpy.data.objects.new("%s_plug%d" % (ob.name, n_plug), me)
        link_like(plug_ob, ob)
        co = temp_object("XM_PlugCut", cyl, ob)
        cyl.free()
        ok = boolean(plug_ob, co, 'INTERSECT')
        remove_object(co)
        if not ok or len(plug_ob.data.polygons) == 0:
            remove_object(plug_ob)
            plug_ob = None
    hole = peg_mesh('CYL', r, length, center, direction)
    ho = temp_object("XM_Drain", hole, ob)
    hole.free()
    ok = boolean(ob, ho, 'DIFFERENCE')
    remove_object(ho)
    if plug_ob is not None:
        # 塞子往外挪一点，跟零件分开，方便看到和单独导出
        plug_ob.data.transform(Matrix.Translation(-direction * (length + 3.0)))
        plug_ob.data.update()
        plug_ob[PART_TAG] = ob.get(PART_TAG) or ob.name
        plug_ob["xm_plug"] = True
        for k in ("xm_hollow", "xm_chk"):
            if k in plug_ob:
                del plug_ob[k]
    return ok, plug_ob


# ---------------------------------------------------------------- 属性

class XMP_Props(bpy.types.PropertyGroup):
    height: FloatProperty(name="目标高度", min=1.0, soft_max=1000.0, default=150.0, unit='NONE',
                          description="模型从最低点到最高点的高度（毫米）")
    ground: BoolProperty(name="放到原点地面", default=True,
                         description="缩放后把模型底部放到 Z=0、水平居中，跟切片软件的打印平台一样")
    min_thick: FloatProperty(name="最小壁厚", min=0.1, soft_max=5.0, default=1.0,
                             description="比这个薄的地方会被标出来（毫米）。光固化一般 0.8～1.2")
    cut_dir: EnumProperty(name="方向", default='Z', items=[
        ('Z', "水平", "横着切，切面朝上下"),
        ('X', "左右", "竖着切，切面朝左右"),
        ('Y', "前后", "竖着切，切面朝前后"),
    ])
    peg_on: BoolProperty(name="加插销", default=True)
    peg_shape: EnumProperty(name="形状", default='CYL', items=[
        ('CYL', "圆柱", "好打印，但单个会转动"),
        ('SQUARE', "方柱", "单个就不会转"),
    ])
    peg_count: IntProperty(name="数量", min=1, max=2, default=2,
                           description="两个插销能防止零件转动")
    peg_d: FloatProperty(name="直径", min=1.0, soft_max=20.0, default=4.0,
                         description="插销直径（毫米），切口太小时会自动缩小")
    peg_len: FloatProperty(name="长度", min=1.0, soft_max=30.0, default=5.0,
                           description="插销伸出切面的长度（毫米）")
    clearance: FloatProperty(name="公差", min=0.0, soft_max=1.0, default=0.15, step=1, precision=2,
                             description="插孔比插销大多少（单边，毫米）。光固化 0.1～0.2，FDM 0.2～0.3")
    wall: FloatProperty(name="壁厚", min=0.5, soft_max=10.0, default=2.0,
                        description="掏空后外壳的厚度（毫米）。光固化树脂一般 1.5～2.5")
    drain_d: FloatProperty(name="孔径", min=0.5, soft_max=10.0, default=3.0,
                           description="排液孔直径（毫米）")
    plug_on: BoolProperty(name="生成孔塞", default=True,
                          description="打孔时顺便生成配套的塞子，外面跟模型曲面贴合。打印完塞回去、用树脂补一下就看不出孔")
    plug_clear: FloatProperty(name="塞子公差", min=0.0, soft_max=0.5, default=0.1, step=1, precision=2,
                              description="塞子比孔小多少（单边，毫米）")
    out_dir: StringProperty(name="输出文件夹", subtype='DIR_PATH', default="//xm_print/")
    last_targets: StringProperty(options={'HIDDEN'})
    prefix: StringProperty(name="文件名前缀", default="")


# ---------------------------------------------------------------- 操作

class XMP_OT_scale(bpy.types.Operator):
    """把选中的模型按目标高度等比缩放，单位换成毫米"""
    bl_idname = "xmp.scale"
    bl_label = "缩放到目标高度"
    bl_options = {'REGISTER', 'UNDO'}

    preset: FloatProperty(default=0.0, options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        p = context.scene.xmp
        if self.preset > 0:
            p.height = self.preset
        obs = mesh_targets(context)
        if not obs:
            self.report({'ERROR'}, "先选中模型")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        ensure_mm(context.scene)
        for ob in obs:
            bake_transform(ob)
        mn, mx = world_bbox(obs)
        h = mx.z - mn.z
        if h <= 0:
            self.report({'ERROR'}, "模型高度是 0")
            return {'CANCELLED'}
        k = p.height / h
        pivot = Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z))
        target = Vector((0, 0, 0)) if p.ground else pivot
        mat = Matrix.Translation(target) @ Matrix.Scale(k, 4) @ Matrix.Translation(-pivot)
        for ob in obs:
            ob.data.transform(mat)
            ob.data.update()
        mn, mx = world_bbox(obs)
        d = mx - mn
        self.report({'INFO'}, "缩放了 %.3f 倍，现在 %.1f × %.1f × %.1f mm" % (k, d.x, d.y, d.z))
        return {'FINISHED'}


class XMP_OT_check(bpy.types.Operator):
    """检查破面、开口、松散点、太薄的地方，并估算树脂用量"""
    bl_idname = "xmp.check"
    bl_label = "检查模型"
    bl_options = {'REGISTER'}

    def execute(self, context):
        p = context.scene.xmp
        obs = mesh_targets(context)
        if not obs:
            self.report({'ERROR'}, "先选中模型")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        msgs = []
        for ob in obs:
            r = analyse(ob, p.min_thick)
            ob["xm_chk"] = {"nonman": r["nonman"], "holes": r["holes"], "loose": r["loose"],
                            "thin": round(r["thin_ratio"] * 100, 1), "vol": round(r["vol"] / 1000.0, 2),
                            "faces": r["faces"], "sealed": r["sealed"]}
            ok = r["nonman"] == 0 and r["loose"] == 0
            msgs.append("%s：%s，薄处 %.1f%%，约 %.1f ml%s" % (
                ob.name, "没有破面" if ok else "破面 %d 条边" % r["nonman"],
                r["thin_ratio"] * 100, r["vol"] / 1000.0,
                "，⚠ %d 个封闭空腔没开孔" % r["sealed"] if r["sealed"] else ""))
        self.report({'INFO'}, "；".join(msgs))
        return {'FINISHED'}


CHK_ATTR = "XM_Check"
CHK_BASE = (0.72, 0.72, 0.72, 1.0)
CHK_PURPLE = (0.62, 0.12, 0.95, 1.0)
CHK_PURPLE_SOFT = (0.70, 0.48, 0.85, 1.0)


def _views(context):
    for area in context.screen.areas if context.screen else []:
        if area.type == 'VIEW_3D':
            for sp in area.spaces:
                if sp.type == 'VIEW_3D':
                    yield sp


def paint_check(context, ob, cols):
    """把每个顶点的颜色写进 XM_Check 顶点色，并让视图用顶点色显示"""
    me = ob.data
    prev = me.color_attributes.active_color.name if me.color_attributes.active_color else ""
    if "xm_prev_col" not in ob:
        ob["xm_prev_col"] = prev if prev != CHK_ATTR else ""
    att = me.color_attributes.get(CHK_ATTR)
    if att is None or att.domain != 'POINT' or att.data_type != 'FLOAT_COLOR':
        if att is not None:
            me.color_attributes.remove(att)
        att = me.color_attributes.new(CHK_ATTR, 'FLOAT_COLOR', 'POINT')
    flat = [c for col in cols for c in col]
    att.data.foreach_set("color", flat)
    me.color_attributes.active_color = att
    me.update()
    for sp in _views(context):
        if "xm_prev_shading" not in ob:
            ob["xm_prev_shading"] = sp.shading.type + "|" + sp.shading.color_type
        sp.shading.type = 'SOLID'
        for ct in ('VERTEX', 'ATTRIBUTE'):     # 4.x/5.x 叫 VERTEX，老版本叫 ATTRIBUTE
            try:
                sp.shading.color_type = ct
                break
            except TypeError:
                pass


class XMP_OT_show(bpy.types.Operator):
    """用顶点色标出有问题的地方：破面是紫色，太薄从黄到红，越薄越红"""
    bl_idname = "xmp.show"
    bl_label = "显示问题"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(items=[('NONMAN', "破面", ""), ('THIN', "太薄", "")])

    def execute(self, context):
        ob = context.active_object
        if ob is None or ob.type != 'MESH':
            self.report({'ERROR'}, "先选中一个模型")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        bm = bm_of(ob)
        bm.verts.ensure_lookup_table()
        cols = [CHK_BASE] * len(bm.verts)
        if self.kind == 'NONMAN':
            bad = set()
            for e in bm.edges:
                if not e.is_manifold:
                    bad.update(v.index for v in e.verts)
            # 周围一圈淡紫，细线也看得清
            for i in list(bad):
                for e in bm.verts[i].link_edges:
                    o = e.other_vert(bm.verts[i]).index
                    if o not in bad:
                        cols[o] = CHK_PURPLE_SOFT
            for i in bad:
                cols[i] = CHK_PURPLE
            n = sum(1 for e in bm.edges if not e.is_manifold)
            msg = "破面 %d 条边，已标成紫色" % n if n else "没有破面"
        else:
            mt = context.scene.xmp.min_thick
            # 世界坐标下量厚度：顶点沿法线反方向打一条射线，打到对面的距离就是厚度
            bmw = bm.copy()
            bmw.transform(ob.matrix_world)
            bmw.verts.ensure_lookup_table()
            bmw.normal_update()
            tree = BVHTree.FromBMesh(bmw)
            reach, eps, cnt = mt * 2.0, mt * 0.01, 0
            wm = context.window_manager
            wm.progress_begin(0, len(bmw.verts))
            for v in bmw.verts:
                no = v.normal
                if no.length_squared == 0:
                    continue
                hit = tree.ray_cast(v.co - no * eps, -no, reach)
                if hit[0] is None:
                    continue
                t = hit[3] + eps
                k = max(0.0, min(1.0, t / reach))          # 0 = 最薄（红）  1 = 刚好够厚（黄）
                cols[v.index] = (1.0, 0.85 * k, 0.0, 1.0)
                if t < mt:
                    cnt += 1
                if v.index % 5000 == 0:
                    wm.progress_update(v.index)
            wm.progress_end()
            bmw.free()
            msg = ("%d 个顶点薄于 %.1f mm：红色最薄，黄色接近下限" % (cnt, mt)) if cnt else "没有比 %.1f mm 薄的地方（黄色是接近下限的）" % mt
        bm.free()
        paint_check(context, ob, cols)
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class XMP_OT_clear_check(bpy.types.Operator):
    """删掉检查用的顶点色，视图恢复原来的显示方式"""
    bl_idname = "xmp.clear_check"
    bl_label = "清除标记"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ob = context.active_object
        if ob is None or ob.type != 'MESH':
            return {'CANCELLED'}
        me = ob.data
        att = me.color_attributes.get(CHK_ATTR)
        if att is not None:
            me.color_attributes.remove(att)
        prev = ob.get("xm_prev_col", "")
        if prev and me.color_attributes.get(prev):
            me.color_attributes.active_color = me.color_attributes[prev]
        sh = ob.get("xm_prev_shading", "")
        if sh:
            t, c = sh.split("|")
            for sp in _views(context):
                try:
                    sp.shading.type = t
                    sp.shading.color_type = c
                except Exception:
                    pass
        for k in ("xm_prev_col", "xm_prev_shading"):
            if k in ob:
                del ob[k]
        me.update()
        return {'FINISHED'}


class XMP_OT_fix(bpy.types.Operator):
    """合并重叠点、删松散点、补开口、统一法线"""
    bl_idname = "xmp.fix"
    bl_label = "自动修复"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obs = mesh_targets(context)
        if not obs:
            self.report({'ERROR'}, "先选中模型")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        out = []
        for ob in obs:
            bm = bm_of(ob)
            mn, mx = world_bbox([ob])
            n0 = len(bm.verts)
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=max(1e-5, max(mx - mn) * 1e-6))
            loose = [v for v in bm.verts if not v.link_faces]
            if loose:
                bmesh.ops.delete(bm, geom=loose, context='VERTS')
            bnd = [e for e in bm.edges if e.is_boundary]
            if bnd:
                bmesh.ops.holes_fill(bm, edges=bnd, sides=0)
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            left = sum(1 for e in bm.edges if not e.is_manifold)
            bm_write(bm, ob)
            bm.free()
            out.append("%s：合并 %d 个点，剩余破面 %d" % (ob.name, n0 - len(ob.data.vertices), left))
        self.report({'INFO'}, "；".join(out))
        return {'FINISHED'}


class XMP_OT_add_cut(bpy.types.Operator):
    """在模型中间加一个切割面，可以移动、旋转它来决定从哪里切"""
    bl_idname = "xmp.add_cut"
    bl_label = "加切割面"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = context.scene.xmp
        obs = mesh_targets(context)
        if not obs:
            self.report({'ERROR'}, "先选中要切的模型")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        mn, mx = world_bbox(obs)
        c = (mn + mx) / 2
        size = max(mx - mn) * 1.3
        bm = bmesh.new()
        bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=size / 2)
        me = bpy.data.meshes.new("XM_Cut")
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new("XM_Cut", me)
        context.scene.collection.objects.link(ob)
        ob[CUT_TAG] = True
        ob.location = c
        ob.rotation_euler = {'Z': (0, 0, 0), 'X': (0, math.pi / 2, 0), 'Y': (math.pi / 2, 0, 0)}[p.cut_dir]
        ob.display_type = 'WIRE'
        ob.show_in_front = True
        ob.color = (1.0, 0.42, 0.0, 1.0)
        ob.hide_render = True
        for o in context.selected_objects:
            o.select_set(False)
        ob.select_set(True)
        context.view_layer.objects.active = ob
        self.report({'INFO'}, "按 G 移动、R 旋转切割面，摆好后选中模型点「切开」")
        return {'FINISHED'}


class XMP_OT_cut(bpy.types.Operator):
    """用场景里所有切割面把选中的模型切开，自动封口、加插销和插孔"""
    bl_idname = "xmp.cut"
    bl_label = "切开"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = context.scene.xmp
        planes = [o for o in context.scene.objects if o.get(CUT_TAG)]
        parts = mesh_targets(context)
        if not planes:
            self.report({'ERROR'}, "先点「加切割面」")
            return {'CANCELLED'}
        if not parts:
            self.report({'ERROR'}, "选中要切的模型（可以连切割面一起框选）")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        base = parts[0].get(PART_TAG) or parts[0].name
        for ob in parts:
            bake_transform(ob)
        mn, mx = world_bbox(parts)
        eps = max(1e-5, max(mx - mn) * 1e-6)
        warn = []
        cuts = 0
        for pl in planes:
            co = pl.matrix_world.translation.copy()
            no = (pl.matrix_world.to_3x3() @ Vector((0, 0, 1))).normalized()
            new_parts = []
            for ob in parts:
                res = split(ob, co, no, eps)
                if res is None:
                    new_parts.append(ob)
                    continue
                a, b, caps, segs = res
                cuts += 1
                if p.peg_on:
                    for c, half in peg_points(caps, segs, no, p.peg_count, p.peg_d / 2):
                        if half < 0.6:
                            warn.append("有一处切口太小，没放插销")
                            continue
                        if half < p.peg_d / 2 - 1e-6:
                            warn.append("有插销缩小到 %.1fmm" % (half * 2))
                        male = peg_mesh(p.peg_shape, half, p.peg_len + 1.0, c + no * ((p.peg_len - 1.0) / 2), no)
                        mo = temp_object("XM_Peg", male, a)
                        male.free()
                        boolean(a, mo, 'UNION')
                        remove_object(mo)
                        hl = p.peg_len + p.clearance + 1.0
                        hole = peg_mesh(p.peg_shape, half + p.clearance, hl,
                                        c + no * ((p.peg_len + p.clearance - 1.0) / 2), no)
                        ho = temp_object("XM_Hole", hole, b)
                        hole.free()
                        boolean(b, ho, 'DIFFERENCE')
                        remove_object(ho)
                new_parts += [a, b]
            parts = new_parts
        if cuts == 0:
            self.report({'WARNING'}, "切割面没有碰到模型")
            return {'CANCELLED'}
        for pl in planes:
            remove_object(pl)
        parts.sort(key=lambda o: -world_bbox([o])[1].z)
        for i, ob in enumerate(parts, 1):
            ob.name = "%s_%02d" % (base, i)
            ob.data.name = ob.name
            ob[PART_TAG] = base
            ob.select_set(True)
        context.view_layer.objects.active = parts[0]
        msg = "切成了 %d 块" % len(parts)
        if warn:
            msg += "（" + "；".join(sorted(set(warn))) + "）"
        self.report({'WARNING'} if warn else {'INFO'}, msg)
        return {'FINISHED'}


class XMP_OT_hollow(bpy.types.Operator):
    """把选中的零件掏空，只留一层外壳。太薄的地方自动保持实心"""
    bl_idname = "xmp.hollow"
    bl_label = "掏空"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        p = context.scene.xmp
        obs = mesh_targets(context)
        if not obs:
            self.report({'ERROR'}, "先选中模型或零件")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        done, skipped, before, after = 0, [], 0.0, 0.0
        for ob in obs:
            if ob.get("xm_hollow"):
                skipped.append(ob.name + "（已经掏空过）")
                continue
            bake_transform(ob)
            v0 = analyse(ob, p.min_thick, sample_max=1)["vol"]
            if hollow(ob, p.wall, context):
                done += 1
                before += v0
                after += analyse(ob, p.min_thick, sample_max=1)["vol"]
            else:
                skipped.append(ob.name + "（太薄，放不下内腔）")
        msg = "掏空了 %d 个" % done
        if done:
            msg += "，树脂从约 %.1f ml 减到 %.1f ml" % (before / 1000, after / 1000)
        if skipped:
            msg += "；跳过：" + "、".join(skipped)
        sealed = sum(len(sealed_cavities(o)) for o in obs if o.get("xm_hollow"))
        if sealed:
            msg += "。⚠ 现在有 %d 个封闭空腔，打印时会形成吸盘，记得加排液孔" % sealed
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class XMP_OT_drain(bpy.types.Operator):
    """在模型表面打一个穿透外壳的排液孔，可以同时生成孔塞"""
    bl_idname = "xmp.drain"
    bl_label = "加排液孔"
    bl_options = {'REGISTER', 'UNDO'}

    where: EnumProperty(items=[('CURSOR', "3D 游标处", ""), ('BOTTOM', "最低点", ""),
                               ('AUTO', "每个封闭空腔", "给每个还没开孔的空腔，从离它最低点最近的外表面打孔")])

    def execute(self, context):
        p = context.scene.xmp
        if self.where == 'AUTO':
            obs = [o for o in mesh_targets(context) if not o.get("xm_plug")]
        else:
            ob = context.active_object
            obs = [ob] if ob is not None and ob.type == 'MESH' and not ob.get(CUT_TAG) else []
        if not obs:
            self.report({'ERROR'}, "先选中一个零件")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        r = p.drain_d / 2
        holes, plugs, fails = 0, [], 0
        for ob in obs:
            bake_transform(ob)
            wall = ob.get("xm_hollow") or p.wall
            n_plug = sum(1 for o in bpy.data.objects if o.get("xm_plug") and o.name.startswith(ob.name + "_plug"))
            jobs = []
            if self.where == 'AUTO':
                cav = sealed_cavities(ob)
                if cav:
                    bm = bm_of(ob)
                    bm.verts.index_update()
                    inner = set().union(*(c["verts"] for c in cav))
                    outer_faces = [f for f in bm.faces if f.verts[0].index not in inner]
                    tmp = bmesh.new()
                    vmap = {}
                    for f in outer_faces:
                        vs = []
                        for v in f.verts:
                            if v.index not in vmap:
                                vmap[v.index] = tmp.verts.new(v.co)
                            vs.append(vmap[v.index])
                        try:
                            tmp.faces.new(vs)
                        except ValueError:
                            pass
                    tree = BVHTree.FromBMesh(tmp)
                    tmp.free()
                    bm.free()
                    for c in cav:
                        loc, _, _, _ = tree.find_nearest(c["low"])
                        if loc is None:
                            continue
                        d = c["low"] - loc
                        if d.length < 1e-6:
                            continue
                        direction = d.normalized()
                        jobs.append((loc - direction * 1.0, direction, d.length + 2.0))
            else:
                bm = bm_of(ob)
                tree = BVHTree.FromBMesh(bm)
                if self.where == 'BOTTOM':
                    target = min(bm.verts, key=lambda v: v.co.z).co.copy()
                else:
                    target = context.scene.cursor.location.copy()
                bm.free()
                loc, no, _, _ = tree.find_nearest(target)
                if loc is None:
                    fails += 1
                    continue
                length = wall * 2.5 + 2.0
                jobs.append((loc + no * 1.0, -no, length))
            for start, direction, length in jobs:
                n_plug += 1
                ok, plug = drill(ob, start, direction, length, r, p.plug_on, p.plug_clear, n_plug)
                if ok:
                    holes += 1
                    if plug:
                        plugs.append(plug)
                else:
                    fails += 1
        if self.where == 'AUTO' and holes == 0 and fails == 0:
            self.report({'INFO'}, "没有封闭空腔，不用打孔")
            return {'FINISHED'}
        left = sum(len(sealed_cavities(o)) for o in obs if o.get("xm_hollow"))
        msg = "打了 %d 个孔" % holes
        if plugs:
            msg += "，生成 %d 个塞子" % len(plugs)
        if fails:
            msg += "，%d 处失败（换个位置试试）" % fails
        if left:
            msg += "；⚠ 还有 %d 个封闭空腔" % left
        elif any(o.get("xm_hollow") for o in obs):
            msg += "；空腔都通了"
        if self.where != 'AUTO' and not obs[0].get("xm_hollow"):
            msg += "（这个零件还没掏空，孔只是一个凹坑）"
        self.report({'WARNING'} if (fails or left) else {'INFO'}, msg)
        return {'FINISHED'}


class XMP_OT_export(bpy.types.Operator):
    """把选中的零件分别导出成 STL，一个零件一个文件"""
    bl_idname = "xmp.export"
    bl_label = "分件导出 STL"

    def execute(self, context):
        p = context.scene.xmp
        obs = mesh_targets(context)
        if not obs:
            self.report({'ERROR'}, "先选中要导出的零件")
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        sealed = [o.name for o in obs if o.get("xm_hollow") and sealed_cavities(o)]
        folder = out_dir(p)
        keep_sel = list(context.selected_objects)
        keep_act = context.view_layer.objects.active
        files = []
        for src in obs:
            # 先自己用 Beauty 方式三角化一份再导出：Blender 自带 STL 导出对凹多边形的三角化
            # 偶尔会产生「一条边被 4 个三角形共用」，切片软件会报破面
            bm = bmesh.new()
            bm.from_mesh(src.data)
            bm.transform(src.matrix_world)
            bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method='BEAUTY', ngon_method='BEAUTY')
            ob = temp_object("XM_Export", bm, src)
            bm.free()
            for o in context.selected_objects:
                o.select_set(False)
            ob.select_set(True)
            context.view_layer.objects.active = ob
            name = safe_name((p.prefix + "_" if p.prefix else "") + src.name)
            path = os.path.join(folder, name + ".stl")
            try:
                if hasattr(bpy.ops.wm, "stl_export"):
                    bpy.ops.wm.stl_export(filepath=path, export_selected_objects=True,
                                          ascii_format=False, global_scale=1.0, use_scene_unit=False)
                else:
                    bpy.ops.export_mesh.stl(filepath=path, use_selection=True, global_scale=1.0)
                files.append(os.path.basename(path))
            except Exception as e:
                self.report({'ERROR'}, "%s 导出失败：%s" % (src.name, e))
            remove_object(ob)
        for o in context.selected_objects:
            o.select_set(False)
        for o in keep_sel:
            o.select_set(True)
        context.view_layer.objects.active = keep_act
        if sealed:
            self.report({'WARNING'}, "导出了 %d 个文件到 %s。⚠ %s 还有封闭空腔没开孔，打印时会形成吸盘" % (
                len(files), folder, "、".join(sealed)))
        else:
            self.report({'INFO'}, "导出了 %d 个文件到 %s" % (len(files), folder))
        return {'FINISHED'}


# ---------------------------------------------------------------- 面板

def _split(layout):
    layout.use_property_split = True
    layout.use_property_decorate = False
    return layout


class XMP_PT_base:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "XM_Print"


def xm_credit(lay):
    """面板底部的署名：免费插件 + 官方下载地址"""
    col = lay.column(align=True)
    col.scale_y = 0.8
    col.enabled = False
    col.label(text="免费插件 · 作者 XM · GPL-3.0", icon='URL')
    col.label(text="官方下载：caoluofei.github.io/xm-tools")


class XMP_PT_main(XMP_PT_base, bpy.types.Panel):
    bl_idname = "XMP_PT_main"
    bl_label = "XM_Print"
    bl_order = 0

    def draw_header(self, context):
        self.layout.label(icon='MOD_REMESH')

    def draw(self, context):
        lay = self.layout
        obs = mesh_targets(context, remember=False)
        box = lay.box()
        if not obs:
            box.label(text="选中要打印的模型", icon='INFO')
            xm_credit(lay)
            return
        mn, mx = world_bbox_cached(obs)
        d = mx - mn
        col = box.column(align=True)
        col.label(text="%s%s" % (obs[0].name, " 等 %d 个" % len(obs) if len(obs) > 1 else ""),
                  icon='MESH_DATA')
        col.label(text="%.1f × %.1f × %.1f mm" % (d.x, d.y, d.z), icon='FULLSCREEN_ENTER')
        chk = obs[0].get("xm_chk")
        if chk and len(obs) == 1:
            bad = chk["nonman"] > 0 or chk["loose"] > 0
            col.label(text="破面 %d · 薄处 %.1f%% · 约 %.1f ml" % (chk["nonman"], chk["thin"], chk["vol"]),
                      icon='ERROR' if bad else 'CHECKMARK')
        if obs[0].get("xm_hollow"):
            col.label(text="已掏空，壁厚 %.1f mm" % obs[0]["xm_hollow"], icon='MOD_SOLIDIFY')
            if chk and len(obs) == 1 and chk.get("sealed"):
                col.label(text="⚠ %d 个封闭空腔没开孔（会形成吸盘）" % chk["sealed"], icon='ERROR')
        if obs[0].get("xm_plug"):
            col.label(text="这是孔塞，打印后塞回排液孔", icon='MESH_CYLINDER')
        lay.label(text="顺序：缩放 → 检查 → 切件 → 掏空 → 排液孔 → 导出")
        xm_credit(lay)


class XMP_PT_scale(XMP_PT_base, bpy.types.Panel):
    bl_label = "① 尺寸"
    bl_order = 1

    def draw(self, context):
        p = context.scene.xmp
        lay = self.layout
        col = _split(lay.column())
        col.prop(p, "height", text="目标高度 (mm)")
        col.prop(p, "ground")
        row = lay.row(align=True)
        for h in (100, 150, 200, 250, 300):
            row.operator("xmp.scale", text=str(h)).preset = h
        r = lay.row()
        r.scale_y = 1.3
        r.operator("xmp.scale", icon='FULLSCREEN_ENTER')


class XMP_PT_check(XMP_PT_base, bpy.types.Panel):
    bl_label = "② 检查与修复"
    bl_order = 2

    def draw(self, context):
        p = context.scene.xmp
        lay = self.layout
        _split(lay.column()).prop(p, "min_thick", text="最小壁厚 (mm)")
        r = lay.row()
        r.scale_y = 1.3
        r.operator("xmp.check", icon='VIEWZOOM')
        row = lay.row(align=True)
        row.operator("xmp.show", text="显示破面", icon='MOD_EDGESPLIT').kind = 'NONMAN'
        row.operator("xmp.show", text="显示太薄", icon='MOD_THICKNESS').kind = 'THIN'
        ob = context.active_object
        if ob and ob.type == 'MESH' and ob.data.color_attributes.get(CHK_ATTR):
            lay.operator("xmp.clear_check", icon='X')
        lay.operator("xmp.fix", icon='TOOL_SETTINGS')


class XMP_PT_cut(XMP_PT_base, bpy.types.Panel):
    bl_label = "③ 切件"
    bl_order = 3

    def draw(self, context):
        p = context.scene.xmp
        lay = self.layout
        row = lay.row(align=True)
        row.prop(p, "cut_dir", expand=True)
        lay.operator("xmp.add_cut", icon='MOD_BOOLEAN')
        n = sum(1 for o in context.scene.objects if o.get(CUT_TAG))
        lay.label(text="场景里有 %d 个切割面" % n if n else "还没有切割面", icon='INFO')
        box = lay.box()
        box.prop(p, "peg_on")
        col = _split(box.column())
        col.active = p.peg_on
        col.row().prop(p, "peg_shape", expand=True)
        col.prop(p, "peg_count")
        sub = col.column(align=True)
        sub.prop(p, "peg_d", text="直径 (mm)")
        sub.prop(p, "peg_len", text="长度 (mm)")
        col.prop(p, "clearance", text="公差 (mm)")
        r = lay.row()
        r.scale_y = 1.3
        r.operator("xmp.cut", icon='SCULPTMODE_HLT')


class XMP_PT_hollow(XMP_PT_base, bpy.types.Panel):
    bl_label = "④ 掏空与排液孔"
    bl_order = 4

    def draw(self, context):
        p = context.scene.xmp
        lay = self.layout
        _split(lay.column()).prop(p, "wall", text="壁厚 (mm)")
        r = lay.row()
        r.scale_y = 1.3
        r.operator("xmp.hollow", icon='MOD_SOLIDIFY')
        lay.separator()
        col = _split(lay.column())
        col.prop(p, "drain_d", text="孔径 (mm)")
        col.prop(p, "plug_on")
        sub = col.column()
        sub.active = p.plug_on
        sub.prop(p, "plug_clear", text="塞子公差 (mm)")
        r = lay.row()
        r.scale_y = 1.3
        r.operator("xmp.drain", text="给封闭空腔自动打孔", icon='MOD_BOOLEAN').where = 'AUTO'
        row = lay.row(align=True)
        row.operator("xmp.drain", text="打在最低点", icon='TRIA_DOWN_BAR').where = 'BOTTOM'
        row.operator("xmp.drain", text="打在 3D 游标处", icon='PIVOT_CURSOR').where = 'CURSOR'
        lay.label(text="Shift + 右键 在模型表面放 3D 游标", icon='INFO')
        lay.label(text="孔尽量打在靠近打印平台的一侧", icon='INFO')


class XMP_PT_export(XMP_PT_base, bpy.types.Panel):
    bl_label = "⑤ 导出"
    bl_order = 5

    def draw(self, context):
        p = context.scene.xmp
        lay = self.layout
        col = _split(lay.column())
        col.prop(p, "out_dir", text="文件夹")
        col.prop(p, "prefix", text="前缀")
        r = lay.row()
        r.scale_y = 1.5
        r.operator("xmp.export", icon='EXPORT')


classes = (
    XMP_Props,
    XMP_OT_scale, XMP_OT_check, XMP_OT_show, XMP_OT_clear_check, XMP_OT_fix,
    XMP_OT_add_cut, XMP_OT_cut, XMP_OT_hollow, XMP_OT_drain, XMP_OT_export,
    XMP_PT_main, XMP_PT_scale, XMP_PT_check, XMP_PT_cut, XMP_PT_hollow, XMP_PT_export,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.xmp = PointerProperty(type=XMP_Props)
    if _bbox_invalidate not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_bbox_invalidate)


def unregister():
    if _bbox_invalidate in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_bbox_invalidate)
    _BBOX_CACHE.clear()
    del bpy.types.Scene.xmp
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
