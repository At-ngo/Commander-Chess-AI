#pragma once

#include "commander/cchef.hpp"
#include "commander/engine.hpp"

#include <array>
#include <cstdint>
#include <optional>
#include <string>

namespace commander::fast {

constexpr int kMaxFastPieces = 64;
constexpr int kMaxFastMoves = 256;

struct FastHash {
    std::uint64_t h1 = 0;
    std::uint64_t h2 = 0;
    bool operator==(const FastHash& o) const { return h1 == o.h1 && h2 == o.h2; }
};

struct PieceMap {
    std::array<std::string, kMaxFastPieces> names;
    int count = 0;
};

struct FastPiece {
    std::int8_t row = -1;
    std::int8_t col = -1;
    PieceType type{};
    Player player{};
    std::int8_t parent = -1;
    std::array<std::int8_t, 2> cargo{{-1, -1}};
    std::uint8_t cargo_len = 0;
    bool alive = false;
    bool heroic = false;

    Position pos() const { return {row, col}; }
    void set_pos(Position p) {
        row = static_cast<std::int8_t>(p.row);
        col = static_cast<std::int8_t>(p.col);
    }
};

struct FastCompound {
    std::int8_t root = -1;
    std::int8_t origin_row = -1;
    std::int8_t origin_col = -1;
    std::uint8_t used = 0;
    std::uint64_t acted_mask = 0;
    bool active = false;

    Position origin() const { return {origin_row, origin_col}; }
};

struct FastState {
    std::array<FastPiece, kMaxFastPieces> pieces{};
    std::array<std::int8_t, rows * cols> board{};
    std::array<std::int8_t, 2> leader_id{{-1, -1}};
    std::uint8_t piece_count = 0;
    Player player = Player::red;
    Status status = Status::ongoing;
    bool terminal = false;
    FastCompound compound{};
    std::array<int, 2> scores{};

    void rebuild_index() {
        board.fill(-1);
        leader_id = {-1, -1};
        for (int i = 0; i < piece_count; ++i) {
            const auto& p = pieces[i];
            if (!p.alive) continue;
            const int s = static_cast<int>(p.player);
            if (p.type == PieceType::commander && leader_id[s] < 0) {
                leader_id[s] = static_cast<std::int8_t>(i);
            }
            if (p.parent < 0 && p.row >= 0 && p.row < rows && p.col >= 0 && p.col < cols) {
                board[p.row * cols + p.col] = static_cast<std::int8_t>(i);
            }
        }
    }
};

struct FastAction {
    ActionType type = ActionType::invalid;
    std::int8_t piece = -1;
    std::int8_t target = -1;
    std::int8_t carrier = -1;
    std::int8_t passenger = -1;
    std::int8_t start_row = -1;
    std::int8_t start_col = -1;
    std::int8_t end_row = -1;
    std::int8_t end_col = -1;
    bool carry = true;

    Position start() const { return {start_row, start_col}; }
    Position end() const { return {end_row, end_col}; }

    bool operator==(const FastAction& o) const {
        return type == o.type && piece == o.piece && target == o.target &&
               carrier == o.carrier && passenger == o.passenger &&
               start_row == o.start_row && start_col == o.start_col &&
               end_row == o.end_row && end_col == o.end_col && carry == o.carry;
    }
};

struct FastMoveList {
    std::array<FastAction, kMaxFastMoves> data;
    int size = 0;

    void clear() { size = 0; }
    bool empty() const { return size == 0; }
    void push_back(const FastAction& a) { data[size++] = a; }
    const FastAction& operator[](int i) const { return data[i]; }
    FastAction& operator[](int i) { return data[i]; }
    const FastAction* begin() const { return data.data(); }
    const FastAction* end() const { return data.data() + size; }
    FastAction* begin() { return data.data(); }
    FastAction* end() { return data.data() + size; }
};

bool compile_fast_state(const State& src, FastState& dst, PieceMap& map);
State decode_fast_state(const FastState& src, const PieceMap& map, int turn = 1, int action_count = 0);
Action decode_fast_action(const FastAction& src, const PieceMap& map);
std::uint64_t fast_action_hash(const FastAction& a);
FastHash fast_state_hash(const FastState& s);

Position fast_air_defense_origin(const FastState& s, int unit_id);
bool fast_commander_in_check(const FastState& s, Player player);
bool fast_validate_structural(const FastState& s, const FastAction& a);
bool fast_validate_safety(const FastState& s, const FastAction& a);
void fast_structural_actions(const FastState& s, FastMoveList& out);
void fast_legal_actions(const FastState& s, FastMoveList& out);
bool fast_has_legal_action(const FastState& s);
bool fast_apply_structural(const FastState& s, const FastAction& a, FastState& out, std::optional<Player>& winner);

CchefScore fast_evaluate_cchef(const FastState& state, Player perspective, const CchefConfig& config);

}  // namespace commander::fast
