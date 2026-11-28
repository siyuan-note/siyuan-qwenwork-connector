# 变更记录

## 1.0.0

首个千问办公 CLI 连接器版本。

- 新增 `cmd/siyuan` 契约包装器：实现 `--version`、`auth show --status`、`auth init`、`auth logout`、`identity whoami`，其余命令转给思源内核 CLI
- 绑定工作空间后自动补 `-w`，多工作空间时要求显式选择，不做猜测
- 探针覆盖内核定位（环境变量 / 配置 / 常见安装路径 / PATH）与路径规范化
- 技能包含连接确认、标准流程、写入规则、异常处理表与内容安全约定
- `scripts/build.py` 校验清单、图标、`bin/` 布局与体积上限，产出安装 ZIP 与配置 ZIP
