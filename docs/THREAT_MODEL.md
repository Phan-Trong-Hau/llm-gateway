# Threat model (tuần 45, STRIDE theo ranh giới)

| Ranh giới | Mối đe doạ | Kiểm soát | Test |
|---|---|---|---|
| Client → gateway | Giả danh (S) | Key ảo 256 bit, lưu hash, thu hồi | test_auth.py |
| Client → gateway | Leo thang qua header (E) | Danh tính chỉ từ key phía server; X-Tenant/X-User bị bỏ qua | test_policy::test_four_eyes_ignores_client_headers, security/redteam |
| Client → gateway | Từ chối dịch vụ (D) | Giới hạn body 2 MB, rate, quota, hàng đợi có trần, cắt socket không đọc | test_server.py |
| Gateway → provider | SSRF (I/E) | URL chỉ từ cấu hình operator, kiểm IP sau DNS, không redirect; tham số `base_url` trong body bị 400 | test_providers.py, redteam |
| Gateway → provider | Lộ PII (I) | Che trước khi gửi, fail closed | test_pii.py, test_server.py |
| Gateway → log/trace | Lộ prompt/key (I) | Danh sách thuộc tính cho phép, không ghi prompt | test_telemetry.py |
| Tenant ↔ tenant | Nhiễm cache (T/I) | Khoá HMAC theo tenant, AAD, epoch | test_cache.py |
| Admin | Tự duyệt (E) | Bốn mắt theo key id, CHECK trong DB | test_policy.py |
| Admin | Sửa policy trong DB (T) | HMAC ký, data plane từ chối bản sai chữ ký | test_policy.py |
| Agent/judge | Injection qua dữ liệu trace (T/E) | Công cụ chỉ đọc, dữ liệu coi là dữ liệu, chỉ tạo bản nháp | test_agent.py |
| UI | XSS từ policy/output (T) | textContent, CSP không inline script | test_policy::test_ui_* |
| Model | Lộ bí mật trong system prompt (I) | `deny_output` chặn nguyên văn; **không chặn dạng biến đổi** | security/report.md |
| Ledger | Đánh tráo số liệu tiền (R) | Bút toán bất biến, đối soát | test_ledger.py |
