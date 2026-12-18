# Thực nghiệm EXP-07 đến EXP-11

## Chọn notebook

Dùng [hướng dẫn cài đặt và sinh bộ khai cuộc](../README.md) trước khi chạy. Cả chín cấu hình lấy thông số DEC-029 từ [experiment_config.yaml](../research/experiments/common/experiment_config.yaml). Tên cấu hình là tên file bỏ đuôi `.ipynb`. Notebook chính đo kết quả đối đầu. Các notebook có hậu tố `_research` dành cho khảo sát riêng.

| EXP | Đối đầu chính | Nghiên cứu |
| --- | --- | --- |
| 07 | [Random](../research/experiments/07_test_random_agent.ipynb) tự đấu, kiểm tra tính hợp lệ, seed và phân phối chọn nước. | Không có notebook riêng. |
| 08 | [Ruleset A và B](../research/experiments/08_test_rules_agent.ipynb) lần lượt gặp Random. | [So sánh A và B](../research/experiments/08_test_rules_agent_research.ipynb) để đánh giá ảnh hưởng của Luật 3. |
| 09 | [Heuristic CCHEF](../research/experiments/09_test_heuristic_agent.ipynb) dùng `selected_evaluator` để đấu với Random và Ruleset A. | [Texel và PST](../research/experiments/09_test_heuristic_agent_research.ipynb) dùng dữ liệu tự đấu để hiệu chỉnh và phân tích các thành phần CCHEF. |
| 10 | [Minimax độ sâu 2](../research/experiments/10_test_minimax_agent.ipynb) gặp Random, Ruleset A và Heuristic. | [Khảo sát Minimax](../research/experiments/10_test_minimax_agent_research.ipynb) theo độ sâu, ngân sách và cấu hình tìm kiếm. Có chế độ Texel trên nút lá. |
| 11 | [Alpha–Beta độ sâu 3](../research/experiments/11_test_alphabeta_agent.ipynb) gặp ba đối thủ của EXP-10 và Minimax độ sâu 2. | [Khảo sát Alpha–Beta](../research/experiments/11_test_alphabeta_agent_research.ipynb) theo độ sâu, thứ tự nước đi, ngân sách và các tùy chọn cắt tỉa. |

## Cách chạy và nơi lưu kết quả

- Notebook mặc định chọn engine C++ qua Pybind11. Mở kernel mới sau khi đổi backend để các biến môi trường có hiệu lực trước khi import.
- Mỗi cặp trong benchmark và ablation chính thức chơi 200 ván cho mỗi chế độ, với 100 thế khai cuộc và hai lượt phân màu ở mỗi thế. Trần mỗi ván là 300 lượt. Chế độ `controlled` giới hạn 1.000 ms mỗi quyết định.
- Chạy `python research/experiments/run_benchmark.py 07_test_random_agent --check` từ thư mục gốc để xem cấu hình. Đổi `--check` thành `--smoke` để thử hai ván hoặc `--run` để chạy notebook đầy đủ.
- YAML mặc định bật W&B cho notebook qua `tracking_enabled: true`. Đổi giá trị thành `false` trong `defaults` nếu chỉ lưu kết quả cục bộ. Không lưu khóa truy cập trong YAML hay notebook.
- Mỗi lần chạy ghi vào `research/results/<experiment_id>/<run_id>/`. Thư mục `01_metadata/` lưu cấu hình, phiên bản và lịch các cặp. `02_tables/` chứa các bảng như `games.csv`, `moves.csv` và `pair_results.csv` khi có đối đầu. Hình, cây tìm kiếm và bản ghi ván lần lượt nằm ở `03_figures/`, `04_tree_traces/` và `05_records/`.
- Khi `--run` hoàn tất, CLI xuất báo cáo vào `research/results/html_reports/` và lưu bản notebook có đầu ra trong `06_executed_notebook/` của lần chạy nếu xác định được thư mục đó. Với EXP-09–11, dùng `--run --resume RUN_ID` khi cấu hình, mã nguồn và backend khớp lần trước.

## Hiệu chỉnh CCHEF

### Chọn CCHEF bằng Texel

1. Dùng `09_test_heuristic_agent_research` với `cchef_stage: tuning` sau khi đã tạo `texel_corpus_manifest`. So sai số validation của H6 trước và sau fit. Nếu có corpus PST, notebook xuất thêm ứng viên Texel một/hai pha và lưu checksum từng nguồn. So trực tiếp các ứng viên trên cùng bộ mẫu nếu cần xếp hạng chung.
2. Đọc đóng góp có trọng số, clipping và chênh lệch sai số khi bỏ từng thành phần, cùng các ca thế chiến thuật. Đây là bằng chứng về khả năng dự báo và cấu tạo điểm. Sức chơi của evaluator đã chọn được đo ở giai đoạn sau.
3. Sau khi duyệt ứng viên, cập nhật `selected_evaluator` từ `candidate_configs.json` và chạy `09_test_heuristic_agent` với `cchef_stage: test`. Lịch test chỉ gồm ứng viên đó gặp Random và Ruleset A. EXP-10/11 vẫn dùng chung cấu hình đã duyệt.

### Đầu vào của fit Texel H6

Cấu hình nghiên cứu EXP-09 đọc `research/datasets/texel/dec029_v1/static_manifest.json`. Tệp này cần có `rules_version: "DEC-029"`, `perspective: "red"`, `samples_csv` và `samples_sha256`. File CSV cùng thư mục hoặc tại đường dẫn tương đối ghi trong manifest có các cột `split,game_id,state_hash,result_status,red_result,M,K,Q,P,C,D,T`. Hai tập được đọc là `tuning` và `validation`. Chỉ nhận ván hoàn tất, với kết quả từ góc nhìn Đỏ là `1,0.5,0`. Điểm đặc trưng là điểm thô trước khi chia scale và clip.

Bộ fit dùng tập tuning để tìm hệ số logistic và trọng số tĩnh H6, rồi báo sai số validation. Corpus test giữ bên ngoài file fit. Để tạo dữ liệu mới, xem tham số và ngân sách tự đấu bằng `python research/training/generate_texel_corpus.py static --help`, sau đó chạy lệnh với các tham số đã chọn và bỏ `--help`. Dữ liệu sinh ra được lưu cục bộ.

### Xây dựng evaluator và đồ thị trong EXP-09

- **E2 · Chẩn đoán:** `cchef_diagnostic_states.json` lưu dữ liệu tái tạo thế. `cchef_components_by_position.csv` lưu $X$, $X/b$, giá trị đã clip, trọng số và đóng góp có dấu $w_X\hat X$. `cchef_components_by_phase.csv` và `cchef_h6_component_correlations.csv` tổng hợp độ lớn, tỷ lệ clipping và tương quan trên các thế chẩn đoán. `figures/cchef_component_contributions.png` vẽ trung bình độ lớn đóng góp theo ứng viên.
- **E3 · Ablation trên validation:** `texel_feature_contributions.csv` và `figures/texel_feature_ablation.png` lưu chênh sai số khi bỏ M/K/Q/P/C/D/T khỏi H6 đã fit. Giữ bộ mẫu và hệ số logistic, chuẩn hóa lại trọng số còn lại. Giá trị dương cho thấy bỏ thành phần làm tăng sai số.
- **E4 · PST tùy chọn:** khi có corpus PST, so khởi tạo và kết quả fit hệ số của H6 kết hợp PST một pha và hai pha. Lấy hàng theo hướng Đỏ, giữ cột khi đối xứng cho Xanh. Quân được chở chưa nhận điểm PST. Trong H6, PST thay phần thưởng vị trí tĩnh của các loại đã có bảng.
- **E5 · Texel PST tùy chọn:** `pst_texel_corpus_manifest` dùng cùng quy ước corpus tĩnh và cần CSV thêm cột `state_json` là JSON của `native_backend.encode_state`. Fit hệ số nhân cho từng loại quân và pha trên bảng khởi tạo, giữ cố định trọng số CCHEF và scale. Hệ số có miền thử [0,3], phạt bình phương độ lệch khỏi 1 với hệ số 0,001. Mỗi biến thể một/hai pha có báo cáo hệ số, checksum, sai số validation và cấu hình riêng. Chỉ evaluator được chọn đi vào lịch test.

### Texel trên lá Minimax trong EXP-10

- Trong `10_test_minimax_agent_research`, đổi `minimax_stage` từ `benchmark` sang `texel_validation` để chạy khảo sát Texel. Xem cách tạo `texel_leaf_corpus_manifest` bằng `python research/training/generate_texel_corpus.py minimax_leaf --help`. Manifest yêu cầu `sample_kind: "minimax_leaf"`, `rules_version: "DEC-029"`, `perspective: "red"`, `samples_csv`, `samples_sha256` và `search_profile` do `common.texel.minimax_profile(...)` xác định từ cấu hình Minimax đối chứng. Bắt buộc khớp depth, shortlist, ngân sách lá, tie-break và hash evaluator nhập từ EXP-09. CSV dùng schema Texel, với `opening,middlegame,endgame` nếu evaluator chọn là H7.
- Corpus phải chứa các lá chưa kết thúc do Minimax cấu hình đã khóa sinh ra từ các ván DEC-029 đã kết thúc hợp lệ. Chia tuning/validation theo ván hoặc cặp ván. Mục này đọc corpus đã chuẩn bị. Việc thu lá từ ván self-play và phát hành corpus là bước dữ liệu riêng.
- Notebook fit lại phần trọng số đang bật trên lá cố định. Sau đó đối đấu **Minimax Texel vs Minimax dùng evaluator EXP-09** trên lịch seed validation riêng, giữ nguyên độ sâu, ngân sách và shortlist. Sức chơi trong cây được đo qua đối đấu, bên cạnh sai số dự đoán trên lá.
- Lưu `minimax_texel_candidate.json`, `minimax_texel_comparison_configs.json`, `minimax_texel_validation.csv`, các ván/nước đi, `minimax_texel_component_contributions.csv` và các hình `minimax_texel_component_contributions.png`, `minimax_texel_validation_score.png` khi có ván hợp lệ. Cấu hình mới vẫn là ứng viên. Benchmark chính và EXP-11 tiếp tục đọc `selected_evaluator` để so thuật toán trên cùng evaluator.
