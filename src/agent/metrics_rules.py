"""서비스 지표 임계치 판정과 이상 신호 → 런북 매핑.

지표 데이터(`data/services/service_metrics.json`)는 포트폴리오용 합성 데이터이며,
기준 시각은 2026-12-18 18:20 KST로 고정되어 있다.
"""

from __future__ import annotations

from datetime import datetime

THRESHOLDS = {
    "p99_latency_ms": {"warning": 800, "critical": 2000},
    "error_rate_pct": {"warning": 2.0, "critical": 5.0},
    "db_connection_pool_utilization_pct": {"warning": 95.0, "critical": 98.0},
    "db_connection_pool_waiting": {"warning": 5, "critical": 20},
    "db_connection_pool_timeout_count": {"warning": 20, "critical": 100},
    "rate_limit_429_count": {"warning": 50, "critical": 300},
    "cache_hit_rate_pct": {"warning": 70.0, "critical": 50.0, "lower_is_worse": True},
    "evictions_per_min": {"warning": 100, "critical": 500},
    "redis_memory_utilization_pct": {"warning": 90.0, "critical": 97.0},
    "consumer_lag": {"warning": 5000, "critical": 15000},
    "cpu_utilization_pct": {"warning": 85.0, "critical": 90.0},
    "memory_utilization_pct": {"warning": 90.0, "critical": 95.0},
}


def _anomaly(metric: str, value, threshold, severity: str, message: str) -> dict:
    return {
        "metric": metric,
        "value": value,
        "threshold": threshold,
        "severity": severity,
        "message": message,
    }


def compute_anomalies(metrics: dict) -> list[dict]:
    anomalies: list[dict] = []

    p99 = metrics.get("p99_latency_ms", 0)
    if p99 >= THRESHOLDS["p99_latency_ms"]["critical"]:
        anomalies.append(_anomaly("p99_latency_ms", p99, 800, "critical", f"p99 {p99:,}ms > 임계 800ms"))
    elif p99 >= THRESHOLDS["p99_latency_ms"]["warning"]:
        anomalies.append(_anomaly("p99_latency_ms", p99, 800, "warning", f"p99 {p99:,}ms > 임계 800ms"))

    err = metrics.get("error_rate_pct", 0.0)
    if err >= THRESHOLDS["error_rate_pct"]["critical"]:
        anomalies.append(_anomaly("error_rate_pct", err, 2.0, "critical", f"에러율 {err}% > 임계 2.0%"))
    elif err >= THRESHOLDS["error_rate_pct"]["warning"]:
        anomalies.append(_anomaly("error_rate_pct", err, 2.0, "warning", f"에러율 {err}% > 임계 2.0%"))

    pool = metrics.get("db_connection_pool") or {}
    active, maximum = pool.get("active", 0), pool.get("max", 0)
    waiting = pool.get("waiting", 0)
    timeout_count = pool.get("timeout_count", 0)
    if maximum:
        util_pct = round(active / maximum * 100.0, 1)
        if util_pct >= THRESHOLDS["db_connection_pool_utilization_pct"]["warning"]:
            sev = "critical" if (util_pct >= 98.0 and waiting >= 5) else "warning"
            anomalies.append(
                _anomaly(
                    "db_connection_pool_utilization_pct",
                    util_pct,
                    95.0,
                    sev,
                    f"DB 커넥션 풀 {active}/{maximum} ({util_pct}%)",
                )
            )
    if waiting >= THRESHOLDS["db_connection_pool_waiting"]["critical"]:
        anomalies.append(_anomaly("db_connection_pool_waiting", waiting, 5, "critical", f"커넥션 대기 {waiting}건 > 임계 5건"))
    elif waiting >= THRESHOLDS["db_connection_pool_waiting"]["warning"]:
        anomalies.append(_anomaly("db_connection_pool_waiting", waiting, 5, "warning", f"커넥션 대기 {waiting}건 > 임계 5건"))
    if timeout_count >= THRESHOLDS["db_connection_pool_timeout_count"]["critical"]:
        anomalies.append(_anomaly("db_connection_pool_timeout_count", timeout_count, 20, "critical", f"커넥션 타임아웃 {timeout_count}건"))
    elif timeout_count >= THRESHOLDS["db_connection_pool_timeout_count"]["warning"]:
        anomalies.append(_anomaly("db_connection_pool_timeout_count", timeout_count, 20, "warning", f"커넥션 타임아웃 {timeout_count}건"))

    rl = metrics.get("rate_limit_429_count", 0)
    if rl >= THRESHOLDS["rate_limit_429_count"]["critical"]:
        anomalies.append(_anomaly("rate_limit_429_count", rl, 50, "critical", f"429 응답 {rl:,}건 > 임계 50건"))
    elif rl >= THRESHOLDS["rate_limit_429_count"]["warning"]:
        anomalies.append(_anomaly("rate_limit_429_count", rl, 50, "warning", f"429 응답 {rl:,}건 > 임계 50건"))

    hit = metrics.get("cache_hit_rate_pct")
    if hit is not None:
        if hit <= THRESHOLDS["cache_hit_rate_pct"]["critical"]:
            anomalies.append(_anomaly("cache_hit_rate_pct", hit, 70.0, "critical", f"캐시 히트율 {hit}% < 임계 70%"))
        elif hit <= THRESHOLDS["cache_hit_rate_pct"]["warning"]:
            anomalies.append(_anomaly("cache_hit_rate_pct", hit, 70.0, "warning", f"캐시 히트율 {hit}% < 임계 70%"))

    ev = metrics.get("evictions_per_min", 0)
    if ev >= THRESHOLDS["evictions_per_min"]["critical"]:
        anomalies.append(_anomaly("evictions_per_min", ev, 100, "critical", f"eviction {ev:,}건/분 > 임계 100건/분"))
    elif ev >= THRESHOLDS["evictions_per_min"]["warning"]:
        anomalies.append(_anomaly("evictions_per_min", ev, 100, "warning", f"eviction {ev:,}건/분 > 임계 100건/분"))

    rmem = metrics.get("redis_memory_utilization_pct")
    if rmem is not None:
        if rmem >= THRESHOLDS["redis_memory_utilization_pct"]["critical"]:
            anomalies.append(_anomaly("redis_memory_utilization_pct", rmem, 90.0, "critical", f"Redis 메모리 {rmem}% > 임계 90%"))
        elif rmem >= THRESHOLDS["redis_memory_utilization_pct"]["warning"]:
            anomalies.append(_anomaly("redis_memory_utilization_pct", rmem, 90.0, "warning", f"Redis 메모리 {rmem}% > 임계 90%"))

    lag = metrics.get("consumer_lag", 0)
    if lag >= THRESHOLDS["consumer_lag"]["critical"]:
        anomalies.append(_anomaly("consumer_lag", lag, 5000, "critical", f"consumer lag {lag:,}건 > 임계 5,000건"))
    elif lag >= THRESHOLDS["consumer_lag"]["warning"]:
        anomalies.append(_anomaly("consumer_lag", lag, 5000, "warning", f"consumer lag {lag:,}건 > 임계 5,000건"))

    cpu = metrics.get("cpu_utilization_pct", 0.0)
    if cpu >= THRESHOLDS["cpu_utilization_pct"]["warning"]:
        anomalies.append(_anomaly("cpu_utilization_pct", cpu, 85.0, "warning", f"CPU {cpu}% > 임계 85%"))

    mem = metrics.get("memory_utilization_pct", 0.0)
    if mem >= THRESHOLDS["memory_utilization_pct"]["warning"]:
        anomalies.append(_anomaly("memory_utilization_pct", mem, 90.0, "warning", f"메모리 {mem}% > 임계 90%"))

    return anomalies


def deploy_age_minutes(last_deploy: dict | None, observed_at: str) -> float | None:
    if not last_deploy or not last_deploy.get("deployed_at") or not observed_at:
        return None
    try:
        deployed = datetime.fromisoformat(last_deploy["deployed_at"])
        observed = datetime.fromisoformat(observed_at)
        return (observed - deployed).total_seconds() / 60.0
    except ValueError:
        return None


def suggest_runbook(metrics: dict, anomalies: list[dict], last_deploy: dict | None, observed_at: str) -> str | None:
    """지표 이상 신호에서 가장 먼저 적용할 런북을 결정론적으로 고른다."""
    if not anomalies:
        return None
    metrics_set = {a["metric"] for a in anomalies}
    age = deploy_age_minutes(last_deploy, observed_at)

    if age is not None and age <= 45 and (
        (last_deploy or {}).get("status") in ("canary_failed", "failed")
        or (last_deploy or {}).get("canary_status") == "failed"
    ):
        return "RB-03"
    if "consumer_lag" in metrics_set:
        return "RB-06"
    cache_critical = any(
        a["severity"] == "critical"
        and a["metric"] in ("cache_hit_rate_pct", "evictions_per_min", "redis_memory_utilization_pct")
        for a in anomalies
    )
    if cache_critical:
        return "RB-05"
    pool_metrics = {
        "db_connection_pool_waiting",
        "db_connection_pool_timeout_count",
        "db_connection_pool_utilization_pct",
    }
    if metrics_set & pool_metrics:
        return "RB-02"
    if "rate_limit_429_count" in metrics_set:
        return "RB-04"
    if age is not None and age <= 45 and ({"error_rate_pct", "p99_latency_ms"} & metrics_set):
        return "RB-03"
    if {"p99_latency_ms", "error_rate_pct"} & metrics_set:
        return "RB-01"
    return None


def overall_status(anomalies: list[dict]) -> str:
    if any(a["severity"] == "critical" for a in anomalies):
        return "critical"
    if anomalies:
        return "degraded"
    return "healthy"


def summarize_metrics(metrics: dict) -> str:
    pool = metrics.get("db_connection_pool") or {}
    parts = [
        f"p99 {metrics.get('p99_latency_ms', 0):,}ms",
        f"에러율 {metrics.get('error_rate_pct', 0)}%",
        f"RPS {metrics.get('requests_per_sec', 0):,}",
        f"DB 커넥션 풀 {pool.get('active', 0)}/{pool.get('max', 0)} (대기 {pool.get('waiting', 0)}건)",
    ]
    if metrics.get("rate_limit_429_count", 0):
        parts.append(f"429 응답 {metrics['rate_limit_429_count']:,}건")
    if metrics.get("cache_hit_rate_pct") is not None:
        parts.append(f"캐시 히트율 {metrics['cache_hit_rate_pct']}%")
    if metrics.get("evictions_per_min", 0):
        parts.append(f"eviction {metrics['evictions_per_min']:,}건/분")
    if metrics.get("redis_memory_utilization_pct") is not None and metrics["redis_memory_utilization_pct"] >= 90:
        parts.append(f"Redis 메모리 {metrics['redis_memory_utilization_pct']}%")
    if metrics.get("consumer_lag", 0):
        parts.append(f"consumer lag {metrics['consumer_lag']:,}건")
    return ", ".join(parts)
