#include "cchef_context.hpp"
#include "air_defense.hpp"

#include <stdexcept>

namespace commander::cchef {

bool navy_diagonal_land(Position a, Position b) {
    if (orth(a,b) || std::min(a.col,b.col) < 2) return false;
    return (std::min(a.row,b.row) <= 6 && std::max(a.row,b.row) >= 7) ||
           (std::min(a.row,b.row) <= 4 && std::max(a.row,b.row) >= 5);
}

bool cross_river(T type, Position a, Position b) {
    return !river(a) || !river(b) || a.row == b.row || std::min(a.col,b.col) < 2 ||
           deep_crosser(type) || (a.col == b.col && ford(b));
}

int threat_range(const Piece& p) {
    constexpr std::array<std::array<int,2>,11> limits{{
        {1,2},{1,2},{1,2},{2,3},{3,4},{1,2},{2,3},{4,5},{4,5},{1,2},{0,2}
    }};
    return limits.at(static_cast<int>(p.type))[p.heroic];
}

bool shape(T t, bool hero, Position a, Position b, bool capture) {
    if (!line(a,b)) return false;
    const auto d = distance(a,b);
    const bool straight = orth(a,b);
    switch (t) {
        case T::commander: return hero ? d <= 2 : straight && d <= (capture ? 1 : 11);
        case T::infantry: case T::engineer: case T::anti_aircraft: return hero ? d <= 2 : straight && d == 1;
        case T::militia: return d <= 1 + hero;
        case T::tank: return hero ? d <= 3 : straight && d <= 2;
        case T::missile: return d <= (straight ? 2 : 1) + hero;
        case T::artillery: return d <= 3 + hero;
        case T::aircraft: case T::navy: return d <= 4 + hero;
        case T::headquarters: return hero && d <= 2;
    }
    return false;
}

Context::Context(const State& s, bool compute_aa)
    : state(s), piece_count(static_cast<int>(s.pieces.size())) {
    if (piece_count > kMaxPieces) throw std::overflow_error("CCHEF Context piece limit exceeded");
    occupied.fill(-1);
    for (int i = 0; i < piece_count; ++i) {
        origins[i] = Position{};
        stack_cache_[i] = -1.0;
        const auto& p = piece(i);
        const int side = side_of(p);
        ids_[i] = p.id;
        pieces[side].push_back(i);
        if (p.type == T::commander && commander[side] < 0) commander[side] = i;
        if (p.parent.empty() && inside(p.position)) occupied[index(p.position)] = i;
        if (!compute_aa) continue;
        const auto center = air_defense_origin(s, p);
        if (!inside(center)) continue;
        for (int dy=-3; dy<=3; ++dy) for (int dx=-3; dx<=3; ++dx) {
            Position at{center.row+dy,center.col+dx};
            if (inside(at) && air_defense_covers(p,center,at)) {
                if (at != center) defended[side][index(at)] = true;
                danger[side][index(at)] = true;
            }
        }
    }
    for (auto side : sides) {
        for (int i : pieces[side]) {
            const int top=root(i);
            if (top < 0 || !inside(piece(top).position)) continue;
            origins[i] = piece(top).position;
            if (threat_range(piece(i))) ranged[side].push_back(i);
        }
    }
    for (auto side : sides) {
        if (commander[side] < 0) continue;
        const int cmd=commander[side], parent=unit(piece(cmd).parent);
        const auto pos = commander_pos[side] = origins[cmd];
        if (parent >= 0 && piece(parent).type == T::headquarters && !piece(parent).heroic)
            shelter[side] = parent;
        check[side] = shelter[side] < 0 && inside(pos) && !attackers(1-side,pos).empty();
    }
}

int Context::unit(std::string_view id) const {
    if (id.empty()) return -1;
    const auto n = id.size();
    const char c0 = id[0];
    for (int i = 0; i < piece_count; ++i) {
        const auto& s = ids_[i];
        if (s.size() == n && s[0] == c0 && s == id) return i;
    }
    return -1;
}

int Context::root(int i) const {
    for (std::size_t n=0; i>=0 && n<=state.pieces.size(); ++n) {
        if (piece(i).parent.empty()) return i;
        i = unit(piece(i).parent);
    }
    return -1;
}

bool Context::blocked(Position a, Position b, Position ignored) const {
    if (!line(a,b)) return false;
    const auto d = direction(a,b);
    for (a=along(a,d); a!=b; a=along(a,d)) if (a!=ignored && occupant(a)>=0) return true;
    return false;
}

bool Context::navy_route(int side, Position a, Position b, bool capture) const {
    if (!line(a,b)) return false;
    const auto d=direction(a,b);
    for (auto pos=along(a,d);;pos=along(pos,d)) {
        if (!water(pos) || navy_diagonal_land(a,pos)) return false;
        const int occ=occupant(pos);
        if (pos==b) return capture || occ<0 || side_of(piece(occ))==side;
        if (occ>=0 && (piece(occ).type==T::navy || side_of(piece(occ))!=side)) return false;
        a=pos;
    }
}

bool Context::terrain(int i, Position a, Position b, bool capture) const {
    const auto t=piece(i).type;
    if (t==T::navy) return navy_route(side_of(piece(i)),a,b,capture);
    if (b.col<2) return false;
    if (t==T::aircraft || deep_crosser(t) || capture) return true;
    const auto d=direction(a,b);
    while (a!=b) {
        const auto next=along(a,d);
        if (!cross_river(t,a,next)) return false;
        a=next;
    }
    return true;
}

bool Context::threatens(int i, Position target, bool guarding) const {
    const auto& p=piece(i);
    const auto pos=origins[i];
    if (!line(pos,target) || distance(pos,target)>threat_range(p)) return false;
    if (!p.parent.empty() && target.col<2 && p.type!=T::navy) return false;
    if (p.type==T::navy) {
        if (!water(pos)) return false;
        const int occ=occupant(target);
        if ((occ>=0 && piece(occ).type==T::navy) || (guarding && target.col<2))
            return navy_route(side_of(p),pos,target,true);
        return distance(pos,target)<=3+p.heroic;
    }
    if (!shape(p.type,p.heroic,pos,target,true)) return false;
    return piercing(p.type) || !blocked(pos,target);
}

const Units& Context::attackers(int side, Position pos) {
    static const Units empty;
    if (!inside(pos)) return empty;
    const int sq = index(pos);
    auto& cached = hit_cache_[side][sq];
    if (!hit_ready_[side][sq]) {
        hit_ready_[side][sq] = 1;
        cached.clear();
        for (int i : ranged[side]) if (threatens(i,pos,false)) cached.push_back(i);
    }
    return cached;
}

const Units& Context::defenders(int target) {
    auto& cached = guard_cache_[target];
    if (!guard_ready_[target]) {
        guard_ready_[target] = 1;
        cached.clear();
        if (!piece(target).parent.empty() || !inside(piece(target).position)) return cached;
        for (int i : ranged[side_of(piece(target))])
            if (i!=target && threatens(i,piece(target).position,true)) cached.push_back(i);
    }
    return cached;
}

double Context::stack(int target) {
    auto& cached=stack_cache_[target];
    if (cached>=0.0) return cached;
    const auto& top=piece(target);
    cached=value(top);
    Units stack{target};
    for (std::size_t i=0; i<stack.size(); ++i) {
        for (const auto& id : piece(stack[i]).cargo) {
            const int child=unit(id);
            if (child<0 || std::find(stack.begin(),stack.end(),child)!=stack.end()) continue;
            stack.push_back(child);
            if (!(top.type==T::headquarters && !top.heroic && piece(child).type==T::commander))
                cached+=value(piece(child));
        }
    }
    return cached;
}

double material(Context& c, int side) {
    double total=0.0;
    for (int i : c.pieces[side]) total+=value(c.piece(i));
    return total;
}

}  // namespace commander::cchef

namespace commander {

namespace {

std::array<double,7> effective_weights(const State& state,const CchefConfig& config) {
    if (!config.phase) return config.weights;
    using namespace cchef;
    const auto& phase=*config.phase;
    double material=0;
    std::array<int,2> combat{};
    int mobile=0, deployed=0;
    for (const auto& p:state.pieces) {
        if (p.type==T::commander) continue;
        material+=value(p);
        if (p.type==T::headquarters) continue;
        ++combat[side_of(p)];
        ++mobile;
        if (!p.parent.empty() || (inside(p.position) && advance(p.position,side_of(p))>=4)) ++deployed;
    }
    const auto ratio=std::min(1.0,material/900.0);
    const double deployment=mobile ? static_cast<double>(deployed)/mobile : 1.0;
    double opening=0.0, endgame=0.0;
    if (ratio<=phase.endgame_threshold || std::min(combat[0],combat[1])<=5)
        endgame=std::clamp((phase.endgame_threshold+0.15-ratio)/0.25,0.65,1.0);
    else if (ratio<phase.opening_threshold)
        endgame=std::max(0.0,(phase.opening_threshold-ratio)/
                              std::max(1e-6,phase.opening_threshold-phase.endgame_threshold))*0.45;
    if (ratio>=phase.opening_threshold && deployment<0.55)
        opening=std::min(1.0,(0.55-deployment)/0.38)*std::min(1.0,(ratio-0.72)/0.20);
    const auto sum=opening+endgame;
    const double middle=std::max(0.0,1.0-sum);
    if (sum>1.0) { opening/=sum; endgame/=sum; }
    std::array<double,7> weights{};
    for (int i:config.enabled) {
        const auto factor=opening*phase.modifiers[0][i]+middle*phase.modifiers[1][i]+endgame*phase.modifiers[2][i];
        weights[i]=std::max(0.0,config.weights[i]*factor);
    }
    if (phase.normalize) {
        double total=0.0;
        for (auto weight:weights) total+=weight;
        if (total<=0.0) throw std::invalid_argument("CCHEF phase weights sum to zero");
        for (auto& weight:weights) weight/=total;
    }
    return weights;
}

}  // namespace

CchefScore evaluate_cchef(const State& state, Player perspective, const CchefConfig& config) {
    using namespace cchef;
    auto context=Context(state);
    CchefScore result;
    result.weights=effective_weights(state,config);
    const auto* pst = config.pst ? &*config.pst : nullptr;
    double pst_phase = 1.0;
    if (pst) {
        double material = 0.0;
        for (const auto& piece : state.pieces) {
            if (piece.type != T::commander && piece.type != T::headquarters)
                material += piece_points(piece.type);
        }
        pst_phase = std::min(1.0, material / 880.0);
    }
    const int side=static_cast<int>(perspective), enemy=1-side;
    for (int feature : config.enabled) {
        double value;
        switch (feature) {
            case 0: value=material(context,side)-material(context,enemy); break;
            case 1: value=king_risk(context,enemy)-king_risk(context,side); break;
            case 2: value=safe_check(context,side)-safe_check(context,enemy); break;
            case 3: value=position(context,side,pst,pst_phase)-position(context,enemy,pst,pst_phase); break;
            case 4: value=mobility(context,side)-mobility(context,enemy); break;
            case 5: value=deployment(context,side)-deployment(context,enemy); break;
            case 6: value=tactical(context,side); break;
            default: throw std::invalid_argument("Invalid CCHEF feature");
        }
        result.raw[feature]=value;
        const auto norm=value/config.scales[feature];
        result.normalized[feature]=std::isfinite(norm) ? std::clamp(norm,-1.0,1.0) : 0.0;
        result.score+=result.normalized[feature]*result.weights[feature];
    }
    if (context.commander[side]<0) { result.score=-1'000'000; result.terminal=true; }
    else if (context.commander[enemy]<0) { result.score=1'000'000; result.terminal=true; }
    else if (state.status!=Status::ongoing) {
        const bool win=perspective==Player::red ? state.status==Status::red_win : state.status==Status::blue_win;
        result.score=state.status==Status::draw ? 0.0 : (win ? 1'000'000 : -1'000'000);
        result.terminal=true;
    } else if (!std::isfinite(result.score)) result.score=0.0;
    return result;
}

}  // namespace commander
