# Jetson benchmark environment. Source after the ROS setup.
# Points BobSim at this checkout; ~/.local/bin holds fmpy (pip --user).
_bench_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
_bench_repo=$(cd "$_bench_dir/../../.." && pwd)
export BOBSIM_ROOT=$_bench_repo/simulation/bobsim
export BOBSIM_VEHICLE=$_bench_repo/vehicle/vehicle.yml
export PATH=$HOME/.local/bin:$PATH
