# Data card: dữ liệu định tuyến (tuần 27)
- **Nguồn:** `eval/tasks.py`, **do tác giả viết**, 16 họ × 10 câu, sinh theo seed, đáp án tính được (số học, đếm, sắp xếp, ngày trong tuần, JSON, thủ đô…). Không phải RouterBench: chưa kiểm toán RouterBench và giấy phép của nó (NOT DONE).
- **Nhãn:** một lần chạy, temperature 0, seed 7 trên qwen3:4b-instruct-2507 Q4 (“rẻ”) và qwen2.5:7b Q4 (“mạnh”), Ollama cục bộ, 2026-11-26. 3 dòng đầu chạy với num_ctx 1024, còn lại mặc định. Đúng/sai do hàm kiểm tự động (có thể sai với câu trả lời diễn đạt lạ).
- **Thiên lệch:** tác vụ ngắn, có đáp án duy nhất, thiên về số học; không giống tải thật. Tên model “mạnh” chỉ theo kích thước, đo thì kém hơn. Giá trong đánh giá là giá bịa (tỉ lệ 1:3).
- **Chia:** theo họ (8/4/4), không họ nào ở hai tập; trùng gần cao nhất giữa các tập: Jaccard 5-gram 0,167. Tập khoá: sha256 danh sách id trong `eval/data/splits.json`.
