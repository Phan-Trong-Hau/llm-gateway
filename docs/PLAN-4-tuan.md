# AIP-01: LLM Gateway định tuyến đa model (4 tuần, 1 người)

Nhịp: 5 ngày/tuần, 4–6 giờ/ngày. Ngày thứ 6 để bù và viết lại điều đã học.

**Sản phẩm cuối:** một cổng tương thích OpenAI API. Ứng dụng gọi một địa chỉ; gateway chọn model theo độ khó, tự fallback, giữ ngân sách, che PII, ghi trace. Chính sách mới phải qua kiểm thử và người duyệt.

## Kiến trúc

```mermaid
flowchart LR
  APP[Ứng dụng] --> AUTH[Key, quota] --> PII[Che PII] --> CACHE[Cache]
  CACHE --> CLS[Đo độ khó] --> POL[Policy engine] --> LL[LiteLLM]
  LL --> M1[Ollama] & M2[API rẻ] & M3[API mạnh]
  LL --> TR[Trace + chi phí]
  TR --> OPT[Tối ưu policy] --> REG[Cổng held-out] --> H[Người duyệt] --> POL
```

| Phần | Chọn | Vì sao |
|---|---|---|
| Gateway | FastAPI tự viết + LiteLLM SDK | Tự viết phần routing để học; LiteLLM lo khác biệt provider |
| Trạng thái nhanh | Redis | Rate limit, cache, circuit breaker |
| Policy, log | Postgres + pgvector | Phiên bản policy, audit, embedding |
| Quan sát | OpenTelemetry + Prometheus + Grafana | Chuẩn mở, nhẹ; Langfuse tự host nặng với máy này |
| Agent | LangGraph | Chỉ phân tích và đề xuất policy, không nằm trên đường request |
| Load test | k6 + provider giả | Đo gateway mà không tốn tiền |

Đề gợi ý Langfuse: có thể dùng bản cloud khi nộp chấm; chỉ gửi dữ liệu không nhạy cảm.
**Bỏ qua:** Kubernetes, tự host model lớn, billing thật.

## Tiền và máy
- Cần ít nhất 3 model: 1 Ollama nhỏ và 2 model API. Đặt hạn mức tiền ở phía nhà cung cấp trước D1.
- Dùng RouterBench (kết quả có sẵn) để thử policy offline, tránh gọi API hàng loạt. Kiểm tra giấy phép và chất lượng dữ liệu ở D11.

## Tuần 1: Gateway đáng tin

| Ngày | Việc | Xong khi | Tự trả lời được |
|---|---|---|---|
| D1 | Repo, Compose, provider giả, /v1/chat/completions | SDK OpenAI gọi được gateway | Vì sao giữ API tương thích? |
| D2 | 3 provider thật, streaming SSE | Stream từ cả 3 | Huỷ giữa chừng thì sao? |
| D3 | Key ảo theo ứng dụng (lưu hash), vai trò engineer/admin | Key gốc không lộ | Vì sao không phát key gốc? |
| D4 | Timeout, retry có jitter, circuit breaker, fallback | Tắt 1 provider, request vẫn xong | Khi nào retry gây hại? |
| D5 | Đếm token, chi phí; thiếu giá ghi “chưa định giá” | Mỗi request 1 dòng log | Vì sao không ghi 0? |

## Tuần 2: Kiểm soát và quan sát

| Ngày | Việc | Xong khi | Tự trả lời được |
|---|---|---|---|
| D6 | Rate limit theo request và token (Redis Lua) | 100 request song song không vượt | Race condition ở đâu? |
| D7 | Ngân sách theo ứng dụng: giữ chỗ trước, quyết toán sau; cảnh báo | Song song không tiêu vượt mức đã giữ chỗ | Vì sao phải giữ chỗ? |
| D8 | Che PII (Presidio + mẫu Việt Nam) trước khi ra ngoài và trước khi ghi log | Recall đo trên bộ giả lập | Bỏ sót và che nhầm, cái nào nặng hơn? |
| D9 | Exact cache, rồi semantic cache tách theo ứng dụng | Có hit rate và tỷ lệ trả sai | Khi nào không được cache? |
| D10 | OpenTelemetry, Grafana: p50/p95/p99, lỗi, chi phí, TTFT | Tìm được request chậm từ trace | Vì sao xem p99? |

## Tuần 3: Định tuyến thông minh

| Ngày | Việc | Xong khi | Tự trả lời được |
|---|---|---|---|
| D11 | Dữ liệu RouterBench, chia train / valid / held-out | Không trùng giữa các tập | Rò rỉ dữ liệu là gì? |
| D12 | Mốc so sánh: luôn rẻ, luôn mạnh, ngẫu nhiên, oracle | Vẽ được biên Pareto | Oracle dùng để làm gì? |
| D13 | Bộ phân loại độ khó: embedding + logistic | Dự đoán thêm dưới 50ms trên máy này | Vì sao không dùng LLM phân loại? |
| D14 | Policy engine có phiên bản, shadow mode | Policy mới chạy song song, không đổi kết quả | Shadow khác A/B? |
| D15 | Cổng held-out: chất lượng không kém quá biên, chi phí giảm; kèm khoảng tin cậy | Policy xấu bị chặn | Không thua kém nghĩa là gì? |

## Tuần 4: Vòng lặp và chứng minh

| Ngày | Việc | Xong khi | Tự trả lời được |
|---|---|---|---|
| D16 | Agent đọc trace, đề xuất policy; số phải khớp dữ liệu | Đề xuất → cổng → chờ duyệt | Vì sao agent ở ngoài đường request? |
| D17 | Dashboard, duyệt, A/B theo %, rollback | Rollback dưới 1 phút | - |
| D18 | Chaos + k6: provider chậm, 429, đứt stream, Redis chết | Bảng hành vi từng sự cố | Fail open hay fail closed? |
| D19 | Báo cáo Pareto trên held-out, bộ test prompt injection | Có bảng và giới hạn rõ ràng | - |
| D20 | CI, deploy HTTPS, README, ADR, video | Người lạ chạy được theo README | - |

## Chỉ số phải báo cáo
Chi phí giảm bao nhiêu ở mức chất lượng không thua kém (kèm khoảng tin cậy); độ trễ gateway thêm vào p50/p95/p99; tỷ lệ thành công khi provider hỏng; recall PII; tỷ lệ semantic cache trả sai.

## Trễ thì cắt theo thứ tự
Semantic cache → A/B (giữ shadow) → agent D16 rút gọn. Không cắt: D4, D7, D12, D15, D18.
