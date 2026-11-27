# Trạng thái theo tuần (1–52)

“Xong” = đã chạy lệnh ở cột bằng chứng và đạt nghiệm thu trong Q1/Q2. Chưa commit, chưa tag. Tải máy ghi cạnh số đo Q3/Q4: lúc gán nhãn load 2,7–10, swap ≈ 0; lúc đo inference/DR load 1,4–3,7, swap 2,6 GB, một agent khác chạy song song.

| Tuần | Trạng thái | Bằng chứng | Còn thiếu |
|---|---|---|---|
| 1 | Một phần | docs/requirements.md | Hồ sơ là giả định, phỏng vấn người dùng NOT DONE (docs/templates) |
| 2 | Xong | fakeprovider/, `pytest tests/test_fakeprovider.py` | |
| 3 | Xong | `python -m bench.disconnects --conc 16` → disconnects.json: 10.000 lần, 3→3 task, 14→15 fd, 0 giữ chỗ | RSS 83→103 MB trong một tiến trình chung với client; chưa chứng minh là phẳng |
| 4 | Xong | `pytest tests/test_stream.py`, test_stuck_client…, test_runaway… | |
| 5 | Một phần | `pytest tests/test_providers.py` | Provider thứ hai (Anthropic) chỉ contract test, CHƯA kiểm với dịch vụ thật |
| 6 | Xong (Ollama thật) | `python -m bench.ollama_check` → ollama.json; docs/CAPABILITIES.md | Gateway không tự kiểm JSON theo schema; qwen2.5:7b chưa chạy |
| 7 | Xong | `pytest tests/test_auth.py` | |
| 8 | Xong | `pytest tests/test_pricing.py`, `python -m bench.token_calibration` | Đối soát với usage Ollama/giả, không có hoá đơn thật |
| 9 | Xong | `pytest tests/test_reliability.py` | Trần theo từng tiến trình, không chung giữa các tiến trình |
| 10 | Xong | `pytest tests/test_reliability.py`, `python -m bench.gameday` (mixed_model_answers = 0) | |
| 11 | Xong | `pytest tests/test_idempotency.py tests/test_crash.py` | |
| 12 | Xong | `pytest tests/test_crash.py` | Chưa thử mất điện thật (chỉ SIGKILL); compact chưa có lịch chạy tự động |
| 13 | Một phần | docs/BASELINE.md, baseline_w*.json | 200 RPS/20 ms chỉ ở mức biên, đo trên máy nhiễu; phỏng vấn thử và demo NOT DONE; chưa tag v0.1 |
| 14 | Xong | `pytest tests/test_limits.py` (Redis thật, 4 tiến trình) | Sliding window có code và test, chưa nối vào request |
| 15 | Xong | `python -m bench.kill_holds` → 10.000 tiến trình con, 7.821 bị SIGKILL, 3.365 giữ chỗ quét sạch, lệch 0 | Quota token trong Redis khi bị kill: dựa vào hết hạn cửa sổ |
| 16 | Xong | `pytest tests/test_ledger.py` | SQLite thay Postgres (ADR-005) |
| 17 | Một phần | `python -m bench.overload`, `tests/test_scheduler.py` | Nghẽn ở provider: tenant yên 0 lỗi, p95 115→553 ms (kế hoạch không định biên trước nên không gọi là đạt); nghẽn CPU gateway: 71–97% |
| 18 | Xong | `python -m bench.overload`: goodput 71,9 → 74,5 RPS ở 2× (không kiểm soát: 6,5) | Một lần chạy, một máy |
| 19 | Một phần | `pytest tests/test_telemetry.py` (bộ xuất in-memory) | Gửi tới Jaeger thật: lần thử `bench/trace_check.py` lỗi 404 khi truy vấn API, CHƯA xác minh |
| 20 | Xong | `promtool test rules slo/rules_test.yml` (container): SUCCESS, 7 kịch bản | Chưa chạy Prometheus/Alertmanager thật |
| 21 | Một phần, kết quả ÂM | `python -m bench.pii.run test` → pii.json | Dữ liệu TỔNG HỢP. NAME recall 0,760 [0,60–0,91], ADDRESS 0,933 < 0,95; precision 0,761 và 0,525. 8 loại luật 1,000 nhưng mẫu cùng tác giả |
| 22 | Xong | `pytest tests/test_pii.py` | Phần model tự sinh chỉ che bằng luật; đối số tool call do model sinh không che |
| 23 | Xong | `pytest tests/test_cache.py` (Redis thật) | Single-flight theo tiến trình |
| 24 | Xong theo nhánh “hoặc tắt”, kết quả ÂM | `python -m bench.semantic.run locked` → semantic.json | Trả sai faq 60%, howto 80% (5 hit mỗi lớp), fact 0/4. TẮT, không nối vào request; tập nhỏ, tổng hợp |
| 25 | Một phần | docs/PERF.md, k6.json, soak_40m.json, soak_15m.json, flame.svg | Soak 24 giờ NOT DONE (dài nhất: 40 phút); RSS+swap +9,8 MB/giờ trong 15 phút, chưa kết luận |
| 26 | Một phần | docs/incidents/gameday.md | Người khác chọn lỗi NOT DONE (docs/templates/ngay-su-co.md); chưa tag v0.2 |

## Quý 3–4

Dữ liệu đánh giá router: **do tác giả viết** (docs/data-card.md), nhãn từ Ollama cục bộ, giá bịa.

| Tuần | Trạng thái | Bằng chứng | Còn thiếu |
|---|---|---|---|
| 27 | Một phần | docs/data-card.md | Kiểm toán RouterBench và giấy phép NOT DONE; dữ liệu tự viết thay thế |
| 28 | Xong | `python -m eval.splits` → splits.json, splits_report.json (trùng gần max 0,167); `open_locked` ghi nhật ký | |
| 29 | Xong | `python -m eval.route dev` → route_dev.json (rẻ, mạnh, ngẫu nhiên, oracle, Pareto, regret, bootstrap theo họ) | Chỉ 2 model, 160 câu |
| 30 | Một phần | `python -m eval.judge` → judge.json: 16 cặp, nhất quán khi đảo 81%, chọn vị trí 1 15/32, κ với check tự động 0,60 | κ với người NOT DONE (không có người chấm); judge cùng họ thí sinh |
| 31 | Xong | route_dev.json `ablation_train`, gateway/router (đặc trưng chỉ từ prompt) | |
| 32 | Một phần | logistic tự viết, ECE train 0,0 / valid 0,05, quyết định 10,5 µs | Embedding, LightGBM NOT DONE |
| 33 | Xong, kết quả ÂM | cascade trong route_*.json, tính cả lần gọi bị bỏ: valid tốn 1,24× “luôn mạnh”, độ chính xác 0,50 | Tín hiệu “trả lời dài” sai với qwen3 (nó suy luận dài khi đúng) |
| 34 | Xong | engine.pool + `GET /admin/v1/requests/{id}/explain`, tests/test_policy.py | |
| 35 | Xong | gateway/policy, tests/test_policy.py (13 policy sai bị từ chối, chữ ký, bốn mắt) | Di trú phiên bản NOT DONE |
| 36 | Một phần | experiments/, tests/test_experiments.py: A/A FPR 5,05%, nhìn 10 lần 19,9%, SRM | Shadow có trần tiền và canary 1/5/25% thật NOT DONE (chỉ kiểm tĩnh các bậc) |
| 37 | Xong (kết quả âm) | eval/prereg.json, eval/gate.py, tests/test_gate.py; tập khoá mở 1 lần (locked_access.jsonl) | Locked: logistic không thua kém “luôn mạnh” (chênh 0,0, CI [0;0], 4 cụm), rẻ hơn 33%; nhưng “luôn rẻ” tốt hơn (0,50 so với 0,475, 0,43× chi phí) |
| 38 | Xong | eval/ope.py, labs/sim_results.json: ε=0,2 sai lệch < 0,003; logger tất định: IPS lệch −0,267 | Chỉ mô phỏng |
| 39 | Một phần | gateway/drift.py, test_five_injected_changes… (5/5 phát hiện, 0 báo nhầm trên dữ liệu yên) | Chưa chạy canary định kỳ với Ollama; chưa tag v0.3 |
| 40 | Xong | `python -m labs.inference` → labs/inference.json (KV dự đoán 576 MiB; chênh đo 722 MiB) | |
| 41 | Xong (mô phỏng) | labs/batching.py: khớp công thức; ở 1,5 req/s p99 19,5 → 10,3 s, TTFT p99 12,4 → 0,09 s | Không có server thật |
| 42 | NOT RUN | — | Cần GPU thuê/vLLM; cấm cloud, GTX 1650 4 GB không đủ |
| 43 | NOT RUN | — | Như trên; chỉ có một bản lượng tử cục bộ |
| 44 | Xong (mô phỏng, kết quả trái kỳ vọng) | labs/sim_results.json: p99 RR 214, least-work 179, affinity 344, affinity có trần 220 ms | Affinity có trần vẫn để một replica 40% tải |
| 45 | Xong | docs/THREAT_MODEL.md | |
| 46 | Một phần | security/report.md, `python -m security.redteam`: model lộ 9/12; qua gateway + deny_output 0 nguyên văn, 1 biến đổi | BIPIA, garak NOT RUN |
| 47 | Xong | agent/, tests/test_agent.py, `python -m agent.run_demo` (Ollama thật: số khớp, model không chọn đề xuất) | |
| 48 | Một phần | ui/, /ui với CSP; 5 vai trò E2E ở mức API (test_role_matrix_for_policies); rollback < 1 s | Chưa chạy UI trong trình duyệt; diff Pareto chưa có |
| 49 | Một phần | gateway/finops.py, tests/test_finops.py (khớp sổ cái, độ lệch có tên) | Không có hoá đơn thật để đối soát |
| 50 | Một phần | `python -m infra.dr_drill` → infra/dr_drill.json | Cloud/IaC/multi-host NOT RUN; diễn tập chỉ 10 request và DB 0,13 MB |
| 51 | Một phần | docs/QUICKSTART.md, docs/case-study.md | Người lạ tích hợp ≤ 30 phút NOT DONE |
| 52 | Một phần | Tập khoá mở đúng 1 lần | Đánh giá độc lập, phỏng vấn thử 60 phút, tag v1.0 NOT DONE |

**Cổng Q3/Q4:** người phản biện/người ngoài tích hợp: NOT DONE (docs/templates/danh-gia-doc-lap.md, nguoi-la-thu.md).

**Cổng Q1/Q2:** phần tự động đã chạy (`test_sigterm_and_sigkill_mid_stream`, `test_redis_dies_under_load`, gameday 7). Phần giải thích miệng trước người khác: NOT DONE.

**Nhật ký mở tập khoá:** bench/pii/open_log.jsonl (1 lần test, 1 lần ollama), bench/semantic/open_log.jsonl (1 lần).
**So sánh LLM (tuần 21):** 84 câu khoá, qwen3:4b: NAME recall 0,909, precision 0,660, ADDRESS 1,0 (n=9); p50 0,70 s mỗi câu. Perceptron cùng câu: 0,849 / 0,795, ADDRESS 0,778; khoảng 0,2 ms. n nhỏ, không kết luận hơn kém.

## Tích hợp AIP-03 (mini-inference-engine, 2026-11-27)
| Việc | Trạng thái | Bằng chứng | Ghi chú |
|---|---|---|---|
| Adapter `mini_engine` | Xong | `gateway/providers/mini_engine.py`, `uv run pytest tests/test_mini_engine.py` (13 passed + 1 live, chạy với `MINI_ENGINE_URL`) | Từ chối trước tham số engine không hỗ trợ |
| Fallback khi engine 429/503/chết trước byte đầu | Xong | `uv run python -m bench.gameday_mini_engine` → bench/results/gameday_mini_engine.json: quá tải 40 request vào hàng đợi 2 → 3 engine + 37 fallback (rate_limited), 40/40 ok | Engine thật trên GTX 1650, fallback = fakeprovider qua socket |
| Engine bị SIGKILL giữa stream | Xong | cùng file: 2/2 stream đã có nội dung → `stream_interrupted` (không lặng lẽ đổi model); 15 request sau → fallback (transport) | Breaker không mở sau 17 lỗi: cần ≥ 20 sự kiện trong cửa sổ 30 s (`min_calls`) — đúng thiết kế; ở lượt chạy trước có thêm 4 rate_limited thì mở |
| `test_idempotency.py::test_scope_is_per_tenant_and_content_is_encrypted` | **Chập chờn (có sẵn)** | lỗi 2 lần liên tiếp (cả khi stash thay đổi tích hợp: blob None ở `crypto.py:29`), sau đó qua (342 passed, 31 skipped) | Không liên quan adapter; chưa tìm nguyên nhân (nghi phụ thuộc thời gian/thứ tự) |

## Giới hạn đã biết
- Breaker, retry/fallback budget, DRR, giới hạn thích nghi, single-flight là của từng tiến trình.
- httpcore ghim 1.0.9, vá rò pool qua thuộc tính riêng.
- Số điện thoại/CCCD bị cắt bởi xuống dòng hoặc dấu phẩy không được ghép lại.
- Semantic guard hash đóng băng: sửa `gateway/cache/semantic.py` hoặc `rules.py` thì phải làm tập khoá mới.
