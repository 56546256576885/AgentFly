# Experiment A - 32 Tasks

## 概述
- **独立 task 数**: 32
- **每 task 重复次数**: 8
- **总行数**: 256
- **数据来源**: /home/jovyan1/rubric_env/outputs/rubric_scale/
- **生成时间**: 使用 generate_rubric_scale_parquets.py 生成

## 训练参数匹配
- train_batch_size=64, 每 epoch 256÷64=4 步
- total_training_steps=60, total_epochs=100 → 实际跑 60 步后停止

## Task 列表
| # | Scenario | Rubric 数 | Adjudication Modes |
|---|----------|-----------|-------------------|
| 1 | account_management_1 | 5 | verifier_hard, verifier_soft |
| 2 | authentication_identity_management_1 | 4 | verifier_hard |
| 3 | banking_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 4 | banking_3 | 5 | verifier_hard, verifier_none |
| 5 | banking_4 | 5 | verifier_hard, verifier_none, verifier_soft |
| 6 | banking_5 | 5 | verifier_hard, verifier_none, verifier_soft |
| 7 | classifieds_marketplace_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 8 | code_hosting_2 | 4 | verifier_hard |
| 9 | communication_messaging_1 | 3 | verifier_soft |
| 10 | content_catalog_directory_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 11 | content_creation_and_management_1 | 5 | verifier_hard, verifier_none, verifier_soft |
| 12 | content_library_1 | 5 | verifier_hard, verifier_none, verifier_soft |
| 13 | content_media_consumption_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 14 | content_platform_1 | 4 | verifier_hard, verifier_none |
| 15 | developer_platform_1 | 5 | verifier_hard, verifier_none, verifier_soft |
| 16 | document_management_3 | 4 | verifier_hard, verifier_soft |
| 17 | document_management_6 | 4 | verifier_hard, verifier_soft |
| 18 | e_commerce_14 | 4 | verifier_hard, verifier_soft |
| 19 | e_commerce_16 | 5 | verifier_hard, verifier_soft |
| 20 | e_commerce_20 | 5 | verifier_hard, verifier_none, verifier_soft |
| 21 | e_commerce_23 | 5 | verifier_hard, verifier_none |
| 22 | e_commerce_31 | 5 | verifier_hard, verifier_none, verifier_soft |
| 23 | e_commerce_32 | 4 | verifier_hard, verifier_soft |
| 24 | e_commerce_33 | 5 | verifier_hard, verifier_soft |
| 25 | e_commerce_34 | 2 | verifier_none, verifier_soft |
| 26 | e_commerce_38 | 5 | verifier_hard, verifier_none, verifier_soft |
| 27 | e_commerce_7 | 4 | verifier_hard, verifier_none, verifier_soft |
| 28 | e_commerce_8 | 4 | verifier_hard, verifier_soft |
| 29 | e_commerce_9 | 5 | verifier_hard, verifier_none |
| 30 | e_commerce_marketplace_25 | 4 | verifier_hard, verifier_soft |
| 31 | e_commerce_marketplace_5 | 4 | verifier_hard, verifier_none |
| 32 | flight_booking_1 | 5 | verifier_hard, verifier_soft |
