# Kiến trúc đã dựng (v0.2, tuần 1–26)

```mermaid
flowchart LR
  C[Client] --> H[handler: auth, đọc body, hạn chót]
  H -- tạo --> T[Task producer sở hữu mọi tài nguyên]
  T --> I[idempotency] --> L[rate + quota token] --> P[che PII] --> X[cache] --> S[DRR + giới hạn thích nghi] --> E[engine: giữ chỗ, gọi, quyết toán]
  E --> M[provider]
  T -- Pipe có trần --> R[SSE hoặc JSON] --> C
  E -- cùng transaction --> DB[(SQLite: sổ cái + outbox)]
  DB --> W[worker at-least-once] --> EV[(events.db)]
```

- Handler chỉ đọc từ `Pipe`. Client rời đi kiểu gì thì task cũng bị huỷ, và quyết toán được **xếp hàng đồng bộ** trong `finally` nên không bị huỷ theo.
- `SSE` thay `StreamingResponse`: dọn dẹp nằm trong `__call__`, chạy cả khi client mất trước chunk đầu.
- SQLite chạy ở luồng riêng, gộp commit (`gateway/db.py`); event loop không chờ đĩa.
- Chỗ chờ Q3: `candidates()` là bộ lọc cứng + sắp giá (router thay phần sắp), sự kiện `request.route` giữ ứng viên và lý do loại, `policy_version` đã nằm trong khoá cache. Q4: Breaker, RetryBudget, AdaptiveLimit, DRR, SingleFlight là **của từng tiến trình**; hạn mức nằm ở Redis; sổ cái là một tệp SQLite nên nhiều replica phải cùng máy, khác máy thì chuyển Postgres (ADR-005).

## Khi phụ thuộc hỏng (đã kiểm)

| Phụ thuộc | Hành vi | Bằng chứng |
|---|---|---|
| Redis: hạn mức | fail degraded: hạn mức cục bộ × `degraded_share`, không bao giờ thả nổi | test_redis_dies_under_load, gameday 7 |
| Redis: cache | fail open (coi là miss); xoá cache báo 503 chứ không báo đã xoá | test_redis_down_is_only_a_miss |
| Sổ cái | fail closed 503 | test_disk_full_fails_closed, test_auth_store_down |
| Kho key | fail closed 503 | test_auth_store_down_fails_closed |
| Bộ che PII | fail closed 503, trừ app chỉ dùng model cục bộ | test_pii_never_reaches… |
| Outbox đầy | trần mềm bỏ trace, trần cứng dừng nhận request | test_full_outbox… |
| Kho trace (OTLP) | bỏ trace, không ảnh hưởng request | BatchSpanProcessor; chưa có test riêng |
