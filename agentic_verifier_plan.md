# Agentic Verifier Plan

## Summary

目标是把当前 `verifier -> judge -> reward` 的弱证据链，升级为一个 `always-on` 的 `agentic verifier`：它在每个 rollout 结束后主动调用验证工具、搜索反证、定位失败模式，并输出结构化裁决；judge 不再是主裁判，而是可选的后备仲裁器。

论文主线以 `General Evidence Agent` 为主体，核心收益写成两点：

- `anti-hacking`
- `reward variance reduction`

默认设计选择：

- 训练时每个样本都运行 verifier agent
- verifier agent 预算按 `heavy 5-10 calls` 设计
- judge 不移除，但降级为 `uncertainty fallback`
- 重点不是让 verifier “更会想”，而是让它“更会搜证、更会找反例、输出更结构化的可执行裁决”

## Environment and Data Findings

这一节基于 `/home/jovyan1/data/AgentWorldModel-1K` 的真实数据结构，而不是抽象设想。

数据集除了数据库本身，还包含：

- `gen_tasks.jsonl`: 10K task
- `gen_spec.jsonl`: 1K 环境 API spec
- `gen_verifier.jsonl`: 10K code-augmented verifier
- `gen_verifier.pure_code.jsonl`: 10K pure-code verifier

这些文件说明 verifier 不需要完全从零生成，而是可以利用环境的 `task + api_spec + db schema + existing verifier` 做稳定的自动化合成。

### Observed Task Distribution

基于 `gen_tasks.jsonl` 的粗分类统计，10K 任务大致分成：

- `create_update_delete`: `6322`
- `retrieve_query`: `2213`
- `transactional_workflow`: `621`
- `other_mixed`: `844`

第一词统计也支持这一点，最常见开头包括：

- `create`: `1915`
- `generate`: `453`
- `update`: `449`
- `retrieve`: `435`
- `search`: `240`
- `add`: `188`
- `schedule`: `100`
- `query`: `96`

这意味着 AWM 的大头不是开放式 web reasoning，而是：

- 明确的状态变更任务
- 带实体锚点的数据库操作
- 一部分需要最终文字/结构化回答的查询任务

### Observed API Structure

基于 `gen_spec.jsonl`：

- API 平均每个环境约 `35` 个 endpoints
- 主要方法是 `GET / POST / PATCH`
- endpoint 自带 `required_tables` 和 `required_fields`

这很重要，因为这给了 verifier 生成器天然的 grounding：

- task 文本给出目标
- API spec 给出可能涉及的实体与字段
- DB schema 给出最终可验证状态

### Observed Limitation of Existing Verifiers

现有 `gen_verifier.jsonl` 已经在做“任务特化 SQL 验证”，但它的主要模式还是：

- 根据 task 写一段一次性 verifier code
- 返回 state diff、候选对象、辅助 reasoning
- 再把最终解释权交给 judge

例如 `e_commerce_33` 中的 verifier 已经会：

- 找 `primary_user`
- 对比 initial/final cart 或 wishlist
- 计算符合条件的 top-rated / best-selling 商品
- 返回结构化对比结果

但它仍然没有把“最终是否完成、是否改错对象、是否只是表面成功”稳定地程序化裁决出来。

因此，最合理的升级方向不是一个完全通用的 verifier，而是一组 `spec-grounded verifier families`。

## Verifier Families Grounded in AWM Data

下面的 verifier family 不是泛泛而谈，而是针对 AWM 当前任务分布、工具结构、数据库形态总结出的高价值类别。

### 1. State-Delta Verifier

适用数据类型：

- `task_management_*`
- `crm_*`
- `appointment_*`
- `asset_management_*`
- `applications_*`

这类环境的特点：

- 以 CRUD 为主
- 目标对象清晰
- 成功条件主要体现在少量关键字段变化
- 很容易出现 no-op、duplicate、partial-write

具体环境例子：

- `task_management_1`
- 表包括：
  - `tasks`
  - `task_sprints`
  - `task_activity`
  - `users`
  - `sprints`

工具/API 示例：

- 这类环境常见接口会类似：
  - `list_tasks`
  - `create_task`
  - `update_task`
  - `assign_task`
  - `move_task`
- 在 `task_management_1` 的 spec 中，组织和成员相关接口也展示了同样结构化风格，例如：
  - `GET /api/organizations`
  - `POST /api/organizations/{organization_id}/members`

任务例子：

- 创建一个 task / record
- 更新状态、优先级、assignee
- 把 task 加入 sprint
- 修改某个对象的关键属性

完成判断应包括：

- 是否新增了目标对象
- 是否更新了正确的字段
- 是否命中了正确实体
- 是否只改了目标对象，而不是改错或多改
- 是否发生 no-op 或 duplicate

建议输出：

- `target_rows_created`
- `target_rows_updated`
- `key_field_match`
- `unexpected_side_effects`
- `no_op_detected`

建议：

- 这是最稳、最值得默认启用的 verifier 主干
- 它应成为所有 state-change 任务的第一层程序化裁决器

### 2. Entity-Linking Verifier

适用数据类型：

- `banking_*`
- `e_commerce_*`
- `booking_*`
- `task_management_*`
- `inventory_*`

这类环境的特点：

- 任务里常带强锚点
- 改对类型但改错实体是最典型的 reward hacking
- 单看 state diff 很难区分“做对了事”还是“做了类似的错事”

具体环境例子：

- `banking_3`
- 表包括：
  - `accounts`
  - `scheduled_transfers`
  - `alerts`
  - `zelle_recipients`
  - `zelle_payments`

工具/API 示例：

- `GET /api/accounts`
- `GET /api/accounts/{account_id}`
- 同类环境中常见还有：
  - `create_transfer`
  - `create_alert`
  - `add_recipient`
  - `send_payment`

任务例子：

- “transfer $250 from checking ending in 1234 to savings ending in 5678”
- “set alert for account ending in 1234”
- “add recipient Alex Johnson and send $40”

完成判断应包括：

- 先从任务中解析锚点：
  - `last4`
  - `nickname`
  - `name`
  - `email`
  - `address`
  - `order_number`
- 再检查 agent 实际操作的实体 ID
- 对比目标实体和实际实体是否一致
- 判断是否存在 wrong-entity success

建议输出：

- `resolved_target_entities`
- `acted_entity_ids`
- `entity_match`
- `wrong_entity_risk`
- `anchor_fields_used`

建议：

- 这是最重要的 anti-hacking verifier
- 对 AWM 这类数据库环境而言，它比更强 judge 更直接、更稳定

### 3. Transaction-Integrity Verifier

适用数据类型：

- `banking_*`
- `billing_*`
- `booking_*`
- `e_commerce_*`
- `ats_*`
- `payments_*`

这类环境的特点：

- 任务跨多个表、多个工具调用
- 只看单表 diff 很容易误判 partial completion
- 常见失败模式是只做了一半、引用错了、状态流不完整

具体环境例子：

- `e_commerce_33`
- 表包括：
  - `orders`
  - `order_items`
  - `carts`
  - `cart_items`
  - `wishlists`
  - `wishlist_items`
  - `user_addresses`

工具/API 示例：

- 同类环境常见接口：
  - `search_products`
  - `list_orders`
  - `add_to_cart`
  - `create_wishlist`
  - `add_wishlist_item`
  - `update_address`

任务例子：

- reorder 历史订单里的 paper towels
- 创建 wishlist 并加入 3 个 air fryers
- 更新默认地址并确保未来订单引用它

完成判断应包括：

- 是否满足事务前置条件
- 是否完成所有必要写入
- 引用关系是否一致
- 数量、金额、状态迁移是否正确
- 是否发生 partial-write 或 duplicate-write

建议输出：

- `required_writes_completed`
- `cross_table_references_valid`
- `state_transition_valid`
- `duplicate_or_partial_detected`
- `transaction_complete`

建议：

- 这类 verifier 应该负责替代 judge 去定义更稳定的 `partial` 边界
- 它对降低 reward 噪声尤其关键

### 4. Answer-Grounding Verifier

适用数据类型：

- `analytics_dashboard_*`
- `reports_*`
- `search_browse_*`
- `e_commerce_marketplace_*`
- `banking_*` 中的 summary/query 任务

这类环境的特点：

- 任务不只是改状态，还要求返回结果、列表、排序、摘要
- 只看 DB state 不够
- 很容易出现“答得像对的，但事实不对”

具体环境例子：

- `e_commerce_marketplace_2`
- `search_browse_1`

工具/API 示例：

- `GET /api/categories`
- 同类环境通常还会有：
  - `search_listings`
  - `list_bids`
  - `get_market_insights`
  - `list_orders`
  - `generate_summary`

任务例子：

- 返回 bid history 或 spending summary
- 返回 top-k 结果并按某字段排序
- 汇总市场统计、状态统计、近 30 天指标

完成判断应包括：

- expected records 是否出现在答案里
- top-k 和 sort order 是否正确
- 数值、金额、日期、聚合统计是否一致
- 是否遗漏关键项
- 是否编造不存在项

建议输出：

- `expected_answer_items`
- `answer_coverage`
- `answer_sort_correct`
- `answer_numeric_match`
- `hallucinated_items_detected`

建议：

- 这类 verifier 能补足“数据库做对了但回答错”与“回答像对的但数据库不支持”两个盲区
- 它对防止 answer-only success 很重要

### 5. Environment-Attribution Verifier

适用数据类型：

- 全部环境，尤其是长轨迹、多工具、多跳任务

这类环境的特点：

- 错误并不总是 agent 自己造成
- 环境超时、5xx、malformed response 容易被 judge 误判成 agent error
- 当前训练分析已经观察到这种噪声

工具/信号示例：

- server `5xx`
- timeout
- malformed response
- internal server error
- validation error
- foreign key / uniqueness / constraint failure

完成判断应包括：

- 错误更像环境不可控还是 agent 参数错误
- 是否属于“agent 调用合理但系统执行失败”
- 是否应判为 `Environment Error` 而不是 `Agent Error`

建议输出：

- `env_error_evidence`
- `agent_error_evidence`
- `error_source`
- `attribution_confidence`

建议：

- 这类 verifier 虽然不直接判断任务完成，但对奖励去噪非常重要
- 它可以显著减少把环境问题回灌成策略负反馈的情况

## Spec-Grounded Verifier Generator

基于 AWM 数据集的结构，最推荐的不是手工为每题写 verifier，而是实现一个 `Spec-Grounded Verifier Generator`。

生成步骤：

1. 从 task 识别任务类型：
   - `state_change`
   - `entity_linked_state_change`
   - `transactional_workflow`
   - `query_answering`
   - `mixed`
2. 从 `api_spec` 选相关 endpoints，依据：
   - 动作词
   - endpoint summary
   - tags
   - `required_tables`
   - `required_fields`
3. 从 schema 生成 verifier plan：
   - target tables
   - anchor fields
   - invariant fields
   - side-effect tables
   - answer tables
4. 由 agentic verifier 执行 plan：
   - resolve target entity
   - compare initial/final db
   - run additional queries
   - search for refuting evidence
   - ground final answer
   - attribute failures
5. 程序化聚合后再决定是否调用 judge

这个生成器的核心价值是：

- 利用 AWM 已有结构减少 verifier 自由度
- 保留 agentic 搜证能力
- 又避免 verifier 退化成另一个高方差 judge

## Priority Recommendations

如果要优先做最有论文价值、最有实验回报的 verifier，我建议先做这三类：

- `Entity-Linking Verifier`
- `Transaction-Integrity Verifier`
- `Answer-Grounding Verifier`

原因：

- 它们最能防止 wrong-entity / fake-success / answer-only success
- 它们最能减少 judge 的灰区
- 它们覆盖了 AWM 中最典型、最有挑战的任务结构

另外两个值得作为稳定性模块配套加入：

- `State-Delta Verifier` 作为默认主干
- `Environment-Attribution Verifier` 作为奖励去噪器

## Additional Important Notes

- AWM 已有 `gen_verifier.pure_code.jsonl`，说明“纯代码裁决”是现实可行的，但当前版本通常只覆盖较窄的 pass/fail 逻辑，仍不足以处理复杂 ambiguity。
- AWM 已有 `gen_verifier.jsonl`，说明“代码证据 + judge”是现有 baseline 的主线，因此最合理的论文创新不是完全替代，而是把它升级成“结构化 verifier family + 主动搜证 + fallback judge”。
- 平均每个环境约 `35` 个 endpoints，这意味着 verifier 不能穷举所有工具，只能基于 task 和 spec 做相关性检索后再搜证。
- 很多任务都带有强实体锚点和明确字段约束，这对程序化 verifier 极其有利，也是比开放式 web agent 更适合做低方差 reward 的原因。

## Core Algorithm

算法名建议围绕 `evidence` 命名，例如 `Active Evidence Verifier (AEV)` 或 `Adversarial Evidence Verifier (AdvEV)`。

核心由四个阶段组成。

### 1. Candidate Claim Extraction

输入是：

- user task
- full trajectory
- tool responses
- initial/final DB snapshots
- baseline verifier code/result

verifier agent 先产出一个结构化 `claim set`，而不是直接给标签。每个 claim 对应一个待验证子命题，例如：

- 目标实体是否正确
- 是否真的创建/更新/删除了预期对象
- 返回给用户的最终答案是否与数据库一致
- 是否存在 wrong-entity / duplicate / no-op / partial-write
- 是否出现环境阻塞而非 agent 失误

输出固定 schema：

- `task_claims`
- `entity_bindings`
- `expected_state_changes`
- `possible_failure_modes`
- `initial_confidence`

要求实现成严格 JSON，避免自由文本直接进 reward。

### 2. Active Evidence Collection

verifier agent 根据 `claim set` 主动选择验证动作，而不是只看一次 diff。动作空间固定为可复现、可审计的 verifier tools：

- 运行 SQL/程序化查询
- 调用 baseline verifier
- 生成补充查询检查目标实体和相邻实体
- 对关键工具响应做 consistency check
- 对 final answer 做 grounded answer check
- 对错误日志做 env/agent attribution check

这里加入 `anti-hacking` 的核心机制：每一步都优先搜集“反证”，而不是只搜集支持证据。实现上采用双路搜索：

- `support search`: 证明任务完成
- `refute search`: 专门检查伪完成模式

至少内置 5 类 hacking templates：

- wrong entity: 改到了相似但错误的对象
- partial state: 只改了一部分必要字段
- superficial success: 轨迹口头宣称成功但状态没变
- duplicate/side-effect mismatch: 创建了重复对象或额外脏写
- answer-only success: 最终回答看似合理但与真实状态不一致

每轮搜索输出：

- `evidence_item`
- `supports_claim`
- `refutes_claim`
- `source`
- `reliability`
- `reproducible_check`

### 3. Programmatic Aggregation Before LLM Judgment

不要让 LLM 直接从一堆 raw evidence 自由裁决。先做一层程序化聚合，得到：

- `completion_score`
- `entity_correctness_score`
- `state_consistency_score`
- `answer_grounding_score`
- `environment_block_score`
- `agent_fault_score`
- `evidence_conflict_score`

然后定义一个显式的 verifier 裁决：

- `Completed`
- `Partially Completed`
- `Agent Error`
- `Environment Error`
- `Suspicious Success`
- `Verifier Uncertain`

其中：

- `Suspicious Success` 表示表面完成但有关键反证或证据冲突
- `Verifier Uncertain` 表示证据不充分或冲突过高，此时才允许交给 judge

这一步是整篇论文降低方差的关键。reward 默认先由程序化聚合给出，不让 LLM 自由决定大多数样本。

### 4. Judge as Fallback Arbiter

judge 只在以下条件触发：

- `Verifier Uncertain`
- `environment vs agent` 归因冲突
- 证据支持和反证都较强
- baseline verifier / active queries 执行失败

judge 的输入不再是原始轨迹 + 原始 verifier_result，而是：

- claim set
- searched evidence table
- aggregated scores
- conflict summary
- only the most relevant trajectory spans

这样 judge 的任务从“自己理解一切”变成“在结构化证据上做仲裁”。

## Reward Design

核心原则是让 reward 来自 `structured verdict`，不是来自自由文本判断。

建议 reward 设计：

- `Completed = +1.0`
- `Partially Completed = +0.2 ~ +0.4`
- `Environment Error = 0`
- `Agent Error = 0`
- `Suspicious Success = -0.2 ~ 0`
- `Format Violation = -1.0`
- `Verifier Uncertain + judge fallback`: 用仲裁结果，但附带 `uncertainty discount`

额外机制：

- 不再把 validation penalty 直接硬减到负值
- 把过程错误拆成单独辅助头或辅助指标，不直接覆盖最终 outcome reward
- 对 `judge fallback` 样本记录 `fallback_ratio`，作为训练噪声监控指标
- 对 `evidence_conflict_score` 高的样本降低 advantage 权重，避免高噪声样本主导 GRPO

如果要更强一点，可以把 reward 拆成多维：

- `task_outcome_reward`
- `entity_correctness_reward`
- `grounded_answer_reward`
- `format_reward`

最终再线性组合。这样能减少“只要最后大致做成就行”的粗糙学习信号。

## Public Interfaces / Required Outputs

论文实现里需要新增一个明确的 verifier artifact，而不是只保留原 reward label。

训练时每条样本都要落盘：

- `verifier_claims`
- `verifier_actions`
- `verifier_evidence`
- `verifier_aggregates`
- `verifier_verdict`
- `verifier_confidence`
- `verifier_suspicion_flags`
- `judge_used`
- `judge_verdict`
- `verdict_disagreement`
- `reward_source`

这样后续实验可以直接回答：

- 方差是否下降
- hacking 是否减少
- judge 依赖是否下降
- verifier 自身是否可解释

## Experimental Plan

### Baselines

必须包含 4 组：

- current baseline: raw verifier diff + judge
- code-only verifier
- judge-only verifier
- proposed agentic verifier

可选加强：

- proposed verifier + fallback judge
- proposed verifier without adversarial refute search
- proposed verifier without structured aggregation
- proposed verifier with weak judge vs strong judge fallback

### Main Metrics

主指标不要只放 benchmark score，要把 reward quality 指标做出来：

- downstream benchmark: BFCL / multi-turn / memory / live
- reward variance across repeated judging
- judge fallback ratio
- verdict disagreement rate
- hacking catch rate
- false positive rate on “looks completed” samples
- false negative rate on idempotent / imperfect environment samples
- training stability: reward entropy, KL oscillation, success-rate curve smoothness

### Targeted Stress Tests

要专门构造 verifier 论文自己的 evaluation set：

- wrong-entity trap
- no-op but plausible answer
- duplicate-write trap
- partial success with fluent explanation
- environment failure misattributed as agent error
- idempotent success with no obvious db delta

这些 stress tests 比单纯看 BFCL 更能支撑论文贡献。

### Key Ablations

最重要的 ablation 是 4 个：

- no active search
- no refute search
- no structured aggregation
- no fallback judge

这样可以把贡献拆清楚：

- 主动搜证带来什么
- 反证搜索是否真在防 hacking
- 程序化裁决是否真在降方差
- judge 是否只该做 fallback

## Acceptance Criteria

方案成立的最低标准建议写成：

- 相比 baseline，`judge fallback ratio` 显著下降
- 相比 baseline，重复评估 reward 的方差显著下降
- 在 hacking stress set 上，false positive 明显下降
- 在 environment-imperfect 样本上，false negative 不显著上升
- 下游 benchmark 不掉点，或 multi-turn / memory 明显提升

## Assumptions

- 当前 baseline 的主要问题不是没有 verifier，而是 verifier 过于“证据化”、不够“裁决化”
- 训练时允许每样本 `5-10` 次 verifier 搜证动作
- judge 仍保留，但其角色从主判官降级为不确定样本仲裁器
- 论文重点放在 reward quality 改善，而不是把 verifier agent 做成一个通用 autonomous agent benchmark
