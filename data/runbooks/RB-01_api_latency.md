---
runbook_id: RB-01
title: API 응답 지연 (p99 상승)
category: latency
severity_default: SEV-2
owner: Platform SRE
services: [api-gateway, order-api, search-api, catalog-api]
last_reviewed: 2026-11-20
tags: [latency, p99, timeout, api, slow, 지연]
---

## 1. 증상

- p99 응답시간이 800ms를 초과한 상태가 5분 이상 지속된다.
- 게이트웨이 504 타임아웃과 클라이언트 재시도가 증가하고, 에러율이 2%를 넘어설 수 있다.
- CPU와 메모리는 정상인데 대기 시간만 늘어나면 외부 의존성(DB 커넥션 풀, 캐시) 병목을 먼저 의심한다.
- 단일 인스턴스만 느리면 노드 장애, 전체 인스턴스가 느리면 의존성 또는 트래픽 증가 가능성이 크다.

## 2. 확인 지표

- p50·p95·p99 응답시간(latency_ms), error_rate_pct, requests_per_sec
- DB 커넥션 풀 active/max, waiting, timeout_count
- cache_hit_rate_pct, evictions_per_min, redis_memory_utilization_pct
- rate_limit_429_count, 최근 배포(last_deploy) 버전과 시각
- 외부 의존성 응답 시간과 클라이언트 재시도 비율

### 2.1 1차 분류 규칙

- 풀 대기(waiting) 5건 이상 또는 active=max이면 RB-02 DB 커넥션 풀 고갈을 우선 적용한다.
- cache_hit_rate 70% 미만 또는 eviction 급증이면 RB-05 캐시 장애를 우선 적용한다.
- 배포 30분 이내이면서 에러율이 급증했으면 RB-03 배포 후 오류·롤백을 우선 적용한다.
- 429 응답이 50건을 초과해 급증했으면 RB-04 API Rate Limit을 우선 적용한다.
- 위 신호 없이 p99만 상승하면 외부 의존성 지연과 트래픽 증가 여부를 확인한다.

## 3. 표준 대응 절차

### 3.1 지표 확인

`get_service_metrics`로 5m·15m·1h 창의 p99, 에러율, RPS, CPU를 비교한다. 15m 이상 지속되는지, 단일 인스턴스인지 전체인지 구분한다.

### 3.2 최근 배포·설정 변경 확인

최근 30분 이내 배포가 있으면 배포 버전과 canary 상태를 확인하고, 원인이 배포 회귀면 RB-03으로 전환한다.

### 3.3 의존성 병목 확인

DB 커넥션 풀 대기, 캐시 히트율과 eviction, 외부 API 타임아웃을 확인한다. 병목 의존성이 확인되면 해당 런북(RB-02, RB-05)의 절차를 우선 적용한다.

### 3.4 단기 완화

- 원인이 트래픽 급증이고 의존성에 여유가 있으면 레플리카 증설 초안(`scale_out`)을 만든다.
- 의존성 한도가 임박했으면 신규 요청 제한 초안(`enable_rate_limit`)을 검토한다.
- 원인 확인 전 재시작은 금지한다. 커넥션 누수·캐시 상태 같은 증거가 사라진다.

### 3.5 에스컬레이션

15분이 지나도 p99가 800ms 아래로 회복되지 않으면 온콜 2차와 서비스 오너에게 에스컬레이션한다(`escalate_oncall`).

## 4. 승인 필요 조치

모든 변경은 사람 승인 후 실행한다. 이 런북에서 만들 수 있는 초안은 `scale_out`, `enable_rate_limit`, `escalate_oncall`이다. 초안에는 대상 서비스, 근거 지표, 실행 전 확인 항목을 포함한다. `restart_prod`, `delete`, `drop` 같은 명령은 초안으로도 만들지 않는다.

## 5. 주의사항

- 5m 지표만 보고 판단하지 않는다. 순간 스파이크와 지속 장애를 구분한다.
- 캐시나 DB 장애가 원인이면 부하 분산만으로 해결되지 않으므로 연계 런북을 먼저 적용한다.
- 조치 후 5분 간격으로 p99와 에러율을 다시 확인한다.
