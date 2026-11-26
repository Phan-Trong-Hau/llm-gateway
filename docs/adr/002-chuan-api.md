# ADR-002: tập con OpenAI chat completions
Pydantic `extra=forbid`; sai tham số là 400 (SPEC), trước đây FastAPI trả 422. Lỗi chỉ có mã cố định, không kèm chi tiết kiểm tra vì chi tiết lặp lại nội dung prompt.
