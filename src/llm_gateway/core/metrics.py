"""Operational metrics with Prometheus text exposition.

The :class:`MetricsManager` collects request counters, latency and
time-to-first-token histograms, token accounting, provider error counters,
active stream gauges and circuit breaker states. All operations are
non-blocking dict/counter updates executed on the event loop thread.
Prometheus rendering escapes label values and emits standard
``HELP``/``TYPE`` header lines.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

__all__ = ["Histogram", "MetricsManager"]

_PROMETHEUS_METRIC_PREFIX = "llm_gateway"


@dataclass
class Histogram:
    """A fixed-bucket histogram with cumulative Prometheus semantics."""

    name: str
    buckets: tuple[float, ...]
    counts: list[int] = field(default_factory=list)
    total: float = 0.0
    count: int = 0

    def __post_init__(self) -> None:
        if not self.counts:
            self.counts = [0] * (len(self.buckets) + 1)

    def observe(self, value: float) -> None:
        """Record one observation."""
        index = len(self.buckets)
        for i, bound in enumerate(self.buckets):
            if value <= bound:
                index = i
                break
        for i in range(index, len(self.counts)):
            self.counts[i] += 1
        self.total += value
        self.count += 1

    def render(self, name: str, labels: str) -> list[str]:
        """Render this histogram as Prometheus sample lines.

        ``labels`` is a comma-joined fragment like ``model="m"`` (no braces).
        """
        label_part = f"{{{labels}}}" if labels else ""
        lines = []
        for i, bound in enumerate(self.buckets):
            bound_text = f"{bound:g}"
            bucket_labels = f'{{le="{bound_text}"{"," + labels if labels else ""}}}'
            lines.append(f"{name}_bucket{bucket_labels} {self.counts[i]}")
        lines.append(f'{name}_bucket{{le="+Inf"{"," + labels if labels else ""}}} {self.counts[-1]}')
        total = f"{self.total:g}"
        lines.append(f"{name}_sum{label_part} {total}")
        lines.append(f"{name}_count{label_part} {self.count}")
        return lines


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class MetricsManager:
    """Aggregates gateway operational metrics (process-local, lock-free)."""

    LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
    TTFT_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0)

    def __init__(self) -> None:
        self._requests_total: dict[tuple[str, str, str], int] = {}
        self._latency: dict[tuple[str, ...], Histogram] = {}
        self._ttft: dict[tuple[str, ...], Histogram] = {}
        self._tokens: dict[tuple[str, str], int] = {}
        self._provider_errors: dict[tuple[str, str], int] = {}
        self._active_streams = 0
        self._active_requests = 0
        self._config_reloads: dict[str, int] = {"ok": 0, "failed": 0}
        self._started_at = time.time()

    # --- recording ------------------------------------------------------------

    def record_request(self, *, model: str, provider: str, status: int, duration_s: float) -> None:
        """Record one completed (non-streaming) request.

        Args:
            model: Client-facing model alias.
            provider: Provider type that served the request.
            status: Final HTTP status returned to the client.
            duration_s: End-to-end duration in seconds.
        """
        key = (model, provider, str(status))
        self._requests_total[key] = self._requests_total.get(key, 0) + 1
        hkey = (model,)
        histogram = self._latency.get(hkey)
        if histogram is None:
            histogram = self._latency[hkey] = Histogram("latency", self.LATENCY_BUCKETS)
        histogram.observe(max(duration_s, 0.0))

    def record_ttft(self, *, provider: str, ttft_s: float) -> None:
        """Record time-to-first-token for a streaming exchange."""
        key = (provider,)
        histogram = self._ttft.get(key)
        if histogram is None:
            histogram = self._ttft[key] = Histogram("ttft", self.TTFT_BUCKETS)
        histogram.observe(max(ttft_s, 0.0))

    def record_tokens(self, *, model: str, input_tokens: int, output_tokens: int) -> None:
        """Record token usage for one exchange (streaming or not)."""
        self._tokens[(model, "input")] = self._tokens.get((model, "input"), 0) + max(input_tokens, 0)
        self._tokens[(model, "output")] = self._tokens.get((model, "output"), 0) + max(output_tokens, 0)
        total = max(input_tokens, 0) + max(output_tokens, 0)
        self._tokens[(model, "total")] = self._tokens.get((model, "total"), 0) + total

    def record_provider_error(self, *, provider: str, code: str) -> None:
        """Record a normalized upstream provider error."""
        key = (provider, code)
        self._provider_errors[key] = self._provider_errors.get(key, 0) + 1

    def record_reload(self, *, success: bool) -> None:
        """Record a configuration reload outcome."""
        self._config_reloads["ok" if success else "failed"] += 1

    def stream_started(self) -> None:
        """Mark a streaming connection as open."""
        self._active_streams += 1

    def stream_finished(self) -> None:
        """Mark a streaming connection as closed."""
        self._active_streams = max(0, self._active_streams - 1)

    def request_started(self) -> None:
        """Mark an in-flight request (concurrency gauge)."""
        self._active_requests += 1

    def request_finished(self) -> None:
        """Unmark an in-flight request."""
        self._active_requests = max(0, self._active_requests - 1)

    def set_circuit_states(self, states: dict[str, str]) -> None:
        """Store current circuit breaker states keyed by deployment id."""
        self._circuit_states = dict(states)

    # --- rendering ---------------------------------------------------------------

    def render_prometheus(self, circuit_states: dict[str, str] | None = None) -> str:
        """Render all metrics in Prometheus text exposition format.

        Args:
            circuit_states: Optional mapping of deployment id to breaker state.
        """
        lines: list[str] = []
        prefix = _PROMETHEUS_METRIC_PREFIX

        lines.append(f"# HELP {prefix}_requests_total Total requests served by the gateway.")
        lines.append(f"# TYPE {prefix}_requests_total counter")
        for (model, provider, status), count in sorted(self._requests_total.items()):
            labels = (
                f'model="{_escape_label(model)}",provider="{_escape_label(provider)}",status="{status}"'
            )
            lines.append(f"{prefix}_requests_total{{{labels}}} {count}")

        lines.append(f"# HELP {prefix}_request_duration_seconds End-to-end request latency.")
        lines.append(f"# TYPE {prefix}_request_duration_seconds histogram")
        for (model,), histogram in sorted(self._latency.items()):
            labels = f'model="{_escape_label(model)}"'
            lines.extend(histogram.render(f"{prefix}_request_duration_seconds", labels))

        lines.append(f"# HELP {prefix}_time_to_first_token_seconds Time to first streamed token.")
        lines.append(f"# TYPE {prefix}_time_to_first_token_seconds histogram")
        for (provider,), histogram in sorted(self._ttft.items()):
            labels = f'provider="{_escape_label(provider)}"'
            lines.extend(histogram.render(f"{prefix}_time_to_first_token_seconds", labels))

        lines.append(f"# HELP {prefix}_tokens_total Token usage by kind.")
        lines.append(f"# TYPE {prefix}_tokens_total counter")
        for (model, kind), count in sorted(self._tokens.items()):
            lines.append(
                f'{prefix}_tokens_total{{model="{_escape_label(model)}",kind="{kind}"}} {count}'
            )

        lines.append(f"# HELP {prefix}_provider_errors_total Normalized upstream provider errors.")
        lines.append(f"# TYPE {prefix}_provider_errors_total counter")
        for (provider, code), count in sorted(self._provider_errors.items()):
            lines.append(
                f'{prefix}_provider_errors_total{{provider="{_escape_label(provider)}",code="{_escape_label(code)}"}} {count}'
            )

        lines.append(f"# HELP {prefix}_active_streams Currently open streaming connections.")
        lines.append(f"# TYPE {prefix}_active_streams gauge")
        lines.append(f"{prefix}_active_streams {self._active_streams}")

        lines.append(f"# HELP {prefix}_concurrent_requests In-flight requests.")
        lines.append(f"# TYPE {prefix}_concurrent_requests gauge")
        lines.append(f"{prefix}_concurrent_requests {self._active_requests}")

        lines.append(f"# HELP {prefix}_config_reloads_total Configuration reload attempts.")
        lines.append(f"# TYPE {prefix}_config_reloads_total counter")
        for outcome, count in sorted(self._config_reloads.items()):
            lines.append(f'{prefix}_config_reloads_total{{outcome="{outcome}"}} {count}')

        lines.append(f"# HELP {prefix}_circuit_state Circuit breaker state (0 closed, 1 half_open, 2 open).")
        lines.append(f"# TYPE {prefix}_circuit_state gauge")
        for deployment_id, state in sorted((circuit_states or {}).items()):
            value = {"closed": 0, "half_open": 1, "open": 2}.get(state, 0)
            lines.append(
                f'{prefix}_circuit_state{{deployment="{_escape_label(deployment_id)}"}} {value}'
            )

        lines.append(f"# HELP {prefix}_uptime_seconds Seconds since gateway start.")
        lines.append(f"# TYPE {prefix}_uptime_seconds gauge")
        lines.append(f"{prefix}_uptime_seconds {time.time() - self._started_at:.3f}")

        return "\n".join(lines) + "\n"

    def snapshot(self) -> dict[str, object]:
        """A JSON-serializable metrics summary (used by tests and health)."""
        return {
            "requests_total": {f"{m}|{p}|{s}": c for (m, p, s), c in self._requests_total.items()},
            "tokens": {f"{m}|{k}": c for (m, k), c in self._tokens.items()},
            "provider_errors": {f"{p}|{c}": v for (p, c), v in self._provider_errors.items()},
            "active_streams": self._active_streams,
            "concurrent_requests": self._active_requests,
        }
