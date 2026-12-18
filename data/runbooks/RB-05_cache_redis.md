---
runbook_id: RB-05
title: 캐시(Redis) 장애·메모리 압박
category: cache
severity_default: SEV-2
owner: Platform SRE / Data Platform
services: [search-api, catalog-api, api-gateway, order-api]
last_reviewed: 2026-11-25
tags: [cache, redis, eviction, memory, hit-rate, 캐시]
---

## 1. 증상

- cache_hit_rate_pct가 70% 아래로 떨어지고 evictions_per_min이 급증한다.
- Redis memory_utilization_pct가 90% 이상이고 p99 응답시간이 상승한다.
- 캐시 미스 폭주로 DB 커넥션 풀 대기가 증가해 연쇄 장애가 발생할 수 있다.

## 2. 확인 지표

- cache_hit_rate_pct, evictions_per_min, redis_memory_utilization_pct
- TTL 없는 키 수와 hot key 분포
- DB connection pool waiting, p99 latency_ms
- 최근 캐시 키 스키마·정책 변경 또는 배포 여부

### 2.1 연쇄 장애 위험 판정

캐시 미스 급증은 DB 요청을 수배로 늘린다. db_connection_pool waiting이 함께 증가하면 RB-02를 병행 적용한다.

## 3. 표준 대응 절차

### 3.1 메모리·히트율 확인

`get_service_metrics`로 hit rate, evictions, Redis 메모리 사용률을 15m·1h 창으로 비교한다.

### 3.2 원인 확인

TTL 없는 키 대량 생성, hot key, 최근 키 정책 변경이나 배포 여부를 확인한다. 배포 직후라면 RB-03 롤백 검토 대상이다.

### 3.3 과거 이력 비교

`query_incident_history`로 캐시 메모리·히트율 장애 이력을 조회해 TTL 정책과 용량 증설 사례를 확인한다.

### 3.4 완화 조치 초안

`scale_out` 초안으로 Redis 용량·노드 증설을 제안하거나, TTL 정책 적용과 eviction 정책 조정을 승인 요청한다. 운영 Redis에 대한 flushall과 일괄 삭제는 금지한다.

### 3.5 DB 보호

캐시 미스가 지속되면 DB 커넥션 풀 대기가 5건을 넘기 전에 `enable_rate_limit` 또는 캐시 워밍을 검토해 연쇄 장애를 막는다.

## 4. 승인 필요 조치

`scale_out`(대상 `redis-cache`), `enable_rate_limit`, `escalate_oncall` 초안만 만들 수 있다. `delete`, `drop`, `restart_prod`, flushall 명령은 금지한다.

## 5. 주의사항

- 캐시를 비우는 조치는 DB 부하를 폭증시킨다. 용량·TTL 조정을 우선한다.
- 히트율 70% 이상 회복, eviction 감소, p99 회복을 확인한다.
- 메모리 사용률이 90% 이상인 상태에서 노드 재시작은 장애를 키울 수 있다.
