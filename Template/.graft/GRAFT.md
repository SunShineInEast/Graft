# GRAFT

Trạng thái dự án được lưu trong tệp này.

## Trạng thái hiện tại

Chưa có công việc nào được ghi nhận.

## Giao thức phản hồi

Trả về các hành động theo thứ tự cần thực thi. Đặt mỗi thẻ trên một dòng riêng. Không bọc các hành động bằng hàng rào mã Markdown. Các dòng thẻ được dành riêng cho giao thức. Khoảng trắng ở đầu và cuối mỗi dòng nội dung được giữ nguyên.

Tạo hoặc ghi đè tệp bằng đường dẫn tương đối so với thư mục gốc dự án. Dùng `/` để phân cách thư mục. Các thao tác tệp chỉ được ghi bên trong dự án và bên ngoài `.graft/`.

```text
<<<WRITE: relative/path.py>>>
print("hello")
<<<END>>>
```

Sửa một đoạn văn bản xuất hiện đúng một lần trong tệp. Sao chép nguyên văn đoạn cũ vào `SEARCH`. Có thể để trống `REPLACE` để xóa đoạn đó.

```text
<<<PATCH: relative/path.py>>>
<<<SEARCH>>>
print("hello")
<<<REPLACE>>>
print("hello, GRAFT")
<<<END>>>
```

Chạy lệnh shell tại thư mục gốc dự án. Dùng `RUN` cho các lệnh cần thiết để thực hiện hoặc kiểm tra yêu cầu. GRAFT gửi lại mã thoát, đầu ra chuẩn và lỗi chuẩn ở lượt tiếp theo.

```text
<<<RUN>>>
py relative/path.py
<<<END>>>
```

Khi tác vụ đã hoàn tất, đặt `<<<DONE>>>` trên một dòng riêng ở cuối phản hồi. Nếu cần xem kết quả một hành động trước khi quyết định bước tiếp theo, kết thúc lượt hiện tại sau `<<<END>>>`.
