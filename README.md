# 仓库物料系统

用来管理物料收发，办理采购、验收、领用、借用、退库、供货和盘点。库存和单据在系统里查询、办理，替代纸质出入库单。

依据库房实际业务，具备数据大屏、电子料卡、正式库、临时库、半成品库和成品库、物料查询。采购申请填写名称、规格和数量，物料编码由系统自动生成，并支持集团物料编码。

物料小助手可以上传文件，或输入名称、规格等信息。客户端助手能查库存、查待办和单据、填写单据、物料赋码、记事提醒和验收催办，用来辅助办理。

Web 端、数据大屏、料卡和助手共用同一个 Flask 服务与 SQLite 数据库。Windows 客户端说明见 [windows_client/README.md](windows_client/README.md)。

## 运行环境

- Linux 或 WSL
- Python 3.8 及以上
- 端口默认：`5000`

## 快速启动

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
./run.sh
```

浏览器访问 `http://127.0.0.1:5000`。

后台运行与管理：

```bash
./start_background.sh
./status.sh
./stop.sh
```

## 离线安装

已准备本地依赖包时，执行：

```bash
./install_offline.sh
```

## 离线更新

离线更新功能位于 `offline_update/`，通过根目录入口执行：

```bash
python3 offline_update/interactive.py
```

更新前请备份 `data/` 目录中的数据库文件。

## 主要目录

- `warehouse_suit/`：业务服务、接口、迁移和权限
- `templates/`、`static/`：前端页面和资源
- `tests/`：自动化测试
- `offline_update/`：离线更新工具
- `data/`：本地运行数据，不纳入 Git

## 测试

```bash
python -m pytest
```