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
