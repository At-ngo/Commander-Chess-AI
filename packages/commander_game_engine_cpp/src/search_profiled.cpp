#include "commander/search.hpp"
#include "fast_state.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace commander {
namespace {

constexpr double infinity = std::numeric_limits<double>::infinity();
constexpr double win_score = 1'000'000;
enum class Bound : std::uint8_t { exact, upper, lower };

double score_to_tt(double score, int ply) {
    if (!std::isfinite(score)) return score;
    if (score >= win_score / 2) return score + ply;
    if (score <= -win_score / 2) return score - ply;
    return score;
}

double score_from_tt(double score, int ply) {
    if (!std::isfinite(score)) return score;
    if (score >= win_score / 2) return score - ply;
    if (score <= -win_score / 2) return score + ply;
    return score;
}

Bound classify(double score, double alpha, double beta) {
    if (score <= alpha) return Bound::upper;
    if (score >= beta) return Bound::lower;
    return Bound::exact;
}

// ============================================================================
// Zero-Heap FastState Profiled Search (Primary Path for <= 64 pieces)
// ============================================================================
namespace fast_search {

using fast::FastAction;
using fast::FastHash;
using fast::FastMoveList;
using fast::FastPiece;
using fast::FastState;
using fast::PieceMap;

struct FastDecision {
    double score = 0;
    std::optional<FastAction> action;
    Bound bound = Bound::exact;
};

struct FastTTEntry {
    FastHash key{};
    double score = 0;
    std::optional<FastAction> action;
    int depth = -1;
    Bound bound = Bound::exact;
    bool occupied = false;
};

struct FastTTBucket {
    FastTTEntry depth_preferred;
    FastTTEntry always_replace;
};

inline bool is_capture(const FastAction& a) {
    return a.type == ActionType::capture || a.type == ActionType::bomb || a.type == ActionType::bombard;
}

inline bool is_quiet(const FastAction& a) { return a.type == ActionType::move; }

int priority(const FastState& state, const FastAction& a) {
    if (is_capture(a)) {
        const auto* actor = (a.piece >= 0 && state.pieces[a.piece].alive) ? &state.pieces[a.piece] : nullptr;
        const auto* target = (a.target >= 0 && state.pieces[a.target].alive) ? &state.pieces[a.target] : nullptr;
        return 1000 + (target && target->player != state.player ? 10 * piece_points(target->type) : 0)
                    - (actor ? piece_points(actor->type) : 0);
    }
    if (is_quiet(a)) {
        if (a.start_row < 0 || a.start_row >= rows || a.start_col < 0 || a.start_col >= cols ||
            a.end_row < 0 || a.end_row >= rows || a.end_col < 0 || a.end_col >= cols) return 0;
        const int progress = (a.end_row - a.start_row) * (state.player == Player::red ? 1 : -1);
        const int central = std::abs(int(a.start_col) - 6) - std::abs(int(a.end_col) - 6);
        return std::clamp(progress, -3, 3) * 4 + std::clamp(central, -3, 3);
    }
    return 0;
}

template<class FastEval>
class FastProfiledEngine {
public:
    static constexpr std::size_t kBucketCount = 1ULL << 16;  // 65,536 buckets = 131,072 entries
    static constexpr std::size_t kBucketMask = kBucketCount - 1;

    FastProfiledEngine(const SearchOptions& options, const SearchProfile& profile,
                       FastEval evaluate, const ChooseIndex& choose, Player perspective,
                       const PieceMap& map)
        : options_(options),
          profile_(profile),
          evaluate_(std::move(evaluate)),
          choose_(choose),
          perspective_(perspective),
          map_(map),
          table_(profile.transposition_table ? kBucketCount : 0) {
        if (profile_.killer_history) history_.reserve(2048);
    }

    ProfiledSearchResult run(const FastState& state) {
        std::optional<FastAction> previous;
        FastDecision best;
        FastMoveList legal;
        fast::fast_legal_actions(state, legal);
        if (!legal.empty()) {
            FastMoveList ranked;
            order_moves(state, legal, ranked, 0, {}, true);
            best.action = ranked[0];
        }
        const int first = profile_.iterative_deepening ? std::min(1, options_.depth) : options_.depth;
        for (int depth = first; depth <= options_.depth; ++depth) {
            auto decision = visit(state, depth, -infinity, infinity, 0, previous);
            if (!decision) break;
            best = *decision;
            previous = best.action;
            stats_.completed_depth = depth;
            if (!previous || std::abs(best.score) >= win_score / 2) break;
        }
        stats_.search.score = best.score;
        if (best.action) stats_.search.action = fast::decode_fast_action(*best.action, map_);
        return stats_;
    }

private:
    bool stopped() {
        if (stats_.search.nodes >= options_.max_nodes ||
            (options_.deadline && std::chrono::steady_clock::now() >= *options_.deadline)) {
            stats_.search.budget_exceeded = true;
        }
        return stats_.search.budget_exceeded;
    }

    double evaluate_leaf(const FastState& state) {
        ++stats_.evaluations;
        ++stats_.search.nodes;
        return evaluate_(state, perspective_);
    }

    double signed_win(Player player, int ply) const {
        return player == perspective_ ? win_score - ply : -win_score + ply;
    }

    double no_moves(const FastState& state, int ply) const {
        if (!fast::fast_commander_in_check(state, state.player)) return 0;
        return signed_win(state.player == Player::red ? Player::blue : Player::red, ply);
    }

    std::optional<int> exchange(const FastState& state, const FastAction& action, int recaptures) {
        if (action.type != ActionType::capture || state.compound.active ||
            action.start_col < 2 || action.end_col < 2 || stopped()) return {};
        const auto ordinary = [&](int id) {
            if (id < 0 || !state.pieces[id].alive) return false;
            const auto& p = state.pieces[id];
            return p.parent < 0 && p.cargo_len == 0 && !p.heroic &&
                   p.type != PieceType::aircraft && p.type != PieceType::navy &&
                   p.type != PieceType::commander;
        };
        if (!ordinary(action.piece) || !ordinary(action.target)) return {};
        ++stats_.see_calls;
        ++stats_.transitions;
        FastState next;
        std::optional<Player> winner;
        if (!fast::fast_apply_structural(state, action, next, winner) ||
            next.status != Status::ongoing || next.compound.active || next.player == state.player) {
            return {};
        }
        const auto player = static_cast<std::size_t>(state.player);
        const int gain = next.scores[player] - state.scores[player];
        int reply_gain = 0;
        if (recaptures > 0) {
            FastMoveList replies;
            fast::fast_structural_actions(next, replies);
            for (int ri = 0; ri < replies.size; ++ri) {
                const auto& reply = replies[ri];
                if (reply.type != ActionType::capture || reply.end_row != action.end_row ||
                    reply.end_col != action.end_col) continue;
                if (auto score = exchange(next, reply, recaptures - 1))
                    reply_gain = std::max(reply_gain, *score);
            }
        }
        return gain - reply_gain;
    }

    void order_moves(const FastState& state, const FastMoveList& actions, FastMoveList& out,
                     int ply, const std::optional<FastAction>& preferred, bool already_legal = false) {
        struct Ranked { int rank; int index; };
        std::array<Ranked, fast::kMaxFastMoves> ranked;
        int rcount = 0;
        const bool use_shortlist = options_.candidate_k && *options_.candidate_k > 0 &&
            actions.size > *options_.candidate_k &&
            !state.compound.active && !fast::fast_commander_in_check(state, state.player);

        for (int i = 0; i < actions.size; ++i) {
            if (use_shortlist && !already_legal && !fast::fast_validate_safety(state, actions[i])) continue;
            ranked[rcount++] = {priority(state, actions[i]), i};
        }
        if (use_shortlist && rcount > *options_.candidate_k) {
            std::stable_sort(ranked.data(), ranked.data() + rcount, [](const Ranked& a, const Ranked& b) {
                return a.rank > b.rank;
            });
            rcount = *options_.candidate_k;
        }
        if (options_.move_ordering) {
            const std::uint64_t killer_key = (ply >= 0 && static_cast<std::size_t>(ply) < killers_.size())
                ? killers_[static_cast<std::size_t>(ply)] : 0ULL;
            for (int k = 0; k < rcount; ++k) {
                auto& candidate = ranked[k];
                const auto& act = actions[candidate.index];
                if (preferred && act == *preferred) candidate.rank += 200'000;
                if (profile_.static_exchange) {
                    if (auto score = exchange(state, act, 2))
                        candidate.rank += 20 * *score;
                }
                if (profile_.killer_history && options_.alpha_beta && is_quiet(act)) {
                    const std::uint64_t h = fast::fast_action_hash(act);
                    if (killer_key && h == killer_key) candidate.rank += 600;
                    auto history = history_.find(h);
                    if (history != history_.end()) candidate.rank += std::min(300, history->second);
                }
            }
            std::stable_sort(ranked.data(), ranked.data() + rcount, [](const Ranked& a, const Ranked& b) {
                return a.rank == b.rank ? a.index < b.index : a.rank > b.rank;
            });
        } else if (use_shortlist) {
            std::sort(ranked.data(), ranked.data() + rcount, [](const Ranked& a, const Ranked& b) {
                return a.index < b.index;
            });
        }
        out.clear();
        for (int k = 0; k < rcount; ++k) out.push_back(actions[ranked[k].index]);
    }

    const FastTTEntry* probe_tt(const FastHash& key) const {
        if (table_.empty()) return nullptr;
        const auto& bucket = table_[key.h1 & kBucketMask];
        if (bucket.depth_preferred.occupied && bucket.depth_preferred.key == key) {
            if (bucket.always_replace.occupied && bucket.always_replace.key == key &&
                bucket.always_replace.depth > bucket.depth_preferred.depth) {
                return &bucket.always_replace;
            }
            return &bucket.depth_preferred;
        }
        if (bucket.always_replace.occupied && bucket.always_replace.key == key) return &bucket.always_replace;
        return nullptr;
    }

    void store_tt(const FastHash& key, int depth, int ply, const FastDecision& decision) {
        if (table_.empty()) return;
        FastTTEntry entry{key, score_to_tt(decision.score, ply), decision.action, depth, decision.bound, true};
        auto& bucket = table_[key.h1 & kBucketMask];
        if (!bucket.depth_preferred.occupied || bucket.depth_preferred.key == key ||
            depth >= bucket.depth_preferred.depth) {
            if (bucket.depth_preferred.occupied && !(bucket.depth_preferred.key == key)) {
                bucket.always_replace = bucket.depth_preferred;
            }
            bucket.depth_preferred = entry;
        } else {
            bucket.always_replace = entry;
        }
    }

    std::optional<FastDecision> quiescence(const FastState& state, int remaining, double alpha,
                                           double beta, int ply) {
        if (stopped()) return std::nullopt;
        ++stats_.quiescence_nodes;
        if (remaining <= 0) {
            if (!fast::fast_has_legal_action(state)) return FastDecision{no_moves(state, ply), {}};
            return FastDecision{evaluate_leaf(state), {}};
        }
        const bool force_reply = state.compound.active || fast::fast_commander_in_check(state, state.player);
        if (!force_reply && !fast::fast_has_legal_action(state)) return FastDecision{no_moves(state, ply), {}};

        const bool maximizing = state.player == perspective_;
        const double alpha_start = alpha, beta_start = beta;
        double best = maximizing ? -infinity : infinity;
        if (!force_reply) {
            best = evaluate_leaf(state);
            if (options_.alpha_beta) {
                if (maximizing) alpha = std::max(alpha, best);
                else beta = std::min(beta, best);
                if (alpha >= beta) return FastDecision{best, {}, classify(best, alpha_start, beta_start)};
            }
        }
        FastMoveList raw_actions;
        fast::fast_structural_actions(state, raw_actions);
        int legal_count = 0;
        for (int idx = 0; idx < raw_actions.size; ++idx) {
            const auto& action = raw_actions[idx];
            if (!force_reply && !is_capture(action)) continue;
            if (stopped()) return std::nullopt;
            FastState child;
            std::optional<Player> winner;
            if (!fast::fast_apply_structural(state, action, child, winner)) continue;
            ++legal_count;
            ++stats_.transitions;
            std::optional<FastDecision> reply;
            if (winner) reply = FastDecision{signed_win(*winner, ply + 1), {}};
            else if (child.status == Status::draw) reply = FastDecision{0, {}};
            else reply = quiescence(child, remaining - 1, alpha, beta, ply + 1);
            if (!reply) return std::nullopt;
            best = maximizing ? std::max(best, reply->score) : std::min(best, reply->score);
            if (options_.alpha_beta) {
                if (maximizing) alpha = std::max(alpha, best);
                else beta = std::min(beta, best);
                if (alpha >= beta) break;
            }
        }
        if (force_reply && legal_count == 0) return FastDecision{no_moves(state, ply), {}};
        return FastDecision{best, {}, classify(best, alpha_start, beta_start)};
    }

    std::optional<FastDecision> visit(const FastState& state, int depth, double alpha, double beta, int ply,
                                      std::optional<FastAction> preferred = {}) {
        if (state.status == Status::red_win) return FastDecision{signed_win(Player::red, ply), {}};
        if (state.status == Status::blue_win) return FastDecision{signed_win(Player::blue, ply), {}};
        if (state.status == Status::draw) return FastDecision{0, {}};
        if (stopped()) return std::nullopt;
        if (depth <= 0) {
            if (profile_.quiescence_depth > 0)
                return quiescence(state, profile_.quiescence_depth, alpha, beta, ply);
            if (!fast::fast_has_legal_action(state)) return FastDecision{no_moves(state, ply), {}};
            return FastDecision{evaluate_leaf(state), {}};
        }

        const double alpha_start = alpha, beta_start = beta;
        FastHash key{};
        const bool use_tt = profile_.transposition_table && ply != 0;
        if (use_tt) {
            key = fast::fast_state_hash(state);
            if (const auto* entry = probe_tt(key)) {
                if (entry->action && !preferred) preferred = entry->action;
                if (entry->depth >= depth) {
                    const double tt_score = score_from_tt(entry->score, ply);
                    if (entry->bound == Bound::exact || (entry->bound == Bound::lower && tt_score >= beta) ||
                        (entry->bound == Bound::upper && tt_score <= alpha)) {
                        ++stats_.transposition_hits;
                        return FastDecision{tt_score, entry->action, entry->bound};
                    }
                }
            }
        }

        FastMoveList raw_actions;
        fast::fast_structural_actions(state, raw_actions);
        if (raw_actions.empty()) return FastDecision{no_moves(state, ply), {}};
        FastMoveList actions;
        order_moves(state, raw_actions, actions, ply, preferred, state.compound.active);
        if (actions.empty()) return FastDecision{no_moves(state, ply), {}};

        const bool maximizing = state.player == perspective_;
        FastDecision result{maximizing ? -infinity : infinity, {}};
        std::array<int, fast::kMaxFastMoves> tied;
        int tied_count = 0;

        const bool need_in_check = (profile_.late_move_reduction || profile_.compound_width > 0) && ply > 0;
        const bool in_check = need_in_check ? fast::fast_commander_in_check(state, state.player) : false;
        const bool allow_reduction = profile_.late_move_reduction && options_.alpha_beta &&
            ply > 0 && depth >= 3 && !state.compound.active && !in_check;
        const bool limit_compound = profile_.compound_width > 0 && ply > 0 && !in_check;

        std::size_t legal_idx = 0;
        int quiet_compound_tried = 0;
        int compound_starts_tried = 0;

        for (int idx = 0; idx < actions.size; ++idx) {
            if (stopped()) return std::nullopt;
            const auto& action = actions[idx];

            // Pre-filter excess quiet branches inside an active compound turn (always preserve end_turn & captures)
            if (limit_compound && state.compound.active &&
                action.type != ActionType::end_turn && action.type != ActionType::confirm &&
                !is_capture(action) && quiet_compound_tried >= profile_.compound_width) {
                continue;
            }

            FastState child;
            std::optional<Player> winner;
            if (!fast::fast_apply_structural(state, action, child, winner)) continue;

            const bool changes_side = child.player != state.player;

            // Cap quiet compound-initiating actions (board / pickup / quiet split) from a normal turn
            if (limit_compound && !state.compound.active && !changes_side && !is_capture(action)) {
                if (compound_starts_tried >= profile_.compound_width) {
                    // Still count that at least one legal move existed if legal_idx == 0, so we never misclassify stalemate
                    if (legal_idx > 0) continue;
                }
                ++compound_starts_tried;
            }
            if (limit_compound && state.compound.active &&
                action.type != ActionType::end_turn && action.type != ActionType::confirm && !is_capture(action)) {
                ++quiet_compound_tried;
            }

            const std::size_t i = legal_idx++;
            ++stats_.transitions;
            const int child_depth = depth - changes_side;
            const bool has_bound = maximizing ? std::isfinite(alpha) : std::isfinite(beta);
            std::optional<FastDecision> reply;

            if (winner) {
                reply = FastDecision{signed_win(*winner, ply + 1), {}};
            } else if (allow_reduction && i >= 4 && !is_capture(action) && has_bound &&
                       !fast::fast_commander_in_check(child, child.player)) {
                const int r = (depth >= 5 && i >= 12) ? 2 : 1;
                const int reduced_depth = std::max(1, child_depth - r);
                const double probe_low = profile_.pvs
                    ? (maximizing ? alpha : std::max(alpha, std::nextafter(beta, -infinity)))
                    : alpha;
                const double probe_high = profile_.pvs
                    ? (maximizing ? std::min(beta, std::nextafter(alpha, infinity)) : beta)
                    : beta;
                reply = visit(child, reduced_depth, probe_low, probe_high, ply + 1);
                if (reply && (maximizing ? reply->score > alpha : reply->score < beta)) {
                    ++stats_.researches;
                    if (profile_.pvs && reduced_depth < child_depth) {
                        reply = visit(child, child_depth, probe_low, probe_high, ply + 1);
                        if (reply && reply->score > alpha && reply->score < beta) {
                            ++stats_.researches;
                            reply = visit(child, child_depth, alpha, beta, ply + 1);
                        }
                    } else {
                        reply = visit(child, child_depth, alpha, beta, ply + 1);
                    }
                }
            } else if (profile_.pvs && options_.alpha_beta && i > 0 && has_bound) {
                double probe_low = maximizing ? alpha : std::max(alpha, std::nextafter(beta, -infinity));
                double probe_high = maximizing ? std::min(beta, std::nextafter(alpha, infinity)) : beta;
                reply = visit(child, child_depth, probe_low, probe_high, ply + 1);
                if (reply && reply->score > alpha && reply->score < beta) {
                    ++stats_.researches;
                    reply = visit(child, child_depth, alpha, beta, ply + 1);
                }
            } else {
                reply = visit(child, child_depth, alpha, beta, ply + 1);
            }

            if (!reply) return std::nullopt;
            if (ply == 0 && choose_ && result.action && reply->bound != Bound::exact &&
                reply->score == result.score) {
                ++stats_.researches;
                reply = visit(child, child_depth, -infinity, infinity, ply + 1);
                if (!reply) return std::nullopt;
            }
            if (maximizing ? reply->score > result.score : reply->score < result.score) {
                result.score = reply->score;
                result.action = action;
                if (ply == 0 && choose_) {
                    tied_count = 1;
                    tied[0] = idx;
                }
            } else if (ply == 0 && choose_ && reply->bound == Bound::exact && reply->score == result.score) {
                tied[tied_count++] = idx;
            }
            if (options_.alpha_beta) {
                if (maximizing) alpha = std::max(alpha, result.score);
                else beta = std::min(beta, result.score);
                if (alpha >= beta) {
                    ++stats_.search.cutoffs;
                    if (profile_.killer_history && is_quiet(action)) {
                        const std::uint64_t h = fast::fast_action_hash(action);
                        if (ply >= 0) {
                            if (static_cast<std::size_t>(ply) >= killers_.size())
                                killers_.resize(static_cast<std::size_t>(ply) + 16, 0ULL);
                            killers_[static_cast<std::size_t>(ply)] = h;
                        }
                        history_[h] += depth * depth;
                    }
                    break;
                }
            }
        }
        if (legal_idx == 0) return FastDecision{no_moves(state, ply), {}};
        if (tied_count > 0) result.action = actions[tied[choose_(static_cast<std::size_t>(tied_count))]];
        result.bound = options_.alpha_beta ? classify(result.score, alpha_start, beta_start) : Bound::exact;
        if (use_tt) store_tt(key, depth, ply, result);
        return result;
    }

    const SearchOptions& options_;
    const SearchProfile& profile_;
    FastEval evaluate_;
    const ChooseIndex& choose_;
    Player perspective_;
    const PieceMap& map_;
    ProfiledSearchResult stats_;
    std::vector<FastTTBucket> table_;
    std::vector<std::uint64_t> killers_ = std::vector<std::uint64_t>(64, 0ULL);
    std::unordered_map<std::uint64_t, int> history_;
};

}  // namespace fast_search

// ============================================================================
// Fallback State-based ProfiledSearch (for synthetic boards with > 64 pieces)
// ============================================================================
namespace fallback_search {

struct Decision {
    double score = 0;
    std::optional<Action> action;
    Bound bound = Bound::exact;
};

inline bool same_action(const Action& a, const Action& b) {
    return a.type == b.type && a.start == b.start && a.end == b.end && a.carry == b.carry &&
           a.piece == b.piece && a.target == b.target && a.carrier == b.carrier && a.passenger == b.passenger;
}

bool capture(const Action& action) {
    return action.type == ActionType::capture || action.type == ActionType::bomb ||
           action.type == ActionType::bombard;
}

bool quiet(const Action& action) { return action.type == ActionType::move; }

const Piece* find_piece(const State& state, const std::string& id) {
    auto it = std::find_if(state.pieces.begin(), state.pieces.end(),
                           [&](const Piece& piece) { return piece.id == id; });
    return it == state.pieces.end() ? nullptr : &*it;
}

int priority(const State& state, const Action& action) {
    if (capture(action)) {
        const auto* actor = find_piece(state, action.piece);
        const auto* target = find_piece(state, action.target);
        return 1000 + (target && target->player != state.player ? 10 * piece_points(target->type) : 0)
                    - (actor ? piece_points(actor->type) : 0);
    }
    if (quiet(action)) {
        if (action.start.row < 0 || action.start.row >= rows || action.start.col < 0 || action.start.col >= cols ||
            action.end.row < 0 || action.end.row >= rows || action.end.col < 0 || action.end.col >= cols) return 0;
        const int progress = (action.end.row - action.start.row) * (state.player == Player::red ? 1 : -1);
        const int central = std::abs(action.start.col - 6) - std::abs(action.end.col - 6);
        return std::clamp(progress, -3, 3) * 4 + std::clamp(central, -3, 3);
    }
    return 0;
}

ProfiledSearchResult run_fallback(const State& root, const SearchOptions& options,
                                  const SearchProfile& profile, const Evaluate& evaluate,
                                  const ChooseIndex& choose) {
    ProfiledSearchResult stats{};
    const Player perspective = root.player;
    auto stopped = [&]() {
        if (stats.search.nodes >= options.max_nodes ||
            (options.deadline && std::chrono::steady_clock::now() >= *options.deadline)) {
            stats.search.budget_exceeded = true;
        }
        return stats.search.budget_exceeded;
    };
    auto eval_leaf = [&](const State& s) {
        ++stats.evaluations;
        ++stats.search.nodes;
        return evaluate(s, perspective);
    };
    auto signed_win = [&](Player p, int ply) {
        return p == perspective ? win_score - ply : -win_score + ply;
    };
    auto no_moves = [&](const State& s, int ply) {
        if (!commander_in_check(s, s.player)) return 0.0;
        return signed_win(s.player == Player::red ? Player::blue : Player::red, ply);
    };
    auto visit = [&](auto&& self, const State& state, int depth, double alpha, double beta, int ply,
                     std::optional<Action> preferred) -> std::optional<Decision> {
        if (state.status == Status::red_win) return Decision{signed_win(Player::red, ply), {}};
        if (state.status == Status::blue_win) return Decision{signed_win(Player::blue, ply), {}};
        if (state.status == Status::draw) return Decision{0, {}};
        if (stopped()) return std::nullopt;
        if (depth <= 0) {
            if (!has_legal_action(state)) return Decision{no_moves(state, ply), {}};
            return Decision{eval_leaf(state), {}};
        }
        auto actions = legal_actions(state);
        if (actions.empty()) return Decision{no_moves(state, ply), {}};
        if (options.move_ordering) {
            std::stable_sort(actions.begin(), actions.end(), [&](const Action& a, const Action& b) {
                int ra = priority(state, a) + (preferred && same_action(a, *preferred) ? 200'000 : 0);
                int rb = priority(state, b) + (preferred && same_action(b, *preferred) ? 200'000 : 0);
                return ra > rb;
            });
        }
        const bool maximizing = state.player == perspective;
        const double alpha_start = alpha, beta_start = beta;
        Decision res{maximizing ? -infinity : infinity, {}};
        std::vector<const Action*> tied;
        for (const auto& act : actions) {
            if (stopped()) return std::nullopt;
            ++stats.transitions;
            auto child = apply_action(state, act, false, false);
            const int cdepth = depth - (child.state.player != state.player);
            std::optional<Decision> reply = child.winner
                ? std::optional<Decision>{Decision{signed_win(*child.winner, ply + 1), {}}}
                : self(self, child.state, cdepth, alpha, beta, ply + 1, std::nullopt);
            if (!reply) return std::nullopt;
            if (maximizing ? reply->score > res.score : reply->score < res.score) {
                res.score = reply->score;
                res.action = act;
                if (ply == 0 && choose) tied.assign(1, &act);
            } else if (ply == 0 && choose && reply->score == res.score) {
                tied.push_back(&act);
            }
            if (options.alpha_beta) {
                if (maximizing) alpha = std::max(alpha, res.score);
                else beta = std::min(beta, res.score);
                if (alpha >= beta) { ++stats.search.cutoffs; break; }
            }
        }
        if (!tied.empty()) res.action = *tied.at(choose(tied.size()));
        res.bound = options.alpha_beta ? classify(res.score, alpha_start, beta_start) : Bound::exact;
        return res;
    };

    std::optional<Action> prev;
    Decision best;
    auto legal = legal_actions(root);
    if (!legal.empty()) best.action = legal.front();
    const int first = profile.iterative_deepening ? std::min(1, options.depth) : options.depth;
    for (int d = first; d <= options.depth; ++d) {
        auto dec = visit(visit, root, d, -infinity, infinity, 0, prev);
        if (!dec) break;
        best = std::move(*dec);
        prev = best.action;
        stats.completed_depth = d;
        if (!prev || std::abs(best.score) >= win_score / 2) break;
    }
    stats.search.score = best.score;
    stats.search.action = best.action;
    return stats;
}

}  // namespace fallback_search

}  // namespace

ProfiledSearchResult search_profiled(const State& state, const SearchOptions& options,
                                     const SearchProfile& profile, const Evaluate& evaluate,
                                     const ChooseIndex& choose) {
    if (!evaluate || profile.quiescence_depth < 0)
        throw std::invalid_argument("Invalid profiled search evaluator or quiescence depth");
    fast::FastState fstate;
    fast::PieceMap map;
    if (!fast::compile_fast_state(state, fstate, map)) {
        return fallback_search::run_fallback(state, options, profile, evaluate, choose);
    }
    auto fast_eval = [&](const fast::FastState& fs, Player p) {
        return evaluate(fast::decode_fast_state(fs, map, state.turn, state.action_count), p);
    };
    return fast_search::FastProfiledEngine<decltype(fast_eval)>(
               options, profile, std::move(fast_eval), choose, state.player, map)
        .run(fstate);
}

ProfiledSearchResult search_profiled_cchef(const State& state, const SearchOptions& options,
                                           const SearchProfile& profile, const CchefConfig& config,
                                           const ChooseIndex& choose) {
    if (profile.quiescence_depth < 0)
        throw std::invalid_argument("Invalid profiled search quiescence depth");
    fast::FastState fstate;
    fast::PieceMap map;
    if (!fast::compile_fast_state(state, fstate, map)) {
        const Evaluate slow_eval = [&](const State& s, Player p) {
            return evaluate_cchef(s, p, config).score;
        };
        return fallback_search::run_fallback(state, options, profile, slow_eval, choose);
    }
    auto fast_eval = [&](const fast::FastState& fs, Player p) {
        return fast::fast_evaluate_cchef(fs, p, config).score;
    };
    return fast_search::FastProfiledEngine<decltype(fast_eval)>(
               options, profile, std::move(fast_eval), choose, state.player, map)
        .run(fstate);
}

}  // namespace commander
