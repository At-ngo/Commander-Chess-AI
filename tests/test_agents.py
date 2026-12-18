# tests/test_agents.py
"""Bộ kiểm thử đơn vị cho AI Agents (BaseAgent, RandomAgent)."""

from __future__ import annotations

from copy import deepcopy
import sys
from pathlib import Path
import unittest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT / "packages") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "packages"))

from commander_game_engine.game_state import Player
from commander_game_engine.initial_setup import create_initial_state
from commander_game_engine.move_generator import generate_legal_actions
from agents import (
    AgentDecision,
    MinimaxAgent,
    NoLegalActionsError,
    RandomAgent,
)
from agents.mlp_model import (
    ACTION_SPACE_SIZE,
    FEATURE_DIM,
    DualMLP,
    PolicyMLP,
    ValueMLP,
    encode_action_to_index,
    encode_board_state,
    get_legal_action_mask,
    save_mlp_checkpoint,
)
from agents.neural_agent import DualMLPAgent, MLPPolicyAgent, MLPValueAgent


class TestRandomAgent(unittest.TestCase):
    """Kiểm thử tác tử RandomAgent."""

    def setUp(self) -> None:
        self.state = create_initial_state()
        self.legal_actions = generate_legal_actions(self.state)

    def test_random_agent_selects_legal_action(self) -> None:
        """Đảm bảo nước đi được chọn luôn nằm trong danh sách nước hợp lệ."""
        agent = RandomAgent(name="TestRandom", seed=42)
        decision = agent.select_action(self.state, self.legal_actions)

        self.assertIsInstance(decision, AgentDecision)
        self.assertIn(decision.action, self.legal_actions)

    def test_reproducibility_with_seed(self) -> None:
        """Đảm bảo hai agent cùng seed sinh chuỗi nước đi hoàn toàn giống nhau."""
        agent1 = RandomAgent(name="Agent1", seed=999)
        agent2 = RandomAgent(name="Agent2", seed=999)

        moves1 = [agent1.select_action(self.state, self.legal_actions).action for _ in range(10)]
        moves2 = [agent2.select_action(self.state, self.legal_actions).action for _ in range(10)]

        self.assertEqual(moves1, moves2)

    def test_empty_legal_actions_raises_error(self) -> None:
        """Đảm bảo báo lỗi NoLegalActionsError khi danh sách nước đi rỗng."""
        agent = RandomAgent(name="TestEmpty")
        with self.assertRaises(NoLegalActionsError):
            agent.select_action(self.state, [])

    def test_metadata_structure(self) -> None:
        """Đảm bảo trả về đầy đủ metadata phục vụ nghiên cứu."""
        agent = RandomAgent(name="TestMeta", seed=100)
        decision = agent.select_action(self.state, self.legal_actions)

        meta = decision.metadata
        self.assertEqual(meta["agent_name"], "TestMeta")
        self.assertEqual(meta["algorithm"], "random")
        self.assertEqual(meta["version"], "1.0.0")
        self.assertEqual(meta["seed"], 100)
        self.assertEqual(meta["candidates_count"], len(self.legal_actions))
        self.assertIn("decision_time_ms", meta)
        self.assertGreaterEqual(meta["decision_time_ms"], 0.0)

    def test_agent_does_not_mutate_state(self) -> None:
        """Đảm bảo agent không làm thay đổi trạng thái GameState được truyền vào."""
        agent = RandomAgent(name="TestImmutability", seed=77)
        state_before = deepcopy(self.state)

        _ = agent.select_action(self.state, self.legal_actions)

        self.assertEqual(self.state.current_player, state_before.current_player)
        self.assertEqual(self.state.turn_number, state_before.turn_number)
        self.assertEqual(len(self.state.pieces), len(state_before.pieces))
        for pid, piece in state_before.pieces.items():
            current_piece = self.state.pieces[pid]
            self.assertEqual(piece.position, current_piece.position)
            self.assertEqual(piece.owner, current_piece.owner)


class TestMinimaxAgent(unittest.TestCase):
    """Kiểm thử tác tử MinimaxAgent (Level 3)."""

    def setUp(self) -> None:
        self.state = create_initial_state()
        self.legal_actions = generate_legal_actions(self.state)

    def test_minimax_selects_legal_action(self) -> None:
        """Đảm bảo Minimax chọn nước đi hợp lệ."""
        agent = MinimaxAgent(name="TestMM", seed=42, config={"depth": 2, "max_nodes": 500, "candidate_k": 10})
        decision = agent.select_action(self.state, self.legal_actions)

        self.assertIsInstance(decision, AgentDecision)
        self.assertIn(decision.action, self.legal_actions)
        self.assertEqual(decision.metadata["algorithm"], "minimax")
        self.assertEqual(decision.metadata["depth"], 2)
        self.assertGreater(decision.metadata["nodes_visited"], 0)

    def test_minimax_reproducibility(self) -> None:
        """Hai MinimaxAgent cùng seed sinh kết quả giống nhau."""
        ag1 = MinimaxAgent(name="MM1", seed=2026, config={"depth": 2, "max_nodes": 300, "candidate_k": 5})
        ag2 = MinimaxAgent(name="MM2", seed=2026, config={"depth": 2, "max_nodes": 300, "candidate_k": 5})

        dec1 = ag1.select_action(self.state, self.legal_actions)
        dec2 = ag2.select_action(self.state, self.legal_actions)
        self.assertEqual(dec1.action, dec2.action)
        self.assertEqual(dec1.metadata["nodes_visited"], dec2.metadata["nodes_visited"])

    def test_minimax_immutability(self) -> None:
        """Minimax không làm thay đổi trạng thái GameState."""
        agent = MinimaxAgent(name="MM_Immutability", seed=7, config={"depth": 2, "max_nodes": 200, "candidate_k": 5})
        state_before = deepcopy(self.state)
        _ = agent.select_action(self.state, self.legal_actions)

        self.assertEqual(self.state.current_player, state_before.current_player)
        self.assertEqual(len(self.state.pieces), len(state_before.pieces))


class TestNeuralAgents(unittest.TestCase):
    """Kiểm thử mô hình MLP, mã hóa góc nhìn chuẩn hóa và các tác tử Neural Network."""

    def setUp(self) -> None:
        self.state = create_initial_state()
        self.legal_actions = generate_legal_actions(self.state)

    def test_perspective_canonical_encoding(self) -> None:
        """Ở thế xuất phát đối xứng, kênh bàn cờ của Đỏ và Xanh phải khớp nhau hoàn toàn."""
        feat_red = encode_board_state(self.state, perspective=Player.RED)
        feat_blue = encode_board_state(self.state, perspective=Player.BLUE)
        self.assertEqual(feat_red.shape, (FEATURE_DIM,))
        self.assertEqual(feat_blue.shape, (FEATURE_DIM,))
        self.assertGreater(int((feat_red[:132] != 0).sum()), 30)
        self.assertTrue((feat_red[:528] == feat_blue[:528]).all())

    def test_action_masking_with_perspective(self) -> None:
        """Action Masking hỗ trợ chuẩn hóa cả hai phe mà vẫn giữ nguyên kích thước 17.426."""
        mask_red = get_legal_action_mask(self.legal_actions, perspective=Player.RED)
        mask_blue = get_legal_action_mask(self.legal_actions, perspective=Player.BLUE)
        self.assertEqual(mask_red.shape, (ACTION_SPACE_SIZE,))
        self.assertGreater(int(mask_red.sum()), 0)
        self.assertGreater(int(mask_blue.sum()), 0)
        for act in self.legal_actions:
            self.assertTrue(mask_red[encode_action_to_index(act, perspective=Player.RED)])

    def test_neural_agents_select_legal_actions_and_reject_mismatched_ckpt(self) -> None:
        """ValueMLP, PolicyMLP và DualMLPAgent chọn nước hợp lệ và từ chối checkpoint sai loại."""
        import importlib.util
        import tempfile

        if importlib.util.find_spec("torch") is None:
            self.skipTest("PyTorch is not installed in this Python environment.")

        for agent in (
            MLPValueAgent(name="Val", device="cpu", seed=42),
            MLPPolicyAgent(name="Pol", device="cpu", seed=42),
            DualMLPAgent(name="Dual", device="cpu", seed=42),
        ):
            dec = agent.select_action(self.state, self.legal_actions)
            self.assertIn(dec.action, self.legal_actions)

        with tempfile.TemporaryDirectory() as tmpdir:
            pol_ckpt = Path(tmpdir) / "pol.pt"
            save_mlp_checkpoint(PolicyMLP(), pol_ckpt, metadata={"hidden_dim": 256})
            with self.assertRaises(ValueError):
                MLPValueAgent(checkpoint_path=pol_ckpt, device="cpu")

            val_ckpt = Path(tmpdir) / "val.pt"
            save_mlp_checkpoint(ValueMLP(), val_ckpt, metadata={"hidden_dim": 256})
            with self.assertRaises(ValueError):
                MLPPolicyAgent(checkpoint_path=val_ckpt, device="cpu")

            dual_ckpt = Path(tmpdir) / "dual.pt"
            save_mlp_checkpoint(DualMLP(), dual_ckpt, metadata={"hidden_dim": 256})
            dual_ag = DualMLPAgent(checkpoint_path=dual_ckpt, device="cpu", seed=42)
            self.assertIn(dual_ag.select_action(self.state, self.legal_actions).action, self.legal_actions)


if __name__ == "__main__":
    unittest.main()

