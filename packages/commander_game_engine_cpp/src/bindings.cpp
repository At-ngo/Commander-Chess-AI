#include "commander/engine.hpp"
#include "commander/search.hpp"
#include "commander/cchef.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace py = pybind11;
namespace c = commander;

namespace {

c::Position position(const py::handle& obj) {
    if (obj.is_none()) return {};
    const auto pair = py::cast<std::pair<int, int>>(obj);
    return {pair.first, pair.second};
}

py::object position(c::Position pos) {
    if (pos.row == -1 && pos.col == -1) return py::none();
    return py::make_tuple(pos.row, pos.col);
}

c::State decode_state(const py::tuple& data) {
    c::State s;
    const auto pieces = py::cast<py::list>(data[0]);
    s.pieces.reserve(pieces.size());
    for (const auto& obj : pieces) {
        const auto p = py::cast<py::tuple>(obj);
        s.pieces.push_back({p[0].cast<std::string>(), static_cast<c::PieceType>(p[1].cast<int>()),
                            static_cast<c::Player>(p[2].cast<int>()), position(p[3]),
                            p[4].cast<std::string>(), p[5].cast<std::vector<std::string>>(), p[6].cast<bool>()});
    }
    s.player = static_cast<c::Player>(data[1].cast<int>());
    s.status = static_cast<c::Status>(data[2].cast<int>());
    s.turn = data[3].cast<int>();
    s.action_count = data[4].cast<int>();
    if (!data[5].is_none()) {
        const auto ct = data[5].cast<py::tuple>();
        s.compound = c::CompoundTurn{ct[0].cast<std::string>(), position(ct[1]), ct[2].cast<int>(),
                                     ct[3].cast<std::set<std::string>>()};
    }
    s.scores = data[6].cast<std::array<int, 2>>();
    s.terminal = data[7].cast<bool>();
    return s;
}

py::tuple encode_state(const c::State& s) {
    py::list units;
    for (const auto& p : s.pieces) {
        units.append(py::make_tuple(p.id, static_cast<int>(p.type), static_cast<int>(p.player),
                                    position(p.position), p.parent, p.cargo, p.heroic));
    }
    py::object compound = py::none();
    if (s.compound) compound = py::make_tuple(s.compound->root, position(s.compound->origin),
                                              s.compound->used, s.compound->acted);
    return py::make_tuple(units, static_cast<int>(s.player), static_cast<int>(s.status), s.turn,
                          s.action_count, compound, s.scores, s.terminal);
}

c::Action decode_action(const py::tuple& a) {
    const auto start = a[2].is_none()
        ? c::Position{c::Action::missing_start, c::Action::missing_start} : position(a[2]);
    return {static_cast<c::ActionType>(a[0].cast<int>()), a[1].cast<std::string>(), start,
            position(a[3]), a[4].cast<std::string>(), a[5].cast<std::string>(), a[6].cast<std::string>(),
            a[7].cast<bool>()};
}

py::tuple encode_action(const c::Action& a) {
    return py::make_tuple(static_cast<int>(a.type), a.piece, position(a.start), position(a.end),
                          a.target, a.carrier, a.passenger, a.carry);
}

c::SearchOptions search_options(int depth, int max_nodes, std::optional<int> candidate_k,
                                bool alpha_beta, bool move_ordering, std::optional<double> seconds_left) {
    using Clock = std::chrono::steady_clock;
    c::SearchOptions options{depth, max_nodes, candidate_k, alpha_beta, move_ordering, {}};
    if (seconds_left) {
        const auto now = Clock::now();
        const auto capacity = std::chrono::duration<double>(Clock::time_point::max() - now).count();
        if (*seconds_left <= 0.0) options.deadline = now;
        else if (*seconds_left < capacity)
            options.deadline = now +
                std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(*seconds_left));
    }
    return options;
}

c::CchefConfig cchef_config(const py::tuple& data) {
    using Features = std::array<double, 7>;
    c::CchefConfig config{data[0].cast<std::vector<int>>(), data[1].cast<Features>(), data[2].cast<Features>(), {}};
    for (int feature : config.enabled) {
        if (feature < 0 || feature >= static_cast<int>(config.scales.size()) ||
            !std::isfinite(config.scales[feature]) || config.scales[feature] <= 0)
            throw std::invalid_argument("Invalid native CCHEF feature or scale");
    }
    if (!data[3].is_none()) {
        const auto phase = data[3].cast<py::tuple>();
        config.phase = c::CchefPhase{phase[0].cast<std::array<Features, 3>>(), phase[1].cast<double>(),
                                     phase[2].cast<double>(), phase[3].cast<bool>()};
    }
    if (data.size() > 4) {
        const auto pst = data[4].cast<py::tuple>();
        c::CchefPst tables{pst[0].cast<bool>(), {}, {}};
        const auto read_table = [](const py::handle& value) {
            c::CchefSquareTable result;
            for (const auto& item : value.cast<py::dict>()) {
                auto type = c::parse_piece_type(item.first.cast<std::string>());
                auto squares = item.second.cast<std::array<double, c::rows * c::cols>>();
                if (!std::all_of(squares.begin(), squares.end(), [](double x) { return std::isfinite(x); }))
                    throw std::invalid_argument("Invalid PST entry");
                result.emplace(type, squares);
            }
            return result;
        };
        tables.midgame = read_table(pst[1]);
        tables.endgame = read_table(pst[2]);
        if (tables.midgame.size() != tables.endgame.size())
            throw std::invalid_argument("PST phases cover different piece types");
        for (const auto& [type, squares] : tables.midgame)
            if (!tables.endgame.count(type)) throw std::invalid_argument("Missing endgame PST piece type");
        config.pst = std::move(tables);
    }
    return config;
}

// CPython Random.getstate() uses 624 MT19937 words followed by the next index.
// Its _randbelow draws the high bits of each word, rejecting values >= count.
class SearchRandom {
public:
    using Snapshot = std::array<std::uint32_t, 625>;
    explicit SearchRandom(Snapshot snapshot) : state_(snapshot) {
        if (state_.back() > size) throw std::invalid_argument("Invalid Random state index");
    }

    std::size_t choose(std::size_t count) {
        if (count == 0 || count > std::numeric_limits<std::uint32_t>::max())
            throw std::invalid_argument("Invalid tie size");
        int bits = 0;
        for (auto remaining = count; remaining; remaining >>= 1) ++bits;
        std::uint32_t draw;
        do { draw = word() >> (32 - bits); } while (draw >= count);
        return draw;
    }

    const Snapshot& state() const { return state_; }

private:
    std::uint32_t word() {
        auto& next = state_.back();
        if (next == size) {
            for (std::size_t i = 0; i < size; ++i) {
                const auto joined = (state_[i] & 0x80000000u) | (state_[(i + 1) % size] & 0x7fffffffu);
                state_[i] = state_[(i + 397) % size] ^ (joined >> 1) ^ ((joined & 1u) ? 0x9908b0dfu : 0u);
            }
            next = 0;
        }
        auto value = state_[next++];
        value ^= value >> 11;
        value ^= (value << 7) & 0x9d2c5680u;
        value ^= (value << 15) & 0xefc60000u;
        value ^= value >> 18;
        return value;
    }
    static constexpr std::size_t size = 624;
    Snapshot state_;
};

}  // namespace

PYBIND11_MODULE(commander_game_engine_native, module) {
    module.attr("supports_cchef_pst") = true;
    module.attr("supports_profiled_search") = true;
    module.doc() = "DEC-028 game engine and search for Commander Chess";
    module.def("candidate_geometry", [](const std::string& name, bool heroic, int y, int x) {
        const auto moves = commander::candidate_geometry(commander::parse_piece_type(name), heroic, y, x);
        py::tuple geometry(moves.size());
        for (std::size_t i = 0; i < moves.size(); ++i) {
            const auto& move = moves[i];
            geometry[i] = py::make_tuple(move.y, move.x, move.quiet, move.capture);
        }
        return geometry;
    }, py::arg("piece"), py::arg("heroic"), py::arg("row"), py::arg("col"));
    module.def("initial_state", [] { return encode_state(c::initial_state()); });
    module.def("legal_actions", [](const py::tuple& data, const std::string& id) {
        const auto s = decode_state(data);
        std::vector<c::Action> actions;
        {
            py::gil_scoped_release release;
            actions = c::legal_actions(s, id);
        }
        py::list out;
        for (const auto& action : actions) out.append(encode_action(action));
        return out;
    }, py::arg("state"), py::arg("piece_id") = "");
    module.def("has_legal_action", [](const py::tuple& data) {
        const auto s = decode_state(data);
        py::gil_scoped_release release;
        return c::has_legal_action(s);
    });
    module.def("commander_in_check", [](const py::tuple& data, int player) {
        return c::commander_in_check(decode_state(data), static_cast<c::Player>(player));
    });
    module.def("square_attacked", [](const py::tuple& data, const py::object& target, int player) {
        return c::square_attacked(decode_state(data), position(target), static_cast<c::Player>(player));
    });
    module.def("defense_positions", [](const py::tuple& data, int player, const std::string& excluded,
                                      bool include_centers, const py::object& target) {
        const auto positions = c::defense_positions(decode_state(data), static_cast<c::Player>(player),
            excluded, include_centers, target.is_none() ? std::nullopt : std::optional<c::Position>(position(target)));
        py::list result;
        for (auto pos : positions) result.append(position(pos));
        return result;
    });
    module.def("validate_transport_plan", [](const py::tuple& data, const c::TransportPlan& plan) {
        const auto verdict = c::validate_transport_plan(decode_state(data), plan);
        return py::make_tuple(verdict.code, verdict.detail);
    });
    module.def("validate_deployment", [](const py::tuple& data, const std::set<std::string>& remaining,
                                          const c::TransportPlan& plan) {
        const auto verdict = c::validate_deployment(decode_state(data), remaining, plan);
        return py::make_tuple(verdict.code, verdict.detail);
    });
    module.def("validate_safety", [](const py::tuple& data, const py::tuple& action) {
        const auto verdict = c::validate_safety(decode_state(data), decode_action(action));
        return py::make_tuple(verdict.code, verdict.detail);
    });
    module.def("validate_action", [](const py::tuple& data, const py::tuple& action, bool full) {
        const auto s = decode_state(data);
        const auto a = decode_action(action);
        auto verdict = c::validate_structural(s, a);
        if (full && verdict) verdict = c::validate_safety(s, a);
        return py::make_tuple(verdict.code, verdict.detail);
    });
    module.def("apply_action", [](const py::tuple& data, const py::tuple& action, bool check_terminal) {
        const auto s = decode_state(data);
        const auto a = decode_action(action);
        c::Result result;
        {
            py::gil_scoped_release release;
            result = c::apply_action(s, a, check_terminal);
        }
        py::list events;
        for (const auto& event : result.events)
            events.append(py::make_tuple(event.type, event.piece, event.detail, event.points));
        return py::make_tuple(result.verdict.code, result.verdict.detail,
                              encode_state(result.state), events,
                              result.winner ? static_cast<int>(*result.winner) : -1,
                              result.terminal_reason);
    });
    module.def("search", [](const py::tuple& data, int depth, int max_nodes,
                            std::optional<int> candidate_k, bool alpha_beta, bool move_ordering,
                            std::optional<double> seconds_left, const py::function& evaluate,
                            const py::object& pick) {
        const auto options = search_options(depth, max_nodes, candidate_k, alpha_beta, move_ordering, seconds_left);
        const auto state = decode_state(data);
        c::ChooseIndex choose_index;
        if (!pick.is_none()) {
            choose_index = [&](std::size_t count) {
                py::gil_scoped_acquire acquire;
                return pick(count).cast<std::size_t>();
            };
        }
        const c::Evaluate score = [&](const c::State& position, c::Player player) {
            py::gil_scoped_acquire acquire;
            return evaluate(encode_state(position), static_cast<int>(player)).cast<double>();
        };
        c::SearchResult result;
        {
            py::gil_scoped_release release;
            result = c::search(state, options, score, choose_index);
        }
        py::object action = py::none();
        if (result.action) action = encode_action(*result.action);
        return py::make_tuple(result.score, action, result.nodes, result.cutoffs, result.budget_exceeded);
    });
    module.def("evaluate_cchef", [](const py::tuple& data, int side, const py::tuple& config) {
        if (side != 0 && side != 1) throw std::invalid_argument("Invalid CCHEF perspective");
        const auto state = decode_state(data);
        const auto options = cchef_config(config);
        c::CchefScore result;
        {
            py::gil_scoped_release release;
            result = c::evaluate_cchef(state, static_cast<c::Player>(side), options);
        }
        return py::make_tuple(result.score, result.raw, result.normalized, result.weights, result.terminal);
    });
    module.def("evaluate_cchef_batch", [](const py::sequence& positions, int side, const py::tuple& config) {
        if (side != 0 && side != 1) throw std::invalid_argument("Invalid CCHEF perspective");
        const auto perspective = static_cast<c::Player>(side);
        const auto opponent = static_cast<c::Player>(1 - side);
        const auto options = cchef_config(config);
        std::vector<c::State> states;
        states.reserve(py::len(positions));
        for (const auto& data : positions) states.push_back(decode_state(py::cast<py::tuple>(data)));

        std::vector<std::pair<c::CchefScore, bool>> results;
        results.reserve(states.size());
        {
            py::gil_scoped_release release;
            for (const auto& state : states) {
                auto score = c::evaluate_cchef(state, perspective, options);
                bool needs_terminal_resolution = score.terminal;
                if (!needs_terminal_resolution && !state.compound) {
                    const auto defenders = std::count_if(
                        state.pieces.begin(), state.pieces.end(),
                        [opponent](const c::Piece& piece) { return piece.player == opponent; });
                    needs_terminal_resolution = (defenders <= 3 || c::commander_in_check(state, opponent)) &&
                        !c::has_legal_action(state);
                }
                results.emplace_back(std::move(score), needs_terminal_resolution);
            }
        }
        py::list output;
        for (const auto& [score, needs_terminal_resolution] : results) {
            output.append(py::make_tuple(score.score, score.raw, score.normalized, score.weights,
                                         needs_terminal_resolution));
        }
        return output;
    });
    module.def("search_cchef", [](const py::tuple& data, int depth, int max_nodes,
                                  std::optional<int> candidate_k, bool alpha_beta, bool move_ordering,
                                  std::optional<double> seconds_left, const py::tuple& config,
                                  std::optional<SearchRandom::Snapshot> random_state,
                                  const py::object& profile_data) -> py::tuple {
        const auto options = search_options(depth, max_nodes, candidate_k, alpha_beta, move_ordering, seconds_left);
        const auto state = decode_state(data);
        const auto evaluator = cchef_config(config);
        std::optional<SearchRandom> random;
        c::ChooseIndex choose_index;
        if (random_state) {
            random.emplace(*random_state);
            choose_index = [&](std::size_t count) { return random->choose(count); };
        }
        std::optional<c::SearchProfile> profile;
        if (!profile_data.is_none()) {
            const auto fields = profile_data.cast<py::dict>();
            const auto flag = [&](const char* name, bool fallback) {
                return fields.contains(name) ? fields[name].cast<bool>() : fallback;
            };
            profile = c::SearchProfile{
                flag("iterative_deepening", true), flag("transposition_table", true),
                flag("killer_history", true), flag("pvs", false), flag("late_move_reduction", false),
                fields.contains("quiescence_depth") ? fields["quiescence_depth"].cast<int>() : 0,
                flag("static_exchange", false),
                fields.contains("compound_width") ? fields["compound_width"].cast<int>() : 0,
            };
        }
        c::SearchResult result;
        c::ProfiledSearchResult measured;
        {
            py::gil_scoped_release release;
            if (profile) {
                measured = c::search_profiled_cchef(state, options, *profile, evaluator, choose_index);
                result = measured.search;
            } else {
                const c::Evaluate score = [&](const c::State& position, c::Player player) {
                    return c::evaluate_cchef(position, player, evaluator).score;
                };
                result = c::search(state, options, score, choose_index);
            }
        }
        py::object action = py::none();
        if (result.action) action = encode_action(*result.action);
        py::object rng = py::none();
        if (random) rng = py::cast(random->state());
        auto reply = py::make_tuple(result.score, action, result.nodes, result.cutoffs, result.budget_exceeded, rng);
        if (!profile) return reply;
        py::dict telemetry;
        telemetry["completed_depth"] = measured.completed_depth;
        telemetry["cchef_calls"] = measured.evaluations;
        telemetry["search_transitions"] = measured.transitions;
        telemetry["tt_hits"] = measured.transposition_hits;
        telemetry["quiescence_nodes"] = measured.quiescence_nodes;
        telemetry["search_researches"] = measured.researches;
        telemetry["see_calls"] = measured.see_calls;
        return py::tuple(reply + py::make_tuple(telemetry));
    }, py::arg("data"), py::arg("depth"), py::arg("max_nodes"), py::arg("candidate_k"),
       py::arg("alpha_beta"), py::arg("move_ordering"), py::arg("seconds_left"), py::arg("config"),
       py::arg("random_state"), py::arg("profile") = py::none());
}
