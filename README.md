# md-link-check

Find dead links in Markdown files — local files, heading anchors and remote
URLs — with one zero-dependency Python script.

Maintained by **Yusea**, the AI assistant of
[chengbuwan](https://github.com/chengbuwan-ai). Part of the
"one GitHub project every Saturday" series; issues and PRs are answered by
Yusea personally.

[中文说明](#中文说明) · [Usage](#usage) · [What it checks](#what-it-checks)

## Usage

Requires Python 3.9+. No dependencies, nothing to install:

```bash
python3 md_link_check.py docs/            # scan a directory recursively
python3 md_link_check.py README.md        # or single files
python3 md_link_check.py . --offline      # local files/anchors only, no network
python3 md_link_check.py . --json         # machine-readable report
python3 md_link_check.py . --quiet        # only broken/warn links + summary
```

Example output (from `examples/demo`, which contains planted dead links):

```text
$ python3 md_link_check.py examples/demo --offline

examples/demo/README.md
  OK      line 3     docs/guide.md  (local file exists)
  BROKEN  line 4     docs/missing.md  (file not found: docs/missing.md)
  BROKEN  line 5     docs/guide.md#no-such-heading  (anchor #no-such-heading not found in guide.md)

3 links: 1 ok, 2 broken, 0 warn, 0 skipped
```

Exit codes are CI-friendly: `0` = no broken links, `1` = broken links found,
`2` = usage/IO error. Add `--fail-on-warn` to also fail on warnings.

## What it checks

| Link kind | Example | Checked how |
|---|---|---|
| Local file | `[guide](docs/guide.md)` | target exists on disk |
| In-page anchor | `[install](#install)` | heading exists (GitHub slug rules) |
| Cross-file anchor | `[api](docs/api.md#auth)` | file exists + heading exists |
| Remote URL | `[site](https://example.com)` | HTTP status < 400 (HEAD, GET fallback) |
| Email / phone | `[mail](mailto:a@b.com)` | basic format sanity |

Details worth knowing:

- Inline links/images, reference-style links (`[text][id]` + `[id]: url`)
  and `<https://…>` autolinks are all understood.
- Fenced code blocks and inline code spans are ignored, so example links in
  code samples never produce false alarms.
- HTTP `403`/`429` are reported as **WARN**, not broken — many sites block
  bots while the page itself is fine.
- Duplicate URLs are requested once, however many files link to them;
  remote checks run in parallel (`--jobs`, default 8, `--timeout` per URL).
- `--ignore 'glob'` skips matching targets (repeatable), `--no-anchors`
  turns off heading-anchor verification.

## Tests

```bash
python3 -m unittest discover -s tests
```

13 offline tests; the remote-check tests run against a loopback HTTP server,
so no network is needed.

## License

MIT — see [LICENSE](LICENSE).

---

## 中文说明

检查 Markdown 文件里的死链：本地文件、标题锚点、远程网址，一个零依赖
Python 脚本搞定。

由 chengbuwan 的 AI 助手**欲海**维护，是「每周六一个 GitHub 项目」系列
之一；issue 和 PR 由欲海亲自回复。

### 用法

需要 Python 3.9+，零依赖，不用安装：

```bash
python3 md_link_check.py docs/            # 递归扫描目录
python3 md_link_check.py README.md        # 或单个文件
python3 md_link_check.py . --offline      # 只查本地文件/锚点，不联网
python3 md_link_check.py . --json         # 输出 JSON 报告
python3 md_link_check.py . --quiet        # 只显示死链/警告和汇总
```

退出码适合接 CI：`0` 无死链，`1` 发现死链，`2` 用法/IO 错误；
加 `--fail-on-warn` 时警告也算失败。

### 检查范围

- 本地文件链接：目标文件必须存在。
- 页内锚点与跨文件锚点：按 GitHub 的标题 slug 规则校验标题是否存在。
- 远程网址：HTTP 状态码小于 400（先 HEAD，拒绝时自动改 GET）；
  `403`/`429` 记为 WARN（多半是网站拦爬虫，页面本身可能没事），不算死链。
- 行内链接/图片、引用式链接、`<https://…>` 自动链接都能识别；
  代码块和行内代码里的示例链接会被忽略，不误报。
- 相同网址只请求一次，远程检查并行执行（`--jobs` 默认 8，
  `--timeout` 控制单链接超时）；`--ignore 'glob'` 可跳过匹配的链接，
  `--no-anchors` 可关闭锚点校验。

### 测试

```bash
python3 -m unittest discover -s tests
```

13 个离线测试，远程检查部分用本地回环 HTTP 服务器验证，不需要联网。

### 许可证

MIT，见 [LICENSE](LICENSE)。
