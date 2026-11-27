# Ma trận tính năng

Mỗi ô được kiểm bằng `tests/test_providers.py`; model thiếu tính năng bị lọc trước khi gọi (`Model.caps`), không âm thầm bỏ tham số.

| Tính năng | OpenAI-compatible | Ollama native | Anthropic Messages | mini-inference-engine (`mini_engine`) |
|---|---|---|---|---|
| Kiểm bằng | hợp đồng + provider giả qua socket | hợp đồng + Ollama thật (`bench.ollama_check`) | **chỉ hợp đồng, CHƯA chạy với dịch vụ thật** |hợp đồng (`tests/test_mini_engine.py`) + engine thật (`bench.gameday_mini_engine`) |
| Stream, usage | có | có (NDJSON) | có |có (SSE, `include_usage`) |
| Tool call | delta nguyên dạng | trả nguyên khối, gateway tự đặt id | input_json_delta → delta |**không** → lọc bỏ |
| `tool_choice` khác auto/none | có | **không** → lọc bỏ | có |**không** → lọc bỏ |
| `json_object` | có | `format: json` | **không** |**không** → lọc bỏ |
| `json_schema` | có | `format: <schema>` | **không** |**không** → lọc bỏ |
| temperature, top_p, stop | có | có | có |có |
| seed | có | có | **không** |có |
| Cached token | prompt_tokens_details | prompt_eval_cached_count | cache_read_input_tokens (cộng vào input) |không báo (0) |
| `n`, logprobs, ảnh | 400 | 400 | 400 |400 |

Khác biệt cần nhớ: Ollama không phân biệt `stop` và tool call (gateway suy ra từ việc có tool call); Anthropic báo token cache tách khỏi input nên gateway cộng lại. Gateway không tự kiểm JSON trả về có hợp schema hay không.

mini-inference-engine (AIP-03, repo bên cạnh) trả **400 cho mọi trường lạ**, nên adapter từ chối trước (`unsupported`, không gửi) mọi tham số ngoài temperature/top_p/seed/stop — để router chuyển sang model có tính năng thay vì nhận 400 ("rejected", không fallback).
