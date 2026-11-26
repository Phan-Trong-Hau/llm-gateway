# AIP-01 LLM Gateway: kế hoạch 12 tháng

Giả định: 1 người, 12–15 giờ/tuần, 52 tuần (khoảng 620–780 giờ). Chỉ là kế hoạch, chưa có code.
Xem thêm: [SPEC.md](SPEC.md), từng buổi [Q1](weeks/Q1.md) [Q2](weeks/Q2.md) [Q3](weeks/Q3.md) [Q4](weeks/Q4.md), [ARCHITECTURE.md](ARCHITECTURE.md), [bản 4 tuần](PLAN-4-tuan.md).

## 1. Đích đến

Gateway LLM nhiều người thuê, tương thích OpenAI API: định tuyến có bằng chứng, chịu lỗi, kiểm soát tiền, an toàn, quan sát được, và có thể phục vụ model tự host.

**Người dùng:** lập trình viên ứng dụng, kỹ sư AI, quản trị nền tảng, tài chính, bảo mật.
**Ngoài phạm vi:** tự huấn luyện LLM lớn, thanh toán thật, multi-region thật, hỗ trợ mọi provider.

**Năng lực sau 12 tháng:** async và streaming, hệ phân tán, SRE, policy engine, đánh giá LLM, thống kê thực nghiệm, inference serving, FinOps, bảo mật LLM.

### Cách làm để thật sự lên tay
- Mỗi tuần: 30% đọc và thử nghiệm, 50% tự code, 20% đo và viết.
- Tự viết trước, so với công cụ sẵn sau: rate limiter, circuit breaker, router, cache, batcher.
- Không tuyên bố “rẻ hơn” hay “tốt hơn” nếu chưa có mốc, tập khoá và khoảng tin cậy.
- Mỗi quyết định lớn có ADR kèm số đo.

## 2. Mục tiêu đo được

| Nhóm | Mục tiêu (hiệu chỉnh sau mốc ở tuần 13) |
|---|---|
| Độ trễ thêm | p95 ≤20ms không router; ≤50ms có router, đo với provider giả |
| Thông lượng | ≥200 RPS trên máy phát triển với provider giả; công bố điểm gãy |
| Sẵn sàng | 99,9% trong thử nghiệm khi một provider hỏng, với request còn fallback hợp lệ |
| Ngân sách | Vượt trần không quá phần giữ chỗ đã công bố |
| Chi phí | Giảm ≥30% so với luôn dùng model mạnh, chất lượng không thua kém biên đặt trước |
| PII | Recall ≥0,95 trên bộ tổng hợp tiếng Việt; báo riêng từng loại |
| Cache | Tỷ lệ trả sai ≤1% trên tập khoá, 0 rò rỉ giữa tenant |
| Thay policy | Rollback ≤60 giây |

Nếu không đạt 30%, công bố biên Pareto thật. Kết quả âm vẫn là kết quả.

## 3. Lộ trình 52 tuần

### Quý 1: Data plane đáng tin (tuần 1–13)

| Tuần | Xây | Nghiệm thu | Đào sâu |
|---|---|---|---|
| 1 | Yêu cầu, 5 ứng dụng mẫu, API cần hỗ trợ | Ma trận tương thích | Product scope |
| 2 | Provider giả: trễ, 429, đứt stream, token sai | Tái lập theo seed | Test double |
| 3 | HTTP server async, giới hạn kết nối | Không rò task khi client ngắt | Event loop, cancellation |
| 4 | Streaming SSE, backpressure | Client chậm không làm phình RAM | Flow control |
| 5 | Adapter provider 1 và 2, lỗi chuẩn hoá | Contract test | Anti-corruption layer |
| 6 | Adapter Ollama, tool call, structured output | Ma trận khác biệt | Semantics giữa provider |
| 7 | Key ảo, tenant, vai trò, xoay key | Key lưu hash, thu hồi ngay | AuthN/AuthZ |
| 8 | Đếm token, bảng giá có hiệu lực theo thời gian | Đối soát với usage | Temporal data |
| 9 | Timeout theo chặng, retry có ngân sách | Không có bão retry | Deadline propagation |
| 10 | Circuit breaker, bulkhead, fallback | 10 sự cố provider | Overload control |
| 11 | Idempotency và giới hạn của nó với LLM | Không tính tiền hai lần ở gateway | At-least-once |
| 12 | Log sự kiện qua outbox, không chặn request | Kill tiến trình không mất sự kiện đã nhận | Durability |
| 13 | Đo mốc, sửa SLO, v0.1 | Demo, phỏng vấn thử | Coordinated omission |

**Cổng Q1:** ngắt client, provider và gateway giữa stream; giải thích được từng kết quả và chi phí.

### Quý 2: Kiểm soát và SRE (tuần 14–26)

| Tuần | Xây | Nghiệm thu | Đào sâu |
|---|---|---|---|
| 14 | Token bucket, sliding window, Redis Lua | Không vượt hạn khi song song | Atomicity |
| 15 | Hạn mức token khi chưa biết output | Giữ chỗ và quyết toán | Reservation |
| 16 | Sổ cái ngân sách kiểu kép | Đối soát bằng 0 | Ledger |
| 17 | Công bằng giữa tenant, hàng ưu tiên | Tenant ồn không làm đói tenant khác | WFQ/DRR |
| 18 | Load shedding, adaptive concurrency | Goodput không sụp khi quá tải | Little’s law |
| 19 | OpenTelemetry GenAI, trace context | Một request thấy đủ chặng | Cardinality |
| 20 | SLI/SLO, burn-rate alert | Báo đúng trong 6 kịch bản | Error budget |
| 21 | PII tiếng Việt: luật + model | Recall theo loại | Evaluation set |
| 22 | Token hoá có thể khôi phục, streaming redaction | PII bị cắt ngang chunk vẫn bắt được | Streaming state |
| 23 | Exact cache, mã hoá, TTL, cô lập | 0 rò rỉ tenant | Cache key |
| 24 | Semantic cache, ngưỡng theo loại việc | Báo tỷ lệ trả sai | ANN, calibration |
| 25 | k6, soak 24 giờ, profiling | Không rò bộ nhớ | Flame graph |
| 26 | Ngày sự cố: 10 kịch bản, v0.2 | MTTD/MTTR, postmortem | Incident command |

**Cổng Q2:** Redis hỏng trong lúc tải cao; chính sách fail open/closed của từng chức năng đúng như đã ghi.

### Quý 3: Định tuyến dựa trên bằng chứng (tuần 27–39)

| Tuần | Xây | Nghiệm thu | Đào sâu |
|---|---|---|---|
| 27 | Kiểm toán RouterBench và giấy phép | Data card | Selection bias |
| 28 | Chia tập theo nhóm, chống rò rỉ, khoá held-out | Kiểm tra trùng gần | Leakage |
| 29 | Mốc: rẻ, mạnh, ngẫu nhiên, oracle | Biên Pareto | Regret |
| 30 | Bộ đánh giá: tự động, judge, người | Độ đồng thuận và thiên lệch judge | Judge calibration |
| 31 | Router luật và đặc trưng | Ablation | Interpretability |
| 32 | Router embedding + logistic/LightGBM | Độ trễ và chất lượng | Calibration |
| 33 | Cascade: model rẻ trước, leo thang khi không chắc | So tổng chi phí | Selective prediction |
| 34 | Ràng buộc: độ trễ, dữ liệu, tính năng model | Không chọn model bị cấm | Constrained optimization |
| 35 | Policy DSL có phiên bản, ký, kiểm tra tĩnh | Policy sai bị từ chối | Config safety |
| 36 | Shadow, canary, A/B | SRM và sequential test | Experimentation |
| 37 | Cổng không thua kém, bootstrap theo nhóm | Policy xấu bị chặn | Non-inferiority |
| 38 | Contextual bandit chạy offline | Đánh giá IPS/DR, nêu giới hạn | Off-policy evaluation |
| 39 | Drift của prompt, model, giá; v0.3 | Phát hiện model đổi âm thầm | Canary prompts |

**Cổng Q3:** bảo vệ kết quả định tuyến trước một người cố chứng minh nó do rò rỉ dữ liệu.

### Quý 4: Inference, bảo mật, trưởng thành (tuần 40–52)

| Tuần | Xây | Nghiệm thu | Đào sâu |
|---|---|---|---|
| 40 | Lab inference: tokenizer, KV cache, sampling | Tự giải thích TTFT/TPOT | Transformer inference |
| 41 | Batcher tĩnh và liên tục mô phỏng | Biểu đồ thông lượng/độ trễ | Continuous batching |
| 42 | vLLM trên GPU thuê theo giờ | So với Ollama, có trần tiền | Paged attention |
| 43 | Quantization, prefix cache, speculative decoding | Chất lượng và tốc độ | Trade-off |
| 44 | Định tuyến theo tải và prefix | So round-robin | Cache-aware routing |
| 45 | Threat model, prompt injection, SSRF, exfiltration | Test hồi quy bảo mật | STRIDE, OWASP LLM |
| 46 | Red team tự động có phạm vi | Báo cáo, vá lỗi nghiêm trọng | BIPIA, garak |
| 47 | Agent phân tích trace, đề xuất policy | Số khớp dữ liệu; không tự áp dụng | Bounded agent |
| 48 | Control plane UI: duyệt, so sánh, rollback | 5 vai trò đúng quyền | Four-eyes |
| 49 | FinOps: showback, dự báo, bất thường | Đối soát với hoá đơn/usage | Unit economics |
| 50 | 2 replica, rolling upgrade, IaC, DR | Nâng cấp không đứt stream mới; dựng lại ≤1 giờ | Connection draining |
| 51 | Tài liệu, SDK mẫu, case study, video | Người lạ tích hợp ≤30 phút | Developer experience |
| 52 | v1.0, đánh giá độc lập, roadmap | Phỏng vấn thử 60 phút | Retrospective |

**Cổng Q4:** người ngoài tích hợp một ứng dụng và chạy lại báo cáo Pareto.

## 4. Kiểm thử

| Tầng | Nội dung |
|---|---|
| Unit/property | Bucket, ledger không âm sai, policy, redaction |
| Contract | Từng provider; bản ghi đã xoá dữ liệu nhạy cảm |
| Mô phỏng | Lịch xen kẽ cho race condition |
| Tải | Bậc thang, đột biến, soak, client chậm |
| Chaos | 429, timeout, đứt stream, DNS, Redis/Postgres chết |
| Bảo mật | Cô lập tenant, key, SSRF, injection, log rò rỉ |
| Thống kê | A/A test, power, tập khoá, nhiều seed |

## 5. Phòng thí nghiệm sự cố
1. Retry storm. 2. Provider trả 200 nhưng rỗng. 3. Stream đứt sau khi đã gửi nửa câu. 4. Giá đổi giữa ngày. 5. Hai request cùng tiêu đồng cuối. 6. Cache trả nhầm tenant. 7. Model đổi hành vi dù cùng tên. 8. Log chứa PII. 9. Policy hỏng được phát hành. 10. Tất cả provider cùng quá tải.

Không tự fallback sang model khác khi stream đã gửi nội dung, trừ khi client chọn; phải báo rõ.

## 6. Tiền

| Hạng mục | Nguyên tắc |
|---|---|
| API | Trần cứng ở provider; bắt đầu [X USD/tháng], tự điền trước tuần 5 |
| Thực nghiệm | Ước lượng token, chạy thử 1%, rồi mới chạy đủ |
| GPU | Thuê theo giờ, tự tắt, trần cho tuần 42–44 |
| CI | Chỉ provider giả |

## 7. Rủi ro và điểm dừng

| Rủi ro | Xử lý |
|---|---|
| Benchmark cũ so với model hiện tại | Dùng để kiểm phương pháp; làm thêm tập nhỏ mới |
| Judge thiên lệch | Nhãn người cho mẫu, đảo vị trí, báo đồng thuận |
| GPU 4GB | Model nhỏ ở máy; vLLM trên máy thuê |
| Sa đà tính năng | Mỗi quý tối đa 3 công cụ mới, có ADR |
| Slot đề | File ngày 18/11 ghi còn 1; kiểm tra lại nếu nộp |

**Cắt theo thứ tự:** 43 → 38 → 24 → 44. Không cắt: 4, 9, 10, 15, 16, 28, 37, 45.
**Dừng/rẽ:** sau Q1 hoặc Q2 đã có sản phẩm trọn vẹn để đưa vào CV.

## 8. Câu hỏi phỏng vấn phải trả lời được
- Vì sao retry có thể biến sự cố nhỏ thành sập toàn bộ?
- Làm sao giữ ngân sách khi chưa biết output dài bao nhiêu?
- Fallback giữa stream sai ở đâu?
- Vì sao độ chính xác router cao vẫn có thể tốn tiền hơn?
- Held-out bị hỏng khi nào, dù chưa từng train trên nó?
- Redis chết thì rate limit, ngân sách, cache mỗi cái nên làm gì?
