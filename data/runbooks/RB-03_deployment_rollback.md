---
runbook_id: RB-03
title: 배포 후 오류율 급증·롤백
category: deployment
severity_default: SEV-2
owner: Release Eng / Platform SRE
services: [catalog-api, order-api, search-api, api-gateway, auth-service, notification-worker]
last_reviewed: 2026-12-02
tags: [deploy, rollback, canary, release, 배포, 롤백]
---

## 1. 증상

- 배포 직후 30분 이내에 5xx와 에러율이 2%를 초과해 상승하고 특정 엔드포인트에 집중된다.
- canary 단계가 실패하거나 새 버전 인스턴스에서만 오류가 발생한다.
- p99 상승이 동반되거나 로그에 새 예외(KeyError, NullPointer 등)가 증가한다.

## 2. 확인 지표

- last_deploy: version, deployed_at, status, canary 상태
- error_rate_pct, p99 latency_ms, 요청 실패 수
- canary와 stable 인스턴스 비율, 인스턴스 health
- 배포에 포함된 DB 마이그레이션 존재 여부

### 2.1 롤백 가능성 판정

- 마이그레이션이 하위 호환(expand-only)이면 즉시 롤백할 수 있다.
- 컬럼 삭제·이름 변경 등 비가역 마이그레이션이 있으면 단순 롤백을 금지하고, forward fix 또는 DBA 협의로 전환한다.

## 3. 표준 대응 절차

### 3.1 배포 이력 확인

`get_service_metrics`로 마지막 배포 버전·시각과 배포 후 에러율 추이를 확인한다. 30분 이내 배포가 원인 후보인지 판단한다.

### 3.2 canary 중단 및 확산 차단

canary 트래픽을 중단하고 신규 버전 확산을 멈춘다(승인 후 실행). 이미 전체 배포된 경우에는 롤백을 우선 검토한다.

### 3.3 롤백 초안 생성

이전 정상 버전을 대상으로 `rollback_deploy` 초안을 만든다. 초안에는 실행 전 확인 항목(이전 버전 아티팩트 존재, DB 마이그레이션 역호환, 설정값 호환)을 포함한다.

### 3.4 과거 이력 비교

`query_incident_history`로 같은 서비스의 배포 회귀 장애를 조회해 이전 롤백 소요 시간과 주의사항을 확인한다.

### 3.5 롤백 후 검증

에러율이 5분 이내에 2% 아래로 내려오는지, p99가 800ms 아래로 회복되는지 확인한다. 회복되지 않으면 롤백 실패로 보고 온콜 2차를 호출한다.

## 4. 승인 필요 조치

`rollback_deploy`, `escalate_oncall` 초안만 만들 수 있다. 롤백은 사람 승인 후 실행되며 승인자는 서비스 오너 또는 온콜 리드다. 파괴적 DB 명령(`drop`, `delete`)과 `restart_prod`는 금지한다.

## 5. 주의사항

- 롤백 전 비가역 마이그레이션 여부를 반드시 확인한다. 되돌릴 수 없으면 롤백 대신 forward fix를 선택한다.
- 롤백 후에도 오류가 계속되면 원인이 배포가 아닐 수 있으므로 RB-01 또는 RB-02를 다시 확인한다.
- 포스트모템 없이 종료하지 않는다. 재발 방지 항목을 장애 이력에 남긴다.
