---
runbook_id: RB-06
title: 메시지 큐 적체 (Consumer Lag)
category: queue
severity_default: SEV-2
owner: Notification Platform / SRE
services: [notification-worker, order-api]
last_reviewed: 2026-11-18
tags: [queue, consumer-lag, backlog, kafka, 메시지, 적체]
---

## 1. 증상

- consumer_lag가 5,000건을 초과해 계속 증가하고 처리 지연이 10분 이상 이어진다.
- 큐 적체로 알림과 후속 처리가 지연되고 재시도·DLQ 메시지가 증가한다.
- consumer 오류율이 오르거나 consumer 인스턴스 수가 줄어든다.

## 2. 확인 지표

- consumer_lag, inflow_per_sec(유입), consume_per_sec(처리량)
- consumer 인스턴스 수와 health, 처리 실패율
- poison message(특정 메시지 반복 실패)와 DLQ 건수
- 최근 배포와 트래픽 급증 여부

### 2.1 적체 원인 분류

- consume이 정상인데 inflow가 크면 유입 증가로 보고 consumer 증설을 검토한다.
- consume이 급감하고 오류가 증가하면 consumer 장애나 poison message를 확인한다.
- lag가 있으나 감소 중이면 회복 중인 상태로 TTL과 중복 처리를 확인한다.

## 3. 표준 대응 절차

### 3.1 적체 규모 확인

`get_service_metrics`로 consumer_lag와 error_rate, RPS, 최근 배포를 확인한다. lag가 15m 창에서 계속 증가하는지 판단한다.

### 3.2 consumer 상태·poison message 확인

consumer 인스턴스 오류와 특정 메시지 반복 실패 여부를 확인한다. poison message는 DLQ로 이동한 뒤 재처리한다.

### 3.3 과거 이력 비교

`query_incident_history`로 유사한 큐 적체 장애의 원인(유입 급증·consumer 장애·poison message)과 해결 시간을 확인한다.

### 3.4 완화 조치 초안

유입 대비 처리량이 부족하면 `scale_out` 초안으로 consumer 인스턴스 증설을 제안한다. 장애가 지속되면 `escalate_oncall` 초안을 만든다.

### 3.5 복구 검증

lag 감소 추세와 처리 지연 10분 이하 회복을 확인한다. 중복 처리나 순서 보장이 깨지지 않았는지 확인한다.

## 4. 승인 필요 조치

`scale_out`(대상 `notification-worker`), `escalate_oncall` 초안만 만들 수 있다. `delete`, `drop`, `restart_prod`는 금지한다.

## 5. 주의사항

- 소비하지 못한 메시지를 삭제(purge)하면 데이터 유실로 이어진다. 금지한다.
- consumer 증설 전 파티션 수를 확인한다. 파티션보다 많은 consumer는 유휴 상태가 된다.
- lag가 해소되어도 poison message가 남아 있으면 재발한다.
