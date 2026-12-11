"""从 src/site/index.src.html 生成两个版本（路径都相对于仓库，换电脑、换对话都能直接跑）：
  xm-tools/index.html     GitHub 版：下载按钮直接链接 xm-tools/ 里的 .py
  src/_artifact.html      Claude 网页版：全部插件的源码打包进页面（不进 git）

插件源码就是 xm-tools/ 里的 .py 文件，直接改它们，再跑：  python3 src/build.py
"""
import json, re, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(HERE, 'site', 'index.src.html')
GH = os.path.join(ROOT, 'xm-tools')
PLUGINS = {'__PY_JSON__': 'xm_studio.py', '__PY2_JSON__': 'xm_print.py', '__PY3_JSON__': 'xm_pixel.py',
           '__PY4_JSON__': 'xm_cinema.py'}

sys.path.insert(0, os.path.join(HERE, 'i18n'))
from dict import D
s = open(SRC, encoding='utf-8').read()
s = s.replace('__I18N_JSON__', json.dumps({k: list(v) for k, v in D.items()}, ensure_ascii=False).replace('<', '\\u003c'))

a = s
for key, name in PLUGINS.items():
    code = open(os.path.join(GH, name), encoding='utf-8').read()
    a = a.replace(key, json.dumps(code, ensure_ascii=False).replace('<', '\\u003c'))
open(os.path.join(HERE, '_artifact.html'), 'w', encoding='utf-8').write(a)

g = s
g, n = re.subn(r'<button class="btn dlb" type="button" data-file="([^"]+)" data-src="[^"]+" data-note="([^"]+)">([^<]+)</button>',
               r'<a class="btn dlb" href="\1" download="\1" data-note="\2" '
               r'style="text-decoration:none;display:inline-flex;align-items:center">\3</a>', g)
assert n == len(PLUGINS), n
g = g.replace('>下载后在 Blender 里用「从磁盘安装」选它就能装上。</p>',
              '>如果浏览器直接打开了代码而没有下载：右键按钮 › 链接另存为。</p>')
g, n = re.subn(r'<script id="src\d?" type="application/json">__PY\d?_JSON__</script>\n', '', g)
assert n == len(PLUGINS), n
a0 = g.index("/* 下载："); b0 = g.index("/* 多语言：把页面", a0)  # 只换掉下载那一段
g = g[:a0] + ("/* 下载：直接链接文件 */\n"
              "document.querySelectorAll('.dlb').forEach(b=>b.addEventListener('click',()=>{"
              "const n=document.getElementById(b.dataset.note);n.textContent='开始下载了，在 Blender 里用「从磁盘安装」选它就行。';"
              "n.className='note dlnote ok';}));\n") + g[b0:]
open(os.path.join(GH, 'index.html'), 'w', encoding='utf-8').write(g)
print('built: xm-tools/index.html + src/_artifact.html')
