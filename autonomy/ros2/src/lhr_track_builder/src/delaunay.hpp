#pragma once

#include <array>
#include <cstddef>
#include <cstdio>
#include <memory>
#include <span>
#include <vector>

#include "lhr_track_builder/track_builder.hpp"

struct qhT;

namespace lhr_track_builder
{

// scipy.spatial.Delaunay's triangulation, from the same Qhull options, so
// cocircular cones split the same way.
class Delaunay
{
public:
  Delaunay();
  ~Delaunay();
  Delaunay(const Delaunay &) = delete;
  Delaunay & operator=(const Delaunay &) = delete;

  // Returns false where SciPy raises QhullError.
  bool triangulate(
    std::span<const Point> points, std::vector<std::array<std::size_t, 3>> & triangles);

private:
  struct CloseFile
  {
    void operator()(std::FILE * file) const;
  };

  std::unique_ptr<qhT> qh_;
  std::vector<double> coordinates_;
  std::array<char, 1024> messages_{};
  std::unique_ptr<std::FILE, CloseFile> message_stream_;
};

}  // namespace lhr_track_builder
