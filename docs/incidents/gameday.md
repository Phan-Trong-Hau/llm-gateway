# Diễn tập sự cố tự động (không phải ngày sự cố của tuần 26)

**Lỗi do chính tác giả chọn và biết trước**, nên không đạt yêu cầu “người khác chọn 10 lỗi”. Mẫu cho lần thật: [../templates/ngay-su-co.md](../templates/ngay-su-co.md). Chạy: `python -m bench.gameday` (30 RPS, 6 giây mỗi sự cố, 1 tiến trình, provider giả). Số liệu: `bench/results/gameday.json`.

MTTD là lúc tín hiệu đổi trong `/metrics` (dò mỗi 0,2 s), không phải lúc cảnh báo burn-rate kêu. MTTR là từ lúc gỡ lỗi tới khi 20 request liền đúng (với sự cố một provider: lại do chính provider đó phục vụ, gồm thời gian nguội của breaker).

| # | Sự cố | Thành công khi đang hỏng | MTTD s | MTTR s |
|---|---|---|---|---|
| 1 | Provider 503 | 100% (fallback) | 0,21 | 5,7 |
| 2 | Treo trước header | 100%, p95 1,05 s (bằng ttft_timeout) | 1,03 | 6,7 |
| 3 | Đứt sau 3 token | 94,9%: 9 câu báo lỗi trong stream, 0 câu nối hai model | 0,21 | 5,7 |
| 4 | 429 | 100% | 0,20 | 5,8 |
| 5 | 200 rỗng | 100% | 0,21 | 5,7 |
| 6 | Usage phi lý | 100%, vào hàng đối soát | 0,22 | 1,4 |
| 7 | Redis bị kill | 100% (hạn mức suy giảm) | 0,26 | 2,0 |
| 8 | Gateway SIGKILL | 0% (một tiến trình), 1 giữ chỗ mồ côi được quét | 0,01 | 2,1 |
| 9 | Mọi provider 503 | 0% | 0,21 | 5,6 |
| 10 | Tenant ồn gấp 10 | tenant yên 96,6% (lần chạy trước: 71,2%) | 0,42 | 1,4 |

Sau quét: sổ cái lệch 0, 0 giữ chỗ mở.

## Postmortem (lỗi thật mà diễn tập tìm ra)

1. **16% request hỏng ở sự cố 1 dù có model dự phòng khoẻ.** Cửa sổ breaker đầy mẫu tốt nên chưa mở, ngân sách retry cạn trước. Sửa: mở breaker sau 10 lỗi liên tiếp; fallback có ngân sách riêng. Test: `test_outage_after_a_healthy_period_loses_nothing`.
2. **Tenant yên bị 503 ở sự cố 10** vì hàng đợi chung đầy rác của tenant ồn (thành công 52,8%). Sửa: hàng đầy thì đẩy yêu cầu mới nhất của hàng dài nhất ra; ước lượng chờ theo hàng của chính tenant. Test: `test_noisy_tenant_cannot_occupy_the_shared_queue`. **Chưa hết hẳn:** 330 RPS vượt sức một tiến trình, hai lần chạy sau sửa cho 71% và 97%. Cần đặt `rate` cho từng app.
3. **Rò kết nối httpcore khi huỷ** (tìm bằng `bench.disconnects`): xem ADR-003.
4. **Burst làm hết pool Redis bị hiểu là Redis chết**: xem ADR-004.
5. **Baseline TTFT của bộ giới hạn thích nghi tự học luôn tình trạng quá tải** (mô phỏng: goodput 2× chỉ còn 16%): baseline giờ tăng tối đa 10% mỗi cửa sổ.
