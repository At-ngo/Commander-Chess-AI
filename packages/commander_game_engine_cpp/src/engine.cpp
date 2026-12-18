#include "commander/engine.hpp"
#include "air_defense.hpp"

#include <algorithm>
#include <cstdlib>
#include <map>
#include <stdexcept>

namespace commander {
namespace {

using PT = PieceType;
using AT = ActionType;

Player other(Player p) { return p == Player::red ? Player::blue : Player::red; }
const char* name(Player p) { return p == Player::red ? "red" : "blue"; }
bool valid(Position p) { return p.row >= 0 && p.row < rows && p.col >= 0 && p.col < cols; }
bool sea(Position p) { return p.col < 2; }
bool river(Position p) { return p.row == 5 || p.row == 6; }
bool ford(Position p) { return river(p) && (p.col == 5 || p.col == 7); }
bool shore(Position p) { return p.col == 2 || (river(p) && p.col >= 2 && !ford(p)); }
bool navy_water(Position p) { return (p.col <= 2 || river(p)) && !ford(p); }

template<class S> auto find(S& s, const std::string& id) {
    auto it = std::find_if(s.pieces.begin(), s.pieces.end(), [&](const Piece& p) { return p.id == id; });
    return it == s.pieces.end() ? nullptr : &*it;
}

const Piece* at(const State& s, Position pos) {
    for (const auto& p : s.pieces) {
        if (p.parent.empty() && p.position == pos) return &p;
    }
    return nullptr;
}

const Piece* leader(const State& s, Player owner) {
    for (const auto& p : s.pieces) if (p.type == PT::commander && p.player == owner) return &p;
    return nullptr;
}

const Piece* root(const State& s, const Piece& piece) {
    auto p = &piece;
    for (std::size_t depth = 0; p && depth <= s.pieces.size(); ++depth) {
        if (p->parent.empty()) return p;
        p = find(s, p->parent);
    }
    return nullptr;
}

Position origin(const State& s, const Piece& p) {
    auto top = root(s, p);
    return top ? top->position : Position{};
}

bool line(Position a, Position b) {
    return a != b && (a.row == b.row || a.col == b.col ||
                      std::abs(a.row - b.row) == std::abs(a.col - b.col));
}

int distance(Position a, Position b) {
    return std::max(std::abs(a.row - b.row), std::abs(a.col - b.col));
}

int sign(int n) { return (n > 0) - (n < 0); }

std::vector<Position> path(Position a, Position b) {
    std::vector<Position> out;
    if (!line(a, b)) return out;
    const int dy = sign(b.row - a.row), dx = sign(b.col - a.col);
    for (a = {a.row + dy, a.col + dx}; a != b; a = {a.row + dy, a.col + dx}) out.push_back(a);
    return out;
}

Verdict reject(std::string code, std::string detail) { return {std::move(code), std::move(detail)}; }
bool capturing(AT a) { return a == AT::capture || a == AT::bomb || a == AT::bombard; }
bool standing(AT a) { return a == AT::bomb || a == AT::bombard; }
bool relocating(AT a) { return a == AT::move || a == AT::capture || a == AT::board || a == AT::pickup; }

bool has(const std::vector<std::string>& ids, const std::string& id) {
    return std::find(ids.begin(), ids.end(), id) != ids.end();
}

std::set<std::string> carried(const State& s, const Piece& piece) {
    std::set<std::string> visited{piece.id};
    std::vector<std::string> queue{piece.id};
    for (std::size_t i = 0; i < queue.size(); ++i) {
        for (const auto& id : find(s, queue[i])->cargo) {
            if (find(s, id) && visited.insert(id).second) queue.push_back(id);
        }
    }
    visited.erase(piece.id);
    return visited;
}

int capacity(PT t) {
    switch (t) {
        case PT::tank: case PT::engineer: case PT::headquarters: return 1;
        case PT::aircraft: case PT::navy: return 2;
        default: return 0;
    }
}

bool carry_type(PT carrier, PT passenger) {
    if (carrier == PT::headquarters) return passenger == PT::commander;
    if (carrier == PT::engineer)
        return passenger == PT::artillery || passenger == PT::anti_aircraft || passenger == PT::missile;
    if (carrier != PT::tank && carrier != PT::aircraft && carrier != PT::navy) return false;
    return passenger == PT::infantry || passenger == PT::militia || passenger == PT::commander ||
           (passenger == PT::tank && carrier != PT::tank) || (passenger == PT::aircraft && carrier == PT::navy);
}

bool can_carry(const Piece& c, const Piece& p) {
    return c.id != p.id && c.player == p.player &&
           !(c.type == PT::headquarters && c.heroic) && carry_type(c.type, p.type);
}

Verdict can_board(const State& s, const Piece& p, const Piece& c) {
    if (p.id == c.id || p.player != c.player)
        return reject("invalid_transport", "Phương tiện và quân phải cùng phe, khác ID.");
    if (!c.parent.empty())
        return reject("invalid_transport", "Không thể trực tiếp lên phương tiện đang nằm trong phương tiện khác.");
    if (c.type == PT::headquarters) {
        if (c.heroic) return reject("invalid_transport", "Sở chỉ huy Anh hùng không còn tiếp nhận Tư lệnh.");
        if (p.type != PT::commander || !c.cargo.empty())
            return reject("invalid_transport", "Sở chỉ huy chỉ tiếp nhận tối đa 1 Tư lệnh.");
        return {};
    }
    if (!carry_type(c.type, p.type)) return reject("invalid_transport", "Phương tiện không chở được loại quân này.");
    if (c.type == PT::engineer && !river(origin(s, c)))
        return reject("invalid_transport", "Công binh chỉ chở vũ khí nặng tại bờ sông.");
    if (c.cargo.size() == 1) {
        const auto existing = find(s, c.cargo.front());
        if (existing && ((c.type != PT::aircraft && c.type != PT::navy) ||
            (existing->type == p.type && p.type != PT::infantry && !(c.type == PT::navy && p.type == PT::tank))))
            return reject("invalid_transport", "Cặp hành khách không hợp lệ.");
    }
    if (carried(s, c).size() + 1 + carried(s, p).size() > static_cast<std::size_t>(capacity(c.type)))
        return reject("invalid_transport", "Phương tiện vượt quá sức chứa tối đa.");
    return {};
}

bool split_possible(const State& s, const Piece& carrier) {
    std::vector<const Piece*> direct;
    for (const auto& id : carrier.cargo) if (const auto p = find(s, id)) direct.push_back(p);
    if (direct.empty()) return true;
    const auto pos = origin(s, carrier);
    if (!valid(pos) || sea(pos)) return false;
    if (direct.size() == 1) return true;
    const auto nest = [&](const Piece& c, const Piece& p) {
        return can_carry(c, p) && (c.type != PT::engineer || river(pos)) &&
               1 + carried(s, p).size() <= static_cast<std::size_t>(capacity(c.type));
    };
    return direct.size() == 2 && (nest(*direct[0], *direct[1]) || nest(*direct[1], *direct[0]));
}

const Piece* delayed(const State& s, Player p) {
    const Piece* hq = nullptr;
    for (const auto& unit : s.pieces) {
        if (unit.player != p || unit.type == PT::commander) continue;
        if (unit.type != PT::headquarters || hq || unit.heroic) return nullptr;
        hq = &unit;
    }
    const auto cmd = leader(s, p);
    return cmd && hq && cmd->parent == hq->id ? cmd : nullptr;
}

const Piece* returned(const State& s, const Piece& ship) {
    if (ship.type != PT::navy || !s.compound) return nullptr;
    for (const auto& id : ship.cargo) {
        const auto p = find(s, id);
        if (p && p->type == PT::aircraft && s.compound->acted.count(id)) return p;
    }
    return nullptr;
}

void detach(State& s, Piece& p) {
    if (auto parent = find(s, p.parent)) {
        auto& cargo = parent->cargo;
        cargo.erase(std::remove(cargo.begin(), cargo.end(), p.id), cargo.end());
    }
    p.parent.clear();
}

void attach(Piece& p, Piece& carrier) {
    p.parent = carrier.id;
    p.position = {};
    if (!has(carrier.cargo, p.id)) carrier.cargo.push_back(p.id);
}

void land_returned(State& s, const Action& a) {
    if (!a.carry || !(a.type == AT::move || a.type == AT::capture || a.type == AT::pickup)) return;
    const auto ship = find(s, a.piece);
    if (!ship || !valid(ship->position) || sea(ship->position)) return;
    if (const auto flight = returned(s, *ship)) {
        auto& p = *find(s, flight->id);
        p.position = ship->position;
        detach(s, p);
    }
}

bool sheltered(const State& s, const Piece& hq) {
    if (hq.type != PT::headquarters) return false;
    for (const auto& p : s.pieces) if (p.type == PT::commander && p.parent == hq.id) return true;
    return false;
}

bool shape(const Piece& p, Position from, Position to, bool capture) {
    return movement_allows(p.type, p.heroic, to.row - from.row, to.col - from.col, capture);
}

bool aa(const State& s, Player defender, Position pos, std::optional<Position> attack = {},
        const std::string& excluded = "") {
    for (const auto& p : s.pieces) {
        if (p.player != defender || p.id == excluded) continue;
        const auto center = air_defense_origin(s, p);
        if (!valid(center) || (attack && air_defense_covers(p, center, *attack))) continue;
        if (air_defense_covers(p, center, pos)) return true;
    }
    return false;
}

bool threatens(const State& s, const Piece& p, Position target) {
    if (p.type == PT::headquarters && !p.heroic) return false;
    const auto from = origin(s, p);
    if (!valid(from) || !line(from, target)) return false;
    if (!p.parent.empty() && sea(target) && p.type != PT::navy && p.type != PT::aircraft) return false;
    const auto n = distance(from, target);
    const auto victim = at(s, target);
    if (p.type == PT::missile) {
        return n <= ((from.row == target.row || from.col == target.col) ? 2 : 1) + p.heroic;
    }
    if (p.type == PT::artillery) return n <= 3 + p.heroic;
    if (p.type == PT::aircraft) {
        if (n > 4 + p.heroic) return false;
        if (p.heroic) return true;
        const auto defender = other(p.player);
        const auto excluded = victim && victim->player == defender ? victim->id : "";
        for (auto mid : path(from, target)) if (aa(s, defender, mid, target, excluded)) return false;
        return true;
    }
    if (p.type == PT::navy) {
        if (!navy_water(from)) return false;
        if (!victim || victim->type != PT::navy) return n <= 3 + p.heroic;
        if (n > 4 + p.heroic) return false;
        for (auto mid : path(from, target)) {
            const auto block = at(s, mid);
            if (block && block->type == PT::navy) return false;
        }
        return true;
    }
    if (p.type == PT::commander && victim && victim->type == PT::navy) return false;
    if (!shape(p, from, target, true)) return false;
    for (auto mid : path(from, target)) if (at(s, mid)) return false;
    return true;
}

}  // namespace

Position air_defense_origin(const State& s, const Piece& unit) {
    if (unit.type != PT::anti_aircraft && unit.type != PT::missile && unit.type != PT::navy) return {};
    if (unit.parent.empty()) return unit.position;
    if (unit.type == PT::navy) return {};
    const auto carrier = find(s, unit.parent);
    return carrier && carrier->type == PT::engineer ? carrier->position : Position{};
}

bool commander_in_check(const State& s, Player player) {
    const auto cmd = leader(s, player);
    if (!cmd) return false;
    const auto parent = cmd->parent.empty() ? nullptr : find(s, cmd->parent);
    if (parent && parent->type == PT::headquarters && !parent->heroic) return false;
    const auto pos = origin(s, *cmd);
    if (!valid(pos)) return false;
    return square_attacked(s, pos, other(player));
}

bool square_attacked(const State& s, Position pos, Player attacker) {
    if (!valid(pos)) return false;
    for (const auto& p : s.pieces) if (p.player == attacker && threatens(s, p, pos)) return true;
    return false;
}

std::vector<Position> defense_positions(const State& s, Player player, const std::string& excluded,
                                       bool include_centers, std::optional<Position> target) {
    std::array<bool, rows * cols> covered_squares{};
    for (const auto& p : s.pieces) {
        if (p.player != player || p.id == excluded) continue;
        const auto center = air_defense_origin(s, p);
        if (!valid(center) || (target && air_defense_covers(p, center, *target))) continue;
        for (int dy = -3; dy <= 3; ++dy) {
            for (int dx = -3; dx <= 3; ++dx) {
                const Position pos{center.row + dy, center.col + dx};
                if (valid(pos) && (include_centers || pos != center) && air_defense_covers(p, center, pos))
                    covered_squares[pos.row * cols + pos.col] = true;
            }
        }
    }
    std::vector<Position> out;
    for (int idx = 0; idx < rows * cols; ++idx)
        if (covered_squares[idx]) out.push_back({idx / cols, idx % cols});
    return out;
}

Verdict validate_transport_plan(const State& s, const TransportPlan& plan) {
    std::set<std::string> passengers;
    std::map<std::string, const std::vector<std::string>*> lists;
    for (const auto& [id, children] : plan) {
        const auto carrier = find(s, id);
        if (!carrier) return reject("invalid_transport", "Không có phương tiện " + id + ".");
        const std::set<std::string> unique(children.begin(), children.end());
        if (unique.size() != children.size())
            return reject("invalid_transport", "Một quân bị liệt kê hai lần trong cargo.");
        for (const auto& child : children) {
            const auto p = find(s, child);
            if (!p) return reject("invalid_transport", "Không có quân " + child + ".");
            if (carrier->id == p->id || carrier->player != p->player)
                return reject("invalid_transport", "Phương tiện và quân phải cùng phe, khác ID.");
            if (carrier->type == PT::headquarters && carrier->heroic)
                return reject("invalid_transport", "Sở chỉ huy Anh hùng không chở Tư lệnh.");
            if (!carry_type(carrier->type, p->type))
                return reject("invalid_transport", "Phương tiện không chở được loại quân này.");
            if (!passengers.insert(child).second)
                return reject("invalid_transport", "Một quân có nhiều phương tiện cha.");
        }
        if (children.size() == 2) {
            const auto first = find(s, children[0])->type;
            const auto second = find(s, children[1])->type;
            if ((carrier->type != PT::aircraft && carrier->type != PT::navy) ||
                (first == second && first != PT::infantry && !(carrier->type == PT::navy && first == PT::tank)))
                return reject("invalid_transport", "Cặp hành khách không hợp lệ.");
        }
        lists[id] = &children;
    }
    for (const auto& entry : plan) {
        const auto& id = entry.first;
        std::set<std::string> visited{id};
        auto visit = [&](auto&& self, const std::string& current) -> bool {
            const auto list = lists.find(current);
            if (list == lists.end()) return true;
            for (const auto& child : *list->second)
                if (!visited.insert(child).second || !self(self, child)) return false;
            return true;
        };
        if (!visit(visit, id)) return reject("invalid_transport", "Có chu trình vận chuyển.");
        if (visited.size() - 1 > static_cast<std::size_t>(capacity(find(s, id)->type)))
            return reject("invalid_transport", "Phương tiện " + id + " vượt sức chứa.");
    }
    return {};
}

Verdict validate_deployment(const State& s, const std::set<std::string>& remaining, const TransportPlan& plan) {
    if (remaining.empty()) {
        if (!plan.empty()) return reject("invalid_compound", "Không còn quân ở gốc nhưng phương án chở vẫn chứa quân.");
        return {};
    }
    for (const auto& id : remaining)
        if (!find(s, id)) return reject("invalid_compound", "Thiếu quân trong tổ hợp còn lại.");
    const auto validation = validate_transport_plan(s, plan);
    if (!validation) return validation;
    std::size_t passengers = 0;
    for (const auto& [id, children] : plan) {
        if (!remaining.count(id))
            return reject("invalid_compound", "Sơ đồ chở chứa quân ngoài tập đang xét.");
        for (const auto& child : children)
            if (!remaining.count(child)) return reject("invalid_compound", "Sơ đồ chở chứa quân ngoài tập đang xét.");
        passengers += children.size();
    }
    if (remaining.size() - passengers != 1)
        return reject("invalid_compound", "Phải còn đúng một quân độc lập tại vị trí gốc.");
    return {};
}

namespace {

struct Projection {
    std::string removed, moved, attached, parent, detached;
    Position destination, detached_origin;
};

Position projected_position(const Piece& p, const Projection& x) {
    if (!x.detached.empty() && p.parent == x.detached) return x.detached_origin;
    return p.id == x.moved ? x.destination : p.position;
}

Position projected_commander(const State& s, const Piece* p, const Projection& x) {
    for (std::size_t depth = 0; p && depth <= s.pieces.size(); ++depth) {
        if (p->id == x.removed) break;
        if (p->id == x.attached) p = find(s, x.parent);
        else if (p->id == x.moved || p->parent.empty() || p->parent == x.detached)
            return projected_position(*p, x);
        else p = find(s, p->parent);
        if (p && p->type == PT::headquarters && !p->heroic) break;
    }
    return {};
}

bool facing(const State& s, const Projection& x = {}) {
    const auto red = projected_commander(s, leader(s, Player::red), x);
    const auto blue = projected_commander(s, leader(s, Player::blue), x);
    if (!valid(red) || !valid(blue) || (red.row != blue.row && red.col != blue.col)) return false;
    auto mid = path(red, blue);
    for (const auto& p : s.pieces) {
        if (p.id == x.removed || p.id == x.attached) continue;
        if (p.parent.empty() || p.id == x.moved || p.parent == x.detached) {
            if (std::find(mid.begin(), mid.end(), projected_position(p, x)) != mid.end()) return false;
        }
    }
    return true;
}

Verdict exposure(const State& s, const Projection& x) {
    if (facing(s, x)) return reject("commanders_facing", "Hành động khiến hai Tư lệnh đối mặt trực tiếp.");
    return {};
}

Verdict navy_route(const State& s, const Piece& p, Position from, Position to, bool enemy) {
    auto route = path(from, to);
    route.push_back(to);
    auto previous = from;
    for (const auto pos : route) {
        if (previous.row != pos.row && previous.col != pos.col &&
            std::min(previous.col, pos.col) >= 2 &&
            (std::min(previous.row, pos.row) == 4 || std::min(previous.row, pos.row) == 6))
            return reject("terrain_blocked", "Đường chéo Hải quân cắt qua đất liền.");
        previous = pos;
    }
    for (const auto pos : route) {
        if (!navy_water(pos))
            return reject("terrain_blocked", "Hải quân không thể đi qua đất liền hoặc ngầm đá.");
    }
    for (const auto pos : route) {
        const auto unit = at(s, pos);
        if (unit && pos != to && unit->type == PT::navy)
            return reject("path_blocked", "Hải quân không được đi xuyên Hải quân khác.");
        if (unit && pos == to && !enemy && unit->player != p.player)
            return reject("invalid_target", "Ô đích có quân địch.");
    }
    return {};
}

Verdict terrain(const State& s, const Piece& p, Position from, Position to,
                bool capture, bool sea_boarding) {
    if (p.type == PT::navy) return navy_route(s, p, from, to, capture);
    if (sea(to) && !sea_boarding)
        return reject("terrain_blocked", "Quân trên bộ/không quân không được đứng trên biển.");
    if (p.type == PT::aircraft || capture || p.type == PT::commander || p.type == PT::tank ||
        p.type == PT::infantry || p.type == PT::militia || p.type == PT::engineer ||
        p.type == PT::headquarters) return {};
    auto route = path(from, to);
    route.push_back(to);
    auto prev = from;
    for (const auto pos : route) {
        if (river(prev) && river(pos) && prev.row != pos.row && std::min(prev.col, pos.col) >= 2) {
            if (prev.col != pos.col)
                return reject("terrain_blocked", "Quân nặng không thể tự đi qua sông sâu theo đường chéo.");
            if (!ford(pos))
                return reject("terrain_blocked", "Quân nặng chỉ được qua nước sâu khi ăn thế chỗ bên kia sông.");
        }
        prev = pos;
    }
    return {};
}

Verdict compound_eligible(const State& s, const Piece& p) {
    if (!s.compound) return {};
    const auto& c = *s.compound;
    if (c.used >= 3) return reject("invalid_compound", "Tổ hợp đã đạt tối đa 3 hành động.");
    if (c.acted.count(p.id)) return reject("invalid_compound", "Quân này đã hành động trong lượt tổ hợp.");
    const auto top = at(s, c.origin);
    if (!top || top->player != p.player) return reject("invalid_compound", "Không còn tổ hợp tại gốc.");
    if (top->id != p.id && !carried(s, *top).count(p.id))
        return reject("invalid_compound", "Quân không thuộc tổ hợp đang triển khai.");
    return {};
}

Verdict validate_target(const State& s, const Action& a, const Piece& p, const Piece* target) {
    if (a.type == AT::board || a.type == AT::pickup) {
        const bool boarding = a.type == AT::board;
        if (!target || target->player != p.player)
            return reject("invalid_target", boarding ? "Cần phương tiện đồng minh tại đích để lên xe/tàu."
                          : "Cần quân đồng minh độc lập tại đích để đón.");
        if (!a.target.empty() && a.target != target->id) return reject("invalid_target", "ID mục tiêu không khớp.");
        if (boarding && !a.carrier.empty() && a.carrier != target->id) return reject("invalid_target", "ID phương tiện không khớp.");
        if (!boarding && !a.passenger.empty() && a.passenger != target->id) return reject("invalid_target", "ID quân được đón không khớp.");
        auto result = boarding ? can_board(s, p, *target) : can_board(s, *target, p);
        if (!result) return result;
        if (boarding && p.type == PT::commander) {
            const auto enemy = leader(s, other(p.player));
            const auto dest = projected_commander(s, enemy, {});
            const auto from = origin(s, *target);
            if (valid(dest) && valid(from) && (dest.row == from.row || dest.col == from.col)) {
                auto ray = path(from, dest);
                if (std::none_of(ray.begin(), ray.end(), [&](Position pos) {
                    const auto blocker = at(s, pos);
                    return blocker && blocker->id != p.id;
                })) return reject("commanders_facing", "Không thể lên phương tiện/Sở chỉ huy đang đối mặt Tư lệnh địch.");
            }
        }
    } else if (capturing(a.type)) {
        if (!target || target->player == p.player) return reject("invalid_target", "Cần quân địch tại vị trí mục tiêu.");
        if (!a.target.empty() && a.target != target->id) return reject("invalid_target", "ID mục tiêu không khớp.");
    } else if (target) return reject("invalid_target", "MOVE cần đích trống.");
    return {};
}

Verdict validate_route(const State& s, const Action& a, const Piece& p, const Piece* target) {
    const bool capture = capturing(a.type);
    const auto from = a.start, to = a.end;
    if (capture && p.type == PT::commander && target->type == PT::navy)
        return reject("invalid_target", "Tư lệnh không thể đánh Tàu chiến.");
    if (from == to) return reject("invalid_action", "Vị trí đích trùng vị trí đầu.");
    if (!line(from, to)) return reject("out_of_range", "Chỉ được đi thẳng hoặc chéo 45 độ.");
    if (!shape(p, from, to, capture)) return reject("out_of_range", "Hướng hoặc khoảng cách không hợp lệ.");
    if (p.type == PT::navy) {
        if (capture && target->type != PT::navy) {
            if (distance(from, to) > 3 + p.heroic)
                return reject("out_of_range", "Hải quân chỉ tấn công quân khác tàu trong tầm 3 đoạn (Anh hùng: 4).");
            const bool open = static_cast<bool>(navy_route(s, p, from, to, true)) && shore(to) && !sheltered(s, *target);
            if (open && a.type != AT::capture)
                return reject("invalid_action", "Hải quân đánh quân trên bờ thoáng phải thế chỗ.");
            if (!open && a.type != AT::bombard)
                return reject("invalid_action", "Hải quân bắn vào đất liền sâu hoặc qua vật cản phải dùng BOMBARD.");
        } else if (capture) {
            for (const auto pos : path(from, to)) {
                const auto unit = at(s, pos);
                if (unit && unit->type == PT::navy)
                    return reject("path_blocked", "Hải quân không được bắn xuyên Hải quân khác.");
            }
            const bool open = static_cast<bool>(navy_route(s, p, from, to, true));
            if (open && a.type != AT::capture)
                return reject("invalid_action", "Hải chiến khi đường biển thông suốt phải thế chỗ (CAPTURE).");
            if (!open && a.type != AT::bombard)
                return reject("invalid_action", "Hải quân bị vướng đất liền/ngầm đá phải bắn tại chỗ (BOMBARD).");
        } else {
            const auto check = navy_route(s, p, from, to, false);
            if (!check) return check;
        }
    } else {
        if (p.type != PT::aircraft && !(capture && (p.type == PT::artillery || p.type == PT::missile))) {
            for (const auto pos : path(from, to))
                if (at(s, pos)) return reject("path_blocked", "Có quân chắn trên đường.");
        }
        if (capture) {
            if (sea(to) || sheltered(s, *target)) {
                if (a.type != (p.type == PT::aircraft ? AT::bomb : AT::bombard))
                    return reject("invalid_action", "Đánh mục tiêu biển hoặc Sở chỉ huy che chở Tư lệnh phải đứng tại chỗ.");
            } else if (p.type == PT::aircraft) {
                if (target->type == PT::aircraft && a.type != AT::capture)
                    return reject("invalid_action", "Không chiến Máy bay vs Máy bay phải thế chỗ.");
            } else if (a.type != AT::capture)
                return reject("invalid_action", "Quân bộ ăn quân trên bộ phải dùng CAPTURE thế chỗ.");
        }
    }
    if (capture && (sea(to) || p.type == PT::navy)) return {};
    return terrain(s, p, from, to, capture, a.type == AT::board && target->type == PT::navy);
}

}  // namespace

Verdict validate_structural(const State& s, const Action& a) {
    if (s.status != Status::ongoing) return reject("game_over", "Trận đã kết thúc.");
    const auto actor = find(s, a.piece);
    if (!actor) return reject("piece_not_found", "Không tìm thấy quân.");
    if (actor->player != s.player) return reject("wrong_player", "Chưa đến lượt của quân này.");
    if (auto trap = delayed(s, s.player)) {
        if (actor != trap) return reject("invalid_action", "Tư lệnh phải rời Sở chỉ huy duy nhất trước.");
        if (a.type != AT::move && a.type != AT::capture && a.type != AT::bombard)
            return reject("invalid_action", "Tư lệnh phải rời khỏi Sở chỉ huy duy nhất.");
    }
    const auto eligible = compound_eligible(s, *actor);
    if (!eligible) return eligible;
    if (!relocating(a.type) && !standing(a.type)) return reject("invalid_action", "Loại hành động không hợp lệ.");
    if (a.type == AT::bomb && actor->type != PT::aircraft) return reject("invalid_action", "Chỉ Máy bay được sử dụng BOMB.");
    if (a.type == AT::bombard && actor->type == PT::aircraft) return reject("invalid_action", "Máy bay bắn tại chỗ phải sử dụng BOMB.");
    if (a.start.row == Action::missing_start || !valid(a.end))
        return reject("invalid_position", "Thiếu tọa độ hoặc đích nằm ngoài bàn.");
    if (a.start != origin(s, *actor)) return reject("invalid_origin", "Sai vị trí xuất phát của quân/tổ hợp.");
    if (relocating(a.type) && actor->type == PT::engineer && a.carry &&
        (!actor->cargo.empty() || a.type == AT::pickup) && !river(a.end))
        return reject("terrain_blocked", "Công binh chỉ chở quân nặng trong hai bờ sông.");
    if (relocating(a.type) && sea(a.start) && returned(s, *actor))
        return reject("invalid_compound", "Tàu phải ở lại cho Máy bay về đậu ngoài biển.");

    std::optional<State> landed;
    if (relocating(a.type) && returned(s, *actor) && a.carry && !sea(a.start)) {
        landed = s;
        land_returned(*landed, a);
    }
    const State& view = landed ? *landed : s;
    const auto& p = *find(view, a.piece);
    if (!a.carry) {
        if (a.type != AT::move && a.type != AT::capture)
            return reject("invalid_action", "Chỉ MOVE hoặc CAPTURE mới dùng carry_cargo=False.");
        if (p.cargo.empty()) return reject("invalid_action", "Quân không cõng quân nào để tách lẻ.");
        if (!split_possible(view, p))
            return reject("invalid_transport", "Không thể bỏ lại toàn bộ quân đang cõng tại vị trí xuất phát.");
    }
    if (!p.parent.empty() && (standing(a.type) || a.type == AT::pickup)) {
        const auto parent = find(view, p.parent);
        if (!(a.type == AT::bomb && parent && parent->type == PT::navy))
            return reject("invalid_transport", "Quân đang được chở bắt buộc phải rời khỏi phương tiện (không đứng tại chỗ hoặc đón thêm).");
    }
    const auto target = at(view, a.end);
    auto check = validate_target(view, a, p, target);
    if (!check) return check;
    check = validate_route(view, a, p, target);
    if (!check) return check;

    if (p.type == PT::commander && (a.type == AT::move || a.type == AT::capture || a.type == AT::board)) {
        auto steps = path(a.start, a.end);
        steps.push_back(a.end);
        for (auto pos : steps) {
            Projection x;
            if (pos == a.end && a.type == AT::board) { x.attached = p.id; x.parent = target->id; }
            else { x.moved = p.id; x.destination = pos; }
            if (pos == a.end && a.type == AT::capture) x.removed = target->id;
            check = exposure(view, x);
            if (!check) return check;
        }
    }
    Projection x;
    if (capturing(a.type) && !sheltered(view, *target)) x.removed = target->id;
    if (a.type == AT::board) { x.attached = p.id; x.parent = target->id; }
    if (a.type == AT::pickup) { x.attached = target->id; x.parent = p.id; }
    if (relocating(a.type) && a.type != AT::board) { x.moved = p.id; x.destination = a.end; }
    if ((a.type == AT::move || a.type == AT::capture) &&
        (!a.carry || p.type == PT::headquarters) && !p.cargo.empty()) {
        x.detached = p.id;
        x.detached_origin = a.start;
    }
    return exposure(view, x);
}

namespace {

std::vector<std::string> casualties(const State& s, const Piece& root_piece) {
    std::set<std::string> collected;
    auto visit = [&](auto&& self, const Piece& p) -> void {
        std::set<std::string> direct;
        for (const auto& child : s.pieces) if (child.parent == p.id) direct.insert(child.id);
        if (direct.size() != p.cargo.size() || direct != std::set<std::string>(p.cargo.begin(), p.cargo.end()))
            throw std::invalid_argument("Quan hệ cargo/carried_by không nhất quán tại " + p.id + ".");
        for (const auto& id : p.cargo) {
            if (id == root_piece.id || !collected.insert(id).second)
                throw std::invalid_argument("Phát hiện quân xuất hiện lặp trong tổ hợp vận chuyển.");
            self(self, *find(s, id));
        }
    };
    visit(visit, root_piece);
    std::vector<std::string> result{root_piece.id};
    result.insert(result.end(), collected.begin(), collected.end());
    return result;
}

void remove(State& s, const std::vector<std::string>& ids) {
    auto& pieces = s.pieces;
    pieces.erase(std::remove_if(pieces.begin(), pieces.end(), [&](const Piece& p) { return has(ids, p.id); }), pieces.end());
}

int value(const Piece& p) {
    return piece_points(p.type) + 10 * p.heroic;
}

void award(State& s, Player player, int n, std::vector<Event>* events, const char* detail) {
    s.scores[static_cast<std::size_t>(player)] += n;
    if (events) events->push_back({"points_awarded", "", detail, n});
}

void burn(State& s, Player player, std::vector<Event>* events) {
    std::vector<std::string> stranded;
    for (const auto& p : s.pieces) {
        if (p.player == player && p.type == PT::aircraft && !p.heroic && p.parent.empty() &&
            valid(p.position) && aa(s, other(player), p.position)) stranded.push_back(p.id);
    }
    int points = 0;
    for (const auto& id : stranded) {
        const auto aircraft = find(s, id);
        if (!aircraft) continue;
        const auto victims = casualties(s, *aircraft);
        for (const auto& victim : victims) {
            const auto& p = *find(s, victim);
            points += value(p) + (p.type == PT::commander ? 50 : 0);
            if (events) {
                if (victim == id)
                    events->push_back({"air_shot_down", victim, "Máy bay ở lại trong vành đai lửa phòng không đối phương khi sang lượt mới và bị bắn hạ."});
                else events->push_back({"cargo_lost", victim, "Quân chở trên máy bay bị tiêu diệt theo."});
            }
        }
        remove(s, victims);
    }
    if (points) award(s, other(player), points, events, "Đối phương cộng điểm phòng không trì hoãn.");
}

void promote_last(State& s, std::vector<Event>* events) {
    for (auto side : {Player::red, Player::blue}) {
        Piece* hq = nullptr;
        Piece* defender = nullptr;
        int headquarters = 0, defenders = 0;
        for (auto& p : s.pieces) {
            if (p.player != side || p.type == PT::commander) continue;
            if (p.type == PT::headquarters) { ++headquarters; hq = &p; }
            else { ++defenders; defender = &p; }
        }
        if (defenders == 1 && !defender->heroic) {
            defender->heroic = true;
            if (events) events->push_back({"hero_promoted", defender->id, "Tự phong Anh hùng cho quân bảo vệ cuối cùng (ngoại trừ Sở chỉ huy)."});
        } else if (defenders == 0 && headquarters == 1 && !hq->heroic) {
            const auto cmd = leader(s, side);
            if (cmd && cmd->parent == hq->id) continue;
            hq->heroic = true;
            if (events) events->push_back({"hero_promoted", hq->id, "Tự phong Sở chỉ huy duy nhất thành Bộ binh Anh hùng khi chỉ còn 1 Sở chỉ huy và Tư lệnh."});
        }
    }
}

void promote_checkers(State& s, std::vector<Event>* events) {
    const auto enemy = other(s.player);
    if (!commander_in_check(s, enemy)) return;
    const auto pos = origin(s, *leader(s, enemy));
    for (auto& p : s.pieces) {
        if (p.player == s.player && p.type != PT::commander && !p.heroic && threatens(s, p, pos)) {
            p.heroic = true;
            if (events) events->push_back({"hero_promoted", p.id, "Phong Anh hùng cho quân chiếu Tư lệnh đối phương."});
        }
    }
}

void leave_cargo(State& s, Piece& actor, Position pos) {
    const auto ids = actor.cargo;
    auto first = find(s, ids.at(0));
    auto second = ids.size() > 1 ? find(s, ids[1]) : nullptr;
    if (second && (!can_carry(*first, *second) || (first->type == PT::engineer && !river(pos))))
        std::swap(first, second);
    actor.cargo.clear();
    first->parent.clear();
    first->position = pos;
    if (second) attach(*second, *first);
}

std::optional<CompoundTurn> next_compound(const State& before, const Action& a, const State& after) {
    if (a.type == AT::board || a.type == AT::pickup) return {};
    if (before.compound) {
        auto ct = *before.compound;
        ++ct.used;
        ct.acted.insert(a.piece);
        const auto top = at(after, ct.origin);
        if (ct.used < 3 && top && top->player == before.player) {
            auto ids = carried(after, *top);
            ids.insert(top->id);
            for (const auto& id : ids) {
                if (!ct.acted.count(id)) { ct.root = top->id; return ct; }
            }
        }
        return {};
    }
    const auto& actor = *find(before, a.piece);
    if (!actor.parent.empty()) {
        const auto top = root(before, actor);
        const auto remaining = top ? find(after, top->id) : nullptr;
        if (top && top->type != PT::headquarters && remaining && remaining->position == a.start)
            return CompoundTurn{top->id, a.start, 1, {a.piece}};
        return {};
    }
    if (actor.type == PT::headquarters || actor.cargo.empty()) return {};
    if (!a.carry && (a.type == AT::move || a.type == AT::capture)) {
        const auto top = at(after, a.start);
        if (top && top->player == before.player) return CompoundTurn{top->id, a.start, 1, {a.piece}};
    }
    const auto staying = find(after, a.piece);
    if (standing(a.type) && staying && !staying->cargo.empty())
        return CompoundTurn{a.piece, a.start, 1, {a.piece}};
    return {};
}

Verdict safety(const State& before, const State& next, bool command) {
    const auto player = before.player;
    if (!leader(before, player)) return {};
    if (!leader(next, player)) return reject("commander_in_check", command
        ? "Kết thúc lượt khiến Tư lệnh trong máy bay bị phòng không bắn hạ."
        : "Hành động khiến Tư lệnh phe mình bị tiêu diệt.");
    if (facing(next)) return reject("commanders_facing", command
        ? "Kết thúc lượt khiến hai Tư lệnh đối mặt trực tiếp."
        : "Hành động khiến hai Tư lệnh đối mặt trực tiếp.");
    if (commander_in_check(next, player)) return reject("commander_in_check", command
        ? "Kết thúc lượt để lộ Tư lệnh cho đối phương tấn công."
        : "Nước đi để lộ Tư lệnh cho đối phương tấn công/ăn.");
    return {};
}

std::string coordinate(Position p) {
    return "(" + std::to_string(p.row) + ", " + std::to_string(p.col) + ")";
}

bool execute_atomic(const State& before, const Action& a, Result& result, bool emit_events = true) {
    const auto& actor = *find(before, a.piece);
    const auto target = a.type == AT::move ? nullptr : at(before, a.end);
    const auto player = before.player;
    const auto enemy = other(player);
    const bool capture = capturing(a.type);
    bool transit = false;
    bool end_danger = false;
    if (actor.type == PT::aircraft && !actor.heroic) {
        end_danger = aa(before, enemy, a.end);
        for (auto pos : path(a.start, a.end)) {
            if (aa(before, enemy, pos, capture && target ? std::optional<Position>(a.end) : std::nullopt,
                   capture && target ? target->id : "")) { transit = true; break; }
        }
    }
    auto& next = result.state;
    std::vector<Event>* events = emit_events ? &result.events : nullptr;
    land_returned(next, a);
    bool killed = false;
    if (capture && target && !transit) {
        if (target->type == PT::headquarters) {
            for (const auto& id : target->cargo) {
                if (auto p = find(next, id)) { p->parent.clear(); p->position = target->position; }
            }
            remove(next, {target->id});
            if (events) events->push_back({"hq_destroyed", target->id, "Phá hủy Sở chỉ huy."});
            award(next, player, value(*target), events, "Cộng điểm phá Sở chỉ huy.");
        } else {
            std::vector<std::string> victims;
            try { victims = casualties(before, *target); }
            catch (const std::invalid_argument& error) {
                result.verdict = reject("invalid_transport", error.what());
                return false;
            }
            int points = 0;
            for (const auto& id : victims) {
                const auto& p = *find(next, id);
                points += value(p);
                if (p.type == PT::commander) { killed = true; points += 50; }
                if (events) {
                    if (id == target->id) events->push_back({"captured", id, "Bị ăn quân."});
                    else events->push_back({"cargo_lost", id, "Bị loại theo phương tiện."});
                }
            }
            remove(next, victims);
            award(next, player, points, events, "Cộng điểm tiêu diệt.");
        }
    }
    auto& moved = *find(next, a.piece);
    const bool shot = transit || end_danger;
    const bool returns = !moved.parent.empty() && a.type == AT::bomb && !shot;
    if (!moved.parent.empty() && !returns) detach(next, moved);
    if ((a.type == AT::move || a.type == AT::capture) && (!a.carry || moved.type == PT::headquarters) &&
        !moved.cargo.empty()) leave_cargo(next, moved, a.start);
    if (shot) {
        const auto victims = casualties(next, moved);
        int points = 0;
        for (const auto& id : victims) {
            points += value(*find(next, id));
            const auto event = id != a.piece ? "cargo_lost" : (capture && !transit ? "air_exchange" : "air_shot_down");
            if (events) events->push_back({event, id, "Máy bay rơi trong vùng phòng không."});
        }
        remove(next, victims);
        award(next, enemy, points, events, "Đối phương cộng điểm phòng không.");
    } else if (a.type == AT::board) {
        attach(moved, *find(next, target->id));
        if (events) events->push_back({"moved", a.piece, "Lên " + target->id + " tại " + coordinate(a.end) + "."});
    } else if (a.type == AT::pickup) {
        moved.position = a.end;
        attach(*find(next, target->id), moved);
        if (events) events->push_back({"moved", a.piece, "Đón " + target->id + " tại " + coordinate(a.end) + "."});
    } else if (standing(a.type)) moved.position = returns ? Position{} : a.start;
    else {
        moved.position = a.end;
        if (events) events->push_back({"moved", a.piece, "Tới tọa độ " + coordinate(a.end) + "."});
    }
    if (!killed && !next_compound(before, a, next)) burn(next, player, events);
    promote_last(next, events);
    result.verdict = safety(before, next, false);
    return killed;
}

void finish(Result& result, std::optional<Player> winner, std::string reason, const std::string& detail,
            int points = 0, bool emit_events = true) {
    result.winner = winner;
    result.terminal_reason = std::move(reason);
    result.state.terminal = true;
    result.state.status = !winner ? Status::draw : (*winner == Player::red ? Status::red_win : Status::blue_win);
    if (emit_events) result.events.push_back({winner ? "game_won" : "game_draw", "", detail, points});
}

template<class Sink> bool enumerate(const State& s, const std::string& id, Sink sink, bool check_safety = true) {
    const auto trapped = delayed(s, s.player);
    for (const auto& p : s.pieces) {
        if ((!id.empty() && id != p.id) || p.player != s.player ||
            (trapped && trapped != &p) || !compound_eligible(s, p)) continue;
        const auto from = origin(s, p);
        if (!valid(from)) continue;
        const bool split = p.parent.empty() && p.type != PT::headquarters && !p.cargo.empty() && split_possible(s, p);
        for (const auto& d : cached_geometry(p.type, p.heroic, from.row, from.col)) {
            const Position to{d.y, d.x};
            const auto target = at(s, to);
            auto add = [&](AT type, bool carry = true) {
                const auto target_id = target ? target->id : "";
                Action a{type, p.id, from, to, target_id,
                         type == AT::board ? target_id : "", type == AT::pickup ? target_id : "", carry};
                return validate_structural(s, a) && (!check_safety || validate_safety(s, a)) && sink(a);
            };
            if (!target) {
                if (d.quiet && (add(AT::move) || (split && add(AT::move, false)))) return true;
            } else if (target->player != p.player) {
                if (d.capture && (add(AT::capture) || (split && add(AT::capture, false)) ||
                    add(p.type == PT::aircraft ? AT::bomb : AT::bombard))) return true;
            } else if (d.quiet) {
                if (can_board(s, p, *target) && add(AT::board)) return true;
                if (p.parent.empty() && can_carry(p, *target) && add(AT::pickup)) return true;
            }
        }
    }
    return false;
}

}  // namespace

Verdict validate_safety(const State& s, const Action& a) {
    Result result{s, {}, {}, {}, {}};
    if (a.type == AT::end_turn || a.type == AT::confirm) {
        burn(result.state, s.player, nullptr);
        return safety(s, result.state, true);
    }
    if (!find(s, a.piece) || !valid(a.end) ||
        ((a.type == AT::board || a.type == AT::pickup) && !at(s, a.end)))
        return reject("invalid_action", "Hành động không đủ dữ liệu để mô phỏng.");
    execute_atomic(s, a, result, false);
    return result.verdict;
}

std::vector<Action> legal_actions(const State& s, const std::string& piece) {
    std::vector<Action> actions;
    if (s.status != Status::ongoing || (piece.empty() && s.terminal)) return actions;
    enumerate(s, piece, [&](const Action& a) { actions.push_back(a); return false; });
    Action end{AT::end_turn, {}, {}, {}, {}, {}, {}, true};
    if (piece.empty() && s.compound && (actions.empty() || validate_safety(s, end))) actions.push_back(end);
    return actions;
}

std::vector<Action> structural_actions(const State& s, const std::string& piece) {
    if (s.compound) return legal_actions(s, piece);
    std::vector<Action> actions;
    if (s.status != Status::ongoing || (piece.empty() && s.terminal)) return actions;
    actions.reserve(128);
    enumerate(s, piece, [&](const Action& a) { actions.push_back(a); return false; }, false);
    return actions;
}

Result apply_structural_action(const State& s, const Action& a) {
    if (a.type == AT::end_turn || a.type == AT::confirm) return apply_action(s, a, false, false);
    Result result{s, {}, {}, {}, {}};
    const auto player = s.player;
    auto& next = result.state;
    const bool killed = execute_atomic(s, a, result, false);
    if (!result.verdict) return {s, std::move(result.verdict), {}, {}, {}};
    promote_checkers(next, nullptr);
    if (killed) {
        next.compound.reset();
        result.winner = player;
        result.terminal_reason = "COMMANDER_CAPTURED";
        next.terminal = true;
        next.status = player == Player::red ? Status::red_win : Status::blue_win;
        return result;
    }
    next.compound = next_compound(s, a, next);
    if (next.compound) { ++next.action_count; return result; }
    next.compound.reset();
    next.player = other(player);
    ++next.action_count;
    ++next.turn;
    return result;
}

int piece_points(PieceType type) {
    constexpr std::array<int, 11> values{100, 10, 10, 20, 30, 10, 20, 40, 80, 10, 10};
    return values.at(static_cast<std::size_t>(type));
}

bool has_legal_action(const State& s) {
    if (s.status != Status::ongoing || s.terminal) return false;
    return s.compound || enumerate(s, "", [](const Action&) { return true; });
}

Result apply_action(const State& s, const Action& a, bool check_terminal, bool emit_events) {
    auto failure = [&](Verdict v) -> Result { return {s, std::move(v), {}, {}, {}}; };
    if (s.status != Status::ongoing || s.terminal) return failure(reject("game_over", "Ván đấu đã kết thúc."));
    Result result{s, {}, {}, {}, {}};
    const auto player = s.player;
    auto& next = result.state;
    std::vector<Event>* ev_ptr = emit_events ? &result.events : nullptr;
    if (a.type == AT::end_turn || a.type == AT::confirm) {
        if (!s.compound) return failure(reject("invalid_compound", "Không có lượt ghép tổ hợp nào đang diễn ra."));
        burn(next, player, ev_ptr);
        const auto check = safety(s, next, true);
        if (!check) return failure(check);
        promote_last(next, ev_ptr);
        promote_checkers(next, ev_ptr);
    } else {
        const auto check = validate_structural(s, a);
        if (!check) return failure(check);
        const bool killed = execute_atomic(s, a, result, emit_events);
        if (!result.verdict) return failure(result.verdict);
        promote_checkers(next, ev_ptr);
        if (killed) {
            next.compound.reset();
            finish(result, player, "COMMANDER_CAPTURED",
                   emit_events ? std::string("Phe ") + name(player) + " tiêu diệt Tư lệnh." : std::string{},
                   0, emit_events);
            return result;
        }
        next.compound = next_compound(s, a, next);
        if (next.compound) { ++next.action_count; return result; }
    }
    next.compound.reset();
    next.player = other(player);
    ++next.action_count;
    ++next.turn;
    if (emit_events) result.events.push_back({"turn_changed", "", std::string("Đến lượt ") + name(next.player) + "."});
    if (check_terminal && leader(next, next.player) && !has_legal_action(next)) {
        if (commander_in_check(next, next.player)) {
            next.scores[static_cast<std::size_t>(player)] += 50;
            finish(result, player, "CHECKMATE",
                   emit_events ? std::string("Phe ") + name(player) + " chiếu hết Tư lệnh đối phương!" : std::string{},
                   50, emit_events);
        } else finish(result, {}, "STALEMATE",
                      emit_events ? std::string("Hòa cờ bí (Stalemate): phe ") + name(next.player) +
                                    " hết nước đi hợp lệ nhưng không bị chiếu." : std::string{},
                      0, emit_events);
    }
    return result;
}

}  // namespace commander
