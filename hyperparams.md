# AgentWorldModel (AWM) 训练超参记录

## 1. 训练做了什么

AgentWorldModel 的核心不是训练一个显式的“下一个状态预测器”式 world model，而是：

1. 自动生成大量可执行的工具使用环境。
2. 在这些环境中对 agent 进行多轮在线强化学习。
3. 训练目标是提升 agent 在真实风格工具调用任务中的完成能力、格式稳定性与长轨迹交互能力。

论文中将这一部分明确写为 **Agentic Reinforcement Learning**，训练算法使用 **GRPO**。

---

## 2. Base model 与训练数据范围

### Base models
论文实验使用的基础模型为：
- Qwen3-4B
- Qwen3-8B
- Qwen3-14B

### 训练环境规模
虽然 AWM 一共自动生成了约 1000 个环境，但论文中由于训练成本限制，实际用于 RL 训练的是一个子集：

- **526 个环境**
- **3315 个任务**

---

## 3. 训练框架与并行执行设置

训练建立在如下框架之上：

- **AgentFly**
- **verl**

### 并行环境执行
每个训练 step：
- 并行运行 **1024 个隔离环境实例**

每个实例：
- 是一个独立的 **MCP server**
- 对应一个独立的 **SQLite 数据库副本**

每次 rollout 结束后：
- 数据库恢复到初始状态

### 加速机制
为了减少 wall-clock time，论文中还使用：
- **pre-fetching**

即：
- 当前 batch 在做梯度更新时
- 后台线程提前准备下一批环境实例

---

## 4. Reward 设计

AWM 的 reward 由两层组成。

### 4.1 Step-level format correctness reward
每一步都检查工具调用格式是否合法。

如果出现格式错误：
- 直接提前终止该 rollout
- 当前步给予 **-1.0** 负奖励

### 4.2 Task-level outcome reward
如果 rollout 正常结束，则调用 verifier + judge 评估最终结果。

最终结果映射为：

- **Completed** = 1.0
- **Partially Completed** = 0.1
- **Agent Error / 其他失败** = 0.0

该结果会广播到轨迹中的所有 action steps。

### 4.3 Judge 机制
论文中并不是只用纯文本 judge，而是：

1. 先运行 verifier code
2. 比较初始数据库状态与最终数据库状态
3. 将结构化证据 + agent trajectory 一起输入 **GPT-5**
4. 输出四分类：
   - Completed
   - Partially Completed
   - Agent Error
   - Environment Error

作者这样做的原因是：
- 纯 code-only verifier 在合成环境里容易受到瞬时失败、幂等操作、基础设施问题等干扰
- code-augmented LLM-as-a-Judge 更稳健

---

## 5. History-aware training

论文特别强调 **history-aware training**。

### 动机
如果训练时始终输入完整历史，而推理时为了上下文长度再去截断历史，会引入 distribution shift。

### 具体做法
给定一个完整 rollout，若其中有 `T` 个 assistant turns，则将它拆成 **T 个训练样本**。

每个训练样本保留：

- system prompt
- 初始 user message
- 第一轮 assistant-tool exchange（包括 `list_tools`）
- 当前 turn 之前最近 **w = 3** 轮历史

### Loss 计算
- **只对当前 turn 的 token 计算 loss**
- 其余上下文 token 的 loss mask 置零

---

## 6. 主要训练超参数

## 6.1 GRPO / optimization 超参数

| 超参数 | 数值 |
|---|---:|
| Learning rate | **7e-7** |
| Batch size | **64** |
| Mini-batch size | **16** |
| Rollouts per task | **16** |
| Parallel instances per step | **1024** |
| Max optimization steps | **96** |
| KL coefficient | **0.001** |
| Entropy coefficient | **0.0** |
| Clip ratio (high) | **0.28** |

---

## 6.2 Rollout 超参数

| 超参数 | 数值 |
|---|---:|
| Temperature | **1.0** |
| Max response length | **2048** |
| Max model context length | **32000** |

---

## 6.3 Agent 交互超参数

| 超参数 | 数值 |
|---|---:|
| Max interaction turns | **20** |
| History window size | **3** |

---

## 7. 论文中特别说明的训练细节

### 7.1 高 clip ratio
论文说明使用：
- **KL = 0.001**
- **clip ratio = 0.28**

目的之一是：
- 提高 exploration

### 7.2 Sequence-level importance sampling
论文还提到采用：
- **sequence-level importance sampling**

目的是缓解：
- rollout engine
- training engine

之间可能存在的分布偏移问题。

### 7.3 格式错误的 early termination
只要工具调用格式不合法：
- rollout 会被立即截断
- 并给予负奖励

这个设置对 agent 学会稳定工具调用格式很关键。

---

## 8. 原文定位

以下是最值得直接看的原文位置。

### 8.1 主文
- **§4 Agentic Reinforcement Learning**
  - 讲 reward 设计
  - 讲 history-aware training

- **§5.1 Experimental Setup**
  - 讲 base model
  - 讲训练使用的环境/任务子集
  - 讲学习率、训练步数等核心设置

### 8.2 附录
- **Appendix A.4**
  - 工具调用格式约束
  - 格式校验
  - early termination 规则

- **Appendix A.5**
  - 完整训练超参数
  - 1024 并行环境
  - pre-fetching
  - reward computation
  - rollout / evaluation 细节

### 8.3 模型卡
Hugging Face 上的发布模型卡也能辅助确认：
- Arctic-AWM-4B
- Arctic-AWM-14B

这些模型卡都明确写到：
- 基于 Qwen3 base model
- 使用 AgentWorldModel-1K 的全合成环境
- 通过 agentic RL 训练得到

---

## 9. 可复现时最关键的 checklist

如果你要尽量复现实验，最关键的是先对齐这些点：

- Base model: Qwen3 thinking 系列
- RL algorithm: GRPO
- Reward:
  - format error -> -1.0 + early stop
  - completed -> 1.0
  - partially completed -> 0.1
  - failure -> 0.0
- Judge:
  - verifier code + DB state diff + GPT-5
- Parallel env instances: 1024
- Max optimization steps: 96
- Learning rate: 7e-7
- Rollouts per task: 16
- Batch size / mini-batch size: 64 / 16
- Temperature: 1.0
- Max response length: 2048
- Context length: 32000
- Max interaction turns: 20
- History window size: 3
- Sliding-window history-aware training
- Loss 仅计算当前 turn token

---

## 10. 参考原文链接

- 论文 HTML：
  `https://arxiv.org/html/2602.10090v1`

- 论文 PDF：
  `https://arxiv.org/pdf/2602.10090`

- 模型卡（示例）：
  `https://huggingface.co/Snowflake/Arctic-AWM-4B`
  `https://huggingface.co/Snowflake/Arctic-AWM-14B`

---

## 11. 一句话总结

AWM 的训练本质上是：

> 在大规模自动生成的 MCP + SQLite 工具环境中，用 GRPO 对 Qwen3 系列 agent 进行多轮在线强化学习；reward 由格式正确性和最终任务完成度共同构成，并通过 history-aware training 处理长轨迹上下文问题。