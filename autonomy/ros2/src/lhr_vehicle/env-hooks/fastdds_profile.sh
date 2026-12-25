# Give each program of this workspace the DDS profile. A profile that is already set stays.
if [ -z "${FASTRTPS_DEFAULT_PROFILES_FILE:-}" ]; then
  export FASTRTPS_DEFAULT_PROFILES_FILE="$AMENT_CURRENT_PREFIX/share/lhr_vehicle/config/fastdds_profile.xml"
fi
