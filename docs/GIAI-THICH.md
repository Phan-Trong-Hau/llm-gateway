# Giải thích dự án: LLM Gateway (AIP-01)

Tài liệu này dành cho người **chưa quen hạ tầng AI nhưng muốn hiểu thật sự**. Mỗi khái niệm được trình bày theo bốn lớp:

1. **Hình dung**: ví dụ đời thường để nắm ý.
2. **Cơ chế kỹ thuật**: hệ thống làm chính xác gì, với tham số nào, ở file nào.
3. **Vì sao không làm cách đơn giản hơn**: cách "ngây thơ" hỏng ở đâu.
4. **Kiểm chứng**: dự án đã đo hoặc thử ra sao.

Trạng thái từng tuần: [STATUS.md](STATUS.md). Đặc tả: [SPEC.md](SPEC.md). Lý do chọn thiết kế: [adr/](adr/). Kiến trúc đã dựng: [ARCHITECTURE-v0.2.md](ARCHITECTURE-v0.2.md).

## Mục lục
1. [Bài toán](#1-bài-toán)
2. [Kiến thức nền cần có](#2-kiến-thức-nền-cần-có)
3. [Kiến trúc và vai trò từng thành phần](#3-kiến-trúc-và-vai-trò-từng-thành-phần)
4. [Vòng đời một request](#4-vòng-đời-một-request)
5. [Streaming, huỷ và fallback](#5-streaming-huỷ-và-fallback)
6. [Chống sự cố: timeout, retry, circuit breaker, quá tải](#6-chống-sự-cố-timeout-retry-circuit-breaker-quá-tải)
7. [Tiền: ước lượng token, giữ chỗ, sổ cái bút toán kép](#7-tiền-ước-lượng-token-giữ-chỗ-sổ-cái-bút-toán-kép)
8. [Rate limit và công bằng giữa các tenant](#8-rate-limit-và-công-bằng-giữa-các-tenant)
9. [Xác thực và idempotency](#9-xác-thực-và-idempotency)
10. [PII: che dữ liệu cá nhân](#10-pii-che-dữ-liệu-cá-nhân)
11. [Cache](#11-cache)
12. [Router và đánh giá thống kê](#12-router-và-đánh-giá-thống-kê)
13. [Policy: soạn, duyệt bốn mắt, phát hành, rollback](#13-policy-soạn-duyệt-bốn-mắt-phát-hành-rollback)
14. [Quan sát và vận hành](#14-quan-sát-và-vận-hành)
15. [Bảo mật và red team](#15-bảo-mật-và-red-team)
16. [Inference: vì sao model chạy chậm hay nhanh](#16-inference-vì-sao-model-chạy-chậm-hay-nhanh)
17. [Kết quả đo và giới hạn](#17-kết-quả-đo-và-giới-hạn)
18. [Bản đồ thư mục và cách chạy](#18-bản-đồ-thư-mục-và-cách-chạy)
19. [Câu hỏi phỏng vấn kèm gợi ý trả lời](#19-câu-hỏi-phỏng-vấn-kèm-gợi-ý-trả-lời)

---

## 1. Bài toán

**Hình dung.** Một công ty có 5 ứng dụng dùng AI: chatbot khách hàng, tóm tắt hợp đồng, trợ lý code, phân loại email, công cụ nội bộ cho HR. Mỗi ứng dụng tự gọi thẳng nhà cung cấp model. Sau vài tháng:

| Vấn đề | Chuyện thật có thể xảy ra |
|---|---|
| **Tiền mất kiểm soát** | Một vòng lặp lỗi gọi model mạnh 200.000 lần trong một đêm; hoá đơn tới cuối tháng mới biết |
| **Phụ thuộc một nhà cung cấp** | Nhà cung cấp trả 503 trong 40 phút, cả 5 ứng dụng chết theo |
| **Rò dữ liệu** | Ứng dụng HR gửi số CCCD, số tài khoản của nhân viên ra API bên ngoài |
| **Key rải rác** | API key nằm trong 5 repo, 3 file `.env`, 1 kênh chat; lộ một chỗ là lộ hết |
| **Dùng sai model** | Câu "cảm ơn bạn" cũng gửi tới model đắt nhất |
| **Không ai biết chuyện gì đã xảy ra** | Không có trace, không biết request nào chậm và vì sao |

**LLM Gateway** là một **lớp trung gian** mà mọi ứng dụng đi qua. Ứng dụng vẫn dùng SDK OpenAI quen thuộc, chỉ đổi `base_url`. Gateway nắm key thật, giữ tiền, che dữ liệu, chọn model, chống sự cố và ghi lại mọi thứ.

---

## 2. Kiến thức nền cần có

### 2.1 Token
Model không đọc chữ mà đọc **token**, những mẩu cắt từ văn bản (BPE). Tiếng Anh trung bình khoảng 4 ký tự một token; tiếng Việt có dấu thường tốn nhiều token hơn. **Giá tính theo token**, chia riêng token vào (prompt) và token ra (câu trả lời); token ra thường đắt hơn nhiều lần. Vì chưa gọi thì chưa biết chính xác số token, gateway phải **ước lượng** (mục 7.1).

### 2.2 Streaming và SSE
Model sinh từng token một. Thay vì chờ 10 giây rồi trả cả đoạn, server gửi dần qua **Server-Sent Events (SSE)**: một kết nối HTTP mở lâu, mỗi sự kiện là một dòng `data: {...}` kết thúc bằng dòng trống, cuối cùng là `data: [DONE]`. Hai chỉ số quan trọng:
- **TTFT** (time to first token): người dùng chờ bao lâu mới thấy chữ đầu tiên.
- **TPOT** (time per output token): tốc độ chữ chảy ra.

**Bẫy.** Một gói mạng (chunk) **không phải** một sự kiện. Một chunk có thể chứa nửa sự kiện, nhiều sự kiện, hay cắt **giữa một ký tự UTF-8** (chữ "ế" chiếm 3 byte). `gateway/stream/__init__.py` có bộ parse tăng dần dùng incremental UTF-8 decoder, xử lý cả CR, LF, CRLF và BOM, kèm trần kích thước mỗi sự kiện 1 MB để không bị làm tràn bộ nhớ.

### 2.3 Multi-tenant
**Tenant** là một khách hàng hay một đội dùng chung gateway. Mỗi tenant có ngân sách, hạn mức, quyền dùng model riêng, và **không được thấy dữ liệu của nhau**, kể cả qua cache.

### 2.4 Deadline và đồng hồ monotonic
Mỗi request có **deadline**: thời điểm sau đó trả lời cũng vô ích. Mọi bước (chờ hàng đợi, retry, fallback) phải nằm trong deadline. Gateway đo bằng `time.monotonic()`, loại đồng hồ chỉ tăng, không nhảy khi ai đó chỉnh giờ hệ thống hay NTP đồng bộ.

### 2.5 Phân vị: p50, p95, p99
"p95 = 20 ms" nghĩa là 95% request nhanh hơn 20 ms. Trung bình che giấu đuôi chậm, mà người dùng lại nhớ những lần chậm. Vì vậy mọi số đo trễ trong dự án đều là phân vị.

### 2.6 Open-loop và closed-loop
- **Closed-loop**: N client, mỗi client gửi request mới khi request cũ xong. Khi server chậm, client tự gửi chậm lại, nên **che giấu** quá tải (*coordinated omission*).
- **Open-loop**: request đến theo lịch cố định (ví dụ 200 req/s) bất kể server nhanh hay chậm, đúng như người dùng thật.

Mọi bài đo tải của dự án đều là open-loop (`bench/`).

---

## 3. Kiến trúc và vai trò từng thành phần

```mermaid
flowchart TB
  APP[Ứng dụng dùng SDK OpenAI] --> GW
  subgraph GW[Data plane: gateway.app + gateway.engine]
    A[Xác thực key ảo] --> V[Kiểm tham số, deadline] --> L[Rate limit Redis] --> S[Hàng đợi công bằng]
    S --> RS[Giữ chỗ tiền] --> P[Che PII] --> C[Cache] --> R[Lọc cứng + Router] --> X[Gọi model, retry, fallback]
  end
  X --> M1[Ollama: qwen3-4b, qwen2.5-7b] & M2[Fake provider] & M3[OpenAI-compatible / Anthropic]
  X --> ST[Quyết toán] --> LED[(Sổ cái SQLite)] --> OB[Outbox] --> EV[Sự kiện, trace, metric]
  subgraph CP[Control plane: gateway.admin]
    POL[Soạn policy] --> EVAL[Cổng đánh giá] --> APR[Người duyệt khác người soạn] --> SIG[Snapshot đã ký HMAC]
    AG[Agent chỉ đọc đề xuất]
    UI[Dashboard /ui]
  end
  SIG --> R
```

**Nguyên tắc hai mặt phẳng.**
- **Data plane** xử lý từng request: phải nhanh, không được chết.
- **Control plane** là nơi con người thay đổi luật. Nếu control plane hỏng, data plane vẫn chạy với **snapshot policy cuối cùng đã ký** hợp lệ.

| Thành phần | Vai trò | Vì sao cần | Nếu nó hỏng |
|---|---|---|---|
| **FastAPI + uvicorn** (`gateway/app.py`) | Server HTTP bất đồng bộ, nhiều tiến trình (`GATEWAY_WORKERS`) | Xử lý hàng nghìn stream đồng thời trên ít luồng | |
| **httpx / httpcore** | Gọi tiếp model, giữ pool kết nối | Tái dùng kết nối TCP/TLS | |
| **Redis** (cổng 9279) | Bộ đếm rate limit, cache, thu hồi key giữa các tiến trình | Ba tiến trình đếm riêng thì vượt hạn mức gấp ba | Dùng hạn mức cục bộ **chặt hơn**; có breaker riêng nên Redis chết chỉ làm chậm một request mỗi chu kỳ nghỉ |
| **SQLite** (`gateway/db.py`) | Sổ cái, key, policy, giá, idempotency, outbox | Cần giao dịch và ràng buộc `CHECK` | Tenant có trần cứng bị **từ chối** (fail closed) |
| **Fake provider** (`fakeprovider/`) | Model giả theo kịch bản: `ttft=30;n=10;itl=5;p_503=0.01` | Thử sự cố có thể lặp lại, không tốn tiền | |
| **Ollama** | Model thật trên máy | Kiểm tích hợp thật | Router loại model đó, fallback |
| **OpenTelemetry, Prometheus rules** (`gateway/telemetry/`, `slo/`) | Trace và metric; luật cảnh báo SLO | Biết request chậm ở chặng nào | Bỏ trace chi tiết, **không bao giờ bỏ sự kiện tiền** |

**Vì sao tự viết mà không dùng LiteLLM?** ADR-001: mục tiêu là **học và chứng minh** các cơ chế (sổ cái, fallback trước nội dung, PII streaming). LiteLLM được dùng làm mốc tham khảo.

**Vì sao SQLite chứ không Postgres?** ADR-005: một máy, một người, và SQLite chạy được trong test mà không cần container. Cái giá là sổ cái **không chia sẻ được giữa nhiều máy**. Chuyển sang Postgres là bước cần làm khi triển khai thật.

---

## 4. Vòng đời một request

Ứng dụng gửi:

```http
POST /v1/chat/completions
Authorization: Bearer gk_live_...
X-Request-Deadline-Ms: 20000
X-Data-Class: personal
Idempotency-Key: 7b1e...

{"model": "auto", "stream": true, "max_tokens": 400,
 "messages": [{"role": "user", "content": "Tóm tắt email của anh Bình, SĐT 0912 345 678"}]}
```

| # | Bước | Chi tiết | Lỗi trả về |
|---|---|---|---|
| 1 | Nhận | Gán `request_id`. Deadline trong khoảng 50 ms đến 300 s, mặc định 60 s. Thân request tối đa 2 MB | 400, 413 |
| 2 | Xác thực | Băm key, tra bảng, lấy tenant, app và cấu hình (mục 9) | 401 |
| 3 | Kiểm tham số | Tham số lạ bị **từ chối**, không bị lặng lẽ bỏ qua. Tính năng (tools, json_schema) phải được model hỗ trợ | 400 |
| 4 | Lớp dữ liệu | `X-Data-Class` chỉ được **siết** (public → internal → personal), không được nới so với cấu hình của app | 400 |
| 5 | Idempotency | Cùng key và cùng nội dung thì trả kết quả cũ; cùng key mà khác nội dung thì 409 | 409 |
| 6 | Rate limit | Token bucket trên Redis (mục 8) | 429 |
| 7 | Hàng đợi | Deficit round robin theo tenant, có trần độ dài | 429/503 |
| 8 | Lọc cứng | Quyền model, lớp dữ liệu (`personal` chỉ được đi model **local**), tính năng, context, đã có giá chưa, breaker, ngân sách | 400/402/503 |
| 9 | Giữ chỗ tiền | Theo ứng viên **đắt nhất** còn lại (mục 7) | 402 |
| 10 | Che PII | `0912 345 678` thành `[PHONE_1]` (mục 10) | Bộ che lỗi thì chặn gọi ra ngoài |
| 11 | Router | Sắp xếp ứng viên (mục 12). Router **không thể thêm lại** model đã bị lọc | |
| 12 | Gọi và stream | Retry, fallback **chỉ trước nội dung** (mục 5) | 503, 504 |
| 13 | Khôi phục PII | Đổi `[PHONE_1]` về số thật nếu policy cho | |
| 14 | Quyết toán | Tiền thật theo usage của nhà cung cấp; trả phần giữ thừa | |
| 15 | Sự kiện | Mỗi **attempt** một bản ghi; sự kiện tiền qua **outbox** | |

Bản giải thích của mỗi request đọc được qua `GET /admin/v1/requests/{id}/explain`: ứng viên nào, bị loại vì lý do gì, router chấm bao nhiêu, giá bao nhiêu.

**Máy trạng thái của request** (mọi request kết thúc ở trạng thái `Settled`):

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

---

## 5. Streaming, huỷ và fallback

File: `gateway/engine.py`, `gateway/stream/`, `gateway/app.py`. Quyết định: ADR-003.

### 5.1 Luật vàng: chỉ fallback trước byte nội dung đầu tiên

**Hình dung.** Bạn đang nghe người A kể chuyện, giữa chừng người B nhảy vào kể tiếp theo cách của B. Câu chuyện thành vô nghĩa, mà bạn không hề biết đã đổi người.

**Cơ chế.**
- Model A lỗi **trước** khi gửi chữ đầu tiên (timeout chờ TTFT, 503, 429, kết nối bị từ chối): gateway thử lại hoặc chuyển sang model B. Client không hề biết.
- Model A lỗi **sau** khi đã gửi chữ: gateway **không** chuyển model mà gửi một **sự kiện lỗi trong stream** và quyết toán ở trạng thái `Partial`. Client biết câu trả lời bị cắt.

**Kiểm chứng.** Trong game day 10 sự cố, chỉ số `mixed_model_answers` (số câu trả lời trộn hai model) **luôn bằng 0**.

### 5.2 Hai loại timeout
- **TTFT timeout** (mặc định 30 s): chờ chữ đầu tiên quá lâu thì coi là lỗi trước nội dung, được phép fallback.
- **Idle timeout** (30 s): đang stream mà ngừng chảy quá lâu thì đóng.

Cả hai đều bị giới hạn bởi deadline còn lại.

### 5.3 Client bỏ đi giữa chừng
**Hình dung.** Khách gọi món rồi bỏ về; nhà bếp phải ngừng nấu và tính tiền phần đã nấu.

**Cơ chế.** Mỗi request có một task `produce` riêng, là **chủ duy nhất** của khoản giữ tiền và chỗ xử lý. Khi client ngắt, task bị huỷ, kết nối tới model được đóng, khoản giữ được quyết toán theo token đã sinh, và chỗ xử lý được trả lại. Một `StreamingResponse` tự viết bảo đảm việc dọn dẹp xảy ra **kể cả khi client bỏ đi trước chunk đầu tiên**, trường hợp mà bản gốc bỏ sót.

**Backpressure.** Model sinh nhanh hơn client đọc thì hàng đợi trung gian có **trần**. Đầy thì ngừng đọc từ model, thay vì dồn vào RAM. Client đọc quá chậm thì bị cắt, để không **giữ chỗ xử lý mãi mãi**. Đây là một trong 6 lỗi thật mà bài đo đã tìm ra.

**Kiểm chứng.** 10.000 lần ngắt kết nối ngẫu nhiên: số task 3 → 3, file descriptor 14 → 15, **0 khoản giữ còn treo**, sổ cái cân.

**Lỗi thật đã sửa.** Pool kết nối của httpcore **rò kết nối khi huỷ** request giữa chừng. Bản vá dùng thuộc tính nội bộ của thư viện, nên httpcore được ghim ở bản 1.0.9.

---

## 6. Chống sự cố: timeout, retry, circuit breaker, quá tải

File: `gateway/reliability/__init__.py`, `gateway/overload/__init__.py`, `gateway/scheduler/__init__.py`.

### 6.1 Retry có kỷ luật
- **Chỉ gateway retry**; adapter của từng nhà cung cấp không bao giờ tự retry. Nếu cả hai tầng cùng retry, số lần gọi bị nhân lên.
- **Backoff full jitter**: chờ một khoảng ngẫu nhiên trong `[0, min(2 s, 0,1 s × 2^lần)]`. Ngẫu nhiên để hàng nghìn client không cùng thử lại một lúc (*thundering herd*).
- **Retry budget** cho toàn tiến trình: số lần thử thêm ≤ 20 + 0,2 × số request. Khi nhà cung cấp chết hẳn, retry không làm tải tăng gấp đôi.
- **`Retry-After`** của lỗi 429 được tôn trọng nếu còn đủ deadline (`sleep_within`).
- Lỗi do chính request (401, 400, địa chỉ bị chặn) **không retry**.
- Fallback sang model khác có **ngân sách riêng**, tách khỏi retry cùng model.

**Lỗi thật đã sửa.** Breaker đang "ấm" cộng với retry budget đã cạn làm **16% request thất bại** dù vẫn còn model dự phòng khoẻ mạnh. Đó là lý do fallback được tách ngân sách.

### 6.2 Circuit breaker
**Hình dung.** Cầu dao điện: chập liên tục thì tự ngắt, để không cháy nhà; sau một lúc thì thử đóng lại.

**Cơ chế.** Mỗi cặp nhà cung cấp × model có một breaker với ba trạng thái:

```mermaid
stateDiagram-v2
  closed --> open: trong 30 s có ≥ 20 lần gọi và ≥ 50% lỗi, hoặc 10 lỗi liên tiếp
  open --> half_open: sau 10 s nghỉ
  half_open --> closed: lần thăm dò thành công
  half_open --> open: lần thăm dò thất bại
```

- **Closed**: gọi bình thường, ghi lại kết quả trong cửa sổ trượt 30 giây.
- **Open**: không gọi model này; router loại nó ngay ở bước lọc cứng, nên request đi thẳng sang model khác thay vì chờ timeout.
- **Half-open**: cho đúng **một** request thăm dò tại một thời điểm.
- Luật "10 lỗi liên tiếp" có để cửa sổ đang toàn thành công không làm **chậm** việc phát hiện một sự cố rõ ràng.
- Lỗi 400 của client **không** được tính, vì đó không phải lỗi của nhà cung cấp. Client tự huỷ cũng không tính (`release()`).

### 6.3 Bulkhead
Mỗi model có trần số lời gọi đang chạy (256). Một nhà cung cấp chậm không thể chiếm hết chỗ xử lý của cả gateway. Tên gọi lấy từ vách ngăn trong thân tàu thuỷ: một khoang thủng không làm chìm cả tàu.

### 6.4 Kiểm soát quá tải thích ứng (AIMD)
**Vấn đề.** Khi vượt sức chứa, mọi request đều chậm, hết deadline, và **không ai nhận được gì** (goodput sụp đổ).

**Cơ chế.** Giới hạn số request đồng thời tự điều chỉnh như TCP:
- Theo dõi TTFT so với **mốc riêng của từng model** (mốc là giá trị nhỏ nhất trong cửa sổ trượt).
- TTFT vượt mốc quá 2 lần thì **giảm nhân** (× 0,9).
- Ổn định thì **tăng cộng**.
- Giới hạn nằm trong khoảng 4 đến 1.024.

**Lỗi thật đã sửa.** Ban đầu bộ giới hạn **học luôn tình trạng quá tải làm mốc bình thường**: mốc trôi dần lên nên không bao giờ cắt. Bản sửa giới hạn tốc độ trôi của mốc (`drift = 1,1`).

**Kiểm chứng.** Ở mức tải gấp đôi sức chứa: **74,5 req/s** hữu ích khi có kiểm soát, so với **6,5 req/s** khi không có.

### 6.5 Hàng đợi công bằng (Deficit Round Robin)
**Hình dung.** Quầy phục vụ chia lượt cho từng khách hàng, mỗi lượt được một "hạn mức" token. Khách gửi 1.000 đơn cùng lúc không chặn được khách chỉ gửi 1 đơn.

**Cơ chế.** Mỗi tenant có hàng đợi riêng và một "deficit" cộng dần theo trọng số. Request có chi phí bằng số token ước lượng. Hàng đợi có trần.

**Lỗi thật đã sửa.** Trước đây một tenant ồn ào có thể **lấp đầy hàng đợi chung** và làm các tenant khác bị đói.

**Kết quả trung thực.** Khi nghẽn ở nhà cung cấp, tenant yên tĩnh có 0 lỗi nhưng p95 tăng từ 115 lên 553 ms, và kế hoạch không đặt trước ngưỡng chấp nhận. Khi **CPU của chính gateway** bão hoà, tenant yên tĩnh chỉ thành công 71–97%.

---

## 7. Tiền: ước lượng token, giữ chỗ, sổ cái bút toán kép

File: `gateway/tokens.py`, `gateway/pricing/`, `gateway/ledger/`, `gateway/events/`. Quyết định: ADR-005, ADR-006.

### 7.1 Ước lượng token trước khi gọi
Phải giữ tiền **trước** khi biết chính xác số token, nên có hai cách ước lượng:
- **`upper_bound`**: số byte UTF-8 cộng 16 token mỗi message (đánh dấu vai trò, khuôn chat) cộng 32 token mỗi request. Với BPE ở mức byte, mỗi token chiếm **ít nhất một byte**, nên đây là **cận trên chắc chắn**. An toàn nhưng giữ tiền quá nhiều.
- **`Calibrated`**: hệ số hiệu chỉnh theo từng model, đo bằng số token thật mà Ollama trả về (`bench/token_calibration.py`). Rẻ hơn nhưng có thể ước lượng thấp, nên sai số được đo và công bố. Trên 50 văn bản giữ riêng: **0 lần ước lượng thấp**, tỉ lệ xấu nhất 1,047.

### 7.2 Giá
- Giá có **hiệu lực theo thời gian** (`valid_from`, `valid_to`), vì giá thay đổi và hoá đơn tháng trước phải tính theo giá tháng trước.
- Đơn vị là **micro-dollar trên mỗi triệu token, số nguyên, làm tròn lên**. **Không dùng float**, vì `0.1 + 0.2 != 0.3`.
- Model chưa có giá hiện là "chưa định giá" và **không được dùng** với tenant có trần ngân sách.

### 7.3 Giữ chỗ (reserve) và quyết toán (settle)
**Hình dung.** Khách sạn giữ trước một khoản trên thẻ khi nhận phòng, trả phòng mới trừ tiền thật và nhả phần thừa.

**Công thức giữ chỗ:**

```
giữ = giá_vào × token_vào_ước_lượng + giá_ra × max_tokens
```

Tính theo **ứng viên đắt nhất** còn lại sau lọc cứng, vì fallback có thể rơi vào model đó. Nếu client không gửi `max_tokens`, gateway tự đặt trần; không có trần thì không thể giữ tiền đủ. Retry phải **giữ chỗ thêm** cho attempt mới, vì attempt trước có thể **đã bị tính tiền** dù thất bại. Chỉ các lỗi chứng tỏ nhà cung cấp chưa làm gì (`rate_limited`, `auth`, `rejected`, …) mới được coi là không tốn tiền.

**Quyết toán:** tính tiền thật theo **usage do nhà cung cấp báo**. Nếu usage vô lý (ví dụ token ra lớn hơn nhiều so với văn bản nhận được) thì tính theo ước lượng thận trọng, ghi `usage_source = estimated` hoặc `unknown`, và đưa vào **hàng đối soát**.

### 7.4 Sổ cái bút toán kép
**Hình dung.** Kế toán không bao giờ "sửa số dư". Mọi thay đổi là một giao dịch gồm các dòng cộng trừ, và **tổng mỗi giao dịch luôn bằng 0**.

Ví dụ một request giữ 1.000 µ$ và thực tế tốn 640 µ$:

| Giao dịch | Tài khoản | Số tiền (µ$) |
|---|---|---|
| `fund:t1` | `avail:acme` | +5.000.000 |
| | `funding` | −5.000.000 |
| `reserve:r42` | `avail:acme` | −1.000 |
| | `hold:acme` | +1.000 |
| `settle:r42` | `hold:acme` | −1.000 |
| | `spent:acme` | +640 |
| | `avail:acme` | +360 |

**Cơ chế** (`gateway/ledger/__init__.py`):
- Hàm `post()` từ chối giao dịch có tổng khác 0 **trước khi** ghi.
- Mã giao dịch có dạng `loại:mã_tham_chiếu` và là duy nhất, nên **quyết toán hai lần là không thể**.
- Số dư = tổng các dòng. Cứ quá 500 dòng mới thì lưu một **snapshot** để rút ngắn phép cộng; snapshot có thể dựng lại từ các dòng, vì các dòng mới là sự thật.

**Vì sao không dùng một cột `balance`?** `UPDATE balance = balance - x` không để lại lịch sử, không biết tiền đi đâu, và lỗi đồng thời làm sai số dư mà không ai phát hiện. Với bút toán kép, chỉ cần một truy vấn `SUM` theo giao dịch là kiểm được tính đúng đắn.

### 7.5 Tiến trình chết giữa chừng
- Mỗi khoản giữ có hạn = **deadline còn lại + 60 giây** (`HOLD_GRACE`). Thêm 60 giây để worker quét không "thu hồi nhầm" khoản của một request vẫn đang sống.
- **Worker quét** tìm các khoản giữ quá hạn và quyết toán thận trọng.

**Kiểm chứng.** 10.000 tiến trình con, **7.821 bị SIGKILL ngẫu nhiên**, 3.365 khoản giữ mồ côi được quét sạch, sổ cái **lệch 0**.

### 7.6 Outbox giao dịch
**Vấn đề.** Ghi sổ cái rồi gửi sự kiện tiền ra ngoài: chết ở giữa thì sự kiện mất. Gửi trước rồi ghi sổ sau: chết ở giữa thì sự kiện tồn tại mà sổ không có.

**Cơ chế.** Sự kiện tiền được ghi vào bảng `outbox` **trong cùng giao dịch SQLite** với thay đổi sổ cái. Một worker đọc outbox và gửi đi, cho phép gửi lặp vì bên nhận khử trùng theo id. Outbox có trần: **đầy thì ngừng nhận request mới** trước khi để mất sự kiện tiền. Trace chi tiết thì được phép bỏ; sự kiện tiền thì không.

### 7.7 Không chặn event loop
SQLite là thư viện **đồng bộ**. Gọi nó trực tiếp trong server async thì mọi request khác đứng chờ. Giải pháp: **một luồng ghi riêng với group commit**, gom nhiều lần ghi vào một giao dịch, còn request chỉ nhận lại một `Future`.

---

## 8. Rate limit và công bằng giữa các tenant

File: `gateway/limits/`. Quyết định: ADR-004.

### 8.1 Token bucket
**Hình dung.** Mỗi tenant có một xô chứa tối đa `burst` thẻ, được thêm `rate` thẻ mỗi giây. Mỗi request lấy một thẻ; hết thẻ thì nhận 429. Xô cho phép **dồn ngắn** (burst) nhưng vẫn giới hạn tốc độ trung bình.

**Cơ chế.** Thuật toán viết bằng **script Lua chạy trong Redis**:
1. Lấy **giờ của Redis** (`redis.call('TIME')`), không lấy giờ của máy gateway, để mọi tiến trình và mọi máy dùng **cùng một đồng hồ**. Đồng hồ máy lệch nhau sẽ cho thêm thẻ.
2. Nạp thẻ theo thời gian đã trôi, rồi trừ, rồi lưu. Toàn bộ là **nguyên tử**, vì Redis chạy script Lua một mạch, không xen request khác.
3. Đặt hạn tự xoá cho khoá để không rác bộ nhớ.

**Hạn mức token mỗi phút (TPM)**: dùng cửa sổ trượt với **giữ chỗ token** (`RESERVE`) và **điều chỉnh khi quyết toán** (`SETTLE`), theo đúng ý tưởng giữ tiền ở mục 7.

### 8.2 Khi Redis chết
- Timeout kết nối Redis 0,1 s, kèm **breaker riêng cho Redis** (nghỉ 2 s): Redis chết chỉ làm chậm một request mỗi chu kỳ thay vì mọi request.
- Chuyển sang **hạn mức cục bộ chặt hơn**, để vẫn phục vụ nhưng không "thả nổi".
- **Lỗi thật đã sửa**: một đợt dồn làm **cạn pool kết nối Redis** bị hiểu nhầm là "Redis chết". Giờ pool chờ kết nối trống tối đa 2 s thay vì báo lỗi ngay.

**Kiểm chứng.** Test với Redis thật và 4 tiến trình cùng tiêu một hạn mức: tổng không vượt.

---

## 9. Xác thực và idempotency

### 9.1 Key ảo (`gateway/auth/`)
- Ứng dụng nhận **key ảo** của gateway; key thật của nhà cung cấp **không bao giờ rời gateway** và không vào log.
- Gateway chỉ lưu **băm** của key và vài ký tự đầu để nhận diện. Bí mật chỉ hiện **một lần** khi tạo. Lộ cơ sở dữ liệu cũng không lộ key.
- **Thu hồi**: có hiệu lực ngay trong tiến trình xử lý lệnh thu hồi. Các tiến trình khác cache thông tin key tối đa **2 giây** (`CACHE_TTL`), so với yêu cầu là 5 giây.
- Vai trò (developer, ai_engineer, admin, finance, security) quyết định ai được gọi model, soạn, duyệt policy, xem ngân sách hay audit.

### 9.2 Idempotency (`gateway/idempotency/`)
**Hình dung.** Bấm "thanh toán" hai lần vì mạng lag mà chỉ bị trừ tiền một lần.

**Cơ chế.** Header `Idempotency-Key` cùng **băm nội dung** request được lưu 24 giờ:
- Cùng khoá, cùng nội dung: trả lại kết quả cũ, **không tính tiền lần hai**.
- Cùng khoá, khác nội dung: **409**, vì đó là lỗi của client.

**Giới hạn trung thực** (ghi ngay trong code): gateway chỉ bảo đảm **gateway tính tiền một lần**. Nếu gateway chết **sau khi đã gọi nhà cung cấp**, không thể biết nhà cung cấp đã tính tiền mấy lần.

---

## 10. PII: che dữ liệu cá nhân

File: `gateway/pii/`, `bench/pii/`. Quyết định: ADR-007.

### 10.1 Phát hiện
**Luật regex** cho 8 loại, viết cho định dạng Việt Nam (`gateway/pii/rules.py`):

| Loại | Ví dụ | Điểm khó |
|---|---|---|
| PHONE | `0912 345 678`, `+84 912...` | Dấu cách, chấm, gạch; đầu số di động và cố định |
| CCCD | `001204012345` | 12 số, 3 số đầu là mã tỉnh (có danh sách hợp lệ) |
| EMAIL | `an.nguyen@abc.vn` | |
| CARD | `4111 1111 1111 1111` | Không bắt đầu ở giữa một số khác |
| TAX | `MST 0101234567-001` | Cần ngữ cảnh "MST" hoặc dạng có hậu tố chi nhánh |
| BANK | `STK 0123456789` | Chỉ bắt khi có ngữ cảnh, vì chuỗi số dài quá phổ biến |
| PASSPORT | `B1234567` | |
| PLATE (biển số) | `29A-123.45` | |

**Tên và địa chỉ** không thể bắt bằng regex, nên dùng một **mô hình gán nhãn chuỗi** nhỏ, gán cho mỗi từ một nhãn `B-NAME`, `I-NAME`, `B-ADDRESS`, … (`gateway/pii/model.py`, trọng số trong `weights.json`).

**Fail closed**: bộ phát hiện ném lỗi thì **không gọi nhà cung cấp bên ngoài**, chỉ được dùng model local nếu policy cho.

### 10.2 Thay thế và khôi phục
- `Vault` (một đối tượng cho **mỗi request**): `0912 345 678` thành `[PHONE_1]`, và ghi nhớ `[PHONE_1]` ↔ số thật. Bảng ánh xạ **không bao giờ vào log hay ổ đĩa**, và bị xoá khi request kết thúc.
- Placeholder có số thứ tự để model vẫn phân biệt được hai số điện thoại khác nhau.
- Nếu người dùng tự gõ chữ `[PHONE_3]` thì bộ đếm nhảy qua để **không trùng**.
- Chuỗi bên trong định nghĩa tool, JSON schema và tham số tool cũng được che.

### 10.3 Khó nhất: PII trong stream
**Vấn đề 1: khôi phục.** Model trả `"Gọi [PHO"` ở chunk này và `"NE_1] nhé"` ở chunk sau. Nếu phát ngay thì client nhận chuỗi vỡ. `Restorer` **chỉ giữ lại phần đuôi `[...` chưa đóng**, phát mọi thứ trước đó, nên trễ thêm rất ít.

**Vấn đề 2: che PII do model tự sinh.** Model có thể tự viết ra một số điện thoại, cắt ở chỗ bất kỳ: `"...0912 34"` + `"5 678..."`. `StreamRedactor` chỉ phát văn bản tới một **khoảng trắng đứng sau một từ không chứa chữ số** (hoặc dấu phẩy, xuống dòng), vì không luật nào có thể khớp vắt qua điểm như vậy. Hệ quả: đoạn văn nhiều số bị giữ lại tới ranh giới từ, chảy ra chậm hơn một chút.

**Kiểm chứng.** Có test cắt văn bản **ở mọi vị trí có thể** và khẳng định kết quả giống hệt khi không cắt.

### 10.4 Kết quả trên tập khoá (1.400 câu tổng hợp)
| Loại | Recall | Nhận xét |
|---|---|---|
| 8 loại theo luật | 1,000 | Lạc quan: **cùng tác giả** viết luật và dữ liệu thử |
| Tên | **0,760** | Dưới mục tiêu 0,95 |
| Địa chỉ | **0,933** | Dưới mục tiêu 0,95 |

**Giới hạn.** Phần PII do model tự sinh chỉ được che bằng luật, chưa dùng mô hình tên và địa chỉ. Tham số tool do model sinh ra chưa được che.

---

## 11. Cache

### 11.1 Exact cache (`gateway/cache/exact.py`)
Cùng tenant, cùng model, cùng tham số, cùng phiên bản policy, cùng nội dung thì trả lại kết quả cũ.
- **Mã hoá** nội dung trong Redis, với khoá mã hoá **dẫn xuất theo tenant** và tenant nằm trong **AAD** (dữ liệu xác thực kèm theo của AES-GCM). Lấy được bản mã của tenant khác cũng không giải mã được, và không thể đánh tráo bản mã giữa các tenant.
- Có TTL. Ghi có điều kiện theo "thế hệ" của tenant: xoá cache một tenant là tăng thế hệ, nên bản ghi cũ không ghi đè được.
- **Single-flight**: 100 request giống hệt đến cùng lúc thì chỉ gọi model một lần, nhưng hiện mới **trong một tiến trình**.

### 11.2 Semantic cache: thử rồi quyết định tắt
**Ý tưởng.** Câu hỏi "na ná" (độ tương đồng embedding cao) thì trả câu trả lời cũ.

**Vì sao nguy hiểm.** "Doanh thu **có** tăng không" và "doanh thu **không** tăng à" rất giống nhau về embedding. "Giá vàng **hôm nay**" thì không bao giờ nên cache. "Hoàn tiền **trong 30 ngày**" khác "**trong 7 ngày**". Code đã có bộ lọc phủ định, từ chỉ thời gian và so khớp số.

**Kết quả trên tập khoá.** Vẫn **trả sai 3/5 lần trúng** (FAQ) và **4/5** (hướng dẫn). Kế hoạch có sẵn nhánh "không đạt thì tắt", nên semantic cache **mặc định tắt và không nối vào request**. Đây là **kết quả âm có giá trị**: trả lời sai một cách tự tin còn tệ hơn trả lời chậm.

---

## 12. Router và đánh giá thống kê

File: `gateway/router/`, `eval/`, `experiments/`. Quyết định: ADR-009, ADR-010.

### 12.1 Ý tưởng
Câu dễ thì dùng model rẻ, câu khó thì dùng model mạnh, để **giảm chi phí mà không giảm chất lượng**. Router chỉ **sắp xếp lại** các model đã qua lọc cứng; nó không bao giờ thêm lại một model đã bị loại vì quyền, dữ liệu cá nhân hay ngân sách.

### 12.2 Các router đã cài
- **cheapest**: luôn chọn rẻ nhất.
- **rules**: luật do người viết, ví dụ `n_digits >= 3` thì coi là khó.
- **logistic**: hồi quy logistic trên **10 đặc trưng chỉ lấy từ prompt** (độ dài, số chữ số, số con số, có dấu ngoặc kép, có phép toán, có danh sách, có chữ "json", hỏi "bao nhiêu", hỏi có/không, tỉ lệ ký tự không ASCII). Mô hình ra `p_hard`, xác suất model rẻ trả lời sai; nếu `p_hard ≥ ngưỡng` thì đưa model mạnh lên đầu. Quyết định mất khoảng 10 µs.
- **cascade**: gọi model rẻ trước, không đạt thì gọi model mạnh. Chi phí **gồm cả lần gọi bị bỏ**.

Chỉ dùng đặc trưng có **trước** khi gọi model. Dùng thông tin chỉ biết sau khi gọi là *leakage* (rò thông tin từ tương lai).

### 12.3 Phương pháp đánh giá (phần quan trọng nhất)
**Dữ liệu.** Câu hỏi có đáp án kiểm được tự động, do tác giả viết. Nhãn "model rẻ hay mạnh trả lời đúng" lấy bằng cách **chạy thật** qwen3:4b (vai "rẻ") và qwen2.5:7b (vai "mạnh") trên Ollama. **Giá là giá giả.**

**Chia tập theo họ câu hỏi.** Các câu cùng khuôn mẫu luôn nằm cùng một tập, nên tập kiểm tra không chứa bản "na ná" của tập huấn luyện. Độ trùng gần lớn nhất giữa các tập là 0,167.

**Tập khoá.** Mỗi lần mở đều được ghi vào `eval/data/locked_access.jsonl`. Tập này chỉ được mở **một lần**, sau khi đã **đăng ký trước** (`eval/prereg.json`).

**Đăng ký trước** gồm metric chính (độ chính xác), biên **δ = 0,03**, **α = 0,05**, mức tiết kiệm tối thiểu **30%**, đơn vị lấy mẫu (họ câu hỏi) và số phép so sánh. Đăng ký trước để **không thể chỉnh ngưỡng sau khi đã thấy kết quả**.

**Cổng không thua kém (non-inferiority).** Router không cần **tốt hơn** model mạnh, chỉ cần **không tệ hơn quá δ** và rẻ hơn đủ nhiều. Cụ thể:
1. Tính chênh lệch **ghép cặp** (cùng câu hỏi, router so với mốc).
2. **Bootstrap theo họ câu hỏi** (lấy mẫu lại cả họ, không lấy từng câu, vì các câu cùng họ tương quan với nhau) để có khoảng tin cậy.
3. Qua cổng khi **cận dưới** của (router − mốc) > −δ, **và** tiết kiệm ≥ 30%, **và** không nhóm nào vi phạm guardrail.

Ngoài ra còn đo **regret** (thua bao nhiêu so với oracle, router biết trước đáp án), **Pareto** (đường chi phí và chất lượng) và **ECE** (xác suất dự đoán có khớp tần suất thật không).

### 12.4 Kết quả: âm
| Cách (tập khoá) | Độ chính xác | Chi phí so với luôn mạnh |
|---|---|---|
| Router logistic | 0,475 | 0,67 |
| Luôn rẻ | **0,500** | **0,43** |
| Cascade | 0,500 | 0,48 |

- Model "mạnh" **kém hơn** model "rẻ": 0,425 so với 0,625 trên tập valid, 0,475 so với 0,500 trên tập khoá.
- **Luôn dùng model rẻ** là điểm duy nhất nằm trên đường Pareto. Router không có ích.
- Trên tập valid, router chỉ tiết kiệm 25%, dưới mức 30%, nên **cổng chặn**.
- Khoảng tin cậy trên tập khoá là [0, 0] vì chỉ có 4 họ câu hỏi. Điều này **đã được ghi trước** là hạn chế: quá ít đơn vị độc lập.

**Vì sao đây vẫn là kết quả tốt cho portfolio.** Hệ thống đánh giá đã làm đúng việc của nó: **ngăn một thay đổi không có lợi** lên production. Nhiều nhóm chỉ báo "router tiết kiệm 40%" mà không đo chất lượng theo cách ghép cặp và có khoảng tin cậy.

### 12.5 Thí nghiệm A/B và lỗi "nhìn trộm"
`experiments/` mô phỏng các thí nghiệm A/A (hai nhánh giống hệt nhau):
- Nhìn kết quả **một lần** ở cuối: tỉ lệ báo "có khác biệt" sai là **5,05%**, đúng bằng α.
- Nhìn **10 lần** và dừng ngay khi thấy có ý nghĩa: tỉ lệ sai lên **19,9%**.

Đây là lý do phải định trước thời điểm đọc kết quả, hoặc dùng phương pháp tuần tự. Ngoài ra có kiểm **SRM** (sample ratio mismatch): chia 50/50 mà thực tế ra 53/47 nghĩa là việc chia nhánh có lỗi.

### 12.6 Off-policy evaluation (OPE)
**Câu hỏi.** Dùng log của router cũ để ước lượng router mới sẽ tốt thế nào, mà không cần chạy thật.

**Cơ chế.** IPS (inverse propensity scoring) đánh trọng số mỗi quan sát theo `1 / xác suất router cũ đã chọn hành động đó`. Điều này chỉ đúng khi router cũ **có khám phá ngẫu nhiên**.

**Mô phỏng.** Với ε = 0,2 (20% chọn ngẫu nhiên), sai lệch nhỏ hơn 0,003. Với router cũ tất định, IPS **lệch −0,267**. Vì vậy router cần ghi lại **propensity**.

### 12.7 Judge và drift
- **LLM-as-judge**: model chấm câu trả lời. Trên 16 cặp, judge giữ nguyên phán quyết ở 81% số cặp khi **đảo thứ tự** hai câu trả lời (có thiên lệch vị trí). Kappa so với bộ kiểm tự động là 0,60. **Chưa đo với người chấm**, nên chưa biết judge có đáng tin không.
- **Drift** (`gateway/drift.py`): PSI (population stability index) và các tín hiệu khác phát hiện khi phân bố prompt hay chất lượng thay đổi. Phát hiện 5/5 thay đổi được chèn, 0 báo nhầm trên dữ liệu yên. Ngưỡng **cố định trước**, không chỉnh theo các thay đổi đã chèn.

---

## 13. Policy: soạn, duyệt bốn mắt, phát hành, rollback

File: `gateway/policy/`, `gateway/admin.py`. Quyết định: ADR-011.

**Policy** là luật định tuyến dạng **dữ liệu JSON, không phải code**:

```json
{"default": "qwen3-4b",
 "classes": {"simple": {"min_quality": 0.8, "max_p95_ms": 2500},
             "critical": {"allow": ["qwen2.5-7b"], "cascade": false}},
 "constraints": {"personal": {"allow_tags": ["local"]}},
 "fallback": {"on": ["rate_limited", "unavailable", "timeout_before_content"], "max_attempts": 2},
 "rollout": {"stages": [1, 5, 25, 100], "hold_minutes": 60},
 "router": {"kind": "logistic", "threshold": 0.5, "weights": {}}}
```

**Kiểm tĩnh trước khi lưu**: chỉ cho các khoá đã biết, model phải tồn tại và có giá, model mặc định phải qua được ràng buộc ở mọi lớp (hoặc từ chối rõ ràng), không có vòng fallback, phần trăm rollout tăng dần. 13 policy sai đều bị từ chối trong test.

**Vòng đời:**

```mermaid
flowchart LR
  D[draft] -->|POST /evaluate: chạy cổng thống kê| E[evaluated]
  E -->|POST /approve: người khác người soạn| A[approved]
  A --> ACT[active: snapshot ký HMAC]
  ACT -->|POST /rollback + lý do| PREV[phiên bản active trước đó]
```

- **Bốn mắt**: người duyệt phải **khác** người soạn. Điều này được ép ở **hai lớp**: code server và **ràng buộc cơ sở dữ liệu** `CHECK (approver IS NULL OR approver <> author)`. Có lỗi trong code thì cơ sở dữ liệu vẫn chặn.
- **Danh tính lấy từ key ở server**. Header như `X-User` bị **bỏ qua**, vì nếu tin header thì ai cũng tự xưng là người khác để tự duyệt.
- **Ký HMAC**: data plane chỉ nạp snapshot có **chữ ký hợp lệ**. Sửa thẳng policy trong cơ sở dữ liệu cũng không có hiệu lực.
- **Rollback** chạy dưới 1 giây và **bắt buộc ghi lý do**.
- Lỗi chỉ trả **mã cố định**, không kèm thông báo exception nội bộ.

**Chưa làm**: shadow và canary 1/5/25% chạy thật; phần trăm rollout hiện mới được **kiểm** chứ chưa được **thực thi**.

---

## 14. Quan sát và vận hành

- **Trace** (OpenTelemetry): mỗi request là một trace, mỗi chặng (xác thực, giữ chỗ, PII, gọi model, quyết toán) là một span. Đã test với bộ xuất trong bộ nhớ; **gửi tới Jaeger thật chưa thành công**.
- **Metric**: histogram độ trễ với các mốc từ 5 ms tới 60 s, chỉ gắn nhãn trong danh sách cho phép, để không bùng nổ số chuỗi metric.
- **SLO và cảnh báo** (`slo/`): luật cảnh báo kiểu **burn rate**, tức tốc độ tiêu "ngân sách lỗi" so với mục tiêu. 7 kịch bản qua `promtool test rules`. Chưa chạy Prometheus hay Alertmanager thật.
- **Runbook** (`docs/RUNBOOK.md`) cho từng dấu hiệu, chia thành kiểm trước, cầm máu và chữa:

| Dấu hiệu | Kiểm trước | Cầm máu | Chữa |
|---|---|---|---|
| p99 tăng | Trace theo chặng | Giảm tải nhận vào | Tìm nghẽn |
| Chi phí vọt | Tenant, model, retry | Khoá trần | Đối soát |
| Chất lượng tụt | Canary, policy mới | Rollback | Đánh giá lại |
| Nghi lộ PII | Loại log, nhà cung cấp | Chặn gọi ra ngoài | Xoá, báo cáo, vá |
| Outbox phình | Worker, cơ sở dữ liệu | Ngừng nhận theo trần | Gửi lại idempotent |

- **Game day** (`docs/incidents/gameday.md`): 10 sự cố do tác giả chọn, ví dụ 503 hàng loạt, treo trước header, đứt sau 1 token, JSON hỏng, 200 rỗng, Redis chết, đồng hồ lệch, SIGTERM. Phát hiện trong 0,2–1 giây, không lần nào trộn hai model trong một câu trả lời.
- **Rolling restart** (`infra/`): drain 0,37 s, khởi động lại 0,77 s, 0 request lỗi. Nhưng chỉ chạy 10 request trên cơ sở dữ liệu 0,13 MB, nên **ít ý nghĩa**.
- **FinOps** (`gateway/finops.py`): báo cáo chi phí khớp sổ cái, mỗi khoản lệch có tên nguyên nhân. Chưa có hoá đơn thật để đối chiếu.
- **Agent chỉ đọc** (`agent/`): đọc sự kiện và **đề xuất** thay đổi policy, nhưng không tự áp dụng được; đề xuất vẫn phải qua cổng và người duyệt. Khi chạy với Ollama thật, agent **tự bác đề xuất của chính nó**, nên chưa có bản nháp nào được tạo.

---

## 15. Bảo mật và red team

Mô hình mối đe doạ đầy đủ: [THREAT_MODEL.md](THREAT_MODEL.md).

| Tài sản | Tấn công | Kiểm soát |
|---|---|---|
| Key nhà cung cấp | Lộ qua log, thông báo lỗi | Không log; lỗi chỉ trả mã cố định; test bằng **canary secret** |
| Mạng nội bộ | **SSRF** qua `base_url` của nhà cung cấp | Chỉ admin khai báo; allowlist; kiểm IP **sau khi phân giải DNS và sau mỗi redirect** (chặn 127.0.0.1, 169.254.169.254, …) |
| Dữ liệu tenant | Nhiễm cache chéo | Khoá cache, khoá mã hoá và AAD đều chứa tenant |
| Tiền | Prompt dài, mở nhiều key | Trần theo tenant, giữ chỗ trước |
| Policy | Tự duyệt | Bốn mắt ở server và ở cơ sở dữ liệu |
| Agent, judge | Injection nằm trong trace | Coi trace là dữ liệu không tin cậy; công cụ chỉ đọc |
| Dashboard | XSS từ câu trả lời của model | Escape đầu ra; **CSP** |

**Red team** (`security/`):
- Gọi model trực tiếp với system prompt chứa bí mật: **lộ 9/12** lần tấn công.
- Qua gateway với danh sách `deny_output` theo app: **0 lần lộ nguyên văn**, kể cả khi bí mật bị cắt qua nhiều chunk. Nhưng **1 lần lộ dưới dạng đã biến đổi** (đánh vần, đảo, mã hoá). Đây là giới hạn cố hữu của lọc đầu ra: **không đặt bí mật vào prompt** mới là cách phòng thủ thật.
- BIPIA và garak (bộ thử injection chuẩn) **chưa chạy**.

---

## 16. Inference: vì sao model chạy chậm hay nhanh

File: `labs/`. Quyết định: ADR-012.

- **Prefill và decode**: đọc prompt (prefill) thì xử lý song song được, nhanh; sinh từng token (decode) thì tuần tự và bị giới hạn bởi **băng thông bộ nhớ**, vì mỗi token phải đọc lại toàn bộ trọng số. Trên GTX 1650 4 GB, với model bị đẩy một phần sang CPU: prefill 124–169 token/s, decode 26–35 ms mỗi token.
- **KV cache**: mỗi token đã xử lý để lại các vector key và value ở mọi lớp. Dung lượng ≈ `2 × số_lớp × số_head_KV × kích_thước_head × số_token × số_byte`. Dự đoán 576 MiB, đo được phần thêm 722 MiB; phần chênh là bộ nhớ đệm khác.
- **Batching** (mô phỏng): gộp nhiều request vào một lượt decode tăng thông lượng. **Continuous batching** cho request mới vào ngay giữa lượt. Ở 1,5 req/s, p99 TTFT giảm từ 12,4 s xuống 0,09 s.
- **Định tuyến theo tải** (mô phỏng): kết quả **trái kỳ vọng**. Ưu tiên gửi cùng prefix về cùng máy (*affinity*) cho p99 tệ hơn (344) so với chia vòng (214) và least-work (179), vì tạo điểm nóng.
- **vLLM trên GPU thuê** (tuần 42–43): **NOT RUN**, vì không thuê cloud và GPU 4 GB không chạy được model hữu ích với vLLM.

---

## 17. Kết quả đo và giới hạn

Máy đo: laptop 15 GB RAM, thường đang swap và chạy cùng tiến trình khác. **Mọi con số hiệu năng chỉ mang tính tham khảo.**

| Hạng mục | Kết quả | Ghi chú |
|---|---|---|
| Độ trễ gateway thêm vào, 200 req/s, 3 tiến trình | p95 **20,3 ms** (mục tiêu ≤ 20 ms) | 16,0 ms ở lần chạy ngắn; 2.209 ms khi máy swap nặng. 1 tiến trình chỉ đạt tới 100 req/s |
| 10.000 lần client ngắt | Không rò task, kết nối hay tiền | |
| 7.821 lần SIGKILL | Sổ cái lệch 0 | Chưa thử mất điện thật |
| Quá tải gấp đôi | 74,5 so với 6,5 req/s hữu ích | Một lần chạy |
| k6, 50–300 req/s | 0 request lỗi | k6 bỏ 45 vòng lặp ở 300 req/s |
| Chạy liên tục | Dài nhất 40 phút | **Chưa chạy 24 giờ**; RSS cộng swap 283 → 287 MB trong 15 phút, quá ngắn để kết luận không rò bộ nhớ |
| Ước lượng token | 0 lần thấp trên 50 văn bản | |
| PII | Tên 0,76, địa chỉ 0,93 | **Trượt** 0,95 |
| Semantic cache | Sai 3/5 và 4/5 | **Tắt** |
| Router | Thua "luôn rẻ" | **Kết quả âm**, cổng đã chặn |
| Ollama thật | Văn bản, stream, tool call, JSON schema đều chạy | |
| 6 lỗi thật tìm được | Đã sửa, mỗi lỗi có test hồi quy | |

**Chưa làm hoặc chưa chạy.**
- **Cần người**: phỏng vấn người dùng, người chấm judge, người lạ tích hợp thử (≤ 30 phút), người khác chọn sự cố, phỏng vấn thử, kiểm định độc lập, tag v1.0.
- **Cần tiền hoặc phần cứng**: vLLM trên GPU thuê, cloud và IaC, gọi Anthropic thật (mới có adapter và contract test).
- **Chưa chạy thật**: Jaeger, Prometheus server, soak 24 giờ, mất điện thật, UI trong trình duyệt, shadow và canary thật.
- **Giới hạn kiến trúc**: SQLite thay Postgres; breaker, retry budget, hàng đợi và giới hạn thích ứng đều **theo từng tiến trình**; single-flight trong một tiến trình.

---

## 18. Bản đồ thư mục và cách chạy

| Thư mục | Nội dung |
|---|---|
| `gateway/app.py` | HTTP API, luồng request, streaming response |
| `gateway/engine.py` | Lọc cứng, giữ chỗ, gọi model, retry, fallback, quyết toán |
| `gateway/providers/` | Adapter Ollama, OpenAI-compatible, Anthropic, mini-inference-engine (AIP-03); chặn SSRF |
| `gateway/stream/` | Bộ parse SSE, hàng đợi có trần |
| `gateway/reliability/`, `overload/`, `scheduler/` | Breaker, retry budget, bulkhead; AIMD; DRR |
| `gateway/ledger/`, `events/`, `pricing/`, `tokens.py`, `finops.py` | Tiền |
| `gateway/limits/` | Rate limit Redis (Lua) và bản cục bộ |
| `gateway/auth/`, `idempotency/`, `crypto.py` | Key ảo, idempotency, mã hoá |
| `gateway/pii/`, `cache/` | PII, exact cache và semantic cache |
| `gateway/router/`, `policy/`, `admin.py`, `drift.py` | Router, policy, control plane, drift |
| `gateway/telemetry/` | Trace và metric |
| `fakeprovider/` | Model giả theo kịch bản |
| `bench/` | Đo tải, ngắt kết nối, kill, soak, PII, cache, game day; kết quả trong `bench/results/` |
| `eval/`, `experiments/`, `labs/` | Router, cổng thống kê, A/B, OPE, inference, batching |
| `security/`, `agent/`, `slo/`, `infra/`, `ui/` | Red team, agent, cảnh báo, diễn tập, dashboard |
| `docs/` | PLAN, SPEC, ARCHITECTURE, ADR 001–014, RUNBOOK, STATUS, tài liệu này |
| `tests/` | Khoảng 360 test |

```bash
uv sync
sudo docker compose up -d redis           # 127.0.0.1:9279
cp .env.example .env                      # điền GATEWAY_MASTER_KEY=$(openssl rand -hex 32)
set -a; . ./.env; set +a
uv run python -m gateway.cli demo         # in key ảo một lần
uv run python -m gateway.server.main      # 127.0.0.1:9200
uv run ruff check && uv run pytest -q
```

Dùng SDK OpenAI, chỉ đổi `base_url`:

```python
from openai import OpenAI
c = OpenAI(base_url="http://127.0.0.1:9200/v1", api_key=KEY)
r = c.chat.completions.create(model="auto", messages=[{"role": "user", "content": "Chào"}])
print(r.choices[0].message.content)
```

Tên model ảo: `auto-cheap`, `auto` và `auto-strong` tương ứng mức chất lượng tối thiểu 0, 0,6 và 0,85.

---

## 19. Câu hỏi phỏng vấn kèm gợi ý trả lời

Hãy tự trả lời trước, rồi mới đọc gợi ý.

1. **Vì sao chỉ fallback trước byte nội dung đầu tiên?**
   *Gợi ý:* Sau khi đã gửi chữ, đổi model sẽ ghép hai câu trả lời khác nhau mà client không biết. Báo lỗi trong stream và quyết toán `Partial` là trung thực hơn.
2. **Vì sao giữ chỗ tiền trước khi gọi, và tính theo ứng viên nào?**
   *Gợi ý:* Sau khi gọi thì tiền đã tiêu. Tính theo ứng viên đắt nhất vì fallback có thể rơi vào đó. Retry cần giữ thêm vì attempt hỏng có thể đã bị tính tiền.
3. **Tiến trình chết khi đang giữ tiền thì sao?**
   *Gợi ý:* Khoản giữ có hạn bằng deadline cộng 60 s, và worker quét thu hồi. Thêm 60 s để không thu hồi nhầm request còn sống. Số liệu: 7.821 lần kill, lệch 0.
4. **Bút toán kép hơn cột `balance` ở đâu?**
   *Gợi ý:* Có lịch sử bất biến, kiểm đúng đắn bằng `SUM = 0`, quyết toán hai lần bị chặn bởi khoá duy nhất, và dựng lại được số dư.
5. **Vì sao rate limit chạy bằng Lua trong Redis và dùng giờ Redis?**
   *Gợi ý:* Tính nguyên tử giữa nhiều tiến trình; một đồng hồ chung; đồng hồ các máy lệch nhau sẽ cho thêm thẻ.
6. **Circuit breaker giải quyết gì? Vì sao không tính lỗi 400?**
   *Gợi ý:* Không chờ timeout khi biết model đang chết, và giảm tải cho model đó hồi phục. Lỗi 400 là lỗi của client, không nói gì về sức khoẻ nhà cung cấp.
7. **Vì sao cần retry budget và jitter?**
   *Gợi ý:* Không có budget thì khi nhà cung cấp chết, retry nhân đôi tải đúng lúc tệ nhất. Không có jitter thì mọi client thử lại cùng một khoảnh khắc.
8. **Goodput là gì, vì sao sụp khi quá tải?**
   *Gợi ý:* Số request hoàn thành trong deadline. Nhận quá nhiều thì tất cả cùng chậm và cùng hết hạn. AIMD cắt bớt từ sớm: 74,5 so với 6,5 req/s.
9. **Che PII trong stream khó ở đâu?**
   *Gợi ý:* PII và placeholder có thể bị cắt ở bất kỳ vị trí nào. Chỉ phát phần chắc chắn an toàn, và test cắt ở mọi vị trí.
10. **Vì sao semantic cache bị tắt?**
    *Gợi ý:* Câu na ná về embedding có thể khác nghĩa (phủ định, thời gian, con số). Trả sai 3/5 và 4/5 lần trúng.
11. **Non-inferiority khác "tốt hơn" thế nào? Vì sao phải đăng ký trước?**
    *Gợi ý:* Chỉ cần không tệ hơn quá δ mà rẻ hơn đủ nhiều. Đăng ký trước để không chỉnh δ hay metric sau khi đã thấy kết quả.
12. **Vì sao bootstrap theo họ câu hỏi chứ không theo từng câu?**
    *Gợi ý:* Các câu cùng họ tương quan với nhau. Lấy mẫu từng câu làm khoảng tin cậy hẹp giả tạo.
13. **Nhìn kết quả A/B nhiều lần thì sai ở đâu?**
    *Gợi ý:* Mỗi lần nhìn là thêm một cơ hội gặp dương tính giả. A/A cho thấy 5% thành 19,9% sau 10 lần nhìn.
14. **Vì sao danh tính người duyệt phải lấy từ key ở server?**
    *Gợi ý:* Header do client kiểm soát, nên ai cũng tự xưng được. Ép thêm bằng `CHECK` trong cơ sở dữ liệu là phòng thủ nhiều lớp.
15. **SSRF qua `base_url` là gì, chặn thế nào?**
    *Gợi ý:* Kẻ tấn công khiến gateway gọi vào mạng nội bộ hoặc metadata của cloud. Kiểm IP sau khi phân giải DNS và sau mỗi redirect, vì tên miền có thể trỏ về 127.0.0.1.
16. **Kết quả router âm thì có giá trị gì?**
    *Gợi ý:* Chứng minh quy trình đánh giá ngăn được một thay đổi không có lợi. Đồng thời nêu rõ giới hạn: dữ liệu nhỏ, tác giả tự viết, giá giả.
