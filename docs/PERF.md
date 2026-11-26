# PERF (tuần 25)

**Không có soak 24 giờ.** Lần dài nhất: 40 phút (`bench/results/soak_40m.json`), thêm một lần 15 phút đo RSS+swap (`soak_15m.json`).

## Soak 40 phút, 50 RPS open-loop, 2 tiến trình
114.017 request: 113.426 × 200, 176 × 502 (provider giả cố ý 1% 503 + 0,5% đứt), 415 stream không hoàn tất (đứt giữa chừng, đúng kịch bản), 5.971 lần client tự ngắt. Tổng trễ p50/p95/p99 = 87/100/132 ms. Sau khi dừng tải: sổ cái lệch 0, 0 giữ chỗ mở, outbox trống. FD 116→127, phẳng.
**RSS không dùng được để kết luận:** máy hết RAM (swap 12 GB), RSS tụt 290→160 MB vì bị đẩy ra swap, không phải vì giải phóng. Vì vậy lần 15 phút đo VmRSS+VmSwap (kết quả bên dưới).

## Profile CPU
`python -m bench.profile_cpu 100` (py-spy, `flame.svg`, `stacks.txt`). Khoảng 5–6 ms CPU mỗi request stream 10 token. Lớn nhất: httpx/httpcore khoảng 13%, perceptron PII khoảng 7%, chuỗi middleware FastAPI khoảng 6%, Redis khoảng 6%, luồng SQLite khoảng 15% (ngoài event loop).
Sửa đã đo: `sys.setswitchinterval(0.0005)`, `flock` giữa tiến trình (p95 thêm ở 200 RPS, 3 tiến trình: 390→16 ms), đọc hết body sau `[DONE]` để dùng lại kết nối. Chưa làm: bỏ FastAPI ở đường nóng, gộp delta.

## Soak 15 phút, đo VmRSS+VmSwap
42.846 request (42.626 × 200, 72 × 502 và 148 stream đứt theo kịch bản), p50/p95/p99 = 84/92/106 ms. RSS+swap: 283 MB (¼ đầu) → 287 MB (¼ cuối); độ dốc nửa sau +9,8 MB/giờ. 15 phút quá ngắn để phân biệt mức tăng này với rò rỉ thật: **chưa kết luận “không rò bộ nhớ”.** Sổ cái lệch 0.
