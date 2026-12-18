#include "fast_state.hpp"
#include "air_defense.hpp"
#include "cchef_context.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>

namespace commander::fast {
namespace {

using T = PieceType;
using A = ActionType;
using cchef::advance;
using cchef::along;
using cchef::cross_river;
using cchef::deep_crosser;
using cchef::diagonal;
using cchef::direction;
using cchef::distance;
using cchef::ford;
using cchef::Grid;
using cchef::heavy;
using cchef::index;
using cchef::inside;
using cchef::line;
using cchef::navy_diagonal_land;
using cchef::orth;
using cchef::piercing;
using cchef::rays;
using cchef::river;
using cchef::shape;
using cchef::shore;
using cchef::sides;
using cchef::Units;
using cchef::water;

inline int side_of_fp(const FastPiece& p) { return static_cast<int>(p.player); }
inline double value_fp(const FastPiece& p) {
    return (p.type == T::commander ? 0 : piece_points(p.type)) + 10 * p.heroic;
}

inline int threat_range_fp(const FastPiece& p) {
    constexpr std::array<std::array<int, 2>, 11> limits{{
        {1, 2}, {1, 2}, {1, 2}, {2, 3}, {3, 4}, {1, 2}, {2, 3}, {4, 5}, {4, 5}, {1, 2}, {0, 2}
    }};
    return limits[static_cast<int>(p.type)][p.heroic];
}

inline bool aa_covers_fp(const FastPiece& unit, Position center, Position target) {
    const int dy = std::abs(target.row - center.row), dx = std::abs(target.col - center.col);
    const int dist = std::max(dy, dx);
    const bool missile = unit.type == T::missile;
    if (dy == 0 || dx == 0) return dist <= (missile ? 2 : 1) + unit.heroic;
    if (dy == dx) return dist <= static_cast<int>(missile) + unit.heroic;
    return missile && unit.heroic && dist == 2 && std::min(dy, dx) == 1;
}

class FastContext {
public:
    const FastState& state;
    int active_count = 0;
    std::array<int, kMaxFastPieces> active_to_slot;
    std::array<int, kMaxFastPieces> slot_to_active;
    Grid<int> occupied;
    std::array<Position, kMaxFastPieces> origins;
    std::array<Units, 2> pieces;
    std::array<Units, 2> ranged;
    std::array<Grid<bool>, 2> defended{};
    std::array<Grid<bool>, 2> danger{};
    std::array<int, 2> commander{{-1, -1}};
    std::array<int, 2> shelter{{-1, -1}};
    std::array<Position, 2> commander_pos{};
    std::array<bool, 2> check{};

    explicit FastContext(const FastState& s, bool compute_aa = true) : state(s) {
        slot_to_active.fill(-1);
        occupied.fill(-1);
        for (int slot = 0; slot < s.piece_count; ++slot) {
            if (!s.pieces[slot].alive) continue;
            const int i = active_count++;
            active_to_slot[i] = slot;
            slot_to_active[slot] = i;
        }
        for (int i = 0; i < active_count; ++i) {
            origins[i] = Position{};
            stack_cache_[i] = -1.0;
            const int slot = active_to_slot[i];
            const auto& p = s.pieces[slot];
            const int side = side_of_fp(p);
            pieces[side].push_back(i);
            if (p.type == T::commander && commander[side] < 0) commander[side] = i;
            if (p.parent < 0 && inside(p.pos())) occupied[index(p.pos())] = i;
            if (!compute_aa) continue;
            const auto center = fast_air_defense_origin(s, slot);
            if (!inside(center)) continue;
            for (int dy = -3; dy <= 3; ++dy) {
                for (int dx = -3; dx <= 3; ++dx) {
                    Position at{center.row + dy, center.col + dx};
                    if (inside(at) && aa_covers_fp(p, center, at)) {
                        if (at != center) defended[side][index(at)] = true;
                        danger[side][index(at)] = true;
                    }
                }
            }
        }
        for (auto side : sides) {
            for (int i : pieces[side]) {
                const int top = root(i);
                if (top < 0 || !inside(piece(top).pos())) continue;
                origins[i] = piece(top).pos();
                if (threat_range_fp(piece(i))) ranged[side].push_back(i);
            }
        }
        for (auto side : sides) {
            if (commander[side] < 0) continue;
            const int cmd = commander[side];
            const int parent = parent_of(cmd);
            const auto pos = commander_pos[side] = origins[cmd];
            if (parent >= 0 && piece(parent).type == T::headquarters && !piece(parent).heroic)
                shelter[side] = parent;
            check[side] = shelter[side] < 0 && inside(pos) && !attackers(1 - side, pos).empty();
        }
    }

    const FastPiece& piece(int i) const { return state.pieces[active_to_slot[i]]; }
    int slot_of(int i) const { return active_to_slot[i]; }
    int from_slot(int slot) const { return (slot >= 0 && slot < state.piece_count) ? slot_to_active[slot] : -1; }
    int parent_of(int i) const { return from_slot(piece(i).parent); }
    int occupant(Position p) const { return inside(p) ? occupied[index(p)] : -1; }

    int root(int i) const {
        for (int n = 0; i >= 0 && n <= active_count; ++n) {
            if (piece(i).parent < 0) return i;
            i = parent_of(i);
        }
        return -1;
    }

    bool blocked(Position a, Position b, Position ignored = {}) const {
        if (!line(a, b)) return false;
        const auto d = direction(a, b);
        for (a = along(a, d); a != b; a = along(a, d)) {
            if (a != ignored && occupant(a) >= 0) return true;
        }
        return false;
    }

    bool navy_route(int side, Position a, Position b, bool capture) const {
        if (!line(a, b)) return false;
        const auto d = direction(a, b);
        for (auto pos = along(a, d);; pos = along(pos, d)) {
            if (!water(pos) || navy_diagonal_land(a, pos)) return false;
            const int occ = occupant(pos);
            if (pos == b) return capture || occ < 0 || side_of_fp(piece(occ)) == side;
            if (occ >= 0 && (piece(occ).type == T::navy || side_of_fp(piece(occ)) != side)) return false;
            a = pos;
        }
    }

    bool terrain(int i, Position a, Position b, bool capture) const {
        const auto t = piece(i).type;
        if (t == T::navy) return navy_route(side_of_fp(piece(i)), a, b, capture);
        if (b.col < 2) return false;
        if (t == T::aircraft || deep_crosser(t) || capture) return true;
        const auto d = direction(a, b);
        while (a != b) {
            const auto next = along(a, d);
            if (!cross_river(t, a, next)) return false;
            a = next;
        }
        return true;
    }

    bool threatens(int i, Position target, bool guarding) const {
        const auto& p = piece(i);
        const auto pos = origins[i];
        if (!line(pos, target) || distance(pos, target) > threat_range_fp(p)) return false;
        if (p.parent >= 0 && target.col < 2 && p.type != T::navy) return false;
        if (p.type == T::navy) {
            if (!water(pos)) return false;
            const int occ = occupant(target);
            if ((occ >= 0 && piece(occ).type == T::navy) || (guarding && target.col < 2))
                return navy_route(side_of_fp(p), pos, target, true);
            return distance(pos, target) <= 3 + p.heroic;
        }
        if (!shape(p.type, p.heroic, pos, target, true)) return false;
        return piercing(p.type) || !blocked(pos, target);
    }

    const Units& attackers(int side, Position pos) {
        static const Units empty;
        if (!inside(pos)) return empty;
        const int sq = index(pos);
        auto& cached = hit_cache_[side][sq];
        if (!hit_ready_[side][sq]) {
            hit_ready_[side][sq] = 1;
            cached.clear();
            for (int i : ranged[side]) if (threatens(i, pos, false)) cached.push_back(i);
        }
        return cached;
    }

    const Units& defenders(int target) {
        auto& cached = guard_cache_[target];
        if (!guard_ready_[target]) {
            guard_ready_[target] = 1;
            cached.clear();
            if (piece(target).parent >= 0 || !inside(piece(target).pos())) return cached;
            for (int i : ranged[side_of_fp(piece(target))])
                if (i != target && threatens(i, piece(target).pos(), true)) cached.push_back(i);
        }
        return cached;
    }

    double stack(int target) {
        auto& cached = stack_cache_[target];
        if (cached >= 0.0) return cached;
        const auto& top = piece(target);
        cached = value_fp(top);
        Units stk{target};
        for (std::size_t i = 0; i < stk.size(); ++i) {
            const auto& cur = piece(stk[i]);
            for (int k = 0; k < cur.cargo_len; ++k) {
                const int child = from_slot(cur.cargo[k]);
                if (child < 0 || std::find(stk.begin(), stk.end(), child) != stk.end()) continue;
                stk.push_back(child);
                if (!(top.type == T::headquarters && !top.heroic && piece(child).type == T::commander))
                    cached += value_fp(piece(child));
            }
        }
        return cached;
    }

private:
    std::array<Grid<std::uint8_t>, 2> hit_ready_{};
    std::array<Grid<Units>, 2> hit_cache_;
    std::array<std::uint8_t, kMaxFastPieces> guard_ready_{};
    std::array<Units, kMaxFastPieces> guard_cache_;
    std::array<double, kMaxFastPieces> stack_cache_;
};

// ---- M: Material ----
double fast_material(FastContext& c, int side) {
    double total = 0.0;
    for (int i : c.pieces[side]) total += value_fp(c.piece(i));
    return total;
}

// ---- K & Q: King safety & Safe check ----
double check_safety(FastContext& c, int i, Position pos, int enemy) {
    const auto& p = c.piece(i);
    if (p.type == T::aircraft && !p.heroic && c.danger[enemy][index(pos)]) return 0.08;
    const auto& counters = c.attackers(enemy, pos);
    if (counters.empty()) return 1.0;
    const auto& guards = c.attackers(side_of_fp(p), pos);
    if (std::none_of(guards.begin(), guards.end(), [&](int g) { return g != i; })) return 0.10;
    for (int counter : counters) if (value_fp(c.piece(counter)) < value_fp(p)) return 0.25;
    return 0.60;
}

double check_force(FastContext& c, int defender, int i) {
    const auto pos = c.commander_pos[defender];
    if (!inside(pos)) return 0.0;
    if (c.shelter[defender] >= 0) return 0.45;
    int escapes = 0;
    for (int d = 0; d < 4; ++d) {
        const auto at = along(pos, rays[d]);
        if (!inside(at)) continue;
        const auto occ = c.occupant(at);
        if (occ >= 0 && side_of_fp(c.piece(occ)) != defender) continue;
        escapes += c.attackers(1 - defender, at).empty();
    }
    const auto t = c.piece(i).type;
    const double extra = piercing(t) || (t == T::navy && pos.col >= 2) ? 0.15 : 0.0;
    const std::array<double, 5> base{0.90, 0.72, 0.52, 0.35, 0.35};
    return std::min(1.0, base[escapes] + extra);
}

double latent_risk(FastContext& c, int side) {
    const auto pos = c.commander_pos[side];
    if (!inside(pos)) return 100.0;
    if (c.shelter[side] >= 0) {
        double result = 0.0;
        for (int i : c.attackers(1 - side, pos)) {
            const bool exposed = !c.attackers(side, c.origins[i]).empty() && c.defenders(i).empty();
            result = std::max(result, exposed ? 4.0 : 14.0);
        }
        return result;
    }
    double worst = 0.0;
    for (int i : c.ranged[1 - side]) {
        const auto& p = c.piece(i);
        if (p.type == T::commander) continue;
        const auto start = c.origins[i];
        if (distance(start, pos) > threat_range_fp(p) + 1) continue;
        std::array<Position, 8> cand_buf;
        int cand_n = 0;
        if (start.row != pos.row && start.col != pos.col) {
            for (Position cross : {Position{pos.row, start.col}, Position{start.row, pos.col}})
                if (shape(p.type, p.heroic, start, cross, false)) cand_buf[cand_n++] = cross;
        }
        if (cand_n == 0) {
            for (auto d : rays) {
                const auto square = along(pos, d);
                if (inside(square) && shape(p.type, p.heroic, start, square, false)) {
                    cand_buf[cand_n++] = square;
                    if (cand_n == 2) break;
                }
            }
        }
        for (int ci = 0; ci < cand_n; ++ci) {
            const auto at = cand_buf[ci];
            const auto occupant = c.occupant(at);
            if (occupant >= 0 && side_of_fp(c.piece(occupant)) != side) continue;
            if (p.type != T::aircraft && c.blocked(start, at)) continue;
            if (!shape(p.type, p.heroic, at, pos, true)) continue;
            if (!piercing(p.type) && p.type != T::navy && c.blocked(at, pos, start)) continue;
            if (p.type == T::aircraft && !p.heroic && c.danger[side][index(at)]) continue;
            const auto& counters = c.attackers(side, at);
            double estimate;
            if (counters.empty()) {
                const auto type = p.type;
                estimate = type == T::artillery || type == T::aircraft || type == T::navy || type == T::tank ? 14.0 : 10.0;
            } else {
                const auto& others = c.ranged[1 - side];
                const bool supported = std::any_of(others.begin(), others.end(), [&](int j) {
                    return j != i && distance(c.origins[j], at) <= threat_range_fp(c.piece(j));
                });
                estimate = supported ? 5.5 : 1.5;
            }
            worst = std::max(worst, estimate);
        }
    }
    int friends = 0;
    for (auto d : rays) {
        const int i = c.occupant(along(pos, d));
        friends += i >= 0 && side_of_fp(c.piece(i)) == side;
    }
    const auto structural = std::max(0, advance(pos, side) - 2) * 1.2 + (friends == 0 ? 2.5 : 0.0);
    return std::min(100.0, worst + structural);
}

void build_defenses(FastContext& c, const FastState& state, int side, const Units& checkers, FastMoveList& candidates) {
    candidates.clear();
    const auto cmd = c.commander[side];
    const auto cmd_pos = c.commander_pos[side];
    const auto add = [&](const FastAction& action) {
        if (fast_validate_structural(state, action) && candidates.size < kMaxFastMoves) {
            candidates.push_back(action);
        }
    };
    const auto make = [&](A type, int i, Position start, Position end, int target = -1, bool carry = true) {
        const auto slot_i = static_cast<std::int8_t>(c.slot_of(i));
        const auto slot_t = static_cast<std::int8_t>(target >= 0 ? c.slot_of(target) : -1);
        return FastAction{
            type, slot_i, slot_t,
            type == A::board ? slot_t : static_cast<std::int8_t>(-1),
            static_cast<std::int8_t>(-1),
            static_cast<std::int8_t>(start.row), static_cast<std::int8_t>(start.col),
            static_cast<std::int8_t>(end.row), static_cast<std::int8_t>(end.col),
            carry,
        };
    };
    if (checkers.size() == 1) {
        const int checker = checkers.front();
        const auto pos = c.origins[checker];
        if (inside(pos)) {
            for (int i : c.attackers(side, pos)) {
                const auto& p = c.piece(i);
                for (auto type : {A::capture, p.type == T::aircraft ? A::bomb : A::bombard}) {
                    add(make(type, i, c.origins[i], pos, checker));
                    if (p.parent < 0 && p.cargo_len > 0) add(make(type, i, c.origins[i], pos, checker, false));
                }
            }
        }
    }
    const auto& commander = c.piece(cmd);
    const int mover = commander.parent < 0 ? cmd : c.parent_of(cmd);
    if (mover >= 0 && inside(c.origins[mover])) {
        const auto start = c.origins[mover];
        const int rt = c.root(mover);
        Units actors{cmd};
        if (rt >= 0 && rt != cmd) actors.push_back(rt);
        for (int i : actors) {
            const auto& p = c.piece(i);
            const bool flight = p.type == T::aircraft;
            const int directions = p.heroic || flight || p.type == T::navy ? 8 : 4;
            const int reach = p.type == T::commander ? 11 : 4 + p.heroic;
            for (int d = 0; d < directions; ++d) {
                for (int step = 1; step <= reach; ++step) {
                    const auto at = along(start, rays[d], step);
                    if (!inside(at)) break;
                    const int target = c.occupant(at);
                    if (target < 0) {
                        if (flight && !p.heroic && c.danger[1 - side][index(at)]) break;
                        if (!c.attackers(1 - side, at).empty()) continue;
                        add(make(A::move, i, start, at));
                    } else {
                        add(make(side_of_fp(c.piece(target)) == side ? A::board : A::capture, i, start, at, target));
                        if (!flight) break;
                    }
                }
            }
        }
    }
    if (checkers.size() == 1) {
        const int checker = checkers.front();
        const auto pos = c.origins[checker];
        const auto t = c.piece(checker).type;
        if (line(pos, cmd_pos) && !piercing(t) && !(t == T::navy && water(pos) && cmd_pos.col >= 2)) {
            const auto dir = direction(pos, cmd_pos);
            for (auto at = along(pos, dir); at != cmd_pos; at = along(at, dir)) {
                for (int i : c.pieces[side]) {
                    const auto& p = c.piece(i);
                    if ((p.type == T::commander || p.type == T::headquarters) && !p.heroic) continue;
                    if (inside(c.origins[i]) && shape(p.type, p.heroic, c.origins[i], at, false))
                        add(make(A::move, i, c.origins[i], at));
                }
            }
        }
    }
}

double defense_cost(const FastState& after, const FastAction& action, int side, double material_before, double captured) {
    const bool moved_alive = action.piece >= 0 && after.pieces[action.piece].alive;
    const bool assess = moved_alive && after.pieces[action.piece].type != T::commander;
    const bool air = assess && after.pieces[action.piece].type == T::aircraft && !after.pieces[action.piece].heroic;
    double material_after = 0.0, hang = 0.0, disruption = 0.0;
    for (int s = 0; s < after.piece_count; ++s) {
        if (after.pieces[s].alive && side_of_fp(after.pieces[s]) == side) material_after += value_fp(after.pieces[s]);
    }
    if (!assess && captured > 0.0) return std::min(100.0, std::max(0.0, material_before - material_after));
    FastContext c(after, air);
    if (assess) {
        const int i = c.from_slot(action.piece);
        const auto at = c.origins[i];
        if (inside(at)) {
            const auto& refuters = c.attackers(1 - side, at);
            if (air && c.defended[1 - side][index(at)]) hang = std::max(hang, value_fp(after.pieces[action.piece]) * 0.85);
            if (!refuters.empty()) {
                double cheapest = 100.0;
                for (int j : refuters) cheapest = std::min(cheapest, value_fp(c.piece(j)));
                const auto stk = c.stack(i);
                if (c.defenders(i).empty()) hang = std::max(hang, stk * 0.8);
                else if (stk > cheapest) hang = std::max(hang, (stk - cheapest) * 0.7);
            }
        }
    }
    if (captured <= 0.0) {
        const auto pos = c.commander_pos[side];
        if (inside(pos) && c.shelter[side] < 0) {
            int safe = 0;
            for (int d = 0; d < 4; ++d) {
                const auto next = along(pos, rays[d]);
                if (!inside(next)) continue;
                const int i = c.occupant(next);
                if ((i < 0 || side_of_fp(c.piece(i)) == side) && c.attackers(1 - side, next).empty()) ++safe;
            }
            disruption = 4.0 + (safe <= 1 ? 4.0 : 0.0);
        } else if (c.shelter[side] >= 0) disruption = 2.0;
    }
    return std::min(100.0, std::max(0.0, material_before - material_after) + hang + disruption);
}

int defense_priority(A t) {
    if (t == A::capture || t == A::bomb || t == A::bombard) return 0;
    return t == A::board ? 1 : 2;
}

double active_risk(FastContext& c, int side) {
    FastState view = c.state;
    view.player = static_cast<Player>(side);
    view.compound = {};
    const auto& checkers = c.attackers(1 - side, c.commander_pos[side]);
    if (checkers.empty()) return 0.0;
    FastMoveList candidates;
    if (checkers.size() > 1) fast_legal_actions(view, candidates);
    else build_defenses(c, view, side, checkers, candidates);
    std::stable_sort(candidates.begin(), candidates.end(), [](const FastAction& a, const FastAction& b) {
        return defense_priority(a.type) < defense_priority(b.type);
    });
    const auto before = fast_material(c, side);
    double best = std::numeric_limits<double>::infinity();
    const int checker_slot = checkers.size() == 1 ? c.slot_of(checkers.front()) : -1;
    for (int ci = 0; ci < candidates.size; ++ci) {
        const auto& a = candidates[ci];
        const auto priority = defense_priority(a.type);
        if ((priority == 1 && best <= 2.0 + 1e-12) || (priority == 2 && best <= 4.0 + 1e-12)) return best;
        FastState after;
        std::optional<Player> winner;
        if (!fast_apply_structural(view, a, after, winner)) continue;
        double captured = 0.0;
        if (checker_slot >= 0 && a.target == checker_slot && !after.pieces[checker_slot].alive) {
            captured = value_fp(c.piece(checkers.front()));
        }
        best = std::min(best, defense_cost(after, a, side, before, captured));
        if (best <= 0.05) return 0.0;
    }
    if (std::isfinite(best)) return best;
    return fast_has_legal_action(view) ? 45.0 : 100.0;
}

double fast_king_risk(FastContext& c, int side) {
    if (c.commander[side] < 0) return 100.0;
    return c.check[side] ? active_risk(c, side) : latent_risk(c, side);
}

double fast_safe_check(FastContext& c, int side) {
    const int enemy = 1 - side;
    const auto target = c.commander_pos[enemy];
    if (!inside(target)) return 0.0;
    const bool shelt = c.shelter[enemy] >= 0;
    const auto& direct = c.attackers(side, target);
    double best = 0.0;
    for (int i : c.pieces[side]) {
        const auto& p = c.piece(i);
        const auto t = p.type;
        const auto start = c.origins[i];
        if (t == T::commander || (t == T::headquarters && !p.heroic) || !inside(start)) continue;
        if (std::find(direct.begin(), direct.end(), i) != direct.end()) {
            const auto benefit = (shelt ? 18.0 : 32.0) + (p.heroic ? 4.0 : 6.0);
            best = std::max(best, benefit * check_safety(c, i, start, enemy) * check_force(c, enemy, i));
        }
        if (distance(start, target) > threat_range_fp(p) + 2) continue;
        std::array<Position, 8> sc_buf;
        int sc_n = 0;
        if (target.row != start.row) sc_buf[sc_n++] = {target.row, start.col};
        if (target.col != start.col) sc_buf[sc_n++] = {start.row, target.col};
        if (p.heroic || piercing(t) || t == T::navy || t == T::militia) {
            const auto dir = direction(start, target);
            for (int step : {1, 2}) {
                const auto pos = along(start, dir, step);
                if (inside(pos) && pos != start && pos != target &&
                    std::find(sc_buf.data(), sc_buf.data() + sc_n, pos) == sc_buf.data() + sc_n) {
                    sc_buf[sc_n++] = pos;
                }
            }
        }
        const int end = std::min(sc_n, 3);
        for (int j = 0; j < end; ++j) {
            const auto dest = sc_buf[j];
            const int occ = c.occupant(dest);
            if (occ >= 0 && side_of_fp(c.piece(occ)) == side) continue;
            const bool capture = occ >= 0;
            if (!shape(t, p.heroic, start, dest, capture)) continue;
            if (t != T::aircraft && t != T::navy && !(capture && (t == T::artillery || t == T::missile)) &&
                c.blocked(start, dest)) continue;
            if (!c.terrain(i, start, dest, capture) || !shape(t, p.heroic, dest, target, true)) continue;
            if (!piercing(t) && t != T::navy && c.blocked(dest, target, start)) continue;
            const auto benefit = (shelt ? 16.0 : 28.0) + (p.heroic ? 3.0 : 5.0);
            best = std::max(best, benefit * check_safety(c, i, dest, enemy) * check_force(c, enemy, i) / 2.0);
        }
    }
    return best;
}

// ---- P & D: Position & Deployment ----
double terrain_weight(Position p) {
    const auto y = p.row, x = p.col;
    if (river(p) && x >= 2) return ford(p) ? 1.85 : 1.45;
    if ((y == 4 || y == 7) && x >= 3 && x <= 9) return x >= 5 && x <= 7 ? 1.25 : 1.10;
    if ((y == 3 || y == 8) && x >= 3 && x <= 8) return 1.00;
    if ((y <= 2 || y >= 9) && x >= 4 && x <= 8) return 1.05;
    if (x == 0) return 0.65;
    if (x == 1) return 1.05;
    return x == 2 ? 1.30 : 0.70;
}

double fast_position(FastContext& c, int side, const CchefPst* pst, double phase) {
    Grid<double> control{};
    double placement = 0.0;
    for (int i : c.pieces[side]) {
        const auto& p = c.piece(i);
        const auto pos = c.origins[i];
        if (!inside(pos)) continue;
        const int x = pos.col, adv = advance(pos, side);
        const bool hero = p.heroic;
        std::optional<double> bonus;
        if (pst && p.parent < 0) {
            auto row = pst->midgame.find(p.type);
            if (row != pst->midgame.end()) {
                const int square = index({adv, x});
                bonus = phase * row->second[square] + (1.0 - phase) * pst->endgame.at(p.type)[square];
            }
        }
        if (pst && pst->only) {
            placement += bonus.value_or(0.0);
            continue;
        }
        double static_placement = 0.0;
        auto ray_control = [&](int directions, int reach, double weight, bool stop, bool aircraft = false) {
            for (int d = 0; d < directions; ++d) {
                for (int step = 1; step <= reach; ++step) {
                    const auto at = along(pos, rays[d], step);
                    if (!inside(at)) break;
                    const auto square = index(at);
                    control[square] += aircraft && !hero && c.danger[1 - side][square] ? 0.08 : weight;
                    if (stop && c.occupied[square] >= 0) break;
                }
            }
        };
        switch (p.type) {
            case T::navy:
                if (x == 2) static_placement += 3.2;
                else if (x == 1) static_placement += 2.2;
                if (river(pos)) static_placement += 3.5;
                else if (adv >= 3 && adv <= 8) static_placement += 1.6;
                ray_control(8, 3 + hero, 0.45, false);
                break;
            case T::aircraft:
                if (p.parent >= 0) placement += 2.0;
                else if (!hero && c.defended[1 - side][index(pos)]) placement -= 18.0;
                else if (!hero && c.danger[1 - side][index(pos)]) placement -= 10.0;
                else if (adv >= 4) static_placement += 2.8;
                ray_control(8, 4 + hero, 0.42, false, true);
                break;
            case T::anti_aircraft:
            case T::missile: {
                const auto center = fast_air_defense_origin(c.state, c.slot_of(i));
                if (inside(center)) {
                    int allies = 0, fords = 0;
                    for (int dy = -3; dy <= 3; ++dy) {
                        for (int dx = -3; dx <= 3; ++dx) {
                            Position at{center.row + dy, center.col + dx};
                            if ((!dy && !dx) || !inside(at) || !aa_covers_fp(p, center, at)) continue;
                            control[index(at)] += 0.35;
                            if (ford(at)) ++fords;
                            const int occ = c.occupant(at);
                            if (occ >= 0 && side_of_fp(c.piece(occ)) == side &&
                                c.piece(occ).type != T::commander && c.piece(occ).type != T::headquarters)
                                ++allies;
                        }
                    }
                    placement += 1.2 * std::min(allies, 4) + 1.5 * std::min(fords, 2);
                }
                if (adv >= 3 && adv <= 7) static_placement += 1.8;
                break;
            }
            case T::artillery:
                if (adv >= 3 && adv <= 7) static_placement += 2.5;
                else if (adv >= 8) static_placement += 1.5;
                ray_control(8, 3 + hero, 0.38, false);
                break;
            case T::tank:
                if (ford(pos)) static_placement += 3.5;
                else if (adv >= 6) static_placement += 3.0;
                else if (adv >= 4) static_placement += 1.5;
                ray_control(hero ? 8 : 4, 2 + hero, 0.40, true);
                break;
            case T::engineer:
                if (pos.row == 5 + side) static_placement += 3.2;
                else if (adv >= 4) static_placement += 1.2;
                ray_control(hero ? 8 : 4, 1, 0.30, false);
                break;
            case T::infantry:
            case T::militia:
                if (adv >= 6) static_placement += 2.4;
                else if (adv >= 4) static_placement += 1.1;
                ray_control(hero || p.type == T::militia ? 8 : 4, 1 + hero, 0.32, true);
                break;
            case T::headquarters:
                if (hero) {
                    if (adv >= 4) static_placement += 1.5;
                    ray_control(8, 2, 0.30, true);
                }
                break;
            case T::commander: break;
        }
        placement += bonus.value_or(static_placement);
        if (p.parent < 0 && p.type != T::commander && p.type != T::headquarters) control[index(pos)] += 0.80;
    }
    double weighted = 0.0;
    for (int i = 0; i < static_cast<int>(control.size()); ++i)
        if (control[i] > 0.0) weighted += terrain_weight({i / cols, i % cols}) * std::min(control[i], 2.2);
    return placement + weighted;
}

double fast_deployment(FastContext& c, int side) {
    std::array<Position, kMaxFastPieces> engineers, heavy_weapons;
    int eng_n = 0, hw_n = 0, combat_count = 0;
    for (int i = 0; i < c.active_count; ++i) {
        const auto t = c.piece(i).type;
        combat_count += t != T::commander && t != T::headquarters;
    }
    for (int i : c.pieces[side]) {
        const auto pos = c.origins[i];
        if (!inside(pos)) continue;
        if (c.piece(i).type == T::engineer) engineers[eng_n++] = pos;
        if (heavy(c.piece(i).type)) heavy_weapons[hw_n++] = pos;
    }
    const auto cmd = c.commander_pos[side];
    double total = 0.0;
    for (int i : c.pieces[side]) {
        const auto& p = c.piece(i);
        const auto pos = c.origins[i];
        if (!inside(pos)) continue;
        const int adv = advance(pos, side), x = pos.col, parent = c.parent_of(i);
        double progress = 0.0;
        switch (p.type) {
            case T::tank:
                if (adv >= 6) progress += 5.5;
                else if (adv == 5) progress += x == 5 || x == 7 ? 4.2 : 3.2;
                else if (adv == 4) progress += 2.2;
                else if (adv == 3) progress += 1.0;
                if (p.cargo_len > 0 && adv >= 3) progress += 1.4;
                break;
            case T::infantry:
            case T::militia:
                if (adv >= 6) progress += 3.8;
                else if (adv >= 4) progress += 1.8;
                else if (adv >= 3) progress += 0.8;
                if (parent >= 0) {
                    const auto t = c.piece(parent).type;
                    if (t == T::tank || t == T::aircraft || t == T::navy) progress += adv >= 3 ? 1.6 : 0.9;
                }
                break;
            case T::engineer:
                if (pos.row == 5 + side) {
                    progress += 4.5;
                    int nearby = 0;
                    for (int wi = 0; wi < hw_n; ++wi) nearby += distance(pos, heavy_weapons[wi]) <= 2;
                    progress += std::min(nearby, 2);
                } else if (river(pos)) progress += 3.8;
                else if (adv >= 3 && adv <= 4) progress += 1.8;
                if (p.cargo_len > 0) progress += 2.2;
                break;
            case T::artillery:
                if (adv >= 4 && adv <= 7) progress += 4.0;
                else if (adv == 3 || adv >= 8) progress += 2.2;
                else progress -= 0.8;
                if (adv >= 4 && std::any_of(engineers.data(), engineers.data() + eng_n,
                                            [&](Position e) { return river(e) && distance(pos, e) <= 2; }))
                    progress += 1.2;
                break;
            case T::missile:
                if (adv >= 3 && adv <= 6) progress += 3.5;
                else if (adv >= 7) progress += 2.6;
                if (inside(cmd) && distance(pos, cmd) <= 3) progress += 1.0;
                break;
            case T::anti_aircraft: {
                if (adv >= 2 && adv <= 6) progress += 2.4;
                else if (adv == 7) progress += 1.6;
                if (inside(cmd) && distance(pos, cmd) <= 2) progress += 1.4;
                int nearby = 0;
                for (int wi = 0; wi < hw_n; ++wi) {
                    const auto w = heavy_weapons[wi];
                    nearby += w != pos && distance(pos, w) <= 1;
                }
                progress += 0.9 * std::min(nearby, 2);
                break;
            }
            case T::aircraft:
                if (!p.heroic && c.danger[1 - side][index(pos)]) progress -= 6.0;
                else if (p.parent >= 0) {
                    if (parent >= 0 && c.piece(parent).type == T::navy) progress += adv >= 3 ? 2.8 : 1.5;
                } else if (adv >= 4 && adv <= 8) progress += 4.2;
                else if (adv == 3 || adv >= 9) progress += 2.5;
                break;
            case T::navy:
                if (river(pos) && !ford(pos)) progress += 5.0;
                else if (x == 2 && adv >= 3 && adv <= 8) progress += 4.2;
                else if (x == 1 && adv >= 2 && adv <= 8) progress += 2.8;
                else if (adv <= 1 && x == 0) progress -= 1.0;
                if (p.cargo_len > 0 && (x == 1 || x == 2 || river(pos)) && adv >= 2) progress += 2.0;
                break;
            case T::commander:
                if (c.shelter[side] >= 0) progress += 2.0;
                else if (adv <= 2) progress += 1.2;
                else if (adv >= 4 && combat_count > 10) progress -= 2.2 * (adv - 3);
                break;
            case T::headquarters:
                if (p.heroic && adv >= 3) progress += 2.5;
                break;
        }
        total += progress;
    }
    return total;
}

// ---- C: Mobility ----
struct Estimate {
    int directions;
    int reach;
    double scale;
};

Estimate movement_est(const FastPiece& p) {
    const bool h = p.heroic;
    switch (p.type) {
        case T::commander: return {h ? 8 : 4, h ? 2 : 5, 0.28};
        case T::headquarters: return {8, h ? 2 : 0, 0.85};
        case T::infantry: case T::engineer: case T::anti_aircraft: return {h ? 8 : 4, 1 + h, 1.00};
        case T::militia: return {8, 1 + h, 1.00};
        case T::tank: return {h ? 8 : 4, 2 + h, 1.00};
        case T::missile: return {8, 2 + h, 0.90};
        case T::artillery: return {8, 3 + h, 0.90};
        case T::navy: case T::aircraft: return {8, 4 + h, 0.85};
    }
    return {};
}

Grid<double> square_control(FastContext& c, int side) {
    Grid<double> minimum;
    minimum.fill(std::numeric_limits<double>::infinity());
    for (int i : c.pieces[side]) {
        const auto& p = c.piece(i);
        const auto start = c.origins[i];
        if (!inside(start) || (p.type == T::navy && !water(start))) continue;
        auto estimate = movement_est(p);
        if (p.type == T::commander) estimate.reach = 1 + p.heroic;
        if (p.type == T::navy) estimate.reach = 3 + p.heroic;
        const auto v = value_fp(p);
        for (int d = 0; d < estimate.directions; ++d) {
            const int reach = estimate.reach - (p.type == T::missile && d >= 4);
            for (int step = 1; step <= reach; ++step) {
                const auto pos = along(start, rays[d], step);
                if (!inside(pos)) break;
                auto& hit = minimum[index(pos)];
                hit = std::min(hit, v);
                if (!piercing(p.type) && p.type != T::navy && c.occupant(pos) >= 0) break;
            }
        }
    }
    return minimum;
}

bool transport_kind(T carrier, T passenger) {
    if (carrier == T::engineer) return heavy(passenger);
    if (carrier == T::headquarters) return passenger == T::commander;
    if (carrier != T::tank && carrier != T::aircraft && carrier != T::navy) return false;
    return passenger == T::infantry || passenger == T::militia || passenger == T::commander ||
           (passenger == T::tank && carrier != T::tank) || (passenger == T::aircraft && carrier == T::navy);
}

double piece_mobility(FastContext& c, int i, const Grid<double>& own, const Grid<double>& enemy) {
    const auto& p = c.piece(i);
    const auto start = c.origins[i];
    const auto t = p.type;
    const auto h = p.heroic;
    if (!inside(start) || (t == T::navy && !water(start))) return 0.0;
    const int side = side_of_fp(p), before = advance(start, side);
    const auto pval = p.parent < 0 ? c.stack(i) : value_fp(p);
    const auto estimate = movement_est(p);
    double total = 0.0;
    for (int d = 0; d < estimate.directions; ++d) {
        auto previous = start;
        bool air_cut = false, navy_clear = true;
        for (int step = 1; step <= estimate.reach; ++step) {
            if (t == T::missile && d >= 4 && !h && step > 1) break;
            const auto pos = along(start, rays[d], step);
            if (!inside(pos)) break;
            const int square = index(pos), at = c.occupied[square];
            const bool ours = at >= 0 && side_of_fp(c.piece(at)) == side;
            const bool guarded = std::isfinite(own[square]), threatened = std::isfinite(enemy[square]);
            if (t == T::navy) {
                if (navy_diagonal_land(previous, pos) || !water(pos)) navy_clear = false;
                if (ours && c.piece(at).type == T::navy) navy_clear = false;
                if (at >= 0 && !ours) {
                    const bool ship = c.piece(at).type == T::navy;
                    if ((ship && navy_clear) || (!ship && step <= 3 + h))
                        total += estimate.scale * (threatened ? (guarded ? 0.6 : 0.25) : 1.0) * 1.35;
                    break;
                }
                if (!navy_clear) break;
                const auto useful = pos.col == 1 || pos.col == 2 || river(pos) ? 1.05 : 0.65;
                total += estimate.scale * (threatened ? (guarded ? 0.55 : 0.20) : 1.0) * useful;
            } else if (t == T::aircraft) {
                if (!h && c.danger[1 - side][square]) air_cut = true;
                if (at >= 0 && !ours) {
                    if (air_cut) {
                        if (c.stack(at) >= pval) total += estimate.scale * 0.35 * 1.25;
                    } else total += estimate.scale * (threatened ? (guarded ? 0.6 : 0.30) : 1.0) * 1.35;
                } else if (ours) {
                    if (p.parent < 0 && c.piece(at).type == T::navy && !air_cut) total += estimate.scale * 0.55;
                } else if (!air_cut && pos.col >= 2) {
                    const auto useful = advance(pos, side) >= before ? 1.05 : 0.70;
                    total += estimate.scale * (threatened ? (guarded ? 0.55 : 0.22) : 1.0) * useful;
                }
                if (air_cut) break;
            } else if (at >= 0) {
                if (!ours) {
                    const auto target = c.stack(at);
                    auto safe = 1.0;
                    if (threatened) {
                        if (guarded && pval <= target + enemy[square]) safe = 0.75;
                        else safe = pval <= target ? 0.55 : 0.15;
                    }
                    total += estimate.scale * safe * 1.40;
                } else if (step <= 2 && c.piece(at).parent < 0 &&
                           (c.piece(at).type != T::engineer || river(pos)) && transport_kind(c.piece(at).type, t)) {
                    total += estimate.scale * 0.45;
                }
                if (!piercing(t)) break;
            } else {
                if (pos.col < 2 || !cross_river(t, previous, pos) || (previous != start && c.occupant(previous) >= 0)) break;
                const int adv = advance(pos, side);
                const auto useful = adv > before || ford(pos) ? 1.12 : (adv == before ? 0.92 : 0.65);
                auto safe = 1.0;
                if (threatened) {
                    safe = guarded && enemy[square] >= pval ? 0.55 : (pval >= 20.0 ? 0.18 : 0.30);
                }
                total += estimate.scale * safe * useful;
            }
            previous = pos;
        }
    }
    if (p.parent >= 0) total *= 0.65;
    return t == T::commander && !h ? std::min(total, 2.5) : total;
}

double fast_mobility(FastContext& c, int side) {
    const auto own = square_control(c, side), enemy = square_control(c, 1 - side);
    double score = 0.0;
    for (int i : c.pieces[side]) score += piece_mobility(c, i, own, enemy);
    return score;
}

// ---- T: Tactical ----
bool stationary(FastContext& c, int attacker, int victim) {
    const auto& p = c.piece(attacker);
    const auto& target = c.piece(victim);
    if (victim == c.shelter[side_of_fp(target)]) return true;
    if (p.type == T::aircraft) return target.type != T::aircraft;
    if (p.type == T::navy) {
        if (target.type == T::navy) return false;
        return !shore(target.pos()) || !c.navy_route(side_of_fp(p), c.origins[attacker], target.pos(), true);
    }
    return target.col < 2;
}

bool retakers(FastContext& c, int side, Position pos, int excluded) {
    const auto& enemies = c.attackers(side, pos);
    return std::any_of(enemies.begin(), enemies.end(), [&](int i) { return i != excluded; });
}

double fraction(FastContext& c, int victim, int attacker, double stack_value, bool guarded, bool stands_still) {
    const auto& p = c.piece(attacker);
    const auto& target = c.piece(victim);
    const auto pos = c.origins[attacker];
    if (!inside(pos)) return 0.0;
    const double attacker_value = value_fp(p), divisor = std::max(10.0, stack_value);
    const bool dies = p.type == T::aircraft && !p.heroic && c.danger[side_of_fp(target)][index(target.pos())];
    if (stands_still) {
        if (dies) return std::max(0.10, (stack_value - attacker_value) / divisor);
        if (!retakers(c, side_of_fp(target), pos, victim)) return 0.94;
        if (attacker_value < stack_value)
            return std::clamp((stack_value - 0.65 * attacker_value) / divisor, 0.38, 0.88);
        return 0.18;
    }
    if (dies) return attacker_value < stack_value ? std::min(0.80, (stack_value - attacker_value) / divisor) : 0.10;
    if (!guarded) return 0.92;
    return attacker_value < stack_value ? std::clamp((stack_value - attacker_value) / divisor, 0.32, 0.85) : 0.10;
}

double risk(FastContext& c, int side) {
    std::array<double, kMaxFastPieces> risks;
    int risk_count = 0;
    for (int i : c.pieces[side]) {
        const auto& p = c.piece(i);
        if (p.parent >= 0 || !inside(p.pos()) || p.type == T::commander) continue;
        const auto stk = c.stack(i);
        if (stk <= 0) continue;
        const auto& attacks = c.attackers(1 - side, p.pos());
        const auto& guards = c.defenders(i);
        std::size_t displacing = 0;
        double loss = 0.0;
        for (int a : attacks) {
            const auto stands_still = stationary(c, a, i);
            if (!stands_still) ++displacing;
            loss = std::max(loss, fraction(c, i, a, stk, !guards.empty(), stands_still));
        }
        if (!guards.empty() && displacing > guards.size()) loss = std::max(loss, 0.55);
        else if (guards.empty() && attacks.size() >= 2) loss = std::max(loss, 0.96);
        if (p.type == T::aircraft && !p.heroic) {
            if (c.defended[1 - side][index(p.pos())]) loss = std::max(loss, guards.empty() ? 0.90 : 0.72);
            else if (c.danger[1 - side][index(p.pos())]) loss = std::max(loss, 0.65);
        }
        if (loss > 0) {
            if (p.cargo_len > 0) loss = std::min(1.0, loss + 0.05);
            risks[risk_count++] = loss * stk;
        }
    }
    if (risk_count == 0) return 0.0;
    std::sort(risks.data(), risks.data() + risk_count, std::greater<double>{});
    const bool passive = static_cast<int>(c.state.player) != side;
    double total = passive ? risks[0] : 0.20 * risks[0];
    for (int i = 1; i < risk_count; ++i) total += (passive ? 0.40 : 0.42) * risks[i];
    return total;
}

double threat_value(FastContext& c, int side) {
    double total = 0.0;
    std::array<std::array<double, kMaxFastPieces>, kMaxFastPieces> hits;
    std::array<int, kMaxFastPieces> hit_counts{};
    Units order;
    for (int i : c.pieces[1 - side]) {
        const auto& target = c.piece(i);
        if (target.parent >= 0 || !inside(target.pos()) || target.type == T::commander) continue;
        const auto stk = c.stack(i);
        if (stk <= 0) continue;
        const auto& attacks = c.attackers(side, target.pos());
        if (attacks.empty()) continue;
        const bool guarded = !c.defenders(i).empty();
        double best = 0.0;
        for (int a : attacks) {
            const auto& p = c.piece(a);
            const double av = value_fp(p);
            if (static_cast<int>(c.state.player) != side && p.parent < 0 && inside(p.pos()) &&
                !c.attackers(1 - side, p.pos()).empty() && c.defenders(a).empty()) continue;
            if (p.type == T::aircraft && !p.heroic && c.danger[1 - side][index(target.pos())] && stk <= av) continue;
            const bool clean = stationary(c, a, i) ? (!retakers(c, 1 - side, c.origins[a], i) || stk > av)
                                                   : (!guarded || av < stk);
            if (!clean) continue;
            if (hit_counts[a] == 0) order.push_back(a);
            hits[a][hit_counts[a]++] = stk;
            best = std::max(best, guarded ? stk - av : stk);
        }
        if (best > 0) total += std::min(6.0, 0.10 * best);
    }
    for (int i : order) {
        if (hit_counts[i] >= 2) {
            double* list = hits[i].data();
            std::nth_element(list, list + 1, list + hit_counts[i], std::greater<double>{});
            total += std::min(10.0, 0.20 * list[1]);
        }
    }
    return total;
}

double fast_tactical(FastContext& c, int side) {
    const int active = static_cast<int>(c.state.player);
    return (threat_value(c, side) * (side == active ? 0.65 : 0.25) -
            threat_value(c, 1 - side) * (side == active ? 0.25 : 0.65)) -
           (risk(c, side) - risk(c, 1 - side));
}

std::array<double, 7> effective_weights_fast(const FastContext& c, const CchefConfig& config) {
    if (!config.phase) return config.weights;
    const auto& phase = *config.phase;
    double mat = 0;
    std::array<int, 2> combat{};
    int mobile = 0, deployed = 0;
    for (int i = 0; i < c.active_count; ++i) {
        const auto& p = c.piece(i);
        if (p.type == T::commander) continue;
        mat += value_fp(p);
        if (p.type == T::headquarters) continue;
        const int s = side_of_fp(p);
        ++combat[s];
        ++mobile;
        if (p.parent >= 0 || (inside(p.pos()) && advance(p.pos(), s) >= 4)) ++deployed;
    }
    const auto ratio = std::min(1.0, mat / 900.0);
    const double depl = mobile ? static_cast<double>(deployed) / mobile : 1.0;
    double opening = 0.0, endgame = 0.0;
    if (ratio <= phase.endgame_threshold || std::min(combat[0], combat[1]) <= 5)
        endgame = std::clamp((phase.endgame_threshold + 0.15 - ratio) / 0.25, 0.65, 1.0);
    else if (ratio < phase.opening_threshold)
        endgame = std::max(0.0, (phase.opening_threshold - ratio) /
                                    std::max(1e-6, phase.opening_threshold - phase.endgame_threshold)) * 0.45;
    if (ratio >= phase.opening_threshold && depl < 0.55)
        opening = std::min(1.0, (0.55 - depl) / 0.38) * std::min(1.0, (ratio - 0.72) / 0.20);
    const auto sum = opening + endgame;
    const double middle = std::max(0.0, 1.0 - sum);
    if (sum > 1.0) { opening /= sum; endgame /= sum; }
    std::array<double, 7> weights{};
    for (int i : config.enabled) {
        const auto factor = opening * phase.modifiers[0][i] + middle * phase.modifiers[1][i] + endgame * phase.modifiers[2][i];
        weights[i] = std::max(0.0, config.weights[i] * factor);
    }
    if (phase.normalize) {
        double total = 0.0;
        for (auto weight : weights) total += weight;
        if (total <= 0.0) throw std::invalid_argument("CCHEF phase weights sum to zero");
        for (auto& weight : weights) weight /= total;
    }
    return weights;
}

}  // namespace

CchefScore fast_evaluate_cchef(const FastState& state, Player perspective, const CchefConfig& config) {
    FastContext context(state);
    CchefScore result;
    result.weights = effective_weights_fast(context, config);
    const auto* pst = config.pst ? &*config.pst : nullptr;
    double pst_phase = 1.0;
    if (pst) {
        double mat = 0.0;
        for (int i = 0; i < context.active_count; ++i) {
            const auto t = context.piece(i).type;
            if (t != T::commander && t != T::headquarters) mat += piece_points(t);
        }
        pst_phase = std::min(1.0, mat / 880.0);
    }
    const int side = static_cast<int>(perspective), enemy = 1 - side;
    for (int feature : config.enabled) {
        double val;
        switch (feature) {
            case 0: val = fast_material(context, side) - fast_material(context, enemy); break;
            case 1: val = fast_king_risk(context, enemy) - fast_king_risk(context, side); break;
            case 2: val = fast_safe_check(context, side) - fast_safe_check(context, enemy); break;
            case 3: val = fast_position(context, side, pst, pst_phase) - fast_position(context, enemy, pst, pst_phase); break;
            case 4: val = fast_mobility(context, side) - fast_mobility(context, enemy); break;
            case 5: val = fast_deployment(context, side) - fast_deployment(context, enemy); break;
            case 6: val = fast_tactical(context, side); break;
            default: throw std::invalid_argument("Invalid CCHEF feature");
        }
        result.raw[feature] = val;
        const auto norm = val / config.scales[feature];
        result.normalized[feature] = std::isfinite(norm) ? std::clamp(norm, -1.0, 1.0) : 0.0;
        result.score += result.normalized[feature] * result.weights[feature];
    }
    if (context.commander[side] < 0) { result.score = -1'000'000; result.terminal = true; }
    else if (context.commander[enemy] < 0) { result.score = 1'000'000; result.terminal = true; }
    else if (state.status != Status::ongoing) {
        const bool win = perspective == Player::red ? state.status == Status::red_win : state.status == Status::blue_win;
        result.score = state.status == Status::draw ? 0.0 : (win ? 1'000'000 : -1'000'000);
        result.terminal = true;
    } else if (!std::isfinite(result.score)) result.score = 0.0;
    return result;
}

}  // namespace commander::fast
