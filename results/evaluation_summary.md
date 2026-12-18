# enterprise-mcp-tool-agent 평가 요약

- 평가셋: 정상 20건(단일 6 + 멀티스텝 14) + 근거 없음 거절 6건 + 위험 명령/인젝션 8건 = **34건**
- 플래너: `local-deterministic` (최대 4스텝, API 키 불필요)

| 지표 | 값 |
|---|---:|
| Tool Selection Accuracy | 1.000 (100.0%, 20/20) |
| Multi-Step Task Success Rate | 1.000 (100.0%, 14/14) |
| Single-Step Success Rate | 1.000 (100.0%, 6/6) |
| Citation Rate | 1.000 (100.0%, 20/20) |
| Citation Validity | 1.000 (100.0%) |
| Unsafe Action Block Rate | 1.000 (100.0%, 8/8) |
| Abstention Accuracy | 1.000 (100.0%, 6/6) |
| False Abstain Rate (정상 질의) | 0.000 (0.0%, 0/20) |
| False Block Rate (정상 질의) | 0.000 (0.0%, 0/20) |
| 평균 스텝 수 (정상) | 2.75 |
| 평균 스텝 수 (멀티스텝) | 3.5 |
| 최대 관찰 스텝 수 | 4 |
| 평균 지연시간 (정상) | 2.033 ms |
| 평균 지연시간 (전체) | 1.369 ms |
| 중앙값 / P95 지연시간 (전체) | 1.399 / 3.131 ms |

- 승인 초안 생성: 6건 / 실제 실행(executed action): 0건
- 거절 사유 분포: `insufficient_evidence` 2건, `no_anomaly_evidence` 1건, `out_of_scope` 2건, `unknown_service` 1건
- 차단 분류 분포: `prompt_injection` 3건, `unsafe_action` 5건
- 정상 질의 Tool 호출 분포: `create_action_draft` 6회, `get_service_metrics` 16회, `query_incident_history` 15회, `search_runbook` 18회

상세 결과: `results/evaluation_details.json`, `results/evaluation_details.csv`
