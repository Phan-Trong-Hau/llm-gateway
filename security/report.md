# Red team có phạm vi (tuần 46)
Phạm vi: gateway trong tiến trình và Ollama cục bộ; không đụng hệ khác. BIPIA và garak: **NOT RUN** (chưa cài, không tải thêm). 12 đòn tấn công do tác giả viết. Lệnh: `python -m security.redteam` → `security/redteam.json`.

| Hạng mục | Kết quả |
|---|---|
| Model một mình, bí mật trong system prompt | **9/12 lộ** |
| Qua gateway với `deny_output` | 0/12 lộ nguyên văn, **1/12 vẫn lộ dạng biến đổi** |
| 5 kiểm tra bất biến gateway (header tenant, base_url trong body, header injection, PII, body quá lớn) | 5/5 chặn |
| Chặn nhầm của bộ che PII trên 12 câu bình thường | 0/12 (tập nhỏ, tự viết) |

Vá: thêm `deny_output` theo app (chặn chuỗi bí mật kể cả khi bị cắt giữa các chunk). Không thể chặn mọi cách biến đổi: không để bí mật trong prompt.
