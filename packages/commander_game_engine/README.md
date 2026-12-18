
# Game Engine — Bộ máy luật Cờ Tư Lệnh

## Mục tiêu

Cung cấp một nguồn xác thực duy nhất cho trạng thái bàn cờ, nước đi hợp lệ và kết quả ván đấu.

## Chạy với Python hoặc C++

Engine dùng Python mặc định. Để bật C++ cho DEC-029, cần trình biên dịch C++17 và CMake 3.24 trở lên. Từ thư mục gốc, chạy trong môi trường Python đã kích hoạt.

```powershell
python -m pip install -e .
python -m pip install ./packages/commander_game_engine_cpp
python -c "import commander_game_engine_native"
$env:COMMANDER_CHESS_ENGINE = "cpp"
```

Đặt biến môi trường trước khi khởi động Python hoặc kernel Jupyter. Để dùng thêm tìm kiếm và hàm đánh giá C++, đặt cả `COMMANDER_CHESS_SEARCH` và `COMMANDER_CHESS_EVALUATOR` thành `cpp`. Chọn `python` cho cả ba biến khi cần đối chiếu hai bản triển khai.

Có thể kiểm thử lõi C++ độc lập với Python bằng CTest.

```powershell
cmake -S packages/commander_game_engine_cpp -B build/engine -DBUILD_TESTING=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build/engine --config Release
ctest --test-dir build/engine -C Release --output-on-failure
```

## Trách nhiệm

- Khởi tạo bàn cờ.
- Biểu diễn trạng thái trò chơi.
- Sinh nước đi hợp lệ.
- Áp dụng nước đi.
- Kiểm tra kết thúc.
- Xác định kết quả.
- Sao chép hoặc tuần tự hóa trạng thái.
- Hỗ trợ phát lại ván đấu.

## API nội bộ dự kiến

Các tên dưới đây chỉ là đề xuất; cần chốt cùng thiết kế thật:

- `initial_state()`
- `legal_actions(state)`
- `apply_action(state, action)`
- `is_terminal(state)`
- `result(state)`
- `serialize_state(state)`

Chỉ bổ sung `clone()` hoặc `undo()` nếu thuật toán và kiến trúc thực sự cần.

## Nguyên tắc

- Chỉ triển khai luật đã xác minh.
- Không để frontend tự xác định nước đi hợp lệ.
- Kiểm tra nước đi trước khi áp dụng.
- Xác định rõ trạng thái ban đầu và trạng thái kết thúc.
- Tránh thay đổi trạng thái gốc ngoài ý muốn.
- Có phiên bản luật hoặc engine để truy xuất nguồn gốc thực nghiệm.

## Kiểm thử bắt buộc

- Trạng thái ban đầu.
- Nước đi hợp lệ và không hợp lệ.
- Di chuyển và ăn quân.
- Các luật đặc biệt đã xác minh.
- Điều kiện thắng, thua và hòa.
- Trạng thái kết thúc.
- Tính nhất quán khi tuần tự hóa.
- Các trường hợp biên.
