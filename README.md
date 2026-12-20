# 本地行情簿

在浏览器中查看沪深主板股票、场内 ETF 和国内期货，支持分钟图、条件筛选、自选和复盘。

## Windows 首次运行

安装 Python 3.11 后，在项目目录打开 PowerShell 并执行以下命令。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\启动行情服务.cmd
```

以后双击 `启动行情服务.cmd` 即可打开[本地行情页](http://127.0.0.1:40001/)。保持服务窗口开启，按 Ctrl+C 停止。也可以运行 `.\.venv\Scripts\python.exe server.py --port 40001` 后手动打开页面。

## 行情数据

首次启动时点击「一起更新」联网获取三个市场的行情，也可在各页单独更新。股票报价先显示，分钟图在后台同步。查看行情时请留意各市场的快照时间。

行情快照、自选和复盘记录保存在本机的 `.server/` 目录。仓库不包含行情数据。
