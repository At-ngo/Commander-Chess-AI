#include "fast_state.hpp"
#include "air_defense.hpp"

#include <algorithm>
#include <cstdlib>

namespace commander::fast {
namespace {

using PT = PieceType;
using AT = ActionType;

inline Player other(Player p) { return p == Player::red ? Player::blue : Player::red; }
inline bool valid(Position p) { return p.row >= 0 && p.row < rows && p.col >= 0 && p.col < cols; }
inline bool sea(Position p) { return p.col < 2; }
inline bool river(Position p) { return p.row == 5 || p.row == 6; }
inline bool ford(Position p) { return river(p) && (p.col == 5 || p.col == 7); }
inline bool shore(Position p) { return p.col == 2 || (river(p) && p.col >= 2 && !ford(p)); }
inline bool navy_water(Position p) { return (p.col <= 2 || river(p)) && !ford(p); }
inline bool capturing(AT a) { return a == AT::capture || a == AT::bomb || a == AT::bombard; }
inline bool standing(AT a) { return a == AT::bomb || a == AT::bombard; }
inline bool relocating(AT a) { return a == AT::move || a == AT::capture || a == AT::board || a == AT::pickup; }
inline int sign(int n) { return (n > 0) - (n < 0); }

inline int distance(Position a, Position b) {
    return std::max(std::abs(a.row - b.row), std::abs(a.col - b.col));
}

inline bool line(Position a, Position b) {
    return a != b && (a.row == b.row || a.col == b.col ||
                      std::abs(a.row - b.row) == std::abs(a.col - b.col));
}

struct RayPath {
    std::array<Position, 16> pts;
    int len = 0;
    const Position* begin() const { return pts.data(); }
    const Position* end() const { return pts.data() + len; }
};

inline RayPath make_path(Position a, Position b, bool include_end = false) {
    RayPath out;
    if (!line(a, b)) {
        if (include_end) out.pts[out.len++] = b;
        return out;
    }
    const int dy = sign(b.row - a.row), dx = sign(b.col - a.col);
    for (Position cur{a.row + dy, a.col + dx}; cur != b; cur = {cur.row + dy, cur.col + dx}) {
        out.pts[out.len++] = cur;
    }
    if (include_end) out.pts[out.len++] = b;
    return out;
}

inline int at_board(const FastState& s, Position pos) {
    return valid(pos) ? s.board[pos.row * cols + pos.col] : -1;
}

inline int leader_of(const FastState& s, Player owner) {
    return s.leader_id[static_cast<int>(owner)];
}

inline int root_of(const FastState& s, int id) {
    for (int depth = 0; id >= 0 && depth <= s.piece_count; ++depth) {
        if (!s.pieces[id].alive) return -1;
        if (s.pieces[id].parent < 0) return id;
        id = s.pieces[id].parent;
    }
    return -1;
}

inline Position origin_of(const FastState& s, int id) {
    const int top = root_of(s, id);
    return top >= 0 ? s.pieces[top].pos() : Position{};
}

inline int capacity(PT t) {
    switch (t) {
        case PT::tank: case PT::engineer: case PT::headquarters: return 1;
        case PT::aircraft: case PT::navy: return 2;
        default: return 0;
    }
}

inline bool carry_type(PT carrier, PT passenger) {
    if (carrier == PT::headquarters) return passenger == PT::commander;
    if (carrier == PT::engineer)
        return passenger == PT::artillery || passenger == PT::anti_aircraft || passenger == PT::missile;
    if (carrier != PT::tank && carrier != PT::aircraft && carrier != PT::navy) return false;
    return passenger == PT::infantry || passenger == PT::militia || passenger == PT::commander ||
           (passenger == PT::tank && carrier != PT::tank) || (passenger == PT::aircraft && carrier == PT::navy);
}

inline bool can_carry(const FastState& s, int c_id, int p_id) {
    const auto& c = s.pieces[c_id];
    const auto& p = s.pieces[p_id];
    return c_id != p_id && c.player == p.player &&
           !(c.type == PT::headquarters && c.heroic) && carry_type(c.type, p.type);
}

inline std::uint64_t carried_mask(const FastState& s, int root_id) {
    std::uint64_t visited = 0;
    std::array<int, 8> queue;
    int qlen = 0;
    queue[qlen++] = root_id;
    for (int qi = 0; qi < qlen; ++qi) {
        const auto& cur = s.pieces[queue[qi]];
        for (int ci = 0; ci < cur.cargo_len; ++ci) {
            const int child = cur.cargo[ci];
            if (child >= 0 && s.pieces[child].alive) {
                const std::uint64_t bit = 1ULL << child;
                if (!(visited & bit) && child != root_id) {
                    visited |= bit;
                    queue[qlen++] = child;
                }
            }
        }
    }
    return visited;
}

inline int popcount64(std::uint64_t x) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_popcountll(x);
#else
    int c = 0;
    while (x) { x &= (x - 1); ++c; }
    return c;
#endif
}

bool can_board(const FastState& s, int p_id, int c_id) {
    if (p_id == c_id) return false;
    const auto& p = s.pieces[p_id];
    const auto& c = s.pieces[c_id];
    if (p.player != c.player || c.parent >= 0) return false;
    if (c.type == PT::headquarters) {
        if (c.heroic || p.type != PT::commander || c.cargo_len != 0) return false;
        return true;
    }
    if (!carry_type(c.type, p.type)) return false;
    if (c.type == PT::engineer && !river(origin_of(s, c_id))) return false;
    if (c.cargo_len == 1) {
        const int ex_id = c.cargo[0];
        if (ex_id >= 0 && s.pieces[ex_id].alive) {
            const auto& ex = s.pieces[ex_id];
            if ((c.type != PT::aircraft && c.type != PT::navy) ||
                (ex.type == p.type && p.type != PT::infantry && !(c.type == PT::navy && p.type == PT::tank)))
                return false;
        }
    }
    const int total = popcount64(carried_mask(s, c_id)) + 1 + popcount64(carried_mask(s, p_id));
    return total <= capacity(c.type);
}

bool split_possible(const FastState& s, int carrier_id) {
    const auto& carrier = s.pieces[carrier_id];
    std::array<int, 2> direct;
    int dlen = 0;
    for (int i = 0; i < carrier.cargo_len; ++i) {
        const int cid = carrier.cargo[i];
        if (cid >= 0 && s.pieces[cid].alive) direct[dlen++] = cid;
    }
    if (dlen == 0) return true;
    const auto pos = origin_of(s, carrier_id);
    if (!valid(pos) || sea(pos)) return false;
    if (dlen == 1) return true;
    const auto nest = [&](int c_id, int p_id) {
        return can_carry(s, c_id, p_id) && (s.pieces[c_id].type != PT::engineer || river(pos)) &&
               1 + popcount64(carried_mask(s, p_id)) <= capacity(s.pieces[c_id].type);
    };
    return dlen == 2 && (nest(direct[0], direct[1]) || nest(direct[1], direct[0]));
}

int delayed(const FastState& s, Player p) {
    int hq_id = -1;
    for (int i = 0; i < s.piece_count; ++i) {
        const auto& u = s.pieces[i];
        if (!u.alive || u.player != p || u.type == PT::commander) continue;
        if (u.type != PT::headquarters || hq_id >= 0 || u.heroic) return -1;
        hq_id = i;
    }
    const int cmd = leader_of(s, p);
    return (cmd >= 0 && hq_id >= 0 && s.pieces[cmd].parent == hq_id) ? cmd : -1;
}

int returned(const FastState& s, int ship_id) {
    const auto& ship = s.pieces[ship_id];
    if (ship.type != PT::navy || !s.compound.active) return -1;
    for (int i = 0; i < ship.cargo_len; ++i) {
        const int cid = ship.cargo[i];
        if (cid >= 0 && s.pieces[cid].alive && s.pieces[cid].type == PT::aircraft &&
            (s.compound.acted_mask & (1ULL << cid))) {
            return cid;
        }
    }
    return -1;
}

void detach(FastState& s, int p_id) {
    auto& p = s.pieces[p_id];
    if (p.parent >= 0 && s.pieces[p.parent].alive) {
        auto& par = s.pieces[p.parent];
        int w = 0;
        for (int i = 0; i < par.cargo_len; ++i) {
            if (par.cargo[i] != p_id) par.cargo[w++] = par.cargo[i];
        }
        par.cargo_len = static_cast<std::uint8_t>(w);
    }
    p.parent = -1;
}

void attach(FastState& s, int p_id, int carrier_id) {
    auto& p = s.pieces[p_id];
    auto& c = s.pieces[carrier_id];
    p.parent = static_cast<std::int8_t>(carrier_id);
    p.set_pos({-1, -1});
    for (int i = 0; i < c.cargo_len; ++i) {
        if (c.cargo[i] == p_id) return;
    }
    if (c.cargo_len < 2) c.cargo[c.cargo_len++] = static_cast<std::int8_t>(p_id);
}

void land_returned(FastState& s, const FastAction& a) {
    if (!a.carry || !(a.type == AT::move || a.type == AT::capture || a.type == AT::pickup)) return;
    if (a.piece < 0 || !s.pieces[a.piece].alive) return;
    const auto& ship = s.pieces[a.piece];
    const auto spos = ship.pos();
    if (!valid(spos) || sea(spos)) return;
    const int flight_id = returned(s, a.piece);
    if (flight_id >= 0) {
        s.pieces[flight_id].set_pos(spos);
        detach(s, flight_id);
        s.rebuild_index();
    }
}

bool sheltered(const FastState& s, int hq_id) {
    const auto& hq = s.pieces[hq_id];
    if (hq.type != PT::headquarters) return false;
    for (int i = 0; i < hq.cargo_len; ++i) {
        const int cid = hq.cargo[i];
        if (cid >= 0 && s.pieces[cid].alive && s.pieces[cid].type == PT::commander) return true;
    }
    return false;
}

inline bool aa_covers_fast(const FastPiece& unit, Position center, Position target) {
    const int dy = std::abs(target.row - center.row), dx = std::abs(target.col - center.col);
    const int dist = std::max(dy, dx);
    const bool missile = unit.type == PT::missile;
    if (dy == 0 || dx == 0) return dist <= (missile ? 2 : 1) + unit.heroic;
    if (dy == dx) return dist <= static_cast<int>(missile) + unit.heroic;
    return missile && unit.heroic && dist == 2 && std::min(dy, dx) == 1;
}

bool aa_check(const FastState& s, Player defender, Position pos, std::optional<Position> attack = {},
              int excluded = -1) {
    for (int i = 0; i < s.piece_count; ++i) {
        const auto& p = s.pieces[i];
        if (!p.alive || p.player != defender || i == excluded) continue;
        const auto center = fast_air_defense_origin(s, i);
        if (!valid(center) || (attack && aa_covers_fast(p, center, *attack))) continue;
        if (aa_covers_fast(p, center, pos)) return true;
    }
    return false;
}

bool threatens(const FastState& s, int pid, Position target) {
    const auto& p = s.pieces[pid];
    if (p.type == PT::headquarters && !p.heroic) return false;
    const auto from = origin_of(s, pid);
    if (!valid(from) || !line(from, target)) return false;
    if (p.parent >= 0 && sea(target) && p.type != PT::navy && p.type != PT::aircraft) return false;
    const int n = distance(from, target);
    const int victim_id = at_board(s, target);
    if (p.type == PT::missile) {
        return n <= ((from.row == target.row || from.col == target.col) ? 2 : 1) + p.heroic;
    }
    if (p.type == PT::artillery) return n <= 3 + p.heroic;
    if (p.type == PT::aircraft) {
        if (n > 4 + p.heroic) return false;
        if (p.heroic) return true;
        const auto defender = other(p.player);
        const int excluded = (victim_id >= 0 && s.pieces[victim_id].player == defender) ? victim_id : -1;
        for (auto mid : make_path(from, target)) {
            if (aa_check(s, defender, mid, target, excluded)) return false;
        }
        return true;
    }
    if (p.type == PT::navy) {
        if (!navy_water(from)) return false;
        if (victim_id < 0 || s.pieces[victim_id].type != PT::navy) return n <= 3 + p.heroic;
        if (n > 4 + p.heroic) return false;
        for (auto mid : make_path(from, target)) {
            const int blk = at_board(s, mid);
            if (blk >= 0 && s.pieces[blk].type == PT::navy) return false;
        }
        return true;
    }
    if (p.type == PT::commander && victim_id >= 0 && s.pieces[victim_id].type == PT::navy) return false;
    if (!movement_allows(p.type, p.heroic, target.row - from.row, target.col - from.col, true)) return false;
    for (auto mid : make_path(from, target)) {
        if (at_board(s, mid) >= 0) return false;
    }
    return true;
}

bool square_attacked_fast(const FastState& s, Position pos, Player attacker) {
    if (!valid(pos)) return false;
    for (int i = 0; i < s.piece_count; ++i) {
        if (s.pieces[i].alive && s.pieces[i].player == attacker && threatens(s, i, pos)) return true;
    }
    return false;
}

struct FastProjection {
    int removed = -1, moved = -1, attached = -1, parent = -1, detached = -1;
    Position destination{-1, -1}, detached_origin{-1, -1};
};

Position projected_position(const FastState& s, int id, const FastProjection& x) {
    const auto& p = s.pieces[id];
    if (x.detached >= 0 && p.parent == x.detached) return x.detached_origin;
    return id == x.moved ? x.destination : p.pos();
}

Position projected_commander(const FastState& s, int id, const FastProjection& x) {
    for (int depth = 0; id >= 0 && depth <= s.piece_count; ++depth) {
        if (!s.pieces[id].alive || id == x.removed) break;
        const auto& p = s.pieces[id];
        if (id == x.attached) id = x.parent;
        else if (id == x.moved || p.parent < 0 || p.parent == x.detached)
            return projected_position(s, id, x);
        else id = p.parent;
        if (id >= 0 && s.pieces[id].alive && s.pieces[id].type == PT::headquarters && !s.pieces[id].heroic) break;
    }
    return {};
}

bool facing(const FastState& s, const FastProjection& x = {}) {
    const auto red = projected_commander(s, leader_of(s, Player::red), x);
    const auto blue = projected_commander(s, leader_of(s, Player::blue), x);
    if (!valid(red) || !valid(blue) || (red.row != blue.row && red.col != blue.col)) return false;
    const auto mid = make_path(red, blue);
    for (int i = 0; i < s.piece_count; ++i) {
        const auto& p = s.pieces[i];
        if (!p.alive || i == x.removed || i == x.attached) continue;
        if (p.parent < 0 || i == x.moved || p.parent == x.detached) {
            const auto pp = projected_position(s, i, x);
            for (int k = 0; k < mid.len; ++k) {
                if (mid.pts[k] == pp) return false;
            }
        }
    }
    return true;
}

bool navy_route_ok(const FastState& s, int pid, Position from, Position to, bool enemy) {
    const auto& p = s.pieces[pid];
    const auto route = make_path(from, to, true);
    auto previous = from;
    for (auto pos : route) {
        if (previous.row != pos.row && previous.col != pos.col &&
            std::min(previous.col, pos.col) >= 2 &&
            (std::min(previous.row, pos.row) == 4 || std::min(previous.row, pos.row) == 6))
            return false;
        previous = pos;
    }
    for (auto pos : route) {
        if (!navy_water(pos)) return false;
    }
    for (auto pos : route) {
        const int unit = at_board(s, pos);
        if (unit >= 0 && pos != to && s.pieces[unit].type == PT::navy) return false;
        if (unit >= 0 && pos == to && !enemy && s.pieces[unit].player != p.player) return false;
    }
    return true;
}

bool terrain_ok(const FastState& s, int pid, Position from, Position to, bool capture, bool sea_boarding) {
    const auto& p = s.pieces[pid];
    if (p.type == PT::navy) return navy_route_ok(s, pid, from, to, capture);
    if (sea(to) && !sea_boarding) return false;
    if (p.type == PT::aircraft || capture || p.type == PT::commander || p.type == PT::tank ||
        p.type == PT::infantry || p.type == PT::militia || p.type == PT::engineer ||
        p.type == PT::headquarters) return true;
    const auto route = make_path(from, to, true);
    auto prev = from;
    for (auto pos : route) {
        if (river(prev) && river(pos) && prev.row != pos.row && std::min(prev.col, pos.col) >= 2) {
            if (prev.col != pos.col || !ford(pos)) return false;
        }
        prev = pos;
    }
    return true;
}

bool compound_eligible(const FastState& s, int pid) {
    if (!s.compound.active) return true;
    const auto& c = s.compound;
    if (c.used >= 3) return false;
    if (c.acted_mask & (1ULL << pid)) return false;
    const int top = at_board(s, c.origin());
    if (top < 0 || s.pieces[top].player != s.pieces[pid].player) return false;
    if (top != pid && !(carried_mask(s, top) & (1ULL << pid))) return false;
    return true;
}

bool validate_target(const FastState& s, const FastAction& a, int pid, int target_id) {
    const auto& p = s.pieces[pid];
    if (a.type == AT::board || a.type == AT::pickup) {
        const bool boarding = a.type == AT::board;
        if (target_id < 0 || s.pieces[target_id].player != p.player) return false;
        if (a.target >= 0 && a.target != target_id) return false;
        if (boarding && a.carrier >= 0 && a.carrier != target_id) return false;
        if (!boarding && a.passenger >= 0 && a.passenger != target_id) return false;
        if (!(boarding ? can_board(s, pid, target_id) : can_board(s, target_id, pid))) return false;
        if (boarding && p.type == PT::commander) {
            const int enemy = leader_of(s, other(p.player));
            const auto dest = projected_commander(s, enemy, {});
            const auto from = origin_of(s, target_id);
            if (valid(dest) && valid(from) && (dest.row == from.row || dest.col == from.col)) {
                const auto ray = make_path(from, dest);
                bool blocked = false;
                for (auto pos : ray) {
                    const int blk = at_board(s, pos);
                    if (blk >= 0 && blk != pid) { blocked = true; break; }
                }
                if (!blocked) return false;
            }
        }
    } else if (capturing(a.type)) {
        if (target_id < 0 || s.pieces[target_id].player == p.player) return false;
        if (a.target >= 0 && a.target != target_id) return false;
    } else if (target_id >= 0) {
        return false;
    }
    return true;
}

bool validate_route(const FastState& s, const FastAction& a, int pid, int target_id) {
    const auto& p = s.pieces[pid];
    const bool capture = capturing(a.type);
    const auto from = a.start(), to = a.end();
    if (capture && p.type == PT::commander && s.pieces[target_id].type == PT::navy) return false;
    if (from == to || !line(from, to)) return false;
    if (!movement_allows(p.type, p.heroic, to.row - from.row, to.col - from.col, capture)) return false;
    if (p.type == PT::navy) {
        if (capture && s.pieces[target_id].type != PT::navy) {
            if (distance(from, to) > 3 + p.heroic) return false;
            const bool open = navy_route_ok(s, pid, from, to, true) && shore(to) && !sheltered(s, target_id);
            if (open && a.type != AT::capture) return false;
            if (!open && a.type != AT::bombard) return false;
        } else if (capture) {
            for (auto pos : make_path(from, to)) {
                const int u = at_board(s, pos);
                if (u >= 0 && s.pieces[u].type == PT::navy) return false;
            }
            const bool open = navy_route_ok(s, pid, from, to, true);
            if (open && a.type != AT::capture) return false;
            if (!open && a.type != AT::bombard) return false;
        } else {
            if (!navy_route_ok(s, pid, from, to, false)) return false;
        }
    } else {
        if (p.type != PT::aircraft && !(capture && (p.type == PT::artillery || p.type == PT::missile))) {
            for (auto pos : make_path(from, to)) {
                if (at_board(s, pos) >= 0) return false;
            }
        }
        if (capture) {
            if (sea(to) || sheltered(s, target_id)) {
                if (a.type != (p.type == PT::aircraft ? AT::bomb : AT::bombard)) return false;
            } else if (p.type == PT::aircraft) {
                if (s.pieces[target_id].type == PT::aircraft && a.type != AT::capture) return false;
            } else if (a.type != AT::capture) {
                return false;
            }
        }
    }
    if (capture && (sea(to) || p.type == PT::navy)) return true;
    return terrain_ok(s, pid, from, to, capture, a.type == AT::board && target_id >= 0 && s.pieces[target_id].type == PT::navy);
}

inline int piece_value(const FastPiece& p) {
    return piece_points(p.type) + 10 * p.heroic;
}

void remove_mask(FastState& s, std::uint64_t mask) {
    for (int i = 0; i < s.piece_count; ++i) {
        if (mask & (1ULL << i)) {
            s.pieces[i].alive = false;
            s.pieces[i].parent = -1;
            s.pieces[i].cargo_len = 0;
            s.pieces[i].set_pos({-1, -1});
        } else if (s.pieces[i].alive && s.pieces[i].cargo_len > 0) {
            auto& p = s.pieces[i];
            int w = 0;
            for (int k = 0; k < p.cargo_len; ++k) {
                const int cid = p.cargo[k];
                if (cid >= 0 && !(mask & (1ULL << cid))) p.cargo[w++] = static_cast<std::int8_t>(cid);
            }
            p.cargo_len = static_cast<std::uint8_t>(w);
        }
    }
    s.rebuild_index();
}

void burn(FastState& s, Player player) {
    std::array<int, 8> stranded;
    int slen = 0;
    for (int i = 0; i < s.piece_count; ++i) {
        const auto& p = s.pieces[i];
        if (p.alive && p.player == player && p.type == PT::aircraft && !p.heroic && p.parent < 0 &&
            valid(p.pos()) && aa_check(s, other(player), p.pos())) {
            stranded[slen++] = i;
        }
    }
    if (slen == 0) return;
    int points = 0;
    for (int si = 0; si < slen; ++si) {
        const int aid = stranded[si];
        if (!s.pieces[aid].alive) continue;
        const std::uint64_t victims = (1ULL << aid) | carried_mask(s, aid);
        for (int i = 0; i < s.piece_count; ++i) {
            if (victims & (1ULL << i)) {
                const auto& p = s.pieces[i];
                points += piece_value(p) + (p.type == PT::commander ? 50 : 0);
            }
        }
        remove_mask(s, victims);
    }
    if (points) s.scores[static_cast<int>(other(player))] += points;
}

void promote_last(FastState& s) {
    for (auto side : {Player::red, Player::blue}) {
        int hq_id = -1, def_id = -1;
        int hqs = 0, defs = 0;
        for (int i = 0; i < s.piece_count; ++i) {
            const auto& p = s.pieces[i];
            if (!p.alive || p.player != side || p.type == PT::commander) continue;
            if (p.type == PT::headquarters) { ++hqs; hq_id = i; }
            else { ++defs; def_id = i; }
        }
        if (defs == 1 && !s.pieces[def_id].heroic) {
            s.pieces[def_id].heroic = true;
        } else if (defs == 0 && hqs == 1 && !s.pieces[hq_id].heroic) {
            const int cmd = leader_of(s, side);
            if (cmd >= 0 && s.pieces[cmd].parent == hq_id) continue;
            s.pieces[hq_id].heroic = true;
        }
    }
}

void promote_checkers(FastState& s) {
    const auto enemy = other(s.player);
    if (!fast_commander_in_check(s, enemy)) return;
    const int enemy_cmd = leader_of(s, enemy);
    const auto pos = origin_of(s, enemy_cmd);
    for (int i = 0; i < s.piece_count; ++i) {
        auto& p = s.pieces[i];
        if (p.alive && p.player == s.player && p.type != PT::commander && !p.heroic && threatens(s, i, pos)) {
            p.heroic = true;
        }
    }
}

void leave_cargo(FastState& s, int actor_id, Position pos) {
    auto& actor = s.pieces[actor_id];
    const int c0 = actor.cargo[0];
    const int c1 = actor.cargo_len > 1 ? actor.cargo[1] : -1;
    int first = c0, second = c1;
    if (second >= 0 && (!can_carry(s, first, second) || (s.pieces[first].type == PT::engineer && !river(pos)))) {
        std::swap(first, second);
    }
    actor.cargo_len = 0;
    s.pieces[first].parent = -1;
    s.pieces[first].set_pos(pos);
    if (second >= 0) attach(s, second, first);
}

FastCompound next_compound(const FastState& before, const FastAction& a, const FastState& after) {
    if (a.type == AT::board || a.type == AT::pickup) return {};
    if (before.compound.active) {
        auto ct = before.compound;
        ++ct.used;
        ct.acted_mask |= (1ULL << a.piece);
        const int top = at_board(after, ct.origin());
        if (ct.used < 3 && top >= 0 && after.pieces[top].player == before.player) {
            const std::uint64_t group = carried_mask(after, top) | (1ULL << top);
            if (group & ~ct.acted_mask) {
                ct.root = static_cast<std::int8_t>(top);
                return ct;
            }
        }
        return {};
    }
    const auto& actor = before.pieces[a.piece];
    if (actor.parent >= 0) {
        const int top = root_of(before, a.piece);
        if (top >= 0 && before.pieces[top].type != PT::headquarters && after.pieces[top].alive &&
            after.pieces[top].pos() == a.start()) {
            return {static_cast<std::int8_t>(top), a.start_row, a.start_col, 1, (1ULL << a.piece), true};
        }
        return {};
    }
    if (actor.type == PT::headquarters || actor.cargo_len == 0) return {};
    if (!a.carry && (a.type == AT::move || a.type == AT::capture)) {
        const int top = at_board(after, a.start());
        if (top >= 0 && after.pieces[top].player == before.player) {
            return {static_cast<std::int8_t>(top), a.start_row, a.start_col, 1, (1ULL << a.piece), true};
        }
    }
    if (standing(a.type) && after.pieces[a.piece].alive && after.pieces[a.piece].cargo_len > 0) {
        return {a.piece, a.start_row, a.start_col, 1, (1ULL << a.piece), true};
    }
    return {};
}

bool safety_ok(const FastState& before, const FastState& next) {
    const auto player = before.player;
    if (leader_of(before, player) < 0) return true;
    if (leader_of(next, player) < 0) return false;
    if (facing(next)) return false;
    if (fast_commander_in_check(next, player)) return false;
    return true;
}

bool execute_atomic(const FastState& before, const FastAction& a, FastState& next, bool& killed) {
    killed = false;
    const auto& actor = before.pieces[a.piece];
    const int target_id = a.type == AT::move ? -1 : at_board(before, a.end());
    const auto player = before.player;
    const auto enemy = other(player);
    const bool capture = capturing(a.type);
    bool transit = false;
    bool end_danger = false;
    if (actor.type == PT::aircraft && !actor.heroic) {
        end_danger = aa_check(before, enemy, a.end());
        for (auto pos : make_path(a.start(), a.end())) {
            if (aa_check(before, enemy, pos, capture && target_id >= 0 ? std::optional<Position>(a.end()) : std::nullopt,
                         capture && target_id >= 0 ? target_id : -1)) {
                transit = true;
                break;
            }
        }
    }
    land_returned(next, a);
    if (capture && target_id >= 0 && !transit) {
        if (before.pieces[target_id].type == PT::headquarters) {
            const auto tpos = next.pieces[target_id].pos();
            for (int i = 0; i < next.pieces[target_id].cargo_len; ++i) {
                const int cid = next.pieces[target_id].cargo[i];
                if (cid >= 0 && next.pieces[cid].alive) {
                    next.pieces[cid].parent = -1;
                    next.pieces[cid].set_pos(tpos);
                }
            }
            const int pts = piece_value(next.pieces[target_id]);
            remove_mask(next, 1ULL << target_id);
            next.scores[static_cast<int>(player)] += pts;
        } else {
            const std::uint64_t victims = (1ULL << target_id) | carried_mask(before, target_id);
            int points = 0;
            for (int i = 0; i < next.piece_count; ++i) {
                if (victims & (1ULL << i)) {
                    const auto& vp = next.pieces[i];
                    points += piece_value(vp);
                    if (vp.type == PT::commander) { killed = true; points += 50; }
                }
            }
            remove_mask(next, victims);
            next.scores[static_cast<int>(player)] += points;
        }
    }

    auto& moved = next.pieces[a.piece];
    const bool shot = transit || end_danger;
    const bool returns = moved.parent >= 0 && a.type == AT::bomb && !shot;
    if (moved.parent >= 0 && !returns) detach(next, a.piece);
    if ((a.type == AT::move || a.type == AT::capture) && (!a.carry || moved.type == PT::headquarters) &&
        moved.cargo_len > 0) {
        leave_cargo(next, a.piece, a.start());
    }
    if (shot) {
        const std::uint64_t victims = (1ULL << a.piece) | carried_mask(next, a.piece);
        int points = 0;
        for (int i = 0; i < next.piece_count; ++i) {
            if (victims & (1ULL << i)) points += piece_value(next.pieces[i]);
        }
        remove_mask(next, victims);
        next.scores[static_cast<int>(enemy)] += points;
    } else if (a.type == AT::board) {
        attach(next, a.piece, target_id);
    } else if (a.type == AT::pickup) {
        moved.set_pos(a.end());
        attach(next, target_id, a.piece);
    } else if (standing(a.type)) {
        moved.set_pos(returns ? Position{-1, -1} : a.start());
    } else {
        moved.set_pos(a.end());
    }
    next.rebuild_index();
    if (!killed && !next_compound(before, a, next).active) {
        burn(next, player);
    }
    promote_last(next);
    next.rebuild_index();
    return safety_ok(before, next);
}

template<class Sink>
bool enumerate_fast(const FastState& s, Sink sink, bool check_safety) {
    const int trapped = delayed(s, s.player);
    for (int i = 0; i < s.piece_count; ++i) {
        const auto& p = s.pieces[i];
        if (!p.alive || p.player != s.player || (trapped >= 0 && trapped != i) || !compound_eligible(s, i)) continue;
        const auto from = origin_of(s, i);
        if (!valid(from)) continue;
        const bool split = p.parent < 0 && p.type != PT::headquarters && p.cargo_len > 0 && split_possible(s, i);
        const auto si = static_cast<std::int8_t>(i);
        const auto sr = static_cast<std::int8_t>(from.row), sc = static_cast<std::int8_t>(from.col);
        for (const auto& d : cached_geometry(p.type, p.heroic, from.row, from.col)) {
            const Position to{d.y, d.x};
            const int target_id = at_board(s, to);
            const auto ti = static_cast<std::int8_t>(target_id);
            const auto er = static_cast<std::int8_t>(to.row), ec = static_cast<std::int8_t>(to.col);
            auto add = [&](AT type, bool carry = true) {
                FastAction a{type, si, ti,
                             type == AT::board ? ti : static_cast<std::int8_t>(-1),
                             type == AT::pickup ? ti : static_cast<std::int8_t>(-1),
                             sr, sc, er, ec, carry};
                return fast_validate_structural(s, a) && (!check_safety || fast_validate_safety(s, a)) && sink(a);
            };
            if (target_id < 0) {
                if (d.quiet && (add(AT::move) || (split && add(AT::move, false)))) return true;
            } else if (s.pieces[target_id].player != p.player) {
                if (d.capture && (add(AT::capture) || (split && add(AT::capture, false)) ||
                    add(p.type == PT::aircraft ? AT::bomb : AT::bombard))) return true;
            } else if (d.quiet) {
                if (can_board(s, i, target_id) && add(AT::board)) return true;
                if (p.parent < 0 && can_carry(s, i, target_id) && add(AT::pickup)) return true;
            }
        }
    }
    return false;
}

inline std::uint64_t splitmix64(std::uint64_t x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31);
}

}  // namespace

Position fast_air_defense_origin(const FastState& s, int unit_id) {
    const auto& unit = s.pieces[unit_id];
    if (unit.type != PT::anti_aircraft && unit.type != PT::missile && unit.type != PT::navy) return {};
    if (unit.parent < 0) return unit.pos();
    if (unit.type == PT::navy) return {};
    const int cid = unit.parent;
    return (cid >= 0 && s.pieces[cid].alive && s.pieces[cid].type == PT::engineer) ? s.pieces[cid].pos() : Position{};
}

bool fast_commander_in_check(const FastState& s, Player player) {
    const int cmd = leader_of(s, player);
    if (cmd < 0) return false;
    const int par = s.pieces[cmd].parent;
    if (par >= 0 && s.pieces[par].alive && s.pieces[par].type == PT::headquarters && !s.pieces[par].heroic) return false;
    const auto pos = origin_of(s, cmd);
    if (!valid(pos)) return false;
    return square_attacked_fast(s, pos, other(player));
}

bool fast_validate_structural(const FastState& s, const FastAction& a) {
    if (s.status != Status::ongoing || a.piece < 0 || a.piece >= s.piece_count || !s.pieces[a.piece].alive) return false;
    if (s.pieces[a.piece].player != s.player) return false;
    const int trap = delayed(s, s.player);
    if (trap >= 0) {
        if (a.piece != trap) return false;
        if (a.type != AT::move && a.type != AT::capture && a.type != AT::bombard) return false;
    }
    if (!compound_eligible(s, a.piece)) return false;
    if (!relocating(a.type) && !standing(a.type)) return false;
    const auto& actor = s.pieces[a.piece];
    if (a.type == AT::bomb && actor.type != PT::aircraft) return false;
    if (a.type == AT::bombard && actor.type == PT::aircraft) return false;
    const auto start = a.start(), end = a.end();
    if (!valid(start) || !valid(end) || start != origin_of(s, a.piece)) return false;
    if (relocating(a.type) && actor.type == PT::engineer && a.carry &&
        (actor.cargo_len > 0 || a.type == AT::pickup) && !river(end)) return false;
    if (relocating(a.type) && sea(start) && returned(s, a.piece) >= 0) return false;

    FastState landed_buf;
    const FastState* view_ptr = &s;
    if (relocating(a.type) && returned(s, a.piece) >= 0 && a.carry && !sea(start)) {
        landed_buf = s;
        land_returned(landed_buf, a);
        view_ptr = &landed_buf;
    }
    const FastState& view = *view_ptr;
    const auto& p = view.pieces[a.piece];
    if (!a.carry) {
        if (a.type != AT::move && a.type != AT::capture) return false;
        if (p.cargo_len == 0 || !split_possible(view, a.piece)) return false;
    }
    if (p.parent >= 0 && (standing(a.type) || a.type == AT::pickup)) {
        const int par = p.parent;
        if (!(a.type == AT::bomb && par >= 0 && view.pieces[par].alive && view.pieces[par].type == PT::navy))
            return false;
    }
    const int target_id = at_board(view, end);
    if (!validate_target(view, a, a.piece, target_id)) return false;
    if (!validate_route(view, a, a.piece, target_id)) return false;

    if (p.type == PT::commander && (a.type == AT::move || a.type == AT::capture || a.type == AT::board)) {
        const auto steps = make_path(start, end, true);
        for (auto pos : steps) {
            FastProjection x;
            if (pos == end && a.type == AT::board) { x.attached = a.piece; x.parent = target_id; }
            else { x.moved = a.piece; x.destination = pos; }
            if (pos == end && a.type == AT::capture) x.removed = target_id;
            if (facing(view, x)) return false;
        }
    }
    FastProjection x;
    if (capturing(a.type) && target_id >= 0 && !sheltered(view, target_id)) x.removed = target_id;
    if (a.type == AT::board) { x.attached = a.piece; x.parent = target_id; }
    if (a.type == AT::pickup) { x.attached = target_id; x.parent = a.piece; }
    if (relocating(a.type) && a.type != AT::board) { x.moved = a.piece; x.destination = end; }
    if ((a.type == AT::move || a.type == AT::capture) && (!a.carry || p.type == PT::headquarters) && p.cargo_len > 0) {
        x.detached = a.piece;
        x.detached_origin = start;
    }
    return !facing(view, x);
}

bool fast_validate_safety(const FastState& s, const FastAction& a) {
    FastState next = s;
    if (a.type == AT::end_turn || a.type == AT::confirm) {
        burn(next, s.player);
        return safety_ok(s, next);
    }
    if (a.piece < 0 || a.piece >= s.piece_count || !s.pieces[a.piece].alive || !valid(a.end()) ||
        ((a.type == AT::board || a.type == AT::pickup) && at_board(s, a.end()) < 0)) {
        return false;
    }
    bool killed = false;
    return execute_atomic(s, a, next, killed);
}

void fast_legal_actions(const FastState& s, FastMoveList& out) {
    out.clear();
    if (s.status != Status::ongoing || s.terminal) return;
    enumerate_fast(s, [&](const FastAction& a) { out.push_back(a); return false; }, true);
    if (s.compound.active) {
        FastAction end{AT::end_turn, -1, -1, -1, -1, -1, -1, -1, -1, true};
        if (out.empty() || fast_validate_safety(s, end)) out.push_back(end);
    }
}

void fast_structural_actions(const FastState& s, FastMoveList& out) {
    if (s.compound.active) {
        fast_legal_actions(s, out);
        return;
    }
    out.clear();
    if (s.status != Status::ongoing || s.terminal) return;
    enumerate_fast(s, [&](const FastAction& a) { out.push_back(a); return false; }, false);
}

bool fast_has_legal_action(const FastState& s) {
    if (s.status != Status::ongoing || s.terminal) return false;
    return s.compound.active || enumerate_fast(s, [](const FastAction&) { return true; }, true);
}

bool fast_apply_structural(const FastState& s, const FastAction& a, FastState& next, std::optional<Player>& winner) {
    winner.reset();
    if (s.status != Status::ongoing || s.terminal) return false;
    next = s;
    const auto player = s.player;
    if (a.type == AT::end_turn || a.type == AT::confirm) {
        if (!s.compound.active) return false;
        burn(next, player);
        if (!safety_ok(s, next)) return false;
        promote_last(next);
        promote_checkers(next);
    } else {
        bool killed = false;
        if (!execute_atomic(s, a, next, killed)) return false;
        promote_checkers(next);
        if (killed) {
            next.compound = {};
            winner = player;
            next.terminal = true;
            next.status = player == Player::red ? Status::red_win : Status::blue_win;
            return true;
        }
        next.compound = next_compound(s, a, next);
        if (next.compound.active) return true;
    }
    next.compound = {};
    next.player = other(player);
    return true;
}

bool compile_fast_state(const State& src, FastState& dst, PieceMap& map) {
    if (src.pieces.size() > kMaxFastPieces) return false;
    dst = FastState{};
    map.count = static_cast<int>(src.pieces.size());
    dst.piece_count = static_cast<std::uint8_t>(map.count);
    dst.player = src.player;
    dst.status = src.status;
    dst.terminal = src.terminal;
    dst.scores = src.scores;

    for (int i = 0; i < map.count; ++i) {
        map.names[i] = src.pieces[i].id;
        for (int j = 0; j < i; ++j) {
            if (map.names[j] == map.names[i]) return false;
        }
    }
    auto find_id = [&](const std::string& id) -> int {
        if (id.empty()) return -1;
        for (int i = 0; i < map.count; ++i) {
            if (map.names[i] == id) return i;
        }
        return -2;
    };

    for (int i = 0; i < map.count; ++i) {
        const auto& sp = src.pieces[i];
        if (sp.cargo.size() > 2) return false;
        auto& dp = dst.pieces[i];
        dp.alive = true;
        dp.type = sp.type;
        dp.player = sp.player;
        dp.heroic = sp.heroic;
        dp.set_pos(valid(sp.position) ? sp.position : Position{-1, -1});
        const int par = find_id(sp.parent);
        if (par == -2) return false;
        dp.parent = static_cast<std::int8_t>(par);
        dp.cargo_len = static_cast<std::uint8_t>(sp.cargo.size());
        for (std::size_t k = 0; k < sp.cargo.size(); ++k) {
            const int cid = find_id(sp.cargo[k]);
            if (cid < 0) return false;
            dp.cargo[k] = static_cast<std::int8_t>(cid);
        }
    }

    if (src.compound) {
        const int rid = find_id(src.compound->root);
        if (rid == -2) return false;
        dst.compound.active = true;
        dst.compound.root = static_cast<std::int8_t>(rid);
        dst.compound.origin_row = static_cast<std::int8_t>(src.compound->origin.row);
        dst.compound.origin_col = static_cast<std::int8_t>(src.compound->origin.col);
        dst.compound.used = static_cast<std::uint8_t>(src.compound->used);
        dst.compound.acted_mask = 0;
        for (const auto& aid : src.compound->acted) {
            const int idx = find_id(aid);
            if (idx >= 0) dst.compound.acted_mask |= (1ULL << idx);
        }
    }
    dst.rebuild_index();
    return true;
}

State decode_fast_state(const FastState& src, const PieceMap& map, int turn, int action_count) {
    State dst;
    dst.player = src.player;
    dst.status = src.status;
    dst.turn = turn;
    dst.action_count = action_count;
    dst.scores = src.scores;
    dst.terminal = src.terminal;
    dst.pieces.reserve(src.piece_count);
    for (int i = 0; i < src.piece_count; ++i) {
        const auto& p = src.pieces[i];
        if (!p.alive) continue;
        Piece out;
        out.id = map.names[i];
        out.type = p.type;
        out.player = p.player;
        out.position = p.parent < 0 && valid(p.pos()) ? p.pos() : Position{};
        out.parent = p.parent >= 0 ? map.names[p.parent] : std::string{};
        out.heroic = p.heroic;
        for (int k = 0; k < p.cargo_len; ++k) {
            if (p.cargo[k] >= 0 && src.pieces[p.cargo[k]].alive) {
                out.cargo.push_back(map.names[p.cargo[k]]);
            }
        }
        dst.pieces.push_back(std::move(out));
    }
    if (src.compound.active) {
        CompoundTurn ct;
        ct.root = src.compound.root >= 0 ? map.names[src.compound.root] : std::string{};
        ct.origin = src.compound.origin();
        ct.used = src.compound.used;
        for (int i = 0; i < src.piece_count; ++i) {
            if (src.compound.acted_mask & (1ULL << i)) ct.acted.insert(map.names[i]);
        }
        dst.compound = std::move(ct);
    }
    return dst;
}

Action decode_fast_action(const FastAction& src, const PieceMap& map) {
    if (src.type == AT::end_turn || src.type == AT::confirm) {
        return Action{src.type, {}, {}, {}, {}, {}, {}, true};
    }
    return Action{
        src.type,
        src.piece >= 0 ? map.names[src.piece] : std::string{},
        src.start(),
        src.end(),
        src.target >= 0 ? map.names[src.target] : std::string{},
        src.carrier >= 0 ? map.names[src.carrier] : std::string{},
        src.passenger >= 0 ? map.names[src.passenger] : std::string{},
        src.carry,
    };
}

std::uint64_t fast_action_hash(const FastAction& a) {
    const std::uint64_t packed =
        (static_cast<std::uint64_t>(a.type) & 0xfULL) |
        (static_cast<std::uint64_t>(static_cast<std::uint8_t>(a.piece)) << 4) |
        (static_cast<std::uint64_t>(static_cast<std::uint8_t>(a.target)) << 12) |
        (static_cast<std::uint64_t>(static_cast<std::uint8_t>(a.carrier)) << 20) |
        (static_cast<std::uint64_t>(static_cast<std::uint8_t>(a.passenger)) << 28) |
        (static_cast<std::uint64_t>(static_cast<std::uint8_t>(a.start_row)) << 36) |
        (static_cast<std::uint64_t>(static_cast<std::uint8_t>(a.start_col)) << 42) |
        (static_cast<std::uint64_t>(static_cast<std::uint8_t>(a.end_row)) << 48) |
        (static_cast<std::uint64_t>(static_cast<std::uint8_t>(a.end_col)) << 54) |
        (static_cast<std::uint64_t>(a.carry) << 60);
    const std::uint64_t h = splitmix64(packed);
    return h ? h : 1ULL;
}

FastHash fast_state_hash(const FastState& s) {
    const std::uint64_t meta = (static_cast<std::uint64_t>(s.player) << 1) |
                               (static_cast<std::uint64_t>(s.status) << 3) |
                               (static_cast<std::uint64_t>(s.terminal) << 7) |
                               (static_cast<std::uint64_t>(s.compound.active) << 8);
    std::uint64_t h1 = splitmix64(meta ^ 0x6a09e667f3bcc908ULL);
    std::uint64_t h2 = splitmix64(meta ^ 0xbb67ae8584caa73bULL);
    if (s.compound.active) {
        const std::uint64_t cpack =
            (static_cast<std::uint64_t>(static_cast<std::uint8_t>(s.compound.root)) << 24) |
            (static_cast<std::uint64_t>(static_cast<std::uint8_t>(s.compound.origin_row)) << 16) |
            (static_cast<std::uint64_t>(static_cast<std::uint8_t>(s.compound.origin_col)) << 8) |
            static_cast<std::uint64_t>(s.compound.used);
        h1 = splitmix64(h1 ^ cpack ^ s.compound.acted_mask);
        h2 = splitmix64(h2 + splitmix64(cpack) + splitmix64(s.compound.acted_mask));
    }
    std::uint64_t xor1 = 0, sum1 = 0, xor2 = 0, sum2 = 0;
    for (int i = 0; i < s.piece_count; ++i) {
        const auto& p = s.pieces[i];
        if (!p.alive) continue;
        const std::uint64_t pack =
            static_cast<std::uint64_t>(i) |
            (static_cast<std::uint64_t>(p.type) << 8) |
            (static_cast<std::uint64_t>(p.player) << 13) |
            (static_cast<std::uint64_t>(p.heroic) << 15) |
            (static_cast<std::uint64_t>(static_cast<std::uint8_t>(p.row)) << 16) |
            (static_cast<std::uint64_t>(static_cast<std::uint8_t>(p.col)) << 24) |
            (static_cast<std::uint64_t>(static_cast<std::uint8_t>(p.parent)) << 32) |
            (static_cast<std::uint64_t>(p.cargo_len) << 40) |
            (static_cast<std::uint64_t>(static_cast<std::uint8_t>(p.cargo_len > 0 ? p.cargo[0] : -1)) << 44) |
            (static_cast<std::uint64_t>(static_cast<std::uint8_t>(p.cargo_len > 1 ? p.cargo[1] : -1)) << 52);
        const std::uint64_t p1 = splitmix64(pack ^ 0x3c6ef372fe94f82bULL);
        const std::uint64_t p2 = splitmix64(pack + 0xa54ff53a5f1d36f1ULL);
        xor1 ^= p1;
        sum1 += p2;
        xor2 ^= p2;
        sum2 += p1;
    }
    h1 = splitmix64(h1 ^ xor1 ^ splitmix64(sum1));
    h2 = splitmix64(h2 ^ xor2 ^ splitmix64(sum2));
    if (h1 == 0 && h2 == 0) h1 = 1;
    return {h1, h2};
}

}  // namespace commander::fast
