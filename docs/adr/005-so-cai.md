# ADR-005: sổ cái
- Số nguyên micro-USD, giá micro-USD/triệu token, làm tròn lên mỗi attempt. Bút toán bất biến (trigger), số dư = tổng bút toán; `snapshot` chỉ rút ngắn quét và được đối soát.
- **Lệch SPEC:** SQLite thay Postgres. Lý do: một máy, test không cần container. Đổi lại: replica khác máy phải chuyển Postgres. Trigger thay exclusion constraint.
- Một luồng ghi gộp commit, `synchronous=FULL`; nhiều tiến trình xếp hàng bằng `flock` (busy handler của SQLite ngủ tới 100 ms: đo 3 tiến trình ở 200 RPS, trễ TTFT thêm p95 từ 390 ms còn 16 ms; phép đo trước/sau lấy trong một lần chạy, máy có tải khác).
- TTL giữ chỗ = thời gian còn lại + 60 s. Quét chỉ đụng giữ chỗ mồ côi, tính đủ phần giữ, ghi `recon`. Quyết toán muộn sau quét không tính lần hai.
- Không tính tiền attempt mà provider chắc chắn chưa làm (429, 401/403, 4xx, địa chỉ bị chặn); timeout/5xx/đứt thì tính input ước lượng. Usage phi lý không được tính, đưa vào `recon`.
- Cam kết trần: số dư khả dụng không âm tại lúc giữ chỗ. Nếu usage thật lớn hơn ước lượng, phần vượt được ghi và số dư có thể âm đúng bằng phần vượt đó (đo sai số ở BASELINE).
