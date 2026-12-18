# Commander Chess AI — Nền tảng Nghiên cứu & Trải nghiệm AI Cờ Tư Lệnh

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-18-61DAFB.svg)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.0-3178C6.svg)](https://www.typescriptlang.org/)
![License](https://img.shields.io/badge/License-MIT-green.svg)

Dự án nghiên cứu, hiện thực hóa và đánh giá thực nghiệm các thuật toán Trí tuệ Nhân tạo đối kháng trên trò chơi chiến thuật **Cờ Tư Lệnh** (*Commander Chess*) — môn cờ quân sự độc đáo của Việt Nam. Hệ thống kết hợp giữa **Game Engine thẩm quyền chuẩn mực**, **hệ sinh thái Tác tử AI đa cấp độ**, **khung thực nghiệm khoa học có khả năng tái lập cao**, cùng **nền tảng Web trực quan đa ngôn ngữ (Tiếng Việt & English)**.

---

## Thông tin Đồ án & Tác giả

* **Đơn vị đào tạo:** Trường Đại học Sài Gòn (Saigon University — SGU), TP. Hồ Chí Minh, Việt Nam
* **Học phần:** Trí Tuệ Nhân Tạo Nâng Cao (Advanced Artificial Intelligence) — Năm học 2026
* **Giảng viên hướng dẫn:** **TS. Đỗ Như Tài** (*dnt@sgu.edu.vn*)
* **Sinh viên thực hiện:** **Ngô Đông Ất** — MSSV: **3123410014**

---

## Cấu trúc repository

Engine quản lý luật và trạng thái ván. Tác tử sử dụng engine để lấy hành động hợp lệ và chọn nước đi. Notebook, log và công cụ tổng hợp nằm trong `research/`. Web và API có thư mục riêng để chạy giao diện và phục vụ ván đấu.

```text
Commander-Chess-AI/
├── AGENTS.md                         # Quy ước phát triển và phạm vi quản lý từng thành phần
├── pyproject.toml                    # Cấu hình cài đặt các gói Python nội bộ
├── pytest.ini                       # Cấu hình kiểm thử
├── docker-compose.yml                # Cấu hình chạy web và API bằng container
├── packages/
│   ├── commander_game_engine_cpp/    # Lõi C++ và mô-đun Pybind11
│   ├── commander_game_engine/        # Engine Python và luật Cờ Tư Lệnh
│   │   ├── board.py                  # Bàn cờ, tọa độ và địa hình
│   │   ├── game_state.py             # Trạng thái, quân cờ và lượt chơi
│   │   ├── actions.py                # Kiểu hành động đơn và lượt tổ hợp
│   │   ├── initial_setup.py          # Thế xuất phát với 19 quân mỗi phe
│   │   ├── move_generator.py         # Sinh hành động hợp lệ
│   │   ├── rules.py                  # Kiểm tra điều kiện của nước đi
│   │   └── engine.py                 # Áp dụng hành động và xác định kết quả ván
│   └── agents/
│       ├── base.py                   # Giao diện chung và thông tin mỗi lần chọn nước
│       ├── agent_protocol.md         # Hợp đồng giữa tác tử và engine
│       ├── random_agent.py           # Level 1 · Random
│       ├── rule_based_agent.py       # Level 2 · Rule-based
│       ├── heuristic_agent.py        # Level 2 · Heuristic CCHEF
│       ├── minimax_agent.py          # Level 3 · Minimax
│       ├── alpha_beta_agent.py       # Level 4 · Alpha–Beta
│       ├── evaluation/              # Các thành phần, trọng số và hàm tổng hợp CCHEF
│       └── tree_exporter.py          # Xuất và vẽ cây tìm kiếm
├── research/
│   ├── requirements.txt              # Phụ thuộc chạy notebook và phân tích
│   ├── experiments/
│   │   ├── 01–06                    # Notebook kiểm thử bàn cờ, luật và engine
│   │   ├── 07–11                    # Notebook đánh giá các tác tử Level 1–4
│   │   ├── 08–11 *_research         # Khảo sát riêng cho từng tác tử
│   │   ├── run_benchmark.py         # Kiểm tra cấu hình và chạy notebook
│   │   └── common/
│   │       ├── experiment_config.yaml # Cấu hình mặc định cho các thí nghiệm
│   │       ├── agent_factory.py      # Khởi tạo tác tử từ cấu hình
│   │       ├── match_runner.py       # Chạy và ghi nhận kết quả một ván
│   │       ├── tournament.py         # Điều phối giải, đổi màu và phân bổ seed
│   │       ├── data_logger.py        # Lưu cấu hình, metadata và log
│   │       ├── metrics.py            # Tổng hợp kết quả và thời gian quyết định
│   │       ├── statistics.py        # Khoảng tin cậy và phân tích độ nhạy
│   │       └── visualization.py     # Vẽ biểu đồ
│   ├── training/                    # Sinh khai cuộc, dữ liệu tự đấu và corpus Texel
│   ├── results/                     # Kết quả cục bộ theo thực nghiệm và lần chạy
│   └── runs/                        # Thư mục log W&B cục bộ
├── apps/
│   ├── web/                         # React, TypeScript và Vite
│   │   └── src/                     # Giao diện chơi, bàn thử luật và chuyển ngôn ngữ
│   └── api/
│       ├── src/main.py               # Điểm chạy FastAPI
│       ├── src/routers/              # Phiên chơi, tác tử, replay và bàn thử luật
│       ├── src/models/               # Kiểu dữ liệu API
│       └── tests/                    # Kiểm thử tích hợp API
├── workers/tournament-runner/        # Khu vực trình chạy giải đấu
├── tests/                           # Kiểm thử engine, tác tử và hàm đánh giá
└── docs/                            # Luật, quyết định, kiến trúc và hợp đồng API
```

## Thực nghiệm DEC-029

Các notebook 01–06 kiểm tra bàn cờ và engine. [EXP-07–11](docs/EXPERIMENTS_07_11.md) đánh giá lần lượt Random, Rule-based, Heuristic CCHEF, Minimax và Alpha–Beta. Bốn notebook có hậu tố `_research` tách các khảo sát của EXP-08–11 khỏi đối đầu chính. EXP-12–14 mới có đề cương.

[Thiết lập chung](research/experiments/common/experiment_config.yaml) dùng 100 thế khai cuộc, đổi màu để mỗi cặp chơi 200 ván trong mỗi chế độ, trần 300 lượt. Báo riêng ván chạm trần, hết giờ và lỗi. Chỉ tính điểm trên ván đã hoàn tất.

### Cài môi trường nghiên cứu

Dùng Python 3.10 trở lên, trình biên dịch C++17 và CMake 3.24 trở lên. Chạy từ thư mục gốc bằng PowerShell. Xem thêm [hướng dẫn kiểm thử C++](packages/commander_game_engine/README.md).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e . -r research/requirements.txt
.\.venv\Scripts\python.exe -m pip install ./packages/commander_game_engine_cpp
.\.venv\Scripts\python.exe -c "import commander_game_engine_native"
```

### Kiểm tra và chạy một cặp đảo màu

Sau khi clone, sinh bộ khai cuộc một lần trước khi chạy thử. Tệp JSON được lưu cục bộ tại `research/datasets/openings/dec029_opening_suite_100.json`. Lệnh `--check` chỉ đọc cấu hình. Lệnh `--smoke` của EXP-07 chạy hai ván.

```powershell
$env:COMMANDER_CHESS_ENGINE = "cpp"
$env:COMMANDER_CHESS_SEARCH = "cpp"
$env:COMMANDER_CHESS_EVALUATOR = "cpp"
.\.venv\Scripts\python.exe research/training/generate_opening_suite.py --seed 20261211
.\.venv\Scripts\python.exe research/experiments/run_benchmark.py 07_test_random_agent --check
.\.venv\Scripts\python.exe research/experiments/run_benchmark.py 07_test_random_agent --smoke
```

### Chạy notebook đầy đủ

**W&B được bật mặc định** với `defaults.tracking_enabled: true` trong [cấu hình thực nghiệm](research/experiments/common/experiment_config.yaml). Khi chạy notebook đầy đủ, hãy đăng nhập W&B để đồng bộ với dự án `vietnamese-commander-chess-ai`. Để chỉ lưu kết quả trên máy, đặt `tracking_enabled: false` trong phần `defaults` trước khi chạy.

```powershell
.\.venv\Scripts\python.exe research/experiments/run_benchmark.py 07_test_random_agent --run
```

Thay `07_test_random_agent` bằng tên notebook bỏ đuôi `.ipynb`. Với EXP-09–11, thêm `--resume RUN_ID` sau `--run` để tiếp tục lần chạy khớp cấu hình và mã nguồn. Nếu mở trực tiếp trong Jupyter, đặt `COMMANDER_CHESS_RUN=1` trước khi khởi động kernel. Xem [hướng dẫn thực nghiệm](docs/EXPERIMENTS_07_11.md) để chuẩn bị dữ liệu Texel và tìm kết quả từng lần chạy.

### Chạy thử tác tử với Python

Đoạn kiểm tra nhanh dùng engine trong bản mã hiện tại. Mỗi tác tử chọn một nước từ thế chuẩn cho từng phe. Minimax và Alpha–Beta dùng độ sâu 1 và ngân sách 16 nút. Tùy chọn `-S` cho phép chạy kiểm tra này riêng với các gói mã nguồn của dự án.

```powershell
@'
import sys
sys.path.insert(0, "packages")

from agents import AlphaBetaAgent, HeuristicAgent, MinimaxAgent, RandomAgent, RuleBasedAgent
from commander_game_engine.engine import apply_action
from commander_game_engine.game_state import Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions

for agent_class, config in (
    (RandomAgent, {}),
    (RuleBasedAgent, {"ruleset_name": "Ruleset_A"}),
    (HeuristicAgent, {"variant": "H6", "enable_compound_lookahead": False}),
    (MinimaxAgent, {"depth": 1, "max_nodes": 16}),
    (AlphaBetaAgent, {"depth": 1, "max_nodes": 16}),
):
    for side in (Player.RED, Player.BLUE):
        state = create_initial_state()
        state.current_player = side
        legal = generate_legal_actions(state)
        action = agent_class(seed=2026, config=config).select_action(state, legal).action
        assert action in legal
        assert apply_action(state, action).accepted
        print(agent_class.__name__, side.name, "OK")
'@ | .\.venv\Scripts\python.exe -S -
```

### Chạy web

Từ thư mục gốc, cài phụ thuộc API và chạy ở cổng 8000.

```powershell
.\.venv\Scripts\python.exe -m pip install -e . -r apps/api/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn apps.api.src.main:app --host 127.0.0.1 --port 8000
```

Ở cửa sổ PowerShell thứ hai, từ thư mục gốc, chạy Vite.

```powershell
cd apps/web
npm.cmd ci
npm.cmd run dev
```

Mở [giao diện web](http://localhost:5173/) hoặc [tài liệu API](http://127.0.0.1:8000/docs).

---

## Tài liệu Kỹ thuật Tham khảo

Để nắm rõ các khía cạnh chuyên sâu của dự án, vui lòng đọc các tài liệu kỹ thuật trong thư mục `docs/`:

* [`docs/GAME_RULES.md`](docs/GAME_RULES.md): Toàn bộ luật Cờ Tư Lệnh (đặc tính quân cờ, tầm bắn, phòng không, quy tắc sông biển, chuyên chở quân).
* [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): Kiến trúc Monorepo, hợp đồng phân quyền và nguyên tắc thiết kế dữ liệu.
* [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md): Hợp đồng giao tiếp chi tiết giữa Web Frontend và Backend API.
* [`packages/agents/agent_protocol.md`](packages/agents/agent_protocol.md): Chuẩn giao thức thiết kế lớp Tác tử AI.
* [`docs/CCHEF_Heuristic_Co_Tu_Lenh.md`](docs/CCHEF_Heuristic_Co_Tu_Lenh.md): Công thức toán học và trọng số của hàm đánh giá CCHEF.
* [`docs/PRD.md`](docs/PRD.md): Yêu cầu kỹ thuật và lộ trình phát triển sản phẩm.

---

## Giấy phép & Bản quyền (License)

Dự án được phân phối dưới giấy phép MIT.
Mọi nghiên cứu và ứng dụng kế thừa xin vui lòng ghi rõ nguồn trích dẫn từ đề tài nghiên cứu môn **Trí Tuệ Nhân Tạo Nâng Cao (2026) — Trường Đại học Sài Gòn**.
