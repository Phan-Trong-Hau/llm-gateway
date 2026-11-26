# LLM Gateway (AIP-01)

Cổng LLM nhiều người thuê, tương thích OpenAI API. Trạng thái: **v0.2, tuần 1–26** (không commit/tag; phiên bản trong `pyproject.toml`). Xem [docs/STATUS.md](docs/STATUS.md) trước: có những tuần chưa xong và kết quả âm.

## Chạy

```bash
uv sync
sudo docker compose up -d redis            # 127.0.0.1:9279
cp .env.example .env                       # điền GATEWAY_MASTER_KEY=$(openssl rand -hex 32)
set -a; . ./.env; set +a
uv run python -m gateway.cli demo          # in khoá ảo một lần duy nhất
uv run python -m gateway.server.main       # 127.0.0.1:9200
curl -N 127.0.0.1:9200/v1/chat/completions -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen3-4b","stream":true,"messages":[{"role":"user","content":"Chào"}]}'
```

`GATEWAY_WORKERS=3` để chạy nhiều tiến trình. Header: `Idempotency-Key`, `X-Request-Deadline-Ms`, `X-Data-Class` (public/internal/personal), `X-Subject-Id`.

## Kiểm và đo

```bash
uv run ruff check && uv run pytest -q
uv run python -m bench.baseline --workers 3   # open-loop
uv run python -m bench.disconnects            # 10.000 lần ngắt
uv run python -m bench.kill_holds             # 10.000 tiến trình con, SIGKILL ngẫu nhiên
uv run python -m bench.gameday                # 10 sự cố tự chọn (cần sudo docker cho Redis)
uv run python -m bench.overload
uv run python -m bench.soak --minutes 40
uv run python -m bench.pii.run test
uv run --group eval python -m bench.semantic.run locked
```

Tài liệu: [kiến trúc đã dựng](docs/ARCHITECTURE-v0.2.md) · [tính năng](docs/CAPABILITIES.md) · [BASELINE](docs/BASELINE.md) · [PERF](docs/PERF.md) · [sự cố](docs/incidents/gameday.md) · [runbook](docs/RUNBOOK.md) · [ADR](docs/adr/).

## Quý 3–4 (tuần 27–52)
Policy (`/admin/v1/policies`, bốn mắt, rollback, `/admin/v1/requests/{id}/explain`), router, cổng không thua kém, OPE, drift, lab inference/batching, threat model, red team, agent chỉ đọc, UI `/ui`, FinOps, diễn tập DR. Nhiều tuần là một phần hoặc NOT RUN; kết quả router là **âm** — xem [docs/STATUS.md](docs/STATUS.md), [case study](docs/case-study.md), [quickstart](docs/QUICKSTART.md).
