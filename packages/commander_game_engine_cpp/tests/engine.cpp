#include "commander/engine.hpp"
#include "commander/search.hpp"

#include <iostream>
#include <stdexcept>

using namespace commander;

namespace {

using PT = PieceType;
using AT = ActionType;
constexpr auto red = Player::red;
constexpr auto blue = Player::blue;

void require(bool condition, const char* failure) {
    if (!condition) throw std::runtime_error(failure);
}

void test_endings() {
    State s;
    s.pieces = {{"red_cmd", PT::commander, red, {0, 5}},
                {"red_inf", PT::infantry, red, {9, 9}},
                {"red_aa1", PT::anti_aircraft, red, {11, 8}},
                {"red_aa2", PT::anti_aircraft, red, {9, 10}},
                {"blue_cmd", PT::commander, blue, {11, 10}}};
    const auto stale = apply_action(s, {AT::move, "red_inf", {9, 9}, {10, 9}});
    require(stale.state.terminal && stale.terminal_reason == "STALEMATE" &&
            !stale.winner && stale.state.scores[0] == 0, "stalemate");
    s.pieces[1].position = {10, 9};
    s.pieces.push_back({"red_art", PT::artillery, red, {8, 8}});
    const Action action{AT::move, "red_art", {8, 8}, {9, 8}};
    const auto mate = apply_action(s, action);
    require(mate.state.terminal && mate.terminal_reason == "CHECKMATE" &&
            mate.winner == red && mate.state.scores[0] == 50, "checkmate");
    require(!apply_action(s, action, false).state.terminal, "preview checked for checkmate");
    require(!apply_action(mate.state, action).verdict, "accepted an action after game over");

    s.pieces = {{"red_cmd", PT::commander, red, {0, 5}},
                {"blue_cmd", PT::commander, blue, {4, 7}},
                {"red_tank", PT::tank, red, {4, 6}}};
    const auto capture = apply_action(s, {AT::capture, "red_tank", {4, 6}, {4, 7}, "blue_cmd"}, false);
    require(capture.state.terminal && capture.terminal_reason == "COMMANDER_CAPTURED" &&
            capture.winner == red && capture.state.scores[0] == 150, "direct commander capture");
}

void test_transport() {
    const auto s = initial_state();
    const auto valid = [&](const TransportPlan& plan) {
        return static_cast<bool>(validate_transport_plan(s, plan));
    };
    require(valid({{"red_aircraft_1", {"red_infantry_1", "red_infantry_2"}}}), "two infantry");
    require(valid({{"red_navy_1", {"red_tank_1", "red_tank_2"}}}), "two tanks on naval unit");
    require(!valid({{"red_aircraft_1", {"red_tank_1", "red_tank_2"}}}), "two tanks on aircraft");
    require(valid({{"red_navy_1", {"red_tank_1"}}, {"red_tank_1", {"red_infantry_1"}}}), "nested cargo");
    require(!valid({{"red_navy_1", {"red_tank_1", "red_infantry_2"}},
                    {"red_tank_1", {"red_infantry_1"}}}), "total nested capacity");
}

void test_search_node_budget() {
    const auto state = initial_state();
    const auto actions = legal_actions(state);
    for (const bool alpha_beta : {false, true}) {
        const SearchOptions options{2, 1, {}, alpha_beta, false, {}};
        auto result = search(state, options, [](const State&, Player) { return 0.0; });
        require(result.action.has_value(), "search returned no move");
        require(result.action->piece == actions.front().piece && result.action->end == actions.front().end,
                "search changed the deterministic tie order");
        require(result.nodes == 2 && result.budget_exceeded && result.score == 0.0,
                "search node-budget boundary");
    }
}

void test_profiled_terminal_at_horizon() {
    State s;
    s.pieces = {{"red_cmd", PT::commander, red, {0, 5}},
                {"red_inf", PT::infantry, red, {9, 9}},
                {"red_aa1", PT::anti_aircraft, red, {11, 8}},
                {"red_aa2", PT::anti_aircraft, red, {9, 10}},
                {"blue_cmd", PT::commander, blue, {11, 10}}};
    const auto evaluate = [](const State&, Player) { return -0.5; };
    const SearchOptions options{1, 1000, {}, true, true, {}};
    const auto stale = search_profiled(s, options, {}, evaluate);
    require(stale.search.action && stale.search.score == 0, "profiled search missed draw at depth boundary");
    require(apply_action(s, *stale.search.action).terminal_reason == "STALEMATE",
            "expected a stalemate action");

    s.pieces[1].position = {10, 9};
    s.pieces.push_back({"red_art", PT::artillery, red, {8, 8}});
    const auto mate = search_profiled(s, options, {}, evaluate);
    require(mate.search.action && mate.search.score == 999999,
            "profiled search missed mate at depth boundary");
    require(apply_action(s, *mate.search.action).terminal_reason == "CHECKMATE",
            "expected a checkmate action");
}

void test_profiled_last_completed_iteration() {
    const auto state = initial_state();
    const auto evaluate = [](const State&, Player) { return 0.0; };
    const SearchOptions options{3, 10, 3, false, true, {}};
    const auto result = search_profiled(state, options, {}, evaluate);
    require(result.search.action && result.search.budget_exceeded && result.completed_depth == 1,
            "search did not retain the last completed depth");
    require(result.search.nodes == 10 && result.evaluations == result.search.nodes,
            "search exceeded the node limit or evaluated discarded candidates");
}

void test_profiled_bounds() {
    State s;
    s.pieces = {{"r", PT::commander, red, {0, 5}}, {"ri", PT::infantry, red, {1, 4}},
                {"b", PT::commander, blue, {11, 8}}, {"bi", PT::infantry, blue, {9, 6}}};
    const auto first = legal_actions(s);
    const auto continuation = apply_action(s, first[1], false).state;
    const auto replies = legal_actions(continuation);
    require(replies.size() >= 2, "fixture needs two distinct replies");
    const auto second_reply = apply_action(continuation, replies[1], false).state;
    const auto signature = [](const State& position, Player player) {
        std::vector<Position> coordinates;
        for (const auto& piece : position.pieces) {
            if (piece.player == player) coordinates.push_back(piece.position);
        }
        return coordinates;
    };
    const auto red_best = signature(apply_action(s, first[0], false).state, red);
    const auto red_trap = signature(continuation, red);
    const auto blue_refutation = signature(second_reply, blue);
    const auto evaluate = [&](const State& state, Player) {
        if (signature(state, red) == red_best) return 0.2;
        if (signature(state, red) == red_trap) return signature(state, blue) == blue_refutation ? -0.1 : 0.2;
        return -0.5;
    };
    SearchProfile profile;
    profile.iterative_deepening = false;
    profile.pvs = true;
    const auto choose_last = [](std::size_t count) { return count - 1; };
    const auto exact = search_profiled(s, {2, 5000, {}, false, false, {}}, profile, evaluate, choose_last);
    const auto pruned = search_profiled(s, {2, 5000, {}, true, false, {}}, profile, evaluate, choose_last);
    require(exact.search.action && pruned.search.action && exact.search.score == pruned.search.score,
            "PVS changed the root minimax value");
    require(pruned.search.action->piece == exact.search.action->piece &&
            pruned.search.action->end == exact.search.action->end && pruned.researches > 0,
            "root randomizer selected an upper bound");
}

void test_profiled_tactical_options() {
    State state;
    state.pieces = {{"r", PT::commander, red, {0, 6}}, {"b", PT::commander, blue, {11, 8}},
                    {"rt", PT::tank, red, {4, 4}}, {"bi", PT::infantry, blue, {4, 5}},
                    {"bt", PT::tank, blue, {4, 7}}};
    auto profile = SearchProfile{};
    profile.quiescence_depth = 1;
    profile.static_exchange = true;
    const auto evaluate = [](const State& s, Player player) {
        const int side = static_cast<int>(player);
        return (s.scores[side] - s.scores[1 - side]) / 100.0;
    };
    const auto result = search_profiled(state, {1, 500, {}, true, true, {}}, profile, evaluate);
    require(result.search.action && result.completed_depth == 1 && result.quiescence_nodes > 0,
            "quiescence did not run");
    require(result.see_calls > 0 && result.transitions > result.see_calls, "SEE did not run");
}

}  // namespace

int main() {
    try {
        require(initial_state().pieces.size() == 38, "formation size");
        require(legal_actions(initial_state()).size() == 114, "initial branching factor");
        test_endings();
        test_transport();
        test_search_node_budget();
        test_profiled_terminal_at_horizon();
        test_profiled_last_completed_iteration();
        test_profiled_bounds();
        test_profiled_tactical_options();
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
