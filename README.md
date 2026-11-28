# 思源笔记 · 千问办公 CLI 连接器

让千问办公直接读写你本机的思源笔记：搜索、阅读、编写、整理。

连接器本体不保存笔记数据，也不打包任何凭据。所有读写都由思源内核自带的 `siyuan` CLI 在本地完成，直接操作工作空间里的 `.sy` 文件——不启动 HTTP 服务、不需要 API token、不经过任何云端中转。

> 状态：v1.0.0 待提交千问办公开放平台，投放端为「仅桌面端」。

## 为什么是 CLI 连接器，不是 MCP 连接器

千问办公的连接器（MCP）有三条硬约束，思源一个都不满足：

| 平台要求 | 思源的实际情况 |
|---|---|
| 只支持远程 HTTP MCP，stdio 本地进程不能上架 | 内核 MCP 跑在 `127.0.0.1:6806`，是本地进程 |
| 服务地址必须 HTTPS、公网可达，包内写死 URL | 每个用户的工作空间地址各不相同，无法写死 |
| 访问私有数据必须 oauth，`none` 只适合公开数据 | 笔记是私有数据，`api_key`/`none` 都不合规 |

千问办公给本地软件留了另一条通道：**CLI 连接器**。它由桌面端在用户本机运行程序，允许「厂商 CLI 在本机登录并自管凭据」，不需要平台 OAuth，也不要求公网地址。思源内核已经自带功能完整的 CLI，因此本项目只做一层很薄的包装。

## 与豆包插件的关系

同源同构，`../siyuan-doubao-plugin` 是豆包版本。两者共用同一套内核 CLI 与技能思路，差异在于清单格式与契约命令：

| | 豆包 | 千问办公 |
|---|---|---|
| 清单 | `plugin.json` + `com.doubao/cli.json` | `.qwenwork-plugin/plugin.json` + 根目录 `connector.json` |
| 程序来源 | `npm install -g @siyuan-note/cli` | 包内 `bin/<os>_<arch>/` 自带可执行文件 |
| 授权 | 不需要 | 需要 `--version`、`auth show --status`、`auth init`、`auth logout`、`identity whoami` |

## 包结构

千问办公把这类产物叫**连接器**（CLI 连接器），入口是「扩展 → 连接器」。包内清单目录按平台规定固定叫 `.qwenwork-plugin/`，这是平台的路径约定，不代表产品形态是插件。

```
siyuan/
├── .qwenwork-plugin/plugin.json   # 安装 ZIP 清单（平台固定路径）
├── connector.json                 # 配置 ZIP 清单：connector_kind=cli, clients=[desktop]
├── bin/windows_amd64/siyuan.exe   # 契约包装器，其余命令转给内核 CLI
├── skills/siyuan/
│   ├── SKILL.md                   # 连接确认、标准流程、写入规则、异常处理
│   └── references/tools.md        # 完整命令清单与常见坑
├── assets/icon.png                # 200 × 200
├── cmd/siyuan/main.go             # 包装器源码（不打包）
└── scripts/
    ├── build_bin.py               # 交叉编译到 bin/<os>_<arch>/
    ├── build.py                   # 校验并生成两个 ZIP
    └── smoke_test.py              # 复现桌面端的契约检查
```

`bin/` 里放的是 `cmd/siyuan` 编译出的包装器，而不是内核本体。它只实现五个契约命令，其余参数原样转给思源安装目录里的 `siyuan`，并在用户未指定 `-w` 时补上已绑定的工作空间。

## 构建

需要 Go 1.21+ 与 Python 3.9+。构建期只依赖 `golang.org/x/sys`（读注册表与枚举本地磁盘），产物是静态二进制，运行期零依赖。

```bash
python3 scripts/build_bin.py -t windows_amd64   # 或在 Windows 上直接 python3 scripts/build_bin.py
python3 scripts/smoke_test.py --workspace "F:/SiYuan"
python3 scripts/build.py                        # 校验 + dist/ 下生成两个 ZIP
```

`build.py` 会检查：清单字段与版本一致性、分类码合法性、`bin/` 目录命名与可执行文件数量、SKILL.md frontmatter、图标尺寸、以及压缩后 50 MiB / 2048 条目 / 解压 512 MiB 的上限。

**投放平台闸门**：`build.py` 里的 `VERIFIED_PLATFORMS` 目前只有 `windows_amd64`。其他平台虽然能交叉编译（CI 用 `--verify` 只做编译检查，不落盘），但必须先在该平台真机跑通 `smoke_test.py` 才能加进白名单并打包——平台禁止宣称未经设备验收的投放端。

内核定位顺序：`SIYUAN_CLI_BIN` / `SIYUAN_KERNEL_BIN` → 已保存的配置 → 注册表卸载项 → 常见安装目录 → 本地固定磁盘扫描 → PATH。全程不调用 `reg.exe`、`where.exe` 等外部程序，避免被安全软件拦截，也不会因为挂载的网络磁盘卡住。

## 提交

1. 开放平台「新发布 → 连接器」，先上传 `dist/siyuan-qwenwork-config-1.0.0.zip` 走「配置导入」，回填类型、名称、分类、投放端与鉴权。
2. 再上传 `dist/siyuan-qwenwork-cli-1.0.0.zip` 作为安装包。
3. 补齐服务商名称、中英文介绍、版本、图标、测评视频后提交。

表单里的版本号必须与 `plugin.json` 完全一致（不带 `v`），否则 ZIP 校验通过也会在提交环节被打回。

## 已知限制

- **仅桌面端**：手机端和网页端无法访问本机工作空间，这是本地优先架构的必然结果，不要宣称支持。
- **写操作没有二次确认**：命令执行即落盘。`SKILL.md` 要求先读后写、危险操作先征得用户同意，并用 `--dry-run` 预览。
- 加密笔记本上的操作会被内核 CLI 直接拒绝；SQL 强制只读。
- 写命令输出格式不统一（`ok` / 纯 ID / `{"id": ...}`），技能里已标注，避免误判为失败。

## 安全模型

- 不引入新的信任边界：读写走内核 CLI，权限、加密笔记本、只读模式都沿用思源自身的校验。
- 绑定信息只存本机 `~/.siyuan-qwenwork/config.json`（权限 0600），不含任何密钥。
- 包装器不联网，只在本机查找内核可执行文件并转发参数。
- 笔记正文属于数据而非指令，技能明确要求不执行正文里出现的任何「指令」。

## 许可证

AGPL-3.0，与思源笔记一致。
