# SPDX-License-Identifier: GPL-3.0-or-later
# XM_Blocks — 在 Blender 视图里玩的掉落方块小游戏
# 作者 XM · 免费插件 · GPL-3.0 · 官方下载：caoluofei.github.io/xm-tools

bl_info = {
    "name": "XM_Blocks",
    "author": "XM",
    "version": (1, 2, 0),
    "blender": (4, 0, 0),
    "location": "3D 视图 › 侧栏（N）› XM_Blocks",
    "description": "渲染等得无聊？直接在 3D 视图里玩掉落方块（轻量：没有音效，画面有变化才重画）",
    "category": "3D View",
    "doc_url": "https://caoluofei.github.io/xm-tools/",
}

import bpy
import random
import time

# ---------------------------------------------------------------- 游戏逻辑（跟 Blender 无关，可以单独测试）
W, H = 10, 20
SHAPES = {   # 每种方块 4 个旋转状态，坐标 (x, y)，y 向下
    'I': [[(0, 1), (1, 1), (2, 1), (3, 1)], [(2, 0), (2, 1), (2, 2), (2, 3)],
          [(0, 2), (1, 2), (2, 2), (3, 2)], [(1, 0), (1, 1), (1, 2), (1, 3)]],
    'O': [[(1, 0), (2, 0), (1, 1), (2, 1)]] * 4,
    'T': [[(1, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (1, 1), (2, 1), (1, 2)],
          [(0, 1), (1, 1), (2, 1), (1, 2)], [(1, 0), (0, 1), (1, 1), (1, 2)]],
    'S': [[(1, 0), (2, 0), (0, 1), (1, 1)], [(1, 0), (1, 1), (2, 1), (2, 2)],
          [(1, 1), (2, 1), (0, 2), (1, 2)], [(0, 0), (0, 1), (1, 1), (1, 2)]],
    'Z': [[(0, 0), (1, 0), (1, 1), (2, 1)], [(2, 0), (1, 1), (2, 1), (1, 2)],
          [(0, 1), (1, 1), (1, 2), (2, 2)], [(1, 0), (0, 1), (1, 1), (0, 2)]],
    'J': [[(0, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (2, 0), (1, 1), (1, 2)],
          [(0, 1), (1, 1), (2, 1), (2, 2)], [(1, 0), (1, 1), (0, 2), (1, 2)]],
    'L': [[(2, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (1, 1), (1, 2), (2, 2)],
          [(0, 1), (1, 1), (2, 1), (0, 2)], [(0, 0), (1, 0), (1, 1), (1, 2)]],
}
COLORS = {'I': (0.30, 0.85, 0.95), 'O': (0.98, 0.82, 0.25), 'T': (0.75, 0.45, 0.95), 'S': (0.40, 0.90, 0.45),
          'Z': (0.95, 0.35, 0.35), 'J': (0.35, 0.50, 0.98), 'L': (0.98, 0.58, 0.20)}
KICKS = [(0, 0), (-1, 0), (1, 0), (0, -1), (-2, 0), (2, 0)]   # 转不过去就左右挪一挪再试
LINE_SCORE = [0, 100, 300, 500, 800]


class Game:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.board = [[None] * W for _ in range(H)]
        self.bag = []
        self.next = [self._draw() for _ in range(3)]
        self.hold = None
        self.can_hold = True
        self.score = self.lines = 0
        self.level = 1
        self.over = False
        self.paused = False
        self.events = []         # 给外面放音效用
        self.spawn()

    def _draw(self):
        if not self.bag:
            self.bag = list(SHAPES)
            self.rng.shuffle(self.bag)
        return self.bag.pop()

    def spawn(self, kind=None):
        self.kind = kind or self.next.pop(0)
        if kind is None:
            self.next.append(self._draw())
        self.rot = 0
        self.ground_t = None
        self.resets = 0
        self.x = 3
        self.y = -1 if self.kind == 'I' else 0
        if not self.fits(self.x, self.y, self.rot):
            self.over = True
            self.events.append('over')

    def cells(self, x=None, y=None, rot=None):
        x = self.x if x is None else x
        y = self.y if y is None else y
        rot = self.rot if rot is None else rot
        return [(x + cx, y + cy) for cx, cy in SHAPES[self.kind][rot]]

    def fits(self, x, y, rot):
        for cx, cy in self.cells(x, y, rot):
            if cx < 0 or cx >= W or cy >= H:
                return False
            if cy >= 0 and self.board[cy][cx]:
                return False
        return True

    def move(self, dx):
        if self.fits(self.x + dx, self.y, self.rot):
            self.x += dx
            self.events.append('move')
            self._touch()
            return True
        return False

    def rotate(self, d=1):
        r = (self.rot + d) % 4
        for kx, ky in KICKS:
            if self.fits(self.x + kx, self.y + ky, r):
                self.x += kx
                self.y += ky
                self.rot = r
                self.events.append('rotate')
                self._touch()
                return True
        return False

    def ghost_y(self):
        y = self.y
        while self.fits(self.x, y + 1, self.rot):
            y += 1
        return y

    LOCK_DELAY = 0.5     # 碰到地面后还有半秒可以左右挪、转（跟现在的正版规则一样）
    LOCK_RESETS = 15     # 最多续 15 次，防止一直转着不落

    def on_ground(self):
        return not self.fits(self.x, self.y + 1, self.rot)

    def step(self, soft=False):
        """往下掉一格；碰到地面不会马上锁住，等 tick() 里的落地缓冲到时间"""
        if self.fits(self.x, self.y + 1, self.rot):
            self.y += 1
            if soft:
                self.score += 1
            if self.on_ground():
                self.ground_t = time.perf_counter()
            return False
        if self.ground_t is None:
            self.ground_t = time.perf_counter()
        return False

    def tick(self):
        """每帧调用：落地缓冲时间到了才锁住"""
        if self.on_ground():
            if self.ground_t is None:
                self.ground_t = time.perf_counter()
            elif time.perf_counter() - self.ground_t >= self.LOCK_DELAY:
                self.lock()
        else:
            self.ground_t = None

    def _touch(self):
        """在地面上挪动或旋转：重新计时（有次数上限）"""
        if self.ground_t is not None and self.resets < self.LOCK_RESETS:
            self.resets += 1
            self.ground_t = time.perf_counter()

    def hard_drop(self):
        g = self.ghost_y()
        self.score += 2 * (g - self.y)
        self.y = g
        self.events.append('drop')
        self.lock()

    def do_hold(self):
        if not self.can_hold:
            return
        k = self.kind
        if self.hold:
            self.spawn(self.hold)
        else:
            self.spawn()
        self.hold = k
        self.can_hold = False
        self.events.append('hold')

    def lock(self):
        for cx, cy in self.cells():
            if cy < 0:
                self.over = True
                self.events.append('over')
                return
            self.board[cy][cx] = self.kind
        full = [r for r in range(H) if all(self.board[r])]
        if full:
            for r in full:
                del self.board[r]
                self.board.insert(0, [None] * W)
            self.score += LINE_SCORE[len(full)] * self.level
            self.lines += len(full)
            old = self.level
            self.level = 1 + self.lines // 10
            self.events.append('tetris' if len(full) == 4 else 'clear')
            if self.level > old:
                self.events.append('level')
        else:
            self.events.append('lock')
        self.can_hold = True
        self.spawn()

    def interval(self):
        """每掉一格的秒数，等级越高越快"""
        return max(0.05, 1.0 * (0.85 ** (self.level - 1)))


# ---------------------------------------------------------------- 画面
def _theme():
    """跟 XM_Studio 的界面风格走；没装就用橙色"""
    style = 'BLENDER'
    try:
        for k, ad in bpy.context.preferences.addons.items():
            if k.split(".")[-1] == "xm_studio" and ad.preferences:
                style = ad.preferences.ui_style
    except Exception:
        pass
    return {'EVA': (1.0, 0.42, 0.0), 'CANDY': (1.0, 0.56, 0.75), 'GB': (0.66, 0.74, 0.55)}.get(style, (0.96, 0.47, 0.16))


def _shade(c, k):
    return tuple(min(1.0, max(0.0, v * k)) for v in c)


def draw_game(op):
    import gpu
    import blf
    from gpu_extras.batch import batch_for_shader
    region = bpy.context.region
    if region is None or bpy.context.area != op.area:
        return
    _draw(op, region.width, region.height)


def _draw(op, rw, rh):
    import gpu
    import blf
    from gpu_extras.batch import batch_for_shader
    g = op.game
    cs = max(8, int(min(rh * 0.82 / H, rw * 0.5 / (W + 9))))
    bw, bh = cs * W, cs * H
    ox = (rw - (bw + cs * 7)) // 2
    oy = (rh - bh) // 2
    acc = op.accent
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    rects = {}   # 颜色 -> 三角形顶点，一次画一种颜色

    def rect(x, y, w, h, col):
        rects.setdefault(col, []).extend([(x, y), (x + w, y), (x + w, y + h), (x, y), (x + w, y + h), (x, y + h)])

    def cell(px, py, col, alpha=1.0, size=cs):
        c = tuple(col) + (alpha,)
        hi = _shade(col, 1.35) + (alpha,)
        lo = _shade(col, 0.6) + (alpha,)
        b = max(1, size // 6)
        rect(px, py, size, size, lo)
        rect(px, py + b, size - b, size - b, hi)
        rect(px + b, py + b, size - 2 * b, size - 2 * b, c)

    def bx(cx, cy):       # 格子坐标 -> 像素（y 往下）
        return ox + cx * cs, oy + (H - 1 - cy) * cs

    # 背景板
    rect(ox - cs * 0.5, oy - cs * 2.4, bw + cs * 8, bh + cs * 2.9, (0.04, 0.04, 0.05, 0.88))
    rect(ox - 3, oy - 3, bw + 6, bh + 6, acc + (1.0,))
    rect(ox, oy, bw, bh, (0.07, 0.07, 0.09, 1.0))
    for x in range(1, W):
        rect(ox + x * cs, oy, 1, bh, (1, 1, 1, 0.04))
    for y in range(1, H):
        rect(ox, oy + y * cs, bw, 1, (1, 1, 1, 0.04))
    # 已经落下的
    for y in range(H):
        for x in range(W):
            k = g.board[y][x]
            if k:
                cell(*bx(x, y), COLORS[k])
    if not g.over:
        # 影子
        gy = g.ghost_y()
        for cx, cy in g.cells(y=gy):
            if cy >= 0:
                px, py = bx(cx, cy)
                rect(px + 2, py + 2, cs - 4, cs - 4, COLORS[g.kind] + (0.22,))
        for cx, cy in g.cells():
            if cy >= 0:
                cell(*bx(cx, cy), COLORS[g.kind])
    # 右边：下一个、暂存
    sx = ox + bw + cs

    def mini(kind, top, label):
        texts.append((label, sx, top, int(cs * 0.55), acc))
        if not kind:
            return
        s = int(cs * 0.6)
        for cx, cy in SHAPES[kind][0]:
            cell(sx + cx * s, top - cs * 0.6 - (cy + 1) * s, COLORS[kind], 1.0, s)

    texts = []
    top = oy + bh
    mini(g.next[0], top - cs * 0.3, "NEXT")
    for i, k in enumerate(g.next[1:3]):
        s = int(cs * 0.4)
        for cx, cy in SHAPES[k][0]:
            cell(sx + cx * s, top - cs * (3.6 + i * 1.6) - cy * s, COLORS[k], 0.7, s)
    mini(g.hold, top - cs * 7.2, "HOLD")
    if not g.can_hold and g.hold:
        texts.append(("--", sx + cs * 2.5, top - cs * 7.2, int(cs * 0.5), (0.5, 0.5, 0.5)))
    stats = [("SCORE", str(g.score)), ("LINES", str(g.lines)), ("LEVEL", str(g.level)), ("BEST", str(op.best))]
    for i, (a, b) in enumerate(stats):
        y = top - cs * (11 + i * 1.7)
        texts.append((a, sx, y, int(cs * 0.45), (0.6, 0.6, 0.65)))
        texts.append((b, sx, y - cs * 0.75, int(cs * 0.62), (1, 1, 1)))
    texts.append(("← → 移动  ↑ 转  ↓ 快落", ox, oy - cs * 1.1, int(cs * 0.42), (0.7, 0.7, 0.75)))
    texts.append(("空格 直落  C 暂存  P 暂停  Esc 退出", ox, oy - cs * 1.8, int(cs * 0.42), (0.7, 0.7, 0.75)))
    # 暂停 / 结束遮罩
    if g.paused or g.over:
        rect(ox, oy, bw, bh, (0, 0, 0, 0.65))
        big = "PAUSE" if g.paused else "GAME OVER"
        texts.append((big, ox + bw / 2, oy + bh / 2 + cs * 0.3, int(cs * 0.9), acc, True))
        sub = "P 继续" if g.paused else "R 再来一局   Esc 退出"
        texts.append((sub, ox + bw / 2, oy + bh / 2 - cs * 0.9, int(cs * 0.45), (1, 1, 1), True))

    for col, verts in rects.items():
        batch = batch_for_shader(shader, 'TRIS', {"pos": verts})
        shader.bind()
        shader.uniform_float("color", col if len(col) == 4 else tuple(col) + (1.0,))
        batch.draw(shader)
    gpu.state.blend_set('NONE')

    for t in texts:
        s, x, y, size, col = t[:5]
        blf.size(0, max(8, size))
        if len(t) > 5 and t[5]:
            w, _ = blf.dimensions(0, s)
            x -= w / 2
        blf.position(0, x, y, 0)
        blf.color(0, col[0], col[1], col[2], 1.0)
        blf.draw(0, s)


# ---------------------------------------------------------------- Blender 部分
def _prefs():
    ad = bpy.context.preferences.addons.get(__name__)
    return ad.preferences if ad else None


class XMBK_Prefs(bpy.types.AddonPreferences):
    bl_idname = __name__
    best: bpy.props.IntProperty(name="最高分", default=0)
    def draw(self, context):
        self.layout.label(text="最高分：%d" % self.best)


class XMBK_OT_play(bpy.types.Operator):
    """在当前 3D 视图里开一局。玩的时候视图不会跟着动，Esc 退出"""
    bl_idname = "xmbk.play"
    bl_label = "开始游戏"

    _running = False

    def invoke(self, context, event):
        if XMBK_OT_play._running:
            self.report({'INFO'}, "已经在玩啦")
            return {'CANCELLED'}
        if context.area is None or context.area.type != 'VIEW_3D':
            self.report({'WARNING'}, "要在 3D 视图里点")
            return {'CANCELLED'}
        XMBK_OT_play._running = True
        self.area = context.area
        self.game = Game()
        pr = _prefs()
        self.best = pr.best if pr else 0
        self.accent = _theme()
        self.key = None
        self.last = time.perf_counter()
        self.acc = 0.0
        self.held = {}      # 按住左右/下时的连发
        self.handle = bpy.types.SpaceView3D.draw_handler_add(draw_game, (self,), 'WINDOW', 'POST_PIXEL')
        self.timer = context.window_manager.event_timer_add(1 / 30, window=context.window)
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def finish(self, context):
        XMBK_OT_play._running = False
        try:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle, 'WINDOW')
        except Exception:
            pass
        try:
            context.window_manager.event_timer_remove(self.timer)
        except Exception:
            pass
        self.save_best()
        if self.area:
            self.area.tag_redraw()

    def save_best(self):
        if self.game.score > self.best:
            self.best = self.game.score
            pr = _prefs()
            if pr:
                pr.best = self.best
                try:
                    bpy.ops.wm.save_userpref()
                except Exception:
                    pass

    def sfx(self):
        """处理游戏事件；只有画面真的变了才重画，渲染、去噪的时候不跟 Blender 抢资源"""
        g = self.game
        if 'over' in g.events:
            self.save_best()
        g.events.clear()
        key = (g.kind, g.x, g.y, g.rot, g.score, g.lines, g.hold, g.over, g.paused)
        if key != self.key:
            self.key = key
            try:
                self.area.tag_redraw()
            except ReferenceError:
                pass

    def modal(self, context, event):
        g = self.game
        try:
            self.area.type
        except ReferenceError:
            self.finish(context)
            return {'CANCELLED'}
        t = event.type
        if t == 'ESC' and event.value == 'PRESS':
            self.finish(context)
            return {'FINISHED'}
        if t == 'TIMER':
            now = time.perf_counter()
            dt = min(0.1, now - self.last)
            self.last = now
            if not g.over and not g.paused:
                # 按住连发：先停 0.17 秒，之后每 0.05 秒一次
                for k, (t0, tn) in list(self.held.items()):
                    if now >= tn:
                        if k == 'LEFT_ARROW':
                            g.move(-1)
                        elif k == 'RIGHT_ARROW':
                            g.move(1)
                        elif k == 'DOWN_ARROW':
                            g.step(soft=True)
                        self.held[k] = (t0, now + (0.03 if k == 'DOWN_ARROW' else 0.05))
                self.acc += dt
                if self.acc >= g.interval():
                    self.acc = 0.0
                    g.step()
                g.tick()
            self.sfx()
            return {'RUNNING_MODAL'}
        # 鼠标在视图外就不拦，方便点别的面板
        if t in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'WINDOW_DEACTIVATE'}:
            return {'PASS_THROUGH'}
        if event.value == 'RELEASE':
            self.held.pop(t, None)
            return {'RUNNING_MODAL'}
        if event.value != 'PRESS':
            return {'RUNNING_MODAL'}
        if g.over:
            if t == 'R':
                self.save_best()
                self.game = Game()
                self.acc = 0.0
                self.sfx()
            return {'RUNNING_MODAL'}
        if t == 'P':
            g.paused = not g.paused
            self.sfx()
            return {'RUNNING_MODAL'}
        if g.paused:
            return {'RUNNING_MODAL'}
        now = time.perf_counter()
        if t == 'LEFT_ARROW' or t == 'A':
            g.move(-1)
            self.held['LEFT_ARROW'] = (now, now + 0.17)
        elif t == 'RIGHT_ARROW' or t == 'D':
            g.move(1)
            self.held['RIGHT_ARROW'] = (now, now + 0.17)
        elif t == 'DOWN_ARROW' or t == 'S':
            g.step(soft=True)
            self.held['DOWN_ARROW'] = (now, now + 0.12)
            self.acc = 0.0
        elif t in {'UP_ARROW', 'X', 'W'}:
            g.rotate(1)
        elif t == 'Z':
            g.rotate(-1)
        elif t == 'SPACE':
            g.hard_drop()
            self.acc = 0.0
        elif t in {'C', 'LEFT_SHIFT', 'RIGHT_SHIFT'}:
            g.do_hold()
        self.sfx()
        return {'RUNNING_MODAL'}


class XMBK_PT_main(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "XM_Blocks"
    bl_label = "XM_Blocks"

    def draw_header(self, context):
        self.layout.label(icon='MESH_GRID')

    def draw(self, context):
        lay = self.layout
        pr = _prefs()
        r = lay.row()
        r.scale_y = 1.8
        r.operator("xmbk.play", icon='PLAY')
        box = lay.box()
        col = box.column(align=True)
        col.label(text="← →  移动", icon='EVENT_LEFT_ARROW')
        col.label(text="↑ / X  旋转    Z  反转", icon='FILE_REFRESH')
        col.label(text="↓  快落    空格  直落", icon='SORT_DESC')
        col.label(text="C  暂存    P  暂停", icon='PAUSE')
        col.label(text="Esc  退出    R  再来一局", icon='CANCEL')
        if pr:
            lay.label(text="最高分：%d" % pr.best, icon='SOLO_ON')
        c = lay.column(align=True)
        c.scale_y = 0.8
        c.enabled = False
        c.label(text="免费插件 · 作者 XM · GPL-3.0", icon='URL')
        c.label(text="官方下载：caoluofei.github.io/xm-tools")


classes = (XMBK_Prefs, XMBK_OT_play, XMBK_PT_main)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    XMBK_OT_play._running = False
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
