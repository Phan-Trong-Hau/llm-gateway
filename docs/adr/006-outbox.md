# ADR-006: outbox
Sự kiện attempt commit cùng transaction với quyết toán. Worker giao rồi mới xoá; sink khử trùng theo `event_id`. Trần mềm bỏ sự kiện chi tiết (có đếm), trần cứng ngừng giữ chỗ mới. Sự kiện `request` chỉ là metadata và có thể mất nếu tiến trình bị kill ngay trước khi xếp hàng; sự kiện tiền thì không.
