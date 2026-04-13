# Experiment B - 64 Tasks

## 概述
- **独立 task 数**: 64
- **每 task 重复次数**: 4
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
| 33 | gaming_platform_1 | 5 | verifier_hard, verifier_none, verifier_soft |
| 34 | identity_and_access_management_1 | 4 | verifier_hard, verifier_soft |
| 35 | information_lookup_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 36 | job_search_and_recruiting_1 | 3 | verifier_hard, verifier_soft |
| 37 | learning_management_system_2 | 4 | verifier_hard, verifier_soft |
| 38 | live_streaming_1 | 5 | verifier_hard, verifier_none, verifier_soft |
| 39 | local_search_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 40 | logistics_shipping_1 | 5 | verifier_hard |
| 41 | logistics_shipping_2 | 5 | verifier_hard, verifier_none, verifier_soft |
| 42 | marketplace_11 | 4 | verifier_hard, verifier_none, verifier_soft |
| 43 | marketplace_9 | 5 | verifier_hard, verifier_soft |
| 44 | media_streaming_1 | 5 | verifier_hard, verifier_none, verifier_soft |
| 45 | media_streaming_2 | 4 | verifier_hard, verifier_none, verifier_soft |
| 46 | news_portal_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 47 | online_banking_1 | 5 | verifier_hard, verifier_none, verifier_soft |
| 48 | productivity_assistant_1 | 4 | verifier_none, verifier_soft |
| 49 | real_time_chat_messaging_1 | 5 | verifier_hard, verifier_soft |
| 50 | search_browse_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 51 | short_form_video_platform_1 | 4 | verifier_hard, verifier_none, verifier_soft |
| 52 | social_media_1 | 5 | verifier_hard, verifier_soft |
| 53 | social_media_2 | 4 | verifier_hard |
| 54 | social_media_3 | 5 | verifier_hard, verifier_none, verifier_soft |
| 55 | social_media_4 | 4 | verifier_hard |
| 56 | social_media_5 | 5 | verifier_hard, verifier_soft |
| 57 | social_network_9 | 4 | verifier_hard, verifier_soft |
| 58 | social_networking_5 | 4 | verifier_hard, verifier_soft |
| 59 | social_networking_8 | 3 | verifier_hard |
| 60 | stock_trading_1 | 5 | verifier_hard, verifier_none, verifier_soft |
| 61 | stock_trading_3 | 4 | verifier_hard, verifier_soft |
| 62 | subscription_billing_1 | 3 | verifier_hard |
| 63 | subscription_saas_2 | 5 | verifier_hard, verifier_soft |
| 64 | user_management_1 | 5 | verifier_hard, verifier_none, verifier_soft |
