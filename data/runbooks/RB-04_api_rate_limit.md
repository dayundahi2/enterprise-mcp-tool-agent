---
runbook_id: RB-04
title: API Rate Limit(429) 폭주
category: traffic
severity_default: SEV-2
owner: Platform SRE / API Gateway team
services: [api-gateway, search-api, order-api, catalog-api]
last_reviewed: 2026-11-30
tags: [rate-limit, 429, traffic, quota, gateway, 레이트리밋]
---

## 1. 증상

- 429 Too Many Requests 응답이 급증한다(15분 창 기준 50건 초과).
- 특정 client_id·API 키·IP에 집중되거나 전체 요청량이 평시의 2배 이상으로 늘어난다.
- 정상 사용자 요청까지 429를 받고 클라이언트 재시도 폭주가 발생한다.

## 2. 확인 지표

- rate_limit_429_count, requests_per_sec
- 429 분포(client_id, route, API 키)
- 게이트웨이 rate limit 정책(분당 quota, burst)
- upstream p99 latency_ms와 error_rate_pct

### 2.1 원인 분류

- 단일 클라이언트에 집중되면 루프·스크래핑·오용 가능성이 크므로 해당 키를 제한한다.
- 전체 트래픽이 증가했고 upstream에 여유가 있으면 정상 정책 조정을 검토한다.
- upstream 지연·장애로 재시도가 급증하면 클라이언트 재시도 폭주로 보고 백오프를 안내한다.

## 3. 표준 대응 절차

### 3.1 429 분포 확인

`get_service_metrics`로 429 건수와 RPS, p99를 확인하고 최근 15분 사이의 급증 여부를 본다.

### 3.2 클라이언트·트래픽 구분

특정 client_id에 집중되는지, 전체 RPS가 평시의 2배 이상인지 확인한다. 집중이면 해당 클라이언트 제한, 전체면 정책 조정 또는 upstream 보호를 검토한다.

### 3.3 과거 이력 비교

`query_incident_history`로 같은 서비스의 429·트래픽 급증 장애를 조회해 오용 클라이언트 차단과 정책 조정 사례를 확인한다.

### 3.4 완화 조치 초안

`enable_rate_limit` 초안으로 분당 한도·버스트·차단 대상(키/라우트) 정책을 제안한다. upstream 보호가 시급하면 온콜 에스컬레이션(`escalate_oncall`) 초안을 함께 검토한다.

### 3.5 클라이언트 조치

429 응답에 `Retry-After` 헤더와 백오프 안내를 제공하고, 재시도 폭주가 확인되면 지수 백오프 적용을 클라이언트 담당자에게 전달한다.

## 4. 승인 필요 조치

`enable_rate_limit`, `escalate_oncall` 초안만 만들 수 있다. 무작정 한도 상향은 DB·캐시 보호를 무력화하므로 승인 전에 확인한다. `delete`, `drop`, `restart_prod`는 금지한다.

## 5. 주의사항

- 정상 사용자까지 차단하지 않도록 한도 조정은 라우트·키 단위의 최소 범위에서 한다.
- 429 급증이 upstream 장애의 2차 증상일 수 있으므로 p99와 에러율을 함께 본다.
- 조치 후 429 비율이 1% 아래로 내려가고 정상 요청 성공률이 회복됐는지 확인한다.
