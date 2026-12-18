#pragma once

#include "commander/geometry.hpp"

#include <array>
#include <limits>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

namespace commander {

struct Position {
    int row = -1;
    int col = -1;
};

inline bool operator==(Position a, Position b) { return a.row == b.row && a.col == b.col; }
inline bool operator!=(Position a, Position b) { return !(a == b); }

enum class Player { red, blue };
enum class Status { ongoing, red_win, blue_win, draw };
enum class ActionType { move, capture, bomb, bombard, board, pickup, confirm, end_turn, invalid };

struct Piece {
    std::string id;
    PieceType type;
    Player player;
    Position position;
    std::string parent;
    std::vector<std::string> cargo;
    bool heroic = false;
};

struct CompoundTurn {
    std::string root;
    Position origin;
    int used = 0;
    std::set<std::string> acted;
};

struct State {
    std::vector<Piece> pieces;
    Player player = Player::red;
    Status status = Status::ongoing;
    int turn = 1;
    int action_count = 0;
    std::optional<CompoundTurn> compound;
    std::array<int, 2> scores{};
    bool terminal = false;
};

struct Action {
    static constexpr int missing_start = std::numeric_limits<int>::min();
    ActionType type;
    std::string piece;
    Position start;
    Position end;
    std::string target;
    std::string carrier;
    std::string passenger;
    bool carry = true;
};

struct Verdict {
    std::string code = "ok";
    std::string detail;
    explicit operator bool() const { return code == "ok"; }
};

struct Event {
    std::string type;
    std::string piece;
    std::string detail;
    int points = 0;
};

struct Result {
    State state;
    Verdict verdict;
    std::vector<Event> events;
    std::optional<Player> winner;
    std::string terminal_reason;
};

bool commander_in_check(const State&, Player);
int piece_points(PieceType);
bool square_attacked(const State&, Position, Player);
std::vector<Position> defense_positions(const State&, Player, const std::string& excluded,
                                       bool include_centers, std::optional<Position> target = {});
State initial_state();
Verdict validate_structural(const State&, const Action&);
Verdict validate_safety(const State&, const Action&);
using TransportPlan = std::vector<std::pair<std::string, std::vector<std::string>>>;
Verdict validate_transport_plan(const State&, const TransportPlan&);
Verdict validate_deployment(const State&, const std::set<std::string>&, const TransportPlan&);
std::vector<Action> legal_actions(const State&, const std::string& piece = "");
std::vector<Action> structural_actions(const State&, const std::string& piece = "");
bool has_legal_action(const State&);
Result apply_action(const State&, const Action&, bool check_terminal = true, bool emit_events = true);
Result apply_structural_action(const State&, const Action&);

}  // namespace commander
