# Baseline v0.1/v0.2 (tuần 13)

**Cách đo:** open-loop Poisson, seed cố định, độ trễ tính từ **giờ hẹn gửi** (`bench/load.py`), bỏ 2 s đầu, 10 s mỗi bậc. Provider giả `ttft=50;n=10;itl=5`, so với gọi thẳng provider giả. Một máy 8 lõi, Python 3.14, gateway + provider giả + bộ tạo tải cùng máy; máy đang chạy nhiều container khác và **swap 12 GB**. Không có router. Trễ thêm gồm khoảng 5 ms do bộ che PII chờ hết từ đầu tiên.

Trễ TTFT thêm p95 (ms):

| RPS | 1 tiến trình | 3 tiến trình, lần 1 | 3 tiến trình, lần 2 |
|---|---|---|---|
| 25 | 10,1 | 11,7 | 13,0 |
| 50 | 12,3 | 10,1 | 15,6 |
| 100 | 17,9 | 14,5 | 105,5 |
| 150 | 107 | – | – |
| 200 | 2009, có 503 | 20,3 | 2209, 13 lần 503 |
| 300 | – | 49,7 | 734 |
| 400 | – | 143 | 3301, 584 lần 503 |
| 500 | – | 3671, 1376 lần 503 | 2862, 1552 lần 503 |

Lần 2 bị nhiễu: RSS tiến trình tụt 376 → 119 MB (bị swap), trễ của bộ tạo tải p99 lên 8 ms và gọi thẳng provider cũng chậm đi (p95 78 ms). Không bỏ lần này đi; không có máy sạch để phân xử. Một lần đo ngắn trước đó (3 tiến trình, 200 RPS) cho 16,0 ms.

**So với mục tiêu:** ≥ 200 RPS và p95 ≤ 20 ms: 1 tiến trình **không đạt** (đạt tới 100 RPS); 3 tiến trình ở mức biên, **20,3 ms khi máy yên: chưa đạt ổn định**. Điểm gãy: 1 tiến trình giữa 100 và 150 RPS; 3 tiến trình giữa 400 và 500 RPS lúc máy yên.

k6 (container, constant-arrival-rate, không stream, 3 tiến trình, tổng trễ, provider mất khoảng 95 ms): 50/100/200/300 RPS → p95 106/107/144/424 ms, 0 lỗi; ở 300 RPS k6 bỏ 45 lượt.

**Token (tuần 8):** hệ số Qwen 1,039 hiệu chỉnh trên 50 đoạn, kiểm trên 50 đoạn giữ lại bằng `prompt_eval_count` của Ollama: 0 lần ước lượng thấp, tỉ lệ nhỏ nhất 1,047, trung vị 1,43 (byte: 3,86). Chỉ qwen3:4b và văn bản tổng hợp/mã nguồn repo này; family khác dùng cận byte.

## SLO chốt sau mốc
Sẵn sàng 99,9% (xấu = 500/502/503/504), TTFT ≤ 2,5 s cho 99%. Ngưỡng 20 ms trễ thêm giữ nguyên làm mục tiêu, chưa hạ cho vừa số đo.
Hồ sơ máy trạng thái khi ngắt (cổng Q1): `tests/test_server.py` (client), `tests/test_crash.py` và `test_sigterm_and_sigkill_mid_stream` (gateway), `tests/test_reliability.py` (provider).
