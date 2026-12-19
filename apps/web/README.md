
# Giao diện web

## Mục tiêu

Xây dựng giao diện web cho phép chơi Cờ Tư Lệnh, xem lại ván đấu và theo dõi kết quả thực nghiệm.

## Công nghệ

- React.
- TypeScript.
- Vite.
- Thư viện giao diện và i18n được chọn dựa trên nhu cầu thực tế.

## Các trang

- Dashboard: tổng quan hệ thống.
- Play: bàn cờ và chơi với AI.
- Replays: danh sách và trình phát lại ván đấu.
- Statistics: biểu đồ và thống kê.
- Rules: bàn kiểm thử tương tác và cẩm nang luật chơi.
- Research: chỉ bổ sung khi có nhu cầu quản lý thực nghiệm trên web.

## Chọn AI dùng trọng số Texel

Trong **Bàn cờ** và **AI vs AI**, các lựa chọn Heuristic, Minimax độ sâu 2 và Alpha-Beta độ sâu 2, 3 hoặc 6 đều dùng H6 Texel. API tính nước đi. Nếu tác tử gặp lỗi, ván dừng ở trạng thái hiện tại để người chơi thử lại.

Khi [API hỗ trợ tìm kiếm C++](../api/README.md#alpha-beta-độ-sâu-6), chọn **Alpha-Beta d=6 · H6 Texel** hoặc mở web với tham số `?opponent=ALPHA_BETA_D6_AGENT` để cầm Đỏ và đi trước. Bàn cờ hiển thị độ sâu đạt được sau nước đi của AI. Mức 6 là mục tiêu. Tác tử có thể dừng sớm khi đạt 200.000 nút hoặc hết thời gian được cấp.

Biên bản JSON ghi `weight_config_id` theo từng quyết định của AI khi API cung cấp trường này. Các báo cáo thực nghiệm và biên bản mẫu cũ giữ nguyên cấu hình ban đầu.

## Bàn kiểm thử luật

Khởi chạy API và web, rồi mở **Luật chơi**. Chọn quân trong thế chuẩn hoặc chọn một thế theo loại quân. Bấm ký hiệu trên bàn hoặc chọn hành động bằng bàn phím. Với thế có sẵn, **Thử nước** so sánh kết quả thực của engine với kỳ vọng của ca. **Đặt lại thế** khôi phục thế ban đầu, kể cả phe đến lượt và quân đang được cõng.

Mã engine ở đầu bàn thử là dấu vân tay của mã nguồn engine Python đang phục vụ web. Ca kiểm thử dùng phiên tạm trong bộ nhớ API. Nếu phiên hết hạn hoặc API khởi động lại, chọn **Mở lại thế**.

## Bộ chọn ngôn ngữ

Đặt bộ chọn ngôn ngữ ở góc trên bên phải của thanh điều hướng chính.

Ngôn ngữ:
- Tiếng Việt (`vi`)
- English (`en`)

Yêu cầu:
- Có nhãn dễ hiểu; có thể dùng menu thả xuống.
- Chuyển ngôn ngữ không cần tải lại trang.
- Lưu lựa chọn để giữ nguyên sau khi tải lại.
- Mặc định Tiếng Việt khi chưa có lựa chọn được lưu.
- Dịch toàn bộ nội dung giao diện, kể cả lỗi, biểu mẫu, hộp thoại, thông báo, trạng thái chờ và biểu đồ.
- Không chỉ dịch menu điều hướng.
- Không hardcode nội dung dịch rải rác trong component.
- Có kiểm thử cho thao tác đổi ngôn ngữ và lưu lựa chọn.

## Quy tắc giao diện

- Dùng API làm nguồn dữ liệu.
- Bàn chơi hiển thị `legal_actions` của đúng phiên bản ván. Khi mất kết nối, dùng **Kết nối lại** để tải trạng thái phiên từ FastAPI. Bản giả lập không tiếp quản ván đang chơi.
- Không tự tạo kết quả thắng thua để làm đẹp dashboard.
- Hiển thị rõ trạng thái tải, lỗi và dữ liệu trống.
- Phân biệt tác tử khả dụng và tác tử chưa triển khai.
- Hỗ trợ màn hình nhỏ và bàn phím khi phù hợp.
- Bàn cờ phải phản ánh trạng thái thật từ game engine.

## Tiêu chí nghiệm thu

- Có thể bắt đầu và hoàn thành ván chơi qua web.
- Có thể chọn AI khả dụng.
- Có thể đổi qua lại Tiếng Việt và English.
- Có thể xem ván đã lưu và thống kê thật.
- Các lỗi từ API được xử lý rõ ràng.
