# ADR-013: không lưu prompt
Chỉ lưu metadata. Ngoại lệ có mã hoá và TTL: cache (Redis, 10 phút, opt-in) và kết quả idempotency (24 giờ, khi client gửi `Idempotency-Key`). Khoá lấy từ `GATEWAY_MASTER_KEY`.
