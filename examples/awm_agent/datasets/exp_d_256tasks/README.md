# Experiment D - 256 Tasks

## 概述
- **独立 task 数**: 256
- **每 task 重复次数**: 1
- **总行数**: 256
- **数据来源**: /home/jovyan1/rubric_env/outputs/rubric_scale/
- **构造方式**: 基于现有 A/B 扩展，保持嵌套关系

## 嵌套关系
- D = current C (128 tasks) + 128 new tasks
- 本次新增 task 数: 128
- 当前可用但未纳入本实验的剩余 task 数: 2

## 训练参数匹配
- train_batch_size=64, 每 epoch 256÷64=4 步
- total_training_steps=60, total_epochs=100 → 实际跑 60 步后停止

## Task 列表
| # | Scenario | Task Index | Rubric 数 | Adjudication Modes |
|---|----------|------------|-----------|-------------------|
| 1 | account_management_1 | 0 | 5 | verifier_hard, verifier_soft |
| 2 | authentication_identity_management_1 | 0 | 4 | verifier_hard |
| 3 | banking_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 4 | banking_3 | 0 | 5 | verifier_hard, verifier_none |
| 5 | banking_4 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 6 | banking_5 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 7 | classifieds_marketplace_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 8 | code_hosting_2 | 0 | 4 | verifier_hard |
| 9 | communication_messaging_1 | 0 | 3 | verifier_soft |
| 10 | content_catalog_directory_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 11 | content_creation_and_management_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 12 | content_library_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 13 | content_media_consumption_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 14 | content_platform_1 | 0 | 4 | verifier_hard, verifier_none |
| 15 | developer_platform_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 16 | document_management_3 | 0 | 4 | verifier_hard, verifier_soft |
| 17 | document_management_6 | 0 | 4 | verifier_hard, verifier_soft |
| 18 | e_commerce_14 | 0 | 4 | verifier_hard, verifier_soft |
| 19 | e_commerce_16 | 0 | 5 | verifier_hard, verifier_soft |
| 20 | e_commerce_20 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 21 | e_commerce_23 | 0 | 5 | verifier_hard, verifier_none |
| 22 | e_commerce_31 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 23 | e_commerce_32 | 0 | 4 | verifier_hard, verifier_soft |
| 24 | e_commerce_33 | 0 | 5 | verifier_hard, verifier_soft |
| 25 | e_commerce_34 | 0 | 2 | verifier_none, verifier_soft |
| 26 | e_commerce_38 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 27 | e_commerce_7 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 28 | e_commerce_8 | 0 | 4 | verifier_hard, verifier_soft |
| 29 | e_commerce_9 | 0 | 5 | verifier_hard, verifier_none |
| 30 | e_commerce_marketplace_25 | 0 | 4 | verifier_hard, verifier_soft |
| 31 | e_commerce_marketplace_5 | 0 | 4 | verifier_hard, verifier_none |
| 32 | flight_booking_1 | 0 | 5 | verifier_hard, verifier_soft |
| 33 | gaming_platform_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 34 | identity_and_access_management_1 | 0 | 4 | verifier_hard, verifier_soft |
| 35 | information_lookup_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 36 | job_search_and_recruiting_1 | 0 | 3 | verifier_hard, verifier_soft |
| 37 | learning_management_system_2 | 0 | 4 | verifier_hard, verifier_soft |
| 38 | live_streaming_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 39 | local_search_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 40 | logistics_shipping_1 | 0 | 5 | verifier_hard |
| 41 | logistics_shipping_2 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 42 | marketplace_11 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 43 | marketplace_9 | 0 | 5 | verifier_hard, verifier_soft |
| 44 | media_streaming_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 45 | media_streaming_2 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 46 | news_portal_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 47 | online_banking_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 48 | productivity_assistant_1 | 0 | 4 | verifier_none, verifier_soft |
| 49 | real_time_chat_messaging_1 | 0 | 5 | verifier_hard, verifier_soft |
| 50 | search_browse_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 51 | short_form_video_platform_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 52 | social_media_1 | 0 | 5 | verifier_hard, verifier_soft |
| 53 | social_media_2 | 0 | 4 | verifier_hard |
| 54 | social_media_3 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 55 | social_media_4 | 0 | 4 | verifier_hard |
| 56 | social_media_5 | 0 | 5 | verifier_hard, verifier_soft |
| 57 | social_network_9 | 0 | 4 | verifier_hard, verifier_soft |
| 58 | social_networking_5 | 0 | 4 | verifier_hard, verifier_soft |
| 59 | social_networking_8 | 0 | 3 | verifier_hard |
| 60 | stock_trading_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 61 | stock_trading_3 | 0 | 4 | verifier_hard, verifier_soft |
| 62 | subscription_billing_1 | 0 | 3 | verifier_hard |
| 63 | subscription_saas_2 | 0 | 5 | verifier_hard, verifier_soft |
| 64 | user_management_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 65 | accounting_2 | 0 | 5 | verifier_hard, verifier_soft |
| 66 | accounting_finance_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 67 | accounting_finance_2 | 0 | 4 | verifier_hard, verifier_soft |
| 68 | application_management_1 | 0 | 3 | verifier_hard, verifier_soft |
| 69 | application_management_3 | 0 | 4 | verifier_hard, verifier_soft |
| 70 | applications_and_registrations_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 71 | appointment_booking_3 | 0 | 5 | verifier_hard, verifier_soft |
| 72 | appointment_scheduling_1 | 0 | 5 | verifier_hard, verifier_soft |
| 73 | asset_management_2 | 0 | 4 | verifier_hard, verifier_soft |
| 74 | asset_management_5 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 75 | asset_management_6 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 76 | asset_management_7 | 0 | 4 | verifier_none, verifier_soft |
| 77 | ats_applicant_tracking_system_2 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 78 | ats_applicant_tracking_system_4 | 0 | 5 | verifier_hard |
| 79 | authentication_and_identity_management_1 | 0 | 4 | verifier_hard, verifier_soft |
| 80 | b2b_1 | 0 | 3 | verifier_hard |
| 81 | b2b_2 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 82 | b2b_commerce_2 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 83 | b2b_ecommerce_1 | 0 | 4 | verifier_hard, verifier_soft |
| 84 | b2b_ecommerce_marketplace_1 | 0 | 4 | verifier_hard |
| 85 | b2b_marketplace_1 | 0 | 4 | verifier_hard, verifier_soft |
| 86 | b2b_marketplace_4 | 0 | 4 | verifier_hard |
| 87 | b2b_payments_3 | 0 | 3 | verifier_hard |
| 88 | b2b_saas_5 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 89 | b2b_saas_7 | 0 | 3 | verifier_hard, verifier_soft |
| 90 | b2b_workflow_management_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 91 | banking_2 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 92 | banking_finance_3 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 93 | banking_fintech_1 | 0 | 5 | verifier_hard, verifier_soft |
| 94 | banking_fintech_3 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 95 | billing_invoicing_1 | 0 | 4 | verifier_hard, verifier_none |
| 96 | billing_payments_4 | 0 | 4 | verifier_hard, verifier_soft |
| 97 | booking_1 | 0 | 5 | verifier_hard, verifier_soft |
| 98 | booking_2 | 0 | 4 | verifier_hard, verifier_soft |
| 99 | booking_3 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 100 | booking_4 | 0 | 3 | verifier_hard, verifier_none, verifier_soft |
| 101 | booking_and_appointments_1 | 0 | 4 | verifier_hard, verifier_soft |
| 102 | booking_and_appointments_2 | 0 | 3 | verifier_hard, verifier_soft |
| 103 | booking_and_reservations_11 | 0 | 4 | verifier_hard, verifier_soft |
| 104 | booking_and_reservations_12 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 105 | booking_and_reservations_6 | 0 | 3 | verifier_hard, verifier_soft |
| 106 | booking_and_scheduling_1 | 0 | 5 | verifier_hard, verifier_none |
| 107 | booking_and_scheduling_10 | 0 | 4 | verifier_hard, verifier_soft |
| 108 | booking_and_scheduling_13 | 0 | 4 | verifier_hard, verifier_soft |
| 109 | booking_and_scheduling_16 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 110 | booking_and_scheduling_5 | 0 | 4 | verifier_hard, verifier_soft |
| 111 | booking_and_scheduling_6 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 112 | booking_and_scheduling_7 | 0 | 3 | verifier_hard, verifier_soft |
| 113 | booking_and_scheduling_8 | 0 | 5 | verifier_soft |
| 114 | booking_and_scheduling_9 | 0 | 4 | verifier_hard, verifier_soft |
| 115 | booking_appointments_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 116 | booking_appointments_2 | 0 | 4 | verifier_hard, verifier_none |
| 117 | booking_appointments_4 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 118 | booking_management_1 | 0 | 4 | verifier_hard, verifier_soft |
| 119 | booking_management_2 | 0 | 4 | verifier_hard, verifier_soft |
| 120 | booking_marketplace_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 121 | booking_marketplace_2 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 122 | booking_marketplace_3 | 0 | 4 | verifier_hard, verifier_soft |
| 123 | booking_marketplace_4 | 0 | 4 | verifier_hard, verifier_soft |
| 124 | booking_platform_2 | 0 | 4 | verifier_hard, verifier_soft |
| 125 | booking_platform_3 | 0 | 4 | verifier_hard |
| 126 | booking_reservation_marketplace_1 | 0 | 5 | verifier_hard, verifier_soft |
| 127 | booking_reservations_17 | 0 | 5 | verifier_hard, verifier_soft |
| 128 | booking_reservations_18 | 0 | 4 | verifier_hard, verifier_soft |
| 129 | booking_reservations_24 | 0 | 4 | verifier_hard, verifier_soft |
| 130 | booking_reservations_3 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 131 | booking_reservations_31 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 132 | booking_reservations_6 | 0 | 4 | verifier_hard, verifier_none |
| 133 | booking_reservations_9 | 0 | 4 | verifier_none, verifier_soft |
| 134 | bookmarking_1 | 0 | 4 | verifier_hard |
| 135 | calendar_scheduling_3 | 0 | 5 | verifier_hard |
| 136 | code_hosting_1 | 0 | 2 | verifier_soft |
| 137 | communication_messaging_2 | 0 | 4 | verifier_hard, verifier_soft |
| 138 | communications_messaging_platform_1 | 0 | 5 | verifier_hard, verifier_soft |
| 139 | community_forum_3 | 0 | 3 | verifier_hard, verifier_soft |
| 140 | crm_10 | 0 | 4 | verifier_hard, verifier_none |
| 141 | crm_14 | 0 | 5 | verifier_hard |
| 142 | crm_7 | 0 | 4 | verifier_hard, verifier_soft |
| 143 | crm_8 | 0 | 4 | verifier_hard, verifier_soft |
| 144 | crm_9 | 0 | 5 | verifier_hard, verifier_soft |
| 145 | crm_customer_management_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 146 | crm_customer_success_1 | 0 | 3 | verifier_hard, verifier_soft |
| 147 | crm_record_management_1 | 0 | 4 | verifier_hard, verifier_soft |
| 148 | crowdfunding_platform_1 | 0 | 2 | verifier_none, verifier_soft |
| 149 | crowdfunding_platform_2 | 0 | 4 | verifier_hard, verifier_soft |
| 150 | customer_support_3 | 0 | 5 | verifier_hard, verifier_none |
| 151 | customer_support_6 | 0 | 5 | verifier_hard, verifier_soft |
| 152 | customer_support_helpdesk_1 | 0 | 3 | verifier_hard, verifier_soft |
| 153 | dating_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 154 | dating_matchmaking_2 | 0 | 4 | verifier_hard, verifier_soft |
| 155 | digital_content_store_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 156 | document_management_2 | 0 | 5 | verifier_hard, verifier_soft |
| 157 | document_management_5 | 0 | 5 | verifier_hard, verifier_none |
| 158 | donation_fundraising_management_2 | 0 | 4 | verifier_hard, verifier_soft |
| 159 | donation_fundraising_platform_1 | 0 | 4 | verifier_hard, verifier_none |
| 160 | donation_management_5 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 161 | donation_payments_platform_1 | 0 | 5 | verifier_hard, verifier_none |
| 162 | e_commerce_1 | 0 | 5 | verifier_hard, verifier_soft |
| 163 | e_commerce_11 | 0 | 4 | verifier_hard, verifier_soft |
| 164 | e_commerce_13 | 0 | 3 | verifier_hard, verifier_none, verifier_soft |
| 165 | e_commerce_22 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 166 | e_commerce_29 | 0 | 5 | verifier_hard, verifier_soft |
| 167 | e_commerce_36 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 168 | e_commerce_5 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 169 | e_commerce_backend_1 | 0 | 4 | verifier_hard, verifier_soft |
| 170 | e_commerce_marketplace_12 | 0 | 4 | verifier_hard, verifier_soft |
| 171 | e_commerce_marketplace_20 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 172 | e_commerce_marketplace_7 | 0 | 5 | verifier_hard, verifier_soft |
| 173 | e_commerce_marketplace_8 | 0 | 4 | verifier_hard, verifier_soft |
| 174 | e_commerce_operations_1 | 0 | 4 | verifier_hard, verifier_soft |
| 175 | e_commerce_order_management_1 | 0 | 4 | verifier_hard, verifier_soft |
| 176 | e_commerce_ordering_2 | 0 | 3 | verifier_hard, verifier_none |
| 177 | e_commerce_ordering_3 | 0 | 5 | verifier_hard, verifier_soft |
| 178 | e_commerce_payments_1 | 0 | 4 | verifier_hard, verifier_soft |
| 179 | ecommerce_operations_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 180 | education_2 | 0 | 4 | verifier_hard, verifier_soft |
| 181 | education_classroom_management_1 | 0 | 4 | verifier_hard, verifier_soft |
| 182 | enterprise_software_1 | 0 | 5 | verifier_hard, verifier_soft |
| 183 | event_management_4 | 0 | 5 | verifier_hard, verifier_soft |
| 184 | event_scheduling_1 | 0 | 5 | verifier_hard, verifier_soft |
| 185 | field_service_management_1 | 0 | 5 | verifier_hard, verifier_none |
| 186 | finance_accounting_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 187 | fitness_tracking_1 | 0 | 4 | verifier_hard, verifier_soft |
| 188 | fitness_tracking_4 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 189 | fleet_management_5 | 0 | 4 | verifier_hard, verifier_soft |
| 190 | fleet_management_9 | 0 | 4 | verifier_hard, verifier_soft |
| 191 | form_builder_4 | 0 | 4 | verifier_hard, verifier_soft |
| 192 | form_builder_8 | 0 | 4 | verifier_hard, verifier_soft |
| 193 | forms_and_surveys_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 194 | forum_1 | 0 | 4 | verifier_hard, verifier_soft |
| 195 | fundraising_donations_3 | 0 | 5 | verifier_hard, verifier_soft |
| 196 | fundraising_donations_4 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 197 | government_services_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 198 | grants_management_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 199 | health_fitness_tracking_1 | 0 | 5 | verifier_hard, verifier_soft |
| 200 | health_fitness_tracking_3 | 0 | 4 | verifier_hard, verifier_soft |
| 201 | healthcare_1 | 0 | 5 | verifier_hard, verifier_soft |
| 202 | healthcare_2 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 203 | healthcare_ehr_1 | 0 | 4 | verifier_hard, verifier_soft |
| 204 | healthcare_emr_2 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 205 | healthcare_patient_portal_1 | 0 | 3 | verifier_hard |
| 206 | healthcare_patient_portal_3 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 207 | healthcare_patient_portal_4 | 0 | 4 | verifier_hard, verifier_soft |
| 208 | healthcare_patient_portal_6 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 209 | healthcare_telehealth_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 210 | hr_applicant_tracking_1 | 0 | 4 | verifier_hard |
| 211 | hr_employee_engagement_1 | 0 | 3 | verifier_hard, verifier_soft |
| 212 | hr_employee_management_1 | 0 | 5 | verifier_hard, verifier_soft |
| 213 | hr_management_1 | 0 | 5 | verifier_hard, verifier_none |
| 214 | hr_payroll_management_4 | 0 | 3 | verifier_soft |
| 215 | hris_human_resources_information_system_2 | 0 | 4 | verifier_hard, verifier_soft |
| 216 | inventory_management_2 | 0 | 5 | verifier_none, verifier_soft |
| 217 | inventory_management_3 | 0 | 4 | verifier_hard |
| 218 | inventory_management_5 | 0 | 5 | verifier_hard, verifier_soft |
| 219 | iot_smart_home_2 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 220 | iot_smart_home_3 | 0 | 4 | verifier_hard, verifier_soft |
| 221 | iot_smart_home_control_4 | 0 | 4 | verifier_hard, verifier_soft |
| 222 | iot_smart_home_control_5 | 0 | 5 | verifier_hard, verifier_soft |
| 223 | iot_smart_home_device_management_2 | 0 | 4 | verifier_hard, verifier_soft |
| 224 | iot_smart_home_industrial_1 | 0 | 4 | verifier_hard, verifier_soft |
| 225 | it_service_management_2 | 0 | 4 | verifier_hard, verifier_soft |
| 226 | job_board_10 | 0 | 4 | verifier_hard, verifier_soft |
| 227 | job_board_and_recruiting_1 | 0 | 3 | verifier_none, verifier_soft |
| 228 | learning_management_system_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 229 | learning_management_system_lms_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 230 | logistics_and_delivery_management_3 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 231 | logistics_and_shipment_tracking_2 | 0 | 5 | verifier_hard, verifier_soft |
| 232 | logistics_delivery_management_1 | 0 | 5 | verifier_hard, verifier_soft |
| 233 | logistics_management_3 | 0 | 5 | verifier_hard, verifier_none |
| 234 | logistics_management_7 | 0 | 5 | verifier_hard, verifier_none |
| 235 | logistics_management_8 | 0 | 5 | verifier_hard, verifier_soft |
| 236 | marketplace_1 | 0 | 4 | verifier_hard, verifier_soft |
| 237 | marketplace_22 | 0 | 4 | verifier_hard, verifier_soft |
| 238 | marketplace_5 | 0 | 4 | verifier_hard, verifier_soft |
| 239 | marketplace_7 | 0 | 4 | verifier_hard |
| 240 | medical_healthcare_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 241 | news_and_media_1 | 0 | 2 | verifier_soft |
| 242 | notes_knowledge_management_1 | 0 | 5 | verifier_hard, verifier_soft |
| 243 | operations_management_11 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 244 | payments_1 | 0 | 5 | verifier_hard, verifier_soft |
| 245 | payments_2 | 0 | 4 | verifier_hard, verifier_soft |
| 246 | payments_billing_1 | 0 | 5 | verifier_hard, verifier_none, verifier_soft |
| 247 | payments_donations_1 | 0 | 4 | verifier_hard, verifier_none, verifier_soft |
| 248 | payments_fintech_1 | 0 | 4 | verifier_hard, verifier_soft |
| 249 | personal_finance_management_1 | 0 | 3 | verifier_hard, verifier_soft |
| 250 | personal_information_management_1 | 0 | 2 | verifier_hard |
| 251 | personal_productivity_1 | 0 | 5 | verifier_hard, verifier_soft |
| 252 | point_of_sale_1 | 0 | 4 | verifier_hard |
| 253 | point_of_sale_3 | 0 | 4 | verifier_hard, verifier_soft |
| 254 | practice_management_1 | 0 | 4 | verifier_soft |
| 255 | practice_management_2 | 0 | 4 | verifier_hard, verifier_soft |
| 256 | project_management_10 | 0 | 5 | verifier_hard, verifier_soft |
