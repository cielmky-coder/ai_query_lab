# RAG 和本地向量库

## 当前实现

`build_vector_store.py` 把指标卡、指标语义层和业务本体切成知识片段，使用字符 2 到 4 元组生成可解释的 TF-IDF 向量，保存为 `data/vector_store.json`。`query_vector_store.py` 把问题转成同样的向量，按余弦相似度返回候选片段。

这一步先不接外部 embedding API，原因是要先把“知识切片—向量化—召回—拼接上下文”的工程链路跑通，同时让每个分数都能在本地检查。它是一个可运行的向量检索基线，不代表生产级语义理解效果。

## 运行方式

```text
<项目自带 Python> src\\build_vector_store.py
<项目自带 Python> src\\query_vector_store.py "户均授信额度"
```

页面里的“RAG 检索”模块会调用同一套本地向量库，展示召回的知识片段、来源文件和相似度。

## 下一步替换点

后续接入真实 embedding 模型时，只替换 `embed()` 和建库阶段的向量生成方式，指标卡、本体、召回结果结构和评测方式都可以保留。这样能单独观察 embedding 改动带来的召回变化。
