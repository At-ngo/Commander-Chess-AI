#pragma once

#include "commander/cchef.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <initializer_list>
#include <stdexcept>
#include <string_view>

namespace commander::cchef {

constexpr int kMaxPieces = 128;

struct Units {
    int data_[kMaxPieces];
    int size_ = 0;

    Units() {}
    Units(std::initializer_list<int> init) {
        for (int v : init) data_[size_++] = v;
    }
    void clear() { size_ = 0; }
    void push_back(int v) { data_[size_++] = v; }
    bool empty() const { return size_ == 0; }
    std::size_t size() const { return static_cast<std::size_t>(size_); }
    int front() const { return data_[0]; }
    int operator[](std::size_t i) const { return data_[i]; }
    int& operator[](std::size_t i) { return data_[i]; }
    const int* begin() const { return data_; }
    const int* end() const { return data_ + size_; }
    int* begin() { return data_; }
    int* end() { return data_ + size_; }
};

using T = PieceType;
using A = ActionType;
template<class V> using Grid = std::array<V, rows * cols>;
constexpr std::array<Position, 8> rays{{{-1,0},{1,0},{0,-1},{0,1},{-1,-1},{-1,1},{1,-1},{1,1}}};
constexpr std::array<int, 2> sides{0, 1};
inline int side_of(const Piece& p) { return static_cast<int>(p.player); }
inline bool inside(Position p) { return p.row >= 0 && p.row < rows && p.col >= 0 && p.col < cols; }
inline bool river(Position p) { return p.row == 5 || p.row == 6; }
inline bool ford(Position p) { return river(p) && (p.col == 5 || p.col == 7); }
inline bool water(Position p) { return !ford(p) && (p.col <= 2 || river(p)); }
inline bool shore(Position p) { return p.col == 2 || (p.col >= 2 && river(p) && !ford(p)); }
inline int index(Position p) { return p.row * cols + p.col; }
inline int distance(Position a, Position b) { return std::max(std::abs(a.row-b.row), std::abs(a.col-b.col)); }
inline bool orth(Position a, Position b) { return a.row == b.row || a.col == b.col; }
inline bool diagonal(Position a, Position b) { return std::abs(a.row-b.row) == std::abs(a.col-b.col); }
inline bool line(Position a, Position b) { return a != b && (orth(a,b) || diagonal(a,b)); }
inline Position along(Position p, Position d, int i = 1) { return {p.row + d.row*i, p.col + d.col*i}; }
inline int sign(int n) { return (n>0) - (n<0); }
inline Position direction(Position a, Position b) { return {sign(b.row-a.row), sign(b.col-a.col)}; }
inline int advance(Position p, int side) { return side == 0 ? p.row : rows - 1 - p.row; }
inline bool piercing(T t) { return t == T::artillery || t == T::missile || t == T::aircraft; }
inline bool heavy(T t) { return t == T::artillery || t == T::missile || t == T::anti_aircraft; }
inline bool deep_crosser(T t) { return !heavy(t) && t != T::aircraft && t != T::navy; }
inline double value(const Piece& p) { return (p.type == T::commander ? 0 : piece_points(p.type)) + 10*p.heroic; }

bool navy_diagonal_land(Position, Position);
bool cross_river(T, Position, Position);
bool shape(T, bool, Position, Position, bool);
int threat_range(const Piece&);

class Context {
public:
    explicit Context(const State&, bool compute_aa = true);
    int unit(std::string_view) const;
    int occupant(Position p) const { return inside(p) ? occupied[index(p)] : -1; }
    const Piece& piece(int i) const { return state.pieces[i]; }
    bool blocked(Position, Position, Position ignored = {}) const;
    bool navy_route(int side, Position, Position, bool capture) const;
    bool terrain(int unit, Position, Position, bool capture) const;
    const Units& attackers(int side, Position);
    const Units& defenders(int target);
    double stack(int target);
    int root(int unit) const;

    const State& state;
    int piece_count = 0;
    Grid<int> occupied;
    std::array<Position, kMaxPieces> origins;
    std::array<Units, 2> pieces;
    std::array<Units, 2> ranged;
    std::array<Grid<bool>, 2> defended{};
    std::array<Grid<bool>, 2> danger{};
    std::array<int, 2> commander{{-1,-1}};
    std::array<int, 2> shelter{{-1,-1}};
    std::array<Position, 2> commander_pos{};
    std::array<bool, 2> check{};

private:
    bool threatens(int, Position, bool defending) const;
    std::array<std::string_view, kMaxPieces> ids_;
    std::array<Grid<std::uint8_t>, 2> hit_ready_{};
    std::array<Grid<Units>, 2> hit_cache_;
    std::array<std::uint8_t, kMaxPieces> guard_ready_{};
    std::array<Units, kMaxPieces> guard_cache_;
    std::array<double, kMaxPieces> stack_cache_;
};

double material(Context&, int);
double king_risk(Context&, int);
double safe_check(Context&, int);
double position(Context&, int, const CchefPst*, double);
double mobility(Context&, int);
double deployment(Context&, int);
double tactical(Context&, int);

}  // namespace commander::cchef
