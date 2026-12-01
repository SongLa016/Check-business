# ChatGPT SheerID Student Filter & Manager 🎓

Ứng dụng chuyên biệt hỗ trợ nạp danh sách tài khoản ChatGPT, tạo mã 2FA TOTP thời gian thực, tự động kiểm tra và **lọc loại bỏ các tài khoản đã nhận ưu đãi sinh viên** (`https://chatgpt.com/use-cases/students/` hoặc báo *"You've already claimed this offer"*), giữ lại những tài khoản **còn xác minh được**.

---

## 📋 Định Dạng Nhập Liệu Tiêu Chuẩn (4 Cột)

Dán danh sách trực tiếp vào ô nhập liệu theo cấu trúc:
```text
tài khoản | mật khẩu | 2fa | đường link đăng nhập
```

*Ví dụ:*
```text
student01@harvard.edu|PassWord@2026|JBSWY3DPEHPK3PXP|https://services.sheerid.com/verify/6721fa4b1234567890abcdef/
ye.rlanskiyaigerimevy@gmail.com|OpenAI@Student|GEZDGNBVGY3TQOJQ|https://chatgpt.com/use-cases/students/
alex99@mit.edu|SecretMit#99|HXDMVJECJJWSRB3H|https://services.sheerid.com/verify/01234567-89ab-cdef-0123-456789abcdef/
```

> **Ghi chú:** Hệ thống hỗ trợ đa dạng dấu phân cách: `|`, `----`, Tab (khi copy từ Excel/Google Sheets), hoặc dấu phẩy `,`.

---

## 🚫 Quy Tắc Lọc & Phân Loại Trạng Thái

1. 🔴 **ĐÃ NHẬN ƯU ĐÃI (LOẠI LUÔN):**
   - Link là hoặc chuyển hướng đến: `https://chatgpt.com/use-cases/students/`
   - Màn hình hiển thị: *"You've already claimed this offer"* hoặc *"Your student offer is active on your account"*.
   - Hệ thống lập tức gắn nhãn **`Đã nhận ưu đãi rồi (Loại)`** và đưa vào danh sách loại bỏ.

2. 🟢 **CÒN XÁC MINH ĐƯỢC (GIỮ LẠI):**
   - Link SheerID còn mới, đang mở form điền thông tin cá nhân sinh viên (`collectStudentPersonalInfo`).
   - Hoặc đang ở bước chờ tải lên giấy tờ/thẻ sinh viên (`docUpload`).
   - Gắn nhãn **`Còn xác minh được`** (màu xanh lá nổi bật).

3. 🔵 **ĐÃ XÁC MINH THÀNH CÔNG:**
   - Link báo xác thực hoàn tất (`success`).

4. ⚪ **HẾT HẠN / LINK HỎNG:**
   - Link SheerID 404, báo lỗi hết lượt (`limit reached`) hoặc chương trình đã đóng.

---

## 🚀 Hướng Dẫn Khởi Chạy

### Cách 1: Click chạy trực tiếp
Nhấp đúp chuột vào file:
👉 **`1_Chay_Ung_Dung.bat`**  
Trình duyệt sẽ tự động mở trang điều khiển tại địa chỉ: `http://127.0.0.1:8000`

### Cách 2: Chạy bằng Terminal
```powershell
cd C:\Users\songl\.gemini\antigravity\scratch\chatgpt-sheerid-checker
python app.py
```
Sau đó truy cập: `http://127.0.0.1:8000`

---

## ⚡ Các Thao Tác Nhanh Trên Bảng

- **Copy nhanh**: Click vào Email, Mật khẩu, hoặc mã 2FA 6 số để copy tức thì.
- **2FA Live**: Tự động sinh mã 6 số theo thời gian thực (đếm ngược 30 giây).
- **Mở trình duyệt (Assist)**: Mở Edge riêng biệt cho tài khoản đó, có thanh công cụ hỗ trợ điền nhanh thông tin đăng nhập và tự động cập nhật kết quả "Loại" nếu gặp màn hình đã nhận ưu đãi.
- **Xuất dữ liệu**: Xuất nhanh file `.txt` chuẩn 4 cột (`tài khoản|mật khẩu|2fa|link`) chỉ gồm các tài khoản **Còn xác minh được**.
# Check-business
