# Runbook

## loi-5xx
1. `/metrics`: `gateway_attempts_total` theo model/outcome, `gateway_state{what="shed"}`.
2. Một model hỏng: breaker tự mở; nếu `all_models_unavailable` tăng thì provider dự phòng cũng hỏng.
3. `ledger_unavailable`: kiểm đĩa, quyền tệp DB, tệp `.lock`. Không tắt sổ cái để phục vụ tiếp.

## p99-tang
1. Trace theo chặng: limits, pii, cache, queue, chat. 2. `queued`, `limit`, `db_queue`. 3. Một tiến trình bão hoà CPU ở khoảng 100–150 RPS (xem BASELINE): tăng `GATEWAY_WORKERS`.

## redis-chet
Hạn mức đang chạy ở `degraded_share`. Không cần dừng dịch vụ. Yêu cầu xoá cache trong lúc này trả 503: phải gọi lại sau khi Redis sống.

## chi-phi-vot
`GET /admin/v1/budgets/{tenant}`; khoá key; xem sự kiện `attempt` theo model; bảng `recon` cho `missing_usage`, `implausible_usage`, `orphaned_hold`, `late_settle`.

## outbox-tang
Log `outbox delivery failed`. Gửi lại là idempotent theo `event_id`. Đầy trần cứng thì gateway tự dừng nhận.

## nghi-lo-pii
Gateway không ghi prompt. Kiểm sự kiện và span theo danh sách thuộc tính cho phép (`telemetry.ALLOWED`). Đặt app về `local_only`.

## key-lo
`POST /admin/v1/keys/{id}/revoke` (tức thì ở tiến trình đó, ≤ 2 s ở tiến trình khác) hoặc `rotate`.

## xoay-master-key
Cache và kết quả idempotency cũ thành không đọc được (cache miss; idempotency cũ trả 500 tới khi hết 24 giờ). Chưa có xoay hai khoá song song.

## engine-aip03-qua-tai
mini-inference-engine trả 429 + Retry-After khi hàng đợi đầy: gateway fallback trước byte đầu (`gateway_attempts_total{outcome="rate_limited"}` tăng, request vẫn ok). Nếu tỉ lệ fallback kéo dài: tăng `--max-queue`/`--max-batch` của engine hoặc giảm `bulkhead` của model `mini_engine`. Engine chết: stream đang chạy kết thúc `stream_interrupted` (client phải gửi lại); request mới fallback; khởi động lại engine (~3 s) — RUNBOOK phía engine: mini-inference-engine/docs/RUNBOOK.md.
