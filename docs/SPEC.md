# Đặc tả kỹ thuật: LLM Gateway

Bản thiết kế ban đầu. Schema và ngưỡng là giả thuyết, phải kiểm chứng ở tuần tương ứng.

## 1. Yêu cầu

| Mã | Yêu cầu | Kiểm bằng | Tuần |
|---|---|---|---|
| F1 | SDK OpenAI gọi được với phần API đã công bố | Contract test | 5–6 |
| F2 | Streaming có huỷ và backpressure | Fuzz, RAM | 3–4 |
| F3 | Fallback hợp lệ, không nối hai model vào một câu | Chaos | 10 |
| F4 | Trần ngân sách cứng | Test song song | 15–16 |
| F5 | Không gửi PII bị cấm ra ngoài | Tập PII | 21–22 |
| F6 | Policy chỉ phát hành sau cổng và duyệt | E2E | 35–37 |
| F7 | Giải thích được mọi quyết định route | Trace | 34 |
| N1 | Trễ thêm | Open-loop | 13, 25 |
| N2 | Cô lập tenant | Test đối kháng | 23, 45 |

| | Developer | AI engineer | Admin | Finance | Security |
|---|---|---|---|---|---|
| Gọi model | App mình | Thử nghiệm | Không | Không | Không |
| Soạn policy | Không | Có | Có | Không | Không |
| Duyệt policy | Không | Không phải của mình | Có | Không | Xem |
| Ngân sách | Xem app | Xem | Có | Có | Không |
| Audit | Không | Không | Xem | Không | Có |

## 2. API

| API | Ghi chú |
|---|---|
| POST /v1/chat/completions | Phần tương thích; tham số lạ bị 400 |
| GET /v1/models | Chỉ model app được dùng |
| POST /admin/v1/policies | Tạo nháp |
| POST /admin/v1/policies/{v}/evaluate | Chạy cổng, 202 |
| POST /admin/v1/policies/{v}/approve | Người duyệt khác người tạo |
| POST /admin/v1/policies/rollback | Lý do bắt buộc |
| GET /admin/v1/requests/{id}/explain | Ứng viên, lý do loại, giá |

Header: `Idempotency-Key`, `X-Request-Deadline-Ms`, `X-Data-Class`. Client chỉ được siết mức dữ liệu, không được nới.

| Lỗi | HTTP | Retry ở gateway |
|---|---|---|
| Sai tham số, thiếu tính năng | 400 | Không |
| Key sai | 401 | Không |
| Hết ngân sách | 402 | Không |
| Khoá idempotency lệch nội dung | 409 | Không |
| Quá hạn mức | 429 | Không tự retry |
| Provider 429/503 | 503 nếu hết cách | Có, trong deadline và retry budget |
| Hết deadline | 504 | Không |
| Đứt sau byte nội dung đầu | Sự kiện lỗi trong stream | Không |

## 3. Dữ liệu

```sql
CREATE TABLE price_version (
  id uuid PRIMARY KEY, model_id uuid NOT NULL, valid_from timestamptz NOT NULL,
  valid_to timestamptz, currency char(3) NOT NULL,
  input_per_million numeric(20,10), output_per_million numeric(20,10),
  cached_input_per_million numeric(20,10), source_url text NOT NULL,
  CHECK (valid_to IS NULL OR valid_to > valid_from));
-- thêm exclusion constraint chống chồng khoảng cho mỗi model

CREATE TABLE attempt (
  id uuid PRIMARY KEY, request_id uuid NOT NULL, ordinal int NOT NULL,
  model_id uuid NOT NULL, policy_version int NOT NULL,
  started_at timestamptz NOT NULL, first_content_at timestamptz, ended_at timestamptz,
  outcome text NOT NULL, input_tokens bigint, output_tokens bigint,
  usage_source text NOT NULL CHECK (usage_source IN ('provider','estimated','unknown')),
  UNIQUE (request_id, ordinal));

CREATE TABLE ledger_tx (
  id uuid PRIMARY KEY, kind text NOT NULL, reference_id uuid NOT NULL,
  created_at timestamptz NOT NULL, UNIQUE (kind, reference_id));
CREATE TABLE ledger_entry (
  tx_id uuid REFERENCES ledger_tx, account_id uuid NOT NULL,
  amount_micros bigint NOT NULL, currency char(3) NOT NULL);
```

Tổng bút toán mỗi giao dịch và đồng tiền bằng 0, kiểm trong cùng transaction. Làm tròn giá: chốt một quy tắc ở ADR-005, không dùng float.

## 4. Máy trạng thái

```mermaid
stateDiagram-v2
  [*] --> Received
  Received --> Rejected
  Received --> Reserved
  Reserved --> CacheHit
  Reserved --> Calling
  Calling --> Calling: lỗi trước nội dung, còn deadline
  Calling --> Streaming
  Streaming --> Completed
  Streaming --> Partial: đứt hoặc client huỷ
  Calling --> Failed
  CacheHit --> Settled
  Completed --> Settled
  Partial --> Settled
  Failed --> Settled
```

Kill ở mọi cạnh phải có cách phục hồi: worker quét giữ chỗ quá hạn. Nếu không biết usage, ghi `unknown`, tính theo chính sách thận trọng và đưa vào hàng đối soát.

## 5. Thuật toán

### Ngân sách
`reserve = giá(input ước lượng) + giá(max_output_tokens)` của ứng viên đắt nhất được phép. Trần cứng cần max_output_tokens; thiếu thì gateway đặt trần. Nhiều attempt: phải còn giữ chỗ cho attempt mới, kể cả attempt trước có thể đã bị tính tiền. Ước lượng token có thể thấp, nên công bố biên sai số.

### Circuit breaker
Theo provider × model. Cửa sổ 30 giây, tối thiểu 20 mẫu, mở khi lỗi ≥50%; nghỉ 10 giây rồi 3 lần thử. Lỗi 400 của client không tính. Đây là giá trị khởi đầu, chỉnh bằng mô phỏng.

### Định tuyến
1. Lọc cứng: quyền, lớp dữ liệu, tính năng, context, giá, ngân sách, breaker.
2. Với mỗi ứng viên: ước lượng chất lượng, chi phí, trễ.
3. Chọn rẻ nhất có cận dưới chất lượng ≥ ngưỡng lớp việc.
4. Không ai đạt: dùng model mặc định nếu vẫn qua lọc cứng; không thì từ chối.
5. Ghi phiên bản đặc trưng, điểm, propensity nếu có khám phá.

### Cổng không thua kém
Đặt trước: metric chính, biên δ, α, power, đơn vị lấy mẫu, số phép so. Dùng chênh lệch ghép cặp và bootstrap theo nhóm. Qua khi cận dưới của (mới − mốc) > −δ **và** chi phí giảm đạt mức đặt trước **và** guardrail theo từng nhóm không vi phạm. Mỗi lần mở tập khoá đều ghi nhật ký; mở quá số lần định trước thì phải tạo tập mới.

### Semantic cache
Mặc định tắt. Chỉ bật cho loại việc ổn định, cùng tenant, model, system prompt, policy. Bỏ qua khi có tool, thời gian thực, dữ liệu cá nhân; so khớp số, phủ định, thực thể trước khi nhận.

### PII streaming
Giữ cửa sổ cuối đủ dài cho mẫu dài nhất; chỉ phát phần chắc chắn an toàn. Ánh xạ token chỉ sống trong request, không vào log. Đo độ trễ thêm và recall khi cắt ở mọi vị trí.

## 6. Policy mẫu

```yaml
version: 12
default: strong-a
classes:
  simple: {min_quality: 0.80, max_p95_ms: 2500}
  critical: {allow: [strong-a], cascade: false}
constraints:
  personal: {allow_tags: [local]}
fallback:
  on: [rate_limited, unavailable, timeout_before_content]
  max_attempts: 2
rollout: {stages: [1, 5, 25, 100], hold_minutes: 60}
```

Kiểm tĩnh: model tồn tại, default qua được ràng buộc ở mọi lớp hoặc từ chối rõ ràng, không vòng fallback, phần trăm tăng dần, có giá.

## 7. Ma trận chaos

| Sự cố | Kỳ vọng |
|---|---|
| 429 có Retry-After | Tôn trọng nếu còn deadline |
| Treo trước header | Timeout, fallback |
| Đứt sau 1 token | Báo lỗi trong stream, quyết toán Partial |
| JSON hỏng | Lỗi chuẩn, không rò thân phản hồi |
| 200 rỗng | Coi là lỗi chất lượng giao thức |
| Redis chết | Theo ARCHITECTURE |
| Postgres chết | Dừng nhận request cần sổ cái cứng |
| Đĩa outbox đầy | Dừng nhận trước khi mất sự kiện tiền |
| Đồng hồ lệch | Deadline dùng monotonic; limiter dùng giờ Redis |
| SIGTERM | Ngừng nhận, drain có hạn, báo Partial |

## 8. Mối đe doạ

| Tài sản | Tấn công | Kiểm soát | Test |
|---|---|---|---|
| Key provider | Lộ qua log, lỗi | Secret store, lọc log | Canary secret |
| Mạng nội bộ | SSRF qua base_url | Chỉ admin khai báo, allowlist, kiểm IP sau DNS và redirect | Bộ URL xấu |
| Dữ liệu tenant | Nhiễm cache | Khoá theo tenant | Đối kháng |
| Tiền | Prompt dài, nhiều key | Trần tenant và giữ chỗ | Song song |
| Policy | Tự duyệt | Bốn mắt ở server | E2E |
| Judge, agent | Injection trong trace | Dữ liệu không tin cậy, công cụ chỉ đọc | Hồi quy |
| Dashboard | XSS từ output | Escape, CSP | Payload |

## 9. Đánh giá
- **Tải:** open-loop; 50/100/200/400 RPS; stream ngắn/dài; client chậm; TTFT, TPOT, goodput, RAM.
- **Router:** chi phí tổng kể cả attempt hỏng, chất lượng theo nhóm, regret, ECE, Pareto, trễ quyết định.
- **Judge:** kappa với người, thiên lệch vị trí, độ dài, họ model.
- **PII:** precision/recall từng loại, rò theo ký tự, trễ.
- **Cache:** tiết kiệm ròng, trả sai, hit theo loại việc.

## 10. Runbook tối thiểu

| Dấu hiệu | Kiểm trước | Cầm máu | Chữa |
|---|---|---|---|
| p99 tăng | Trace theo chặng | Giảm tải nhập | Tìm nghẽn |
| Chi phí vọt | Tenant, model, retry | Khoá trần | Đối soát |
| Chất lượng tụt | Canary, policy mới | Rollback | Đánh giá lại |
| Nghi lộ PII | Loại log, provider | Chặn ra ngoài | Xoá, báo cáo, vá |
| Outbox tăng | Worker, Postgres | Dừng nhận theo trần | Replay idempotent |

## 11. Chấm điểm cuối quý (100)
Độ tin cậy 25 · đúng tiền 20 · phương pháp đánh giá 20 · bảo mật 15 · giải thích miệng 15 · tài liệu 5. Dưới 70 hoặc có lỗi cao về tiền/bảo mật: chưa qua.
