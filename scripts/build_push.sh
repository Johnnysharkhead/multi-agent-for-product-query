#!/usr/bin/env bash
BASE=$(git rev-parse --show-toplevel)
SCRIPT_NAME=$(basename ${0})

source "$BASE/deployment/.env" || { echo "Error: Could not source $BASE/deployment/.env"; exit 1; }

DOCKER_FULL_IMAGE_NAME="$DOCKER_REGISTRY_PATH"
DOCKERFILE_CONTEXT_PATH="$BASE"
ENV_FILE_PATH="$BASE/deployment/.env"
VERSION_VARIABLE_NAME="IMAGE_VERSION"

# --- Call the generic script ---
echo "$SCRIPT_NAME: Calling generic Docker push script"
echo "  Image Name: ${DOCKER_FULL_IMAGE_NAME}"
echo "  Dockerfile Context: ${DOCKERFILE_CONTEXT_PATH}"
echo "  Environment File: ${ENV_FILE_PATH}"
echo "  Version Variable: ${VERSION_VARIABLE_NAME}"
echo "  Build standing dir: ${BASE}"

# Replace 'path/to/your/generic_push_script.sh' with the actual path to your generic script
"${BASE}/deployment/docker-push.sh" \
  "${DOCKER_FULL_IMAGE_NAME}" \
  "${DOCKERFILE_CONTEXT_PATH}" \
  "${ENV_FILE_PATH}" \
  "${VERSION_VARIABLE_NAME}" \
  "${BASE}"

# Check the exit status of the generic script
if [ $? -eq 0 ]; then
  echo "$SCRIPT_NAME: image push process completed successfully."
else
  echo "$SCRIPT_NAME: image push process failed."
  exit 1
fi
