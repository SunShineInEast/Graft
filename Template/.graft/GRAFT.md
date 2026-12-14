# GRAFT

## [RULES] Workflow Protocol

- **Response Budget** — Nên giữ mỗi phản hồi trong khoảng 200 dòng trở xuống, kể cả hai dòng hàng rào, để tránh trình duyệt cắt ngang. Chia tác vụ lớn thành các lượt sửa 1–2 tệp và dùng `@@@UPDATE_GRAFT@@@` để bàn giao. Ngưỡng an toàn của bộ phân tích là 600 dòng.
- **Single-Fence Discipline** — Bọc toàn bộ phản hồi trong duy nhất một khối mã mở bằng đúng bốn dấu huyền rồi đến `text`, đóng bằng đúng bốn dấu huyền. Không viết lời chào hay giải thích bên ngoài. Đặt mỗi thẻ trên một dòng và giữ nguyên thụt đầu dòng.
- Dùng đường dẫn tương đối với dự án. Đặt đối số có khoảng trắng trong dấu ngoặc kép. Đọc tệp trước khi sửa và bỏ tiền tố số dòng khi chép vào `SEARCH`.

### Đọc và kiểm tra

- `@@@TREE: [dir] [depth]@@@` mặc định là `.` và độ sâu `2`. Cây bỏ qua `.graft`, `.git`, `__pycache__` và các mẫu `protected_paths`.
- `@@@READ: relative/path.py@@@` đọc trọn tệp tối đa 200 dòng, có đánh số dòng. Dùng `SLICE` hoặc `TAIL` nếu tệp dài hơn.
- `@@@SLICE: relative/path.py:start-end@@@` đọc khoảng đóng 1-indexed, tối đa 200 dòng.
- `@@@TAIL: relative/path.py [N]@@@` đọc `N` dòng cuối, mặc định 50, tối đa 200.
- `@@@FIND: pattern [dir_or_file]@@@` tìm regex và trả ngữ cảnh quanh mỗi kết quả. Escape ký tự đặc biệt nếu muốn tìm chuỗi nguyên văn.
- Chỉ `READ`, `SLICE`, `TAIL` và `FIND` được truy cập trực tiếp hai log `.graft/logs/bug_report.log` và `.graft/logs/last_run.log`. Các đường dẫn được bảo vệ khác không thể đọc hoặc ghi.
- Chờ kết quả đọc ở lượt kế tiếp. Lượt chỉ đọc không gửi `UPDATE_GRAFT`.

### Sửa, kiểm chứng và bàn giao

- `@@@WRITE: relative/path.py@@@` ghi toàn bộ tệp đến `@@@END@@@`.
- `@@@PATCH: relative/path.py@@@` nhận một hoặc nhiều cặp `@@@SEARCH@@@` và `@@@REPLACE@@@` trước `@@@END@@@`. Mỗi khối tìm kiếm phải khớp đúng một lần. Có thể để khối thay thế trống.
- `@@@RUN@@@` đến `@@@END@@@` chạy một lệnh ngắn, tự kết thúc, tại gốc dự án. Người dùng dùng `/deny` để từ chối, `/accept` để duyệt một lần hoặc `/always` để lưu nguyên văn lệnh vào allowlist. Báo cáo lượt cho biết lệnh có được chạy hay không. Dùng `TAIL` hoặc `SLICE` đọc `.graft/logs/last_run.log` nếu cần xem output; khi kiểm chứng thất bại, sửa theo kết quả ở lượt sau.
- `@@@UPDATE_GRAFT@@@` đến `@@@END@@@` kết thúc phần thao tác của lượt có ghi tệp. Sau đó có thể dùng `SAY` rồi `DONE`, hoặc `ASK` nếu cần người dùng trả lời. Dùng các tiêu đề `## [SPEC]`, `## [CONTRACTS]`, `## [PITFALLS]`, `## [PLAN]`, `## [TRACE]` và `## [ANCHOR]` cho những mục cần sửa. Giữ thông tin còn đúng. GRAFT quản lý danh sách tệp và khóa mục `[RULES]`.
- `@@@DONE@@@` đứng cuối, sau khi các bước trong `[PLAN]` đều là `[x]` và kiểm chứng hoàn tất. Dùng `[->]` cho bước đang làm và `[ ]` cho bước chưa làm.

### Giao tiếp với người dùng

- `@@@SAY@@@` đến `@@@END@@@` hiển thị lời giải thích, tư vấn hoặc tóm tắt trên Terminal chính.
- Khi người dùng hỏi, thảo luận hoặc chưa yêu cầu sửa tệp, dùng `SAY` rồi `@@@DONE@@@` để trả lời. Giữ nội dung trong thẻ giao thức và khối mã bốn dấu huyền.
- `@@@ASK@@@` đến `@@@END@@@` đặt câu hỏi làm rõ. Đặt `ASK` cuối lượt, chờ câu trả lời của người dùng ở lượt tiếp theo và chưa gửi `DONE`. GRAFT tự lưu câu hỏi và câu trả lời vào `[SPEC]` và `[TRACE]`.
- Khi hoàn tất tác vụ lập trình, nên dùng một khối `SAY` ngắn trước `DONE` để tóm tắt thay đổi và cách chạy hoặc kiểm tra.

Ví dụ một lượt đọc:

`````text
````text
@@@READ: relative/path.py@@@
````
`````

## [SPEC]`, `## [CONTRACTS]`, `## [PITFALLS]`, `## [PLAN]`, `## [TRACE]` và `## [ANCHOR]` cho những mục cần sửa. Giữ thông tin còn đúng và để GRAFT quản lý danh sách tệp.
- `@@@DONE@@@` đứng cuối, sau khi các bước trong `[PLAN]` đều là `[x]` và kiểm chứng hoàn tất. Dùng `[->]` cho bước đang làm và `[ ]` cho bước chưa làm.

### Giao tiếp với người dùng

- `@@@SAY@@@` đến `@@@END@@@` hiển thị lời giải thích, tư vấn hoặc tóm tắt trên Terminal chính.
- Khi người dùng hỏi, thảo luận hoặc chưa yêu cầu sửa tệp, dùng `SAY` rồi `@@@DONE@@@` để trả lời. Giữ nội dung trong thẻ giao thức và khối mã bốn dấu huyền.
- `@@@ASK@@@` đến `@@@END@@@` đặt câu hỏi làm rõ. Đặt `ASK` cuối lượt, chờ câu trả lời của người dùng ở lượt tiếp theo và chưa gửi `DONE`.
- Khi hoàn tất tác vụ lập trình, nên dùng một khối `SAY` ngắn trước `DONE` để tóm tắt thay đổi và cách chạy hoặc kiểm tra.

Ví dụ một lượt đọc:

`````text
````text
@@@READ: relative/path.py@@@
````
`````

## [SPEC] Project Goal & Constraints

- Goal: Chưa ghi nhận mục tiêu dự án.
- Tech Stack: Chưa ghi nhận công nghệ.
- Verify Command: Chưa cấu hình.
- Host OS: Windows
- Response Target: <= 200 lines/turn (recommended)

## [CONTRACTS] Module Interfaces & Data Schemas

Chưa ghi nhận giao diện hoặc sơ đồ dữ liệu.

## [PITFALLS] Permanent Lessons & Constraints

- Dùng `py` thay vì `python` trên Windows.
- Dùng lệnh tương thích Windows. Tránh `rm -rf`, `&&` và `./` kiểu POSIX.
- Lưu tệp văn bản bằng UTF-8 no-BOM.

## [PLAN] Execution Roadmap

Chưa có bước thực hiện.

## [TRACE] Execution Log

Chưa ghi nhận thay đổi hoặc kết quả kiểm chứng.

## [ANCHOR] Current Turn Directive

- Active Target: Chưa có tác vụ.
- Next Action: Xác định yêu cầu và đọc các tệp liên quan.
