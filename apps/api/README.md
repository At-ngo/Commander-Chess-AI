
# Backend API

## Mục tiêu

Cung cấp API cho giao diện web, quản lý phiên chơi, gọi AI, lưu dữ liệu và phục vụ thống kê.

## Công nghệ

- Python.
- FastAPI.
- Pydantic để kiểm tra dữ liệu.
- SQLite ban đầu; có thể chuyển sang PostgreSQL khi cần.

## Trách nhiệm

- Tạo và truy xuất phiên chơi.
- Kiểm tra yêu cầu và nước đi.
- Gọi game engine để lấy trạng thái hợp lệ.
- Gọi agent để lựa chọn nước đi.
- Trả kết quả và trạng thái cho frontend.
- Lưu các ván đấu được chọn để lưu.
- Cung cấp API xem lại và thống kê.
- Ghi log lỗi có ích cho việc gỡ lỗi.

## Quy tắc

- Không tin trạng thái bàn cờ do client gửi lên.
- Không cho phép agent tự vượt qua kiểm tra của engine.
- Không tính trận lỗi hoặc chưa hoàn thành như trận thắng.
- Không chặn lâu các yêu cầu chơi thông thường để chờ một giải đấu lớn.
- Tách xử lý giải đấu dài khỏi luồng request thông thường khi cần.
- Không ghi secrets vào log.

## Trọng số dùng khi chơi

Heuristic, Minimax độ sâu 2 và Alpha-Beta độ sâu 2, 3 hoặc 6 dùng chung bộ trọng số `H6_texel` của DEC-029. `H6` là tên biến thể CCHEF trong engine. Mã `weight_config_id` phân biệt bộ trọng số Texel với các lần chạy trước.

API dùng [bản cấu hình cố định](src/services/texel.py) để phục vụ ván đấu độc lập với môi trường nghiên cứu. Khi đổi bộ trọng số đã duyệt, cập nhật bản này theo `selected_evaluator.evaluator` trong [cấu hình thực nghiệm](../../research/experiments/common/experiment_config.yaml). Chạy `python -m pytest apps/api/tests/test_agents.py` từ thư mục gốc để đối chiếu toàn bộ cấu hình và kiểm tra trọng số thực tế trong `event.details.telemetry` của từng tác tử.

### Alpha-Beta độ sâu 6

`ALPHA_BETA_D6_AGENT` dùng [cấu hình tìm kiếm](src/services/alpha_beta.py) `lmr_compound2_depth6` của EXP-11. Tác tử tìm sâu dần đến 6 với trần 200.000 nút, không giới hạn danh sách ứng viên ở gốc. `completed_depth` ghi độ sâu đã hoàn tất, có thể thấp hơn `depth` khi đạt giới hạn nút, thời gian hoặc tìm được nước kết thúc ván.

Để bật lựa chọn này, cài [engine C++](../../packages/commander_game_engine/README.md) có hỗ trợ `supports_profiled_search`, rồi khởi động API từ thư mục gốc bằng PowerShell.

```powershell
$env:COMMANDER_CHESS_ENGINE = "cpp"
$env:COMMANDER_CHESS_SEARCH = "cpp"
$env:COMMANDER_CHESS_EVALUATOR = "cpp"
.\.venv\Scripts\python.exe -m uvicorn apps.api.src.main:app --host 127.0.0.1 --port 8000
```

Nếu thiếu hỗ trợ này, danh mục không liệt kê d=6 và API trả `AGENT_NOT_FOUND` khi yêu cầu d=6.

## Kiểm thử

- Kiểm thử dữ liệu đầu vào.
- Kiểm thử endpoint.
- Kiểm thử lỗi và trạng thái không hợp lệ.
- Kiểm thử lưu và truy xuất dữ liệu.
- Kiểm thử tích hợp với engine và agent.
