# AWM Direct Rubrics 数据清洗说明

## 背景

基于 8B 60-step 训练（`awm_rubric_direct_local_20260410_225001`）的 rollout 数据，
分析了 759 个 task 在 46080 个 rollout 样本中的完成情况，发现约 1/3 的 task 从未被完整解决。

## 问题

原始数据 `awm_direct_rubrics.parquet`（759 tasks）中存在两类问题 task：

### 1. DB Constraint 卡死（142 tasks, 19%）

任务要求"创建 X"，但环境 DB 中已有同名记录，触发 `UNIQUE constraint failed`。
高频触发工具：`create_vehicle`, `create_station`, `create_customer`, `create_client`, `create_room` 等。

对比：40 个 task 虽然也触发 constraint error，但 API 提供了 `list_*/get_*` 端点，
模型学会先查询再创建，最终 100% 解决。卡死的 task 缺少这类替代路径。

### 2. 其他原因从未解决（197 tasks, 27%）

细分：
- 63 tasks 平均 reward >= 0.5：模型能完成大部分 rubric 但总差最后 1-2 个
- 55 tasks 平均 reward 0.1-0.5：模型只能完成部分
- 15 tasks 平均 reward < 0.1：完全失败（API 设计问题、任务描述不清等）

## 对训练的影响

- reward = passed / total，线性比例，完成 1/5 rubric 就拿 0.2
- 不可解 task 占 ~33% 样本，模型靠部分 rubric 白嫖 0.2-0.4 reward
- GRPO 相对比较机制部分缓解：同组 16 个 rollout 都失败时 advantage 接近 0
- 但当同组有成功 rollout 时，部分完成的样本 advantage 为负，信号正确
- 早停率未随训练上升（6.6% → 5.2%），说明暂未形成 reward hacking

## 清洗方案

筛选标准：**在 60 步训练中至少被完整解决过 1 次**（passed == total）。

| 数据集 | Tasks | Rubrics | 说明 |
|--------|-------|---------|------|
| `awm_direct_rubrics.parquet` | 759 | 2843 | 原始数据 |
| `awm_direct_rubrics_clean.parquet` | 507 | 1882 | 清洗后 |

移除了 252 个从未被完整解决的 task（含 29 个样本不足无法判断的，保留在 clean 中）。

清洗后数据特征：
- 507 tasks，1882 条 rubric
- 平均 3.7 rubrics/task
- adjudication 分布：verifier_hard 1229 (65%), verifier_soft 464 (25%), verifier_none 189 (10%)
- 覆盖 240 个 scenario family

## 文件

- 原始：`awm_direct_rubrics.parquet`（759 tasks）
- 清洗后：`awm_direct_rubrics_clean.parquet`（507 tasks）
- 清洗日期：2026-04-12
- 清洗依据：8B 60-step 训练 rollout 数据
