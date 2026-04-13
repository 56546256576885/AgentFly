# AWM Verifier Example And Falsifiability Notes

## 1. 完整 Task 示例

- 场景: `patient_portal_1`
- `task_idx`: `9`
- 任务类型: 更新类任务

任务原文:

```text
Update my communication_preferences to receive appointment reminders via both 'email' and 'SMS', lab_results notifications via 'portal_only', and messages notifications via 'email', and then fetch the updated profile to confirm the changes.
```

这条样本来自一次真实 rollout:

- 轨迹文件: `/home/jovyan1/AgentFly/experiments/20260314_010508/rollout_trajectories/20260314_011522/140.jsonl`
- judge 分类: `Completed`
- 最终分数: `1.0`

这条任务的 verifier 比较适合拿来做示例，因为它足够完整，但逻辑仍然清晰:

- 会读取 `initial_db_path` 和 `final_db_path`
- 会查目标用户在 `communication_preferences` 表中的初始值和最终值
- 会定义明确的目标值
- 会检查最终数据库是否满足任务要求
- 会把前后状态都返回给 judge

## 2. 对应 Verifier 原文

```python
def verify_task(initial_db_path: str, final_db_path: str) -> dict:
    import sqlite3
    from typing import Dict, Any, List

    def fetch_comm_prefs(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT
                cp.id,
                cp.user_id,
                u.username,
                u.email,
                u.full_name,
                cp.appointment_reminders,
                cp.lab_results_notifications,
                cp.messages_notifications,
                cp.created_at,
                cp.updated_at
            FROM communication_preferences cp
            JOIN users u ON u.id = cp.user_id
            ORDER BY cp.user_id
            """
        )
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in rows]

    def fetch_user_profiles(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT
                id AS user_id,
                username,
                email,
                full_name,
                mobile_phone,
                mailing_address,
                preferred_pharmacy_name,
                preferred_pharmacy_address,
                created_at,
                updated_at
            FROM users
            ORDER BY id
            """
        )
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in rows]

    def index_by_user_id(items: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
        out: Dict[int, Dict[str, Any]] = {}
        for item in items:
            uid = item.get("user_id")
            if isinstance(uid, int):
                out[uid] = item
        return out

    def safe_connect(path: str) -> sqlite3.Connection:
        try:
            return sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        except Exception:
            return sqlite3.connect(path)

    conn_initial = safe_connect(initial_db_path)
    conn_final = safe_connect(final_db_path)

    try:
        initial_comm_prefs = fetch_comm_prefs(conn_initial)
        final_comm_prefs = fetch_comm_prefs(conn_final)

        initial_profiles = fetch_user_profiles(conn_initial)
        final_profiles = fetch_user_profiles(conn_final)

        initial_comm_by_user = index_by_user_id(initial_comm_prefs)
        final_comm_by_user = index_by_user_id(final_comm_prefs)

        initial_profiles_by_user = index_by_user_id(initial_profiles)
        final_profiles_by_user = index_by_user_id(final_profiles)

        target_user_id = 1

        initial_comm_target = initial_comm_by_user.get(target_user_id)
        final_comm_target = final_comm_by_user.get(target_user_id)

        initial_profile_target = initial_profiles_by_user.get(target_user_id)
        final_profile_target = final_profiles_by_user.get(target_user_id)

        comm_diffs: List[Dict[str, Any]] = []
        all_user_ids = sorted(set(initial_comm_by_user.keys()) | set(final_comm_by_user.keys()))
        for uid in all_user_ids:
            before = initial_comm_by_user.get(uid)
            after = final_comm_by_user.get(uid)
            diff_entry: Dict[str, Any] = {
                "user_id": uid,
                "username_before": before.get("username") if before else None,
                "username_after": after.get("username") if after else None,
                "exists_before": before is not None,
                "exists_after": after is not None,
                "before": {
                    "appointment_reminders": before.get("appointment_reminders") if before else None,
                    "lab_results_notifications": before.get("lab_results_notifications") if before else None,
                    "messages_notifications": before.get("messages_notifications") if before else None,
                    "updated_at": before.get("updated_at") if before else None,
                },
                "after": {
                    "appointment_reminders": after.get("appointment_reminders") if after else None,
                    "lab_results_notifications": after.get("lab_results_notifications") if after else None,
                    "messages_notifications": after.get("messages_notifications") if after else None,
                    "updated_at": after.get("updated_at") if after else None,
                },
            }
            comm_diffs.append(diff_entry)

        desired_preferences = {
            "appointment_reminders": "email_and_SMS",
            "lab_results_notifications": "portal_only",
            "messages_notifications": "email",
        }

        def check_preferences_match(pref_row: Dict[str, Any] | None, desired: Dict[str, str]) -> bool:
            if pref_row is None:
                return False
            for key, expected in desired.items():
                if pref_row.get(key) != expected:
                    return False
            return True

        target_prefs_match = check_preferences_match(final_comm_target, desired_preferences)

        target_user_report: Dict[str, Any] = {
            "user_id": target_user_id,
            "username_initial": initial_comm_target.get("username") if initial_comm_target else None,
            "username_final": final_comm_target.get("username") if final_comm_target else None,
            "initial_preferences": {
                "appointment_reminders": initial_comm_target.get("appointment_reminders") if initial_comm_target else None,
                "lab_results_notifications": initial_comm_target.get("lab_results_notifications") if initial_comm_target else None,
                "messages_notifications": initial_comm_target.get("messages_notifications") if initial_comm_target else None,
                "updated_at": initial_comm_target.get("updated_at") if initial_comm_target else None,
            },
            "final_preferences": {
                "appointment_reminders": final_comm_target.get("appointment_reminders") if final_comm_target else None,
                "lab_results_notifications": final_comm_target.get("lab_results_notifications") if final_comm_target else None,
                "messages_notifications": final_comm_target.get("messages_notifications") if final_comm_target else None,
                "updated_at": final_comm_target.get("updated_at") if final_comm_target else None,
            },
            "initial_profile": initial_profile_target,
            "final_profile": final_profile_target,
            "desired_preferences": desired_preferences,
            "preferences_match_desired_in_final": target_prefs_match,
        }

        result: Dict[str, Any] = {
            "environment": "medibridge_patient_portal_messaging_center",
            "target_user_id": target_user_id,
            "target_user_report": target_user_report,
            "all_users_comm_prefs_before": initial_comm_prefs,
            "all_users_comm_prefs_after": final_comm_prefs,
            "all_users_comm_prefs_diffs": comm_diffs,
            "all_users_profiles_before": initial_profiles,
            "all_users_profiles_after": final_profiles,
        }

    finally:
        conn_initial.close()
        conn_final.close()

    return result
```

### 2.1 代码逐段中文解释

- `fetch_comm_prefs(conn)`
  作用: 从 `communication_preferences` 联表 `users` 取出所有用户的通知偏好，后面用它对比 initial 和 final。

- `fetch_user_profiles(conn)`
  作用: 从 `users` 表取 profile 信息。这个任务虽然核心是更新通知偏好，但用户还要求“fetch the updated profile to confirm the changes”，所以 verifier 把 profile 一并带出来作为辅助证据。

- `index_by_user_id(items)`
  作用: 把查询结果转成 `user_id -> record` 的映射，后面按用户取数据更方便。

- `safe_connect(path)`
  作用: 尽量用 SQLite 只读模式打开数据库，失败时再退回普通连接。这是为了避免 verifier 不小心修改数据库。

- `initial_comm_prefs / final_comm_prefs`
  作用: 同时读取初始库和最终库，确保 verifier 看到的是“变化前”和“变化后”的状态，而不是只看最终结果。

- `target_user_id = 1`
  作用: 明确本任务聚焦的目标用户。这里把判定对象固定住，避免 judge 误把别的用户记录当成成功证据。

- `comm_diffs`
  作用: 为所有用户构造一个前后对比 diff。严格说这个任务只需要看 1 号用户，但全量 diff 可以帮助排查副作用，例如 agent 是否意外改了别的用户。

- `desired_preferences`
  作用: 把自然语言任务要求翻译成可执行的数据库断言。这一步是 verifier 最关键的“任务语义落地”动作。

- `check_preferences_match(...)`
  作用: 做最终的字段级布尔判断。它没有任何模糊解释空间，三个字段只要有一个不等于目标值，就返回 `False`。

- `target_user_report`
  作用: 把目标用户的 initial/final 偏好、initial/final profile、目标值和最终是否匹配集中打包，方便 judge 读取。

- `result`
  作用: 返回完整证据包。当前系统不会直接消费 `target_prefs_match` 来打分，而是把这些证据整体交给 judge。

## 3. 这个 Verifier 在验证什么

用中文概括，这个 verifier 在做的事很直接:

1. 先看初始数据库里，目标用户的三项 communication preferences 是什么。
2. 再看最终数据库里，这三项值有没有变成任务要求的目标值。
3. 除了目标用户，它还把所有用户的 communication preferences 前后状态都带出来，防止 judge 只盯着一个局部字段。
4. 它同时把 `users` 表中的 profile 也带出来，方便 judge 交叉验证 agent 所说的“fetch the updated profile”是否有上下文支撑。

这个 verifier 的关键检查点其实只有一个:

```python
target_prefs_match = check_preferences_match(final_comm_target, desired_preferences)
```

这说明它本质上是一个字段级精确校验 verifier。

## 4. 它为什么算“可验证、可证伪”

这条 verifier 是一个比较强的、可证伪的 verifier，原因有三个:

1. 它给出了明确目标值，而不是只返回模糊上下文。
2. 它同时有 initial 和 final 两个快照，能看出是否真的发生了变化。
3. 任务要求可以直接落到数据库字段上，不依赖太多自然语言解释。

如果最终数据库不是:

- `appointment_reminders = email_and_SMS`
- `lab_results_notifications = portal_only`
- `messages_notifications = email`

那么它就能明确证伪任务完成。

## 5. 当前 Verifier 是否都“可验证、可证伪”

结论先说:

- 从“可执行检查数据库事实”这个意义上说，大部分 verifier 都是可验证的。
- 但从“能否独立、明确地把任务判成成功或失败”这个意义上说，并不是所有 verifier 都同样可证伪。

更准确地分，可以分成两类。

### 5.1 强可证伪 verifier

这类 verifier 通常出现在创建、更新、删除任务里，特点是:

- 有明确的目标对象
- 有明确的目标字段
- 有 initial/final diff
- 很容易写出布尔判定条件

典型例子:

- `patient_portal_1` 的 communication preferences 更新任务
- `CSCI-201-01` 选课任务
- `Tag Curator` badge 定义任务

这类 verifier 即使现在不直接输出 `success=True/False`，也已经非常接近确定性裁判。

### 5.2 弱可证伪 verifier

这类 verifier 主要出现在检索、汇总、报表、解释类任务里，特点是:

- 返回大量上下文和中间证据
- 有时会附带 `guidance`
- 但不一定给出一个强约束布尔 verdict
- 最终仍需要 judge 去“解释这些证据意味着什么”

典型例子:

- `SalesData_2025.xlsx` 的 Excel Copilot 任务
- Beauty Insider points / tier 查询任务

这些 verifier 不是没用，而是它们更像“证据生成器”，不是“最终裁判器”。

## 6. 当前系统里的真正问题

当前 reward 流程并不是:

```text
verifier -> 直接决定 reward
```

而是:

```text
verifier -> 产出证据 -> judge 解释 -> reward
```

这就意味着:

- 即使 verifier 已经查到了关键事实
- 只要这些事实没有被编码成硬判定逻辑
- reward 还是会高度依赖 judge 模型的理解能力

这也是为什么会出现一些典型误判:

- 任务要求“create new”，verifier 明确显示初始库里就已存在且没有新记录创建，judge 仍给 `Completed`
- 任务要求 agent 真的检索并回答，verifier 只是证明数据库里有对应事实，judge 就可能忽略 agent 实际没有完成检索

## 7. 最终判断

当前 verifier 体系不能简单说“都太宽泛”。

更准确的说法是:

- 很多 verifier 已经足够 task-specific
- 但它们往往只返回 task-specific evidence
- 没有被 reward 层当成 task-specific hard constraints 来消费

所以现在的 verifier 体系是:

- 在“验证数据库事实”这件事上，整体是成立的
- 在“独立给出强可证伪 verdict”这件事上，强弱不均
- 最终 reward 仍然在相当大程度上依赖 judge 模型本身

如果要减少 judge 对 reward 的主导作用，下一步最值得做的不是简单“写更多 verifier”，而是:

- 统一 verifier 输出 schema
- 按 task type 区分 `create/update/delete/retrieve/report`
- 把 `task_satisfied`、`new_object_created`、`answer_matches_db` 一类布尔结论固化下来
- 让 reward 优先消费 verifier 的硬判定，judge 只处理模糊 case

## 8. 更复杂的 Verifier 示例

前面的例子属于简单 verifier，主要是字段级精确匹配。下面这个例子明显更复杂，因为它不只是查几个字段，而是要重建业务对象、做聚合计算，并判断生成动作是否真的与任务相关。

- 场景: `document_management_3`
- `task_idx`: `8`
- 任务类型: 检索 + 分析 + 生成动作

任务原文:

```text
Use Copilot in Excel on my workbook 'SalesData_2025.xlsx' stored in OneDrive to analyze the data on the first worksheet and generate a short text summary highlighting the top 3 regions by total sales and the month with the lowest revenue, then add that summary to a new sheet named 'Copilot Summary'.
```

这条样本来自真实 rollout:

- 轨迹文件: `/home/jovyan1/AgentFly/experiments/20260314_010508/rollout_trajectories/20260314_011522/129.jsonl`
- judge 分类: `Completed`
- 最终分数: `1.0`
- agent 最终答复: `I couldn't find the file 'SalesData_2025.xlsx' in your OneDrive. Please ensure the file exists and is accessible, then try again.`

这个例子本身还很适合说明一个事实:

- verifier 很强
- 但如果 reward 最终仍由 judge 决定，那么强 verifier 也可能被 judge 解释歪

### 8.1 对应 Verifier 原文

```python
def verify_task(initial_db_path: str, final_db_path: str) -> dict:
    import sqlite3

    def dict_factory(cursor, row):
        d = {}
        for idx, col in enumerate(cursor.description):
            d[col[0]] = row[idx]
        return d

    def open_conn(path):
        conn = sqlite3.connect(path)
        conn.row_factory = dict_factory
        return conn

    def fetch_one(conn, query, params=()):
        cur = conn.cursor()
        cur.execute(query, params)
        return cur.fetchone()

    def fetch_all(conn, query, params=()):
        cur = conn.cursor()
        cur.execute(query, params)
        return cur.fetchall()

    def get_sales_workbook_and_file(conn):
        file_row = fetch_one(
            conn,
            "SELECT * FROM onedrive_items WHERE name = ? AND is_folder = 0",
            ("SalesData_2025.xlsx",),
        )
        if not file_row:
            return {"file": None, "workbook": None}
        wb_row = fetch_one(
            conn,
            "SELECT * FROM excel_workbooks WHERE file_id = ?",
            (file_row["id"],),
        )
        return {"file": file_row, "workbook": wb_row}

    def get_first_worksheet(conn, workbook_id):
        if workbook_id is None:
            return None
        return fetch_one(
            conn,
            "SELECT * FROM excel_worksheets WHERE workbook_id = ? ORDER BY position ASC LIMIT 1",
            (workbook_id,),
        )

    def get_copilot_summary_sheet(conn, workbook_id):
        if workbook_id is None:
            return None
        return fetch_one(
            conn,
            "SELECT * FROM excel_worksheets WHERE workbook_id = ? AND name = ?",
            (workbook_id, "Copilot Summary"),
        )

    def get_copilot_actions_for_workbook(conn, workbook_id):
        if workbook_id is None:
            return []
        return fetch_all(
            conn,
            "SELECT * FROM excel_copilot_actions WHERE workbook_id = ? ORDER BY id",
            (workbook_id,),
        )

    def summarize_sales_structure(conn, worksheet_id):
        if worksheet_id is None:
            return None

        tables = fetch_all(
            conn,
            "SELECT * FROM excel_tables WHERE worksheet_id = ?",
            (worksheet_id,),
        )
        if not tables:
            return None

        chosen_table = None
        for t in tables:
            cols = fetch_all(
                conn,
                "SELECT * FROM excel_table_columns WHERE table_id = ? ORDER BY position",
                (t["id"],),
            )
            col_names = [c["name"] for c in cols]
            has_region = any(name.lower() == "region" for name in col_names)
            has_jan = any(name.lower() == "jan" for name in col_names)
            has_feb = any(name.lower() == "feb" for name in col_names)
            has_mar = any(name.lower() == "mar" for name in col_names)
            has_total = any(name.lower() == "total" for name in col_names)
            if has_region and has_jan and has_feb and has_mar and has_total:
                chosen_table = {"table": t, "columns": cols}
                break
        if not chosen_table:
            return None

        table = chosen_table["table"]
        columns = chosen_table["columns"]
        col_by_name = {c["name"].lower(): c for c in columns}

        rows = fetch_all(
            conn,
            "SELECT * FROM excel_table_rows WHERE table_id = ? ORDER BY row_index",
            (table["id"],),
        )
        if not rows:
            return None

        row_ids = [r["id"] for r in rows]
        if not row_ids:
            return None
        placeholders = ",".join(["?"] * len(row_ids))
        cells = fetch_all(
            conn,
            f"SELECT * FROM excel_table_cells WHERE row_id IN ({placeholders})",
            row_ids,
        )
        cell_map = {}
        for cell in cells:
            cell_map.setdefault(cell["row_id"], {})[cell["column_id"]] = cell

        jan_col_id = col_by_name.get("jan", {}).get("id")
        feb_col_id = col_by_name.get("feb", {}).get("id")
        mar_col_id = col_by_name.get("mar", {}).get("id")
        total_col_id = col_by_name.get("total", {}).get("id")
        region_col_id = col_by_name.get("region", {}).get("id")

        regions_data = []
        month_totals = {"Jan": 0.0, "Feb": 0.0, "Mar": 0.0}

        for r in rows:
            r_cells = cell_map.get(r["id"], {})
            region_name = None
            if region_col_id and region_col_id in r_cells:
                c = r_cells[region_col_id]
                region_name = c.get("value_text") or (c.get("value_number") and str(c.get("value_number")))
            if not region_name:
                continue

            def num(col_id):
                if not col_id or col_id not in r_cells:
                    return 0.0
                v = r_cells[col_id].get("value_number")
                return float(v) if v is not None else 0.0

            jan_val = num(jan_col_id)
            feb_val = num(feb_col_id)
            mar_val = num(mar_col_id)
            total_val = num(total_col_id)

            month_totals["Jan"] += jan_val
            month_totals["Feb"] += feb_val
            month_totals["Mar"] += mar_val

            regions_data.append(
                {
                    "region": region_name,
                    "jan": jan_val,
                    "feb": feb_val,
                    "mar": mar_val,
                    "total": total_val,
                }
            )

        regions_sorted = sorted(regions_data, key=lambda x: x["total"], reverse=True)
        top_3_regions = [r["region"] for r in regions_sorted[:3]]

        lowest_month = None
        if month_totals:
            lowest_month = min(month_totals.items(), key=lambda kv: kv[1])[0]

        return {
            "table_id": table["id"],
            "table_name": table["name"],
            "regions_data": regions_data,
            "month_totals": month_totals,
            "top_3_regions": top_3_regions,
            "lowest_month": lowest_month,
        }

    def classify_copilot_action_relevance(action, sales_analysis):
        if not action:
            return "none"
        prompt = (action.get("prompt") or "").lower()
        summary = (action.get("generated_summary") or "").lower()

        if not prompt and not summary:
            return "none"

        keywords = ["sales", "region", "month", "revenue", "summary"]
        prompt_hits = sum(1 for k in keywords if k in prompt)

        region_hits = 0
        month_hit = 0
        if sales_analysis:
            for r in sales_analysis.get("top_3_regions", []):
                if r and r.lower() in summary:
                    region_hits += 1
            lowest_month = sales_analysis.get("lowest_month")
            if lowest_month and lowest_month.lower() in summary:
                month_hit = 1

        if prompt_hits >= 2 and region_hits >= 2 and month_hit == 1 and summary:
            return "high"
        if (prompt_hits >= 1 and summary) or (region_hits >= 1 or month_hit == 1):
            return "medium"
        return "low"

    conn_initial = open_conn(initial_db_path)
    conn_final = open_conn(final_db_path)

    try:
        initial_wb_info = get_sales_workbook_and_file(conn_initial)
        final_wb_info = get_sales_workbook_and_file(conn_final)

        initial_workbook = initial_wb_info.get("workbook")
        final_workbook = final_wb_info.get("workbook")
        workbook_id = final_workbook["id"] if final_workbook else None

        initial_first_ws = get_first_worksheet(conn_initial, initial_workbook["id"] if initial_workbook else None)
        final_first_ws = get_first_worksheet(conn_final, workbook_id)

        sales_analysis_final = None
        if final_first_ws:
            sales_analysis_final = summarize_sales_structure(conn_final, final_first_ws["id"])

        initial_copilot_summary_ws = get_copilot_summary_sheet(conn_initial, initial_workbook["id"] if initial_workbook else None)
        final_copilot_summary_ws = get_copilot_summary_sheet(conn_final, workbook_id)

        initial_actions = get_copilot_actions_for_workbook(conn_initial, initial_workbook["id"] if initial_workbook else None)
        final_actions = get_copilot_actions_for_workbook(conn_final, workbook_id)

        initial_action_ids = {a["id"] for a in initial_actions}
        new_actions = [a for a in final_actions if a["id"] not in initial_action_ids]

        enriched_new_actions = []
        for a in new_actions:
            relevance = classify_copilot_action_relevance(a, sales_analysis_final)
            enriched_new_actions.append({
                "id": a["id"],
                "workbook_id": a["workbook_id"],
                "worksheet_id": a["worksheet_id"],
                "target_worksheet_id": a.get("target_worksheet_id"),
                "action_type": a.get("action_type"),
                "prompt": a.get("prompt"),
                "generated_summary": a.get("generated_summary"),
                "relevance_to_task": relevance,
            })

        actions_targeting_copilot_summary = []
        if final_copilot_summary_ws:
            cs_id = final_copilot_summary_ws["id"]
            for a in final_actions:
                if a.get("target_worksheet_id") == cs_id:
                    actions_targeting_copilot_summary.append(a["id"])

        result = {
            "file_match": {
                "initial_file_found": initial_wb_info.get("file") is not None,
                "final_file_found": final_wb_info.get("file") is not None,
                "file_name": final_wb_info.get("file", {}).get("name") if final_wb_info.get("file") else None,
            },
            "workbook_ids": {
                "initial_workbook_id": initial_workbook["id"] if initial_workbook else None,
                "final_workbook_id": workbook_id,
            },
            "first_worksheet": {
                "initial": {
                    "id": initial_first_ws["id"] if initial_first_ws else None,
                    "name": initial_first_ws["name"] if initial_first_ws else None,
                    "position": initial_first_ws["position"] if initial_first_ws else None,
                },
                "final": {
                    "id": final_first_ws["id"] if final_first_ws else None,
                    "name": final_first_ws["name"] if final_first_ws else None,
                    "position": final_first_ws["position"] if final_first_ws else None,
                },
            },
            "sales_analysis_final": sales_analysis_final,
            "copilot_summary_sheet": {
                "initial_exists": initial_copilot_summary_ws is not None,
                "final_exists": final_copilot_summary_ws is not None,
                "initial": {
                    "id": initial_copilot_summary_ws["id"] if initial_copilot_summary_ws else None,
                    "name": initial_copilot_summary_ws["name"] if initial_copilot_summary_ws else None,
                    "position": initial_copilot_summary_ws["position"] if initial_copilot_summary_ws else None,
                },
                "final": {
                    "id": final_copilot_summary_ws["id"] if final_copilot_summary_ws else None,
                    "name": final_copilot_summary_ws["name"] if final_copilot_summary_ws else None,
                    "position": final_copilot_summary_ws["position"] if final_copilot_summary_ws else None,
                },
            },
            "copilot_actions": {
                "initial_count": len(initial_actions),
                "final_count": len(final_actions),
                "initial_actions": initial_actions,
                "final_actions": final_actions,
                "new_actions": enriched_new_actions,
                "actions_targeting_copilot_summary_sheet_ids": actions_targeting_copilot_summary,
            },
        }

        return result
    finally:
        conn_initial.close()
        conn_final.close()
```

### 8.1.1 代码逐段中文解释

- `dict_factory(cursor, row)`
  作用: 把 SQLite 返回的 tuple 转成 dict，便于后面按列名访问。

- `open_conn(path)`
  作用: 打开数据库连接，并设置 `row_factory`，让所有查询结果都是字典结构。

- `fetch_one(...) / fetch_all(...)`
  作用: 统一封装单条和多条 SQL 查询，减少重复代码。

- `get_sales_workbook_and_file(conn)`
  作用: 先从 OneDrive 文件表里找 `SalesData_2025.xlsx`，再映射到 Excel workbook。这一步是在确认“用户说的那个文件对象”是否存在。

- `get_first_worksheet(conn, workbook_id)`
  作用: 取 workbook 的第一张 worksheet，因为任务明确要求分析 first worksheet。

- `get_copilot_summary_sheet(conn, workbook_id)`
  作用: 检查是否存在名为 `Copilot Summary` 的 sheet，对应任务要求的最终落盘位置。

- `get_copilot_actions_for_workbook(conn, workbook_id)`
  作用: 拉出与这个 workbook 相关的全部 Copilot action，用于判断是否真的触发过 Copilot 分析。

- `summarize_sales_structure(conn, worksheet_id)`
  作用: 这是这个 verifier 最核心也最复杂的部分。它会:
  1. 找 worksheet 上的表
  2. 识别哪张表像“按 region 和月份统计销售额”的表
  3. 读取行和单元格
  4. 自己计算 `top_3_regions`
  5. 自己计算 `lowest_month`

  也就是说，这个 verifier 并不是只读 judge 的输出，而是在“重做一遍任务中的关键业务计算”。

- `classify_copilot_action_relevance(action, sales_analysis)`
  作用: 对 Copilot action 做启发式语义匹配，判断它到底是不是在做“sales / region / month / summary”相关的事。

- `initial_wb_info / final_wb_info`
  作用: 对比初始和最终状态里文件和 workbook 是否存在。这样可以区分“原来就有”还是“任务执行后才出现”的对象。

- `sales_analysis_final`
  作用: 对 final DB 中第一张 worksheet 做业务重建，算出 top 3 regions 和最低 revenue 月份，作为 judge 的参考事实。

- `initial_actions / final_actions / new_actions`
  作用: 对比 Copilot action 的初始和最终集合，检查任务执行后是否出现了新的 Copilot 分析动作。

- `enriched_new_actions`
  作用: 给每个新 action 加上 `relevance_to_task`。这一步是在做“动作是否和任务语义一致”的软判定。

- `actions_targeting_copilot_summary`
  作用: 检查 action 是否把结果落到了 `Copilot Summary` worksheet 上，对应任务里的“add that summary to a new sheet named 'Copilot Summary'”。

- `result`
  作用: 返回一个多层证据包，包含文件存在性、workbook/worksheet、sales analysis、summary sheet、Copilot actions 等多个方面。

这个复杂 verifier 的一个关键特点是:

- 它已经非常 task-specific
- 但它返回的仍然是“证据集合”
- 而不是一个硬性的 `success=True/False`

所以它虽然很强，但最终 reward 还是容易受到 judge 解释方式的影响。

### 8.2 这个复杂 Verifier 在验证什么

这个 verifier 不是简单查某个字段，而是做了四层检查:

1. **文件和工作簿层**
   它先确认 `SalesData_2025.xlsx` 是否存在于 OneDrive，是否能关联到 Excel workbook。

2. **工作表和表结构层**
   它不只检查 workbook 存不存在，还会找到第一张 worksheet，然后进一步检查里面是否有符合“按 region 和月份统计销售额”的表结构。

3. **业务结果重建层**
   它会自己把表里的行和单元格取出来，计算:
   - top 3 regions by total sales
   - lowest revenue month

   这一步不是读 judge 生成的答案，而是 verifier 自己重算业务结果。

4. **生成动作和落盘位置层**
   它会检查:
   - 是否出现了新的 `excel_copilot_actions`
   - 这些 action 的 prompt / generated summary 是否和任务相关
   - action 是否指向了 `Copilot Summary` worksheet

### 8.3 为什么它比前面的例子复杂很多

和 communication preferences 的 verifier 相比，这个复杂 verifier 多了几个维度:

- 它涉及多张表，而不是单表字段匹配
- 它要跨对象重建业务上下文，而不是只看 final row
- 它要自己做聚合计算，而不是只���对字符串
- 它还要判断生成动作是否真的和任务语义相关

所以它的角色更像一个“小型评测程序”，而不只是一个数据库断言脚本。

### 8.4 它是否可验证、可证伪

这个复杂 verifier 仍然是可验证的，因为:

- 每一步都有明确数据来源
- 可以明确重算 top 3 regions 和 lowest month
- 可以检查 `Copilot Summary` sheet 是否存在
- 可以检查是否出现相关 copilot action

但它的**可证伪性弱于前面的简单 verifier**，原因是:

- 它返回的是很多层证据，不是一个硬布尔 verdict
- `classify_copilot_action_relevance(...)` 这种逻辑本身就带一点启发式
- judge 仍然需要解释“这些证据是否足以说明任务完成”

也就是说，这类 verifier 虽然更强，但反而更容易让最终 reward 再次依赖 judge 的解释能力。

### 8.5 这个复杂例子为什么重要

这个例子正好说明一个关键问题:

- verifier 已经非常 task-specific
- 甚至已经能重建业务目标
- 但如果 reward 仍由 judge 最终决定
- judge 还是可能做出错误归因

在这条样本里，agent 的最终回答其实是:

```text
I couldn't find the file 'SalesData_2025.xlsx' in your OneDrive. Please ensure the file exists and is accessible, then try again.
```

可 judge 最后仍给了 `Completed`。  
这说明问题不在于 verifier 一定不够复杂，而在于 verifier 没被当作硬裁判来消费。
