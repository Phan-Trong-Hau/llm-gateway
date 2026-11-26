# Ma trận tính năng

Mỗi ô được kiểm bằng `tests/test_providers.py`; model thiếu tính năng bị lọc trước khi gọi (`Model.caps`), không âm thầm bỏ tham số.

| Tính năng | OpenAI-compatible | Ollama native | Anthropic Messages |
|---|---|---|---|
| Kiểm bằng | hợp đồng + provider giả qua socket | hợp đồng + Ollama thật (`bench.ollama_check`) | **chỉ hợp đồng, CHƯA chạy với dịch vụ thật** |
| Stream, usage | có | có (NDJSON) | có |
| Tool call | delta nguyên dạng | trả nguyên khối, gateway tự đặt id | input_json_delta → delta |
| `tool_choice` khác auto/none | có | **không** → lọc bỏ | có |
| `json_object` | có | `format: json` | **không** |
| `json_schema` | có | `format: <schema>` | **không** |
| temperature, top_p, stop | có | có | có |
| seed | có | có | **không** |
| Cached token | prompt_tokens_details | prompt_eval_cached_count | cache_read_input_tokens (cộng vào input) |
| `n`, logprobs, ảnh | 400 | 400 | 400 |

Khác biệt cần nhớ: Ollama không phân biệt `stop` và tool call (gateway suy ra từ việc có tool call); Anthropic báo token cache tách khỏi input nên gateway cộng lại. Gateway không tự kiểm JSON trả về có hợp schema hay không.
