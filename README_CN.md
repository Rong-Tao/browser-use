# browser-use —— 用命令行驱动你自己已登录的真 Chrome

<p align="center">
  <a href="README.md"><img src="https://img.shields.io/badge/lang-English-lightgrey?style=for-the-badge" alt="English"></a>
  <a href="README_CN.md"><img src="https://img.shields.io/badge/lang-简体中文-red?style=for-the-badge" alt="简体中文"></a>
</p>

一个**与具体网站无关**的小命令行工具,通过 Chrome DevTools 协议(CDP,9222 端口)
接管你**已经打开、已经登录**的 Chrome,让你(或 LLM agent)读页面、填表单、点击、
上传文件、截图——**复用你真实的浏览器 profile**,所以**每个你登录过的网站都保持登录**。
不用密码、不用重新登录、也不会像全新无头会话那样触发风控。

它同时是一个普通 CLI 和一个 [Claude Code](https://claude.com/claude-code) **skill**
(见 [`SKILL.md`](SKILL.md))——给 agent 看的操作教条都在那。

> ⚠️ `browser-use` 这个名字在 PyPI/GitHub 上已被一个热门的无关项目占用,
> 发布前请换一个独特的名字。

## 为什么这么做

大多数浏览器自动化会起一个全新的、无头的、没有 profile 的 Chrome——结果就是处处要重新
登录、和 2FA 较劲、触发风控。这个工具反过来:**接管你本来就在用的那个 Chrome**,
cookie 和会话原样保留,并像真人一样操作它。

- **复用你的真实登录**——cookie、会话、2FA 全部沿用。
- **默认拟人点击**——指针沿一条带缓动、略不规则的曲线滑向目标(先加速后减速、带抖动、
  每次都不同),让"给鼠标轨迹打分"的反爬看到的是人。
- **读优先纪律**——每个命令都从 DOM 读回状态;判断"成功了没"必须看页面,绝不看退出码。
- **也能驱动远程 Chrome**——CLI 跑在和它驱动的 Chrome **同一台机器**上(CDP 是
  `localhost:9222`),你可以通过 SSH 去操作那台机器。

## 安装(uv)

需要 [uv](https://docs.astral.sh/uv/) 和 Google Chrome。

```bash
cd scripts
uv sync                              # 建虚拟环境、装依赖
uv run playwright install chromium   # 仅首次,若 Playwright 提示缺驱动
```

## 快速开始

```bash
cd scripts
uv run python main.py open-chrome              # 带调试端口启动 Chrome
uv run python main.py open https://github.com  # 导航(默认复用当前标签)
uv run python main.py get-tab-info             # 读页面(文本)——从这开始
uv run python main.py click "登录"             # 按可见文字拟人点击
uv run python main.py screenshot               # 截图成 PNG 再看
```

## 命令一览

| 命令 | 作用 |
|---|---|
| `open-chrome [-p PROFILE]` / `chrome-status` | 启动 / 检查调试 Chrome |
| `profiles` | 列出 Chrome profile(账号) |
| `open <url> [--new-tab]` | 导航(默认复用当前标签) |
| `goto <id-or-url>` | 跳到已知标签或 URL |
| `get-tab-info [--mode text\|links\|inputs\|html\|selector] [-s SEL]` | **读**页面;`html` 会剥掉 base64 `data:` |
| `screenshot [-s SEL] [--full-page] [-o OUT]` | 截图成 PNG |
| `cookies [-d DOMAIN]` | 列 cookie(名/有效期,不含值)——确认登录是否持久化 |
| `box SELECTOR` | 元素的屏上 box(x/y/w/h + 中心) |
| `fill SELECTOR VALUE [--enter]` | 填 `<input>`(`--enter` 给 React/Ant 标签输入) |
| `type TEXT [-s SEL] [--enter]` | 往 contenteditable 富文本里敲真键盘;`\n`=回车 |
| `upload PATH [-s SEL]` | 给 file `<input>` 设文件(隐藏的也行) |
| `click TEXT… [-s SEL] [-n N] [--bias-x F] [--bias-y F]` | 按文字或选择器拟人点击;`--bias-x/-y` 指定落在 box 的某个比例处(用于一个宽 host 包了多个控件时) |
| `click-xy X Y` | 按绝对坐标拟人点击(closed shadow DOM 的最后手段) |
| `tabs [--all]` / `get-current-tab` | 列本会话标签(或所有打开的标签)/ 看当前 |
| `focus MATCH` | 按 URL/标题子串切到一个已打开的标签 |

## 设计哲学(刻意保留)

工具只放**通用原语**。具体网站的知识——某站怎么登录、怎么发帖——属于一份单独的 **SOP**,
由它去*调用*这些原语,绝不写进工具本身。

[`SKILL.md`](SKILL.md) 里有两条贯穿 agent 用法的思想:

- **explore vs re-use**。任何流程第一次走都是*探索*:严格 read→act→read、一次一个动作、
  绝不盲目连点(会误触、会触发反爬)。把走通的步骤记成 SOP;有了 SOP 就*复用*。
- **自进化**。当某个命令满足不了某步、或某个读取视图把你要的东西淹没了,就**改进工具**
  (加一个通用命令、加一个更好的读取模式),而不是临时绕过——然后更新 `SKILL.md`,
  让下次直接继承。这个仓库就是这么长出来的。

## 架构

```
scripts/
├── main.py            # Typer CLI——薄薄一层命令
└── browser/
    ├── chrome.py      # 带调试端口启动 Chrome、CDP 连接、自动探测
    ├── page.py        # 通用页面原语(读/填/点/上传/…)
    └── tabs.py        # 短 ID ↔ URL 注册表,fcntl 文件锁(多 agent 安全)
```

- CLI 永远不关你的 Chrome——它只断开 CDP 会话(`p.stop()`);`browser.close()` 会关掉你的窗口。
- 标签 ID 存在 `scripts/.current_tab.json`,每次 `open-chrome` 清空,
  这样一串命令能持续操作同一个标签。

## 许可

MIT © 2026 Rong
