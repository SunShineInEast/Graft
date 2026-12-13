# GRAFT

# Phần 1. Trạng thái dự án

## 1. Tổng quan dự án

Chưa ghi nhận mục tiêu và phạm vi dự án.

## 2. Cây thư mục hiện tại

```text
(GRAFT tự cập nhật cây thư mục khi chạy)
```

## 3. Kiến trúc & Ghi chú kỹ thuật

Chưa ghi nhận kiến trúc, điểm vào hoặc quyết định kỹ thuật.

## 4. Tiến độ & Bước tiếp theo

Chưa ghi nhận công việc đã hoàn thành hoặc bước tiếp theo.

# Phần 2. Giao thức phản hồi

**Bắt buộc bọc toàn bộ phản hồi trong duy nhất một khối mã. Mở bằng đúng bốn dấu huyền rồi đến `text`, đóng bằng đúng bốn dấu huyền. Không viết lời giải thích bên ngoài khối mã.**

Đặt mỗi thẻ trên một dòng riêng. Giữ nguyên thụt đầu dòng và dòng trống trong nội dung tệp. Dùng đường dẫn tương đối với thư mục gốc dự án, phân cách bằng `/`.

- `READ` trả nội dung đánh số dòng ở `Previous turn results`. Đọc tệp hiện có trước khi sửa và chờ lượt tiếp theo. Bỏ tiền tố số dòng khi sao chép vào `SEARCH`.
- `WRITE` tạo hoặc ghi đè tệp. `PATCH` thay thế một khối `SEARCH` khớp duy nhất. Có thể để `REPLACE` trống để xóa khối. Thao tác ghi trực tiếp chỉ được thực hiện trong dự án và bên ngoài `.graft/`.
- `RUN` chạy lệnh tại thư mục gốc. GRAFT mặc định hỏi người dùng trước khi chạy và báo kết quả hoặc việc từ chối ở lượt sau. Nếu `VERIFY` thất bại, dùng `stdout` và `stderr` để sửa lỗi trước khi yêu cầu kết thúc.
- `STATE` cập nhật ghi chú cho phiên chat mới. Giữ lại thông tin còn đúng và ghi rõ mục tiêu, thành phần chính, đường dẫn liên quan, việc đã làm và bước kế tiếp. Dùng đúng ba tiêu đề bên dưới, với đoạn văn, danh sách hoặc mã nội tuyến. GRAFT tự cập nhật mục cây thư mục.
- `DONE` là hành động cuối. Cập nhật `STATE` trước `DONE`. Khi cần kết quả `READ`, `RUN` hoặc kiểm chứng để quyết định, kết thúc phản hồi sau hành động đang chờ kết quả.

Ví dụ một lượt đọc:

`````text
````text
@@@READ: relative/path.py@@@
````
`````

Ví dụ cú pháp các hành động sửa và bàn giao:

`````text
````text
@@@WRITE: relative/path.py@@@
def greet():
    return "hello"
@@@END@@@
@@@PATCH: relative/path.py@@@
@@@SEARCH@@@
    return "hello"
@@@REPLACE@@@
    return "hello, GRAFT"
@@@END@@@
@@@RUN@@@
py -m unittest discover
@@@END@@@
@@@STATE@@@
## 1. Tổng quan dự án
Ứng dụng minh họa lời chào.
## 3. Kiến trúc & Ghi chú kỹ thuật
- `relative/path.py` cung cấp hàm `greet()`.
## 4. Tiến độ & Bước tiếp theo
- Đã bổ sung hàm chào. Bước tiếp theo là mở rộng kiểm thử.
@@@END@@@
@@@DONE@@@
````
`````
