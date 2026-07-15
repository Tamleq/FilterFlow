# FilterFlow AI Web MVP

基于你提供的 PRD 和参考截图实现的本地全栈 Web MVP。

## 已实现

- 截图风格首页：左侧导航、顶部菜单、标题区、示例图、上传拖放区。
- 图片上传：前端读取图片，后端保存原图，不把调色结果作为下一轮输入。
- 编辑器：历史版本、图片预览、AI 对话、场景分析、候选滤镜、专业调色面板、高清导出。
- 高级调色：5 点明暗曲线，以及红、橙、黄、绿、青、蓝、紫、洋红 8 个色域各自的色相、饱和度、明度控制。
- 后端 API：项目创建、图片分析、语言调色、手动参数、撤销/重做、导出任务。
- 导出处理：使用 Pillow/NumPy 从原始图片应用完整滤镜参数并输出 JPG/PNG。
- 外部大模型接入：支持 MiniMax 或任意 OpenAI-compatible Chat Completions 服务输出结构化调色参数。

## 启动

```powershell
.\run.ps1
```

然后打开：

```text
http://127.0.0.1:8787
```

## 接入 MiniMax / 其他大模型

复制配置模板：

```powershell
Copy-Item .env.example .env
```

编辑 `.env`：

```text
FILTERFLOW_LLM_PROVIDER=minimax
FILTERFLOW_LLM_BASE_URL=https://api.minimaxi.com/v1
FILTERFLOW_LLM_MODEL=MiniMax-M2.7
FILTERFLOW_LLM_API_KEY=你的APIKey
FILTERFLOW_LLM_JSON_MODE=0
```

如果你使用的是其他 OpenAI-compatible 服务，把 `FILTERFLOW_LLM_PROVIDER` 设为 `openai_compatible`，其余三项同样填写。

后端调用 MiniMax 文本模型理解对话并输出 JSON 调色参数，默认优先修改明暗曲线和 HSL 色域；实际像素处理仍由本地非破坏式滤镜完成，它不是生成式重绘。当前协议共支持 45 个参数，其中 29 个为曲线/HSL 高级参数。返回结果会经过：

- JSON 提取；
- 参数白名单校验；
- `-1` 到 `1` 范围裁剪；
- 单次最大变化量限制；
- 失败自动回退到本地调色策略。

检查当前模型状态：

```text
http://127.0.0.1:8787/api/v1/llm/status
```

## 目录

```text
filterflow-ai/
├── apps/
│   ├── web/
│   │   ├── index.html
│   │   ├── styles.css
│   │   ├── app.js
│   │   └── assets/
│   └── api/
│       └── server.py
├── data/
│   ├── uploads/
│   └── exports/
└── run.ps1
```

## API 摘要

- `POST /api/v1/images`
- `POST /api/v1/projects`
- `POST /api/v1/projects/{project_id}/analyze`
- `POST /api/v1/projects/{project_id}/chat`
- `PATCH /api/v1/projects/{project_id}/filter`
- `POST /api/v1/projects/{project_id}/undo`
- `POST /api/v1/projects/{project_id}/redo`
- `POST /api/v1/projects/{project_id}/exports`
- `GET /api/v1/exports/{export_id}`
- `GET /api/v1/llm/status`

## 说明

当前版本为了离线可运行，前端使用原生 HTML/CSS/JS，后端使用 Python 标准库 HTTP 服务。架构边界按 PRD 保留，后续可以把 `apps/web` 替换为 Next.js，把 `apps/api` 替换为 FastAPI。
