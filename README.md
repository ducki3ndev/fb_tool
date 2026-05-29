# ADB Device Manager

Ứng dụng desktop Python để quét, chọn và quản lý các thiết bị Android đã cắm qua ADB.

## Tính năng

- Quét toàn bộ thiết bị đang kết nối bằng `adb devices -l`
- Hiển thị danh sách thiết bị theo bảng
- Chọn nhiều máy, chọn máy đang bôi đen, bỏ chọn nhanh
- Mở màn hình thiết bị bằng `scrcpy` được tải tự động vào `tools/scrcpy`
- Bật/tắt Wi-Fi bằng ADB
- Cấu hình proxy theo từng thiết bị và lưu ghi chú cục bộ

## Lưu ý

- Ứng dụng này không đọc hoặc quét thông tin tài khoản Facebook đã đăng nhập sẵn trong máy.
- Máy tính cần cài `adb` và thêm vào `PATH`.

## Cài đặt trên Windows

Mở PowerShell tại thư mục project và chạy:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

Nếu không muốn dùng `Activate.ps1`, hãy chạy script trực tiếp bằng môi trường ảo hoặc dùng file `.bat`:

```powershell
.\bootstrap.bat
.\run.bat
```

Hoặc trong PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1
```

## Gợi ý cấu hình

# Cài Android Platform Tools để có `adb`
- `scrcpy` sẽ được tự động tải về khi chạy `bootstrap.ps1` hoặc `bootstrap.bat`
- Nếu muốn tự tải thủ công, hãy chạy lại `bootstrap.bat`
