# Quy tắc làm việc trong workspace Bot_discord

1. **Chạy kiểm thử trước khi hoàn tất:** Sau khi chỉnh sửa code, chạy bộ kiểm thử bằng `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`.
2. **Tự động khởi động lại bot:** Sau khi sửa code bot và kiểm thử đạt, tắt các tiến trình `main.py` đang chạy cũ rồi chạy lại `start.bat`.
3. **Tự động `git commit` và `git push`:** Khi hoàn tất thay đổi, tự động stage các file đã sửa (không commit `.env`, `wingsbeat.sqlite3`, hay file tạm), tạo commit rõ ràng và `git push` lên `origin/main`.
