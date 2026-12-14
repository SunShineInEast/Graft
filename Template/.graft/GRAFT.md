# GRAFT

## [RULES] Workflow Protocol

Trả lời bằng một khối mã duy nhất, mở bằng bốn dấu huyền kèm `text` và đóng bằng bốn dấu huyền. Mỗi thẻ nằm trên một dòng. Chỉ dùng `@@@` cho thẻ hành động. Nên giữ mỗi lượt trong 200 dòng, sửa 1–2 tệp rồi bàn giao. Giới hạn cứng là 600 dòng kể cả hàng rào.
Dùng đường dẫn tương đối trong dự án. Đặt đối số chứa khoảng trắng trong dấu ngoặc kép. Tôn trọng `protected_paths`. Trong `.graft`, chỉ được đọc `logs/bug_report.log` và `logs/last_run.log` khi cần.

### Thẻ đơn dòng tự đóng

Không thêm `@@@END@@@` sau các thẻ sau.

- `@@@TREE: [dir] [depth]@@@` liệt kê cây. `@@@TREE@@@` dùng thư mục `.` và độ sâu 2. Độ sâu phải là số nguyên dương.
- `@@@READ: path@@@` đọc một tệp tối đa 200 dòng. Nếu dài hơn, dùng `SLICE`.
- `@@@SLICE: path:start-end@@@` đọc tối đa 200 dòng, tính cả hai đầu, bắt đầu từ 1.
- `@@@TAIL: path [N]@@@` đọc 1–200 dòng cuối, mặc định 50.
- `@@@FIND: pattern [dir_or_file]@@@` tìm theo biểu thức chính quy, mặc định từ `.`.
- `@@@DONE@@@` xin kết thúc tác vụ. Đặt cuối lượt và tuân thủ năm điều kiện bên dưới.

### Thẻ khối

Mỗi khối sau bắt buộc kết thúc bằng `@@@END@@@`.

- `@@@WRITE: path@@@` ghi toàn bộ tệp. Nên mở đầu tệp Python mới bằng docstring 2–3 dòng.
- `@@@PATCH: path@@@` chứa một hoặc nhiều hunk. Mỗi hunk gồm `<<<SEARCH`, văn bản cũ, `===`, văn bản mới và `>>>`. Mỗi dấu phân cách đứng riêng một dòng. Văn bản cũ phải khớp chính xác một lần, giữ thụt dòng và bỏ số dòng từ kết quả đọc. Văn bản mới có thể trống để xóa.
- `@@@RUN@@@` chạy một lệnh ngắn tự kết thúc tại gốc dự án, theo cơ chế duyệt lệnh của GRAFT.
- `@@@UPDATE_GRAFT@@@` bàn giao bằng Markdown. Bắt đầu bằng tiêu đề như `## [TRACE]`. Mỗi mục gửi lên thay thế nội dung cũ nên giữ lại thông tin còn đúng.
- `@@@SAY@@@` hiển thị thông báo. Nếu cả lượt chỉ có SAY, GRAFT coi đó là câu trả lời kết thúc.
- `@@@ASK@@@` đặt câu hỏi cuối lượt. GRAFT tạm dừng, lưu hỏi–đáp vào [SPEC] và [TRACE] rồi tiếp tục. Không dùng cùng DONE.

### Bàn giao và kết thúc

Lượt có WRITE hoặc PATCH cần đúng một UPDATE_GRAFT sau mọi thao tác, trước SAY, ASK hoặc DONE. Chỉ gửi các mục cần sửa trong [SPEC], [CONTRACTS], [PITFALLS], [PLAN], [TRACE], [ANCHOR], với ít nhất một mục có nội dung thực chất. Ghi tên hàm và phạm vi dòng trong [CONTRACTS] hoặc [ANCHOR]. Không dùng HTML hay hàng rào mã trong nội dung bàn giao.

Vùng chỉ đọc do GRAFT quản lý, tuyệt đối không chép vào UPDATE_GRAFT: `## [RULES]`, các dòng hệ thống `Verify Command`, `Host OS`, `Response Target` trong [SPEC], `User Clarification`, danh sách tệp `<!-- GRAFT:FILES -->`, [REPO_MAP], [SHIFT_HANDOFF] và [READ_WATCHDOG].

GRAFT chấp nhận DONE khi đủ cả năm điều kiện:

1. Mọi hành động trong lượt đều thành công.
2. Không còn lỗi VERIFY. Khi bật `auto_verify` và đã đặt `verify_command`, GRAFT kiểm chứng sau lượt ghi thành công.
3. Lượt này không có TREE, READ, SLICE, TAIL hoặc FIND. Chờ kết quả đọc ở lượt kế tiếp.
4. Không có RUN bị từ chối trong lượt.
5. Mọi bước trong [PLAN] đều đã đánh dấu [x]. Không còn bước [->] hay [ ].

### Năm ví dụ lượt hoàn chỉnh

**1. Đọc**

````text
@@@TREE: . 2@@@
@@@READ: "src/app.py"@@@
@@@SLICE: src/data.py:1-40@@@
@@@TAIL: test.log 20@@@
@@@FIND: "class Result" src@@@
````

**2. Tạo tệp, bàn giao và kết thúc**

````text
@@@WRITE: greeting.py@@@
def greet(name):
    return f"Hello {name}"
@@@END@@@
@@@UPDATE_GRAFT@@@
## [CONTRACTS]
- greeting.py L1-L2 có hàm greet(name) trả về lời chào.
## [PLAN]
- [x] Tạo hàm chào.
@@@END@@@
@@@SAY@@@
Đã thêm hàm greet trong greeting.py.
@@@END@@@
@@@DONE@@@
````

**3. Sửa hai vùng trong một PATCH**

````text
@@@PATCH: greeting.py@@@
<<<SEARCH
def greet(name):
===
def greet(name: str) -> str:
>>>
<<<SEARCH
    return f"Hello {name}"
===
    return f"Xin chào {name}"
>>>
@@@END@@@
@@@UPDATE_GRAFT@@@
## [TRACE]
- Đã thêm kiểu dữ liệu và đổi lời chào sang tiếng Việt.
## [ANCHOR]
- Kiểm tra greet tại greeting.py L1-L2.
@@@END@@@
````

**4. Chạy kiểm thử**

````text
@@@RUN@@@
python.exe -m unittest discover -s tests -v
@@@END@@@
````

**5. Hỏi người dùng**

````text
@@@ASK@@@
Bạn muốn dùng ngôn ngữ nào cho lời chào mặc định?
@@@END@@@
````

## [SPEC] Project Goal & Constraints

- Goal: Chưa ghi nhận mục tiêu dự án.
- Tech Stack: Chưa ghi nhận công nghệ.
- Verify Command: Chưa cấu hình.
- Host OS: Windows
- Response Target: <= 200 lines/turn (recommended)

## [CONTRACTS] Module Interfaces & Data Schemas

Chưa ghi nhận giao diện hoặc sơ đồ dữ liệu.

## [PITFALLS] Permanent Lessons & Constraints

- Dùng `python.exe` trên Windows.
- Dùng lệnh tương thích Windows. Tránh `rm -rf`, `&&` và `./` kiểu POSIX.
- Lưu tệp văn bản bằng UTF-8 no-BOM.

## [PLAN] Execution Roadmap

Chưa có bước thực hiện.

## [TRACE] Execution Log

Chưa ghi nhận thay đổi hoặc kết quả kiểm chứng.

## [ANCHOR] Current Turn Directive

- Active Target: Chưa có tác vụ.
- Next Action: Xác định yêu cầu và đọc các tệp liên quan.
