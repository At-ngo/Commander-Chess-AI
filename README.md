# Commander Chess AI — Nền tảng Nghiên cứu & Trải nghiệm AI Cờ Tư Lệnh

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-18-61DAFB.svg)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.0-3178C6.svg)](https://www.typescriptlang.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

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
│   │   └── common/
│   │       ├── experiment_config.yaml # Cấu hình mặc định cho các thí nghiệm
│   │       ├── agent_factory.py      # Khởi tạo tác tử từ cấu hình
│   │       ├── match_runner.py       # Chạy và ghi nhận kết quả một ván
│   │       ├── tournament.py         # Điều phối giải, đổi màu và phân bổ seed
│   │       ├── data_logger.py        # Lưu cấu hình, metadata và log
│   │       ├── metrics.py            # Tổng hợp kết quả và thời gian quyết định
│   │       ├── statistics.py        # Khoảng tin cậy và phân tích độ nhạy
│   │       └── visualization.py     # Vẽ biểu đồ
│   ├── results/                     # Bảng minh chứng CSV và kết quả chi tiết cục bộ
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

## Benchmark bốn level

Dự án dùng engine Python cho **Cờ Tư Lệnh Cơ bản – Tổng lực**, bàn 11 × 12 giao điểm và 19 quân mỗi phe. Các phân tích dưới đây gồm bốn level, với Rule-based và H6 là hai baseline ở Level 2.

| Level | Tác tử | Phạm vi thực nghiệm |
| --- | --- | --- |
| 1 | Random | Chọn ngẫu nhiên trong tập hành động hợp lệ. Thực nghiệm 07 dùng Random tự đấu. |
| 2 | Rule-based và Heuristic CCHEF | So sánh `Ruleset_A`, `Ruleset_B` trong thực nghiệm 08. Thực nghiệm 09 khảo sát H1–H7 và trọng số, với H6 là baseline cho tìm kiếm. |
| 3 | Minimax | Độ sâu 2 trong các đối đầu chính với Random, `Ruleset_A` và `Heuristic_H6`. Có khảo sát độ sâu và ngân sách nút. |
| 4 | Alpha–Beta | Độ sâu 2 trong các đối đầu chính với Random, `Ruleset_A`, `Heuristic_H6` và `Minimax_d2`. Có khảo sát độ sâu 3, sắp xếp nước và ngân sách nút. |

### Cấu hình thực nghiệm tháng 11/2026

- Các run dùng thế xuất phát chuẩn, `side_balance=true` để đổi màu và seed cơ sở `2026`. Danh sách seed trong cấu hình là `2026, 42, 0, 7, 123, 1337, 2024, 2025, 3407, 9999`. Seed có thể lặp giữa các cặp.
- Trần thực nghiệm là **200 lượt**, với `draw_on_max_turns=false`. Bộ chạy dùng cấu hình riêng của tác tử trong `default` và đặt giới hạn nghiêm **1.000 ms mỗi quyết định** trong `controlled`. Xem tham số riêng của từng đối đầu và khảo sát trong notebook tương ứng. CSV minh chứng ghi phiên bản luật, commit, seed, chế độ và giới hạn thực nghiệm.
- Thực nghiệm 07 ghi **DEC-020**, còn 08–11 ghi **DEC-021**. Cả năm metadata ghi `is_dirty: true`. Các commit bên dưới là mốc nền. Có thể đối chiếu số liệu từ log, còn việc tái lập chính xác từng ván từ commit nền chưa được xác nhận.

### Kết quả đối chiếu từ log từng ván

Tổng dưới đây gồm các đối đầu chính và khảo sát của mỗi run. Số đếm từ `games.csv` cục bộ khớp với `pair_results.csv` theo chế độ và cặp tác tử. Cột **Hoàn tất** gồm các ván có kết quả thắng, hòa hoặc thua.

**Minh chứng trên GitHub:** [`wandb_experiment_log.csv`][evidence] có 147 dòng tổng hợp theo cấu hình đối đầu, gồm số ván, thắng–hòa–thua, trạng thái kết thúc, thời gian quyết định, cấu hình chung và link W&B. Thực nghiệm 07–08 dùng một link W&B cho cả đợt. Thực nghiệm 09–11 ghi link theo ID trong danh mục run. Kết quả từng ván và từng nước đi lưu cục bộ trong `research/results/`.

| Thực nghiệm | Luật / commit nền | Tổng | Hoàn tất | Chạm trần | Hết giờ | Lỗi | Minh chứng |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 07 · Random | `DEC-020` / `95a20ce` | 400 | 24 | 376 | 0 | 0 | [Notebook](research/experiments/07_test_random_agent.ipynb) · [W&B][w07] |
| 08 · Rule-based | `DEC-021` / `3446775` | 1.280 | 908 | 364 | 8 | 0 | [Notebook](research/experiments/08_test_rules_agent.ipynb) · [W&B][w08] |
| 09 · Heuristic CCHEF | `DEC-021` / `6d13556` | 10.720 | 6.070 | 4.623 | 27 | 0 | [Notebook](research/experiments/09_test_heuristic_agent.ipynb) · [W&B H6][w09] |
| 10 · Minimax | `DEC-021` / `39a40de` | 1.440 | 1.053 | 355 | 32 | 0 | [Notebook](research/experiments/10_test_minimax_agent.ipynb) · [W&B Default][w10] · [W&B Controlled][w10ctrl] |
| 11 · Alpha–Beta | `DEC-021` / `5ed9085` | 1.960 | 1.385 | 562 | 13 | 0 | [Notebook](research/experiments/11_test_alphabeta_agent.ipynb) · [W&B Default][w11] · [W&B Controlled][w11ctrl] |

- **Minimax gặp Random, `default`.** Thắng 199 ván, 1/200 ván chạm trần. [W&B][w10]
- **Alpha–Beta gặp Minimax, `default`.** Cả 200 ván chạm trần lượt, nên phép đối đầu này chưa phân định được sức chơi. [W&B][w11mmx]
- **Thời lượng Minimax, `controlled`.** Tổng thời lượng từng ván của 600 ván là 9 giờ 41 phút. Thời gian chờ phụ thuộc số tiến trình chạy song song. Có thể cộng cột `duration_sum_sec` cho các dòng EXP-10 ở chế độ `controlled`. [CSV minh chứng][evidence]

Xem [trang dự án Commander Chess AI trên W&B](https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai?nw=nwuserngodongat2005) để duyệt các run. Người đọc có thể dùng [CSV minh chứng][evidence] nếu W&B yêu cầu đăng nhập hoặc quyền workspace.

## Tiến trình thực nghiệm khoa học

| Giai đoạn | Notebook | Nội dung kiểm tra |
| --- | --- | --- |
| 01–03 · Mô hình hóa | [Bàn cờ](research/experiments/01_board_testing.ipynb) · [Trạng thái](research/experiments/02_game_state_testing.ipynb) · [Hành động](research/experiments/03_action_testing.ipynb) | Tọa độ, địa hình, dữ liệu quân cờ, tính nhất quán của trạng thái và kiểu hành động. |
| 04–06 · Kiểm thử engine | [Luật](research/experiments/04_rules_testing.ipynb) · [Sinh nước](research/experiments/05_move_generator_testing.ipynb) · [Chuyển trạng thái](research/experiments/06_engine_testing.ipynb) | Hành động hợp lệ, kết quả sau nước đi, lượt tổ hợp và điều kiện kết thúc ván. |
| 07–08 · Baseline | [Random](research/experiments/07_test_random_agent.ipynb) · [Rule-based](research/experiments/08_test_rules_agent.ipynb) | Random tự đấu để có mốc đối chiếu theo màu. So sánh các bộ ưu tiên của Rule-based với Random và với nhau. |
| 09 · Hàm đánh giá | [Heuristic CCHEF](research/experiments/09_test_heuristic_agent.ipynb) | So sánh H1–H7, khảo sát trọng số và đóng góp của các nhóm đặc trưng. |
| 10–11 · Tìm kiếm đối kháng | [Minimax](research/experiments/10_test_minimax_agent.ipynb) · [Alpha–Beta](research/experiments/11_test_alphabeta_agent.ipynb) | Đối đầu với baseline, đo thời gian quyết định và số nút. Khảo sát độ sâu, ngân sách nút và sắp xếp nước. |

Quy trình đánh giá trong các notebook 07–11:

1. **Kiểm tra chức năng trước khi đấu.** Chạy các ca luật và kiểm tra nước do tác tử chọn thuộc danh sách hợp lệ. Phép kiểm tra lặp với seed cố định nhằm kiểm tra một lượt chạy ngắn theo kịch bản đã chọn.
2. **Chạy đối đầu đổi màu.** Lưu seed, cấu hình từng tác tử và chế độ `default` hoặc `controlled`. Khi đọc kết quả, đối chiếu số thắng, hòa, thua với số ván hoàn tất và báo riêng ván chạm trần, hết giờ hoặc lỗi.
3. **Tách từng thay đổi để đo.** Các khảo sát thay đổi nhóm đặc trưng, trọng số, độ sâu, ngân sách nút hoặc sắp xếp nước. Đọc tên cấu hình trong bảng cặp đấu để xác định tham số nào được thay đổi.
4. **Tổng hợp và kiểm tra minh chứng.** Lưu log mỗi ván, cấu hình, metadata môi trường và bảng cặp đấu. Dùng notebook để dựng biểu đồ và xem chi tiết thời gian quyết định, số nút hoặc khoảng tin cậy khi có. Dùng CSV để kiểm tra mẫu số của từng kết quả.

## Hướng dẫn chạy

### Cài môi trường nghiên cứu

Từ thư mục gốc trên Windows PowerShell, dùng Python 3.10 trở lên.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e . -r research/requirements.txt jupyterlab
```

### Kiểm tra số liệu từ CSV minh chứng

Đoạn này dùng thư viện chuẩn Python để kiểm tra số đếm mỗi dòng và tính lại tổng trong README từ bản CSV trên GitHub.

```powershell
@'
import csv
from collections import Counter, defaultdict
from pathlib import Path

fields = ("games_completed", "truncated_games", "timeout_games", "error_games")
totals = defaultdict(Counter)
path = Path("research/results/wandb_experiment_log.csv")
with path.open(encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f):
        counts = {field: int(row[field]) for field in fields}
        assert sum(counts.values()) == int(row["total_games"]), row["pair_index"]
        assert sum(int(row[k]) for k in ("wins_a", "draws", "losses_a")) == counts["games_completed"]
        totals[row["experiment"]].update(counts)
for exp, counts in totals.items():
    print(exp, "total_games", sum(counts.values()), dict(counts))
'@ | .\.venv\Scripts\python.exe -
```

### Chạy thử tác tử và mở notebook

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

Mở notebook bằng `.\.venv\Scripts\python.exe -m jupyterlab`, rồi chọn thực nghiệm 07–11 trong bảng. Để tạo run mới trong notebook hỗ trợ resume, đặt `RESUME_RUN_ID=None`, đặc biệt ở thực nghiệm 10 và 11. Nếu notebook có biến `USE_WANDB`, đặt `USE_WANDB=False` để chạy cục bộ. Giữ đầu ra của mỗi run trong thư mục riêng.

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

[evidence]: research/results/wandb_experiment_log.csv
[w07]: https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai/runs/tbd8g8k6
[w08]: https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai/runs/jvl774qs
[w09]: https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai/runs/r6d8ezmg
[w10]: https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai/runs/efhrzsm2
[w10ctrl]: https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai/runs/gniyvo6s
[w11]: https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai/runs/tj2gb0wp
[w11ctrl]: https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai/runs/1mpr5f3s
[w11mmx]: https://forge.coreweave.com/wandb/ngodongat2005-st-george-s-university/commander-chess-ai/runs/kx8o3u6y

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

Dự án được phân phối dưới giấy phép [MIT License](LICENSE).  
Mọi nghiên cứu và ứng dụng kế thừa xin vui lòng ghi rõ nguồn trích dẫn từ đề tài nghiên cứu môn **Trí Tuệ Nhân Tạo Nâng Cao (2026) — Trường Đại học Sài Gòn**.
