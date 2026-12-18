---
runbook_id: RB-02
title: DB 커넥션 풀 고갈
category: database
severity_default: SEV-1
owner: Platform SRE / DBA
services: [order-api, catalog-api, auth-service]
last_reviewed: 2026-11-28
tags: [db, connection-pool, leak, slow-query, 커넥션, 풀고갈]
---

## 1. 증상

- 커넥션 풀 active/max가 100%에 도달하고 waiting이 5건을 넘으며 timeout_count가 증가한다.
- p99 응답시간이 3초를 넘고, 500·503 오류와 "connection timeout" 로그가 급증한다.
- 애플리케이션 CPU는 낮거나 보통인데 응답 대기가 길어지는 것이 전형적인 신호다.

## 2. 확인 지표

- db_connection_pool: active, max, waiting, timeout_count
- p99 latency_ms, error_rate_pct, requests_per_sec
- 최근 배포 버전과 시각, 커넥션 반환 누수 의심 코드 경로
- DB slow query, lock wait, DB max_connections와 현재 연결 수

### 2.1 커넥션 풀 상태 판정

- active=max이고 waiting 5건 이상이면 고갈 상태로 판정한다.
- active=max이고 waiting이 0인데 timeout_count가 정상이면 풀 크기가 작거나 순간 트래픽이 집중된 것이다.
- active는 낮은데 timeout_count만 증가하면 DB 측 max_connections 또는 네트워크 문제를 확인한다.

## 3. 표준 대응 절차

### 3.1 풀 메트릭 확인

`get_service_metrics`로 5m·15m 창의 active/max, waiting, timeout_count를 확인한다. 15m 창에서 waiting이 계속 증가하면 고갈로 판정한다.

### 3.2 누수·슬로우 쿼리 확인

최근 30분 이내 배포가 있으면 커넥션 반환 누수(return 누락, 트랜잭션 미종료)를 우선 확인한다. 배포가 없으면 slow query와 lock wait를 확인한다.

### 3.3 과거 장애 비교

`query_incident_history`로 같은 서비스의 커넥션 풀 장애 이력을 조회해 원인(누수·슬로우 쿼리·트래픽 집중)과 해결 방법을 비교한다.

### 3.4 단기 완화

- 누수 배포가 원인이면 RB-03에 따라 롤백 초안(`rollback_deploy`)을 만든다.
- 트래픽 집중이 원인이면 신규 요청 제한(`enable_rate_limit`) 또는 DB max_connections 한도 내에서 레플리카 증설(`scale_out`) 초안을 만든다.
- 우선순위는 유입 감소 → 누수 제거 → 증설 순이다. DB 최대 연결 수를 넘는 증설은 오히려 장애를 키운다.

### 3.5 장애 지속 시

15분이 지나도 waiting이 0으로 줄지 않으면 온콜 2차와 DBA를 호출한다(`escalate_oncall`). 재시작은 누수 증거를 없애므로 원인 확인 전에는 승인 요청하지 않는다.

## 4. 승인 필요 조치

`scale_out`, `enable_rate_limit`, `rollback_deploy`, `escalate_oncall` 초안만 만들 수 있다. 변경 명령은 승인 전까지 실행하지 않는다. `drop`, `delete`, `truncate`, `restart_prod`는 금지한다. DB 설정 변경(max_connections 등)은 DBA 승인 절차를 따른다.

## 5. 주의사항

- 커넥션 풀 크기만 늘리면 DB CPU·메모리 포화로 연쇄 장애가 생길 수 있다. DB max_connections와 현재 연결 수를 먼저 확인한다.
- 연결 대기 중인 요청이 많은 상태에서 재시작하면 대기 요청이 한꺼번에 실패한다.
- 조치 후 waiting 0 회복과 p99 800ms 이하 회복을 확인한다.
