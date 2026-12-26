#include "lhr_mission_manager/start_cones.hpp"

#include <algorithm>
#include <cmath>

namespace lhr_mission_manager
{

namespace
{

// Two cones too near to each other give no good direction. Two cones too far
// from each other are bent by the drift.
constexpr double kMinPairM = 3.0;
constexpr double kMaxPairM = 15.0;
// The pairs of this many cones, the nearest ones to the car, give the places
// to try. More cones take more time and find the same place.
constexpr std::size_t kSeeds = 8;
// The car sees no cone behind its start pose while it stands there. So a
// cone there says nothing.
constexpr double kSeenFromM = 1.0;

double norm(const StartCones::Point & point) { return std::hypot(point[0], point[1]); }

StartCones::Point moved(const StartCones::Point & point, const Pose & place)
{
  const double c = std::cos(place.yaw);
  const double s = std::sin(place.yaw);
  return {place.x + c * point[0] - s * point[1], place.y + s * point[0] + c * point[1]};
}

std::vector<StartCones::Point> within(const std::vector<StartCones::Point> & cones, double radius)
{
  std::vector<StartCones::Point> near;
  std::ranges::copy_if(cones, std::back_inserter(near), [radius](const StartCones::Point & cone) {
    return norm(cone) < radius;  // not true for a NaN
  });
  return near;
}

}  // namespace

void StartCones::learn(const std::vector<Point> & cones)
{
  start_ = within(cones, kStartRadiusM);
  pairs_ = pairs_of(start_);
  reach_ = 0.0;
  for (const auto & cone : start_) {
    reach_ = std::max(reach_, norm(cone));
  }
}

std::vector<StartCones::Pair> StartCones::pairs_of(const std::vector<Point> & cones)
{
  std::vector<Pair> pairs;
  for (const auto & a : cones) {
    for (const auto & b : cones) {
      const Point step{b[0] - a[0], b[1] - a[1]};
      const double distance = norm(step);
      if (distance >= kMinPairM && distance <= kMaxPairM) {
        pairs.push_back(
          {distance, std::atan2(step[1], step[0]), {(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0}});
      }
    }
  }
  std::ranges::sort(pairs, {}, &Pair::distance);
  return pairs;
}

std::optional<Pose> StartCones::find(const std::vector<Point> & cones) const
{
  auto near = within(cones, kCarRadiusM);
  if (!known() || near.size() < kMinCones) {
    return std::nullopt;
  }
  std::ranges::sort(near, {}, norm);
  // Two cones of the start and two of the car, as far from each other, give
  // one place to try.
  const std::vector<Point> seeds(
    near.begin(), near.begin() + static_cast<std::ptrdiff_t>(std::min(kSeeds, near.size())));
  std::optional<Pose> found;
  double best_value = 0.0;
  for (const auto & seen : pairs_of(seeds)) {
    // Each two cones are there in both directions. One is enough here.
    if (seen.direction < 0.0) {
      continue;
    }
    const auto first =
      std::ranges::lower_bound(pairs_, seen.distance - kSameConeM, {}, &Pair::distance);
    for (auto known = first; known != pairs_.end() && known->distance <= seen.distance + kSameConeM;
         ++known) {
      const double yaw = wrap(known->direction - seen.direction);
      if (std::abs(yaw) > kMaxHeading) {
        continue;
      }
      const Point turned = moved(seen.middle, {0.0, 0.0, yaw});
      const Pose place{known->middle[0] - turned[0], known->middle[1] - turned[1], yaw};
      if (place.x < -kBehindM || place.x > kAheadM || std::abs(place.y) > kBesideM) {
        continue;
      }
      const double value = fit(near, place).value;
      if (value > best_value) {
        best_value = value;
        found = place;
      }
    }
  }
  if (!found) {
    return std::nullopt;
  }
  const Pose place = refined(near, *found);
  const Fit result = fit(near, place);
  if (result.agreed < kMinCones || result.share < kMinShare) {
    return std::nullopt;
  }
  return place;
}

StartCones::Fit StartCones::fit(const std::vector<Point> & cones, const Pose & place) const
{
  Fit result;
  result.partners.resize(cones.size());
  std::vector<bool> found(start_.size());
  std::size_t missed = 0;
  for (std::size_t i = 0; i < cones.size(); ++i) {
    const Point cone = moved(cones[i], place);
    double nearest = kSameConeM * kSameConeM;
    auto & partner = result.partners[i];
    for (std::size_t k = 0; k < start_.size(); ++k) {
      const double dx = start_[k][0] - cone[0];
      const double dy = start_[k][1] - cone[1];
      const double squared = dx * dx + dy * dy;
      if (squared < nearest) {
        nearest = squared;
        partner = k;
      }
    }
    if (partner && !found[*partner]) {
      found[*partner] = true;
      ++result.agreed;
      result.value += 1.0 - nearest / (kSameConeM * kSameConeM);
    } else if (cone[0] >= kSeenFromM && norm(cone) < reach_ - kSeenFromM) {
      ++missed;  // the start has no cone there
    }
  }
  for (std::size_t k = 0; k < start_.size(); ++k) {
    if (!found[k] && norm({start_[k][0] - place.x, start_[k][1] - place.y}) < kExpectedRadiusM) {
      ++missed;  // the car sees no cone there
    }
  }
  // The part and not the count, because the car sees fewer cones of the start
  // while it is still before it.
  const auto all = static_cast<double>(std::max<std::size_t>(1, result.agreed + missed));
  result.value /= all;
  result.share = static_cast<double>(result.agreed) / all;
  return result;
}

Pose StartCones::refined(const std::vector<Point> & cones, const Pose & place) const
{
  // The rigid motion with the least squares, twice, because the second time
  // more cones can have a partner.
  Pose result = place;
  for (int round = 0; round < 2; ++round) {
    const auto partners = fit(cones, result).partners;
    Point from{};
    Point to{};
    double count = 0.0;
    for (std::size_t i = 0; i < cones.size(); ++i) {
      if (partners[i]) {
        const Point & partner = start_[*partners[i]];
        from = {from[0] + cones[i][0], from[1] + cones[i][1]};
        to = {to[0] + partner[0], to[1] + partner[1]};
        ++count;
      }
    }
    if (count < 2.0) {
      return result;
    }
    from = {from[0] / count, from[1] / count};
    to = {to[0] / count, to[1] / count};
    double along = 0.0;
    double across = 0.0;
    for (std::size_t i = 0; i < cones.size(); ++i) {
      if (partners[i]) {
        const Point & partner = start_[*partners[i]];
        const Point a{cones[i][0] - from[0], cones[i][1] - from[1]};
        const Point b{partner[0] - to[0], partner[1] - to[1]};
        along += a[0] * b[0] + a[1] * b[1];
        across += a[0] * b[1] - a[1] * b[0];
      }
    }
    result.yaw = std::atan2(across, along);
    const Point turned = moved(from, {0.0, 0.0, result.yaw});
    result.x = to[0] - turned[0];
    result.y = to[1] - turned[1];
  }
  return result;
}

}  // namespace lhr_mission_manager
