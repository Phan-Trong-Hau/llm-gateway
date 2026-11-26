# Quickstart (tuần 51)
1. `uv sync && sudo docker compose up -d redis`
2. `.env` theo `.env.example`, nạp vào shell, `uv run python -m gateway.cli demo` (in khoá).
3. `uv run python -m gateway.server.main`
4. Dùng SDK OpenAI bình thường, chỉ đổi base_url:
```python
from openai import OpenAI
c = OpenAI(base_url="http://127.0.0.1:9200/v1", api_key=KEY)
print(c.chat.completions.create(model="auto", messages=[{"role": "user", "content": "Chào"}]).choices[0].message.content)
```
Header tuỳ chọn: `X-Task-Class` (lớp trong policy), `X-Data-Class: personal`, `Idempotency-Key`. Xem lý do định tuyến: `GET /admin/v1/requests/{id}/explain`.
Thời gian tích hợp của người lạ: **chưa đo** (cần người thử, NOT DONE; mẫu `templates/nguoi-la-thu.md`).
