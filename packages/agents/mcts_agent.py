# packages/agents/mcts_agent.py
"""Level 5 Agent — Monte Carlo Tree Search (MCTS) Agent cho Cờ Tư Lệnh.

Tuân thủ giao thức tác tử tại `agent_protocol.md` và kế hoạch nghiên cứu (§3.2, §3.5):
- Triển khai đầy đủ 4 giai đoạn chuẩn của thuật toán MCTS:
  1. Selection (Chọn lọc): Duyệt cây từ nút gốc xuống nút lá bằng công thức UCT
     UCT_i = Q_i + c * sqrt(ln(N_parent) / N_i) với c = sqrt(2) ~ 1.414.
  2. Expansion (Mở rộng): Tạo nút con mới từ các nước đi hợp lệ chưa được thử.
     Tích hợp Sắp xếp nước đi (Move Ordering: MVV-LVA, pháo kích, ăn quân) và lọc top-k
     ứng viên tiềm năng nhất để mở rộng trước.
  3. Leaf Evaluation / Simulation (Lượng giá lá / Mô phỏng):
     Nhận diện trạng thái kết thúc ván (tiêu diệt Tư lệnh) đạt phần thưởng tuyệt đối 1.0/0.0.
     Trạng thái chưa kết thúc được lượng giá qua hàm chuẩn H6 kết hợp hàm Sigmoid
     r = 1 / (1 + exp(-score / 30)) ánh xạ về khoảng [0, 1].
  4. Backpropagation (Lan truyền ngược): Cập nhật số lượt thăm (visits) và điểm tích lũy
     (value_sum) từ nút lá ngược lên nút gốc, xử lý chuẩn xác đảo góc nhìn người chơi.
- Chọn nước đi hành động cuối cùng: Robust Child (nút có số lượt thăm N cao nhất).
- Hỗ trợ kiểm soát ngân sách: `num_simulations`, `time_budget_ms`, `c_puct`, `max_depth`.
- Đo lường và ghi nhận telemetry đầy đủ: `simulations_count`, `decision_time_ms`,
  `simulations_per_second`, `max_depth_reached`, `tree_size`, `chosen_action_visits`, `chosen_action_q`.
"""

from __future__ import annotations

from copy import deepcopy
import math
import time
from typing import Any

from commander_game_engine.actions import ActionType, AtomicAction, TurnCommand
from commander_game_engine.engine import EngineResult, PIECE_POINTS, preview_action
from commander_game_engine.game_state import GameState, GameStatus, PieceType, Player
from commander_game_engine.move_generator import generate_legal_actions
from commander_game_engine import rules

from .base import AgentAction, BaseAgent, format_action_str
from .evaluation import (
    CCHEFEvaluator,
    DEFAULT_CCHEF_WEIGHTS,
    TERMINAL_DRAW_SCORE,
    TERMINAL_WIN_SCORE,
    opponent_of,
)
from .minimax_agent import DEFAULT_MINIMAX_EVALUATOR_CFG


def sigmoid_reward(score: float, scale: float = 0.25) -> float:
    """Ánh xạ điểm số lượng giá H6 (thang [-1.0, 1.0]) về miền phần thưởng [0, 1] cho MCTS.
    
    score = 0.0   -> r = 0.5 (Cân bằng)
    score = +0.25 -> r ~ 0.73 (Ưu thế lớn)
    score = -0.25 -> r ~ 0.27 (Bất lợi lớn)
    """
    z = score / scale
    if z > 20.0:
        return 1.0
    if z < -20.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


class MCTSNode:
    """Đại diện cho một nút trên cây tìm kiếm MCTS với cơ chế Lazy Action Generation."""

    __slots__ = (
        "state",
        "parent",
        "action",
        "player_who_moved",
        "children",
        "_untried_actions",
        "visits",
        "value_sum",
        "is_terminal",
        "terminal_reward",
    )

    def __init__(
        self,
        state: GameState,
        parent: MCTSNode | None = None,
        action: AgentAction | None = None,
        player_who_moved: Player | None = None,
        untried_actions: list[AgentAction] | None = None,
        terminal_winner: Player | None = None,
    ) -> None:
        self.state: GameState = state
        self.parent: MCTSNode | None = parent
        self.action: AgentAction | None = action
        self.player_who_moved: Player | None = player_who_moved
        self.children: list[MCTSNode] = []
        self._untried_actions: list[AgentAction] | None = untried_actions
        self.visits: int = 0
        self.value_sum: float = 0.0

        # Kiểm tra trạng thái kết thúc ván
        self.is_terminal: bool = False
        self.terminal_reward: float | None = None
        self._check_terminal(terminal_winner)

    def _check_terminal(self, explicit_winner: Player | None = None) -> None:
        """Kiểm tra xem trạng thái nút có phải trạng thái kết thúc ván hay không."""
        winner = explicit_winner
        if winner is None and self.state.game_status != GameStatus.ONGOING:
            if self.state.game_status == GameStatus.RED_WIN:
                winner = Player.RED
            elif self.state.game_status == GameStatus.BLUE_WIN:
                winner = Player.BLUE
            else:
                engine_w = getattr(self.state, "_engine_winner", None)
                if isinstance(engine_w, Player):
                    winner = engine_w

        if winner is not None or self.state.game_status != GameStatus.ONGOING:
            self.is_terminal = True
            if self.player_who_moved is not None:
                if winner == self.player_who_moved:
                    self.terminal_reward = 1.0
                elif winner == opponent_of(self.player_who_moved):
                    self.terminal_reward = 0.0
                else:
                    self.terminal_reward = 0.5
            else:
                self.terminal_reward = 0.5

    @property
    def untried_actions(self) -> list[AgentAction]:
        """Lazy Generator: Chỉ sinh các nước đi hợp lệ khi nút thực sự được chọn để mở rộng."""
        if self._untried_actions is None:
            if self.is_terminal:
                self._untried_actions = []
            else:
                self._untried_actions = generate_legal_actions(self.state)
        return self._untried_actions

    @untried_actions.setter
    def untried_actions(self, val: list[AgentAction]) -> None:
        self._untried_actions = val

    @property
    def q_value(self) -> float:
        """Giá trị trung bình Q = W / N."""
        return (self.value_sum / self.visits) if self.visits > 0 else 0.0

    def is_fully_expanded(self) -> bool:
        """Nút đã mở rộng hết các nước đi hợp lệ hay chưa."""
        return len(self.untried_actions) == 0

    def uct_value(self, c_puct: float) -> float:
        """Tính giá trị UCT của nút con so với nút cha.
        
        UCT = Q + c * sqrt(ln(N_parent) / N_child)
        """
        if self.visits == 0:
            return float("inf")
        if self.parent is None or self.parent.visits == 0:
            return self.q_value

        exploration = c_puct * math.sqrt(math.log(self.parent.visits) / self.visits)
        return self.q_value + exploration


class MCTSAgent(BaseAgent):
    """Tác tử tìm kiếm theo cây Monte Carlo (MCTS Agent - Cấp 5)."""

    def __init__(
        self,
        name: str = "MCTSAgent",
        seed: int | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(name=name, seed=seed, config=config)
        cfg = self.config

        # Tham số ngân sách tìm kiếm
        self.num_simulations: int = int(
            cfg.get("num_simulations")
            or cfg.get("simulations")
            or cfg.get("max_simulations")
            or cfg.get("iterations")
            or 100
        )
        self.time_budget_ms: float | None = (
            cfg.get("time_budget_ms")
            or cfg.get("time_limit", {}).get("max_decision_time_ms")
        )
        self.c_puct: float = float(cfg.get("c_puct", cfg.get("c", cfg.get("exploration_c", 1.414))))
        self.selection_policy: str = str(cfg.get("selection_policy", "robust")).lower()
        self.move_ordering: bool = bool(cfg.get("move_ordering", True))
        self.candidate_k: int | None = (
            int(cfg["candidate_k"]) if cfg.get("candidate_k") is not None else None
        )

        eval_cfg = cfg.get("evaluator_config") or cfg.get("evaluator")
        if not eval_cfg:
            eval_cfg = deepcopy(DEFAULT_MINIMAX_EVALUATOR_CFG)
        self.evaluator = CCHEFEvaluator(eval_cfg)
        self.evaluator_config = eval_cfg

        # Runtime telemetry counters
        self.simulations_count: int = 0
        self.tree_size: int = 0
        self.max_depth_reached: int = 0
        self.budget_exceeded: bool = False

    @property
    def algorithm(self) -> str:
        return "mcts"

    @property
    def version(self) -> str:
        return "1.0.0"

    def _order_actions(self, state: GameState, actions: list[AgentAction]) -> list[AgentAction]:
        """Sắp xếp các nước đi chưa thử theo độ ưu tiên giảm dần (tốt nhất đứng đầu).
        
        Ưu tiên cao nhất:
        1. Bắt Tư lệnh đối phương (chiến thắng tức thì).
        2. Ăn quân có giá trị cao (MVV - LVA).
        3. Pháo kích / Ném bom.
        4. Tránh nước đi nguy hiểm cho Tư lệnh.
        """
        if not self.move_ordering or len(actions) <= 1:
            return actions

        scored: list[tuple[float, AgentAction]] = []
        for act in actions:
            prio = 0.0
            if isinstance(act, AtomicAction):
                if act.target_piece_id and act.target_piece_id in state.pieces:
                    target = state.pieces[act.target_piece_id]
                    attacker = state.pieces.get(act.piece_id)
                    t_val = PIECE_POINTS.get(target.piece_type, 10)
                    a_val = PIECE_POINTS.get(attacker.piece_type, 10) if attacker else 10
                    # Nếu bắt được Tư lệnh đối phương -> ưu tiên tuyệt đối
                    if target.piece_type == PieceType.COMMANDER:
                        prio += 100000.0
                    else:
                        prio += 1000.0 + (t_val * 10.0 - a_val)
                elif act.action_type in (ActionType.CAPTURE, ActionType.BOMBARD, ActionType.BOMB):
                    prio += 500.0
                elif act.piece_id and act.piece_id in state.pieces:
                    piece = state.pieces[act.piece_id]
                    # Hạn chế di chuyển Tư lệnh vô cớ ra giữa trận địa
                    if piece.piece_type == PieceType.COMMANDER and act.action_type == ActionType.MOVE:
                        prio -= 200.0

            scored.append((prio, act))

        # Sắp xếp giảm dần: Nước đi tốt nhất đứng ở đầu list
        scored.sort(key=lambda x: x[0], reverse=True)
        return [a for _, a in scored]

    def _select_child(self, node: MCTSNode) -> MCTSNode:
        """Pha 1: Selection — Chọn nút con có giá trị UCT cao nhất."""
        best_uct = -float("inf")
        best_child: MCTSNode = node.children[0]
        for child in node.children:
            val = child.uct_value(self.c_puct)
            if val > best_uct:
                best_uct = val
                best_child = child
        return best_child

    def _expand(self, node: MCTSNode) -> MCTSNode:
        """Pha 2: Expansion — Lấy nước đi có ưu tiên cao nhất, tạo và liên kết nút con mới."""
        action = node.untried_actions.pop()
        res = preview_action(node.state, action)
        next_state = res.state

        player_who_moved = node.state.current_player

        child_node = MCTSNode(
            state=next_state,
            parent=node,
            action=action,
            player_who_moved=player_who_moved,
            untried_actions=None,  # Lazy: chỉ sinh khi cần mở rộng tiếp
            terminal_winner=res.winner,  # Nhận diện chính xác chiến thắng từ preview_action
        )

        node.children.append(child_node)
        self.tree_size += 1
        return child_node

    def _evaluate(self, node: MCTSNode) -> float:
        """Pha 3: Leaf Evaluation / Simulation — Lượng giá nút lá qua hàm H6 + Sigmoid."""
        if node.is_terminal:
            if node.terminal_reward is not None:
                return node.terminal_reward
            return 0.5

        perspective = node.player_who_moved or node.state.current_player
        score, _, _ = self.evaluator.evaluate_state(node.state, perspective)
        return sigmoid_reward(score, scale=0.25)

    def _backpropagate(self, node: MCTSNode, reward: float) -> None:
        """Pha 4: Backpropagation — Lan truyền phần thưởng và số lượt thăm ngược về gốc."""
        curr: MCTSNode | None = node
        r = reward

        while curr is not None:
            curr.visits += 1
            curr.value_sum += r

            parent = curr.parent
            if parent is not None and curr.player_who_moved is not None:
                if parent.player_who_moved is not None and parent.player_who_moved != curr.player_who_moved:
                    r = 1.0 - r
                elif parent.player_who_moved is None:
                    if parent.state.current_player != curr.player_who_moved:
                        r = 1.0 - r

            curr = parent

    def _mcts_search(
        self,
        root: MCTSNode,
        deadline_ts: float | None,
    ) -> None:
        """Thực thi vòng lặp 4 pha MCTS cho đến khi đạt ngân sách mô phỏng hoặc hết thời gian."""
        for _ in range(self.num_simulations):
            if deadline_ts is not None and time.perf_counter() >= deadline_ts:
                self.budget_exceeded = True
                break

            # 1. Selection
            curr = root
            depth = 0
            while not curr.is_terminal and curr.is_fully_expanded() and curr.children:
                curr = self._select_child(curr)
                depth += 1

            if depth > self.max_depth_reached:
                self.max_depth_reached = depth

            # 2. Expansion
            if not curr.is_terminal and not curr.is_fully_expanded():
                if self.move_ordering and curr._untried_actions is None:
                    raw_actions = curr.untried_actions
                    ordered = self._order_actions(curr.state, raw_actions)
                    if self.candidate_k is not None and len(ordered) > self.candidate_k:
                        ordered = ordered[: self.candidate_k]
                    # Đảo ngược list để khi dùng .pop() sẽ lấy phần tử tốt nhất (đầu list) ra trước
                    ordered.reverse()
                    curr.untried_actions = ordered
                curr = self._expand(curr)
                depth += 1
                if depth > self.max_depth_reached:
                    self.max_depth_reached = depth

            # 3. Simulation / Leaf Evaluation
            reward = self._evaluate(curr)

            # 4. Backpropagation
            self._backpropagate(curr, reward)

            self.simulations_count += 1

    def _choose_action(
        self,
        state: GameState,
        legal_actions: list[AtomicAction | TurnCommand],
        **kwargs: Any,
    ) -> tuple[AtomicAction | TurnCommand, dict[str, Any]]:
        t0 = time.perf_counter()
        self.simulations_count = 0
        self.tree_size = 1
        self.max_depth_reached = 0
        self.budget_exceeded = False

        deadline: float | None = None
        time_limit = kwargs.get("move_timeout_ms") or self.time_budget_ms
        if time_limit and float(time_limit) > 0:
            deadline = t0 + (float(time_limit) / 1000.0) * 0.90

        # Khởi tạo nút gốc: sắp xếp theo độ ưu tiên giảm dần
        if self.move_ordering:
            root_actions = self._order_actions(state, legal_actions)
        else:
            root_actions = list(legal_actions)

        # Lấy top k ứng viên tốt nhất ở đầu danh sách
        if self.candidate_k is not None and len(root_actions) > self.candidate_k:
            root_actions = root_actions[: self.candidate_k]

        # Đảo ngược để khi pop() sẽ lấy phần tử tốt nhất (trước đó ở đầu) ra trước
        root_actions.reverse()

        root = MCTSNode(
            state=state,
            parent=None,
            action=None,
            player_who_moved=None,
            untried_actions=root_actions,
        )

        # Chạy MCTS
        self._mcts_search(root, deadline_ts=deadline)
        self.last_root: MCTSNode = root

        # Chọn nước đi tốt nhất
        chosen_action: AgentAction | None = None
        chosen_visits: int = 0
        chosen_q: float = 0.0

        if root.children:
            if self.selection_policy == "max_value":
                best_child = max(root.children, key=lambda c: c.q_value)
            else:
                # Robust Child (mặc định: chọn theo N cao nhất, nếu hòa N chọn Q cao nhất)
                best_child = max(root.children, key=lambda c: (c.visits, c.q_value))

            chosen_action = best_child.action
            chosen_visits = best_child.visits
            chosen_q = best_child.q_value
        else:
            chosen_action = (
                self.rng.choice(legal_actions)
                if legal_actions
                else None
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        sps = (self.simulations_count / (elapsed_ms / 1000.0)) if elapsed_ms > 0 else 0.0

        custom_metadata = {
            "num_simulations_budget": self.num_simulations,
            "simulations_count": self.simulations_count,
            "simulations_per_second": round(sps, 1),
            "decision_time_ms": round(elapsed_ms, 2),
            "max_depth_reached": self.max_depth_reached,
            "tree_size": self.tree_size,
            "c_puct": self.c_puct,
            "selection_policy": self.selection_policy,
            "chosen_action_visits": chosen_visits,
            "chosen_action_q": round(chosen_q, 4),
            "budget_exceeded": self.budget_exceeded,
        }

        if chosen_action is None:
            chosen_action = legal_actions[0]

        return chosen_action, custom_metadata


__all__ = ["MCTSNode", "MCTSAgent", "sigmoid_reward"]
