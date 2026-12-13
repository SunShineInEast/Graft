# GRAFT Project Rules (Codex Instructions)

## 1. Mục tiêu dự án
Xây dựng GRAFT — công cụ điều phối lập trình cục bộ (Web-Brain – Local-Hands) bằng Python, kết nối Web AI (Gemini, ChatGPT, Qwen) với thư mục dự án trên Windows thông qua file trạng thái `.graft/GRAFT.md`.

## 2. Luật về thư mục (Bắt buộc tuân thủ)
- `Template/.graft/`: Là mã nguồn chính thức duy nhất của GRAFT. Mọi tính năng mới phải được viết tại đây.
- `sandbox/`: Là môi trường thử nghiệm tạm thời. Tuyệt đối không viết code nguồn của GRAFT trực tiếp trong `sandbox/`. Khi cần test, hãy xóa `sandbox/`, tạo lại, copy `Template/.graft` vào `sandbox/.graft` và chạy kiểm thử tại đó.
- Không tự ý tạo thêm thư mục ngoài cấu trúc đã định nghĩa (`core/`, `drivers/`, `logs/`).

## 3. Luật chất lượng code & Bảo trì
- **Giới hạn độ dài:** Mỗi file `.py` không vượt quá **200 dòng**. Nếu vượt quá, bắt buộc tách module theo đúng chức năng.
- **Không phụ thuộc ngoài ở lõi:** Chỉ dùng thư viện chuẩn của Python (`pathlib`, `json`, `re`, `subprocess`, `argparse`, `shutil`, `time`). Không cài package ngoài cho Phase 1 và Phase 2.
- **Chuẩn Windows:** Luôn dùng `pathlib.Path` cho đường dẫn và `encoding="utf-8"` cho mọi thao tác đọc/ghi file.
- **Cấu hình `settings.json`:** Mọi thiết lập phải đọc/ghi qua `core/config.py`. Nếu file thiếu key nào, tự động điền giá trị mặc định thay vì báo lỗi crash.

## 4. Quy trình làm việc của Codex
- Làm theo từng Phase được yêu cầu, không ôm đồm tính năng của Phase sau.
- Sau khi viết code xong ở `Template/`, luôn chạy kiểm thử thực tế trong `sandbox/` và báo cáo rõ kết quả từng bước.
