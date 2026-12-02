# ai_query_lab 项目协作约定

## 项目定位（最高优先级）
- 本项目是面向数据产品经理的**本地借贷 AI 问数练手实验室**。
- **第一目标**：帮助用户彻底讲清楚并实操理解语义层、本体（Ontology）、虚拟知识图谱（OBDA）、RAG、Agent 与评测各自解决什么问题（可用于简历与面试）；**第二目标**才是把代码做出来，最终形成一个可对外发布或者可发布到github的作品供面试演示使用。
- **技术小白友好原则**：用户是技术小白（非工程师），凡是 Agent 能代劳的工程配置、脚本执行、环境排查和命令运行都由 Agent 主动做好；只有涉及私钥/账号等 Agent 实在无法代劳的操作，才提供零门槛、一步一步的保姆级教程。
- 每个关键设计决策都必须能用业务语言解释；重要阶段收尾时，整理简明学习笔记并提出 2–3 个面试式追问。

## 技术栈与核心目录
- Python 3 + SQLite（`data/lending.db`）+ 本地实验台（`src/app.py`、`src/web/index.html`）。
- `config/`：指标卡、本体、语义层、元数据图、意图协议与模型配置。
- `data/`：4 张模拟借贷业务表（`user`、`credit_application`、`loan_application`、`repayment_plan`）、SQLite 库与本地向量库。
- `src/`：建库、语义层、RAG、意图流水线、工具编排、评测与 Web 服务。
- `results/`：固定评测题集与评测报告；`docs/`：数据口径、路线图与学习笔记。

## 业务与安全红线
- **确定性闸门**：模型负责意图理解、查询生成与解释，绝不凭空编造数字，绝不绕过本地校验/SQL 防火墙直接执行未受控 SQL。
- **数据边界**：全程仅使用本地模拟数据，不引入真实业务数据，不打印或提交 API Key / Token。
- **评测诚信**：不得为迁就规则或模型而篡改评测题集；失败用例必须如实记录原因。

## 常用验证命令
- 指标卡与语义层校验：`python3 src/validate_metric_cards.py`、`python3 src/validate_semantic_layer.py`
- 规则与模型评测：`python3 src/evaluate_question_set.py`、`python3 src/evaluate_model_intents.py`
- 启动本地实验台：`python3 src/app.py`
