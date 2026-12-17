# FuturesQuant 研究台

在项目根目录运行 `.\start-web.ps1`，打开 [期货研究](http://127.0.0.1:3000/)。主页面支持行情同步、因子挖掘、诊断、合约检查、组合回测、任务记录和因子库。WorkBuddy 使用本机独立登录。

单独开发前端时进入 `frontend-v2`，运行 `npm.cmd ci` 和 `npm.cmd run dev`。本机 Vite 将 `/api` 转给 8000 端口的 FastAPI。后端可从项目根目录通过 `.\.venv\Scripts\python.exe frontend-v2/backend/app.py` 启动。`npm.cmd run build` 检查类型并生成静态文件。

「[研究时间划分](../docs/futures_execution.md#研究时间划分)」支持拖动四个日期边界或直接输入交易日，挖掘、诊断和回测均使用选择后的区间。

参见[期货工作流和归档](../docs/futures_execution.md)。
