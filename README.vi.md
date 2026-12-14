[English](README.md) | [Tiếng Việt](README.vi.md)

# GRAFT v0.9.0

![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D4)
![Python: 3.11+ stdlib only](https://img.shields.io/badge/Python-3.11%2B%20stdlib%20only-3776AB)
[![CI](https://github.com/SunShineInEast/Graft/actions/workflows/ci.yml/badge.svg)](https://github.com/SunShineInEast/Graft/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-28854B)](LICENSE)

GRAFT kết nối ChatGPT hoặc Gemini với dự án trên máy Windows của bạn. Bạn mô tả tác vụ, xem xét các lệnh shell do AI đề xuất và theo dõi từng lượt xử lý. GRAFT lưu ngữ cảnh dự án trong [`.graft/GRAFT.md`](Template/.graft/GRAFT.md) để cuộc trò chuyện mới có thể tiếp tục công việc đang dở.

## Vì sao chọn GRAFT?

- **Không phụ thuộc gói bên thứ ba.** GRAFT trao đổi dữ liệu bằng thư viện chuẩn Python và các script trình duyệt đi kèm. Bạn không cần cài thêm gói nào.
- **Dùng tài khoản Web AI hiện có.** Trao đổi qua clipboard với phiên trình duyệt đã đăng nhập, hoặc đăng nhập một lần vào hồ sơ Edge riêng của GRAFT để trao đổi tự động.
- **Hai cửa sổ console.** Bạn vẫn có thể nhập lệnh tại `GRAFT >` trong khi Live Log hiển thị tiến độ. Dùng `--no-log-window` để chỉ ghi nhật ký xuống đĩa.
- **Bản đồ mã nguồn dựa trên AST và tự động chuyển cuộc trò chuyện.** GRAFT lập chỉ mục các thành phần Python mà không cần import mã dự án. Theo mặc định, chế độ tự động mở cuộc trò chuyện mới sau 10 lượt và bàn giao các thay đổi gần đây, lỗi và bước kế tiếp trong kế hoạch.
- **Bảo vệ nhiều lớp.** GRAFT kiểm tra phạm vi truy cập tệp, chặn đường dẫn nhạy cảm, yêu cầu nội dung cần sửa khớp chính xác và kiểm soát việc duyệt lệnh RUN. Hãy đọc [Bảo mật và quyền riêng tư](#bảo-mật-và-quyền-riêng-tư) trước khi giao tác vụ.

## Bắt đầu nhanh

Dùng Windows 10/11 và Python 3.11 trở lên, với `python.exe` trong PATH. Chế độ tự động cần thêm Microsoft Edge.

**1. Cài vào dự án có sẵn.** Chạy lệnh sau từ thư mục gốc của kho GRAFT, thay đường dẫn ví dụ bằng thư mục dự án của bạn.

```powershell
.\install.ps1 -Target 'D:\Projects\MyApp'
```

Trình cài đặt sẽ dừng nếu `.graft` đã tồn tại. **Hãy sao lưu thư mục này trước.** Thêm `-Force` sẽ thay thế toàn bộ thư mục, bao gồm cấu hình, trạng thái dự án và nhật ký.

Nếu muốn cài thủ công vào dự án chưa có `.graft`, hãy sao chép thư mục mẫu từ bản mã nguồn sạch.

```powershell
Copy-Item -LiteralPath .\Template\.graft -Destination 'D:\Projects\MyApp' -Recurse -Force
```

**2. Chọn một chế độ khởi động.** Để trao đổi qua clipboard, chuyển đến thư mục dự án và chạy các lệnh sau.

```powershell
Set-Location -LiteralPath 'D:\Projects\MyApp'
python.exe .\.graft\graft.py --mode semi
```

Để trao đổi tự động, chạy **một** trong hai lệnh sau từ thư mục gốc của dự án. GRAFT lưu chế độ và nhà cung cấp đã chọn trong `.graft/settings.json`.

```powershell
python.exe .\.graft\graft.py --mode auto --provider chatgpt
python.exe .\.graft\graft.py --mode auto --provider gemini
```

**3. Nhập tác vụ** tại `GRAFT >`. Ở chế độ `semi`, dán prompt vào cuộc trò chuyện trên web, sao chép toàn bộ phản hồi rồi nhấn Enter hoặc nhập `/reply`. Lặp lại ở mỗi lượt. Ở chế độ `auto`, dùng `/show` để đăng nhập trước tác vụ đầu tiên. Dùng `/hide` để đưa cửa sổ do GRAFT quản lý ra ngoài màn hình.

## Minh họa phiên làm việc

Giả sử `app.py` gọi `main()`. Các trích đoạn sau minh họa hai lượt kiểm tra ở chế độ tự động. Lượt đầu đọc tệp. Lượt thứ hai dùng kết quả đó để trả lời.

**Cửa sổ lệnh GRAFT**

```text
GRAFT > /status
mode: auto
provider: chatgpt
GRAFT > Hàm nào khởi động ứng dụng trong app.py?
[AUTO | CHATGPT]
Điểm vào của ứng dụng gọi main() trong app.py.
Task finished (exit 0)
```

**GRAFT Live Log**

```text
[10:14:03] Turn 1 started
[10:14:08] [READ] OK ('app.py')
[10:14:08] Turn 2 started
[10:14:12] [SAY] OK
[10:14:12] [DONE] OK
[10:14:12] Task finished (exit 0)
```

![Cửa sổ lệnh GRAFT và Live Log](docs/demo.png).

## Web-Brain, Local-Hands

Mô hình AI trên web đề xuất các hành động. GRAFT kiểm tra từng phản hồi ngay trên máy, thực hiện các hành động và đưa kết quả vào prompt tiếp theo. Khi cập nhật trạng thái, GRAFT chỉ thay thế các mục có tên trong phần bàn giao.

```mermaid
flowchart TD
    CLI[graft.py] --> REPL[repl]
    REPL --> S[session]
    CLI -->|run| S
    S --> A["AutoDriver (Edge CDP)"]
    S --> B["SemiDriver (Windows clipboard)"]
    A --> P[parser]
    B --> P
    P --> F["security / FileScope"]
    F --> I[inspector]
    F --> W[patcher]
    P -->|RUN| V[approval]
    V -->|approved| R[runner]
    I --> T[Turn results]
    W --> T
    R --> T
    T -->|next prompt| S
    P -->|UPDATE_GRAFT| M[GRAFT.md]
    S -->|refresh inventory| M
    M -->|project state| S
```

### Cấu trúc kho mã nguồn

```text
Graft/
├── Template/.graft/
│   ├── graft.py
│   ├── GRAFT.md
│   ├── settings.json
│   ├── core/
│   ├── drivers/
│   │   ├── dom/
│   │   └── selectors.py
│   └── logs/.gitkeep
├── tests/test_graft.py
├── docs/ARCHITECTURE.md
├── .github/
│   ├── workflows/ci.yml
│   └── ISSUE_TEMPLATE/
├── install.ps1
├── README.md
├── README.vi.md
├── CHANGELOG.md
├── CONTRIBUTING.md
└── LICENSE
```

Trình cài đặt sao chép `Template/.graft/` vào dự án đích. Thư mục `sandbox/` là bản sao tạm dùng khi cần kiểm thử và được Git bỏ qua.

## Lệnh điều khiển

Nhập tác vụ không có dấu gạch chéo ở đầu. Trong nội dung tác vụ, dùng `@file.py`, `@"path with spaces"` hoặc `/clip` để đính kèm tệp hoặc ảnh từ clipboard. Ở chế độ bán tự động, GRAFT sẽ nhắc bạn tự đính kèm ảnh.

| Lệnh | Công dụng |
| --- | --- |
| `/help`, `/status`, `/clear`, `/exit`, `/quit` | Liệt kê lệnh, xem cấu hình và số lượt, xóa màn hình hoặc thoát. |
| `/mode semi`, `/mode auto`, `/semi`, `/auto` | Đổi chế độ trao đổi dữ liệu. |
| `/provider chatgpt`, `/provider gemini`, `/chatgpt`, `/gemini` | Chọn nhà cung cấp AI. |
| `/show` (`/login`), `/hide`, `/tile`, `/rotate` | Hiện, ẩn hoặc sắp xếp cửa sổ Edge do GRAFT quản lý. |
| `/refresh` (`/reload`), `/newchat` | Tải lại thẻ trình duyệt của nhà cung cấp hoặc bắt đầu cuộc trò chuyện mới. |
| `/steer <text>`, `/pause`, `/resume`, `/cancel` | Bổ sung chỉ dẫn cho lượt tiếp theo hoặc điều khiển tác vụ đang chạy. |
| `/btw <question>`, `/reply [answer]`, `/afk [on\|off]` | Đặt câu hỏi bên lề, trả lời ASK, nhận phản hồi từ clipboard hoặc bật/tắt tính năng trả lời qua mô hình giám sát. |
| `/tree`, `/read <file>`, `/diff`, `/run <command>` | Xem cây thư mục, đọc tệp, xem trạng thái Git và thống kê thay đổi hoặc trực tiếp chạy lệnh của bạn. |
| `/accept` (`/y`), `/deny` (`/n`, `/d`), `/always` (`/a`) | Quyết định cách xử lý yêu cầu RUN đang chờ duyệt. |
| `/allowlist`, `/allowlist remove <number>`, `/allowlist clear`, `/yes [on\|off]` | Quản lý các lệnh đã duyệt hoặc bật/tắt duyệt tự động trong phiên hiện tại. |
| `/config list`, `/config get <key>`, `/config set <key> <value>` | Xem hoặc cập nhật cấu hình dự án. |
| `/refresh log`, `/log tail [N]`, `/log copy`, `/log clean` (`/log strip`), `/log clear` (`/clear log`) | Mở lại, xem, sao chép, lọc hoặc xóa nhật ký trực tiếp. |
| `/buglog`, `/debug` (`/fix-bug`) | Đọc báo cáo lỗi hoặc bắt đầu tác vụ gỡ lỗi. |

## Giao thức phản hồi

[Đặc tả quy trình](Template/.graft/core/rules_spec.py) có năm ví dụ hoàn chỉnh. Đặt toàn bộ phản hồi trong một khối mã `text`, mở và đóng bằng bốn dấu huyền. Mỗi thẻ nằm trên một dòng riêng. Đặt đối số chứa khoảng trắng trong dấu ngoặc kép. Nên giữ mỗi lượt trong 200 dòng. Bộ phân tích từ chối phản hồi vượt quá 600 dòng, tính cả hàng rào mã.

| Thẻ | Ý nghĩa |
| --- | --- |
| `@@@TREE@@@`, `@@@TREE: [dir] [depth]@@@` | Liệt kê cây thư mục. Mặc định là thư mục `.` và độ sâu 2. |
| `@@@READ: path@@@` | Đọc toàn bộ tệp có tối đa 200 dòng. |
| `@@@SLICE: path:start-end@@@` | Đọc tối đa 200 dòng, đánh số từ 1 và tính cả hai đầu. |
| `@@@TAIL: path [N]@@@` | Đọc 1–200 dòng cuối, mặc định 50 dòng. |
| `@@@FIND: pattern [dir_or_file]@@@` | Tìm bằng biểu thức chính quy, mặc định từ thư mục gốc dự án. |
| `@@@WRITE: path@@@` | Tạo mới hoặc ghi đè toàn bộ tệp. |
| `@@@PATCH: path@@@` | Thay thế một hoặc nhiều đoạn, mỗi đoạn cũ phải khớp chính xác một lần. Đặt `<<<SEARCH`, `===` và `>>>` trên từng dòng riêng để phân cách nội dung cũ và mới. |
| `@@@RUN@@@` | Đề xuất chạy một lệnh shell ngắn, tự kết thúc tại thư mục gốc dự án. |
| `@@@UPDATE_GRAFT@@@` | Thay thế các mục trạng thái được gửi lên. Bắt đầu bằng tiêu đề như `## [TRACE]`. |
| `@@@SAY@@@` | Hiển thị thông báo. Lượt chỉ có SAY có thể kết thúc tác vụ. |
| `@@@ASK@@@` | Đặt câu hỏi cuối lượt. GRAFT ghi lại câu trả lời trước khi tiếp tục. Không dùng cùng DONE. |
| `@@@END@@@` | Đóng từng khối WRITE, PATCH, RUN, UPDATE_GRAFT, SAY hoặc ASK. Các hành động còn lại dùng thẻ đơn dòng. |
| `@@@DONE@@@` | Đề nghị kết thúc tác vụ. Đặt thẻ này ở cuối lượt. |

Nếu có WRITE hoặc PATCH, phải có đúng một UPDATE_GRAFT sau các thao tác và trước SAY, ASK hoặc DONE. Chỉ cập nhật những mục liên quan trong SPEC, CONTRACTS, PITFALLS, PLAN, TRACE và ANCHOR. Giữ lại thông tin còn đúng.

GRAFT chấp nhận DONE khi mọi hành động thành công, không còn lỗi kiểm chứng, lượt hiện tại không có thao tác đọc hay RUN bị từ chối và mọi bước trong PLAN đã hoàn tất. Hãy chờ kết quả đọc trước khi đề nghị kết thúc.

Xem [Kiến trúc](docs/ARCHITECTURE.md) để tìm hiểu vòng đời một lượt, quy tắc kiểm tra và cách bàn giao ngữ cảnh.

## Bảo mật và quyền riêng tư

**Rà soát dự án trước khi bắt đầu.** GRAFT có thể ghi hoặc thay thế tệp mà không hỏi xác nhận riêng. Hãy giữ một bản có thể khôi phục và kiểm tra thay đổi bằng Git.

- **Truy cập tệp.** [FileScope](Template/.graft/core/security.py) kiểm tra cả đường dẫn yêu cầu và đường dẫn thực sau khi phân giải theo thư mục gốc và các mẫu `protected_paths` không phân biệt hoa thường. Mặc định có `.env`, `.env.*`, `*.key` và `*.db`. GRAFT chặn đường dẫn bí danh, tệp có liên kết cứng và các thư mục riêng như `.git` và `.graft`. Thao tác đọc có thể truy cập `.graft/logs/bug_report.log` và `.graft/logs/last_run.log`. Dùng `/config get protected_paths` để kiểm tra phạm vi bảo vệ dữ liệu nhạy cảm của dự án.
- **Ba lựa chọn khi duyệt RUN.** `/accept` cho phép chạy một lần. `/deny` bỏ qua lệnh. `/always` lưu nguyên văn lệnh vào `allowed_commands` cho những lần sau. Cùng một lệnh có thể chạy mã khác khi nội dung tệp thay đổi. Dùng `/allowlist` để rà soát danh sách. `/yes on` và `--yes` bỏ qua bước duyệt từng lệnh.
- **Quyền của shell.** Lệnh chạy với quyền tài khoản Windows của bạn, ngoài phạm vi kiểm soát của FileScope. Lệnh có thể truy cập các tệp khác và kết nối mạng. Khi bật `auto_verify` và đã đặt `verify_command`, GRAFT chạy lệnh kiểm chứng sau WRITE hoặc PATCH thành công mà không yêu cầu duyệt RUN. Hãy kiểm tra script và các thành phần phụ thuộc trước khi bật. GRAFT đặt `NoDefaultCurrentDirectoryInExePath=1` cho lệnh shell trên Windows để hạn chế việc tự tìm tệp thực thi trong thư mục hiện tại. Các chương trình có đường dẫn chỉ định rõ hoặc nằm trong PATH vẫn có thể chạy.
- **Dữ liệu gửi đi và lưu lại.** Prompt gồm tác vụ, trạng thái dự án, danh sách tệp và kết quả trước đó, có thể chứa trích đoạn mã nguồn và đầu ra lệnh. Chế độ tự động gửi dữ liệu này cùng tệp đính kèm qua phiên Web AI bạn đã đăng nhập. Ở chế độ bán tự động, bạn gửi dữ liệu khi dán hoặc đính kèm. GRAFT lưu yêu cầu, phản hồi, kết quả đọc, nhật ký lệnh và dữ liệu chẩn đoán trong `.graft/logs/`. Ảnh từ clipboard cũng có thể được lưu tại đây. Clipboard và lịch sử của nó có thể giữ lại nội dung đã sao chép. Tránh đưa nhật ký và trạng thái nhạy cảm của dự án đích vào kho mã nguồn. Che thông tin nhạy cảm trước khi chia sẻ trích đoạn log. Nếu đã cấu hình mô hình giám sát, GRAFT có thể gửi ngữ cảnh tác vụ, phản hồi và dữ liệu chẩn đoán giao diện tới `local_supervisor_url`.

## Kiểm thử

Chạy bộ kiểm thử từ thư mục gốc của kho mã nguồn. [CI](.github/workflows/ci.yml) biên dịch mã mẫu và chạy các bài kiểm thử trên Windows với Python 3.11 và 3.12.

```powershell
python.exe -m unittest discover -s tests -v
```

Xem [Hướng dẫn đóng góp](CONTRIBUTING.md) để biết quy tắc phát triển và [Nhật ký thay đổi](CHANGELOG.md) để xem chi tiết bản phát hành.

## Lộ trình

**v0.9.0** Bản beta công khai trên Windows → **v1.0.0** Chromium CDP trên Linux Desktop + Mô hình giám sát AI cục bộ

**Tác giả** SunShineInEast · [Giấy phép MIT](LICENSE)
