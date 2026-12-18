#include "cchef_context.hpp"

namespace commander::cchef {
namespace {

bool stationary(Context& c, int attacker, int victim) {
    const auto& p=c.piece(attacker);
    const auto& target=c.piece(victim);
    if (victim==c.shelter[side_of(target)]) return true;
    if (p.type==T::aircraft) return target.type!=T::aircraft;
    if (p.type==T::navy) {
        if (target.type==T::navy) return false;
        return !shore(target.position) || !c.navy_route(side_of(p),c.origins[attacker],target.position,true);
    }
    return target.position.col<2;
}

bool retakers(Context& c,int side,Position pos,int excluded) {
    const auto& enemies=c.attackers(side,pos);
    return std::any_of(enemies.begin(),enemies.end(),[&](int i){return i!=excluded;});
}

double fraction(Context& c,int victim,int attacker,double stack_value,bool guarded,bool stands_still) {
    const auto& p=c.piece(attacker);
    const auto& target=c.piece(victim);
    const auto pos=c.origins[attacker];
    if (!inside(pos)) return 0.0;
    const double attacker_value=value(p), divisor=std::max(10.0,stack_value);
    const bool dies=p.type==T::aircraft && !p.heroic && c.danger[side_of(target)][index(target.position)];
    if (stands_still) {
        if (dies) return std::max(0.10,(stack_value-attacker_value)/divisor);
        if (!retakers(c,side_of(target),pos,victim)) return 0.94;
        if (attacker_value<stack_value)
            return std::clamp((stack_value-0.65*attacker_value)/divisor,0.38,0.88);
        return 0.18;
    }
    if (dies) return attacker_value<stack_value ? std::min(0.80,(stack_value-attacker_value)/divisor) : 0.10;
    if (!guarded) return 0.92;
    return attacker_value<stack_value ? std::clamp((stack_value-attacker_value)/divisor,0.32,0.85) : 0.10;
}

double risk(Context& c,int side) {
    std::array<double, kMaxPieces> risks;
    int risk_count = 0;
    for (int i:c.pieces[side]) {
        const auto& p=c.piece(i);
        if (!p.parent.empty() || !inside(p.position) || p.type==T::commander) continue;
        const auto stack=c.stack(i);
        if (stack<=0) continue;
        const auto& attacks=c.attackers(1-side,p.position);
        const auto& guards=c.defenders(i);
        std::size_t displacing=0;
        double loss=0.0;
        for (int a:attacks) {
            const auto stands_still=stationary(c,a,i);
            if (!stands_still) ++displacing;
            loss=std::max(loss,fraction(c,i,a,stack,!guards.empty(),stands_still));
        }
        if (!guards.empty() && displacing>guards.size()) loss=std::max(loss,0.55);
        else if (guards.empty() && attacks.size()>=2) loss=std::max(loss,0.96);
        if (p.type==T::aircraft && !p.heroic) {
            if (c.defended[1-side][index(p.position)]) loss=std::max(loss,guards.empty()?0.90:0.72);
            else if (c.danger[1-side][index(p.position)]) loss=std::max(loss,0.65);
        }
        if (loss>0) {
            if (!p.cargo.empty()) loss=std::min(1.0,loss+0.05);
            risks[risk_count++] = loss*stack;
        }
    }
    if (risk_count == 0) return 0.0;
    std::sort(risks.data(), risks.data() + risk_count, std::greater<double>{});
    const bool passive=static_cast<int>(c.state.player)!=side;
    double total=passive ? risks[0] : 0.20*risks[0];
    for (int i=1;i<risk_count;++i) total+=(passive?0.40:0.42)*risks[i];
    return total;
}

double threat_value(Context& c,int side) {
    double total=0.0;
    std::array<std::array<double, kMaxPieces>, kMaxPieces> hits;
    std::array<int, kMaxPieces> hit_counts{};
    Units order;
    for (int i:c.pieces[1-side]) {
        const auto& target=c.piece(i);
        if (!target.parent.empty() || !inside(target.position) || target.type==T::commander) continue;
        const auto stack=c.stack(i);
        if (stack<=0) continue;
        const auto& attacks=c.attackers(side,target.position);
        if (attacks.empty()) continue;
        const bool guarded=!c.defenders(i).empty();
        double best=0.0;
        for (int a:attacks) {
            const auto& p=c.piece(a);
            const double av=value(p);
            if (static_cast<int>(c.state.player)!=side && p.parent.empty() && inside(p.position) &&
                !c.attackers(1-side,p.position).empty() && c.defenders(a).empty()) continue;
            if (p.type==T::aircraft && !p.heroic && c.danger[1-side][index(target.position)] && stack<=av) continue;
            const bool clean=stationary(c,a,i) ? (!retakers(c,1-side,c.origins[a],i) || stack>av) :
                                                        (!guarded || av<stack);
            if (!clean) continue;
            if (hit_counts[a] == 0) order.push_back(a);
            hits[a][hit_counts[a]++] = stack;
            best=std::max(best,guarded?stack-av:stack);
        }
        if (best>0) total+=std::min(6.0,0.10*best);
    }
    for (int i:order) if (hit_counts[i]>=2) {
        double* list = hits[i].data();
        std::nth_element(list, list + 1, list + hit_counts[i], std::greater<double>{});
        total+=std::min(10.0,0.20*list[1]);
    }
    return total;
}

}  // namespace

double tactical(Context& c,int side) {
    const int active=static_cast<int>(c.state.player);
    return (threat_value(c,side)*(side==active?0.65:0.25) -
            threat_value(c,1-side)*(side==active?0.25:0.65)) - (risk(c,side)-risk(c,1-side));
}

}  // namespace commander::cchef
