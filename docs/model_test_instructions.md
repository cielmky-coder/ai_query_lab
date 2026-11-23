# 便宜模型手动测试说明

## 当前推荐方式

先不要配置 API。把 `model_intent_prompt.md` 的内容作为系统提示词，把 `model_test_batch.json` 的内容作为用户输入，交给你选择的便宜模型。

让模型只返回一个 JSON 数组，每个元素保留 `case_id`，并包含：

```json
{
  "case_id": "case_01",
  "metric_id": "credit_approval_rate",
  "start": "2025-01-01",
  "end": "2025-06-30",
  "as_of": "2025-07-15",
  "filters": [],
  "needs_clarification": false,
  "clarification_question": ""
}
```

## 注意

- 不要把参考答案发给模型。
- 不要让模型计算数字。
- `case_07`、`case_08`、`case_09` 重点观察模型是否主动澄清统计粒度。
- `case_10` 重点观察模型能否正确解析超出当前数据范围的时间。
- 模型返回后，不要手动修改结果，原样保存为 `model_intents.json`。

保存路径：

`C:\Users\Administrator\Desktop\BIN code space\ai_query_lab\model_intents.json`
