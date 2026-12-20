#include "delaunay.hpp"

extern "C" {
#include <libqhull_r/qhull_ra.h>
}

#include <stdexcept>
#include <string_view>

namespace lhr_track_builder
{

void Delaunay::CloseFile::operator()(std::FILE * file) const { std::fclose(file); }

Delaunay::Delaunay() : qh_(std::make_unique<qhT>())
{
  // Qhull writes its errors here. SciPy keeps them for the QhullError that
  // the node catches and drops, so the core drops them too.
  message_stream_.reset(fmemopen(messages_.data(), messages_.size(), "w"));
  if (!message_stream_) {
    throw std::runtime_error("Cannot open a buffer for Qhull messages.");
  }
}

Delaunay::~Delaunay() = default;

bool Delaunay::triangulate(
  std::span<const Point> points, std::vector<std::array<std::size_t, 3>> & triangles)
{
  triangles.clear();
  coordinates_.clear();
  for (const auto & point : points) {
    coordinates_.push_back(point.x);
    coordinates_.push_back(point.y);
  }
  // scipy.spatial.Delaunay's default options, with the Qt it always adds.
  std::array<char, 32> command{};
  constexpr std::string_view kCommand = "qhull d Qbb Qc Qz Q12 Qt";
  kCommand.copy(command.data(), kCommand.size());

  qhT * qh = qh_.get();
  std::fseek(message_stream_.get(), 0, SEEK_SET);
  qh_zero(qh, message_stream_.get());
  const int exit_code = qh_new_qhull(
    qh, 2, static_cast<int>(points.size()), coordinates_.data(), False, command.data(), nullptr,
    message_stream_.get());
  bool ok = exit_code == 0;
  for (facetT * facet = ok ? qh->facet_list : nullptr; facet && facet->next; facet = facet->next) {
    if (facet->upperdelaunay != qh->UPPERdelaunay) {
      continue;
    }
    if (
      !facet->simplicial &&
      (qh_setsize(qh, facet->vertices) != 3 || qh_setsize(qh, facet->neighbors) != 3)) {
      ok = false;
      break;
    }
    std::array<std::size_t, 3> triangle{};
    for (std::size_t i = 0; i < triangle.size(); ++i) {
      const auto * vertex = static_cast<const vertexT *>(facet->vertices->e[i].p);
      triangle[i] = static_cast<std::size_t>(qh_pointid(qh, vertex->point));
    }
    triangles.push_back(triangle);
  }
  int unfreed_short = 0;
  int unfreed_long = 0;
  qh_freeqhull(qh, !qh_ALL);
  qh_memfreeshort(qh, &unfreed_short, &unfreed_long);
  if (!ok) {
    triangles.clear();
  }
  return ok;
}

}  // namespace lhr_track_builder
