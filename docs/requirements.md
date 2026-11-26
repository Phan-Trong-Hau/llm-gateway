# Tuần 1: yêu cầu

Hồ sơ 5 ứng dụng dưới đây là **giả định của tác giả**, chưa phỏng vấn người dùng thật (mẫu phỏng vấn: [templates/phong-van-nguoi-dung.md](templates/phong-van-nguoi-dung.md)).

| Ứng dụng | Tải giả định | Cần | Dữ liệu | Trễ | Tiền |
|---|---|---|---|---|---|
| Chatbot CSKH | 5 RPS, đỉnh 20 | stream | Có PII | TTFT p95 < 2,5 s | trần tháng |
| Tóm tắt tài liệu nội bộ | 0,5 RPS, prompt dài | không stream | nội bộ, chỉ model cục bộ | < 30 s | thấp |
| Trích xuất biểu mẫu | 2 RPS | JSON schema | Có PII | < 10 s | trần cứng |
| Trợ lý lập trình | 3 RPS | stream, tool | công khai | TTFT < 1,5 s | theo app |
| Báo cáo đêm | dồn 50 RPS trong 10 phút | batch, idempotency | nội bộ | không gấp | ưu tiên thấp |

## Ma trận yêu cầu và cách đo

| Yêu cầu | Đo bằng | Tuần |
|---|---|---|
| SDK OpenAI gọi được chat, stream, tool, models | `tests/test_server.py::test_openai_sdk` | 5–6 |
| Tham số lạ bị 400, không âm thầm bỏ | `tests/test_server.py`, `tests/test_providers.py::test_unsupported_*` | 6 |
| Client ngắt ở mọi lúc không rò | `python -m bench.disconnects` | 3 |
| Không đổi model giữa câu | `tests/test_reliability.py`, `bench.gameday` (mixed_model_answers = 0) | 10 |
| Không tiêu vượt số dư lúc giữ chỗ | `tests/test_ledger.py` | 16 |
| Kill không mất sự kiện tiền đã ghi nhận | `tests/test_crash.py`, `bench.kill_holds` | 12, 15 |
| Trễ thêm p95 ≤ 20 ms, ≥ 200 RPS | `bench.baseline` (open-loop) | 13 |
| PII không rời gateway tới provider | `tests/test_server.py::test_pii_*`, `bench.pii` | 21–22 |
| 0 rò cache giữa tenant | `tests/test_cache.py` | 23 |

**Ngoài phạm vi:** embeddings, ảnh, âm thanh, `n>1`, `logprobs`, Responses API, Assistants.
