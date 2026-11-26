# ADR-003: streaming và fallback
- Fallback và retry chỉ trước nội dung đầu tiên; tool call delta tính là nội dung. Sau đó: sự kiện lỗi trong stream, không `[DONE]`.
- Một task sở hữu tài nguyên; `Pipe` trần 64 mục và 256 KB; provider gửi quá `max_tokens*32+64K` ký tự thì cắt.
- Chỉ engine retry. Ngân sách retry theo tiến trình: burst 20 + 20% số request.
- **Đo:** 10.000 lần ngắt client ban đầu làm kẹt pool kết nối httpcore (kết nối NEW vô chủ, và `aclose` bị huỷ giữa chừng). Sửa bằng `reap_orphans` và đóng trong task riêng; httpcore ghim 1.0.9 vì dùng thuộc tính riêng. Kết quả sau sửa: `bench/results/disconnects.json`.
- Bộ che PII đầu ra giữ lại tới ranh giới từ, nên TTFT tăng khoảng một token.
