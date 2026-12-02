# 借贷业务 AI 问数本地实验台

用四张模拟借贷表练习 AI 问数。模型理解问题并生成查询意图或 SQL，本地程序负责校验和执行。固定评测题集保留每轮结果，便于比较指标语义层、本体和 OBDA 各自解决了哪些问题。

## 启动实验台

安装 Python 依赖后，运行以下命令。浏览器会打开本地实验台，终端按 Ctrl+C 停止服务。

```bash
python3 -m pip install rdflib openpyxl
python3 src/app.py
```

查看资产与历史评测可以直接开始。体验模型问数时，把 `data/platform/model_provider.example.json` 复制为同目录下的 `model_provider.json`，填写 DeepSeek 的兼容接口地址与模型名。把 `.env.example` 复制为 `.env`，在其中填写 `AI_QUERY_LAB_API_KEY`。本地配置、密钥和审计记录均由 Git 忽略。

## 工作台

1. **底层资产透视**展示物理表、指标口径、本体关系与 SHACL 校验结果。
2. **插件化问数 & A/B 对比**用同一问题比较两组插件配置，查看答案、SQL、引用和路由。
3. **消融评测看板**查看历史准确率、逐题判断与实际执行层。
4. **元数据管理**查询字段、指标、维度枚举、本体、OBDA 映射、SHACL 规则及文件更新时间。
5. **大模型调用审计**按层级和状态查看模型调用、提示词、原始回复及用量。

## 目录

- `data/business/lending.db` 包含用户、授信申请、借款申请、还款计划。
- `data/platform/` 保存指标注册表、本体、OBDA 映射、SHACL 与模型配置，`knowledge/` 预留给 Phase 3。
- `eval/` 保存固定基准与历史索引，`eval/runs/` 保存原始报告及人工核验表。
- `logs/llm_calls/` 按日追加本地模型审计日志。
- `src/` 包含问数管线、插件和 Web 服务，`tools/` 包含模拟数据库生成与评测辅助脚本。

字段定义见[数据说明](docs/data_spec.md)，各轮结果见[评测总览](docs/eval_overview.md)。

## 本地验证

```bash
python3 src/validate_ontology.py
python3 src/baseline_text2sql.py --verify-ground-truth
python3 tools/update_eval_overview.py
python3 -m unittest discover -s tests -v
```
