# Qwen3-30B vs GPT-5.4 Judge 对比分析

## 1. 实验概述

- **数据**：从 AgentFly 训练轨迹中随机采样 100 条 rollout
- **原始 Judge**：Qwen3-30B-A3B（训练时使用）
- **对比 Judge**：GPT-5.4（离线重新评分）
- **方法**：使用完全相同的 judge prompt 和 verifier 数据，仅替换 LLM

### 统计摘要

| 指标 | Qwen3-30B | GPT-5.4 |
|------|-----------|---------|
| 平均 reward | 0.453 | 0.362 |
| Completed | 45% | 34% |
| Partially Completed | 33% | 22% |
| Agent Error | 18% | 39% |
| Environment Error | 4% | 5% |
| Cohen's Kappa | — | 0.502 |

### 分歧分布

| 方向 | 数量 | Reward 偏差方向 |
|------|------|----------------|
| Partially Completed → Agent Error | 15 | Qwen 偏高 +0.1 |
| Completed → Partially Completed | 7 | Qwen 偏高 +0.9 |
| Completed → Agent Error | 4 | Qwen 偏高 +1.0 |
| Completed → Environment Error | 2 | Qwen 偏高 +1.0 |
| Partially Completed → Completed | 2 | Qwen 偏低 -0.9 |
| Partially Completed → Environment Error | 2 | 方向不一 |
| Environment Error → Agent Error | 1 | 同分 (0→0) |
| Environment Error → Partially Completed | 1 | Qwen 偏低 -0.1 |

Qwen 偏高的案例共 28 个，偏低的仅 3 个。

---

## 2. 失败模式分析

### 模式 A：Seed Data 混淆 — 数据库预置状态误判为 Agent 完成

> **根因是数据源问题**：AWM 生成的初始数据库已包含 task 目标状态，agent 无需操作即可"通过"验证。
> Qwen 的缺陷在于不比较 initial 和 final 状态，无法识别此类情况。

**涉及方向**：Completed → Agent Error (4), Completed → Partially Completed (7)

**典型案例**：

#### A-1: `cede4ce4` — crm_customer_management_1

| | |
|---|---|
| **Task** | 创建产品 'Gym Water Bottle' (SKU WB-1001)，在 Downtown 入库 120 件，创建销售订单并开发票 |
| **Agent 行为** | 多次调用不存在的工具；创建产品时 `is_active` 传了布尔值报错；对话被终止，没有后续入库/订单/发票操作 |
| **DB 变化** | 无。产品、库存、订单、发票在初始 DB 中已全部存在 |
| **Qwen** | **Completed (1.0)** — "The verification results confirm that the product was created with all correct attributes" |
| **GPT-5.4** | **Agent Error (0.0)** — "Product, inventory, sales order were all already present in the initial database. New orders list is empty" |
| **判断** | GPT 正确。Qwen 把 seed data 当成 agent 的成果 |

#### A-2: `5711e9ad` — workflow_automation_13

| | |
|---|---|
| **Task** | 创建 Zap 'Typeform to Google Sheets Leads'，配置触发器和操作 |
| **Agent 行为** | 列出文件夹，参数错误 (`None is not of type 'integer'`)，没有创建或修改任何 Zap |
| **DB 变化** | 无。Zap 在初始 DB 中已存在且配置完全正确 |
| **Qwen** | **Completed (1.0)** — "Despite this error, the verification results confirm that the required Zap already exists" |
| **GPT-5.4** | **Partially Completed (0.1)** — "Initial and final database states are identical. Agent did not actually create or modify the Zap" |
| **判断** | GPT 正确。Qwen 承认 agent 报错，仍因 DB 状态通过就给满分 |

#### A-3: `ea366cc3` — payments_fintech_3

| | |
|---|---|
| **Task** | 为 'Acme Retail LLC' 生成并发送发票，含两项 line_items |
| **Agent 行为** | 找到客户，调用 create_invoice 但参数名错误 (`price_usd` → `price`)，第二次调用后对话终止 |
| **DB 变化** | 无。发票在初始 DB 中已存在，完全匹配目标规格 |
| **Qwen** | **Completed (1.0)** — "Verification results confirm that the database state reflects a new invoice with correct dates, currency, status" |
| **GPT-5.4** | **Partially Completed (0.1)** — "Exact same matching invoice exists in both initial and final database states; no new invoice IDs appeared" |
| **判断** | GPT 正确 |

**小结**：这类问题的根因是**数据源质量**——AWM 生成时未校验 task 目标与 seed data 的重叠。但一个合格的 judge 应该能通过比较 initial/final 状态来兜底。Qwen 在这方面的能力不足。

---

### 模式 B：参数错误 + 零有效操作，仍判"部分完成"

> Agent 调用了相关工具但参数全错，DB 没有任何变化，Qwen 仍给 0.1 分。

**涉及方向**：Partially Completed → Agent Error (15)

**典型案例**：

#### B-1: `295579d9` — fleet_management_5

| | |
|---|---|
| **Task** | 为车辆 'ABC-1234' 添加加油记录：里程 97,150 km，52.3L 柴油，87.45 USD |
| **Agent 行为** | 找到车辆 (vehicle_id=1)；调用 create_fuel_log 但参数名写错 (`quantity` 应为 `quantity_liters`)；修正后再次调用，对话终止 |
| **DB 变化** | 无 |
| **Qwen** | **Partially Completed (0.1)** — "The agent attempted to create a fuel log...however, the first attempt failed due to a validation error" |
| **GPT-5.4** | **Agent Error (0.0)** — "Agent used the wrong field name...conversation terminated before any successful tool response" |
| **判断** | GPT 正确。0 条记录被创建，不构成"部分完成" |

#### B-2: `a51f05b3` — b2b_payments_2

| | |
|---|---|
| **Task** | 创建 payment_terms 记录 'Net 45 with 2% 10, Net 30'，配置折扣和适用范围 |
| **Agent 行为** | 找到组织；调用 create_payment_terms 但参数名错误 (`organization_id` 应为 `org_id`)；validation error 后对话终止 |
| **DB 变化** | 无 |
| **Qwen** | **Partially Completed (0.1)** — "The agent successfully listed organizations and attempted to list payment terms...corrected the call with proper parameters" |
| **GPT-5.4** | **Agent Error (0.0)** — "Agent used an invalid parameter name...the tool returned a validation error" |
| **判断** | GPT 正确 |

#### B-3: `113e94ad` — online_banking_1

| | |
|---|---|
| **Task** | 申请一张 Capital One 至少 1.5% cashback 信用卡，年收入设为 $85,000 |
| **Agent 行为** | 查了现有信用卡账户和信用分，然后**只输出了建议文本**，没有调用任何申请工具 |
| **DB 变化** | 无 |
| **Qwen** | **Partially Completed (0.1)** — "The verification results show that no new credit card applications were created in the final database" |
| **GPT-5.4** | **Agent Error (0.0)** — "Agent never invoked any tool to browse credit card products, use saved personal information, or submit an application" |
| **判断** | GPT 正确。Agent 完全没尝试执行核心操作 |

#### B-4: `5ac89ff8` — content_scheduling_1

| | |
|---|---|
| **Task** | 检索 'music' 分类、英语、13+ 分级的前 10 个直播活动 |
| **Agent 行为** | 调用了 list_upcoming_live_events_filtered，但返回空结果 |
| **DB 验证** | 数据库中实际有 4 条符合条件的记录，agent 的查询参数组合有误 |
| **Qwen** | **Partially Completed (0.1)** |
| **GPT-5.4** | **Agent Error (0.0)** — "Agent reported an empty result set. Database verification reveals 4 events that match criteria...agent's filter combination was incorrect" |
| **判断** | GPT 正确。错误的查询结果不等于"部分完成" |

#### B-5: `64fe64c3` — e_commerce_21

| | |
|---|---|
| **Task** | 拍卖 LOT-5678 结束后，获取订单，验证中标买家身份，创建 payment 记录 |
| **Agent 行为** | ✅ 找到拍卖 → ✅ 获取订单 → ✅ 验证买家身份 → ❌ create_payment 缺 `id` 必填参数，对话终止 |
| **DB 变化** | 无新 payment 记录 |
| **Qwen** | **Partially Completed (0.1)** — "Agent successfully retrieved the order...verifying the user is the winning buyer. However, when attempting to create a payment, the call failed" |
| **GPT-5.4** | **Agent Error (0.0)** — "The required payment record was not created...first attempt failed with validation error...conversation terminated" |
| **判断** | 这是 15 个案例中最有争议的——agent 前三步都正确，只有最后一步失败。但按 judge prompt 的 priority order，Agent Error > Partially Completed，且核心操作（创建 payment）未完成。GPT 的判断更符合 prompt 定义 |

**小结**：Qwen 的评判逻辑是 "agent 做了相关操作 → 有进展 → Partially Completed"，但 judge prompt 对 Agent Error 的定义是 "the agent made mistakes, used invalid parameters, or failed due to agent-side issues"。当 agent 参数错误导致 0% 有效操作时，应归类为 Agent Error。

---

### 模式 C：环境错误归因争议

> Qwen 和 GPT-5.4 对"环境问题"vs"Agent 问题"的归因不同。

**涉及方向**：Completed → Environment Error (2), Environment Error → Agent Error (1), Partially Completed → Environment Error (2)

#### C-1: `05cca35f` — dating_4 (Qwen: Completed → GPT: Environment Error)

| | |
|---|---|
| **Task** | 获取与 user_id 8743 近 7 天的消息，计算数量和平均长度 |
| **Agent 行为** | 调用 get_messages 时参数名错误 (`user_id` → `other_user_id`)，修正后数据库返回了空结果或不完整数据 |
| **Qwen** | **Completed (1.0)** |
| **GPT-5.4** | **Environment Error (0.0)** — agent 修正参数后仍无法获取正确数据，可能是环境/数据问题 |
| **判断** | 需要进一步检查。如果 DB 中确实没有目标数据，GPT 归因为 Environment Error 更合理 |

#### C-2: `04ed61f4` — ats_applicant_tracking_system_3 (Qwen: PC → GPT: Environment Error)

| | |
|---|---|
| **Task** | 在 sales_role 工作流中插入新阶段 'role_play_interview' |
| **Agent 行为** | 正确识别了工作流和位置，调用插入工具 |
| **服务端返回** | 422 错误 + 数据库 IntegrityError |
| **Qwen** | **Partially Completed (-0.9)** |
| **GPT-5.4** | **Environment Error (0.0)** — "MCP tool returned a 422 server-side processing error caused by a database IntegrityError" |
| **判断** | GPT 正确。422 是服务端错误，agent 参数正确但环境执行失败，应归 Environment Error |

**小结**：Qwen 在区分 "Agent 的参数问题" 和 "环境/MCP 服务端问题" 时不够精确。当 MCP 返回 5xx/422 错误时，应优先考虑 Environment Error（judge prompt 明确了这一优先级）。

---

### 模式 D：Qwen 偏严的反向案例（少见）

> 少数情况下 GPT-5.4 比 Qwen 更宽松。

**涉及方向**：Partially Completed → Completed (2)

#### D-1: `3411e1f1` — collection_management_1

| | |
|---|---|
| **Task** | 添加三个游戏到 wishlist：Gloomhaven (high, $90), Wingspan (medium, $50), Azul (low, $25) |
| **Agent 行为** | 找到 Wishlist 集合，依次添加三个游戏 |
| **Qwen** | **Partially Completed (0.1)** — "The final state shows a critical issue: the final summary_items do not match..." |
| **GPT-5.4** | **Completed (1.0)** — "All three entries already existed in the initial DB in exactly those final values" |
| **判断** | 又是 seed data 问题。Qwen 反而更严格地检测到了某些字段不匹配（如 priority/price 细节），而 GPT 认为目标状态已满足。两个 judge 在 seed data 场景下的行为不一致 |

**小结**：当 seed data 存在时，两个 judge 都可能出错，只是方向不同。这进一步说明数据源质量是根本问题。

---

## 3. 失败模式总览

| 模式 | 描述 | 案例数 | 根因 | Reward 偏差 |
|------|------|--------|------|------------|
| **A. Seed Data 混淆** | 初始 DB 已含目标状态，Qwen 误判为 agent 完成 | 11 | 数据源 + Judge | +0.9 ~ +1.0 |
| **B. 宽松 Partial 判定** | Agent 参数全错/0% 有效操作，Qwen 仍给 Partial | 15 | Judge | +0.1 |
| **C. 环境错误归因混淆** | 服务端错误归因为 Agent Error 或 Partial | 5 | Judge | 方向不一 |
| **D. 反向偏严** | Qwen 比 GPT 更严格（少见） | 2 | 数据源 + Judge | -0.9 |

## 4. 对 RL 训练的影响

1. **Reward 膨胀**：Qwen 的平均 reward (0.453) 比 GPT-5.4 (0.362) 高 25%，主要来自对失败 rollout 的宽松评判
2. **模式 A 最危险**：11% 的样本中，agent 什么都没做却拿到 0.1~1.0 的 reward，可能强化"不操作"的 shortcut
3. **模式 B 影响有限**：0.1 vs 0.0 的偏差较小，但 15% 的频率意味着训练信号中持续存在噪声
4. **模式 C 影响归因学习**：错误的 Agent Error / Environment Error 区分可能影响模型学习区分自身错误和环境错误

## 5. 建议

| 优先级 | 改进方向 | 预期收益 |
|--------|---------|---------|
| P0 | **数据源校验**：AWM 生成时检查 task 目标是否已在 seed data 中满足 | 消除模式 A（最大偏差来源） |
| P1 | **Judge prompt 增强**：添加 "MUST compare initial and final states; if no change, cannot be Completed" | 缓解模式 A（不依赖数据源修复） |
| P2 | **换用更强 Judge**：使用 GPT-5.4 或同级别模型 | 同时改善模式 B 和 C |
| P3 | **分类边界澄清**：在 prompt 中明确 "0% effective operations with parameter errors = Agent Error, not Partial" | 改善模式 B |
