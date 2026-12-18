#include "cchef_context.hpp"

namespace commander::cchef {
namespace {

struct Estimate {
    int directions;
    int reach;
    double scale;
};

Estimate movement(const Piece& p) {
    const bool h=p.heroic;
    switch (p.type) {
        case T::commander: return {h?8:4,h?2:5,0.28};
        case T::headquarters: return {8,h?2:0,0.85};
        case T::infantry: case T::engineer: case T::anti_aircraft: return {h?8:4,1+h,1.00};
        case T::militia: return {8,1+h,1.00};
        case T::tank: return {h?8:4,2+h,1.00};
        case T::missile: return {8,2+h,0.90};
        case T::artillery: return {8,3+h,0.90};
        case T::navy: case T::aircraft: return {8,4+h,0.85};
    }
    return {};
}

Grid<double> square_control(Context& c, int side) {
    Grid<double> minimum;
    minimum.fill(std::numeric_limits<double>::infinity());
    for (int i:c.pieces[side]) {
        const auto& p=c.piece(i);
        const auto start=c.origins[i];
        if (!inside(start) || (p.type==T::navy && !water(start))) continue;
        auto estimate=movement(p);
        if (p.type==T::commander) estimate.reach=1+p.heroic;
        if (p.type==T::navy) estimate.reach=3+p.heroic;
        const auto v=value(p);
        for (int d=0;d<estimate.directions;++d) {
            const int reach=estimate.reach-(p.type==T::missile && d>=4);
            for (int step=1;step<=reach;++step) {
                const auto pos=along(start,rays[d],step);
                if (!inside(pos)) break;
                auto& hit=minimum[index(pos)];
                hit=std::min(hit,v);
                if (!piercing(p.type) && p.type!=T::navy && c.occupant(pos)>=0) break;
            }
        }
    }
    return minimum;
}

bool transport_kind(T carrier,T passenger) {
    if (carrier==T::engineer) return heavy(passenger);
    if (carrier==T::headquarters) return passenger==T::commander;
    if (carrier!=T::tank && carrier!=T::aircraft && carrier!=T::navy) return false;
    return passenger==T::infantry || passenger==T::militia || passenger==T::commander ||
           (passenger==T::tank && carrier!=T::tank) || (passenger==T::aircraft && carrier==T::navy);
}

double piece_mobility(Context& c,int i,const Grid<double>& own,const Grid<double>& enemy) {
    const auto& p=c.piece(i);
    const auto start=c.origins[i];
    const auto t=p.type;
    const auto h=p.heroic;
    if (!inside(start) || (t==T::navy && !water(start))) return 0.0;
    const int side=side_of(p), before=advance(start,side);
    const auto pval=p.parent.empty()?c.stack(i):value(p);
    const auto estimate=movement(p);
    double total=0.0;
    for (int d=0;d<estimate.directions;++d) {
        auto previous=start;
        bool air_cut=false, navy_clear=true;
        for (int step=1;step<=estimate.reach;++step) {
            if (t==T::missile && d>=4 && !h && step>1) break;
            const auto pos=along(start,rays[d],step);
            if (!inside(pos)) break;
            const int square=index(pos), at=c.occupied[square];
            const bool ours=at>=0 && side_of(c.piece(at))==side;
            const bool guarded=std::isfinite(own[square]), threatened=std::isfinite(enemy[square]);
            if (t==T::navy) {
                if (navy_diagonal_land(previous,pos) || !water(pos)) navy_clear=false;
                if (ours && c.piece(at).type==T::navy) navy_clear=false;
                if (at>=0 && !ours) {
                    const bool ship=c.piece(at).type==T::navy;
                    if ((ship && navy_clear) || (!ship && step<=3+h))
                        total+=estimate.scale*(threatened?(guarded?0.6:0.25):1.0)*1.35;
                    break;
                }
                if (!navy_clear) break;
                const auto useful=pos.col==1 || pos.col==2 || river(pos) ? 1.05 : 0.65;
                total+=estimate.scale*(threatened?(guarded?0.55:0.20):1.0)*useful;
            } else if (t==T::aircraft) {
                if (!h && c.danger[1-side][square]) air_cut=true;
                if (at>=0 && !ours) {
                    if (air_cut) {
                        if (c.stack(at)>=pval) total+=estimate.scale*0.35*1.25;
                    } else total+=estimate.scale*(threatened?(guarded?0.6:0.30):1.0)*1.35;
                } else if (ours) {
                    if (p.parent.empty() && c.piece(at).type==T::navy && !air_cut) total+=estimate.scale*0.55;
                } else if (!air_cut && pos.col>=2) {
                    const auto useful=advance(pos,side)>=before ? 1.05 : 0.70;
                    total+=estimate.scale*(threatened?(guarded?0.55:0.22):1.0)*useful;
                }
                if (air_cut) break;
            } else if (at>=0) {
                if (!ours) {
                    const auto target=c.stack(at);
                    auto safe=1.0;
                    if (threatened) {
                        if (guarded && pval<=target+enemy[square]) safe=0.75;
                        else safe=pval<=target ? 0.55 : 0.15;
                    }
                    total+=estimate.scale*safe*1.40;
                } else if (step<=2 && c.piece(at).parent.empty() &&
                           (c.piece(at).type!=T::engineer || river(pos)) && transport_kind(c.piece(at).type,t)) {
                    total+=estimate.scale*0.45;
                }
                if (!piercing(t)) break;
            } else {
                if (pos.col<2 || !cross_river(t,previous,pos) || (previous!=start && c.occupant(previous)>=0)) break;
                const int adv=advance(pos,side);
                const auto useful=adv>before || ford(pos) ? 1.12 : (adv==before ? 0.92 : 0.65);
                auto safe=1.0;
                if (threatened) {
                    safe=guarded && enemy[square]>=pval ? 0.55 : (pval>=20.0 ? 0.18 : 0.30);
                }
                total+=estimate.scale*safe*useful;
            }
            previous=pos;
        }
    }
    if (!p.parent.empty()) total*=0.65;
    return t==T::commander && !h ? std::min(total,2.5) : total;
}

}  // namespace

double mobility(Context& c, int side) {
    const auto own=square_control(c,side), enemy=square_control(c,1-side);
    double score=0.0;
    for (int i:c.pieces[side]) score+=piece_mobility(c,i,own,enemy);
    return score;
}

}  // namespace commander::cchef
