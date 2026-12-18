#include "cchef_context.hpp"
#include "air_defense.hpp"

namespace commander::cchef {
namespace {

double terrain_weight(Position p) {
    const auto y=p.row, x=p.col;
    if (river(p) && x>=2) return ford(p) ? 1.85 : 1.45;
    if ((y==4 || y==7) && x>=3 && x<=9) return x>=5 && x<=7 ? 1.25 : 1.10;
    if ((y==3 || y==8) && x>=3 && x<=8) return 1.00;
    if ((y<=2 || y>=9) && x>=4 && x<=8) return 1.05;
    if (x==0) return 0.65;
    if (x==1) return 1.05;
    return x==2 ? 1.30 : 0.70;
}

}  // namespace

double position(Context& c, int side, const CchefPst* pst, double phase) {
    Grid<double> control{};
    double placement=0.0;
    for (int i : c.pieces[side]) {
        const auto& p=c.piece(i);
        const auto pos=c.origins[i];
        if (!inside(pos)) continue;
        const int x=pos.col, adv=advance(pos,side);
        const bool hero=p.heroic;
        std::optional<double> bonus;
        if (pst && p.parent.empty()) {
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
        double static_placement=0.0;
        auto ray_control = [&](int directions, int reach, double weight, bool stop, bool aircraft=false) {
            for (int d=0; d<directions; ++d) for (int step=1; step<=reach; ++step) {
                const auto at=along(pos,rays[d],step);
                if (!inside(at)) break;
                const auto square=index(at);
                control[square]+=aircraft && !hero && c.danger[1-side][square] ? 0.08 : weight;
                if (stop && c.occupied[square]>=0) break;
            }
        };

        switch (p.type) {
            case T::navy:
                if (x==2) static_placement+=3.2;
                else if (x==1) static_placement+=2.2;
                if (river(pos)) static_placement+=3.5;
                else if (adv>=3 && adv<=8) static_placement+=1.6;
                ray_control(8,3+hero,0.45,false);
                break;
            case T::aircraft:
                if (!p.parent.empty()) placement+=2.0;
                else if (!hero && c.defended[1-side][index(pos)]) placement-=18.0;
                else if (!hero && c.danger[1-side][index(pos)]) placement-=10.0;
                else if (adv>=4) static_placement+=2.8;
                ray_control(8,4+hero,0.42,false,true);
                break;
            case T::anti_aircraft:
            case T::missile: {
                const auto center = air_defense_origin(c.state, p);
                if (inside(center)) {
                    int allies=0, fords=0;
                    for (int dy=-3;dy<=3;++dy) for (int dx=-3;dx<=3;++dx) {
                        Position at{center.row+dy,center.col+dx};
                        if ((!dy && !dx) || !inside(at) || !air_defense_covers(p,center,at)) continue;
                        control[index(at)]+=0.35;
                        if (ford(at)) ++fords;
                        const int occ=c.occupant(at);
                        if (occ>=0 && side_of(c.piece(occ))==side &&
                            c.piece(occ).type!=T::commander && c.piece(occ).type!=T::headquarters) ++allies;
                    }
                    placement+=1.2*std::min(allies,4)+1.5*std::min(fords,2);
                }
                if (adv>=3 && adv<=7) static_placement+=1.8;
                break;
            }
            case T::artillery:
                if (adv>=3 && adv<=7) static_placement+=2.5;
                else if (adv>=8) static_placement+=1.5;
                ray_control(8,3+hero,0.38,false);
                break;
            case T::tank:
                if (ford(pos)) static_placement+=3.5;
                else if (adv>=6) static_placement+=3.0;
                else if (adv>=4) static_placement+=1.5;
                ray_control(hero ? 8 : 4,2+hero,0.40,true);
                break;
            case T::engineer:
                if (pos.row==5+side) static_placement+=3.2;
                else if (adv>=4) static_placement+=1.2;
                ray_control(hero ? 8 : 4,1,0.30,false);
                break;
            case T::infantry:
            case T::militia:
                if (adv>=6) static_placement+=2.4;
                else if (adv>=4) static_placement+=1.1;
                ray_control(hero || p.type==T::militia ? 8 : 4,1+hero,0.32,true);
                break;
            case T::headquarters:
                if (hero) {
                    if (adv>=4) static_placement+=1.5;
                    ray_control(8,2,0.30,true);
                }
                break;
            case T::commander: break;
        }
        placement += bonus.value_or(static_placement);
        if (p.parent.empty() && p.type!=T::commander && p.type!=T::headquarters) control[index(pos)]+=0.80;
    }
    double weighted=0.0;
    for (int i=0;i<static_cast<int>(control.size());++i)
        if (control[i]>0.0) weighted+=terrain_weight({i/cols,i%cols})*std::min(control[i],2.2);
    return placement+weighted;
}

double deployment(Context& c, int side) {
    std::array<Position, kMaxPieces> engineers, heavy_weapons;
    int eng_n = 0, hw_n = 0;
    int combat_count=0;
    for (const auto& p : c.state.pieces) combat_count+=p.type!=T::commander && p.type!=T::headquarters;
    for (int i : c.pieces[side]) {
        const auto pos=c.origins[i];
        if (!inside(pos)) continue;
        if (c.piece(i).type==T::engineer) engineers[eng_n++] = pos;
        if (heavy(c.piece(i).type)) heavy_weapons[hw_n++] = pos;
    }
    const auto cmd=c.commander_pos[side];
    double total=0.0;
    for (int i : c.pieces[side]) {
        const auto& p=c.piece(i);
        const auto pos=c.origins[i];
        if (!inside(pos)) continue;
        const int adv=advance(pos,side), x=pos.col, parent=c.unit(p.parent);
        double progress=0.0;
        switch (p.type) {
            case T::tank:
                if (adv>=6) progress+=5.5;
                else if (adv==5) progress+=x==5 || x==7 ? 4.2 : 3.2;
                else if (adv==4) progress+=2.2;
                else if (adv==3) progress+=1.0;
                if (!p.cargo.empty() && adv>=3) progress+=1.4;
                break;
            case T::infantry: case T::militia:
                if (adv>=6) progress+=3.8;
                else if (adv>=4) progress+=1.8;
                else if (adv>=3) progress+=0.8;
                if (parent>=0) {
                    const auto t=c.piece(parent).type;
                    if (t==T::tank || t==T::aircraft || t==T::navy) progress+=adv>=3 ? 1.6 : 0.9;
                }
                break;
            case T::engineer:
                if (pos.row==5+side) {
                    progress+=4.5;
                    int nearby=0;
                    for (int wi=0; wi<hw_n; ++wi) nearby+=distance(pos,heavy_weapons[wi])<=2;
                    progress+=std::min(nearby,2);
                } else if (river(pos)) progress+=3.8;
                else if (adv>=3 && adv<=4) progress+=1.8;
                if (!p.cargo.empty()) progress+=2.2;
                break;
            case T::artillery:
                if (adv>=4 && adv<=7) progress+=4.0;
                else if (adv==3 || adv>=8) progress+=2.2;
                else progress-=0.8;
                if (adv>=4 && std::any_of(engineers.data(), engineers.data() + eng_n,
                    [&](Position e){return river(e) && distance(pos,e)<=2;})) progress+=1.2;
                break;
            case T::missile:
                if (adv>=3 && adv<=6) progress+=3.5;
                else if (adv>=7) progress+=2.6;
                if (inside(cmd) && distance(pos,cmd)<=3) progress+=1.0;
                break;
            case T::anti_aircraft: {
                if (adv>=2 && adv<=6) progress+=2.4;
                else if (adv==7) progress+=1.6;
                if (inside(cmd) && distance(pos,cmd)<=2) progress+=1.4;
                int nearby=0;
                for (int wi=0; wi<hw_n; ++wi) {
                    const auto w = heavy_weapons[wi];
                    nearby+=w!=pos && distance(pos,w)<=1;
                }
                progress+=0.9*std::min(nearby,2);
                break;
            }
            case T::aircraft:
                if (!p.heroic && c.danger[1-side][index(pos)]) progress-=6.0;
                else if (!p.parent.empty()) {
                    if (parent>=0 && c.piece(parent).type==T::navy) progress+=adv>=3 ? 2.8 : 1.5;
                } else if (adv>=4 && adv<=8) progress+=4.2;
                else if (adv==3 || adv>=9) progress+=2.5;
                break;
            case T::navy:
                if (river(pos) && !ford(pos)) progress+=5.0;
                else if (x==2 && adv>=3 && adv<=8) progress+=4.2;
                else if (x==1 && adv>=2 && adv<=8) progress+=2.8;
                else if (adv<=1 && x==0) progress-=1.0;
                if (!p.cargo.empty() && (x==1 || x==2 || river(pos)) && adv>=2) progress+=2.0;
                break;
            case T::commander:
                if (c.shelter[side]>=0) progress+=2.0;
                else if (adv<=2) progress+=1.2;
                else if (adv>=4 && combat_count>10) progress-=2.2*(adv-3);
                break;
            case T::headquarters:
                if (p.heroic && adv>=3) progress+=2.5;
                break;
        }
        total+=progress;
    }
    return total;
}

}  // namespace commander::cchef
