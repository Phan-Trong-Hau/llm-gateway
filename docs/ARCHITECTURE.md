# Kiến trúc mục tiêu: LLM Gateway

```mermaid
flowchart TB
  APP[Ứng dụng] --> GW
  subgraph GW[Data plane]
    A[Xác thực] --> L[Quota, giữ chỗ] --> P[Che PII] --> C[Cache] --> R[Router] --> X[Thực thi, fallback]
  end
  X --> M1[Ollama/vLLM] & M2[API rẻ] & M3[API mạnh]
  GW --> OB[Outbox] --> EV[Trace, sổ cái]
  subgraph CP[Control plane]
    POL[Policy store] --> REG[Cổng đánh giá] --> HU[Người duyệt]
    AG[Agent đề xuất] --> REG
    UI[Dashboard]
  end
  EV --> AG
  HU -- snapshot đã ký --> R
```

**Nguyên tắc:** control plane hỏng thì data plane vẫn chạy với policy gần nhất đã xác minh, trong thời hạn cho phép.

## Khi phụ thuộc hỏng

| Phụ thuộc | Hành vi | Vì sao |
|---|---|---|
| Redis, rate limit | Dùng hạn mức cục bộ chặt hơn | Vẫn phục vụ, không thả nổi |
| Sổ ngân sách | Fail closed với tenant có trần cứng | Không tiêu vượt |
| Cache | Bỏ qua | Chỉ là tối ưu |
| Bộ che PII | Chặn gọi ra ngoài; cho phép model nội bộ nếu policy cho | Không rò dữ liệu |
| Router | Dùng route mặc định an toàn | Không làm chết request |
| Policy store | Dùng snapshot đã ký | Tách mặt phẳng |
| Kho trace | Đệm outbox có trần, rồi bỏ trace chi tiết; không bỏ sự kiện tính tiền | Ưu tiên đúng tiền |

## Vòng đời request
Nhận request_id, deadline → xác thực → kiểm tra tính năng → ước lượng token, giữ chỗ → che PII → cache theo tenant, model, tham số, phiên bản policy → lọc model theo ràng buộc → chọn → gọi trong deadline → stream → khôi phục PII nếu được phép → quyết toán → ghi sự kiện.

## Mô hình dữ liệu
`tenant, app, virtual_key, role_binding, provider, model, model_capability, price_version, policy, policy_version, approval, request_event, attempt, ledger_account, ledger_entry, budget, evaluation_run, dataset_version, experiment, incident, audit_event`

## Bất biến
1. Key provider không rời gateway, không vào log.
2. Mỗi attempt có sự kiện; mỗi bút toán sổ cái cân bằng.
3. Cache key luôn có tenant và phiên bản.
4. Thiếu giá hiển thị “chưa định giá”; tenant trần cứng không được dùng model chưa định giá.
5. Policy production phải qua cổng và người duyệt khác người tạo. Khi chỉ có một người, dùng hai tài khoản và ghi rõ là mô phỏng.
6. Nội dung prompt không lưu mặc định; chỉ lưu metadata.

## Phát hành policy
Nháp → kiểm tra tĩnh → offline → held-out → duyệt → shadow → canary 1%, 5%, 25% → 100%. Tự rollback khi SLO hoặc guardrail vi phạm; ngưỡng đặt trước.

## ADR cần viết
001 Tự viết và LiteLLM · 002 Chuẩn API · 003 Streaming và fallback · 004 Rate limit · 005 Sổ cái · 006 Outbox · 007 PII · 008 Semantic cache · 009 Router · 010 Cổng thống kê · 011 Policy DSL · 012 Inference · 013 Lưu prompt · 014 Triển khai
