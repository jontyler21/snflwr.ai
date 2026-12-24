# shellcheck shell=bash
# Checks that a container can use the NVIDIA card. Sourced by deploy.sh (home) and
# enterprise/build.sh (school), so that both test with the same image.

GPU_CHECK_IMAGE="nvidia/cuda:12.4.0-base-ubuntu22.04"

# Returns 0 when a container sees the card, and 1 when Docker cannot give it the
# card, which means the NVIDIA Container Toolkit is missing or not configured.
# Returns 2 when the test image could not be downloaded, which says nothing about
# the card. Docker's own message is left in GPU_CHECK_ERROR.
gpu_check() {
    GPU_CHECK_ERROR=""
    if ! docker image inspect "$GPU_CHECK_IMAGE" >/dev/null 2>&1; then
        GPU_CHECK_ERROR=$(docker pull --quiet "$GPU_CHECK_IMAGE" 2>&1 >/dev/null) || return 2
    fi
    GPU_CHECK_ERROR=$(docker run --rm --gpus all "$GPU_CHECK_IMAGE" nvidia-smi 2>&1) || return 1
}
