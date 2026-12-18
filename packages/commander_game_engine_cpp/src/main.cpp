#include "commander/engine.hpp"

#include <charconv>
#include <exception>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string_view>

namespace {

int parse_coordinate(std::string_view value) {
    int coordinate;
    const auto result = std::from_chars(value.data(), value.data() + value.size(), coordinate);
    if (result.ec != std::errc{} || result.ptr != value.data() + value.size()) {
        throw std::invalid_argument("expected integer coordinate");
    }
    return coordinate;
}

std::uint64_t perft(const commander::State& state, int depth) {
    if (depth == 0) return 1;
    std::uint64_t total = 0;
    for (const auto& action : commander::legal_actions(state)) {
        const auto result = commander::apply_action(state, action, false);
        if (!result.verdict) throw std::logic_error("legal action rejected");
        total += perft(result.state, depth - 1);
    }
    return total;
}

int random_match(int seed, int max_turns) {
    if (max_turns < 1) throw std::invalid_argument("max turns must be positive");
    auto state = commander::initial_state();
    std::mt19937 rng(static_cast<std::mt19937::result_type>(seed));
    while (!state.terminal && state.turn <= max_turns) {
        const auto actions = commander::legal_actions(state);
        if (actions.empty()) throw std::logic_error("ongoing state has no action");
        const auto pick = std::uniform_int_distribution<std::size_t>(0, actions.size() - 1)(rng);
        auto result = commander::apply_action(state, actions[pick]);
        if (!result.verdict) throw std::logic_error("legal action rejected");
        if (result.state.terminal) {
            const char* outcome = !result.winner ? "draw" :
                (*result.winner == commander::Player::red ? "red" : "blue");
            std::cout << "{\"status\":\"completed\",\"winner\":\"" << outcome
                      << "\",\"reason\":\"" << result.terminal_reason
                      << "\",\"actions\":" << result.state.action_count << "}\n";
            return 0;
        }
        state = std::move(result.state);
    }
    std::cout << "{\"status\":\"truncated\",\"turns\":" << max_turns
              << ",\"actions\":" << state.action_count << "}\n";
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 4 && std::string_view(argv[1]) == "random")
            return random_match(parse_coordinate(argv[2]), parse_coordinate(argv[3]));
        if (argc == 5 && std::string_view(argv[1]) == "perft" &&
            std::string_view(argv[2]) == "--initial" && std::string_view(argv[3]) == "--depth") {
            const auto depth = parse_coordinate(argv[4]);
            if (depth < 0) throw std::invalid_argument("depth must be non-negative");
            std::cout << perft(commander::initial_state(), depth) << '\n';
            return 0;
        }
        if (argc != 6 || std::string_view(argv[1]) != "geometry") {
            std::cerr << "Usage: commander-engine perft --initial --depth <n>\n"
                         "       commander-engine random <seed> <max_turns>\n"
                         "       commander-engine geometry <piece> <0|1 heroic> <row> <col>\n";
            return 2;
        }
        const auto type = commander::parse_piece_type(argv[2]);
        const std::string_view heroic = argv[3];
        if (heroic != "0" && heroic != "1") {
            throw std::invalid_argument("heroic must be 0 or 1");
        }
        const auto moves = commander::candidate_geometry(
            type, heroic == "1", parse_coordinate(argv[4]), parse_coordinate(argv[5]));
        std::cout << '[';
        bool first = true;
        for (const auto& move : moves) {
            if (!first) {
                std::cout << ',';
            }
            first = false;
            std::cout << '[' << move.y << ',' << move.x << ','
                      << std::boolalpha << move.quiet << ',' << move.capture << ']';
        }
        std::cout << "]\n";
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 2;
    }
}
