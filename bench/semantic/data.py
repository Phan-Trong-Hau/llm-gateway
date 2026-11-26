"""Hand-written SYNTHETIC question groups. Questions in one group may share an answer; questions
in different groups may not. `near` groups differ only by a number, negation, entity or direction.
Families (first tuple item) never cross the calibration/locked split."""

G = [
 # family, class, paraphrases
 ("pw", "faq", ["Làm sao để đổi mật khẩu?", "Cách thay đổi mật khẩu tài khoản", "Tôi muốn đổi mật khẩu thì làm thế nào", "Hướng dẫn đổi mật khẩu"]),
 ("pw", "faq", ["Tôi quên mật khẩu thì làm sao?", "Cách lấy lại mật khẩu đã quên", "Quên mật khẩu phải làm gì", "Khôi phục mật khẩu thế nào"]),
 ("pw", "faq", ["Mật khẩu cần tối thiểu bao nhiêu ký tự?", "Độ dài tối thiểu của mật khẩu", "Mật khẩu ngắn nhất là mấy ký tự"]),
 ("notif", "faq", ["Cách bật thông báo", "Làm sao để bật thông báo?", "Bật thông báo ở đâu"]),
 ("notif", "faq", ["Cách tắt thông báo", "Làm sao để tắt thông báo?", "Tắt thông báo ở đâu"]),
 ("refund", "faq", ["Có được hoàn tiền không?", "Chính sách hoàn tiền thế nào", "Tôi có thể xin hoàn tiền được không"]),
 ("refund", "faq", ["Hoàn tiền mất bao nhiêu ngày?", "Bao lâu thì nhận được tiền hoàn", "Thời gian hoàn tiền là mấy ngày"]),
 ("refund", "faq", ["Trường hợp nào không được hoàn tiền?", "Khi nào bị từ chối hoàn tiền", "Những đơn không được hoàn tiền"]),
 ("ship", "faq", ["Phí giao hàng là bao nhiêu?", "Giao hàng tốn bao nhiêu tiền", "Chi phí vận chuyển thế nào"]),
 ("ship", "faq", ["Giao hàng mất bao lâu?", "Mấy ngày thì nhận được hàng", "Thời gian vận chuyển bao lâu"]),
 ("ship", "faq", ["Đơn từ 500 nghìn có miễn phí giao hàng không?", "Đơn 500 nghìn được miễn phí vận chuyển không"]),
 ("ship", "faq", ["Đơn từ 300 nghìn có miễn phí giao hàng không?", "Đơn 300 nghìn được miễn phí vận chuyển không"]),
 ("cap", "fact", ["Thủ đô của Pháp là gì?", "Pháp có thủ đô là thành phố nào", "Thành phố nào là thủ đô của Pháp"]),
 ("cap", "fact", ["Thủ đô của Đức là gì?", "Đức có thủ đô là thành phố nào", "Thành phố nào là thủ đô của Đức"]),
 ("cap", "fact", ["Dân số của Pháp là bao nhiêu?", "Pháp có bao nhiêu người", "Nước Pháp có bao nhiêu dân"]),
 ("bio", "fact", ["Quang hợp là gì?", "Giải thích hiện tượng quang hợp", "Thế nào là quang hợp"]),
 ("bio", "fact", ["Hô hấp tế bào là gì?", "Giải thích hô hấp tế bào", "Thế nào là hô hấp tế bào"]),
 ("bio", "fact", ["Quang hợp diễn ra ở đâu?", "Nơi diễn ra quang hợp trong cây", "Bộ phận nào của cây quang hợp"]),
 ("math", "fact", ["Căn bậc hai của 144 là bao nhiêu?", "Tính căn bậc hai của 144", "Căn 144 bằng mấy"]),
 ("math", "fact", ["Căn bậc hai của 169 là bao nhiêu?", "Tính căn bậc hai của 169", "Căn 169 bằng mấy"]),
 ("code", "howto", ["Cách đảo ngược chuỗi trong Python", "Đảo ngược một chuỗi bằng Python thế nào", "Python: làm sao đảo chuỗi"]),
 ("code", "howto", ["Cách đảo ngược chuỗi trong Java", "Đảo ngược một chuỗi bằng Java thế nào", "Java: làm sao đảo chuỗi"]),
 ("code", "howto", ["Cách sắp xếp danh sách tăng dần trong Python", "Python sắp xếp list tăng dần", "Sắp xếp tăng dần một list Python"]),
 ("code", "howto", ["Cách sắp xếp danh sách giảm dần trong Python", "Python sắp xếp list giảm dần", "Sắp xếp giảm dần một list Python"]),
 # ---- locked families
 ("card", "faq", ["Cách mở thẻ tín dụng", "Tôi muốn làm thẻ tín dụng", "Đăng ký thẻ tín dụng thế nào"]),
 ("card", "faq", ["Cách đóng thẻ tín dụng", "Tôi muốn huỷ thẻ tín dụng", "Chấm dứt thẻ tín dụng thế nào"]),
 ("card", "faq", ["Phí thường niên thẻ tín dụng là bao nhiêu?", "Thẻ tín dụng thu phí năm bao nhiêu", "Mức phí thường niên của thẻ tín dụng"]),
 ("card", "faq", ["Hạn mức tối đa của thẻ là bao nhiêu?", "Thẻ có hạn mức cao nhất bao nhiêu"]),
 ("card", "faq", ["Hạn mức tối thiểu của thẻ là bao nhiêu?", "Thẻ có hạn mức thấp nhất bao nhiêu"]),
 ("plan", "faq", ["Gói Cơ bản có gì?", "Gói Cơ bản gồm những tính năng nào", "Liệt kê tính năng gói Cơ bản"]),
 ("plan", "faq", ["Gói Nâng cao có gì?", "Gói Nâng cao gồm những tính năng nào", "Liệt kê tính năng gói Nâng cao"]),
 ("plan", "faq", ["Gói Cơ bản cho mấy người dùng?", "Bao nhiêu người dùng được gói Cơ bản"]),
 ("inv", "faq", ["Xuất hoá đơn ở đâu?", "Làm sao lấy hoá đơn", "Tôi cần hoá đơn cho đơn hàng"]),
 ("inv", "faq", ["Sửa thông tin hoá đơn thế nào?", "Hoá đơn sai tên thì sửa ra sao", "Cách chỉnh hoá đơn đã xuất"]),
 ("inv", "faq", ["Đơn hàng không có hoá đơn được đổi trả không?", "Mất hoá đơn có đổi trả được không"]),
 ("inv", "faq", ["Đơn hàng có hoá đơn được đổi trả không?", "Có hoá đơn thì đổi trả được không"]),
 ("phys", "fact", ["Định luật I Newton là gì?", "Phát biểu định luật 1 của Newton", "Nội dung định luật thứ nhất của Newton"]),
 ("phys", "fact", ["Định luật II Newton là gì?", "Phát biểu định luật 2 của Newton", "Nội dung định luật thứ hai của Newton"]),
 ("phys", "fact", ["Tốc độ ánh sáng là bao nhiêu?", "Ánh sáng đi nhanh bao nhiêu", "Vận tốc ánh sáng trong chân không"]),
 ("phys", "fact", ["Tốc độ âm thanh là bao nhiêu?", "Âm thanh đi nhanh bao nhiêu", "Vận tốc âm thanh trong không khí"]),
 ("hist", "fact", ["Ai viết Truyện Kiều?", "Tác giả Truyện Kiều là ai", "Truyện Kiều do ai sáng tác"]),
 ("hist", "fact", ["Ai viết Lục Vân Tiên?", "Tác giả Lục Vân Tiên là ai", "Lục Vân Tiên do ai sáng tác"]),
 ("hist", "fact", ["Truyện Kiều có bao nhiêu câu thơ?", "Số câu thơ trong Truyện Kiều", "Truyện Kiều dài mấy câu"]),
 ("git", "howto", ["Cách gộp nhánh trong git", "Merge hai nhánh git thế nào", "Git: hợp nhất nhánh"]),
 ("git", "howto", ["Cách xoá nhánh trong git", "Xoá một nhánh git thế nào", "Git: bỏ nhánh"]),
 ("git", "howto", ["Hoàn tác commit cuối nhưng giữ thay đổi", "Undo commit gần nhất mà vẫn giữ code"]),
 ("git", "howto", ["Hoàn tác commit cuối và bỏ thay đổi", "Undo commit gần nhất và xoá luôn code"]),
 ("sql", "howto", ["Đếm số dòng trong bảng SQL", "SQL: lấy tổng số bản ghi", "Câu lệnh đếm bản ghi trong SQL"]),
 ("sql", "howto", ["Đếm số dòng không trùng trong bảng SQL", "SQL: số bản ghi khác nhau", "Câu lệnh đếm giá trị duy nhất trong SQL"]),
]
LOCKED = {"card", "plan", "inv", "phys", "hist", "git", "sql"}


def pairs(locked: bool):
    """(a, b, class, same, family_a, family_b), all unordered pairs within one class."""
    rows = [(q, i, f, c) for i, (f, c, qs) in enumerate(G) if (f in LOCKED) == locked for q in qs]
    out = []
    for x in range(len(rows)):
        for y in range(x + 1, len(rows)):
            a, b = rows[x], rows[y]
            if a[3] == b[3]:
                out.append((a[0], b[0], a[3], a[1] == b[1], a[2], b[2]))
    return out
