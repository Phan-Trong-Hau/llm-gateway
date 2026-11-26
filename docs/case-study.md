# Case study: điều gì đúng, điều gì sai (tuần 51)
- **Đúng tiền:** 10.000 tiến trình bị SIGKILL ngẫu nhiên và hàng loạt diễn tập: sổ cái luôn lệch 0.
- **Router không đáng làm trên dữ liệu này:** model nhỏ hơn lại đúng hơn; luôn dùng nó rẻ hơn 57% và không kém hơn bất kỳ router nào trên tập khoá. Nếu chỉ báo “router rẻ hơn 33% so với model mạnh”, câu đó đúng nhưng gây hiểu lầm.
- **PII tên/địa chỉ** dưới mục tiêu (0,76/0,93). **Semantic cache** sai quá nhiều nên tắt.
- **Judge** (cùng họ với thí sinh) chọn vị trí 1 trong 15/32 lần, đổi kết luận khi đảo vị trí 19% số cặp, κ so với check tự động 0,60; chưa có nhãn người.
- **Hiệu năng:** đạt 200 RPS/20 ms chỉ ở mức biên, với 3 tiến trình, trên máy nhiễu.
