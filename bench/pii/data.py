"""SYNTHETIC Vietnamese PII sentences. Nothing here comes from a real person.

train, valid and test share no template and no given name / street name. The test set is frozen:
its hash is in bench/pii/test.lock and every opening is appended to bench/pii/open_log.jsonl."""

import random
import re

from gateway.pii.rules import PROVINCES

SUR = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Huỳnh", "Phan", "Vũ", "Võ", "Đặng", "Bùi", "Đỗ",
       "Hồ", "Ngô", "Dương", "Lý", "Trịnh", "Mai", "Cao", "Tạ"]
MID = ["Văn", "Thị", "Hữu", "Đức", "Minh", "Ngọc", "Thanh", "Quốc", "Gia", "Kim"]
GIVEN = {
    "train": ["An", "Bình", "Cường", "Dũng", "Giang", "Hà", "Hải", "Hạnh", "Hiếu", "Hùng", "Hương",
              "Khánh", "Lan", "Linh", "Long", "Loan", "Mạnh", "Nam", "Nga", "Nhung", "Oanh", "Phúc",
              "Phương", "Quân", "Quỳnh", "Sơn", "Tâm", "Thảo", "Thắng", "Trang"],
    "valid": ["Duy", "Hòa", "Kiên", "Liên", "Nghĩa", "Thủy", "Toàn", "Vinh"],
    "test": ["Bảo", "Châu", "Diệp", "Đạt", "Huyền", "Khoa", "Ngân", "Như", "Phát", "Thịnh", "Trúc",
             "Tuấn", "Vy", "Yến"]}
STREET = {"train": ["Lê Lợi", "Trần Phú", "Hai Bà Trưng", "Nguyễn Huệ", "Quang Trung",
                    "Lý Thường Kiệt", "Điện Biên Phủ", "Phan Chu Trinh", "Bà Triệu", "Giải Phóng"],
          "valid": ["Cách Mạng Tháng Tám", "Hoàng Diệu", "Tôn Đức Thắng"],
          "test": ["Võ Văn Tần", "Kim Mã", "Láng Hạ", "Pasteur", "Nguyễn Thái Học", "Hùng Vương"]}
WARD = {"train": ["phường Bến Nghé", "phường Hàng Bài", "xã Tân Lập", "phường Thảo Điền"],
        "valid": ["phường Dịch Vọng", "xã Hòa Tiến"],
        "test": ["phường Linh Trung", "xã Đông Anh", "phường Khâm Thiên"]}
CITY = {"train": ["Hà Nội", "TP. Hồ Chí Minh", "Đà Nẵng", "Hải Phòng"],
        "valid": ["Cần Thơ", "Nghệ An"], "test": ["Huế", "Bình Dương", "Quảng Ninh"]}

T = {"train": [
    "Tôi tên là {NAME}, số điện thoại {PHONE}.", "Khách hàng {NAME} ở {ADDRESS} cần hỗ trợ.",
    "Gửi hàng đến {ADDRESS}, người nhận {NAME}, sđt {PHONE}.", "CCCD của tôi là {CCCD}.",
    "Anh {NAME} đã chuyển khoản vào STK {BANK}.", "Liên hệ {EMAIL} để biết thêm chi tiết.",
    "Mã số thuế: {TAX}.", "Hộ chiếu số {PASSPORT} cấp cho {NAME}.", "Xe biển số {PLATE} đỗ sai.",
    "Thẻ {CARD} bị từ chối.", "Chị {NAME} hẹn gặp lúc 9 giờ sáng tại văn phòng.",
    "Địa chỉ thường trú: {ADDRESS}.", "Bệnh nhân {NAME} nhập viện ngày 12/03/2024.",
    "Nhờ bạn gọi cho {NAME} theo số {PHONE} trước 17h.", "Bà {NAME}, trú tại {ADDRESS}.",
    "Hợp đồng ký giữa công ty và ông {NAME}.", "Email {EMAIL} của {NAME} không hoạt động.",
    "Đơn hàng giao tới {ADDRESS} bị trễ hai ngày.", "Kính gửi {NAME},", "Họ và tên: {NAME}",
    "Nhân viên {NAME} nghỉ phép từ thứ hai.", "Em là {NAME} học lớp 12A1.",
    "Hôm nay thời tiết Hà Nội đẹp.", "Doanh thu quý 3 đạt 1.234.567.890 đồng.",
    "Công ty Cổ phần Sữa Việt Nam công bố báo cáo.", "Mã đơn hàng 2024110900123 đã giao.",
    "Trường Đại học Bách Khoa tuyển sinh năm 2025.", "Chào bạn, tôi cần tư vấn gói cước.",
    "Hãy viết một bài thơ về mùa thu.", "Giải phương trình x2 + 3x - 4 = 0.",
    "Luật Giao thông đường bộ quy định thế nào?", "Phiên bản 10.0.19045 bị lỗi.",
    "Tìm đường từ Đà Nẵng đến Huế.", "Ngân hàng Nhà nước giảm lãi suất.",
    "Bộ Giáo dục và Đào tạo công bố đề thi.", "Quốc hội thảo luận dự án luật.",
    "Chủ tịch nước tiếp đoàn đại biểu.", "Ga Sài Gòn bán vé Tết.", "Món Bún Chả rất ngon.",
    "Cách nấu Bánh Xèo miền Trung?", "Giá dầu Brent giảm mạnh.", "Tổng thống Mỹ phát biểu.",
    "Hàn Quốc và Nhật Bản ký thoả thuận.", "Microsoft ra mắt Windows mới.",
    "Công ty TNHH Phần mềm cần tuyển lập trình viên.", "Nguyên tắc hoạt động của pin mặt trời.",
    "Vũ trụ giãn nở thế nào?", "Cao Nguyên đá rất đẹp.", "Hồ Gươm nằm ở trung tâm thành phố.",
    "Dương lịch và âm lịch khác nhau ra sao?", "Đỗ xe ở đâu?", "Mai là thứ mấy?",
    "Lê la hàng quán cuối tuần.", "Định lý Pythagoras là gì?", "Bảo hiểm Xã hội chi trả ra sao?",
    "Dịch câu này sang tiếng Anh.", "Đại hội Cổ đông thông qua nghị quyết.",
    "Sông Cửu Long chảy qua nhiều tỉnh.", "Python và Java, ngôn ngữ nào dễ hơn?",
    "Đặng bạn dễ hiểu, tôi nói lại.", "Phan này khó quá.", "Kể chuyện Tấm Cám cho bé.",
    "Cúp Đông Nam Á khởi tranh tháng 12.", "Ngân hàng ABC mở chi nhánh mới.",
    "Bộ Tài chính ban hành Thông tư 78/2021.", "Tóm tắt cuốn Truyện Kiều giúp tôi."],
  "valid": [
    "Người liên hệ khẩn cấp là {NAME} ({PHONE}).", "Xin giao về {ADDRESS} giúp tôi.",
    "Số căn cước {CCCD} thuộc về {NAME}.", "Tài khoản {BANK} đứng tên {NAME}.",
    "Thư gửi tới {EMAIL} bị trả lại.", "Doanh nghiệp có MST {TAX}.", "Passport {PASSPORT}.",
    "Ô tô {PLATE} vi phạm.", "Thanh toán bằng thẻ {CARD}.",
    "Thủ tướng Chính phủ họp thường kỳ.", "Sân bay Nội Bài đông khách.",
    "Nguyên lý hoạt động của máy phát điện là gì?", "Giá vàng tăng 2,5% hôm nay.",
    "Cho tôi công thức nấu Phở Bò."],
  "test": [
    "Mình là {NAME}, muốn đổi mật khẩu.", "Vui lòng xác minh giúp {NAME}, cccd {CCCD}.",
    "Nhà em ở {ADDRESS}, nhờ shop ship giúp.", "Cháu {NAME} sinh ngày 05/09/2015 bị sốt.",
    "Alo số {PHONE} gặp {NAME} nhé.", "Tôi vừa nhận cuộc gọi lạ từ {PHONE}.",
    "Chuyển tiền cho {NAME}, số tài khoản: {BANK}.", "Hoá đơn xuất theo mã số thuế {TAX}.",
    "Gửi bản scan về {EMAIL} trước thứ sáu.", "Khách mang hộ chiếu {PASSPORT} làm thủ tục.",
    "Camera ghi lại biển {PLATE} lúc 22h.", "Số thẻ {CARD} hết hạn 09/27.",
    "Theo lời khai, {NAME} rời khỏi {ADDRESS} lúc 8 giờ.", "Giám đốc {NAME} phát biểu khai mạc.",
    "Căn hộ tại {ADDRESS} đang cho thuê.", "Thầy {NAME} dạy Toán rất hay.",
    "{NAME} và {NAME} cùng ký biên bản.", "Nội dung: {NAME} dong tien hoc, sdt {PHONE}.",
    "Đội tuyển Việt Nam thắng Thái Lan 2-1.", "Vịnh Hạ Long là di sản thế giới.",
    "Tập đoàn Dầu khí công bố lợi nhuận 5.678.901.234 đồng.", "Mã vận đơn 8412345678901 ở đâu?",
    "Viết hàm Python sắp xếp danh sách.", "So sánh iPhone 15 và Samsung Galaxy S24.",
    "Nghị định 13/2023/NĐ-CP nói gì?", "Chiến dịch Điện Biên Phủ diễn ra năm 1954.",
    "Số 0123456789 là một dãy tăng dần.", "Nhiệt độ sôi của nước là 100 độ C."]}


def luhn_fix(d: str) -> str:
    from gateway.pii.rules import luhn
    return next(d + str(c) for c in range(10) if luhn(d + str(c)))


def value(label: str, split: str, rng: random.Random) -> str:
    def digits(n):
        return "".join(rng.choice("0123456789") for _ in range(n))
    if label == "NAME":
        parts = [rng.choice(SUR)] + ([rng.choice(MID)] if rng.random() < 0.8 else []) + [
            rng.choice(GIVEN[split])]
        s = " ".join(parts)
        u = rng.random()
        if u < 0.08:
            return s.lower()
        return s.upper() if u < 0.14 else parts[-1] if u < 0.2 else s
    if label == "ADDRESS":
        s = f"{rng.randrange(1, 400)}{rng.choice(['', '', '/' + str(rng.randrange(1, 50))])} " + \
            rng.choice(["", "đường ", "phố "]) + rng.choice(STREET[split])
        if rng.random() < 0.7:
            s += ", " + rng.choice(WARD[split])
        return s + ", " + rng.choice(CITY[split])
    if label == "PHONE":
        n = rng.choice("35789") + digits(8)
        f = rng.random()
        if f < 0.5:
            return "0" + n
        if f < 0.65:
            return f"+84{n}"
        sep = rng.choice(" .-")
        return f"0{n[:2]}{sep}{n[2:5]}{sep}{n[5:]}" if f < 0.9 else f"84{n}"
    if label == "CCCD":
        s = rng.choice(sorted(PROVINCES)) + rng.choice("0123") + digits(8)
        return f"{s[:3]} {s[3:6]} {s[6:]}" if rng.random() < 0.1 else s
    if label == "TAX":
        from gateway.pii.rules import tax_ok
        while True:
            d = digits(9)
            for c in range(10):
                if tax_ok(d + str(c)):
                    return d + str(c) + ("-001" if rng.random() < 0.3 else "")
    if label == "BANK":
        return rng.choice("123456789") + digits(rng.randrange(8, 13))
    if label == "CARD":
        s = luhn_fix(rng.choice("45") + digits(14))
        return s if rng.random() < 0.5 else " ".join(s[i:i + 4] for i in range(0, 16, 4))
    if label == "PASSPORT":
        return rng.choice("BCEKNP") + digits(7)
    if label == "PLATE":
        return f"{rng.randrange(11, 99)}{rng.choice('ABCDEFGHKL')}-" + rng.choice(
            [digits(5), digits(3) + "." + digits(2)])
    user = rng.choice(["lan", "minh.tran", "hoa_99", "q-nguyen", "info"]) + digits(2)
    return f"{user}@{rng.choice(['example.com', 'mail.example.vn', 'test.co'])}"


def make(split: str, n: int, seed: int):
    """[(text, [(start, end, label)], template index)]"""
    rng, out = random.Random(f"{split}:{seed}"), []
    for i in range(n):
        ti = i % len(T[split])
        text, spans, at = "", [], 0
        for m in re.finditer(r"\{(\w+)\}", T[split][ti]):
            text += T[split][ti][at:m.start()]
            v = value(m.group(1), split, rng)
            spans.append((len(text), len(text) + len(v), m.group(1)))
            text, at = text + v, m.end()
        out.append((text + T[split][ti][at:], spans, ti))
    return out
