# XM_TOOLS 源文件

网站 https://caoluofei.github.io/xm-tools/ 的源码。网站本身（`xm-tools/index.html`）是从这里生成的，**不要直接改 `xm-tools/index.html`**，改这里再重新生成。

## 文件在哪

| 路径 | 是什么 |
|---|---|
| `src/site/index.src.html` | 网站源码（HTML + CSS + JS 全在一个文件里） |
| `src/i18n/dict.py` | 中 → 日 / 英 翻译词典 `D = {中文: (日语, 英语)}`，新增文字时在末尾 `D.update({...})` |
| `src/build.py` | 生成脚本 |
| `xm-tools/xm_cinema.py` `xm_studio.py` `xm_print.py` `xm_pixel.py` | 四个已上线插件的源码，**直接改这里**（网页顺序：Studio、Cinema、Print、Pixel） |
| `src/plugins/xm_blocks.py` | 还没上线的插件（XM_Blocks 掉落方块小游戏，1.2.0） |
| `src/compose/` | 磁带机歌曲的生成脚本（`gen.py` 是公共函数；`sam.py`、`blender.py`、`rock.py` 各生成一组歌，输出的 JS 再贴进 `SONGS`） |

## 改完怎么生成

```
python3 src/build.py
```

会生成两个文件：
- `xm-tools/index.html`：GitHub 版，下载按钮直接链接 `xm-tools/` 里的 `.py`
- `src/_artifact.html`：Claude 网页版，全部插件源码打包进页面（不进 git）。要更新 Claude 上的网页版，就把这个文件发布到 artifact `27797913-f681-48ad-89d2-0d402bd533d7`

## 约定

- 插件统一用 `XM_` 开头命名，GPL-3.0，面板底部带「免费插件 · 作者 XM」署名
- 插件版本号改了，记得同时改：插件里的 `bl_info["version"]`、网页上的 `VER x.x.x`、`TOOLS` 里的 `ver`、`LOG` 最前面加一条更新日志
- 网页上新加的中文都要在 `dict.py` 里补日语和英语
- 网页里 `/* 下载：` 到 `/* 多语言：把页面` 之间的代码在 GitHub 版会被替换掉，别把其他功能写在这一段里

## XM_Cinema 开发笔记（0.3.1）

- 源码：`xm-tools/xm_cinema.py`，单文件 Blender 插件，侧栏标签 XM_Cinema。网页顺序是 Studio、Cinema、Print、Pixel。
- 定位：XM_Studio 管影棚，XM_Cinema 管外景（物理天空、时间、天气、地面、云影、远景雾），外加镜头表、一键运镜、灯组、电影后期、像素化、批量渲染。
- 云端测试：`uv venv bpyenv --python 3.13 && uv pip install --python bpyenv/bin/python bpy pillow`，用 `bpyenv/bin/python 脚本.py` 跑 EEVEE 渲染（没显卡也能出图）。只在 5.3 实测过，Cycles 和 4.x 没测。
- 踩过的坑：
  - 生成的图片改色彩空间会清空像素 → 先设 Non-Color 再 `foreach_set`；打包成 PNG 会丢负数，抖动图存 0～1，用「线性光」混合。
  - 世界体积雾和物理天空一起用，EEVEE 会整屏发黑或发蓝 → 室外的雾改成包住场景的体积盒子（`XMC_雾`）。
  - 5.x 合成器在 `scene.compositing_node_group`，参数多是输入接口；4.x 是节点属性。`set_in()` 两边都试。
  - 5.x 动作是分层的，F 曲线要从 channelbag 拿（`fcurves_of()`）。
  - 物理天空 `sun_rotation` 为 0 时太阳在 +Y，90° 时在 +X。
  - 色阶要在显示亮度下压（前后各一个 Gamma），不然暗部糊成黑。
- 待办：胶片光晕和胶片曲线、像素化按画面挑调色板、黄金时刻偏平、星星偏密、Cycles/4.x 实测。
