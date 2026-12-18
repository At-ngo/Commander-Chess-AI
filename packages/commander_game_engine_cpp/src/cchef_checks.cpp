#include "cchef_context.hpp"

namespace commander::cchef {
namespace {

double safety(Context& c,int i,Position pos,int enemy) {
    const auto& p=c.piece(i);
    if (p.type==T::aircraft && !p.heroic && c.danger[enemy][index(pos)]) return 0.08;
    const auto& counters=c.attackers(enemy,pos);
    if (counters.empty()) return 1.0;
    const auto& guards=c.attackers(side_of(p),pos);
    if (std::none_of(guards.begin(),guards.end(),[&](int g){return g!=i;})) return 0.10;
    for (int counter:counters) if (value(c.piece(counter))<value(p)) return 0.25;
    return 0.60;
}

double force(Context& c,int defender,int i) {
    const auto pos=c.commander_pos[defender];
    if (!inside(pos)) return 0.0;
    if (c.shelter[defender]>=0) return 0.45;
    int escapes=0;
    for (int d=0;d<4;++d) {
        const auto at=along(pos,rays[d]);
        if (!inside(at)) continue;
        const auto occ=c.occupant(at);
        if (occ>=0 && side_of(c.piece(occ))!=defender) continue;
        escapes+=c.attackers(1-defender,at).empty();
    }
    const auto t=c.piece(i).type;
    const double extra=piercing(t) || (t==T::navy && pos.col>=2) ? 0.15 : 0.0;
    const std::array<double,5> base{0.90,0.72,0.52,0.35,0.35};
    return std::min(1.0,base[escapes]+extra);
}

double latent_risk(Context& c,int side) {
    const auto pos=c.commander_pos[side];
    if (!inside(pos)) return 100.0;
    if (c.shelter[side]>=0) {
        double result=0.0;
        for (int i:c.attackers(1-side,pos)) {
            const bool exposed = !c.attackers(side,c.origins[i]).empty() && c.defenders(i).empty();
            result=std::max(result,exposed ? 4.0 : 14.0);
        }
        return result;
    }
    double worst=0.0;
    for (int i:c.ranged[1-side]) {
        const auto& p=c.piece(i);
        if (p.type==T::commander) continue;
        const auto start=c.origins[i];
        if (distance(start,pos)>threat_range(p)+1) continue;
        std::array<Position, 8> cand_buf;
        int cand_n = 0;
        if (start.row!=pos.row && start.col!=pos.col) {
            for (Position cross : {Position{pos.row,start.col},Position{start.row,pos.col}})
                if (shape(p.type,p.heroic,start,cross,false)) cand_buf[cand_n++] = cross;
        }
        if (cand_n == 0) {
            for (auto d:rays) {
                const auto square=along(pos,d);
                if (inside(square) && shape(p.type,p.heroic,start,square,false)) {
                    cand_buf[cand_n++] = square;
                    if (cand_n == 2) break;
                }
            }
        }
        for (int ci = 0; ci < cand_n; ++ci) {
            const auto at = cand_buf[ci];
            const auto occupant=c.occupant(at);
            if (occupant>=0 && side_of(c.piece(occupant))!=side) continue;
            if (p.type!=T::aircraft && c.blocked(start,at)) continue;
            if (!shape(p.type,p.heroic,at,pos,true)) continue;
            if (!piercing(p.type) && p.type!=T::navy && c.blocked(at,pos,start)) continue;
            if (p.type==T::aircraft && !p.heroic && c.danger[side][index(at)]) continue;
            const auto& counters=c.attackers(side,at);
            double estimate;
            if (counters.empty()) {
                const auto type=p.type;
                estimate=type==T::artillery || type==T::aircraft || type==T::navy || type==T::tank ? 14.0 : 10.0;
            } else {
                const auto& others=c.ranged[1-side];
                const bool supported=std::any_of(others.begin(),others.end(),[&](int j){
                    return j!=i && distance(c.origins[j],at)<=threat_range(c.piece(j));
                });
                estimate=supported ? 5.5 : 1.5;
            }
            worst=std::max(worst,estimate);
        }
    }
    int friends=0;
    for (auto d:rays) {
        const int i=c.occupant(along(pos,d));
        friends+=i>=0 && side_of(c.piece(i))==side;
    }
    const auto structural=std::max(0,advance(pos,side)-2)*1.2+(friends==0?2.5:0.0);
    return std::min(100.0,worst+structural);
}

std::vector<Action> defenses(Context& c,const State& state,int side,const Units& checkers) {
    std::vector<Action> candidates;
    const auto cmd=c.commander[side];
    const auto cmd_pos=c.commander_pos[side];
    const auto add=[&](Action action) {
        if (validate_structural(state,action)) candidates.push_back(std::move(action));
    };
    const auto make=[&](A type,int i,Position start,Position end,int target=-1,bool carry=true) {
        const auto id=target>=0?c.piece(target).id:std::string{};
        return Action{type,c.piece(i).id,start,end,id,type==A::board?id:std::string{}, {},carry};
    };
    if (checkers.size()==1) {
        const int checker=checkers.front();
        const auto pos=c.origins[checker];
        if (inside(pos)) for (int i:c.attackers(side,pos)) {
            const auto& p=c.piece(i);
            for (auto type:{A::capture,p.type==T::aircraft?A::bomb:A::bombard}) {
                add(make(type,i,c.origins[i],pos,checker));
                if (p.parent.empty() && !p.cargo.empty()) add(make(type,i,c.origins[i],pos,checker,false));
            }
        }
    }
    const auto& commander=c.piece(cmd);
    const auto mover=commander.parent.empty()?cmd:c.unit(commander.parent);
    if (mover>=0 && inside(c.origins[mover])) {
        const auto start=c.origins[mover];
        const int root=c.root(mover);
        Units actors{cmd};
        if (root>=0 && root!=cmd) actors.push_back(root);
        for (int i:actors) {
            const auto& p=c.piece(i);
            const bool flight=p.type==T::aircraft;
            const int directions=p.heroic || flight || p.type==T::navy ? 8 : 4;
            const int reach=p.type==T::commander ? 11 : 4+p.heroic;
            for (int d=0;d<directions;++d) for (int step=1;step<=reach;++step) {
                const auto at=along(start,rays[d],step);
                if (!inside(at)) break;
                const int target=c.occupant(at);
                if (target<0) {
                    if (flight && !p.heroic && c.danger[1-side][index(at)]) break;
                    if (!c.attackers(1-side,at).empty()) continue;
                    add(make(A::move,i,start,at));
                } else {
                    add(make(side_of(c.piece(target))==side?A::board:A::capture,i,start,at,target));
                    if (!flight) break;
                }
            }
        }
    }
    if (checkers.size()==1) {
        const int checker=checkers.front();
        const auto pos=c.origins[checker];
        const auto t=c.piece(checker).type;
        if (line(pos,cmd_pos) && !piercing(t) && !(t==T::navy && water(pos) && cmd_pos.col>=2)) {
            const auto dir=direction(pos,cmd_pos);
            for (auto at=along(pos,dir);at!=cmd_pos;at=along(at,dir)) {
                for (int i:c.pieces[side]) {
                    const auto& p=c.piece(i);
                    if ((p.type==T::commander || p.type==T::headquarters) && !p.heroic) continue;
                    if (inside(c.origins[i]) && shape(p.type,p.heroic,c.origins[i],at,false))
                        add(make(A::move,i,c.origins[i],at));
                }
            }
        }
    }
    return candidates;
}

double defense_cost(const State& after,const Action& action,int side,double material_before,double captured) {
    const auto moved=std::find_if(after.pieces.begin(),after.pieces.end(),
        [&](const auto& p){return p.id==action.piece;});
    const bool assess=moved!=after.pieces.end() && moved->type!=T::commander;
    const bool air=assess && moved->type==T::aircraft && !moved->heroic;
    double material_after=0.0, hang=0.0, disruption=0.0;
    for (const auto& p:after.pieces) if (side_of(p)==side) material_after+=value(p);
    if (!assess && captured>0.0) return std::min(100.0,std::max(0.0,material_before-material_after));
    Context c(after,air);
    if (assess) {
        const int i=c.unit(action.piece);
        const auto at=c.origins[i];
        if (inside(at)) {
            const auto& refuters=c.attackers(1-side,at);
            if (air && c.defended[1-side][index(at)]) hang=std::max(hang,value(*moved)*0.85);
            if (!refuters.empty()) {
                double cheapest=100.0;
                for (int j:refuters) cheapest=std::min(cheapest,value(c.piece(j)));
                const auto stack=c.stack(i);
                if (c.defenders(i).empty()) hang=std::max(hang,stack*0.8);
                else if (stack>cheapest) hang=std::max(hang,(stack-cheapest)*0.7);
            }
        }
    }
    if (captured<=0.0) {
        const auto pos=c.commander_pos[side];
        if (inside(pos) && c.shelter[side]<0) {
            int safe=0;
            for (int d=0;d<4;++d) {
                const auto next=along(pos,rays[d]);
                if (!inside(next)) continue;
                const int i=c.occupant(next);
                if ((i<0 || side_of(c.piece(i))==side) && c.attackers(1-side,next).empty()) ++safe;
            }
            disruption=4.0+(safe<=1?4.0:0.0);
        } else if (c.shelter[side]>=0) disruption=2.0;
    }
    return std::min(100.0,std::max(0.0,material_before-material_after)+hang+disruption);
}

int defense_priority(A t) {
    if (t==A::capture || t==A::bomb || t==A::bombard) return 0;
    return t==A::board ? 1 : 2;
}

double active_risk(Context& c,int side) {
    auto view=c.state;
    view.player=static_cast<Player>(side);
    view.compound.reset();
    const auto& checkers=c.attackers(1-side,c.commander_pos[side]);
    if (checkers.empty()) return 0.0;
    auto candidates=checkers.size()>1 ? legal_actions(view) : defenses(c,view,side,checkers);
    std::stable_sort(candidates.begin(),candidates.end(),[](const auto& a,const auto& b) {
        return defense_priority(a.type)<defense_priority(b.type);
    });
    const auto before=material(c,side);
    double best=std::numeric_limits<double>::infinity();
    for (const auto& a:candidates) {
        const auto priority=defense_priority(a.type);
        if ((priority==1 && best<=2.0+1e-12) || (priority==2 && best<=4.0+1e-12)) return best;
        const auto after=apply_action(view,a,false,false);
        if (!after.verdict) continue;
        double captured=0.0;
        if (checkers.size()==1 && a.target==c.piece(checkers.front()).id &&
            std::none_of(after.state.pieces.begin(),after.state.pieces.end(),
                         [&](const Piece& p){return p.id==a.target;})) captured=value(c.piece(checkers.front()));
        best=std::min(best,defense_cost(after.state,a,side,before,captured));
        if (best<=0.05) return 0.0;
    }
    if (std::isfinite(best)) return best;
    return has_legal_action(view) ? 45.0 : 100.0;
}

}  // namespace

double king_risk(Context& c,int side) {
    if (c.commander[side]<0) return 100.0;
    return c.check[side]?active_risk(c,side):latent_risk(c,side);
}

double safe_check(Context& c,int side) {
    const int enemy=1-side;
    const auto target=c.commander_pos[enemy];
    if (!inside(target)) return 0.0;
    const bool sheltered=c.shelter[enemy]>=0;
    const auto& direct=c.attackers(side,target);
    double best=0.0;
    for (int i:c.pieces[side]) {
        const auto& p=c.piece(i);
        const auto t=p.type;
        const auto start=c.origins[i];
        if (t==T::commander || (t==T::headquarters && !p.heroic) || !inside(start)) continue;
        if (std::find(direct.begin(),direct.end(),i)!=direct.end()) {
            const auto benefit=(sheltered?18.0:32.0)+(p.heroic?4.0:6.0);
            best=std::max(best,benefit*safety(c,i,start,enemy)*force(c,enemy,i));
        }
        if (distance(start,target)>threat_range(p)+2) continue;
        std::array<Position, 8> sc_buf;
        int sc_n = 0;
        if (target.row!=start.row) sc_buf[sc_n++] = {target.row,start.col};
        if (target.col!=start.col) sc_buf[sc_n++] = {start.row,target.col};
        if (p.heroic || piercing(t) || t==T::navy || t==T::militia) {
            const auto dir=direction(start,target);
            for (int step:{1,2}) {
                const auto pos=along(start,dir,step);
                if (inside(pos) && pos!=start && pos!=target &&
                    std::find(sc_buf.data(), sc_buf.data() + sc_n, pos) == sc_buf.data() + sc_n) sc_buf[sc_n++] = pos;
            }
        }
        const int end = std::min(sc_n, 3);
        for (int j=0;j<end;++j) {
            const auto dest=sc_buf[j];
            const int occ=c.occupant(dest);
            if (occ>=0 && side_of(c.piece(occ))==side) continue;
            const bool capture=occ>=0;
            if (!shape(t,p.heroic,start,dest,capture)) continue;
            if (t!=T::aircraft && t!=T::navy && !(capture && (t==T::artillery || t==T::missile)) &&
                c.blocked(start,dest)) continue;
            if (!c.terrain(i,start,dest,capture) || !shape(t,p.heroic,dest,target,true)) continue;
            if (!piercing(t) && t!=T::navy && c.blocked(dest,target,start)) continue;
            const auto benefit=(sheltered?16.0:28.0)+(p.heroic?3.0:5.0);
            best=std::max(best,benefit*safety(c,i,dest,enemy)*force(c,enemy,i)/2.0);
        }
    }
    return best;
}

}  // namespace commander::cchef
