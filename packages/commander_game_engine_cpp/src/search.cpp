#include "commander/search.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>

namespace commander {
namespace {

using Clock = std::chrono::steady_clock;
constexpr double win_score = 1'000'000;
constexpr double infinity = std::numeric_limits<double>::infinity();

struct Decision {
    double score;
    std::optional<Action> action;
};

struct Candidate {
    Action action;
    std::optional<Result> preview;
    double rank = 0.0;
};

Player opponent(Player player) {
    return player == Player::red ? Player::blue : Player::red;
}

std::optional<Player> winner_of(Status status) {
    if (status == Status::red_win) return Player::red;
    if (status == Status::blue_win) return Player::blue;
    return std::nullopt;
}

double terminal_score(std::optional<Player> winner, Player perspective, int ply) {
    if (!winner) return 0.0;
    return *winner == perspective ? win_score - ply : -win_score + ply;
}

bool close_score(double a, double b) {
    if (a == b) return true;
    if (!std::isfinite(a) || !std::isfinite(b)) return false;
    return std::abs(a - b) <= std::max(1e-7, 1e-9 * std::max(std::abs(a), std::abs(b)));
}

int priority(const State& state, const Action& action) {
    const auto piece = [&](const std::string& id) {
        auto it = std::find_if(state.pieces.begin(), state.pieces.end(),
                               [&](const Piece& p) { return p.id == id; });
        return it == state.pieces.end() ? nullptr : &*it;
    };
    if (!action.target.empty()) {
        if (const auto target = piece(action.target)) {
            const auto actor = piece(action.piece);
            return 1000 + 10 * piece_points(target->type) - (actor ? piece_points(actor->type) : 10);
        }
    }
    const auto type = action.type;
    return type == ActionType::capture || type == ActionType::bomb ||
           type == ActionType::bombard ? 500 : 0;
}

std::size_t slice_size(std::size_t size, int stop) {
    const auto length = static_cast<std::int64_t>(size);
    const auto end = stop < 0 ? length + stop : stop;
    return static_cast<std::size_t>(std::clamp(end, std::int64_t{0}, length));
}

class Search {
public:
    Search(const SearchOptions& options, const Evaluate& evaluate,
           const ChooseIndex& choose_index, Player perspective)
        : options_(options), evaluate_(evaluate), choose_index_(choose_index), perspective_(perspective) {}

    SearchResult run(const State& state) {
        auto decision = visit(state, options_.depth, -infinity, infinity, 0);
        return {decision.score, std::move(decision.action), nodes_, cutoffs_, budget_exceeded_};
    }

private:
    bool deadline_reached() const {
        return options_.deadline && Clock::now() >= *options_.deadline;
    }

    double leaf(const State& state) {
        ++nodes_;
        return evaluate_(state, perspective_);
    }

    std::vector<Candidate> candidates(const State& state, const std::vector<Action>& legal) {
        std::vector<Candidate> selected;
        selected.reserve(legal.size());
        if (options_.candidate_k &&
            static_cast<std::int64_t>(legal.size()) > *options_.candidate_k) {
            for (const auto& action : legal) {
                if (deadline_reached()) {
                    budget_exceeded_ = true;
                    break;
                }
                auto next = apply_action(state, action, false, false);
                double score = evaluate_(next.state, state.player);
                selected.push_back({action, std::move(next), score});
            }
            if (selected.empty()) {
                const auto count = slice_size(legal.size(), *options_.candidate_k);
                for (std::size_t i = 0; i < count; ++i) selected.push_back({legal[i], {}, 0.0});
            } else {
                std::stable_sort(selected.begin(), selected.end(),
                                 [](const auto& a, const auto& b) { return a.rank > b.rank; });
                selected.resize(slice_size(selected.size(), *options_.candidate_k));
            }
        } else {
            for (const auto& action : legal) selected.push_back({action, {}, 0.0});
        }
        if (options_.alpha_beta && options_.move_ordering && selected.size() > 1) {
            for (auto& candidate : selected) candidate.rank = priority(state, candidate.action);
            std::stable_sort(selected.begin(), selected.end(),
                             [](const auto& a, const auto& b) { return a.rank > b.rank; });
        }
        return selected;
    }

    Decision visit(const State& state, int depth, double alpha, double beta, int ply) {
        if (nodes_ >= options_.max_nodes || deadline_reached()) {
            budget_exceeded_ = true;
            return {leaf(state), {}};
        }
        if (state.status != Status::ongoing)
            return {terminal_score(winner_of(state.status), perspective_, ply), {}};
        if (depth <= 0) return {leaf(state), {}};

        const auto legal = legal_actions(state);
        if (legal.empty()) {
            const auto winner = commander_in_check(state, state.player)
                ? std::optional<Player>{opponent(state.player)} : std::nullopt;
            return {terminal_score(winner, perspective_, ply), {}};
        }

        auto selected = candidates(state, legal);
        const bool maximizing = state.player == perspective_;
        double best = maximizing ? -infinity : infinity;
        const Action* best_action = nullptr;
        std::vector<const Action*> tied;
        for (const auto& candidate : selected) {
            const auto preview = candidate.preview
                ? std::nullopt : std::optional<Result>{apply_action(state, candidate.action, false, false)};
            const auto& next = candidate.preview ? *candidate.preview : *preview;
            const auto winner = next.winner ? next.winner : winner_of(next.state.status);
            const auto score = winner || next.state.status != Status::ongoing
                ? terminal_score(winner, perspective_, ply + 1)
                : visit(next.state, depth - (next.state.player != state.player), alpha, beta, ply + 1).score;
            if (maximizing ? score > best : score < best) {
                best = score;
                best_action = &candidate.action;
                tied.assign(1, &candidate.action);
            } else if (close_score(score, best)) {
                tied.push_back(&candidate.action);
            }

            if (options_.alpha_beta) {
                if (maximizing) alpha = std::max(alpha, score);
                else beta = std::min(beta, score);
                if (beta <= alpha) {
                    ++cutoffs_;
                    break;
                }
            }
            if (budget_exceeded_ || deadline_reached()) {
                budget_exceeded_ = true;
                break;
            }
        }
        if (choose_index_ && !tied.empty()) return {best, *tied.at(choose_index_(tied.size()))};
        return {best, best_action ? *best_action : legal.front()};
    }

    const SearchOptions& options_;
    const Evaluate& evaluate_;
    const ChooseIndex& choose_index_;
    Player perspective_;
    int nodes_ = 0;
    int cutoffs_ = 0;
    bool budget_exceeded_ = false;
};

}  // namespace

SearchResult search(const State& state, const SearchOptions& options, const Evaluate& evaluate,
                    const ChooseIndex& choose_index) {
    if (!evaluate) throw std::invalid_argument("a search evaluator is required");
    return Search(options, evaluate, choose_index, state.player).run(state);
}

}  // namespace commander
